"""API REST + WebSocket do gêmeo digital e servidor do painel web."""
from __future__ import annotations

import asyncio
import io
import json
import math
import logging
import time
from contextlib import asynccontextmanager

import pandas as pd
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from twin.config import ROOT, Settings, settings as default_settings
from twin.engine import TwinEngine
from twin.mqtt_client import MqttBridge
from twin.storage import Storage

log = logging.getLogger("twin.api")
DASHBOARD = ROOT / "dashboard"


class CommandIn(BaseModel):
    cmd: str
    on: bool | None = None
    s: float | None = None
    value: float | None = None


class ConfigIn(BaseModel):
    tare_kg: float | None = None
    auto_fan: bool | None = None
    label: str | None = None


class LogIn(BaseModel):
    kind: str = "inspection"           # inspection | harvest | feeding | treatment | note
    ts: int | None = None
    queen_seen: bool | None = None
    brood_frames: float | None = None
    queen_cells: bool | None = None
    kg: float | None = None
    notes: str | None = None
    apply_to_sim: bool = False


class InjectIn(BaseModel):
    event: str                          # swarm | heat_wave | dearth | queen_loss | harvest | feeding | inspection
    hive: str | None = None
    in_hours: float = 0.0
    days: float | None = None
    intensity: float | None = None
    kg: float | None = None


