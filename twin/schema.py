"""Contrato de dados MQTT (telemetria v1) e validação de qualidade.

Exemplo de payload publicado pelo ESP32 em  apiario/v1/<apiario>/<colmeia>/telemetry :

{
  "v": 1, "hive": "colmeia-esp32", "seq": 42, "ts": 0, "uptime_s": 420, "src": "esp32",
  "weight_kg": 47.31, "t_brood_c": 34.56, "t_hive_c": 31.2, "rh_hive": 58.4,
  "sound": {"f_dom_hz": 236.7, "rms": 0.12, "piping_ratio": 0.08,
            "bands": [0.01, 0.88, 0.01, 0.09, 0.01]},
  "vib": {"rms_mg": 9.4, "tilt_deg": 1.1},
  "traffic": {"in_pm": 41.0, "out_pm": 44.0},
  "fan": false, "rssi": -61
}
"""
from __future__ import annotations

import math

from pydantic import BaseModel, Field

BAND_NAMES = ["band_100_200", "band_200_300", "band_300_400", "band_400_500", "band_500_600"]

# faixas plausíveis por sensor: fora disso é falha de sensor (ex.: DS18B20 desconectado = -127)
VALID_RANGES = {
    "weight_kg": (0.0, 250.0), "t_brood_c": (-10.0, 60.0), "t_hive_c": (-10.0, 65.0),
    "rh_hive": (0.0, 100.0), "f_dom_hz": (0.0, 1000.0), "in_pm": (0.0, 5000.0), "out_pm": (0.0, 5000.0),
}


class Sound(BaseModel):
    f_dom_hz: float | None = None
    rms: float | None = None
    piping_ratio: float | None = None
    bands: list[float] | None = None


class Vib(BaseModel):
    rms_mg: float | None = None
    tilt_deg: float | None = None


class Traffic(BaseModel):
    in_pm: float | None = None
    out_pm: float | None = None


class Telemetry(BaseModel):
    v: int = 1
    hive: str | None = None
    seq: int | None = None
    ts: int | None = Field(default=None, description="epoch (s); 0/ausente = o gêmeo carimba com seu relógio")
    uptime_s: float | None = None
    src: str = "esp32"
    weight_kg: float | None = None
    t_brood_c: float | None = None
    t_hive_c: float | None = None
    rh_hive: float | None = None
    sound: Sound = Sound()
    vib: Vib = Vib()
    traffic: Traffic = Traffic()
    fan: bool | None = None
    rssi: int | None = None


def flatten(t: Telemetry) -> tuple[dict, list[str]]:
    """Achata o payload nas colunas usadas pelo modelo e retorna (valores, falhas de sensor)."""
    bands = (t.sound.bands or [None] * 5) + [None] * 5
    row = {
        "weight_kg": t.weight_kg, "t_brood_c": t.t_brood_c, "t_hive_c": t.t_hive_c, "rh_hive": t.rh_hive,
        "f_dom_hz": t.sound.f_dom_hz, "snd_rms": t.sound.rms, "piping_ratio": t.sound.piping_ratio,
        **{b: bands[i] for i, b in enumerate(BAND_NAMES)},
        "vib_rms_mg": t.vib.rms_mg, "tilt_deg": t.vib.tilt_deg,
        "in_pm": t.traffic.in_pm, "out_pm": t.traffic.out_pm,
        "fan": None if t.fan is None else float(t.fan), "rssi": t.rssi,
    }
    faults = []
    for k, (lo, hi) in VALID_RANGES.items():
        v = row.get(k)
        if v is None:
            continue
        if not (isinstance(v, (int, float)) and math.isfinite(v) and lo <= v <= hi):
            faults.append(k)
            row[k] = None
    return row, faults
