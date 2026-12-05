"""Treino do componente de dados (gradient boosting) e calibração da fusão híbrida.

1. Monta a tabela de features/rótulos do dataset de treino (cache em features.parquet)
2. Validação cruzada agrupada por apiário (5 dobras): cada apiário é previsto por um modelo
   que nunca o viu (predições "out-of-fold") — evita vazamento e usa TODOS os eventos
3. Treina um HistGradientBoostingClassifier por tipo de risco
4. Sobre as predições out-of-fold, escolhe o modo de fusão (ML, regras, máx, média) e o limiar
   de alerta que maximizam TPR@24h com penalidade por falsos alarmes (métrica por evento)
5. Retreina com todos os apiários e salva models/artifacts/model.joblib

Uso: python -m models.train --data data/synthetic/train
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import GroupKFold

from models.features import FEATURES
from models.hybrid import ARTIFACT, HybridModel, fuse
from models.metrics import event_level, objective
from models.rules import KINDS, rule_scores
from models.table import build_table, load_dataset

YCOL = {"swarm": "y_swarm", "heat": "y_heat", "food": "y_food", "queen": "y_queen"}
THRESHOLDS = np.round(np.arange(0.30, 0.91, 0.05), 2)
MODES = ["ml", "rules", "max", "mean"]


def make_clf(seed=0):
    return HistGradientBoostingClassifier(
        max_iter=350, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40,
        l2_regularization=1.0, class_weight="balanced", early_stopping=True,
        validation_fraction=0.15, n_iter_no_change=25, random_state=seed)


def fit_kind(tab: pd.DataFrame, kind: str, seed=0):
    y = tab[YCOL[kind]].values
    m = tab["m_" + YCOL[kind]].values.astype(bool)
    X = tab.loc[m, FEATURES].astype(float)
    clf = make_clf(seed)
    clf.fit(X, y[m])
    return clf


def normal_stats(tab: pd.DataFrame) -> dict:
    neg = tab[(tab[list(YCOL.values())].sum(axis=1) == 0)]
    return {c: (float(neg[c].mean()), float(neg[c].std())) for c in FEATURES}


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=Path("data/synthetic/train"))
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--out", type=Path, default=ARTIFACT)
    a = ap.parse_args()

    print("Montando tabela de features...")
    tab = build_table(a.data)
    tab["ts"] = pd.to_datetime(tab["ts"], utc=True)
    events = load_dataset(a.data)["events"]
    for c in ("onset", "ref", "end"):
        events[c] = pd.to_datetime(events[c], utc=True)
    tab = tab.sort_values(["hive", "ts"]).reset_index(drop=True)
    n_folds = min(a.folds, tab.apiary.nunique())
    gkf = GroupKFold(n_splits=n_folds)
    oof = {k: np.zeros(len(tab)) for k in KINDS}
    X = tab[FEATURES].astype(float)
    for fold, (tr_i, va_i) in enumerate(gkf.split(tab, groups=tab["apiary"])):
        tr = tab.iloc[tr_i]
        for k in KINDS:
            oof[k][va_i] = fit_kind(tr, k, seed=fold).predict_proba(X.iloc[va_i])[:, 1]
        print(f"  dobra {fold + 1}/{n_folds}: apiários de validação {sorted(tab.iloc[va_i].apiary.unique())}")

    rules = rule_scores(tab)
    report = {"cv_folds": n_folds, "kinds": {}}
    chosen_mode, chosen_thr = {}, {}
    for k in KINDS:
        best = None
        grid = []
        for mode in MODES:
            risk = fuse(oof[k], rules[k].values, mode)
            for thr in THRESHOLDS:
                mt = event_level(tab, risk, events, k, float(thr))
                sc = objective(mt)
                grid.append(dict(mode=mode, thr=float(thr), score=round(sc, 4),
                                 tpr_24h=mt.get("tpr_24h"), tpr_0h=mt.get("tpr_0h"),
                                 detected_72h=mt.get("detected_72h"), fa=mt["fa_per_hive_week"],
                                 n=mt["n_events"]))
                if best is None or sc > best[0] + 1e-9:
                    best = (sc, mode, float(thr), mt)
        chosen_mode[k], chosen_thr[k] = best[1], best[2]
        bm = best[3]
        print(f"[{k:5s}] fusão={best[1]:5s} limiar={best[2]:.2f}  eventos={bm['n_events']}  "
              f"TPR@24h={bm.get('tpr_24h')}  TPR@0h={bm.get('tpr_0h')}  det72h={bm.get('detected_72h')}  "
              f"FA/colmeia-semana={bm['fa_per_hive_week']}")
        report["kinds"][k] = {"mode": best[1], "threshold": best[2],
                              "val": {kk: v for kk, v in bm.items() if kk != "events"}, "grid": grid}

    print("Retreinando com todos os apiários...")
    model = HybridModel(fusion=chosen_mode, thresholds=chosen_thr,
                        meta={"normal_stats": normal_stats(tab), "features": FEATURES,
                              "trained_on": str(a.data), "n_rows": int(len(tab))})
    for k in KINDS:
        model.models[k] = fit_kind(tab, k)
    model.save(a.out)
    (a.out.parent / "train_report.json").write_text(json.dumps(report, indent=1, default=float), encoding="utf-8")
    print(f"Modelo salvo em {a.out}")


if __name__ == "__main__":
    main()
