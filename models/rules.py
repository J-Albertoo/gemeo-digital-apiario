"""Componente baseado em regras/conhecimento apícola do modelo híbrido.

Cada regra devolve um escore contínuo em [0, 1] (rampas suaves em vez de limiares
duros) e uma explicação legível. Funcionam sem histórico longo (útil na partida a frio do
gêmeo e para colmeias reais com poucos dados) e dão explicabilidade às previsões do ML.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from models import physics as ph

KINDS = ("swarm", "heat", "food", "queen")


def ramp(x, lo, hi):
    """0 em `lo`, 1 em `hi` (aceita lo > hi para rampas decrescentes). NaN -> 0."""
    x = np.asarray(x, dtype=float)
    r = (x - lo) / (hi - lo)
    return np.nan_to_num(np.clip(r, 0.0, 1.0), nan=0.0)


def rule_scores(f: pd.DataFrame) -> pd.DataFrame:
    """Escores de regra para cada tipo de risco, vetorizado sobre um DataFrame de features."""
    s = pd.DataFrame(index=f.index)
    # --- estresse térmico: ativo (medido) ou previsto (física + previsão do tempo)
    active = ramp(f["tb_max6"], 35.9, 36.8)
    predicted = ramp(f["tb_fc_peak48"], 35.7, 36.6) * 0.95
    cold = ramp(f["tb_min24"], 32.5, 31.0) * (f["strength_est"].fillna(1) > 0.2) * 0.8
    s["heat"] = np.maximum.reduce([active, predicted, cold])
    # --- estresse alimentar: reserva estimada e projeção da tendência
    low = ramp(f["reserve_est"], 6.0, 3.0)
    proj = ramp(f["days_to_critical"], 6.0, 2.0)
    s["food"] = np.maximum(low * 0.9, proj)
    # --- pré-enxameação: piping/tooting 400-500 Hz, deslocamento do zumbido, congestionamento,
    #     redução do forrageamento e estagnação do peso, em colônia forte
    acoustic = (0.45 * ramp(f["pip_delta3d"], 0.01, 0.05) + 0.35 * ramp(f["pip_bursts24"], 1, 6)
                + 0.20 * ramp(f["fdom_delta3d"], 3, 12))
    congestion = 0.5 * ramp(f["tb_delta3d"], 0.1, 0.45) + 0.5 * ramp(f["rh_delta3d"], 1.0, 3.5)
    foraging = ramp(f["out_ratio3d"], 0.95, 0.7)
    strong = ramp(f["strength_est"], 0.45, 0.9)
    queen_like = ramp(f["fdom_delta3d"], 18, 30)  # deslocamento grande = mais compatível com orfandade
    s["swarm"] = np.clip((0.6 * acoustic + 0.25 * congestion + 0.15 * foraging) * (0.4 + 0.6 * strong)
                         * (1 - 0.6 * queen_like), 0, 1)
    # --- orfandade: "rugido" (frequência e intensidade sobem), energia > 500 Hz, regulação pior
    s["queen"] = np.clip(ramp(f["fdom_delta3d"], 12, 26) * (0.5 + 0.5 * ramp(f["rms_delta3d"], 0.0, 0.05))
                         + 0.3 * ramp(f["b500_mean24"], 0.02, 0.12), 0, 1)
    return s


def instant_alerts(f_last: pd.Series) -> list[dict]:
    """Alertas instantâneos (não preditivos) avaliados sobre a última linha de features."""
    out = []
    g = lambda k: float(f_last.get(k, np.nan))
    manage = g("manage_recent") > 0
    if g("w_drop_persist") < -1.3 and g("out_max6") > 250 and not manage:
        out.append(dict(kind="swarm_now", severity="critica", title="Possível saída de enxame",
                        detail=f"Queda persistente de {abs(g('w_drop_persist')):.1f} kg com pico de "
                               f"{g('out_max6'):.0f} saídas/min.",
                        action="Verificar arredores do apiário e capturar o enxame; inspecionar realeiras."))
    if g("tb_max6") > ph.T_STRESS_HOT + 1.0:
        out.append(dict(kind="heat_now", severity="critica", title="Ninho de cria superaquecido",
                        detail=f"Temperatura máxima do ninho {g('tb_max6'):.1f} °C nas últimas 6 h.",
                        action="Sombrear e ventilar imediatamente; garantir água próxima."))
    if g("tilt_max6") > 10:
        out.append(dict(kind="tilt", severity="alta", title="Colmeia inclinada/derrubada",
                        detail=f"Inclinação de {g('tilt_max6'):.0f}° detectada pelo acelerômetro.",
                        action="Verificar a colmeia (animais, vento forte ou furto)."))
    if g("w_drop_persist") < -6 and manage:
        out.append(dict(kind="harvest", severity="info", title="Colheita registrada",
                        detail=f"Queda de {abs(g('w_drop_persist')):.1f} kg compatível com o manejo registrado.",
                        action="Nenhuma — evento explicado pelo registro do apicultor."))
    return out
