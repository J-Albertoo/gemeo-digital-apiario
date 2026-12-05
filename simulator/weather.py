"""Gerador de clima sintético (e cliente opcional da API Open-Meteo).

O clima é compartilhado por todas as colmeias de um apiário. O gerador produz séries
em passos de 15 min com:
- ciclo sazonal (clima tropical de altitude: estação seca mai-set, chuvosa out-mar)
- ciclo diário (mínima ~6h, máxima ~15h), anomalias AR(1) dia a dia
- dias chuvosos por cadeia de Markov, radiação solar com nebulosidade, vento
- "ondas de calor" injetáveis (eventos de estresse térmico)
- previsão do tempo com erro que cresce com o horizonte (o gêmeo usa isso para
  antecipar estresse térmico em >= 24 h)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, UTC

import numpy as np
import pandas as pd

STEP_MIN = 15
STEPS_PER_DAY = 24 * 60 // STEP_MIN


@dataclass
class HeatWave:
    start: pd.Timestamp
    days: float
    intensity_c: float  # acréscimo na máxima diária


@dataclass
class ClimateParams:
    lat: float = -15.8
    lon: float = -47.9
    # médias mensais de máxima/mínima (jan..dez) — perfil típico de cerrado/planalto central
    tmax: tuple = (27.5, 28.0, 27.8, 27.5, 26.5, 25.5, 25.8, 27.8, 29.5, 29.0, 27.5, 27.0)
    tmin: tuple = (17.5, 17.6, 17.5, 16.8, 14.8, 13.0, 12.8, 14.5, 16.5, 17.8, 17.8, 17.6)
    p_wet: tuple = (0.62, 0.55, 0.55, 0.35, 0.12, 0.04, 0.03, 0.05, 0.15, 0.35, 0.55, 0.62)
    rh_mean: tuple = (76, 77, 76, 72, 66, 60, 54, 46, 50, 63, 73, 77)
    heat_waves: list = field(default_factory=list)


def _monthly_interp(values, ts: pd.DatetimeIndex):
    doy = ts.dayofyear.values + ts.hour.values / 24.0
    mids = np.array([15, 45, 74, 105, 135, 166, 196, 227, 258, 288, 319, 349], float)
    x = np.concatenate([mids - 365, mids, mids + 365])
    y = np.tile(np.asarray(values, float), 3)
    return np.interp(doy, x, y)


def generate_weather(start: pd.Timestamp, days: int, params: ClimateParams | None = None,
                     seed: int = 0) -> pd.DataFrame:
    """Gera clima "verdadeiro" em passos de 15 min."""
    params = params or ClimateParams()
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days * STEPS_PER_DAY, freq=f"{STEP_MIN}min", tz="UTC")
    local_h = ((idx.hour + idx.minute / 60.0) - 3.0) % 24.0  # UTC-3

    day_idx = np.arange(len(idx)) // STEPS_PER_DAY
    n_days = days + 1
    day_ts = pd.date_range(start, periods=n_days, freq="D", tz="UTC")
    p_wet = _monthly_interp(params.p_wet, day_ts)
    wet = np.zeros(n_days, bool)
    for d in range(n_days):
        p = p_wet[d]
        if d > 0:  # persistência (Markov de 1ª ordem)
            p = min(0.95, p + 0.25) if wet[d - 1] else max(0.0, p - 0.08)
        wet[d] = rng.random() < p
    anom = np.zeros(n_days)
    for d in range(1, n_days):
        anom[d] = 0.7 * anom[d - 1] + rng.normal(0, 1.2)

    tmax_d = _monthly_interp(params.tmax, day_ts) + anom - wet * rng.uniform(2.5, 5.0, n_days)
    tmin_d = _monthly_interp(params.tmin, day_ts) + 0.6 * anom + wet * rng.uniform(0.0, 1.5, n_days)
    cloud_d = np.where(wet, rng.uniform(0.55, 0.95, n_days), rng.uniform(0.0, 0.35, n_days))
    rh_d = _monthly_interp(params.rh_mean, day_ts) + wet * 12 + rng.normal(0, 4, n_days)

    # ondas de calor: somam um pulso suave nas máximas e reduzem umidade/nuvens
    hw_add = np.zeros(n_days)
    for hw in params.heat_waves:
        d0 = (pd.Timestamp(hw.start).tz_convert("UTC") - day_ts[0]).total_seconds() / 86400.0
        dd = np.arange(n_days) - d0
        shape = np.clip(np.minimum(dd + 1.0, hw.days - dd + 0.5), 0, 1.0)
        shape = np.where((dd > -1) & (dd < hw.days + 0.5), shape, 0)
        hw_add += hw.intensity_c * shape
    tmax_d = tmax_d + hw_add
    tmin_d = tmin_d + 0.45 * hw_add
    wet = wet & (hw_add < 0.5)
    cloud_d = np.where(hw_add > 0.5, np.minimum(cloud_d, 0.1), cloud_d)
    rh_d = rh_d - 2.0 * hw_add

    # perfil diário: mínima às 6h, máxima às 15h (hora local)
    tmax = tmax_d[day_idx]
    tmin = tmin_d[day_idx]
    tmin_next = tmin_d[np.minimum(day_idx + 1, n_days - 1)]
    h = local_h
    rising = (h >= 6) & (h <= 15)
    frac_up = np.clip((h - 6) / 9.0, 0, 1)
    up = tmin + (tmax - tmin) * (1 - np.cos(np.pi * frac_up)) / 2
    hd = np.where(h > 15, h - 15, h + 9)  # horas desde 15h
    frac_dn = np.clip(hd / 15.0, 0, 1)
    tnext = np.where(h > 15, tmin_next, tmin)
    down = tmax - (tmax - tnext) * np.sqrt(frac_dn)
    t = np.where(rising, up, down) + rng.normal(0, 0.25, len(idx))

    sun = np.clip(np.sin(np.pi * (h - 6.0) / 12.3), 0, None)
    cloud = cloud_d[day_idx]
    solar = sun * (1 - 0.75 * cloud) * rng.uniform(0.92, 1.0, len(idx))

    rain = np.zeros(len(idx))
    for d in np.where(wet)[0]:
        sl = slice(d * STEPS_PER_DAY, min((d + 1) * STEPS_PER_DAY, len(idx)))
        n = sl.stop - sl.start
        if n <= 0:
            continue
        # chuva convectiva à tarde (mais comum) ou contínua
        if rng.random() < 0.7:
            c = rng.integers(int(13 * 4), int(19 * 4))
            w = rng.integers(4, 16)
            prof = np.exp(-0.5 * ((np.arange(n) - c) / w) ** 2)
        else:
            prof = rng.uniform(0.2, 1.0, n)
        rain[sl] = prof * rng.gamma(2.0, 2.2)
    rain = np.where(rain < 0.05, 0.0, rain)

    rh = np.clip(rh_d[day_idx] + 18 * np.cos(np.pi * frac_up) * rising - 8 * sun + rain * 3
                 + rng.normal(0, 2, len(idx)), 12, 100)
    wind = np.clip(7 + 6 * sun + rng.gamma(1.6, 2.5, len(idx)) + 8 * (rain > 0.5), 0, 70)

    return pd.DataFrame({
        "t_amb": t.round(2), "rh_amb": rh.round(1), "rain_mmph": rain.round(2),
        "wind_kmh": wind.round(1), "solar": solar.round(3),
    }, index=idx)


def forecast_features(weather: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    """Simula previsões emitidas a cada passo e resume as próximas 24 h e 48 h.

    O erro tem uma componente diária correlacionada (viés da rodada de previsão) e cresce
    com o horizonte (~0,6 °C em 24 h; ~1,1 °C em 48 h), como em modelos numéricos reais.
    """
    rng = np.random.default_rng(seed + 991)
    n = len(weather)
    steps24 = STEPS_PER_DAY
    t = weather["t_amb"].values
    solar = weather["solar"].values
    rain = weather["rain_mmph"].values
    bias = np.zeros(n)
    for i in range(1, n):
        bias[i] = 0.995 * bias[i - 1] + rng.normal(0, 0.06)
    t_pad = np.concatenate([t, np.full(2 * steps24, t[-steps24:].mean())])
    s_pad = np.concatenate([solar, np.zeros(2 * steps24)])
    r_pad = np.concatenate([rain, np.zeros(2 * steps24)])
    tmax24 = np.lib.stride_tricks.sliding_window_view(t_pad[1:], steps24)[:n].max(axis=1)
    tmax48 = np.lib.stride_tricks.sliding_window_view(t_pad[1:], 2 * steps24)[:n].max(axis=1)
    sol_pk24 = np.lib.stride_tricks.sliding_window_view(s_pad[1:], steps24)[:n].max(axis=1)
    rain24 = np.lib.stride_tricks.sliding_window_view(r_pad[1:], steps24)[:n].sum(axis=1) / 4.0
    return pd.DataFrame({
        "fc_tmax_24h": (tmax24 + bias + rng.normal(0, 0.6, n)).round(2),
        "fc_tmax_48h": (tmax48 + 1.4 * bias + rng.normal(0, 1.0, n)).round(2),
        "fc_solar_pk_24h": np.clip(sol_pk24 + rng.normal(0, 0.08, n), 0, 1).round(3),
        "fc_rain_24h": np.clip(rain24 * rng.lognormal(0, 0.35, n), 0, None).round(1),
    }, index=weather.index)


def forecast_series(weather: pd.DataFrame, now: pd.Timestamp, hours: int = 48, seed: int = 0) -> pd.DataFrame:
    """Previsão horária (série) a partir de `now` — usada pelo mundo ao vivo e pelo painel."""
    rng = np.random.default_rng(abs(hash((int(now.value // 1e9), seed))) % (2**32))
    fut = weather.loc[now: now + pd.Timedelta(hours=hours)].iloc[::4]
    h = np.arange(len(fut))
    err = np.cumsum(rng.normal(0, 0.12, len(fut))) + rng.normal(0, 0.3) + rng.normal(0, 0.02 * h)
    out = fut[["t_amb", "solar", "rain_mmph", "rh_amb", "wind_kmh"]].copy()
    out["t_amb"] = (out["t_amb"] + err).round(2)
    return out


def fetch_open_meteo(lat: float, lon: float, past_days: int = 2, forecast_days: int = 2,
                     timeout: float = 8.0) -> pd.DataFrame | None:
    """Busca clima real na API pública Open-Meteo (sem chave). Retorna None se indisponível."""
    import httpx
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat, "longitude": lon, "timezone": "UTC",
        "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,shortwave_radiation",
        "past_days": past_days, "forecast_days": forecast_days,
    }
    try:
        r = httpx.get(url, params=params, timeout=timeout)
        r.raise_for_status()
        hh = r.json()["hourly"]
    except Exception:
        return None
    idx = pd.to_datetime(hh["time"], utc=True)
    df = pd.DataFrame({
        "t_amb": hh["temperature_2m"], "rh_amb": hh["relative_humidity_2m"],
        "rain_mmph": hh["precipitation"], "wind_kmh": hh["wind_speed_10m"],
        "solar": np.clip(np.asarray(hh["shortwave_radiation"], float) / 1000.0, 0, 1),
    }, index=idx)
    return df.resample(f"{STEP_MIN}min").interpolate()


def now_utc() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(UTC))
