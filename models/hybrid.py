"""Fusão híbrida (física + regras + ML) e lógica de alertas com histerese.

risco_k = fusão(p_ML_k, escore_regra_k)

O ML (gradient boosting sobre janelas) aprende padrões multivariados sutis a partir do
dataset rotulado; as regras/física dão robustez fora da distribuição de treino, partida a
frio e explicabilidade. A estratégia de fusão e os limiares são escolhidos na validação
(models/train.py) e gravados em models/artifacts/model.joblib.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from models.features import FEATURES
from models.rules import KINDS, rule_scores

ARTIFACT = Path(__file__).parent / "artifacts" / "model.joblib"

LABELS_PT = {
    "swarm": "Risco de enxameação",
    "heat": "Estresse térmico",
    "food": "Estresse alimentar",
    "queen": "Possível orfandade",
}

ACTIONS = {
    "swarm": "Inspecionar realeiras; dar espaço (melgueira) ou dividir a colônia (núcleo) para evitar a perda do enxame.",
    "heat": "Fornecer sombreamento e ventilação; garantir fonte de água próxima ao apiário.",
    "food": "Alimentar a colônia (xarope 1:1 ou pasta proteica) e reduzir o alvado contra pilhagem.",
    "queen": "Priorizar inspeção presencial: procurar ovos/cria nova; introduzir rainha ou quadro com cria.",
}


def fuse(p_ml, rule, mode="max", w=0.7):
    p_ml = np.nan_to_num(np.asarray(p_ml, float), nan=0.0)
    rule = np.nan_to_num(np.asarray(rule, float), nan=0.0)
    if mode == "ml":
        return p_ml
    if mode == "rules":
        return rule
    if mode == "mean":
        return w * p_ml + (1 - w) * rule
    return np.maximum(p_ml, rule)


@dataclass
class HybridModel:
    models: dict = field(default_factory=dict)     # kind -> sklearn classifier
    thresholds: dict = field(default_factory=dict)  # kind -> limiar de alerta
    fusion: dict = field(default_factory=dict)      # kind -> modo de fusão
    meta: dict = field(default_factory=dict)

    def predict(self, f: pd.DataFrame) -> pd.DataFrame:
        X = f[FEATURES].astype(float)
        rules = rule_scores(f)
        out = pd.DataFrame(index=f.index)
        for k in KINDS:
            p = self.models[k].predict_proba(X)[:, 1] if k in self.models else np.zeros(len(f))
            out[f"p_ml_{k}"] = p
            out[f"rule_{k}"] = rules[k].values
            out[f"risk_{k}"] = fuse(p, rules[k].values, self.fusion.get(k, "max"))
        return out

    def explain(self, f_last: pd.Series, kind: str, top=4) -> list[str]:
        """Explicação local simples: quais sinais estão mais fora do padrão normal."""
        ref = self.meta.get("normal_stats", {})
        msgs = []
        pairs = {
            "swarm": [("pip_delta3d", "aumento da energia 400-500 Hz (piping/tooting)"),
                      ("pip_bursts24", "rajadas de piping nas últimas 24 h"),
                      ("fdom_delta3d", "deslocamento da frequência do zumbido"),
                      ("tb_delta3d", "aquecimento do ninho (congestionamento)"),
                      ("rh_delta3d", "aumento de umidade interna"),
                      ("out_ratio3d", "queda relativa do forrageamento"),
                      ("w_slope3d", "estagnação do ganho de peso")],
            "heat": [("tb_fc_peak48", "temperatura do ninho prevista (física + previsão do tempo)"),
                     ("fc_tmax_48h", "máxima prevista em 48 h"), ("tb_max6", "máxima do ninho em 6 h"),
                     ("shade_est", "sombreamento estimado da caixa")],
            "food": [("reserve_est", "reserva de mel estimada"), ("reserve_slope3d", "tendência da reserva"),
                     ("days_to_critical", "dias até a reserva crítica"), ("out_ratio3d", "forrageamento relativo")],
            "queen": [("fdom_delta3d", "frequência do zumbido subiu"), ("rms_delta3d", "intensidade sonora subiu"),
                      ("b500_mean24", "energia acima de 500 Hz"), ("tb_std24", "termorregulação mais instável")],
        }[kind]
        scored = []
        for col, label in pairs:
            v = float(f_last.get(col, np.nan))
            if not np.isfinite(v):
                continue
            mu, sd = ref.get(col, (np.nan, np.nan))
            z = (v - mu) / sd if np.isfinite(mu) and sd and sd > 0 else 0.0
            scored.append((abs(z), col, label, v, z))
        scored.sort(reverse=True)
        for az, _col, label, v, z in scored[:top]:
            arrow = "↑" if z > 0 else "↓"
            msgs.append(f"{label}: {v:.2f} ({arrow}{az:.1f}σ do normal)")
        return msgs

    def save(self, path: Path = ARTIFACT):
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @staticmethod
    def load(path: Path = ARTIFACT) -> HybridModel:
        if not Path(path).exists():
            return HybridModel(fusion={k: "rules" for k in KINDS},
                               thresholds={k: 0.5 for k in KINDS}, meta={"untrained": True})
        return joblib.load(path)


def alert_episodes(times: pd.DatetimeIndex, risk: np.ndarray, on: float, off: float | None = None,
                   k_on: int = 2, k_off: int = 6) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Episódios de alerta com histerese: liga após k_on avaliações >= on; desliga após k_off < off."""
    off = on * 0.75 if off is None else off
    eps = []
    state = False
    c_on = c_off = 0
    start = None
    for t, r in zip(times, risk):
        if not state:
            c_on = c_on + 1 if r >= on else 0
            if c_on >= k_on:
                state, start, c_off = True, t, 0
        else:
            c_off = c_off + 1 if r < off else 0
            if c_off >= k_off:
                eps.append((start, t))
                state, c_on = False, 0
    if state:
        eps.append((start, times[-1]))
    return eps
