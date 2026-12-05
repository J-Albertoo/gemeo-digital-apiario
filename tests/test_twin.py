"""Testes do gêmeo: contrato MQTT, motor de estado, API REST e ponte MQTT.

O mundo simulado publica diretamente no motor (sem broker), exercitando o caminho completo:
payload v1 → validação → features → física + ML → riscos/alertas → API.
"""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from twin.api import create_app
from twin.bridge import Bridge
from twin.config import Settings
from twin.engine import TwinEngine
from twin.schema import Telemetry, flatten
from twin.storage import Storage

PAYLOAD = {
    "v": 1, "hive": "colmeia-esp32", "seq": 42, "ts": 0, "uptime_s": 420, "src": "esp32",
    "weight_kg": 47.31, "t_brood_c": 34.56, "t_hive_c": 31.2, "rh_hive": 58.4,
    "sound": {"f_dom_hz": 236.7, "rms": 0.12, "piping_ratio": 0.08, "bands": [0.01, 0.88, 0.01, 0.09, 0.01]},
    "vib": {"rms_mg": 9.4, "tilt_deg": 1.1}, "traffic": {"in_pm": 41.0, "out_pm": 44.0}, "fan": False, "rssi": -61,
}


def test_schema_flatten_and_faults():
    row, faults = flatten(Telemetry.model_validate(PAYLOAD))
    assert row["weight_kg"] == 47.31 and row["band_200_300"] == 0.88 and row["in_pm"] == 41.0
    assert faults == []
    bad = {**PAYLOAD, "t_brood_c": -127.0}  # DS18B20 desconectado
    _, faults = flatten(Telemetry.model_validate(bad))
    assert "t_brood_c" in " ".join(faults)


@pytest.fixture(scope="module")
def fed_engine(tmp_path_factory):
    """Motor do gêmeo alimentado por 2 colmeias virtuais durante ~2 dias simulados."""
    from simulator.world import World

    tmp = tmp_path_factory.mktemp("twin")
    s = Settings(apiary="teste", db_path=tmp / "twin.db")
    eng = TwinEngine(s, Storage(s.db_path))
    sent = []
    eng.publish = lambda topic, payload, retain=False: sent.append((topic, payload, retain))
    w = World("127.0.0.1", 1, "teste", n_hives=2, speed=900, scenario="none", warmup_days=0)
    w.client.loop_stop()

    def route(topic, payload, qos=0, retain=False):
        if isinstance(payload, str):
            payload = payload.encode()
        eng.handle(topic, payload)

    w.client.publish = route
    eng.start_analysis_worker()  # como no servidor: análise assíncrona que agrupa rajadas
    for _ in range(2 * 96):
        w.step_once()
    eng.stop_analysis_worker()
    for h in list(eng.hives.values()):
        eng._analyze(h)  # análise final síncrona, com todos os dados
    return eng, sent


def test_engine_builds_state_and_risks(fed_engine):
    eng, _ = fed_engine
    assert set(eng.hives) == {"colmeia-01", "colmeia-02"}
    h = eng.hives["colmeia-01"]
    assert h.analysis, "o gêmeo deveria ter analisado a colmeia"
    risks = h.analysis["risks"]
    assert set(risks) == {"swarm", "heat", "food", "queen"}
    assert all(0.0 <= (v or 0) <= 1.0 for v in risks.values())
    st = h.analysis["state"]
    assert 30 < st["t_brood"] < 38 and st["reserve_kg"] is not None
    assert eng.clock["mode"] == "sim"
    # predição em lote: o histórico de risco cobre os passos de 15 min mesmo com análises agrupadas
    ts = [r[0] for r in h.risk_hist]
    assert ts == sorted(ts) and len(ts) >= 150


def test_engine_command_roundtrip(fed_engine):
    eng, sent = fed_engine
    msg = eng.send_command("colmeia-01", {"cmd": "fan", "on": True})
    topic, payload, _ = sent[-1]
    assert topic.endswith("/colmeia-01/cmd") and payload["cmd"] == "fan"
    assert msg["id"] in eng.pending_cmds
    eng.handle(f"{eng.s.prefix}/colmeia-01/ack",
               json.dumps({"id": msg["id"], "cmd": "fan", "ok": True, "on": True}).encode())
    assert msg["id"] not in eng.pending_cmds
    assert eng.hives["colmeia-01"].fan_reported is True


def test_api_endpoints(fed_engine):
    eng, sent = fed_engine
    app = create_app(eng.s, start_mqtt=False, engine=eng)
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        hives = c.get("/api/hives").json()
        names = {h["hive"] for h in (hives if isinstance(hives, list) else hives["hives"])}
        assert "colmeia-01" in names
        d = c.get("/api/hives/colmeia-01").json()
        assert "risks" in json.dumps(d)
        hist = c.get("/api/hives/colmeia-01/history", params={"hours": 24}).json()
        assert hist
        assert c.get("/api/hives/nao-existe").status_code == 404
        r = c.post("/api/hives/colmeia-01/command", json={"cmd": "identify"})
        assert r.status_code == 200 and sent[-1][1]["cmd"] == "identify"
        assert c.post("/api/hives/colmeia-01/command", json={"cmd": "formatar"}).status_code == 400
        csv = c.get("/api/hives/colmeia-01/export.csv")
        assert csv.status_code == 200 and "weight_kg" in csv.text.splitlines()[0]
        assert c.get("/").status_code == 200  # painel estático


def test_esp32_payload_is_accepted(fed_engine):
    eng, _ = fed_engine
    eng.handle(f"{eng.s.prefix}/colmeia-esp32/telemetry", json.dumps(PAYLOAD).encode())
    eng.handle(f"{eng.s.prefix}/colmeia-esp32/status", json.dumps({"state": "online", "fw": "1.0.0"}).encode())
    h = eng.hives["colmeia-esp32"]
    assert h.latest["weight_kg"] == 47.31 and h.src == "esp32"
    assert h.device["online"] is True


def test_bridge_maps_topics_both_ways():
    b = Bridge("remote", 1883, "remoto", "local", 1883, "local", hives=["+"])
    up, down = [], []
    b.local.publish = lambda t, p, qos=0, retain=False: up.append((t, p, retain))
    b.remote.publish = lambda t, p, qos=0, retain=False: down.append((t, p, retain))
    # comando para colmeia que nunca apareceu do lado remoto: não desce (protege o broker público)
    b._down(None, None, SimpleNamespace(topic="apiario/v1/local/colmeia-01/cmd", payload=b"{}", retain=False))
    assert down == []
    b._up(None, None, SimpleNamespace(topic="apiario/v1/remoto/colmeia-esp32/status", payload=b"on", retain=True))
    assert up == [("apiario/v1/local/colmeia-esp32/status", b"on", True)]
    b._down(None, None, SimpleNamespace(topic="apiario/v1/local/colmeia-esp32/cmd", payload=b"x", retain=False))
    assert down == [("apiario/v1/remoto/colmeia-esp32/cmd", b"x", False)]
