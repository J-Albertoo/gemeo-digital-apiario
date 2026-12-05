"""Engenharia de features em janelas deslizantes (6 h, 24 h, 72 h).

A MESMA função é usada offline (treino/validação sobre o dataset sintético) e online
(no gêmeo, sobre o buffer de leituras recebidas por MQTT) — garante consistência entre
o que o modelo aprendeu e o que ele vê em produção.

Entrada: DataFrame de uma colmeia indexado por tempo (UTC) com as colunas de telemetria
(ver simulator.dataset.TELEMETRY_COLS) + clima observado/previsto. Lacunas de até 1 h são
interpoladas. Saída: DataFrame de features no mesmo índice (grade regular de 15 min).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from models import physics as ph

STEP = "15min"
W6, W24, W72 = 24, 96, 288

FEATURES = [
    # peso / reservas
    "w", "w_d24", "w_slope3d", "w_amp24", "w_drop_step6h", "w_drop_persist", "reserve_est",
    "reserve_slope3d", "days_to_critical",
    # temperatura do ninho / ar
    "tb", "tb_mean24", "tb_std24", "tb_max6", "tb_min24", "tb_delta3d", "tb_resid24", "tb_fc_peak48",
    "tb_fc_peak24", "heat_margin_fc", "strength_est", "shade_est", "th_mean24", "rh_mean24", "rh_delta3d",
    # acústica
    "fdom_med24", "fdom_delta3d", "pip_med24", "pip_mean24", "pip_p90_24", "pip_delta3d", "pip_bursts24",
    "b500_mean24", "b300_mean24", "rms_med24", "rms_delta3d",
    # tráfego
    "out_sum24", "out_per_fh", "out_ratio3d", "net_flux24", "out_max6",
    # vibração / inclinação
    "vib_med24", "tilt_max6",
    # clima e previsão
    "t_amb", "t_amb_max24", "rain24", "flight_h24", "fc_tmax_24h", "fc_tmax_48h", "fc_rain_24h",
    # manejo
    "manage_recent",
]

EXTRA = ["tb_expected", "strength_prior"]  # saídas auxiliares do gêmeo (não usadas pelo ML)

WEATHER_COLS = ["t_amb", "rh_amb", "rain_mmph", "wind_kmh", "solar", "fc_tmax_24h", "fc_tmax_48h",
                "fc_solar_pk_24h", "fc_rain_24h"]


def regularize(df: pd.DataFrame) -> pd.DataFrame:
    """Reamostra para grade de 15 min e preenche lacunas curtas (<= 1 h)."""
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    num = df.select_dtypes(include=[np.number, bool]).astype(float)
    g = num.resample(STEP).mean()
    return g.interpolate(limit=4, limit_area="inside")


def strength_prior_from_traffic(out_per_fh, w_slope3d):
    """Estimativa de força da colônia (adultos/30 mil) pelo tráfego no alvado.

    Calibrada no dataset de treino: adultos ~ 4,2 x saídas por hora de voo em florada e
    ~ 6-7 x em escassez (correlação log-log 0,88). O ganho de peso indica a florada.
    """
    ratio = 6.2 - 2.0 * np.clip(np.nan_to_num(w_slope3d, nan=0.2) / 0.4, 0, 1)
    return np.clip(np.asarray(out_per_fh, float) * ratio / 30000.0, 0.1, 1.8)


def _calib_rolling(t_amb, solar, tb, prior=None, every=96, window=W72):
    """Calibra (força, sombreamento) do modelo térmico a cada `every` passos (janela de 72 h).

    Quando a colônia regula com folga, a força NÃO é identificável pela temperatura (qualquer
    força acima de um limite reproduz 34,5 °C). Por isso, entre as soluções quase ótimas
    (erro <= melhor + 0,02 °C) escolhe-se a mais próxima do prior de tráfego e de sombra 0,5
    — uma calibração do tipo MAP (máximo a posteriori) simples.
    """
    n = len(tb)
    strength = np.full(n, np.nan)
    shade = np.full(n, np.nan)
    st_grid = np.linspace(0.15, 1.6, 16)
    sh_grid = np.linspace(0.0, 1.0, 6)
    S, H = np.meshgrid(st_grid, sh_grid, indexing="ij")
    S, H = S.ravel(), H.ravel()
    last = (1.0, 0.5)
    alpha = 1 / 4
    for end in range(every, n + every, every):
        end = min(end, n)
        a = max(0, end - window)
        ta, so, tt = t_amb[a:end], solar[a:end], tb[a:end]
        ok = np.isfinite(ta) & np.isfinite(so) & np.isfinite(tt)
        if ok.sum() >= 48:
            ta, so, tt = ta[ok], so[ok], tt[ok]
            tp = ph.passive_hive_temp(ta[None, :], so[None, :], H[:, None])
            eq, _ = ph.brood_temp_equilibrium(tp, S[:, None])
            pred = np.empty_like(eq)
            acc = eq[:, 0]
            for j in range(eq.shape[1]):
                acc = acc + alpha * (eq[:, j] - acc)
                pred[:, j] = acc
            # mediana do erro absoluto: robusta a inspeções e picos de eventos
            err = np.median(np.abs(pred - tt[None, :]), axis=1)
            near = err <= err.min() + 0.02
            pr = prior[end - 1] if prior is not None and np.isfinite(prior[end - 1]) else 1.0
            cost = np.where(near, np.abs(S - pr) / 0.3 + np.abs(H - 0.5), np.inf)
            k = int(np.argmin(cost))
            last = (S[k], H[k])
        s0 = max(0, end - every)
        strength[s0:end] = last[0]
        shade[s0:end] = last[1]
    return strength, shade


def compute_features(df: pd.DataFrame, tare_kg: float = 24.0, log: pd.DataFrame | None = None,
                     regular: bool = False) -> pd.DataFrame:
    d = df.copy() if regular else regularize(df)
    # previsões do tempo chegam a cada passo com o ruído da rodada; o gêmeo consolida a última hora
    # (mediana de 4 passos), como um serviço que atualiza a previsão de hora em hora
    for c in ("fc_tmax_24h", "fc_tmax_48h", "fc_solar_pk_24h", "fc_rain_24h"):
        if c in d:
            d[c] = d[c].rolling(4, min_periods=1).median()
    f = pd.DataFrame(index=d.index)
    r24 = lambda s: s.rolling(W24, min_periods=W24 // 2)
    r6 = lambda s: s.rolling(W6, min_periods=W6 // 3)

    # ---------------- peso
    w = d["weight_kg"]
    f["w"] = w
    f["w_d24"] = w - w.shift(W24)
    m24 = r24(w).mean()
    f["w_slope3d"] = (m24 - m24.shift(2 * W24)) / 2.0
    f["w_amp24"] = r24(w).max() - r24(w).min()
    f["w_drop_step6h"] = r6(w.diff()).min()
    med_now = w.rolling(8, min_periods=4).median()
    f["w_drop_persist"] = (med_now - med_now.shift(12)).rolling(W6, min_periods=4).min()

    # ---------------- tráfego
    out = d["out_pm"] * 15.0
    inn = d["in_pm"] * 15.0
    fl = pd.Series(ph.flight_factor(d["t_amb"], d["rain_mmph"], d["wind_kmh"], d["solar"]), index=d.index)
    f["flight_h24"] = r24(fl).sum() * 0.25
    f["out_sum24"] = r24(out).sum()
    f["out_per_fh"] = f["out_sum24"] / (f["flight_h24"] + 0.5)
    prev = f["out_per_fh"].shift(W24).rolling(2 * W24, min_periods=W24).mean()
    f["out_ratio3d"] = f["out_per_fh"] / (prev + 1.0)
    f["net_flux24"] = r24(inn - out).sum()
    f["out_max6"] = r6(d["out_pm"]).max()

    # ---------------- temperatura
    tb = d["t_brood_c"]
    f["tb"] = tb
    f["tb_mean24"] = r24(tb).median()
    f["tb_std24"] = r24(tb).std()
    f["tb_max6"] = r6(tb).max()
    f["tb_min24"] = r24(tb).quantile(0.1)
    f["tb_delta3d"] = f["tb_mean24"] - f["tb_mean24"].shift(2 * W24)
    prior = strength_prior_from_traffic(f["out_per_fh"].values, f["w_slope3d"].values)
    f["strength_prior"] = prior
    # reserva de mel = peso mínimo do dia (forrageiras dentro) - tara - abelhas/cria/pólen estimados
    wmin24 = r24(w).min()
    extras = 1.5 + 5.0 * pd.Series(prior, index=d.index).rolling(W24, min_periods=1).median().fillna(1.0)
    f["reserve_est"] = wmin24 - tare_kg - extras
    f["reserve_slope3d"] = (wmin24 - wmin24.shift(2 * W24)) / 2.0
    f["days_to_critical"] = [min(ph.days_until_critical(a, b), 60.0)
                             for a, b in zip(f["reserve_est"].values, f["reserve_slope3d"].values)]
    strength, shade = _calib_rolling(d["t_amb"].values, d["solar"].values, tb.values, prior)
    f["strength_est"] = strength
    f["shade_est"] = shade
    exp_tb = ph.expected_brood_temp(d["t_amb"].values, d["solar"].values, np.nan_to_num(strength, nan=1.0),
                                    np.nan_to_num(shade, nan=0.5))
    f["tb_expected"] = exp_tb
    f["tb_resid24"] = r24(tb - pd.Series(exp_tb, index=d.index)).median()
    sol_pk = d["fc_solar_pk_24h"] if "fc_solar_pk_24h" in d else pd.Series(0.9, index=d.index)
    st_ = np.nan_to_num(strength, nan=1.0)
    sh_ = np.nan_to_num(shade, nan=0.5)
    f["tb_fc_peak48"] = ph.expected_brood_temp(d["fc_tmax_48h"].values, sol_pk.values, st_, sh_)
    f["tb_fc_peak24"] = ph.expected_brood_temp(d["fc_tmax_24h"].values, sol_pk.values, st_, sh_)
    f["heat_margin_fc"] = ph.T_STRESS_HOT - f["tb_fc_peak48"]
    f["th_mean24"] = r24(d["t_hive_c"]).mean()
    f["rh_mean24"] = r24(d["rh_hive"]).mean()
    f["rh_delta3d"] = f["rh_mean24"] - f["rh_mean24"].shift(2 * W24)

    # ---------------- acústica
    fd = d["f_dom_hz"]
    f["fdom_med24"] = r24(fd).median()
    f["fdom_delta3d"] = f["fdom_med24"] - f["fdom_med24"].shift(2 * W24)
    pr = d["piping_ratio"].clip(upper=10)
    f["pip_med24"] = r24(pr).median()
    f["pip_mean24"] = r24(pr).mean()
    f["pip_p90_24"] = r24(pr).quantile(0.9)
    f["pip_delta3d"] = f["pip_med24"] - f["pip_med24"].shift(2 * W24)
    f["pip_bursts24"] = r24((pr > 0.3).astype(float)).sum()
    f["b500_mean24"] = r24(d["band_500_600"]).mean()
    f["b300_mean24"] = r24(d["band_300_400"]).mean()
    f["rms_med24"] = r24(d["snd_rms"]).median()
    f["rms_delta3d"] = f["rms_med24"] - f["rms_med24"].shift(2 * W24)

    # ---------------- vibração
    f["vib_med24"] = r24(d["vib_rms_mg"]).median()
    f["tilt_max6"] = r6(d["tilt_deg"]).max()

    # ---------------- clima
    f["t_amb"] = d["t_amb"]
    f["t_amb_max24"] = r24(d["t_amb"]).max()
    f["rain24"] = r24(d["rain_mmph"]).sum() * 0.25
    f["fc_tmax_24h"] = d["fc_tmax_24h"]
    f["fc_tmax_48h"] = d["fc_tmax_48h"]
    f["fc_rain_24h"] = d["fc_rain_24h"]

    # ---------------- manejo (registro do apicultor)
    f["manage_recent"] = 0.0
    if log is not None and len(log):
        for t in pd.to_datetime(log["ts"], utc=True):
            sel = (f.index >= t - pd.Timedelta(hours=1)) & (f.index <= t + pd.Timedelta(hours=24))
            f.loc[sel, "manage_recent"] = 1.0
    return f[FEATURES + EXTRA]


def make_labels(index: pd.DatetimeIndex, events: pd.DataFrame) -> pd.DataFrame:
    """Rótulos por instante para cada tipo de evento + máscaras de períodos ambíguos.

    - swarm:   positivo de [início da pré-enxameação, saída do enxame); pós-enxame mascarado 3 dias
    - heat:    positivo de [ref - 48 h, fim do episódio]  (antecipável pela previsão do tempo)
    - food:    positivo de [ref - 72 h, fim do episódio]  (antecipável pela tendência de reservas)
    - queen:   positivo a partir de ref + 12 h (assinatura acústica estabelecida)
    """
    y = pd.DataFrame(0, index=index, columns=["y_swarm", "y_heat", "y_food", "y_queen"], dtype=int)
    mask = pd.DataFrame(True, index=index, columns=y.columns)
    for _, e in events.iterrows():
        if e.kind == "swarm":
            y.loc[(index >= e.onset) & (index < e.ref), "y_swarm"] = 1
            mask.loc[(index >= e.ref) & (index < e.ref + pd.Timedelta(days=3)), "y_swarm"] = False
            mask.loc[(index >= e.onset - pd.Timedelta(days=1)) & (index < e.onset), "y_swarm"] = False
        elif e.kind == "heat_stress":
            y.loc[(index >= e.ref - pd.Timedelta(hours=48)) & (index <= e.end), "y_heat"] = 1
        elif e.kind == "food_stress":
            y.loc[(index >= e.ref - pd.Timedelta(hours=72)) & (index <= e.end), "y_food"] = 1
            mask.loc[(index >= e.ref - pd.Timedelta(hours=120)) & (index < e.ref - pd.Timedelta(hours=72)),
                     "y_food"] = False
        elif e.kind == "queen_loss":
            y.loc[index >= e.ref + pd.Timedelta(hours=12), "y_queen"] = 1
            mask.loc[(index >= e.ref) & (index < e.ref + pd.Timedelta(hours=12)), "y_queen"] = False
    return y.join(mask.add_prefix("m_"))
