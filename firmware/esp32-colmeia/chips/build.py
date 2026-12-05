"""Compila os chips customizados do Wokwi (C → WebAssembly) sem Docker nem clang instalado.

Usa o compilador Zig distribuído no PyPI (pacote `ziglang`), que já traz a wasi-libc:

    pip install ziglang          # ou: uv run --with ziglang python chips/build.py
    python chips/build.py

Alternativas oficiais: `wokwi-cli chip compile bee-mic.chip.c -o bee-mic.chip.wasm`
ou a imagem Docker wokwi/builder-clang-wasm. No editor web (wokwi.com) não é preciso compilar:
basta adicionar os arquivos .chip.c e .chip.json ao projeto.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHIPS = ["bee-mic", "bee-gate"]


def main() -> int:
    for name in CHIPS:
        src, out = HERE / f"{name}.chip.c", HERE / f"{name}.chip.wasm"
        cmd = [sys.executable, "-m", "ziglang", "cc", "-target", "wasm32-wasi", "-O2", "-s", "-mexec-model=reactor",
               f"-I{HERE / 'include'}", "-Wl,--import-memory", "-Wl,--export-table", "-Wl,--no-entry",
               "-o", str(out), str(src)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr, file=sys.stderr)
            return r.returncode
        print(f"{out.name}: {out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
