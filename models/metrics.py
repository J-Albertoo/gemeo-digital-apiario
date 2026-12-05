"""Métricas de validação em nível de EVENTO (critério do projeto).

Critério: detectar eventos de estresse e pré-enxameação com TPR >= 80% e antecedência
mínima de 24 h em relação ao evento de referência (manifestação visível).

- lead (h) = referência - início do primeiro episódio de alerta da mesma categoria
  dentro da janela [ref - janela_pre, ref + pós]
- TPR@24h = fração de eventos com lead >= 24 h
- TPR@0h  = fração de eventos detectados antes (ou no instante) da referência
- Falsos alarmes = episódios de alerta fora de qualquer janela de evento da colmeia,
  normalizados por colmeia-semana
- Orfandade (não antecipável): atraso de detecção após a perda da rainha
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from models.hybrid import alert_episodes

KIND_MAP = {"swarm": "swarm", "heat": "heat_stress", "food": "food_stress", "queen": "queen_loss"}
PRE_WINDOW_H = {"swarm": 240, "heat": 120, "food": 240, "queen": 0}


def event_level(table: pd.DataFrame, risk: np.ndarray, events: pd.DataFrame, kind: str, thr: float) -> dict:
    ev = events[events.kind == KIND_MAP[kind]]
    pre = pd.Timedelta(hours=PRE_WINDOW_H[kind])
    leads, delays = [], []
    fp = 0
    hive_weeks = 0.0
    per_event = []
    tab = table.assign(_r=risk)
    for hive, g in tab.groupby("hive"):
        g = g.sort_values("ts")
        times = pd.DatetimeIndex(g["ts"])
        hive_weeks += (times[-1] - times[0]).total_seconds() / (7 * 86400)
        eps = alert_episodes(times, g["_r"].values, thr)
        e_h = ev[ev.hive == hive]
        used = set()
        for _, e in e_h.iterrows():
            if kind == "queen":
                cand = [(i, s) for i, (s, en) in enumerate(eps) if e.ref <= s <= e.ref + pd.Timedelta(days=7)]
                if cand:
                    i, s = min(cand, key=lambda x: x[1])
                    used.add(i)
                    delays.append((s - e.ref).total_seconds() / 3600)
                    per_event.append(dict(hive=hive, ref=e.ref, detected=True, delay_h=delays[-1]))
                else:
                    delays.append(np.inf)
                    per_event.append(dict(hive=hive, ref=e.ref, detected=False, delay_h=np.inf))
                continue
            lo = e.ref - pre
            hi = e.ref if kind == "swarm" else max(e.end, e.ref)
            cand = [(i, max(s, lo)) for i, (s, en) in enumerate(eps) if s <= hi and en >= lo]
            if cand:
                first = min(c[1] for c in cand)
                for i, _ in cand:
                    used.add(i)
                lead = (e.ref - first).total_seconds() / 3600
            else:
                lead = -np.inf
            leads.append(lead)
            per_event.append(dict(hive=hive, ref=e.ref, lead_h=lead))
        # falsos alarmes: episódios fora das janelas dos eventos desta colmeia
        for i, (s, _en) in enumerate(eps):
            if i in used:
                continue
            near = False
            for _, e in e_h.iterrows():
                lo = e.ref - pre - pd.Timedelta(days=1)
                hi = max(e.end, e.ref) + pd.Timedelta(days=3)
                if lo <= s <= hi:
                    near = True
            if not near:
                fp += 1
    out = dict(kind=kind, n_events=len(per_event), threshold=thr, false_alarms=fp,
               hive_weeks=round(hive_weeks, 1), fa_per_hive_week=round(fp / max(hive_weeks, 1e-9), 4))
    if kind == "queen":
        d = np.array(delays)
        out.update(detected_72h=float(np.mean(d <= 72)) if len(d) else np.nan,
                   median_delay_h=float(np.median(d[np.isfinite(d)])) if np.isfinite(d).any() else np.nan)
    else:
        L = np.array(leads)
        out.update(tpr_24h=float(np.mean(L >= 24)) if len(L) else np.nan,
                   tpr_0h=float(np.mean(L >= 0)) if len(L) else np.nan,
                   median_lead_h=float(np.median(L[np.isfinite(L)])) if np.isfinite(L).any() else np.nan,
                   leads_h=[round(x, 1) for x in L.tolist() if np.isfinite(x)])
    out["events"] = per_event
    return out


def objective(m: dict) -> float:
    if m["kind"] == "queen":
        return (m.get("detected_72h") or 0) - 2.0 * m["fa_per_hive_week"]
    return (m.get("tpr_24h") or 0) + 0.25 * (m.get("tpr_0h") or 0) - 2.0 * m["fa_per_hive_week"]
