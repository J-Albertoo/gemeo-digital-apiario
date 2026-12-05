"""Gerador do conjunto de dados sintético rotulado.

Cada "apiário" é uma simulação independente (clima, floradas e colmeias próprias) com
eventos sorteados. O resultado é salvo em data/synthetic/<nome>/:

  telemetry.parquet   leituras dos sensores (o que o gêmeo enxerga), 15 em 15 min
  weather.parquet     clima observado + resumo da previsão do tempo
  truth.parquet       estado verdadeiro da colônia (só para validação/diagnóstico)
  events.csv          eventos rotulados (tipo, colmeia, início do processo, referência, fim)
  beekeeper_log.csv   registro de manejo do apicultor (inspeções, colheitas, alimentação)

Uso:
  python -m simulator.dataset --apiaries 8 --days 120 --seed 1 --out data/synthetic/train
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from models import physics as ph
from simulator.colony import ApiarySim, Event, HiveConfig
from simulator.sensors import SensorNode
from simulator.weather import STEPS_PER_DAY, forecast_features

TELEMETRY_COLS = ["weight_kg", "t_brood_c", "t_hive_c", "rh_hive", "f_dom_hz", "snd_rms", "piping_ratio",
                  "band_100_200", "band_200_300", "band_300_400", "band_400_500", "band_500_600",
                  "vib_rms_mg", "tilt_deg", "in_pm", "out_pm"]


def random_hives(rng: np.random.Generator, n: int, prefix: str) -> list[HiveConfig]:
    hives = []
    for k in range(n):
        adults = float(rng.choice([rng.uniform(9000, 18000), rng.uniform(18000, 30000), rng.uniform(28000, 42000)],
                                  p=[0.2, 0.4, 0.4]))
        stores = float(rng.choice([rng.uniform(4.5, 8.0), rng.uniform(8.0, 22.0)], p=[0.45, 0.55]))
        hives.append(HiveConfig(
            name=f"{prefix}-c{k + 1:02d}", adults0=adults, brood0=adults * rng.uniform(0.5, 0.9),
            stores0=stores, tare=float(rng.uniform(20, 28)), shade=float(rng.uniform(0.0, 0.9)),
            max_lay=float(rng.uniform(1300, 2000)), seed=int(rng.integers(1e9))))
    return hives


def random_events(rng, hives: list[HiveConfig], start: pd.Timestamp, days: int) -> list[Event]:
    evs: list[Event] = []
    D = pd.Timedelta
    busy = {k: [] for k in range(len(hives))}

    def free(k, a, b):
        return all(b <= x or a >= y for x, y in busy[k])

    # enxameação: colônias fortes, 1 por colmeia no máximo
    for k, h in enumerate(hives):
        if h.adults0 > 24000 and rng.random() < 0.55:
            pre = rng.uniform(3, 7)
            ts = start + D(days=float(rng.uniform(12, days - 6)))
            ts = (ts.floor("D") + D(hours=float(rng.uniform(13, 18)))).floor("15min")  # saída ~10-15h local
            t0 = ts - D(days=float(pre))
            if free(k, t0 - D(days=2), ts + D(days=5)):
                evs.append(Event("swarm", k, t0, ts))
                busy[k].append((t0 - D(days=2), ts + D(days=5)))
    # perda de rainha
    for k in range(len(hives)):
        if rng.random() < 0.12:
            tq = start + D(days=float(rng.uniform(10, days - 15)))
            if free(k, tq - D(days=3), tq + D(days=20)):
                evs.append(Event("queen_loss", k, tq.floor("15min")))
                busy[k].append((tq - D(days=3), tq + D(days=20)))
    # ondas de calor (apiário inteiro)
    for _ in range(rng.choice([0, 1, 2], p=[0.25, 0.5, 0.25])):
        a = start + D(days=float(rng.uniform(8, days - 8)))
        evs.append(Event("heat_wave", None, a.floor("D"), a.floor("D") + D(days=float(rng.uniform(2, 5))),
                         {"intensity": float(rng.uniform(6.5, 11.0))}))
    # escassez de néctar (apiário inteiro)
    if rng.random() < 0.8:
        a = start + D(days=float(rng.uniform(*((15, days - 35) if days > 50 else (0.2 * days, 0.5 * days)))))
        evs.append(Event("dearth", None, a, a + D(days=float(rng.uniform(25, 45))),
                         {"level": float(rng.uniform(0.0, 0.05))}))
    # manejo do apicultor
    for k in range(len(hives)):
        t = start + D(days=float(rng.uniform(3, 12)))
        while t < start + D(days=days):
            hh = float(rng.uniform(9, 15))
            evs.append(Event("inspection", k, (t.floor("D") + D(hours=hh + 3)).floor("15min")))
            t += D(days=float(rng.uniform(9, 16)))
        if rng.random() < 0.3:
            th = start + D(days=float(rng.uniform(30, days - 5)))
            evs.append(Event("harvest", k, (th.floor("D") + D(hours=14)), params={"kg": float(rng.uniform(8, 15))}))
        if rng.random() < 0.25:
            tf = start + D(days=float(rng.uniform(5, days - 5)))
            evs.append(Event("feeding", k, (tf.floor("D") + D(hours=20)), params={"kg": float(rng.uniform(2, 4))}))
    return evs


def label_events(truth: pd.DataFrame, events: list[Event], hives: list[HiveConfig]) -> pd.DataFrame:
    """Deriva os eventos de referência (verdade de campo) a partir da simulação."""
    rows = []
    names = [h.name for h in hives]
    for ev in events:
        if ev.kind == "swarm":
            rows.append(dict(kind="swarm", hive=names[ev.hive], onset=ev.start, ref=ev.end,
                             end=ev.end + pd.Timedelta(hours=1)))
        elif ev.kind == "queen_loss":
            rows.append(dict(kind="queen_loss", hive=names[ev.hive], onset=ev.start, ref=ev.start,
                             end=truth["ts"].max()))
    for hive, g in truth.groupby("hive"):
        g = g.sort_values("ts")
        ts = g["ts"].dt.tz_convert(None).to_numpy() if g["ts"].dt.tz is not None else g["ts"].to_numpy()
        # estresse térmico: ninho > 36 °C por >= 1 h
        hot = (g["t_brood"].values > ph.T_STRESS_HOT).astype(int)
        run = np.convolve(hot, np.ones(4, int), mode="full")[:len(hot)] >= 4
        last_end = None
        k = 0
        while k < len(run):
            if run[k]:
                s = k - 3
                e = k
                while e + 1 < len(hot) and hot[e + 1]:
                    e += 1
                if last_end is None or (ts[s] - last_end) > np.timedelta64(24, "h"):
                    rows.append(dict(kind="heat_stress", hive=hive, onset=pd.Timestamp(ts[s]), ref=pd.Timestamp(ts[s]),
                                     end=pd.Timestamp(ts[e])))
                else:
                    rows[-1]["end"] = pd.Timestamp(ts[e])
                last_end = ts[e]
                k = e + 1
            else:
                k += 1
        # estresse alimentar: reserva cruza o nível crítico (com >= 72 h acima antes)
        st = g["stores"].values
        above = st >= ph.STORES_CRITICAL_KG
        k = 12 * 24
        while k < len(st):
            if not above[k] and above[k - 1] and above[max(0, k - 288):k].all():
                e = k
                while e + 1 < len(st) and st[e + 1] < ph.STORES_CRITICAL_KG + 1.0:
                    e += 1
                rows.append(dict(kind="food_stress", hive=hive, onset=pd.Timestamp(ts[k]), ref=pd.Timestamp(ts[k]),
                                 end=pd.Timestamp(ts[e])))
                k = e + 1
            else:
                k += 1
    df = pd.DataFrame(rows, columns=["kind", "hive", "onset", "ref", "end"])
    for c in ("onset", "ref", "end"):
        df[c] = pd.to_datetime(df[c], utc=True)
    return df.sort_values(["hive", "ref"]).reset_index(drop=True)


def simulate_apiary(name: str, seed: int, days: int = 120, n_hives: int | None = None,
                    start: pd.Timestamp | None = None) -> dict:
    rng = np.random.default_rng(seed)
    n_hives = n_hives or int(rng.integers(6, 9))
    if start is None:
        start = pd.Timestamp("2025-07-20", tz="UTC") + pd.Timedelta(days=int(rng.integers(0, 50)))
    hives = random_hives(rng, n_hives, name)
    events = random_events(rng, hives, start, days)
    sim = ApiarySim(hives, start, days, seed=seed, events=events)
    sensors = SensorNode(n_hives, np.random.default_rng(seed + 7))
    total = days * STEPS_PER_DAY
    truth_cols = ["weight", "stores", "unripe", "brood", "hive_bees", "foragers", "foragers_out", "t_brood", "t_hive",
                  "rh_hive", "f0", "a_pipe", "pre_swarm", "queenless", "swarm_now", "inspect", "margin", "nectar"]
    tel = {c: [] for c in TELEMETRY_COLS}
    tru = {c: [] for c in truth_cols}
    ts_list = []
    for _ in range(total):
        s = sim.step()
        r = sensors.read(s)
        ts_list.append(s["ts"])
        for c in TELEMETRY_COLS:
            tel[c].append(r[c])
        for c in truth_cols:
            v = s[c]
            tru[c].append(v if isinstance(v, np.ndarray) else np.full(n_hives, v))
    names = np.array([h.name for h in hives])
    ts_arr = pd.DatetimeIndex(ts_list)

    def long(d):
        ts_np = (ts_arr.tz_convert(None) if ts_arr.tz is not None else ts_arr).to_numpy()
        out = {"hive": np.repeat(names, total), "ts": np.tile(ts_np, n_hives)}
        for c, v in d.items():
            out[c] = np.stack(v).T.reshape(-1)
        df = pd.DataFrame(out)
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        return df

    telemetry = long(tel)
    truth = long(tru)
    # perda de pacotes (~1%) — o gêmeo precisa tolerar lacunas
    drop = rng.random(len(telemetry)) < 0.01
    telemetry = telemetry.loc[~drop].reset_index(drop=True)

    weather = sim.weather.iloc[:total].copy()
    weather = weather.join(forecast_features(sim.weather, seed=seed).iloc[:total])
    weather.index.name = "ts"
    labels = label_events(truth, events, hives)
    log_rows = [dict(hive=names[e.hive], ts=e.start, kind=e.kind, kg=e.params.get("taken", e.params.get("kg")))
                for e in events if e.kind in ("inspection", "harvest", "feeding")]
    blog = pd.DataFrame(log_rows, columns=["hive", "ts", "kind", "kg"]).sort_values("ts")
    meta = {"name": name, "seed": seed, "days": days, "start": str(start),
            "hives": [h.__dict__ for h in hives],
            "env_events": [dict(kind=e.kind, start=str(e.start), end=str(e.end), params=e.params)
                           for e in events if e.kind in ("heat_wave", "dearth")]}
    return dict(telemetry=telemetry, truth=truth, weather=weather, events=labels, log=blog, meta=meta)


def _sim_job(args):
    name, s, days = args
    return simulate_apiary(name, s, days)


def generate(out: Path, apiaries: int, days: int, seed: int, verbose=True, workers: int = 1):
    out.mkdir(parents=True, exist_ok=True)
    tel, tru, wea, evs, logs, metas = [], [], [], [], [], []
    jobs = [(f"ap{seed:02d}{a:02d}", seed * 1000 + a, days) for a in range(apiaries)]
    if workers > 1:  # apiários são independentes: paraleliza entre processos (resultado idêntico)
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_sim_job, jobs))
    else:
        results = (_sim_job(j) for j in jobs)
    for (name, _, _), r in zip(jobs, results):
        r["weather"]["apiary"] = name
        r["telemetry"]["apiary"] = name
        tel.append(r["telemetry"])
        tru.append(r["truth"])
        wea.append(r["weather"].reset_index())
        evs.append(r["events"])
        logs.append(r["log"])
        metas.append(r["meta"])
        if verbose:
            c = r["events"]["kind"].value_counts().to_dict()
            print(f"  {name}: {len(r['meta']['hives'])} colmeias, eventos={c}")
    pd.concat(tel, ignore_index=True).to_parquet(out / "telemetry.parquet", index=False)
    pd.concat(tru, ignore_index=True).to_parquet(out / "truth.parquet", index=False)
    pd.concat(wea, ignore_index=True).to_parquet(out / "weather.parquet", index=False)
    pd.concat(evs, ignore_index=True).to_csv(out / "events.csv", index=False)
    pd.concat(logs, ignore_index=True).to_csv(out / "beekeeper_log.csv", index=False)
    (out / "meta.json").write_text(json.dumps(metas, indent=1, default=str), encoding="utf-8")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apiaries", type=int, default=8)
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", type=Path, default=Path("data/synthetic/train"))
    ap.add_argument("--workers", type=int, default=1, help="processos em paralelo")
    a = ap.parse_args()
    print(f"Gerando {a.apiaries} apiários x {a.days} dias (seed={a.seed}) -> {a.out}")
    generate(a.out, a.apiaries, a.days, a.seed, workers=a.workers)


if __name__ == "__main__":
    main()
