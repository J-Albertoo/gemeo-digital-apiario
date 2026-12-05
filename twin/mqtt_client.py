"""Cliente MQTT do gêmeo (paho-mqtt 2.x) com reconexão automática."""
from __future__ import annotations

import json
import logging
import queue
import threading

import paho.mqtt.client as mqtt

from twin.config import Settings

log = logging.getLogger("twin.mqtt")


class MqttBridge:
    """Assina os tópicos do apiário e entrega as mensagens a um worker (fila) fora da thread de rede."""

    def __init__(self, settings: Settings, on_message, on_status=None, client_id: str = "gemeo-twin"):
        self.s = settings
        self.on_message = on_message
        self.on_status = on_status
        self.q: queue.Queue = queue.Queue(maxsize=20000)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{client_id}-{id(self) % 10000}",
                                  clean_session=True)
        if settings.mqtt_user:
            self.client.username_pw_set(settings.mqtt_user, settings.mqtt_pass)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_msg
        self.client.reconnect_delay_set(1, 10)
        self._worker = threading.Thread(target=self._run, daemon=True, name="twin-worker")
        self._stop = threading.Event()

    def start(self):
        self._worker.start()
        try:
            self.client.connect_async(self.s.mqtt_host, self.s.mqtt_port, keepalive=30)
        except Exception as e:  # pragma: no cover
            log.error("MQTT: %s", e)
        self.client.loop_start()

    def stop(self):
        self._stop.set()
        self.client.loop_stop()
        try:
            self.client.disconnect()
        except Exception:
            pass

    def publish(self, topic: str, payload: dict, retain: bool = False):
        self.client.publish(topic, json.dumps(payload, separators=(",", ":")), qos=1, retain=retain)

    # ---------------------------------------------------------------- callbacks
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        ok = not reason_code.is_failure if hasattr(reason_code, "is_failure") else reason_code == 0
        log.info("MQTT conectado a %s:%s (%s)", self.s.mqtt_host, self.s.mqtt_port, reason_code)
        if ok:
            p = self.s.prefix
            client.subscribe([(f"{p}/+/telemetry", 0), (f"{p}/+/status", 1), (f"{p}/+/ack", 1),
                              (f"{p}/_world/#", 0)])
        if self.on_status:
            self.on_status(bool(ok))

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        log.warning("MQTT desconectado (%s)", reason_code)
        if self.on_status:
            self.on_status(False)

    def _on_msg(self, client, userdata, msg):
        try:
            self.q.put_nowait((msg.topic, msg.payload))
        except queue.Full:  # pragma: no cover
            log.warning("fila cheia, descartando %s", msg.topic)

    def _run(self):
        while not self._stop.is_set():
            try:
                topic, payload = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.on_message(topic, payload)
            except Exception:
                log.exception("erro processando %s", topic)
