"""Monta a tabela de features + rótulos a partir de um dataset sintético (com cache)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from models.features import WEATHER_COLS, compute_features, make_labels

STRIDE = 4  # avalia o modelo a cada 1 h (4 leituras de 15 min)


def load_dataset(d: Path) -> dict:
    d = Path(d)
    return dict(
        telemetry=pd.read_parquet(d / "telemetry.parquet"),
        weather=pd.read_parquet(d / "weather.parquet"),
        events=pd.read_csv(d / "events.csv", parse_dates=["onset", "ref", "end"]),
        log=pd.read_csv(d / "beekeeper_log.csv", parse_dates=["ts"]),
        meta=json.loads((d / "meta.json").read_text(encoding="utf-8")),
        truth=pd.read_parquet(d / "truth.parquet") if (d / "truth.parquet").exists() else None,
    )


def hive_frame(tel: pd.DataFrame, weather: pd.DataFrame, hive: str, apiary: str) -> pd.DataFrame:
    g = tel[tel.hive == hive].set_index("ts").drop(columns=["hive", "apiary"], errors="ignore")
    w = weather[weather.apiary == apiary].set_index("ts")[WEATHER_COLS]
    return g.join(w, how="outer")


def build_table(d: Path, force=False, verbose=True) -> pd.DataFrame:
    d = Path(d)
    cache = d / "features.parquet"
    if cache.exists() and not force:
        return pd.read_parquet(cache)
    ds = load_dataset(d)
    tel, wea, ev, log = ds["telemetry"], ds["weather"], ds["events"], ds["log"]
    for c in ("onset", "ref", "end"):
        ev[c] = pd.to_datetime(ev[c], utc=True)
    log["ts"] = pd.to_datetime(log["ts"], utc=True)
    rng = np.random.default_rng(123)
    tare_cfg = {}
    for m in ds["meta"]:
        for h in m["hives"]:
            # tara configurada pelo apicultor (pesou a caixa vazia) com erro de ±1 kg
            tare_cfg[h["name"]] = h["tare"] + rng.normal(0, 1.0)
    parts = []
    for (apiary, hive), _ in tel.groupby(["apiary", "hive"]):
        df = hive_frame(tel, wea, hive, apiary)
        f = compute_features(df, tare_kg=tare_cfg[hive], log=log[log.hive == hive])
        y = make_labels(f.index, ev[ev.hive == hive])
        t = f.join(y).iloc[::STRIDE].copy()
        t["hive"] = hive
        t["apiary"] = apiary
        parts.append(t)
        if verbose:
            print(f"  features {hive}: {len(t)} linhas", end="\r")
    out = pd.concat(parts)
    out.index.name = "ts"
    out = out.reset_index()
    out.to_parquet(cache, index=False)
    if verbose:
        print(f"\n  tabela: {len(out)} linhas x {out.shape[1]} colunas -> {cache}")
    return out
