"""Mundo físico simulado ao vivo: apiário com nós ESP32 virtuais publicando via MQTT.

Representa o lado FÍSICO do gêmeo quando não há colmeias reais:
- cada colmeia virtual publica telemetria v1 (mesmo JSON do firmware) a cada passo de 15 min
  simulados; o relógio é acelerado (padrão: 1 s real = 15 min simulados)
- uma "estação meteorológica" publica clima observado e previsão (48 h)
- obedece comandos do gêmeo (ventilação, tara, intervalo) e responde com ACK — o efeito
  físico da ventilação entra no balanço térmico da colônia (malha fechada)
- aceita injeção de eventos pelo painel (modo laboratório): enxameação, onda de calor,
  escassez de néctar, perda de rainha, colheita, alimentação, inspeção
- publica a verdade de campo (estado oculto da colônia) para comparação no laboratório

Uso:  python -m simulator.world --mqtt-host localhost --hives 6 --speed 900 --scenario demo
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import time

import numpy as np
import pandas as pd
import paho.mqtt.client as mqtt

from simulator.colony import ApiarySim, Event, HiveConfig
from simulator.sensors import SensorNode, to_payload
from simulator.weather import STEP_MIN

log = logging.getLogger("world")

DEMO_HIVES = [
    HiveConfig("colmeia-01", adults0=36000, brood0=26000, stores0=18, tare=24.5, shade=0.6, max_lay=1800),
    HiveConfig("colmeia-02", adults0=22000, brood0=16000, stores0=12, tare=23.0, shade=0.05, max_lay=1500),
    HiveConfig("colmeia-03", adults0=14000, brood0=9000, stores0=5.2, tare=22.5, shade=0.5, max_lay=1300),
    HiveConfig("colmeia-04", adults0=33000, brood0=24000, stores0=20, tare=25.0, shade=0.85, max_lay=1750),
    HiveConfig("colmeia-05", adults0=26000, brood0=19000, stores0=14, tare=24.0, shade=0.4, max_lay=1600),
    HiveConfig("colmeia-06", adults0=18000, brood0=12000, stores0=9, tare=23.5, shade=0.15, max_lay=1400),
    HiveConfig("colmeia-07", adults0=30000, brood0=21000, stores0=16, tare=24.0, shade=0.5, max_lay=1650),
    HiveConfig("colmeia-08", adults0=24000, brood0=17000, stores0=11, tare=23.8, shade=0.3, max_lay=1550),
]


class World:
    def __init__(self, host: str, port: int, apiary: str, n_hives: int, speed: float, scenario: str,
                 warmup_days: float, topic_root: str = "apiario/v1", seed: int = 42):
        self.prefix = f"{topic_root}/{apiary}"
        self.speed = speed
        self.paused = False
        self.hives = DEMO_HIVES[:n_hives]
        self.names = [h.name for h in self.hives]
        self.rng = np.random.default_rng(seed)
        # o mundo começa alguns dias "no passado" para o gêmeo já ter histórico ao abrir o painel
        start = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=warmup_days)).floor("D") + pd.Timedelta(hours=3)
        self.sim = ApiarySim(self.hives, start, 400, seed=seed)
        self.sensors = SensorNode(len(self.hives), np.random.default_rng(seed + 1))
        self.tare_offset = np.zeros(len(self.hives))
        self.risk_leds = {n: {} for n in self.names}
        self.warmup_steps = int(warmup_days * 24 * 60 / STEP_MIN)
        self.cmd_q: queue.Queue = queue.Queue()
        self.timeline: list[dict] = []
        self.heat_flag = np.zeros(len(self.hives), bool)
        self.fc_bias = 0.0
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"gemeo-world-{os.getpid()}")
        self.client.will_set(f"{self.prefix}/_world/status", json.dumps({"online": False}), qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = lambda c, u, m: self.cmd_q.put((m.topic, m.payload))
        self.client.reconnect_delay_set(1, 10)
        self.client.connect_async(host, port, keepalive=30)
        self.client.loop_start()
        if scenario == "demo":
            self._demo_scenario(start, warmup_days)

    # ------------------------------------------------------------------ cenário
    def _demo_scenario(self, start: pd.Timestamp, warm: float):
        D = pd.Timedelta
        t0 = start + D(days=warm)
        ev = [
            Event("swarm", 0, t0 + D(hours=10), (t0 + D(days=4)).floor("D") + D(hours=16)),
            Event("dearth", 2, start - D(days=2), t0 + D(days=40), {"level": 0.0}),
            Event("heat_wave", None, (t0 + D(days=3)).floor("D"), (t0 + D(days=6)).floor("D"), {"intensity": 9.5}),
        ]
        for e in ev:
            self.sim.add_event(e)
            self._timeline(e, scheduled=True)

    def _timeline(self, e: Event, scheduled=False):
        item = {"ts": int(self.sim.now.timestamp()), "event": e.kind,
                "hive": None if e.hive is None else self.names[e.hive],
                "start": int(e.start.timestamp()), "end": int(e.end.timestamp()) if e.end is not None else None,
                "params": e.params, "scheduled": scheduled}
        self.timeline.append(item)
        self.pub("_world/events", item)

    # ------------------------------------------------------------------ MQTT
    def _on_connect(self, client, userdata, flags, rc, props=None):
        log.info("mundo conectado ao broker (%s)", rc)
        client.subscribe([(f"{self.prefix}/+/cmd", 1), (f"{self.prefix}/_world/control", 1)])
        client.publish(f"{self.prefix}/_world/status", json.dumps({"online": True}), qos=1, retain=True)
        for n in self.names:
            client.publish(f"{self.prefix}/{n}/status", json.dumps({
                "online": True, "fw": "virtual-node 1.0", "src": "virtual", "board": "ESP32 (simulado em Python)",
                "sensors": ["HX711", "DS18B20", "DHT22", "MIC+FFT", "MPU6050", "IR-gate"]}), qos=1, retain=True)
        for e in self.timeline:
            client.publish(f"{self.prefix}/_world/events", json.dumps(e), qos=0)

    def pub(self, sub: str, payload: dict, retain=False, qos=0):
        self.client.publish(f"{self.prefix}/{sub}", json.dumps(payload, separators=(",", ":")), qos=qos, retain=retain)

    def _handle(self, topic: str, payload: bytes):
        try:
            d = json.loads(payload.decode())
        except Exception:
            return
        parts = topic.split("/")
        if parts[-1] == "control":
            self._control(d)
            return
        hive = parts[-2]
        if hive not in self.names:
            return  # comando para um nó real (ESP32/Wokwi) — não é nosso
        k = self.names.index(hive)
        cmd = d.get("cmd")
        ok = True
        if cmd == "fan":
            self.sim.fan[k] = bool(d.get("on"))
        elif cmd == "tare":
            self.tare_offset[k] = -(self.sim.tare[k])
        elif cmd == "risk":
            self.risk_leds[hive] = d
            return  # mensagem retida de sincronização: sem ACK
        elif cmd == "interval" or cmd == "identify" or cmd == "reboot":
            pass
        else:
            ok = False
        self.pub(f"{hive}/ack", {"id": d.get("id"), "cmd": cmd, "ok": ok, "on": bool(self.sim.fan[k])}, qos=1)

    def _control(self, d: dict):
        a = d.get("action")
        if a == "speed":
            self.speed = float(max(1.0, min(36000.0, d.get("value", 900))))
        elif a == "pause":
            self.paused = bool(d.get("value", True))
        elif a == "inject":
            self._inject(d)

    def _inject(self, d: dict):
        D = pd.Timedelta
        kind = d.get("event")
        now = self.sim.now
        hive = d.get("hive")
        k = self.names.index(hive) if hive in self.names else None
        t = (now + D(hours=float(d.get("in_hours") or 0))).floor("15min")
        if kind == "swarm" and k is not None:
            days = float(d.get("days") or 3.0)
            e = Event("swarm", k, t, (t + D(days=days)).floor("15min"))
        elif kind == "heat_wave":
            days = float(d.get("days") or 3.0)
            st = t if d.get("in_hours") else (now + D(hours=24)).floor("h")
            e = Event("heat_wave", None, st, st + D(days=days), {"intensity": float(d.get("intensity") or 9.0)})
        elif kind == "dearth":
            e = Event("dearth", k, t, t + D(days=float(d.get("days") or 30)), {"level": 0.0})
        elif kind == "queen_loss" and k is not None:
            e = Event("queen_loss", k, t)
        elif kind in ("harvest", "feeding", "inspection") and k is not None:
            e = Event(kind, k, t, params={"kg": float(d.get("kg") or (10 if kind == "harvest" else 3))})
        else:
            return
        self.sim.add_event(e)
        self._timeline(e)

    # ------------------------------------------------------------------ previsão (estação/serviço)
    def _forecast(self, t: pd.Timestamp) -> dict:
        w = self.sim.weather
        fut = w.loc[t + pd.Timedelta(minutes=15): t + pd.Timedelta(hours=48)]
        f24 = fut.loc[: t + pd.Timedelta(hours=24)]
        rng = self.rng
        # mesmo modelo de erro do dataset de treino (simulator/weather.py::forecast_features):
        # viés AR(1) da rodada de previsão + ruído que cresce com o horizonte
        self.fc_bias = 0.995 * self.fc_bias + rng.normal(0, 0.06)
        bias = self.fc_bias
        out = {
            "fc_tmax_24h": round(float(f24["t_amb"].max() + bias + rng.normal(0, 0.6)), 2),
            "fc_tmax_48h": round(float(fut["t_amb"].max() + 1.4 * bias + rng.normal(0, 1.0)), 2),
            "fc_solar_pk_24h": round(float(np.clip(f24["solar"].max() + rng.normal(0, 0.08), 0, 1)), 3),
            "fc_rain_24h": round(float(f24["rain_mmph"].sum() / 4 * rng.lognormal(0, 0.35)), 1),
        }
        if int(t.timestamp()) % 3600 == 0:
            s = fut.iloc[3::4]
            err = np.cumsum(rng.normal(0, 0.1, len(s))) + bias
            out["series"] = [[int(ts.timestamp()), round(float(a + e), 2), round(float(so), 3), round(float(r), 2)]
                             for ts, a, so, r, e in zip(s.index, s["t_amb"], s["solar"], s["rain_mmph"], err)]
        return out

    # ------------------------------------------------------------------ laço principal
    def step_once(self, publish_truth=True):
        s = self.sim.step()
        t = s["ts"]
        r = self.sensors.read(s)
        r["weight_kg"] = np.round(r["weight_kg"] + self.tare_offset, 2)
        w = {"ts": int(t.timestamp()), "t_amb": s["t_amb"], "rh_amb": s["rh_amb"], "rain_mmph": s["rain_mmph"],
             "wind_kmh": s["wind_kmh"], "solar": s["solar"], **self._forecast(t)}
        self.pub("_world/weather", w)
        for k, name in enumerate(self.names):
            rssi = int(-58 - 6 * self.rng.random())
            p = to_payload(name, k, r, t, int(self.sensors.seq[k]), bool(self.sim.fan[k]), rssi)
            self.client.publish(f"{self.prefix}/{name}/telemetry", json.dumps(p, separators=(",", ":")), qos=0)
        self.pub("_world/clock", {"ts": int(t.timestamp()), "speed": self.speed, "step_s": STEP_MIN * 60,
                                  "paused": self.paused})
        # eventos que acontecem "no mundo" (verdade de campo)
        for k in np.where(s["swarm_now"])[0]:
            self.pub("_world/events", {"ts": int(t.timestamp()), "event": "swarm_takeoff", "hive": self.names[k],
                                       "start": int(t.timestamp())})
        hot = s["t_brood"] > 36.0
        for k in np.where(hot & ~self.heat_flag)[0]:
            self.pub("_world/events", {"ts": int(t.timestamp()), "event": "heat_stress_onset",
                                       "hive": self.names[k], "start": int(t.timestamp())})
        self.heat_flag = hot | (self.heat_flag & (s["t_brood"] > 35.5))
        if publish_truth:
            self.pub("_world/truth", {"ts": int(t.timestamp()), "hives": {
                # alimento armazenado = mel maduro + néctar em maturação (é o que a balança enxerga)
                n: {"stores_kg": round(float(s["stores"][k] + s["unripe"][k]), 2), "brood": int(s["brood"][k]),
                    "adults": int(s["hive_bees"][k] + s["foragers"][k]), "foragers_out": int(s["foragers_out"][k]),
                    "t_brood": round(float(s["t_brood"][k]), 2), "pre_swarm": bool(s["pre_swarm"][k]),
                    "queenless": bool(s["queenless"][k]), "fan": bool(s["fan"][k]),
                    "nectar": round(float(np.atleast_1d(s["nectar"])[k]), 2)}
                for k, n in enumerate(self.names)}})

    def run(self):
        print(f"Mundo simulado: {len(self.names)} colmeias, aquecimento de {self.warmup_steps} passos, "
              f"velocidade {self.speed:.0f}x  ->  {self.prefix}/#")
        for _ in range(100):
            if self.client.is_connected():
                break
            time.sleep(0.1)
        # aquecimento: histórico inicial publicado rapidamente (~25 passos/s)
        for i in range(self.warmup_steps):
            self.step_once(publish_truth=(i % 4 == 0))
            time.sleep(0.04)
            self._drain()
        print("Aquecimento concluído — tempo simulado:", self.sim.now)
        while True:
            t_start = time.time()
            self._drain()
            if not self.paused:
                self.step_once()
            dt = (STEP_MIN * 60) / self.speed
            while time.time() - t_start < dt:
                self._drain()
                time.sleep(min(0.05, dt))
                if self.paused:
                    self.pub("_world/clock", {"ts": int(self.sim.now.timestamp()), "speed": self.speed,
                                              "step_s": STEP_MIN * 60, "paused": True})
                    time.sleep(0.5)

    def _drain(self):
        while True:
            try:
                topic, payload = self.cmd_q.get_nowait()
            except queue.Empty:
                return
            self._handle(topic, payload)


def main():
    ap = argparse.ArgumentParser(description="Mundo físico simulado (nós ESP32 virtuais via MQTT)")
    ap.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    ap.add_argument("--apiary", default=os.environ.get("APIARY_ID", "apiario-demo"))
    ap.add_argument("--hives", type=int, default=6)
    ap.add_argument("--speed", type=float, default=900.0, help="segundos simulados por segundo real")
    ap.add_argument("--warmup-days", type=float, default=4.0)
    ap.add_argument("--scenario", choices=["demo", "none"], default="demo")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    World(a.mqtt_host, a.mqtt_port, a.apiary, min(a.hives, len(DEMO_HIVES)), a.speed, a.scenario,
          a.warmup_days, seed=a.seed).run()


if __name__ == "__main__":
    main()
