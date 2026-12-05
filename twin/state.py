"""Estado de uma colmeia no gêmeo digital (réplica virtual sincronizada).

Parte DESCRITIVA: últimas leituras, grandezas derivadas (reserva de mel, força da colônia,
estabilidade térmica, atividade de forrageamento), qualidade dos dados e sincronização.
Parte PREDITIVA: riscos (modelo híbrido), alertas com histerese, projeções físicas
(temperatura do ninho sob a previsão do tempo; trajetória da reserva de mel).
"""
from __future__ import annotations

import math
import time
from collections import deque

import numpy as np
import pandas as pd

from models import physics as ph
from models.features import WEATHER_COLS, compute_features
from models.hybrid import ACTIONS, LABELS_PT, HybridModel
from models.rules import KINDS, instant_alerts

INSTANT_TTL_H = 6


def _f(x, nd=2):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if math.isfinite(x) else None


class HiveTwin:
    def __init__(self, name: str, cfg: dict, buffer_days: float = 12.0):
        self.name = name
        self.cfg = {"tare_kg": 24.0, "auto_fan": False, "label": name, **(cfg or {})}
        self.buffer_days = buffer_days
        self.rows: deque = deque()          # (ts: Timestamp, row: dict)
        self.latest: dict = {}
        self.last_ts: pd.Timestamp | None = None
        self.last_seen_real: float | None = None
        self.src = None
        self.msg_count = 0
        self.seq_last: int | None = None
        self.seq_lost = 0
        self.latency_s: float | None = None
        self.device: dict = {"online": None}
        self.faults: list[str] = []
        self.analysis: dict = {}
        self.risk_hist: deque = deque(maxlen=24 * 4 * 12)
        self.alerts_open: dict[str, dict] = {}
        self.hyst = {k: {"on": 0, "off": 0} for k in KINDS}
        self.last_analysis_ts: pd.Timestamp | None = None
        self.last_analysis_real = 0.0
        self.last_eval_ts: pd.Timestamp | None = None
        self.last_eval_real = 0.0
        self.fan_reported: bool | None = None
        self.fan_auto_state: bool | None = None

    # ------------------------------------------------------------------ ingestão
    def add_reading(self, ts: pd.Timestamp, row: dict, seq: int | None, src: str, faults: list[str],
                    latency_s: float | None):
        if self.rows and ts <= self.rows[-1][0]:
            # leitura fora de ordem ou no mesmo carimbo: substitui a última (mesmo slot)
            if ts == self.rows[-1][0]:
                self.rows[-1] = (ts, row)
            else:
                return False
        else:
            self.rows.append((ts, row))
        horizon = ts - pd.Timedelta(days=self.buffer_days)
        while self.rows and self.rows[0][0] < horizon:
            self.rows.popleft()
        self.latest = {k: v for k, v in row.items() if v is not None}
        self.last_ts = ts
        self.last_seen_real = time.time()
        self.src = src
        self.msg_count += 1
        if seq is not None:
            if self.seq_last is not None and seq > self.seq_last + 1:
                self.seq_lost += seq - self.seq_last - 1
            self.seq_last = seq
        self.faults = faults
        self.latency_s = latency_s
        if row.get("fan") is not None:
            self.fan_reported = bool(row["fan"])
        return True

    def frame(self) -> pd.DataFrame:
        if not self.rows:
            return pd.DataFrame()
        idx = pd.DatetimeIndex([r[0] for r in self.rows])
        return pd.DataFrame([r[1] for r in self.rows], index=idx)

    def needs_analysis(self, ts: pd.Timestamp) -> bool:
        if self.last_analysis_ts is None:
            return True
        d_sim = ts - self.last_analysis_ts
        d_real = time.time() - self.last_analysis_real
        # análise a cada 15 min simulados, mas no máx. 2/s por colmeia (aquecimento acelerado) e
        # pelo menos a cada 8 s reais (nós em tempo real, ex.: ESP32 no Wokwi)
        return d_sim >= pd.Timedelta(hours=1) or (d_sim >= pd.Timedelta(minutes=15) and d_real >= 0.5) \
            or d_real >= 8.0

    def needs_eval(self, ts: pd.Timestamp) -> bool:
        if self.last_eval_ts is None:
            return True
        return (ts - self.last_eval_ts) >= pd.Timedelta(hours=1) or (time.time() - self.last_eval_real) >= 30.0

    # ------------------------------------------------------------------ análise
    def analyze(self, weather: pd.DataFrame, forecast: pd.DataFrame | None, log: pd.DataFrame | None,
                model: HybridModel, df: pd.DataFrame | None = None) -> dict:
        """Análise completa (função pura: não altera o estado — ver commit_analysis).

        `df` é um instantâneo do buffer tirado sob a trava do motor, para que o cálculo pesado
        rode fora dela sem bloquear a ingestão MQTT.
        """
        df = self.frame() if df is None else df
        if df.empty:
            return {}
        now = df.index[-1]
        df = df[df.index >= now - pd.Timedelta(days=4.5)]  # janelas de até 72 h + margem
        w = weather.reindex(columns=WEATHER_COLS) if weather is not None and len(weather) else None
        if w is not None:
            w = w[(w.index >= df.index[0] - pd.Timedelta(hours=1)) & (w.index <= now + pd.Timedelta(minutes=15))]
            df = df.join(w, how="outer")
        for c in WEATHER_COLS:
            if c not in df:
                df[c] = np.nan
        # o clima do passo atual pode chegar depois da telemetria: usa o último conhecido (<= 2 h)
        df[WEATHER_COLS] = df[WEATHER_COLS].ffill(limit=8)
        num = df.drop(columns=["fan", "rssi"], errors="ignore")
        feats = compute_features(num, tare_kg=float(self.cfg.get("tare_kg", 24.0)), log=log)
        feats = feats[feats.index <= now.floor("15min")]
        if feats.empty:
            return {}
        last = feats.iloc[-1].copy()
        # partida a frio / tempo real: completa sinais instantâneos com os dados brutos
        raw6 = df[df.index >= now - pd.Timedelta(hours=6)]
        if not math.isfinite(last.get("tb_max6", np.nan)) and "t_brood_c" in raw6:
            last["tb_max6"] = raw6["t_brood_c"].max()
        if not math.isfinite(last.get("tilt_max6", np.nan)) and "tilt_deg" in raw6:
            last["tilt_max6"] = raw6["tilt_deg"].max()
        if not math.isfinite(last.get("tb", np.nan)):
            last["tb"] = self.latest.get("t_brood_c", np.nan)
        hist_h = (df["weight_kg"].dropna().index[-1] - df["weight_kg"].dropna().index[0]).total_seconds() / 3600 \
            if df["weight_kg"].notna().sum() > 1 else 0.0
        # predição em lote: além do instante atual, preenche os passos de 15 min que chegaram desde a
        # última análise (rajadas de mensagens são agrupadas — o histórico de risco não perde resolução)
        prev = self.last_analysis_ts
        new = feats[feats.index > prev] if prev is not None else feats.iloc[0:0]
        new = new[new.index < feats.index[-1]].iloc[-384:]  # até 4 dias (custo ~constante por lote)
        rows = pd.concat([new, pd.DataFrame([last])])
        pred = model.predict(rows)
        w_first = df["weight_kg"].dropna().index[0] if df["weight_kg"].notna().any() else now
        series = []
        for i, ts in enumerate(list(new.index) + [now]):
            rk = {k: _f(pred[f"risk_{k}"].iloc[i], 3) for k in KINDS}
            if (ts - w_first).total_seconds() < 24 * 3600:  # sem histórico o ML extrapola: só regras/física
                rk = {k: _f(pred[f"rule_{k}"].iloc[i], 3) for k in KINDS}
            r = rows.iloc[i]
            series.append((int(ts.timestamp()), rk, {"tb_expected": _f(r.get("tb_expected")),
                                                     "reserve_kg": _f(r.get("reserve_est"), 2)}))
        risks = series[-1][1]
        ml = {k: _f(pred[f"p_ml_{k}"].iloc[-1], 3) for k in KINDS}
        rules = {k: _f(pred[f"rule_{k}"].iloc[-1], 3) for k in KINDS}
        strength = _f(last.get("strength_est"), 2)
        shade = _f(last.get("shade_est"), 2)

        # ---------------- projeções físicas
        proj_tb = []
        heat_eta_h = None
        if forecast is not None and len(forecast) and math.isfinite(last.get("tb", np.nan)):
            fc = forecast[forecast.index > now].iloc[:48]
            if len(fc):
                pt = ph.project_brood_temp(fc["t_amb"].values, fc["solar"].values,
                                           strength or 1.0, shade if shade is not None else 0.5,
                                           float(last["tb"]), lag_steps=1)
                proj_tb = [[int(t.timestamp()), round(float(v), 2), round(float(a), 1)]
                           for t, v, a in zip(fc.index, pt, fc["t_amb"].values)]
                over = np.where(pt > ph.T_STRESS_HOT)[0]
                if len(over):
                    heat_eta_h = round((fc.index[over[0]] - now).total_seconds() / 3600, 1)
        reserve = _f(last.get("reserve_est"), 2)
        slope = _f(last.get("reserve_slope3d"), 3)
        dtc = _f(last.get("days_to_critical"), 1)
        proj_res = []
        if reserve is not None and slope is not None:
            for d in range(0, 8):
                proj_res.append([int((now + pd.Timedelta(days=d)).timestamp()), round(max(0.0, reserve + slope * d), 2)])

        # ---------------- estado descritivo
        tb24 = df["t_brood_c"].dropna()
        tb24 = tb24[tb24.index >= now - pd.Timedelta(hours=24)]
        stability = _f(((tb24 >= 33.5) & (tb24 <= 35.5)).mean() * 100, 0) if len(tb24) >= 4 else None
        tb_mae = None
        if "tb_expected" in feats:
            e = (feats["tb"] - feats["tb_expected"]).dropna()
            e = e[e.index >= now - pd.Timedelta(hours=24)]
            tb_mae = _f(e.abs().mean(), 2) if len(e) else None
        brood_state = None
        if len(tb24) >= 8:
            m, s = tb24.mean(), tb24.std()
            brood_state = "presente" if (33.0 <= m <= 36.0 and s < 0.9) else "irregular"
        out_sum = _f(last.get("out_sum24"), 0)
        cls = None
        if strength is not None:
            cls = "forte" if strength >= 0.95 else "média" if strength >= 0.55 else "fraca"
        explain = {k: model.explain(last, k) for k in KINDS if (risks.get(k) or 0) >= 0.25}
        a = {
            "ts": int(now.timestamp()),
            "history_h": round(hist_h, 1),
            "risks": risks, "risk_ml": ml, "risk_rules": rules,
            "thresholds": {k: model.thresholds.get(k, 0.5) for k in KINDS},
            "fusion": {k: model.fusion.get(k, "rules") for k in KINDS},
            "explain": explain,
            "state": {
                "weight_kg": _f(last.get("w")), "weight_d24": _f(last.get("w_d24")),
                "weight_slope3d": _f(last.get("w_slope3d"), 3), "weight_amp24": _f(last.get("w_amp24")),
                "reserve_kg": reserve, "reserve_slope3d": slope, "days_to_critical": dtc,
                "t_brood": _f(last.get("tb")), "t_brood_mean24": _f(last.get("tb_mean24")),
                "t_brood_std24": _f(last.get("tb_std24"), 3), "thermal_stability_pct": stability,
                "brood": brood_state, "strength": strength, "strength_class": cls,
                "adults_est": int(strength * 30000) if strength else None, "shade_est": shade,
                "fdom_med24": _f(last.get("fdom_med24"), 1), "piping_med24": _f(last.get("pip_med24"), 3),
                "piping_bursts24": _f(last.get("pip_bursts24"), 0), "departures24": out_sum,
                "foraging_index": _f(last.get("out_ratio3d"), 2), "net_flux24": _f(last.get("net_flux24"), 0),
                "tb_expected": _f(last.get("tb_expected")), "tb_model_mae24": tb_mae,
                "fc_tmax_48h": _f(last.get("fc_tmax_48h"), 1), "tb_fc_peak48": _f(last.get("tb_fc_peak48")),
                "heat_eta_h": heat_eta_h,
            },
            "projection": {"t_brood": proj_tb, "reserve": proj_res,
                           "critical_kg": ph.STORES_CRITICAL_KG, "stress_c": ph.T_STRESS_HOT},
            "instant": instant_alerts(last),
            "series": series,
        }
        return a

    def commit_analysis(self, a: dict):
        """Aplica ao estado da colmeia o resultado de analyze() (chamar sob a trava do motor)."""
        self.analysis = a
        self.last_analysis_ts = pd.Timestamp(a["ts"], unit="s", tz="UTC")
        self.last_analysis_real = time.time()
        for ts, rk, _ in a.get("series", []):
            if self.risk_hist and self.risk_hist[-1][0] >= ts:
                if self.risk_hist[-1][0] == ts:
                    self.risk_hist[-1] = (ts, rk)
                continue
            self.risk_hist.append((ts, rk))

    # ------------------------------------------------------------------ alertas
    def evaluate_alerts(self, model: HybridModel) -> tuple[list[dict], list[dict]]:
        """Atualiza a máquina de estados de alertas. Retorna (abertos, fechados)."""
        a = self.analysis
        if not a:
            return [], []
        now = pd.Timestamp(a["ts"], unit="s", tz="UTC")
        opened, closed = [], []
        st = a["state"]
        for k in KINDS:
            r = a["risks"].get(k) or 0.0
            thr = model.thresholds.get(k, 0.5)
            h = self.hyst[k]
            if k not in self.alerts_open:
                h["on"] = h["on"] + 1 if r >= thr else 0
                if h["on"] >= 2:
                    sev = "alta" if r >= max(0.8, thr + 0.15) else "media"
                    detail = self._detail(k, st, r)
                    al = dict(hive=self.name, kind=k, severity=sev, title=LABELS_PT[k], detail=detail,
                              action=ACTIONS[k], risk=r, opened_at=int(now.timestamp()),
                              explain=a["explain"].get(k, []))
                    self.alerts_open[k] = al
                    opened.append(al)
                    h["off"] = 0
            else:
                al = self.alerts_open[k]
                al["risk"] = max(al["risk"], r)
                al["detail"] = self._detail(k, st, r)
                al["explain"] = a["explain"].get(k, al.get("explain", []))
                h["off"] = h["off"] + 1 if r < 0.75 * thr else 0
                if h["off"] >= 6:
                    al["closed_at"] = int(now.timestamp())
                    closed.append(self.alerts_open.pop(k))
                    h["on"] = 0
        # alertas instantâneos (sem histerese, expiram em 6 h)
        for ia in a.get("instant", []):
            k = ia["kind"]
            if k not in self.alerts_open:
                al = dict(hive=self.name, risk=1.0, opened_at=int(now.timestamp()), explain=[], **ia)
                self.alerts_open[k] = al
                opened.append(al)
            else:
                self.alerts_open[k]["refreshed"] = int(now.timestamp())
        for k in [k for k in self.alerts_open if k not in KINDS and k not in ("offline", "sensor_fault")]:
            al = self.alerts_open[k]
            last = al.get("refreshed", al["opened_at"])
            if now.timestamp() - last > INSTANT_TTL_H * 3600:
                al["closed_at"] = int(now.timestamp())
                closed.append(self.alerts_open.pop(k))
        # falha de sensor
        if self.faults and "sensor_fault" not in self.alerts_open:
            al = dict(hive=self.name, kind="sensor_fault", severity="alta", title="Falha de sensor",
                      detail="Leituras fora da faixa física: " + ", ".join(self.faults),
                      action="Verificar cabeamento/alimentação do sensor no nó ESP32.", risk=1.0,
                      opened_at=int(now.timestamp()), explain=[])
            self.alerts_open["sensor_fault"] = al
            opened.append(al)
        elif not self.faults and "sensor_fault" in self.alerts_open:
            al = self.alerts_open.pop("sensor_fault")
            al["closed_at"] = int(now.timestamp())
            closed.append(al)
        self.last_eval_ts = now
        self.last_eval_real = time.time()
        return opened, closed

    @staticmethod
    def _detail(k: str, st: dict, r: float) -> str:
        if k == "heat":
            eta = st.get("heat_eta_h")
            s = f"Pico previsto do ninho {st.get('tb_fc_peak48')} °C (máx. ambiente prevista {st.get('fc_tmax_48h')} °C)"
            if eta is not None and eta > 0:
                s += f"; ultrapassa 36 °C em ~{eta:.0f} h"
            if (st.get("t_brood") or 0) > 36:
                s = f"Ninho a {st.get('t_brood')} °C agora. " + s
            return s + "."
        if k == "food":
            d = st.get("days_to_critical")
            s = f"Reserva estimada {st.get('reserve_kg')} kg (tendência {st.get('reserve_slope3d')} kg/dia)"
            if d is not None and d < 30:
                s += f"; nível crítico em ~{d:.1f} dias"
            return s + "."
        if k == "swarm":
            return (f"Sinais de pré-enxameação (risco {r:.0%}): piping {st.get('piping_med24')} "
                    f"({st.get('piping_bursts24')} rajadas/24 h), zumbido {st.get('fdom_med24')} Hz, "
                    f"forrageamento relativo {st.get('foraging_index')}. Saída provável em 1-7 dias.")
        if k == "queen":
            return (f"Assinatura acústica compatível com colônia órfã (zumbido {st.get('fdom_med24')} Hz, "
                    f"estabilidade térmica {st.get('thermal_stability_pct')}%).")
        return ""

    # ------------------------------------------------------------------ resumo
    def sync_status(self, now_real: float, expected_interval_s: float) -> str:
        if self.last_seen_real is None:
            return "sem dados"
        age = now_real - self.last_seen_real
        if self.device.get("online") is False:
            return "offline"
        if age > max(6 * expected_interval_s, 60):
            return "offline"
        if age > max(3 * expected_interval_s, 20):
            return "atrasado"
        return "sincronizado"

    def summary(self, now_real: float, expected_interval_s: float) -> dict:
        a = self.analysis or {}
        risks = a.get("risks", {})
        worst = max([(v or 0) for v in risks.values()] + [0])
        open_sev = [al["severity"] for al in self.alerts_open.values()]
        level = "critico" if "critica" in open_sev else "alerta" if "alta" in open_sev else \
            "atencao" if open_sev else "normal"
        return {
            "hive": self.name, "label": self.cfg.get("label", self.name), "src": self.src,
            "ts": int(self.last_ts.timestamp()) if self.last_ts is not None else None,
            "sync": self.sync_status(now_real, expected_interval_s),
            "latest": self.latest, "risks": risks, "risk_max": round(worst, 3), "level": level,
            "alerts_open": len(self.alerts_open), "state": a.get("state", {}),
            "fan": self.fan_reported, "auto_fan": bool(self.cfg.get("auto_fan")),
            "device": self.device, "msgs": self.msg_count, "lost": self.seq_lost,
            "latency_s": _f(self.latency_s, 2), "faults": self.faults,
        }
