"""Testes do simulador físico-biológico e da rotulagem do dataset."""
import numpy as np
import pandas as pd

from simulator.colony import ApiarySim, Event, HiveConfig
from simulator.dataset import simulate_apiary
from simulator.weather import STEPS_PER_DAY, generate_weather

START = pd.Timestamp("2025-08-01", tz="UTC")


def test_weather_shape_and_ranges():
    w = generate_weather(START, 5, seed=3)
    assert len(w) >= 5 * STEPS_PER_DAY
    assert {"t_amb", "rh_amb", "rain_mmph", "wind_kmh", "solar"} <= set(w.columns)
    assert w.solar.between(0, 1.01).all()
    assert w.t_amb.between(-5, 50).all()


def test_swarm_drops_weight_and_population():
    hives = [HiveConfig("h0", adults0=36000, brood0=26000, stores0=18, tare=24, shade=0.6, max_lay=1800)]
    takeoff = START + pd.Timedelta(days=5, hours=16)
    sim = ApiarySim(hives, START, 8, seed=1, events=[Event("swarm", 0, START + pd.Timedelta(days=1), takeoff)])
    tr = sim.run()
    tr = tr.set_index("ts") if "ts" in tr.columns else tr
    w = tr["weight"]
    before = w[(w.index >= takeoff - pd.Timedelta(hours=2)) & (w.index < takeoff)].mean()
    after = w[(w.index > takeoff + pd.Timedelta(hours=1)) & (w.index <= takeoff + pd.Timedelta(hours=3))].mean()
    assert before - after > 1.2  # o enxame leva ~metade das adultas (1,5–3 kg)


def test_brood_is_thermoregulated_in_normal_conditions():
    hives = [HiveConfig("h0", adults0=30000, brood0=20000, stores0=15, tare=24, shade=0.6, max_lay=1600)]
    tr = ApiarySim(hives, START, 4, seed=2).run()
    tb = tr["t_brood"].to_numpy()
    assert np.mean((tb > 33.0) & (tb < 36.0)) > 0.9


def test_dataset_apiary_is_labeled_and_consistent():
    d = simulate_apiary("t", seed=5, days=60, n_hives=3)  # gerador assume horizonte >= 2 meses
    tel, ev = d["telemetry"], d["events"]
    assert set(tel.hive.unique()) == set(d["truth"].hive.unique())
    assert tel.weight_kg.between(10, 120).all()
    assert {"hive", "kind", "onset", "ref"} <= set(ev.columns)
    # perda de pacotes simulada (~1%)
    assert len(tel) < len(d["truth"])
