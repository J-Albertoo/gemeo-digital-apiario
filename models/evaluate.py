"""Validação do gêmeo contra o critério do projeto, em um conjunto de TESTE independente.

Gera:
  models/artifacts/validation.json   métricas completas (lido pelo painel web)
  docs/validacao.md                  relatório legível
  docs/img/validacao_*.png           figuras

Uso: python -m models.evaluate --data data/synthetic/test
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from models.hybrid import ARTIFACT, LABELS_PT, HybridModel, fuse
from models.metrics import event_level
from models.rules import KINDS
from models.table import build_table, load_dataset

ROOT = Path(__file__).resolve().parents[1]


def _finite(o):
    """Converte NaN/inf (inclusive numpy) em None para gerar JSON válido."""
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return float(o) if np.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    return o


def best_thr_for_mode(report: dict, kind: str, mode: str) -> float:
    grid = [g for g in report["kinds"][kind]["grid"] if g["mode"] == mode]
    return max(grid, key=lambda g: g["score"])["thr"] if grid else 0.5


def fidelity(tab: pd.DataFrame, truth: pd.DataFrame | None) -> dict:
    """Margem de erro do gêmeo (questão de pesquisa 3)."""
    normal = tab[(tab[["y_swarm", "y_heat", "y_food", "y_queen"]].sum(axis=1) == 0) & (tab.manage_recent == 0)]
    err_t = (normal["tb"] - normal["tb_expected"]).dropna()
    out = {"thermal_mae_c": round(float(err_t.abs().mean()), 3),
           "thermal_p90_abs_c": round(float(err_t.abs().quantile(0.9)), 3),
           "thermal_bias_c": round(float(err_t.mean()), 3)}
    if truth is not None:
        cols = ["hive", "ts", "stores"] + (["unripe"] if "unripe" in truth else [])
        tr = truth[cols].copy()
        if "unripe" in tr:
            tr["stores"] = tr["stores"] + tr["unripe"]  # alimento armazenado = mel + néctar em maturação
        tr["ts"] = pd.to_datetime(tr["ts"], utc=True)
        m = tab[["hive", "ts", "reserve_est"]].merge(tr, on=["hive", "ts"], how="inner").dropna()
        e = m["reserve_est"] - m["stores"]
        out.update(reserve_mae_kg=round(float(e.abs().mean()), 3), reserve_bias_kg=round(float(e.mean()), 3),
                   reserve_p90_abs_kg=round(float(e.abs().quantile(0.9)), 3))
    return out


def plots(results: dict, out_dir: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    kinds = [k for k in ("swarm", "heat", "food") if k in results["hybrid"]]
    fig, axes = plt.subplots(1, len(kinds), figsize=(4.2 * len(kinds), 3.2))
    for ax, k in zip(np.atleast_1d(axes), kinds):
        leads = results["hybrid"][k].get("leads_h", [])
        ax.hist(leads, bins=np.arange(-24, 24 * 10 + 1, 12), color="#c98a12", edgecolor="white")
        ax.axvline(24, color="#2b2b2b", ls="--", lw=1)
        ax.text(25, ax.get_ylim()[1] * 0.9, "24 h", fontsize=9)
        ax.set_title(LABELS_PT[k], fontsize=11)
        ax.set_xlabel("antecedência do 1º alerta (h)")
    np.atleast_1d(axes)[0].set_ylabel("eventos")
    fig.tight_layout()
    fig.savefig(out_dir / "validacao_antecedencia.png", dpi=130)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7.5, 3.2))
    modes = ["rules", "ml", "hybrid"]
    names = {"rules": "Só regras/física", "ml": "Só ML", "hybrid": "Híbrido"}
    colors = {"rules": "#9c8f7a", "ml": "#6b8fb5", "hybrid": "#c98a12"}
    x = np.arange(len(kinds))
    for i, md in enumerate(modes):
        v = [results[md][k].get("tpr_24h") or 0 for k in kinds]
        ax.bar(x + (i - 1) * 0.26, v, 0.24, label=names[md], color=colors[md])
    ax.axhline(0.8, color="#2b2b2b", ls="--", lw=1)
    ax.set_xticks(x, [LABELS_PT[k] for k in kinds])
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("TPR @ 24 h")
    ax.legend(frameon=False, fontsize=9, ncol=3, loc="lower center", bbox_to_anchor=(0.5, 1.0))
    fig.tight_layout()
    fig.savefig(out_dir / "validacao_ablacao.png", dpi=130)
    plt.close(fig)


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, nargs="+", default=[Path("data/synthetic/test")],
                    help="um ou mais diretórios de teste (são unidos)")
    ap.add_argument("--model", type=Path, default=ARTIFACT)
    a = ap.parse_args()
    model = HybridModel.load(a.model)
    report = json.loads((a.model.parent / "train_report.json").read_text(encoding="utf-8"))
    print("Montando tabela de features do conjunto de teste...")
    tab = pd.concat([build_table(d) for d in a.data], ignore_index=True)
    tab["ts"] = pd.to_datetime(tab["ts"], utc=True)
    tab = tab.sort_values(["hive", "ts"]).reset_index(drop=True)
    dss = [load_dataset(d) for d in a.data]
    ds = {"events": pd.concat([x["events"] for x in dss], ignore_index=True),
          "truth": None if any(x["truth"] is None for x in dss) else pd.concat([x["truth"] for x in dss],
                                                                              ignore_index=True)}
    events = ds["events"]
    for c in ("onset", "ref", "end"):
        events[c] = pd.to_datetime(events[c], utc=True)
    pred = model.predict(tab)
    results = {"hybrid": {}, "ml": {}, "rules": {}}
    for k in KINDS:
        thr = model.thresholds[k]
        results["hybrid"][k] = event_level(tab, pred[f"risk_{k}"].values, events, k, thr)
        results["hybrid"][k]["mode"] = model.fusion[k]
        for md in ("ml", "rules"):
            t2 = best_thr_for_mode(report, k, md)
            r = fuse(pred[f"p_ml_{k}"].values, pred[f"rule_{k}"].values, md)
            results[md][k] = event_level(tab, r, events, k, t2)
    fid = fidelity(tab, ds["truth"])
    n_hives = tab.hive.nunique()
    summary = {
        "dataset": ", ".join(str(d) for d in a.data), "hives": int(n_hives), "apiaries": int(tab.apiary.nunique()),
        "days": int(round((tab.ts.max() - tab.ts.min()).total_seconds() / 86400)),
        "criterion": {"tpr_min": 0.8, "lead_min_h": 24},
        "fidelity": fid,
        "results": {md: {k: {kk: v for kk, v in r.items() if kk != "events"} for k, r in res.items()}
                    for md, res in results.items()},
    }
    passed = all((summary["results"]["hybrid"][k].get("tpr_24h") or 0) >= 0.8 for k in ("swarm", "heat", "food"))
    summary["passed"] = bool(passed)
    # segunda evidência: validação cruzada agrupada por apiário no conjunto de treino (out-of-fold)
    summary["cv"] = {"folds": report.get("cv_folds"),
                     "kinds": {k: {kk: v for kk, v in report["kinds"][k]["val"].items() if kk != "leads_h"}
                               for k in KINDS}}
    out_json = a.model.parent / "validation.json"
    out_json.write_text(json.dumps(_finite(summary), indent=1, default=float), encoding="utf-8")
    plots(results, ROOT / "docs" / "img")

    # ---------------- relatório markdown
    L = ["# Validação do gêmeo digital", "",
         f"Conjunto de **teste independente** (semente diferente do treino): {summary['apiaries']} apiários, "
         f"{n_hives} colmeias, {summary['days']} dias de leituras a cada 15 min. O modelo nunca viu esses dados.", "",
         "Critério do projeto: **TPR ≥ 80%** com **antecedência ≥ 24 h** em relação ao evento de referência.", "",
         "| Risco | Fusão | Limiar | Eventos | TPR@24h | TPR@0h | Antecedência mediana | Falsos alarmes / colmeia·semana |",
         "|---|---|---|---|---|---|---|---|"]
    for k in ("swarm", "heat", "food"):
        r = summary["results"]["hybrid"][k]
        ok = "✅" if (r.get("tpr_24h") or 0) >= 0.8 else "❌"
        L.append(f"| {LABELS_PT[k]} | {r['mode']} | {r['threshold']:.2f} | {r['n_events']} | "
                 f"{(r.get('tpr_24h') or 0) * 100:.0f}% {ok} | {(r.get('tpr_0h') or 0) * 100:.0f}% | "
                 f"{r.get('median_lead_h', float('nan')):.0f} h | {r['fa_per_hive_week']:.3f} |")
    q = summary["results"]["hybrid"]["queen"]
    L += ["", f"Orfandade (não é antecipável — mede-se o atraso de detecção): {q['n_events']} eventos, "
              f"detectados em até 72 h: {(q.get('detected_72h') or 0) * 100:.0f}%, atraso mediano "
              f"{q.get('median_delay_h', float('nan')):.0f} h, falsos alarmes/colmeia·semana {q['fa_per_hive_week']:.3f}.", "",
          "## Ablação: regras/física × ML × híbrido (TPR@24h)", "",
          "| Risco | Só regras/física | Só ML | Híbrido |", "|---|---|---|---|"]
    for k in ("swarm", "heat", "food"):
        g = lambda md, k=k: summary["results"][md][k]
        L.append(f"| {LABELS_PT[k]} | {(g('rules').get('tpr_24h') or 0) * 100:.0f}% (FA {g('rules')['fa_per_hive_week']:.3f}) | "
                 f"{(g('ml').get('tpr_24h') or 0) * 100:.0f}% (FA {g('ml')['fa_per_hive_week']:.3f}) | "
                 f"{(g('hybrid').get('tpr_24h') or 0) * 100:.0f}% (FA {g('hybrid')['fa_per_hive_week']:.3f}) |")
    met = [LABELS_PT[k] for k in ("swarm", "heat", "food")
           if (summary["results"]["hybrid"][k].get("tpr_24h") or 0) >= 0.8]
    missed = [LABELS_PT[k] for k in ("swarm", "heat", "food") if LABELS_PT[k] not in met]
    verdict = ("critério ATENDIDO para os três riscos antecipáveis" if passed else
               f"critério atendido para {', '.join(met) or 'nenhum risco'}; NÃO atendido para {', '.join(missed)}")
    cv = summary["cv"]
    L += ["", f"## Validação cruzada agrupada por apiário ({cv['folds']} dobras, conjunto de treino)", "",
          "Cada apiário de treino é previsto por um modelo que nunca o viu (predições *out-of-fold*); "
          "é sobre elas que a fusão e o limiar foram escolhidos.", "",
          "| Risco | Eventos | TPR@24h | TPR@0h | Antecedência mediana | Falsos alarmes / colmeia·semana |",
          "|---|---|---|---|---|---|"]
    for k in ("swarm", "heat", "food"):
        r = cv["kinds"][k]
        L.append(f"| {LABELS_PT[k]} | {r['n_events']} | {(r.get('tpr_24h') or 0) * 100:.0f}% | "
                 f"{(r.get('tpr_0h') or 0) * 100:.0f}% | {r.get('median_lead_h', float('nan')):.0f} h | "
                 f"{r['fa_per_hive_week']:.3f} |")
    L += ["", "## Margem de erro do gêmeo (questão de pesquisa 3)", "",
          f"- Temperatura do ninho (modelo físico calibrado online × sensor), períodos normais: "
          f"MAE = **{fid['thermal_mae_c']} °C**, P90 = {fid['thermal_p90_abs_c']} °C, viés = {fid['thermal_bias_c']} °C.",
          f"- Reserva de mel estimada a partir do peso × reserva verdadeira: MAE = **{fid.get('reserve_mae_kg')} kg**, "
          f"P90 = {fid.get('reserve_p90_abs_kg')} kg, viés = {fid.get('reserve_bias_kg')} kg.", "",
          "![Antecedência](img/validacao_antecedencia.png)", "", "![Ablação](img/validacao_ablacao.png)", "",
          f"Resultado geral: **{verdict}**.", "",
          "> Gerado automaticamente por `python -m models.evaluate`. Dados 100% sintéticos (simulador físico-biológico "
          "em `simulator/`); os números medem a capacidade do método sob as hipóteses do simulador, não substituem "
          "validação em campo.", ""]
    (ROOT / "docs" / "validacao.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L[4:12]))
    print(f"\nFidelidade: {fid}")
    print(f"Critério {'ATENDIDO' if passed else 'NÃO atendido'} -> {out_json}")


if __name__ == "__main__":
    main()
