"""Ponte MQTT entre um broker remoto (público) e o broker local do gêmeo.

Por que existe: no Wokwi gratuito o ESP32 simulado só alcança a internet (gateway público),
então ele publica num broker público (ex.: broker.hivemq.com). A ponte traz essas mensagens
para o broker local, onde o gêmeo e as colmeias virtuais conversam, e leva os comandos de volta.

  remoto  apiario/v1/<apiário-remoto>/<colmeia>/{telemetry,status,ack}  →  local   apiario/v1/<apiário-local>/<colmeia>/…
  local   apiario/v1/<apiário-local>/<colmeia>/cmd                       →  remoto  apiario/v1/<apiário-remoto>/<colmeia>/cmd

Os sentidos são disjuntos (dados sobem, comandos descem), então não há laço de mensagens.
Equivale à configuração de "bridge" do Mosquitto (infra/mosquitto.conf), mas roda sem Docker.

Uso:
  python -m twin.bridge --remote-host broker.hivemq.com --remote-apiary gemeo-apiario-demo \
                        --local-apiary apiario-demo --hives colmeia-esp32
"""
from __future__ import annotations

import argparse
import logging
import time
import uuid

import paho.mqtt.client as mqtt

log = logging.getLogger("bridge")
UP = ("telemetry", "status", "ack")


class Bridge:
    def __init__(self, remote_host, remote_port, remote_apiary, local_host, local_port, local_apiary,
                 hives=("colmeia-esp32",), root="apiario/v1"):
        self.root = root
        self.r_prefix = f"{root}/{remote_apiary}"
        self.l_prefix = f"{root}/{local_apiary}"
        self.hives = set(hives)
        self.any_hive = "+" in self.hives
        self.seen: set[str] = set()
        self.stats = {"up": 0, "down": 0}
        sid = uuid.uuid4().hex[:6]
        self.remote = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"gemeo-bridge-r-{sid}")
        self.local = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"gemeo-bridge-l-{sid}")
        self.remote.on_connect = self._on_remote_connect
        self.local.on_connect = self._on_local_connect
        self.remote.on_message = self._up
        self.local.on_message = self._down
        for c in (self.remote, self.local):
            c.reconnect_delay_set(1, 30)
        self.remote.connect_async(remote_host, remote_port, keepalive=60)
        self.local.connect_async(local_host, local_port, keepalive=60)

    # ------------------------------------------------------------------ conexões
    def _on_remote_connect(self, client, userdata, flags, reason, props=None):
        log.info("remoto conectado (%s)", reason)
        targets = ["+"] if self.any_hive else sorted(self.hives)
        for h in targets:
            for kind in UP:
                client.subscribe(f"{self.r_prefix}/{h}/{kind}", qos=1)

    def _on_local_connect(self, client, userdata, flags, reason, props=None):
        log.info("local conectado (%s)", reason)
        targets = ["+"] if self.any_hive else sorted(self.hives)
        for h in targets:
            client.subscribe(f"{self.l_prefix}/{h}/cmd", qos=1)

    # ------------------------------------------------------------------ encaminhamento
    def _up(self, client, userdata, msg):
        hive, kind = msg.topic.split("/")[-2:]
        self.seen.add(hive)
        self.local.publish(f"{self.l_prefix}/{hive}/{kind}", msg.payload, qos=1, retain=msg.retain)
        self.stats["up"] += 1
        log.debug("↑ %s/%s (%d B)", hive, kind, len(msg.payload))

    def _down(self, client, userdata, msg):
        hive = msg.topic.split("/")[-2]
        # com "+", só desce comando para colmeias que de fato existem do lado remoto
        # (evita despejar no broker público os comandos das colmeias virtuais locais)
        if self.any_hive and hive not in self.seen:
            return
        self.remote.publish(f"{self.r_prefix}/{hive}/cmd", msg.payload, qos=1, retain=msg.retain)
        self.stats["down"] += 1
        log.debug("↓ %s/cmd", hive)

    def start(self):
        self.remote.loop_start()
        self.local.loop_start()
        return self

    def stop(self):
        for c in (self.remote, self.local):
            c.loop_stop()
            c.disconnect()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remote-host", default="broker.hivemq.com")
    ap.add_argument("--remote-port", type=int, default=1883)
    ap.add_argument("--remote-apiary", default="gemeo-apiario-demo")
    ap.add_argument("--local-host", default="localhost")
    ap.add_argument("--local-port", type=int, default=1883)
    ap.add_argument("--local-apiary", default="apiario-demo")
    ap.add_argument("--hives", default="colmeia-esp32", help="lista separada por vírgula, ou + para todas")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    b = Bridge(a.remote_host, a.remote_port, a.remote_apiary, a.local_host, a.local_port, a.local_apiary,
               hives=[h.strip() for h in a.hives.split(",") if h.strip()]).start()
    log.info("ponte %s:%d/%s  ⇄  %s:%d/%s  (colmeias: %s)", a.remote_host, a.remote_port, b.r_prefix,
             a.local_host, a.local_port, b.l_prefix, a.hives)
    try:
        while True:
            time.sleep(30)
            log.info("mensagens: ↑ %d  ↓ %d  · nós remotos vistos: %s", b.stats["up"], b.stats["down"],
                     ", ".join(sorted(b.seen)) or "nenhum")
    except KeyboardInterrupt:
        b.stop()


if __name__ == "__main__":
    main()
