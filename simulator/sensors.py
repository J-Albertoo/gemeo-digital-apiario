"""Modelos dos sensores do nó ESP32 (o mesmo processamento do firmware).

Converte a verdade de campo da colônia em leituras com ruído, quantização e deriva:

| Sensor (firmware)        | Grandeza                     | Modelo de erro                                   |
|--------------------------|------------------------------|--------------------------------------------------|
| Célula de carga + HX711  | peso total (kg)              | calibração ±1%, deriva lenta, coef. térmico, 10 g |
| DS18B20 (sonda na cria)  | temperatura do ninho (°C)    | offset, ruído, resolução de 0,0625 °C             |
| DHT22 (sob a tampa)      | temperatura e umidade do ar  | ±0,2 °C / ±1,5 %UR, resolução 0,1                 |
| Microfone (ADC + FFT)    | zumbido: freq. dominante,    | síntese do sinal + FFT de 512 pontos a 2 kHz,     |
|                          | energia por banda, piping    | idêntico ao firmware (janela de Hann)             |
| MPU6050                  | vibração RMS e inclinação    | ruído branco                                      |
| Barreiras IR no alvado   | entradas/saídas por minuto   | contagem de Poisson, eficiência de 93%            |
"""
from __future__ import annotations

import numpy as np
import pandas as pd

FS_HZ = 2000
N_FFT = 512
BAND_EDGES = (100, 200, 300, 400, 500, 600)
BAND_NAMES = ["band_100_200", "band_200_300", "band_300_400", "band_400_500", "band_500_600"]


def synth_audio(f0, a_hum, a_pipe, noise, rng, f_pipe=None):
    """Sintetiza janelas de áudio [m, N_FFT] do zumbido da colônia."""
    f0 = np.atleast_1d(np.asarray(f0, float))
    m = len(f0)
    a_hum = np.broadcast_to(np.asarray(a_hum, float), (m,))
    a_pipe = np.broadcast_to(np.asarray(a_pipe, float), (m,))
    noise = np.broadcast_to(np.asarray(noise, float), (m,))
    if f_pipe is None:
        f_pipe = rng.uniform(410, 490, m)
    t = np.arange(N_FFT) / FS_HZ
    ph = rng.uniform(0, 2 * np.pi, (m, 4))
    x = a_hum[:, None] * (np.sin(2 * np.pi * f0[:, None] * t + ph[:, :1])
                          + 0.30 * np.sin(2 * np.pi * 2 * f0[:, None] * t + ph[:, 1:2])
                          + 0.12 * np.sin(2 * np.pi * 3 * f0[:, None] * t + ph[:, 2:3]))
    x += a_pipe[:, None] * np.sin(2 * np.pi * np.asarray(f_pipe)[:, None] * t + ph[:, 3:4])
    x += noise[:, None] * rng.standard_normal((m, N_FFT))
    return x


def spectral_features(x: np.ndarray) -> dict:
    """FFT + features espectrais (mesmo algoritmo do firmware em src/acoustic.h)."""
    x = np.atleast_2d(x)
    x = x - x.mean(axis=1, keepdims=True)
    rms = np.sqrt(np.mean(x ** 2, axis=1))
    w = np.hanning(N_FFT)
    X = np.fft.rfft(x * w, axis=1)
    P = np.abs(X) ** 2
    freqs = np.fft.rfftfreq(N_FFT, 1 / FS_HZ)
    bands = []
    for lo, hi in zip(BAND_EDGES[:-1], BAND_EDGES[1:]):
        sel = (freqs >= lo) & (freqs < hi)
        bands.append(P[:, sel].sum(axis=1))
    bands = np.stack(bands, axis=1)
    total = bands.sum(axis=1, keepdims=True) + 1e-12
    frac = bands / total
    sel = (freqs >= BAND_EDGES[0]) & (freqs < BAND_EDGES[-1])
    idx0 = np.where(sel)[0][0]
    k = np.argmax(P[:, sel], axis=1) + idx0
    # interpolação parabólica do pico
    k = np.clip(k, 1, P.shape[1] - 2)
    a, b, c = P[np.arange(len(k)), k - 1], P[np.arange(len(k)), k], P[np.arange(len(k)), k + 1]
    denom = a - 2 * b + c
    delta = np.where(np.abs(denom) > 1e-12, 0.5 * (a - c) / denom, 0.0)
    f_dom = (k + np.clip(delta, -0.5, 0.5)) * FS_HZ / N_FFT
    piping = bands[:, 3] / (bands[:, 1] + 1e-12)
    out = {"f_dom_hz": f_dom, "snd_rms": rms, "piping_ratio": piping}
    for i, name in enumerate(BAND_NAMES):
        out[name] = frac[:, i]
    return out


