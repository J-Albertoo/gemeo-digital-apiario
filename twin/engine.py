"""Motor do gêmeo: sincronização, relógio, clima, comandos e difusão de eventos.

Fluxo:  MQTT (sensores) -> ingestão/validação -> estado da colmeia -> modelo híbrido ->
        alertas/comandos -> WebSocket (painel)   e   comandos -> MQTT -> ESP32 (atuadores)
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable

import numpy as np
import pandas as pd

from models.features import WEATHER_COLS
from models.hybrid import HybridModel
from models.rules import KINDS
from twin.config import Settings
from twin.schema import Telemetry, flatten
from twin.state import HiveTwin
from twin.storage import Storage

log = logging.getLogger("twin")


class TwinEngine:
    def __init__(self, settings: Settings, storage: Storage, model: HybridModel | None = None):
        self.s = settings
        self.db = storage
        self.model = model or HybridModel.load(settings.model_path)
        self.hives: dict[str, HiveTwin] = {}
        self.lock = threading.RLock()
        self.listeners: list[Callable[[dict], None]] = []
        self.publish: Callable[[str, dict, bool], None] | None = None
        self.weather_rows: deque = deque(maxlen=int(96 * settings.buffer_days) + 200)
        self.forecast: pd.DataFrame | None = None
        self.weather_now: dict = {}
        self.clock = {"mode": "real", "ts": time.time(), "speed": 1.0, "recv": time.time(), "step_s": 900}
        self.truth: dict = {}
        self.lab_timeline: deque = deque(maxlen=200)
        self.pending_cmds: dict[str, dict] = {}
        self.mqtt_status = {"connected": False, "broker": f"{settings.mqtt_host}:{settings.mqtt_port}"}
        self.stats = {"msgs": 0, "start": time.time()}
        self._weather_cache = None
        self._last_open_meteo = 0.0
        self._dirty: set[str] = set()
        self._dirty_ev = threading.Event()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None

    # ================================================================== relógio
    def now(self) -> pd.Timestamp:
        """Tempo do gêmeo: relógio do mundo simulado (se ativo) ou tempo real."""
        c = self.clock
        if c["mode"] == "sim" and time.time() - c["recv"] < 30:
            return pd.Timestamp(c["ts"] + (time.time() - c["recv"]) * min(c["speed"], 3600), unit="s", tz="UTC")
        return pd.Timestamp(time.time(), unit="s", tz="UTC")

    def expected_interval_s(self) -> float:
        c = self.clock
        if c["mode"] == "sim" and c["speed"] > 0:
            return max(0.2, c["step_s"] / c["speed"])
        return 30.0

    # ================================================================== eventos de saída
    def emit(self, ev: dict):
        for fn in list(self.listeners):
            try:
                fn(ev)
            except Exception:  # pragma: no cover
                log.exception("listener")

    # ================================================================== roteamento MQTT
    def handle(self, topic: str, payload: bytes):
        self.stats["msgs"] += 1
        parts = topic.split("/")
        root = self.s.prefix.split("/")
        if parts[:len(root)] != root or len(parts) < len(root) + 2:
            return
        hive, kind = parts[len(root)], parts[len(root) + 1]
        try:
            data = json.loads(payload.decode("utf-8")) if payload else {}
        except Exception:
            log.warning("payload inválido em %s", topic)
            return
        with self.lock:
            if hive == "_world":
                self._on_world(kind, data)
            elif kind == "telemetry":
                self.on_telemetry(hive, data)
            elif kind == "status":
                self._on_status(hive, data)
            elif kind == "ack":
                self._on_ack(hive, data)

    def hive(self, name: str) -> HiveTwin:
        h = self.hives.get(name)
        if h is None:
            cfg = self.db.hive_config(name)
            cfg.setdefault("tare_kg", self.s.default_tare_kg)
            h = HiveTwin(name, cfg, self.s.buffer_days)
            self.hives[name] = h
            self.emit({"type": "hive_added", "hive": name})
        return h

    def on_telemetry(self, hive_name: str, data: dict):
        try:
            t = Telemetry.model_validate(data)
        except Exception as e:
            log.warning("telemetria inválida de %s: %s", hive_name, e)
            return
        row, faults = flatten(t)
        now_twin = self.now()
        if t.ts and t.ts > 1_000_000_000:
            ts = pd.Timestamp(t.ts, unit="s", tz="UTC")
            latency = (now_twin - ts).total_seconds() / max(self.clock["speed"], 1.0) \
                if self.clock["mode"] == "sim" else time.time() - t.ts
            latency = max(0.0, latency)  # relógios ligeiramente defasados não geram latência negativa
        else:
            ts = now_twin  # dispositivo sem relógio (ex.: ESP32 no Wokwi em modo acelerado)
            latency = None
        ts = ts.floor("s")
        h = self.hive(hive_name)
        if not h.add_reading(ts, row, t.seq, t.src, faults, latency):
            return
        self.db.add_reading(hive_name, int(ts.timestamp()), row)
        self.emit({"type": "reading", "hive": hive_name, "ts": int(ts.timestamp()), "data": h.latest,
                   "src": t.src, "faults": faults})
        if h.needs_analysis(ts):
            if self._worker is not None:
                self._dirty.add(hive_name)  # análise assíncrona (agrupa rajadas)
                self._dirty_ev.set()
            else:
                self._analyze(h)

    # ================================================================== análise
    def start_analysis_worker(self):
        """Roda as análises numa thread própria: a ingestão MQTT nunca espera o modelo, e várias
        leituras que chegam em rajada (ex.: aquecimento acelerado) viram UMA análise."""
        if self._worker is not None:
            return
        self._stop.clear()
        self._worker = threading.Thread(target=self._analysis_loop, name="twin-analysis", daemon=True)
        self._worker.start()

    def stop_analysis_worker(self):
        self._stop.set()
        self._dirty_ev.set()
        if self._worker is not None:
            self._worker.join(timeout=5)
        self._worker = None

    def _analysis_loop(self):
        while not self._stop.is_set():
            if not self._dirty_ev.wait(0.5):
                continue
            with self.lock:
                names = sorted(self._dirty)
                self._dirty.clear()
                self._dirty_ev.clear()
            for n in names:
                h = self.hives.get(n)
                if h is not None:
                    self._analyze(h)

    def _analyze(self, h: HiveTwin):
        with self.lock:  # instantâneo consistente das entradas
            df = h.frame()
            w = self.weather_frame()
            fc = self.forecast
            logdf = self.log_frame(h.name)
        try:
            a = h.analyze(w, fc, logdf, self.model, df=df)  # cálculo pesado fora da trava
        except Exception:
            log.exception("falha na análise de %s", h.name)
            return
        if not a:
            return
        with self.lock:
            self._commit(h, a)

    def _commit(self, h: HiveTwin, a: dict):
        h.commit_analysis(a)
        series = a.pop("series", [])
        for ts, rk, st in series[:-1]:
            self.db.add_analysis(h.name, ts, {"risks": rk, "state": st})
        self.db.add_analysis(h.name, a["ts"], {"risks": a["risks"], "state": {
            k: a["state"].get(k) for k in ("reserve_kg", "tb_expected", "strength", "t_brood")}})
        self.emit({"type": "analysis", "hive": h.name, **a})
        if h.needs_eval(pd.Timestamp(a["ts"], unit="s", tz="UTC")):
            opened, closed = h.evaluate_alerts(self.model)
            for al in opened:
                al["id"] = self.db.open_alert(al)
                self.emit({"type": "alert_open", "alert": al})
                self._push_risk_to_device(h)
            for al in closed:
                if "id" in al:
                    self.db.update_alert(al["id"], closed_at=al["closed_at"], risk=al.get("risk"))
                self.emit({"type": "alert_close", "alert": al})
            for al in h.alerts_open.values():
                if "id" in al:
                    self.db.update_alert(al["id"], risk=al.get("risk"), detail=al.get("detail"),
                                         explain=al.get("explain", []))
            if opened or closed:
                self._push_risk_to_device(h)
            self._auto_fan(h)

    # ================================================================== mundo simulado / clima
    def _on_world(self, kind: str, d: dict):
        if kind == "clock":
            self.clock.update(mode="sim", ts=float(d["ts"]), speed=float(d.get("speed", 1.0)),
                              recv=time.time(), step_s=float(d.get("step_s", 900)), paused=d.get("paused", False))
            self.emit({"type": "clock", **self.clock_info()})
        elif kind == "weather":
            ts = pd.Timestamp(d["ts"], unit="s", tz="UTC")
            row = {c: d.get(c) for c in WEATHER_COLS}
            self.add_weather(ts, row)
            if d.get("series"):
                s = pd.DataFrame(d["series"], columns=["ts", "t_amb", "solar", "rain_mmph"])
                s.index = pd.to_datetime(s.pop("ts"), unit="s", utc=True)
                self.forecast = s
            self.emit({"type": "weather", "ts": int(ts.timestamp()), **row})
        elif kind == "truth":
            self.truth = d
            self.emit({"type": "truth", **d})
        elif kind == "events":
            self.lab_timeline.appendleft(d)
            self.emit({"type": "lab_event", **d})

    def add_weather(self, ts: pd.Timestamp, row: dict):
        self.weather_rows.append((ts, row))
        self.weather_now = {"ts": int(ts.timestamp()), **row}
        self._weather_cache = None
        if int(ts.timestamp()) % 3600 == 0:
            self.db.add_weather(int(ts.timestamp()), row)

    def weather_frame(self) -> pd.DataFrame | None:
        if self._weather_cache is not None:
            return self._weather_cache
        if not self.weather_rows:
            return None
        idx = pd.DatetimeIndex([r[0] for r in self.weather_rows])
        df = pd.DataFrame([r[1] for r in self.weather_rows], index=idx).astype(float)
        df = df[~df.index.duplicated(keep="last")].sort_index()
        self._weather_cache = df
        return df

    def refresh_real_weather(self):
        """Modo tempo real: clima e previsão da API pública Open-Meteo (a cada 30 min)."""
        if self.clock["mode"] == "sim" or time.time() - self._last_open_meteo < 1800:
            return
        self._last_open_meteo = time.time()
        from simulator.weather import fetch_open_meteo
        df = fetch_open_meteo(self.s.lat, self.s.lon)
        if df is None:
            return
        now = pd.Timestamp.now(tz="UTC")
        steps24 = 96
        t = df["t_amb"]
        fut24 = t.rolling(steps24).max().shift(-steps24)
        fut48 = t.rolling(2 * steps24).max().shift(-2 * steps24)
        sol = df["solar"].rolling(steps24).max().shift(-steps24)
        rain = (df["rain_mmph"].rolling(steps24).sum() / 4).shift(-steps24)
        df = df.assign(fc_tmax_24h=fut24, fc_tmax_48h=fut48, fc_solar_pk_24h=sol, fc_rain_24h=rain)
        with self.lock:
            for ts, r in df[df.index <= now].iterrows():
                self.add_weather(ts, {c: (None if pd.isna(r.get(c)) else float(r.get(c))) for c in WEATHER_COLS})
            self.forecast = df[df.index > now][["t_amb", "solar", "rain_mmph"]].iloc[::4]

    # ================================================================== dispositivos
    def _on_status(self, hive: str, d: dict):
        h = self.hive(hive)
        h.device = {**h.device, **d, "online": d.get("online", d.get("state") == "online")}
        self.emit({"type": "device", "hive": hive, "device": h.device})

    def _on_ack(self, hive: str, d: dict):
        cid = d.get("id")
        ok = bool(d.get("ok", True))
        if cid:
            self.db.ack_command(cid, ok, int(time.time()))
            self.pending_cmds.pop(cid, None)
        if d.get("cmd") == "fan" and "on" in d:
            self.hive(hive).fan_reported = bool(d["on"])
        self.emit({"type": "ack", "hive": hive, **d})

    def send_command(self, hive: str, cmd: dict, origin: str = "usuario") -> dict:
        cid = uuid.uuid4().hex[:10]
        msg = {"id": cid, **cmd, "origin": origin, "ts": int(time.time())}
        self.db.add_command(cid, hive, cmd, int(time.time()), origin)
        self.pending_cmds[cid] = {"hive": hive, "cmd": cmd, "sent": time.time()}
        if self.publish:
            self.publish(f"{self.s.prefix}/{hive}/cmd", msg, False)
        self.emit({"type": "command", "hive": hive, "command": msg})
        return msg

    def _push_risk_to_device(self, h: HiveTwin):
        """Sincronização bidirecional: o nó físico exibe o nível de risco calculado pelo gêmeo."""
        if not h.analysis:
            return
        r = h.analysis.get("risks", {})
        lvl = h.summary(time.time(), self.expected_interval_s())["level"]
        cmd = {"cmd": "risk", "level": lvl, **{k: round(r.get(k) or 0, 2) for k in KINDS},
               "alerts": [a["kind"] for a in h.alerts_open.values()]}
        if self.publish:
            self.publish(f"{self.s.prefix}/{h.name}/cmd", {"id": "risk", **cmd}, True)

    def _auto_fan(self, h: HiveTwin):
        """Controle em malha fechada opcional: liga a ventilação quando o gêmeo prevê estresse térmico."""
        if not h.cfg.get("auto_fan"):
            return
        r = (h.analysis.get("risks") or {}).get("heat") or 0
        tb = h.latest.get("t_brood_c") or 0
        thr = self.model.thresholds.get("heat", 0.5)
        want = None
        if r >= thr or tb >= 35.8:
            want = True
        elif r < 0.6 * thr and tb < 35.0:
            want = False
        if want is not None and want != h.fan_auto_state:
            h.fan_auto_state = want
            self.send_command(h.name, {"cmd": "fan", "on": want}, origin="gemeo-auto")

    # ================================================================== tarefas periódicas
    def tick(self):
        with self.lock:
            now_real = time.time()
            exp = self.expected_interval_s()
            for h in self.hives.values():
                st = h.sync_status(now_real, exp)
                if st == "offline" and "offline" not in h.alerts_open and h.last_seen_real:
                    al = dict(hive=h.name, kind="offline", severity="alta", title="Nó sem comunicação",
                              detail=f"Sem telemetria há {now_real - h.last_seen_real:.0f} s.",
                              action="Verificar energia/Wi-Fi do nó ESP32.", risk=1.0,
                              opened_at=int(self.now().timestamp()), explain=[])
                    al["id"] = self.db.open_alert(al)
                    h.alerts_open["offline"] = al
                    self.emit({"type": "alert_open", "alert": al})
                elif st != "offline" and "offline" in h.alerts_open:
                    al = h.alerts_open.pop("offline")
                    al["closed_at"] = int(self.now().timestamp())
                    self.db.update_alert(al["id"], closed_at=al["closed_at"])
                    self.emit({"type": "alert_close", "alert": al})
            for cid, p in list(self.pending_cmds.items()):
                if now_real - p["sent"] > 15:
                    self.pending_cmds.pop(cid)
                    self.emit({"type": "ack", "hive": p["hive"], "id": cid, "ok": False, "timeout": True,
                               "cmd": p["cmd"].get("cmd")})
            self.db.flush()
        self.refresh_real_weather()

    # ================================================================== consultas
    def clock_info(self) -> dict:
        return {"mode": self.clock["mode"], "ts": int(self.now().timestamp()), "speed": self.clock["speed"],
                "step_s": self.clock["step_s"], "paused": self.clock.get("paused", False)}

    def log_frame(self, hive: str) -> pd.DataFrame | None:
        rows = self.db.log(hive)
        rows = [r for r in rows if r["kind"] in ("inspection", "harvest", "feeding", "inspecao", "colheita",
                                                 "alimentacao")]
        if not rows:
            return None
        return pd.DataFrame({"ts": pd.to_datetime([r["ts"] for r in rows], unit="s", utc=True)})

    def apiary_snapshot(self) -> dict:
        with self.lock:
            now_real = time.time()
            exp = self.expected_interval_s()
            hives = [h.summary(now_real, exp) for h in sorted(self.hives.values(), key=lambda x: x.name)]
            fc = None
            if self.forecast is not None and len(self.forecast):
                f = self.forecast.iloc[:48]
                fc = [[int(t.timestamp()), round(float(a), 1), round(float(s), 2), round(float(r), 2)]
                      for t, a, s, r in zip(f.index, f["t_amb"], f["solar"], f["rain_mmph"])]
            return {
                "apiary": self.s.apiary, "clock": self.clock_info(), "weather": self.weather_now,
                "forecast": fc, "hives": hives, "mqtt": self.mqtt_status, "lab_mode": self.s.lab_mode,
                "model": {"trained": not self.model.meta.get("untrained", False),
                          "thresholds": self.model.thresholds, "fusion": self.model.fusion},
                "stats": {"msgs": self.stats["msgs"], "uptime_s": int(now_real - self.stats["start"])},
            }

    def hive_snapshot(self, name: str) -> dict | None:
        with self.lock:
            h = self.hives.get(name)
            if not h:
                return None
            s = h.summary(time.time(), self.expected_interval_s())
            s.update(analysis=h.analysis, config=h.cfg, alerts=list(h.alerts_open.values()),
                     commands=self.db.commands(name, 15), log=self.db.log(name)[:30],
                     truth=(self.truth.get("hives") or {}).get(name))
            return s

    def history(self, name: str, hours: float = 72, max_points: int = 600) -> dict:
        with self.lock:
            h = self.hives.get(name)
            if not h:
                return {}
            df = h.frame()
            if df.empty:
                return {"ts": []}
            end = df.index[-1]
            df = df[df.index >= end - pd.Timedelta(hours=hours)]
            w = self.weather_frame()
            risk = list(h.risk_hist)
        step = max(1, len(df) // max_points)
        d = df.iloc[::step]
        out = {"ts": [int(t.timestamp()) for t in d.index]}
        for c in ["weight_kg", "t_brood_c", "t_hive_c", "rh_hive", "f_dom_hz", "snd_rms", "piping_ratio",
                  "band_100_200", "band_200_300", "band_300_400", "band_400_500", "band_500_600",
                  "vib_rms_mg", "tilt_deg", "in_pm", "out_pm", "fan"]:
            if c in d:
                out[c] = [None if (v is None or (isinstance(v, float) and np.isnan(v))) else round(float(v), 4)
                          for v in d[c].values]
        if w is not None and len(w):
            ww = w[(w.index >= d.index[0]) & (w.index <= d.index[-1])]
            st = max(1, len(ww) // max_points)
            ww = ww.iloc[::st]
            out["weather"] = {"ts": [int(t.timestamp()) for t in ww.index],
                              "t_amb": [None if pd.isna(v) else round(float(v), 2) for v in ww["t_amb"]],
                              "rain_mmph": [None if pd.isna(v) else round(float(v), 2) for v in ww["rain_mmph"]]}
        t0 = int((end - pd.Timedelta(hours=hours)).timestamp())
        rk = [r for r in risk if r[0] >= t0]
        out["risk"] = {"ts": [r[0] for r in rk], **{k: [r[1].get(k) for r in rk] for k in KINDS}}
        an = self.db.analysis(name, t0)
        out["model"] = {"ts": [a[0] for a in an], "tb_expected": [a[1]["state"].get("tb_expected") for a in an],
                        "reserve_kg": [a[1]["state"].get("reserve_kg") for a in an]}
        return out

    # ================================================================== restauração
    def restore(self):
        """Recarrega o buffer do gêmeo do SQLite (o gêmeo sobrevive a reinícios)."""
        last = self.db.last_ts()
        if not last:
            return 0
        since = int(last - self.s.buffer_days * 86400)
        n = 0
        for wts, wrow in self.db.weather(since):
            self.weather_rows.append((pd.Timestamp(wts, unit="s", tz="UTC"), wrow))
        for name in self.db.hives_with_data():
            h = self.hive(name)
            for ts, row in self.db.readings(name, since):
                h.add_reading(pd.Timestamp(ts, unit="s", tz="UTC"), row, None, "db", [], None)
                n += 1
            h.last_seen_real = None
            for al in self.db.alerts(active=True, hive=name):
                h.alerts_open[al["kind"]] = al
            for ts, an in self.db.analysis(name, since):  # histórico de risco
                if an.get("risks") and (not h.risk_hist or ts > h.risk_hist[-1][0]):
                    h.risk_hist.append((ts, an["risks"]))
            if h.rows:
                try:
                    self._analyze(h)
                except Exception:
                    log.exception("restore")
        return n
