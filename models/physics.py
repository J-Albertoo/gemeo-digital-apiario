"""Componente físico/biológico do modelo híbrido.

Funções compartilhadas entre o simulador (que representa o "mundo real") e o gêmeo
digital (que usa versões calibradas online destas mesmas leis para estimar o
estado esperado da colônia e projetar o futuro).

Referências principais (ver docs/referencias.md):
- Termorregulação do ninho de cria em ~34,5 °C (Kronenberg & Heller 1982;
  Jones et al. 2004; Stabentheiner et al. 2010). Cria sofre acima de ~36 °C e
  abaixo de ~32 °C.
- Dinâmica populacional cria -> abelhas da colmeia -> forrageiras com inibição
  social (Khoury, Myerscough & Barron 2011, 2013).
- Atividade de voo dependente de luz, temperatura (> ~12-13 °C), chuva e vento
  (Clarke & Robert 2018; Abou-Shaara 2014).
"""
from __future__ import annotations

import numpy as np

T_SET = 34.5            # setpoint do ninho de cria (°C)
T_STRESS_HOT = 36.0     # acima disso: estresse térmico da cria
T_STRESS_COLD = 32.0    # abaixo disso (com cria): resfriamento da cria
STORES_CRITICAL_KG = 3.0  # reserva de mel considerada crítica
BEE_MASS_KG = 0.000100  # ~100 mg por operária adulta
BROOD_MASS_KG = 0.000090


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def flight_factor(t_amb, rain_mmph, wind_kmh, solar):
    """Fração [0,1] da força de forrageamento que consegue voar.

    - temperatura: voo começa ~12-13 °C e cai acima de ~40 °C
    - luz: proporcional à radiação solar normalizada (0..1)
    - chuva: praticamente cessa com > 0,5 mm/h
    - vento: forte redução acima de ~28 km/h
    """
    t_amb = np.asarray(t_amb, dtype=float)
    temp = sigmoid((t_amb - 13.0) / 1.5) * (1.0 - sigmoid((t_amb - 40.0) / 1.0))
    light = np.clip(np.asarray(solar, dtype=float) / 0.15, 0.0, 1.0)
    rain = np.exp(-np.asarray(rain_mmph, dtype=float) / 0.4)
    wind = 1.0 - sigmoid((np.asarray(wind_kmh, dtype=float) - 28.0) / 4.0)
    return temp * light * rain * wind


def passive_hive_temp(t_amb, solar, shade):
    """Temperatura que o interior da colmeia teria sem regulação ativa (ganho solar na caixa)."""
    return np.asarray(t_amb, dtype=float) + np.asarray(solar, dtype=float) * (1.0 - shade) * 7.0


def heat_capacity(strength):
    """Quantos °C a colônia consegue elevar o ninho acima da temperatura passiva."""
    return 30.0 * np.sqrt(np.clip(strength, 0.02, 2.0))


def cool_capacity(strength, water=1.0):
    """Quantos °C a colônia consegue reduzir por ventilação + resfriamento evaporativo."""
    return 6.5 * np.power(np.clip(strength, 0.02, 2.0), 0.7) * water


def brood_temp_equilibrium(t_passive, strength, brood_present=True, water=1.0):
    """Temperatura de equilíbrio do ninho de cria dado o ambiente passivo e a força da colônia.

    Retorna (t_eq, margem) onde margem in [0,1] indica quanta capacidade de
    regulação ainda sobra (0 = saturada -> regulação falha).
    """
    t_passive = np.asarray(t_passive, dtype=float)
    target = np.where(brood_present, T_SET, 31.0)
    need_heat = np.clip(target - t_passive, 0.0, None)
    need_cool = np.clip(t_passive - target, 0.0, None)
    hcap = heat_capacity(strength)
    ccap = cool_capacity(strength, water)
    heat = np.minimum(need_heat, hcap)
    cool = np.minimum(need_cool, ccap)
    t_eq = t_passive + heat - cool
    used = np.where(need_heat > 0, need_heat / hcap, need_cool / np.maximum(ccap, 1e-6))
    margin = np.clip(1.0 - used, 0.0, 1.0)
    return t_eq, margin


def expected_brood_temp(t_amb, solar, strength, shade, brood_present=True):
    """Versão usada pelo gêmeo: equilíbrio térmico com parâmetros calibrados (sem dinâmica)."""
    tp = passive_hive_temp(t_amb, solar, shade)
    t_eq, _ = brood_temp_equilibrium(tp, strength, brood_present)
    return t_eq


def calibrate_thermal(t_amb, solar, t_brood, strengths=None, shades=None, lag_steps=4):
    """Calibra (força, sombreamento) do modelo térmico minimizando o erro absoluto médio.

    Busca em grade — simples, robusta e suficiente para 2 parâmetros. Usa uma média
    móvel exponencial para representar a inércia térmica do ninho (~1 h).
    Retorna (strength, shade, mae).
    """
    t_amb = np.asarray(t_amb, float)
    solar = np.asarray(solar, float)
    t_brood = np.asarray(t_brood, float)
    ok = np.isfinite(t_amb) & np.isfinite(solar) & np.isfinite(t_brood)
    if ok.sum() < 8:
        return 1.0, 0.5, float("nan")
    t_amb, solar, t_brood = t_amb[ok], solar[ok], t_brood[ok]
    strengths = np.linspace(0.15, 1.6, 30) if strengths is None else strengths
    shades = np.linspace(0.0, 1.0, 11) if shades is None else shades
    best = (1.0, 0.5, np.inf)
    alpha = 1.0 / max(lag_steps, 1)
    for sh in shades:
        tp = passive_hive_temp(t_amb, solar, sh)
        for st in strengths:
            eq, _ = brood_temp_equilibrium(tp, st)
            pred = _ema(eq, alpha)
            mae = float(np.mean(np.abs(pred - t_brood)))
            if mae < best[2]:
                best = (float(st), float(sh), mae)
    return best


def _ema(x, alpha):
    out = np.empty_like(x)
    acc = x[0]
    for i, v in enumerate(x):
        acc = acc + alpha * (v - acc)
        out[i] = acc
    return out


def project_brood_temp(t_amb_fc, solar_fc, strength, shade, t_now, lag_steps=4):
    """Projeta a temperatura do ninho sobre um horizonte de previsão do tempo."""
    eq = expected_brood_temp(np.asarray(t_amb_fc), np.asarray(solar_fc), strength, shade)
    alpha = 1.0 / max(lag_steps, 1)
    out = np.empty_like(eq)
    acc = t_now
    for i, v in enumerate(eq):
        acc = acc + alpha * (v - acc)
        out[i] = acc
    return out


def days_until_critical(stores_kg, slope_kg_day, critical=STORES_CRITICAL_KG):
    """Dias até a reserva cruzar o nível crítico, extrapolando a tendência linear."""
    if not np.isfinite(stores_kg) or not np.isfinite(slope_kg_day):
        return float("inf")
    if stores_kg <= critical:
        return 0.0
    if slope_kg_day >= -1e-3:
        return float("inf")
    return float((stores_kg - critical) / (-slope_kg_day))
