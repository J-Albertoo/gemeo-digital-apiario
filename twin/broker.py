"""Broker MQTT embutido (amqtt) para rodar a demonstração sem Docker/Mosquitto.

Uso:  python -m twin.broker [--port 1883] [--ws-port 9001]

Em produção/aula prefira o Mosquitto (docker compose up). Este broker serve para testes
locais rápidos e para o CI.
"""
from __future__ import annotations

import argparse
import asyncio
import logging


def make_config(port: int = 1883, ws_port: int | None = 9001) -> dict:
    listeners = {"default": {"type": "tcp", "bind": f"0.0.0.0:{port}"}}
    if ws_port:
        listeners["ws"] = {"type": "ws", "bind": f"0.0.0.0:{ws_port}"}
    return {
        "listeners": listeners,
        "plugins": {
            "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True},
        },
    }


async def serve(port: int, ws_port: int | None):
    from amqtt.broker import Broker
    broker = Broker(make_config(port, ws_port))
    await broker.start()
    print(f"Broker MQTT embutido ouvindo em tcp://0.0.0.0:{port}" + (f" e ws://0.0.0.0:{ws_port}" if ws_port else ""))
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await broker.shutdown()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--ws-port", type=int, default=9001)
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    for name in ("amqtt", "transitions", "amqtt.broker", "amqtt.mqtt.protocol.handler"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        asyncio.run(serve(a.port, a.ws_port or None))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
