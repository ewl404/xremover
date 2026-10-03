"""Geração dos nomes de saída: "{base} 1.ext", "{base} 2.ext", ... sem sobrescrever."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Sequence

from .media import output_extension

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_base_name(name: str) -> str:
    """Remove caracteres inválidos no Windows e espaços/pontos nas pontas."""
    cleaned = _INVALID_CHARS.sub("", name)
    return cleaned.strip().rstrip(". ").strip()


def _existing_stems(out_dir: Path) -> set[str]:
    if not out_dir.is_dir():
        return set()
    return {p.stem.lower() for p in out_dir.iterdir()}


def plan_output_paths(inputs: Sequence[Path], out_dir: Path, base: str) -> list[Path]:
    """Planeja um caminho de saída por entrada, numerando a partir de 1.

    Imagens e vídeos compartilham a mesma sequência. Um número é pulado se já existir
    qualquer arquivo na pasta com o mesmo nome (sem extensão, sem diferenciar maiúsculas).
    """
    taken = _existing_stems(out_dir)
    result: list[Path] = []
    n = 0
    for src in inputs:
        while True:
            n += 1
            stem = f"{base} {n}"
            if stem.lower() not in taken:
                break
        taken.add(stem.lower())
        result.append(out_dir / f"{stem}{output_extension(src)}")
    return result
