"""Gera a pasta wokwi-web/ pronta para o editor online do Wokwi (https://wokwi.com).

O editor web usa um "sketch.ino" + arquivos auxiliares, em vez do layout PlatformIO.
Este script monta essa versão a partir do MESMO código-fonte de src/ (fonte única de verdade):

    python export_wokwi_web.py

Depois, em https://wokwi.com/projects/new/esp32 , crie/cole cada arquivo de wokwi-web/
(sketch.ino, diagram.json, libraries.txt, config.h, acoustic.h, traffic.h, imu.h, jsonutil.h,
bee-mic.chip.c, bee-mic.chip.json, bee-gate.chip.c, bee-gate.chip.json).
"""
from __future__ import annotations

import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "wokwi-web"

HEADER = """// Versão para o editor web do Wokwi — GERADA por export_wokwi_web.py a partir de src/main.cpp.
// Não edite aqui: altere src/ e rode o script de novo.
#define SIMULATION 1
#define PUBLISH_INTERVAL_S 20
"""


def main():
    OUT.mkdir(exist_ok=True)
    main_cpp = (HERE / "src" / "main.cpp").read_text(encoding="utf-8")
    (OUT / "sketch.ino").write_text(HEADER + main_cpp, encoding="utf-8", newline="\n")  # LF em qualquer SO
    for h in ("config.h", "acoustic.h", "traffic.h", "imu.h", "jsonutil.h"):
        shutil.copy(HERE / "src" / h, OUT / h)
    for f in ("diagram.json", "libraries.txt"):
        shutil.copy(HERE / f, OUT / f)
    for chip in ("bee-mic", "bee-gate"):
        for ext in (".chip.c", ".chip.json"):
            shutil.copy(HERE / "chips" / f"{chip}{ext}", OUT / f"{chip}{ext}")
    print("arquivos em", OUT)
    for p in sorted(OUT.iterdir()):
        print("  ", p.name)


if __name__ == "__main__":
    main()
