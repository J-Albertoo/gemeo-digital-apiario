"""Sobe a demonstração completa com um comando (sem Docker):

    broker MQTT embutido  +  mundo simulado (colmeias/ESP32 virtuais)  +  gêmeo (API + painel)

Uso:
    python scripts/run_demo.py                      # broker local na porta 1883
    python scripts/run_demo.py --external-broker    # usa MQTT_HOST/MQTT_PORT (ex.: Mosquitto)
    python scripts/run_demo.py --speed 1800 --hives 8
    python scripts/run_demo.py --esp32 --no-world   # só o ESP32 do Wokwi (via broker público + ponte)
    python scripts/run_demo.py --esp32 --speed 60   # ESP32 do Wokwi junto das colmeias virtuais

Abra http://localhost:8000 . Ctrl+C encerra tudo.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def port_open(host, port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def register_tares(http_port: int, n_hives: int):
    """Cadastra no gêmeo a tara de cada caixa do mundo simulado, como o apicultor faria ao pesar a
    caixa vazia numa balança comum (resolução de 0,5 kg). Sem isso o gêmeo usa a tara padrão (24 kg)."""
    sys.path.insert(0, str(ROOT))
    from simulator.world import DEMO_HIVES

    for _ in range(60):
        if port_open("127.0.0.1", http_port):
            break
        time.sleep(0.5)
    for h in DEMO_HIVES[:n_hives]:
        body = json.dumps({"tare_kg": round(h.tare * 2) / 2}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{http_port}/api/hives/{h.name}/config", data=body,
                                     method="PUT", headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5).read()
        except OSError as e:
            print(f"aviso: não consegui cadastrar a tara de {h.name}: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--external-broker", action="store_true")
    ap.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    ap.add_argument("--http-port", type=int, default=8000)
    ap.add_argument("--hives", type=int, default=6)
    ap.add_argument("--speed", type=float, default=900)
    ap.add_argument("--warmup-days", type=float, default=4)
    ap.add_argument("--no-world", action="store_true", help="só broker + gêmeo (ex.: apenas o ESP32 do Wokwi)")
    ap.add_argument("--keep-db", action="store_true", help="não apaga o histórico do gêmeo")
    ap.add_argument("--esp32", action="store_true",
                    help="liga a ponte MQTT para o ESP32 do Wokwi (broker público → broker local)")
    ap.add_argument("--remote-host", default="broker.hivemq.com")
    ap.add_argument("--remote-apiary", default="gemeo-apiario-demo", help="APIARY_ID gravado no firmware")
    a = ap.parse_args()
    py = sys.executable
    env = {**os.environ, "PYTHONPATH": str(ROOT), "MQTT_HOST": a.mqtt_host, "MQTT_PORT": str(a.mqtt_port),
           "PYTHONIOENCODING": "utf-8"}
    procs = []
    try:
        if not a.external_broker:
            if port_open("127.0.0.1", a.mqtt_port):
                print(f"Porta {a.mqtt_port} já em uso — assumindo broker MQTT existente.")
            else:
                procs.append(subprocess.Popen([py, "-m", "twin.broker", "--port", str(a.mqtt_port)], cwd=ROOT, env=env))
                for _ in range(50):
                    if port_open("127.0.0.1", a.mqtt_port):
                        break
                    time.sleep(0.2)
        twin_cmd = [py, "-m", "twin", "--port", str(a.http_port)]
        if not a.keep_db:
            twin_cmd.append("--fresh")
        procs.append(subprocess.Popen(twin_cmd, cwd=ROOT, env=env))
        time.sleep(2.5)
        if not a.no_world:
            register_tares(a.http_port, a.hives)
            procs.append(subprocess.Popen([py, "-m", "simulator.world", "--hives", str(a.hives), "--speed",
                                           str(a.speed), "--warmup-days", str(a.warmup_days)], cwd=ROOT, env=env))
        if a.esp32:
            procs.append(subprocess.Popen([py, "-m", "twin.bridge", "--remote-host", a.remote_host,
                                           "--remote-apiary", a.remote_apiary, "--local-host", a.mqtt_host,
                                           "--local-port", str(a.mqtt_port),
                                           "--local-apiary", os.environ.get("APIARY_ID", "apiario-demo")],
                                          cwd=ROOT, env=env))
        print(f"\n>>> Painel do gêmeo digital: http://localhost:{a.http_port}   (Ctrl+C para sair)\n")
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(5)
            except Exception:
                p.kill()


if __name__ == "__main__":
    main()
