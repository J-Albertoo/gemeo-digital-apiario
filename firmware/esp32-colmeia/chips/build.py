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
# O Wokwi carrega um chip com no máximo 64 páginas de memória (64 × 64 KiB = 4 MiB). O Zig reserva
# 16 MiB de pilha por padrão (257 páginas), então fixamos a pilha em 64 KiB, o padrão do clang/wasm-ld.
STACK_BYTES = 64 * 1024
MAX_PAGES = 64


def _uleb(buf: bytes, i: int) -> tuple[int, int]:
    val = shift = 0
    while True:
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return val, i


def memory_pages(wasm: bytes) -> int:
    """Mínimo de páginas da memória importada (seção de imports do módulo WebAssembly)."""
    i = 8  # magic + versão
    while i < len(wasm):
        sec_id, size, i = wasm[i], *_uleb(wasm, i + 1)
        end = i + size
        if sec_id == 2:  # imports
            count, i = _uleb(wasm, i)
            for _ in range(count):
                for _name in range(2):  # módulo e campo
                    n, i = _uleb(wasm, i)
                    i += n
                kind = wasm[i]
                i += 1
                if kind == 0:  # função: índice do tipo
                    _, i = _uleb(wasm, i)
                elif kind == 1:  # tabela: tipo + limites
                    flags = wasm[i + 1]
                    i += 2
                    _, i = _uleb(wasm, i)
                    if flags & 1:
                        _, i = _uleb(wasm, i)
                elif kind == 2:  # memória: byte de flags, depois o mínimo de páginas
                    pages, _ = _uleb(wasm, i + 1)
                    return pages
                else:  # global: tipo + mutabilidade
                    i += 2
        i = end
    return 0


def main() -> int:
    for name in CHIPS:
        src, out = HERE / f"{name}.chip.c", HERE / f"{name}.chip.wasm"
        cmd = [sys.executable, "-m", "ziglang", "cc", "-target", "wasm32-wasi", "-O2", "-s", "-mexec-model=reactor",
               f"-I{HERE / 'include'}", "-Wl,--import-memory", "-Wl,--export-table", "-Wl,--no-entry",
               f"-Wl,-z,stack-size={STACK_BYTES}", "-o", str(out), str(src)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr, file=sys.stderr)
            return r.returncode
        pages = memory_pages(out.read_bytes())
        print(f"{out.name}: {out.stat().st_size} bytes, {pages} páginas de memória")
        if pages > MAX_PAGES:
            print(f"{out.name}: passa do limite do Wokwi ({MAX_PAGES} páginas)", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