def acoustic_from_truth(f0, a_hum, a_pipe, noise, rng, chunk=20000) -> pd.DataFrame:
    f0 = np.asarray(f0, float)
    parts = []
    for s in range(0, len(f0), chunk):
        sl = slice(s, s + chunk)
        x = synth_audio(f0[sl], np.asarray(a_hum)[sl], np.asarray(a_pipe)[sl], np.asarray(noise)[sl], rng)
        parts.append(pd.DataFrame(spectral_features(x)))
    return pd.concat(parts, ignore_index=True)


class SensorNode:
    """Estado por colmeia dos sensores (deriva da balança, offsets) para geração contínua."""

    def __init__(self, n: int, rng: np.random.Generator, cal_err=None, tb_offset=None):
        self.rng = rng
        self.n = n
        self.cal_err = rng.normal(0, 0.006, n) if cal_err is None else np.asarray(cal_err)
        self.tb_offset = rng.normal(0, 0.12, n) if tb_offset is None else np.asarray(tb_offset)
        self.drift = np.zeros(n)
        self.tilt = np.abs(rng.normal(0.9, 0.5, n))
        self.seq = np.zeros(n, int)

    def read(self, s: dict) -> dict:
        """Gera uma leitura para todas as colmeias a partir de um passo da simulação."""
        rng = self.rng
        n = self.n
        self.drift += rng.normal(0, 0.0025, n)
        w = s["weight"] * (1 + self.cal_err) + self.drift + 0.010 * (s["t_amb"] - 20) + rng.normal(0, 0.012, n)
        tb = np.round((s["t_brood"] + self.tb_offset + rng.normal(0, 0.04, n)) / 0.0625) * 0.0625
        th = np.round(s["t_hive"] + rng.normal(0, 0.15, n), 1)
        rh = np.round(np.clip(s["rh_hive"] + rng.normal(0, 1.2, n), 0, 100), 1)
        ac = spectral_features(synth_audio(s["f0"], s["a_hum"], s["a_pipe"], s["noise"], rng))
        eff = 0.93
        in_pm = rng.poisson(np.maximum(s["in_cnt"], 0) * eff) / 15.0
        out_pm = rng.poisson(np.maximum(s["out_cnt"], 0) * eff) / 15.0
        vib = 1.5 + 45 * s["a_hum"] + 70 * s["a_pipe"] + s["vib_extra"] + np.abs(rng.normal(0, 0.6, n))
        tilt = self.tilt + np.abs(rng.normal(0, 0.15, n)) + 0.08 * s["vib_extra"]
        self.seq += 1
        return {
            "weight_kg": np.round(w, 2), "t_brood_c": tb, "t_hive_c": th, "rh_hive": rh,
            "f_dom_hz": np.round(ac["f_dom_hz"], 1), "snd_rms": np.round(ac["snd_rms"], 4),
            "piping_ratio": np.round(ac["piping_ratio"], 4),
            **{b: np.round(ac[b], 4) for b in BAND_NAMES},
            "vib_rms_mg": np.round(vib, 2), "tilt_deg": np.round(tilt, 2),
            "in_pm": np.round(in_pm, 1), "out_pm": np.round(out_pm, 1),
        }


def to_payload(hive: str, k: int, reading: dict, ts: pd.Timestamp, seq: int, fan: bool, rssi: int,
               src: str = "virtual") -> dict:
    """Monta o JSON de telemetria v1 (mesmo esquema publicado pelo firmware do ESP32)."""
    r = {key: float(v[k]) for key, v in reading.items()}
    return {
        "v": 1, "hive": hive, "seq": int(seq), "ts": int(ts.timestamp()), "src": src,
        "weight_kg": r["weight_kg"], "t_brood_c": r["t_brood_c"], "t_hive_c": r["t_hive_c"],
        "rh_hive": r["rh_hive"],
        "sound": {"f_dom_hz": r["f_dom_hz"], "rms": r["snd_rms"], "piping_ratio": r["piping_ratio"],
                  "bands": [r[b] for b in BAND_NAMES]},
        "vib": {"rms_mg": r["vib_rms_mg"], "tilt_deg": r["tilt_deg"]},
        "traffic": {"in_pm": r["in_pm"], "out_pm": r["out_pm"]},
        "fan": bool(fan), "rssi": int(rssi),
    }
