"""Testes do modelo físico e da cadeia acústica (mesmo algoritmo do firmware)."""
import numpy as np
import pytest

from models import physics as ph
from simulator.sensors import BAND_NAMES, FS_HZ, N_FFT, spectral_features, synth_audio


def test_strong_colony_regulates_brood_near_setpoint():
    tb = ph.expected_brood_temp(t_amb=22.0, solar=0.5, strength=1.2, shade=0.5)
    assert abs(float(tb) - ph.T_SET) < 0.6


def test_weak_colony_in_heat_wave_overheats():
    hot = ph.expected_brood_temp(t_amb=39.0, solar=1.0, strength=0.3, shade=0.0)
    assert float(hot) > ph.T_STRESS_HOT


def test_shade_reduces_passive_temperature():
    assert ph.passive_hive_temp(30, 1.0, 0.9) < ph.passive_hive_temp(30, 1.0, 0.1)


def test_days_until_critical():
    assert ph.days_until_critical(9.0, -0.5) == pytest.approx(12.0)
    assert ph.days_until_critical(9.0, +0.2) == float("inf")
    assert ph.days_until_critical(2.0, -0.2) == 0.0


def test_calibration_recovers_parameters():
    rng = np.random.default_rng(0)
    n = 96 * 3
    t_amb = 24 + 8 * np.sin(np.linspace(0, 6 * np.pi, n)) + 10  # dias quentes (regulação saturada)
    solar = np.clip(np.sin(np.linspace(0, 6 * np.pi, n)), 0, 1)
    eq = ph.expected_brood_temp(t_amb, solar, 0.6, 0.2)
    tb = ph._ema(np.asarray(eq, float), 0.25) + rng.normal(0, 0.05, n)  # inércia térmica do ninho (~1 h)
    s, h, err = ph.calibrate_thermal(t_amb, solar, tb)
    assert err < 0.15
    assert ph.expected_brood_temp(38, 1, s, h) == pytest.approx(ph.expected_brood_temp(38, 1, 0.6, 0.2), abs=0.4)


def test_fft_recovers_hum_frequency():
    rng = np.random.default_rng(1)
    x = synth_audio(f0=np.array([240.0]), a_hum=0.4, a_pipe=0.0, noise=0.02, rng=rng)
    f = spectral_features(x)
    assert f["f_dom_hz"][0] == pytest.approx(240.0, abs=FS_HZ / N_FFT)
    assert sum(f[b][0] for b in BAND_NAMES) == pytest.approx(1.0, abs=1e-6)


def test_piping_raises_piping_ratio():
    rng = np.random.default_rng(2)
    calm = spectral_features(synth_audio(np.array([240.0]), 0.4, 0.0, 0.02, rng))
    pipe = spectral_features(synth_audio(np.array([240.0]), 0.4, 0.35, 0.02, rng))
    assert pipe["piping_ratio"][0] > 5 * calm["piping_ratio"][0]
    assert pipe["piping_ratio"][0] > 0.3  # limiar usado pelo painel (anéis laranja)
