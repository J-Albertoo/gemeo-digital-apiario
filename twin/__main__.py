"""Executa o gêmeo digital:  python -m twin [--mqtt-host H] [--mqtt-port P] [--port 8000]"""
from __future__ import annotations

import argparse
import logging
import os


def main():
    ap = argparse.ArgumentParser(description="Gêmeo digital do apiário (API + painel web)")
    ap.add_argument("--mqtt-host")
    ap.add_argument("--mqtt-port", type=int)
    ap.add_argument("--apiary")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--db")
    ap.add_argument("--fresh", action="store_true", help="apaga o banco do gêmeo antes de iniciar")
    a = ap.parse_args()
    for k, env in (("mqtt_host", "MQTT_HOST"), ("mqtt_port", "MQTT_PORT"), ("apiary", "APIARY_ID"), ("db", "TWIN_DB")):
        v = getattr(a, k)
        if v is not None:
            os.environ[env] = str(v)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from twin.config import Settings
    s = Settings()
    if a.fresh and s.db_path.exists():
        for suf in ("", "-wal", "-shm"):
            p = s.db_path.with_name(s.db_path.name + suf)
            if p.exists():
                p.unlink()
    import uvicorn
    from twin.api import create_app
    app = create_app(s)
    print(f"\n  Gêmeo digital do apiário '{s.apiary}'  ->  http://localhost:{a.port or s.http_port}\n"
          f"  MQTT: {s.mqtt_host}:{s.mqtt_port}  tópicos: {s.prefix}/#\n")
    uvicorn.run(app, host=a.host or s.http_host, port=a.port or s.http_port, log_level="warning")


if __name__ == "__main__":
    main()