class WsHub:
    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.q: asyncio.Queue | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

    def push(self, ev: dict):
        if self.loop and self.q is not None:
            self.loop.call_soon_threadsafe(self._put, ev)

    def _put(self, ev):
        if self.q.qsize() < 5000:
            self.q.put_nowait(ev)

    async def run(self):
        while True:
            ev = await self.q.get()
            if not self.clients:
                continue
            msg = json.dumps(ev, default=str, separators=(",", ":"))
            dead = []
            for ws in list(self.clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.clients.discard(ws)


def _finite(o):
    """NaN/Infinito não existem em JSON: viram null."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_finite(v) for v in o]
    return o


def create_app(settings: Settings | None = None, start_mqtt: bool = True, engine: TwinEngine | None = None) -> FastAPI:
    s = settings or default_settings
    storage = Storage(s.db_path)
    eng = engine or TwinEngine(s, storage)
    hub = WsHub()
    eng.listeners.append(hub.push)
    bridge: MqttBridge | None = None

    def on_mqtt_status(ok: bool):
        eng.mqtt_status["connected"] = ok
        hub.push({"type": "mqtt", **eng.mqtt_status})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal bridge
        hub.loop = asyncio.get_running_loop()
        hub.q = asyncio.Queue()
        n = eng.restore()
        log.info("gêmeo restaurado com %d leituras do banco", n)
        tasks = [asyncio.create_task(hub.run())]
        eng.start_analysis_worker()
        if start_mqtt:
            bridge = MqttBridge(s, eng.handle, on_mqtt_status)
            eng.publish = bridge.publish
            bridge.start()

        async def ticker():
            while True:
                await asyncio.sleep(2.0)
                try:
                    await asyncio.to_thread(eng.tick)
                except Exception:
                    log.exception("tick")
        tasks.append(asyncio.create_task(ticker()))
        yield
        for t in tasks:
            t.cancel()
        eng.stop_analysis_worker()
        if bridge:
            bridge.stop()
        storage.flush()

    app = FastAPI(title="Gêmeo Digital de um Apiário", version="1.0.0", lifespan=lifespan,
                  description="Monitoramento preditivo de estresse e risco de enxameação em colônias de abelhas.")
    app.state.engine = eng
    app.state.storage = storage

    def lab_publish(payload: dict):
        if not s.lab_mode:
            raise HTTPException(403, "modo laboratório desativado")
        if not eng.publish:
            raise HTTPException(503, "MQTT indisponível")
        eng.publish(f"{s.prefix}/_world/control", payload, False)

    # ------------------------------------------------------------------ REST
    @app.get("/api/health")
    def health():
        return {"ok": True, "mqtt": eng.mqtt_status, "hives": len(eng.hives), "clock": eng.clock_info()}

    @app.get("/api/apiary")
    def apiary():
        return eng.apiary_snapshot()

    @app.get("/api/hives")
    def hives():
        return eng.apiary_snapshot()["hives"]

    @app.get("/api/hives/{hive}")
    def hive(hive: str):
        snap = eng.hive_snapshot(hive)
        if snap is None:
            raise HTTPException(404, "colmeia desconhecida")
        return snap

    @app.get("/api/hives/{hive}/history")
    def history(hive: str, hours: float = 72, points: int = 600):
        if hive not in eng.hives:
            raise HTTPException(404, "colmeia desconhecida")
        return eng.history(hive, hours, points)

    @app.get("/api/hives/{hive}/export.csv")
    def export(hive: str, hours: float = 24 * 12):
        h = eng.hives.get(hive)
        if not h:
            raise HTTPException(404, "colmeia desconhecida")
        df = h.frame()
        if len(df):
            df = df[df.index >= df.index[-1] - pd.Timedelta(hours=hours)]
        buf = io.StringIO()
        df.to_csv(buf, index_label="ts")
        buf.seek(0)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": f"attachment; filename={hive}.csv"})

    @app.post("/api/hives/{hive}/command")
    def command(hive: str, c: CommandIn):
        if hive not in eng.hives:
            raise HTTPException(404, "colmeia desconhecida")
        if c.cmd not in ("fan", "tare", "interval", "identify", "reboot"):
            raise HTTPException(400, "comando inválido")
        if not eng.publish:
            raise HTTPException(503, "MQTT indisponível")
        body = {"cmd": c.cmd}
        if c.on is not None:
            body["on"] = c.on
        if c.s is not None:
            body["s"] = c.s
        with eng.lock:
            msg = eng.send_command(hive, body)
            if c.cmd == "fan":
                eng.hives[hive].fan_auto_state = c.on
        return msg

    @app.put("/api/hives/{hive}/config")
    def set_config(hive: str, c: ConfigIn):
        with eng.lock:
            h = eng.hive(hive)
            for k, v in c.model_dump(exclude_none=True).items():
                h.cfg[k] = v
            storage.set_hive_config(hive, h.cfg)
        return h.cfg

    @app.get("/api/hives/{hive}/log")
    def get_log(hive: str):
        return storage.log(hive)

    @app.post("/api/hives/{hive}/log")
    def add_log(hive: str, e: LogIn):
        ts = e.ts or int(eng.now().timestamp())
        data = e.model_dump(exclude={"kind", "ts", "apply_to_sim"}, exclude_none=True)
        lid = storage.add_log(hive, ts, e.kind, data)
        if e.apply_to_sim and e.kind in ("harvest", "feeding", "inspection") and s.lab_mode and eng.publish:
            eng.publish(f"{s.prefix}/_world/control",
                        {"action": "inject", "event": e.kind, "hive": hive, "kg": e.kg, "in_hours": 0}, False)
        ev = {"type": "log", "hive": hive, "id": lid, "ts": ts, "kind": e.kind, **data}
        hub.push(ev)
        return ev

    @app.get("/api/alerts")
    def alerts(active: bool | None = None, hive: str | None = None, limit: int = 200):
        return storage.alerts(active, hive, limit)

    @app.post("/api/alerts/{aid}/ack")
    def ack(aid: int):
        storage.update_alert(aid, ack=1)
        with eng.lock:
            for h in eng.hives.values():
                for al in h.alerts_open.values():
                    if al.get("id") == aid:
                        al["ack"] = True
        hub.push({"type": "alert_ack", "id": aid})
        return {"ok": True}

    @app.get("/api/validation")
    def validation():
        p = s.model_path.parent / "validation.json"
        if not p.exists():
            raise HTTPException(404, "rode `python -m models.evaluate` para gerar a validação")
        return JSONResponse(_finite(json.loads(p.read_text(encoding="utf-8"))))

    @app.get("/api/model")
    def model_info():
        m = eng.model
        return {"thresholds": m.thresholds, "fusion": m.fusion, "trained": not m.meta.get("untrained", False),
                "features": m.meta.get("features", []), "trained_on": m.meta.get("trained_on")}

    # ------------------------------------------------------------------ laboratório (simulação)
    @app.post("/api/lab/inject")
    def lab_inject(e: InjectIn):
        lab_publish({"action": "inject", **e.model_dump(exclude_none=True)})
        return {"ok": True}

    @app.post("/api/lab/speed")
    def lab_speed(value: float):
        lab_publish({"action": "speed", "value": value})
        return {"ok": True}

    @app.post("/api/lab/pause")
    def lab_pause(paused: bool = True):
        lab_publish({"action": "pause", "value": paused})
        return {"ok": True}

    @app.get("/api/lab/truth")
    def lab_truth():
        return {"truth": eng.truth, "timeline": list(eng.lab_timeline)}

    @app.post("/api/admin/reset")
    def reset():
        with eng.lock:
            storage.reset()
            eng.hives.clear()
            eng.weather_rows.clear()
            eng._weather_cache = None
            eng.lab_timeline.clear()
        hub.push({"type": "reset"})
        return {"ok": True}

    # ------------------------------------------------------------------ WebSocket
    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        hub.clients.add(websocket)
        try:
            await websocket.send_text(json.dumps({"type": "hello", "apiary": s.apiary, "t": time.time()}))
            while True:
                await websocket.receive_text()  # keep-alive / ping do cliente
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.discard(websocket)

    # ------------------------------------------------------------------ painel
    if DASHBOARD.exists():
        @app.middleware("http")
        async def no_stale_dashboard(request, call_next):
            # o navegador revalida HTML/JS/CSS a cada carga (ETag), então uma versão nova do painel aparece sem Ctrl+F5
            resp = await call_next(request)
            if not request.url.path.startswith(("/api/", "/ws")):
                resp.headers["Cache-Control"] = "no-cache"
            return resp

        @app.get("/")
        def index():
            return FileResponse(DASHBOARD / "index.html")
        app.mount("/", StaticFiles(directory=DASHBOARD), name="dashboard")
    return app
