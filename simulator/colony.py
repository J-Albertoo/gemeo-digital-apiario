"""Simulador físico-biológico de um apiário (o "mundo real" do gêmeo digital).

Simula N colônias em paralelo (vetorizado em numpy) em passos de 15 minutos:

* População (Khoury et al. 2011/2013): cria (B) -> abelhas da colmeia (H) -> forrageiras (F)
  com recrutamento regulado por inibição social e pela disponibilidade de alimento.
* Forrageamento sub-diário: fração de forrageiras fora da colmeia depende de luz, temperatura,
  chuva e vento; isso cria o "vale do café da manhã" no peso e o tráfego no alvado.
* Balanço de massa: néctar entra, é desidratado (perda noturna de água), vira mel;
  consumo metabólico da colônia e da cria.
* Termorregulação do ninho de cria (setpoint 34,5 °C) com capacidade de aquecimento e
  resfriamento proporcional à força da colônia; ganho solar dependente do sombreamento.
* Assinatura acústica: zumbido fundamental (~200-280 Hz), harmônicos, "piping/tooting"
  de rainhas em 400-500 Hz (pré-enxameação), "rugido" de colônia órfã.

Eventos rotulados (verdade de campo para validação):
  swarm        enxameação (pré-enxameação de 3-7 dias antes da saída do enxame)
  heat_stress  estresse térmico (emerge de ondas de calor + colônia/sombreamento)
  food_stress  estresse alimentar (emerge de escassez de néctar + reservas baixas)
  queen_loss   perda da rainha (orfandade)
Eventos de manejo (registro do apicultor, ruído realista): inspection, harvest, feeding.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from models import physics as ph
from simulator.weather import STEP_MIN, STEPS_PER_DAY, ClimateParams, HeatWave, generate_weather

DT_D = STEP_MIN / (24 * 60)  # passo em dias
DT_H = STEP_MIN / 60


@dataclass
class Event:
    kind: str                      # swarm | queen_loss | dearth | heat_wave | inspection | harvest | feeding
    hive: int | None               # None = apiário inteiro
    start: pd.Timestamp
    end: pd.Timestamp | None = None
    params: dict = field(default_factory=dict)


@dataclass
class HiveConfig:
    name: str
    adults0: float = 30000
    brood0: float = 20000
    stores0: float = 14.0
    tare: float = 24.0
    shade: float = 0.5
    max_lay: float = 1700.0
    cal_err: float = 0.0        # erro de calibração da balança (fração)
    tb_offset: float = 0.0      # offset do DS18B20
    seed: int = 0


def nectar_profile(start: pd.Timestamp, days: int, rng: np.random.Generator) -> np.ndarray:
    """Disponibilidade de néctar (0..1) por passo: floradas = pulsos gaussianos sobre uma base."""
    n = days * STEPS_PER_DAY
    t_days = np.arange(n) / STEPS_PER_DAY
    prof = np.full(n, rng.uniform(0.06, 0.14))
    doy0 = start.dayofyear
    n_flows = rng.integers(3, 6)
    for _ in range(n_flows):
        # floradas concentradas na primavera (ago-dez, doy 213-350)
        center_doy = rng.uniform(220, 345)
        c = (center_doy - doy0) % 365
        if c > days + 30:
            c = rng.uniform(0, days)
        width = rng.uniform(7, 22)
        amp = rng.uniform(0.45, 1.0)
        prof += amp * np.exp(-0.5 * ((t_days - c) / width) ** 2)
    return np.clip(prof, 0, 1.1)


def lay_season(doy: float) -> float:
    """Postura relativa ao longo do ano (hemisfério sul: pico em out)."""
    return 0.6 + 0.4 * math.cos(2 * math.pi * (doy - 290) / 365.0)


class ApiarySim:
    """Simulação vetorizada de um apiário com várias colmeias e eventos."""

    def __init__(self, hives: list[HiveConfig], start: pd.Timestamp, days: int, seed: int = 0,
                 events: list[Event] | None = None, climate: ClimateParams | None = None,
                 weather: pd.DataFrame | None = None):
        self.hives = hives
        self.n = len(hives)
        self.start = pd.Timestamp(start).tz_convert("UTC") if pd.Timestamp(start).tzinfo else \
            pd.Timestamp(start).tz_localize("UTC")
        self.days = days
        self.rng = np.random.default_rng(seed)
        self.events: list[Event] = list(events or [])
        climate = climate or ClimateParams()
        climate.heat_waves = [HeatWave(e.start, (e.end - e.start).total_seconds() / 86400, e.params.get("intensity", 8))
                              for e in self.events if e.kind == "heat_wave"]
        self.weather = weather if weather is not None else generate_weather(self.start, days + 3, climate, seed)
        self.nectar = nectar_profile(self.start, days + 3, self.rng)
        self.i = 0
        n = self.n
        self.B = np.array([h.brood0 for h in hives], float)
        adults = np.array([h.adults0 for h in hives], float)
        self.F = adults * 0.27
        self.H = adults - self.F
        self.F_out = np.zeros(n)
        self.S = np.array([h.stores0 for h in hives], float)
        self.Nn = np.full(n, 0.3)
        self.P = np.full(n, 1.2)
        self.Tb = np.full(n, ph.T_SET)
        self.tare = np.array([h.tare for h in hives], float)
        self.shade = np.array([h.shade for h in hives], float)
        self.max_lay = np.array([h.max_lay for h in hives], float)
        self.queen = np.ones(n, bool)
        self.queen_resume = np.full(n, np.datetime64("NaT"), dtype="datetime64[ns]")
        self.fan = np.zeros(n, bool)
        self.manage_w = np.zeros(n)   # massa temporária (ex.: quadros fora durante inspeção)
        self.tilt = np.abs(self.rng.normal(0.8, 0.4, n))
        self.evap_rate = np.zeros(n)

    # ------------------------------------------------------------------ eventos
    def add_event(self, ev: Event):
        self.events.append(ev)
        if ev.kind == "heat_wave":
            self._apply_heat_wave(ev)
        if ev.kind == "dearth":
            pass  # aplicado dinamicamente em _modifiers

    def _apply_heat_wave(self, ev: Event):
        """Modifica o clima futuro (usado na injeção ao vivo)."""
        w = self.weather
        days = (ev.end - ev.start).total_seconds() / 86400
        dd = (w.index - ev.start).total_seconds().values / 86400.0
        shape = np.clip(np.minimum(dd + 1.0, days - dd + 0.5), 0, 1)
        shape = np.where((dd > -1) & (dd < days + 0.5), shape, 0)
        local_h = ((w.index.hour + w.index.minute / 60.0) - 3.0) % 24.0
        diurnal = 0.55 + 0.45 * np.clip(np.sin(np.pi * (local_h - 7) / 14), 0, 1)
        add = ev.params.get("intensity", 8) * shape * diurnal
        mask = w.index >= self.now
        w.loc[mask, "t_amb"] = (w.loc[mask, "t_amb"] + add[mask]).round(2)
        w.loc[mask, "rh_amb"] = np.clip(w.loc[mask, "rh_amb"] - 2.0 * add[mask], 10, 100).round(1)
        w.loc[mask & (shape > 0.3), "rain_mmph"] = 0.0

    @property
    def now(self) -> pd.Timestamp:
        return self.weather.index[self.i]

    def _modifiers(self, t: pd.Timestamp):
        n = self.n
        m = dict(lay=np.ones(n), forage=np.ones(n), tb=np.zeros(n), rh=np.zeros(n), f0=np.zeros(n),
                 amp=np.ones(n), pipe=np.zeros(n), noise=np.zeros(n), nectar=np.ones(n),
                 pre_swarm=np.zeros(n, bool), queenless=~self.queen.copy(), swarm_now=np.zeros(n, bool),
                 inspect=np.zeros(n, bool), vib=np.zeros(n))
        for ev in self.events:
            hs = range(n) if ev.hive is None else [ev.hive]
            if ev.kind == "swarm":
                t0, ts = ev.start, ev.end
                for h in hs:
                    if t0 <= t < ts:
                        r = (t - t0) / (ts - t0)
                        m["lay"][h] *= 1 - 0.75 * r
                        m["forage"][h] *= 1 - 0.38 * r
                        m["tb"][h] += 0.55 * r
                        m["rh"][h] += 4.5 * r
                        m["f0"][h] += 16 * r
                        m["amp"][h] *= 1 + 0.25 * r
                        m["pipe"][h] += 0.05 * r ** 1.4
                        m["pre_swarm"][h] = True
                        hrs_left = (ts - t).total_seconds() / 3600
                        if hrs_left < 72:
                            p = 0.10 + 0.40 * (1 - hrs_left / 72)
                            if self.rng.random() < p:
                                m["pipe"][h] += self.rng.uniform(0.04, 0.2)
                        if hrs_left <= 0.5:  # aquecimento pré-voo (Zacepins et al. 2016)
                            m["tb"][h] += self.rng.uniform(1.5, 3.4)
                            m["amp"][h] *= 1.8
                            m["f0"][h] += 40
                    elif ts <= t < ts + pd.Timedelta(minutes=STEP_MIN):
                        m["swarm_now"][h] = True
                    elif ts <= t < ts + pd.Timedelta(days=2.5):
                        if self.rng.random() < 0.25:  # rainhas virgens "tooting/quacking"
                            m["pipe"][h] += self.rng.uniform(0.03, 0.15)
            elif ev.kind == "dearth":
                if ev.start <= t < ev.end:
                    for h in hs:
                        m["nectar"][h] *= ev.params.get("level", 0.02)
            elif ev.kind == "queen_loss":
                for h in hs:
                    if t >= ev.start:
                        dd = (t - ev.start).total_seconds() / 86400
                        r = min(1.0, dd / 1.5)
                        m["f0"][h] += 32 * r
                        m["amp"][h] *= 1 + 0.6 * r
                        m["noise"][h] += 0.05 * r
                        m["queenless"][h] = True
            elif ev.kind == "inspection":
                for h in hs:
                    if ev.start <= t < ev.start + pd.Timedelta(minutes=30):
                        m["inspect"][h] = True
                        m["tb"][h] -= self.rng.uniform(1.5, 4.0)
                        m["amp"][h] *= 2.2
                        m["vib"][h] += 40
        return m

    def _apply_instant_events(self, t: pd.Timestamp, m: dict):
        for ev in self.events:
            if not (ev.start <= t < ev.start + pd.Timedelta(minutes=STEP_MIN)):
                continue
            hs = range(self.n) if ev.hive is None else [ev.hive]
            for h in hs:
                if ev.kind == "queen_loss":
                    self.queen[h] = False
                elif ev.kind == "harvest":
                    take = max(0.0, min(self.S[h] - 6.0, ev.params.get("kg", 10.0)))
                    self.S[h] -= take
                    ev.params["taken"] = round(take, 2)
                elif ev.kind == "feeding":
                    self.Nn[h] += ev.params.get("kg", 3.0)  # xarope, processado como néctar
        # saída do enxame (massa de abelhas + mel nos papos)
        swarm_out = np.zeros(self.n)
        for h in np.where(m["swarm_now"])[0]:
            frac = self.rng.uniform(0.5, 0.68)
            inside_f = self.F[h] - self.F_out[h]
            leave_h, leave_f = self.H[h] * frac, inside_f * frac
            self.H[h] -= leave_h
            self.F[h] -= leave_f
            n_sw = leave_h + leave_f
            self.S[h] = max(0.0, self.S[h] - n_sw * 35e-6)
            swarm_out[h] = n_sw
            # rainha velha parte; nova rainha começa a postura ~16-20 dias depois
            self.queen_resume[h] = np.datetime64((t + pd.Timedelta(days=float(self.rng.uniform(16, 20))))
                                                 .tz_localize(None))
        return swarm_out

    # ------------------------------------------------------------------ passo
    def step(self) -> dict:
        i = self.i
        t = self.weather.index[i]
        w = self.weather.iloc[i]
        t_amb, rh_amb, rain, wind, solar = (float(w.t_amb), float(w.rh_amb), float(w.rain_mmph),
                                            float(w.wind_kmh), float(w.solar))
        m = self._modifiers(t)
        swarm_out = self._apply_instant_events(t, m)
        rng = self.rng

        flight = float(ph.flight_factor(t_amb, rain, wind, solar))
        nectar = self.nectar[i] * m["nectar"]
        N = self.H + self.F
        strength = N / 30000.0
        brood_present = self.B > 1500

        # ---------- população (taxas por dia)
        starving = np.clip(1 - self.S / 1.0, 0, 1)
        food_factor = np.sqrt(np.clip(self.S / 6.0, 0, 1)) * (0.75 + 0.25 * np.clip(nectar, 0, 1))
        queen_lay = self.queen.astype(float)
        tnow64 = np.datetime64(t.tz_localize(None))
        has_resume = ~np.isnat(self.queen_resume)
        waiting = has_resume & (tnow64 < self.queen_resume)
        queen_lay = np.where(waiting, 0.0, queen_lay)
        ramp_after = has_resume & (tnow64 >= self.queen_resume)
        if ramp_after.any():
            days_since = (tnow64 - self.queen_resume[ramp_after]).astype("timedelta64[s]").astype(float) / 86400
            queen_lay[ramp_after] = np.clip(days_since / 7.0, 0.1, 1.0) * self.queen[ramp_after]
        congestion = np.clip((N + self.B) / 70000.0, 0, 2)
        space = np.clip(1.25 - 0.5 * congestion, 0.3, 1.0)
        eggs = self.max_lay * lay_season(t.dayofyear) * food_factor * queen_lay * m["lay"] * space
        maturation = self.B / 21.0
        heat_bad = np.clip((self.Tb - 36.0) / 2.0, 0, 1)
        cold_bad = np.clip((32.0 - self.Tb) / 3.0, 0, 1) * brood_present
        brood_mort = self.B * (0.008 + 0.25 * np.maximum(heat_bad, cold_bad) + 0.30 * starving)
        self.B = np.maximum(0, self.B + (eggs - maturation - brood_mort) * DT_D)
        R = np.clip(0.25 - 0.75 * self.F / np.maximum(N, 1), 0, None) + 0.15 * (1 - np.clip(food_factor, 0, 1))
        m_h = 0.015 * (1 + 2 * starving)
        m_f = 0.11 * (1 + 2 * starving + 0.6 * heat_bad)
        dH = maturation - R * self.H - m_h * self.H
        dF = R * self.H - m_f * self.F
        self.H = np.maximum(50, self.H + dH * DT_D)
        self.F = np.maximum(0, self.F + dF * DT_D)

        # ---------- forrageamento (sub-diário)
        f_target = self.F * 0.55 * flight * m["forage"] * (0.35 + 0.65 * np.clip(nectar + 0.15, 0, 1))
        f_new = self.F_out + (f_target - self.F_out) * (1 - math.exp(-DT_H / 0.5))
        f_new = np.minimum(f_new, self.F)
        trips = f_new / 0.6 * DT_H
        out_cnt = trips + np.clip(f_new - self.F_out, 0, None) + swarm_out
        in_cnt = trips + np.clip(self.F_out - f_new, 0, None)
        # forrageiras perdidas no campo (mortalidade já contabilizada em m_f)
        self.F_out = f_new

        nectar_in = in_cnt * 0.032e-3 * np.clip(nectar, 0, 1.1)
        # ~1,5 mg de pólen por viagem em média; coleta cai quando o estoque (~3 kg) está cheio
        pollen_in = in_cnt * 0.0015e-3 * np.clip(nectar + 0.3, 0, 1) * np.clip((3.0 - self.P) / 2.0, 0, 1)
        self.Nn += nectar_in
        self.P += pollen_in

        # ---------- processamento e consumo (kg)
        k_evap = 0.9 * (1 + 0.02 * (t_amb - 25))
        evap = self.Nn * np.clip(k_evap, 0.3, 1.5) * DT_D
        self.Nn -= evap
        self.S += 0.5 * evap                 # metade da massa do néctar vira mel
        self.evap_rate = 0.5 * evap / DT_D   # kg/dia de água evaporada
        cons = (N * 5.0e-6 + self.B * 9e-6 + N * 2.0e-6 * max(0.0, 18 - t_amb) / 10
                + N * 1.5e-6 * max(0.0, t_amb - 33) / 5) * DT_D
        from_nectar = np.minimum(self.Nn, cons * 0.5)
        self.Nn -= from_nectar
        self.S = self.S - (cons - from_nectar)
        self.S = np.maximum(self.S, 0.0)
        self.P = np.maximum(0.1, self.P - (self.B * 6.0e-6 + N * 0.4e-6) * DT_D)  # larvas + nutrizes

        # ---------- termorregulação
        tp = ph.passive_hive_temp(t_amb, solar, self.shade) - 1.5 * self.fan
        water = np.clip(0.55 + 0.6 * flight, 0.55, 1.0)
        eff_strength = strength * (1 - 0.5 * starving) * (1 + 0.45 * self.fan)
        teq, margin = ph.brood_temp_equilibrium(tp, eff_strength, brood_present, water)
        teq = teq + m["tb"]
        noise_sd = 0.08 + 0.3 * (1 - margin) + 0.25 * m["queenless"] + 0.3 * (~brood_present)
        alpha = 1 - math.exp(-DT_H / 1.2)
        self.Tb = self.Tb + (teq - self.Tb) * alpha + rng.normal(0, 1, self.n) * noise_sd * 0.35
        if m["inspect"].any():  # tampa aberta: queda rápida
            self.Tb = np.where(m["inspect"], self.Tb + m["tb"] * 0.5, self.Tb)
        t_hive = t_amb + 0.62 * (self.Tb - t_amb) + 1.8 * solar * (1 - self.shade)
        cooling_effort = np.clip((tp - ph.T_SET) / np.maximum(ph.cool_capacity(eff_strength), 0.1), 0, 1.5)
        rh_hive = (50 + 9 * np.tanh(self.evap_rate / 1.0) + 0.22 * (rh_amb - 60) + m["rh"]
                   + 7 * cooling_effort * (rh_amb < 60) + rng.normal(0, 0.8, self.n))
        rh_hive = np.clip(rh_hive, 25, 95)

        # ---------- acústica
        activity = 0.6 + 0.4 * flight + 0.5 * np.clip(cooling_effort, 0, 1) + 0.25 * np.tanh(self.evap_rate)
        f0 = 222 + 1.1 * (t_hive - 30) + 10 * np.clip(cooling_effort, 0, 1) + m["f0"] + rng.normal(0, 2.5, self.n)
        a_hum = (0.08 + 0.22 * np.clip(N / 40000, 0, 1.5)) * activity * m["amp"]
        a_pipe = m["pipe"] * (0.6 + 0.4 * np.clip(N / 40000, 0, 1.5))
        noise = 0.012 + 0.01 * min(rain, 6.0) + 0.002 * wind / 10 + m["noise"]

        weight = (self.tare + self.S + self.Nn + self.P + (self.H + self.F - self.F_out) * ph.BEE_MASS_KG
                  + self.B * ph.BROOD_MASS_KG)
        if m["inspect"].any():
            weight = weight - m["inspect"] * rng.uniform(2.0, 5.0, self.n)  # quadros fora da caixa
        self.i += 1
        return {
            "ts": t, "t_amb": t_amb, "rh_amb": rh_amb, "rain_mmph": rain, "wind_kmh": wind, "solar": solar,
            "flight": flight, "nectar": nectar, "brood": self.B.copy(), "hive_bees": self.H.copy(),
            "foragers": self.F.copy(), "foragers_out": self.F_out.copy(), "stores": self.S.copy(),
            "unripe": self.Nn.copy(), "weight": weight, "t_brood": self.Tb.copy(), "t_hive": t_hive,
            "rh_hive": rh_hive, "f0": f0, "a_hum": a_hum, "a_pipe": a_pipe, "noise": np.full(self.n, noise)
            if np.isscalar(noise) else noise, "in_cnt": in_cnt, "out_cnt": out_cnt,
            "pre_swarm": m["pre_swarm"], "queenless": m["queenless"], "swarm_now": m["swarm_now"],
            "inspect": m["inspect"], "vib_extra": m["vib"], "fan": self.fan.copy(), "margin": margin,
        }

    def run(self) -> pd.DataFrame:
        """Executa toda a simulação e devolve a verdade de campo em formato longo."""
        total = self.days * STEPS_PER_DAY
        cols: dict[str, list] = {c: [] for c in TRUTH_COLS}
        ts = []
        for _ in range(total):
            s = self.step()
            ts.append(s["ts"])
            for c in TRUTH_COLS:
                v = s[c]
                cols[c].append(v if isinstance(v, np.ndarray) else np.full(self.n, v))
        names = np.array([h.name for h in self.hives])
        out = {"hive": np.repeat(names, total), "ts": np.tile(np.array(ts, dtype=object), self.n)}
        for c in TRUTH_COLS:
            arr = np.stack(cols[c])            # [steps, n]
            out[c] = arr.T.reshape(-1)         # ordem: colmeia, tempo
        df = pd.DataFrame(out)
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        return df


TRUTH_COLS = ["t_amb", "rh_amb", "rain_mmph", "wind_kmh", "solar", "flight", "nectar", "brood", "hive_bees",
              "foragers", "foragers_out", "stores", "unripe", "weight", "t_brood", "t_hive", "rh_hive", "f0",
              "a_hum", "a_pipe", "noise", "in_cnt", "out_cnt", "pre_swarm", "queenless", "swarm_now",
              "inspect", "vib_extra", "fan", "margin"]
