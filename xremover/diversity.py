"""Garantia de imagem nova: cada saída de uma mesma origem sai longe de todas as anteriores.

O app guarda o pHash de cada saída por origem (identificada pelo conteúdo) e nunca
apaga esse histórico. A cada passada:
  1. testa muitos sorteios da variação visível numa prévia pequena (lotes de 48 numa
     chamada só do ffmpeg) e fica com o mais distante da origem e de tudo o que já saiu;
  2. gera o arquivo e mede o pHash do ARQUIVO FINAL;
  3. só entrega se a distância até a origem e até cada saída anterior for pelo menos
     MIN_DISTANCE do nível. Se não for, tenta de novo; se o nível esgotar, sobe de nível
     (Leve -> Média -> Forte); se até o Forte esgotar, o arquivo falha com aviso.
Nunca sai uma imagem repetida.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional, Sequence

from .ffmpeg_cmd import NO_WINDOW, visible_filter

# Distância mínima de pHash (0–63) exigida no arquivo final, por nível.
# 0 = mesma imagem para um detector; quanto maior, mais diferente. Implementações
# diferentes de pHash divergem em até ~2 pontos, por isso o mínimo começa em 4:
# medida por qualquer uma delas, nenhuma saída fica igual a outra.
MIN_DISTANCE = {"leve": 4, "media": 6, "forte": 8}
LEVEL_ORDER = ("leve", "media", "forte")

BATCH = 48          # sorteios por chamada do ffmpeg (~0,25 s)
MIN_BATCHES = 4     # sempre testa pelo menos 192 sorteios, para espalhar bem as saídas
MAX_BATCHES = 10    # até 480 sorteios antes de considerar o nível esgotado
ENCODE_ATTEMPTS = 6  # arquivos finais gerados por nível antes de subir de nível

PREVIEW_WIDTH = 256  # a geometria do `perspective` é relativa a W/H: vale igual na prévia
HASH_SIDE = 32
MAX_PER_SOURCE = 20000  # na prática sem limite: o histórico de uma origem nunca zera
MAX_SOURCES = 5000
_HEAD_TAIL = 4 * 1024 * 1024

_COS = [[math.cos((2 * x + 1) * u * math.pi / (2 * HASH_SIDE)) for x in range(HASH_SIDE)]
        for u in range(8)]
_TO_HASH = f"scale={HASH_SIDE}:{HASH_SIDE}:flags=area,format=gray"


def phash_gray(gray: bytes) -> int:
    """pHash clássico de um quadro 32x32 em cinza: DCT -> 8x8 sem o termo DC (63 bits)."""
    n = HASH_SIDE
    rows = [[sum(gray[y * n + x] * _COS[u][x] for x in range(n)) for u in range(8)]
            for y in range(n)]
    d = [sum(rows[y][u] * _COS[v][y] for y in range(n)) for v in range(8) for u in range(8)][1:]
    med = sorted(d)[len(d) // 2]
    return sum(1 << i for i, val in enumerate(d) if val > med)


def distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def min_distance(h: int, refs: Sequence[int]) -> int:
    return min((distance(h, r) for r in refs), default=64)


def levels_from(level: str) -> tuple[str, ...]:
    """O nível escolhido e os acima dele, na ordem em que são tentados."""
    start = LEVEL_ORDER.index(level) if level in LEVEL_ORDER else 1
    return LEVEL_ORDER[start:]


def source_key(path: Path, mirror: bool) -> str:
    """Identidade da origem pelo conteúdo (não pelo nome): renomear não zera o histórico."""
    h = hashlib.sha256()
    size = path.stat().st_size
    h.update(f"{size}:{int(mirror)}".encode())
    with path.open("rb") as f:
        if size <= 2 * _HEAD_TAIL:
            h.update(f.read())
        else:
            h.update(f.read(_HEAD_TAIL))
            f.seek(-_HEAD_TAIL, os.SEEK_END)
            h.update(f.read())
    return h.hexdigest()


def default_history_path() -> Path:
    override = os.environ.get("XREMOVER_HISTORY_FILE")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "Xremover" / "historico_variacao.json"


class VariationHistory:
    """pHashes já entregues por origem, gravados em JSON (sobrevive a fechar o app)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path or default_history_path()
        self._lock = threading.Lock()
        self._data: Optional[dict[str, list[int]]] = None

    def _load(self) -> dict[str, list[int]]:
        if self._data is None:
            try:
                raw = json.loads(self.path.read_text("utf-8"))
                self._data = {k: [int(x) for x in v] for k, v in raw.items()
                              if isinstance(v, list)}
            except (OSError, ValueError, AttributeError, TypeError):
                self._data = {}
        return self._data

    def get(self, key: str) -> list[int]:
        with self._lock:
            return list(self._load().get(key, ()))

    def add(self, key: str, value: int) -> None:
        with self._lock:
            data = self._load()
            items = data.pop(key, [])  # reinserido no fim: as menos usadas saem primeiro
            items = (items + [value])[-MAX_PER_SOURCE:]
            data[key] = items
            while len(data) > MAX_SOURCES:
                data.pop(next(iter(data)))
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps(data), "utf-8")
                tmp.replace(self.path)
            except OSError:
                pass  # o arquivo já foi verificado; só a memória desta passada se perde


def _run_gray(ffmpeg: str, src: Path, graph: str, frames: int,
              seek: Optional[float]) -> list[int]:
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if seek:
        cmd += ["-ss", f"{seek:.3f}"]
    cmd += ["-i", str(src), "-filter_complex", graph, "-map", "[out]",
            "-frames:v", "1", "-f", "rawvideo", "pipe:1"]
    out = subprocess.run(cmd, capture_output=True, timeout=180, creationflags=NO_WINDOW).stdout
    block = HASH_SIDE * HASH_SIDE
    if len(out) != block * frames:
        raise RuntimeError("o ffmpeg não devolveu a prévia completa")
    return [phash_gray(out[i * block:(i + 1) * block]) for i in range(frames)]


def file_phash(ffmpeg: str, path: Path, seek: Optional[float] = None) -> int:
    """pHash padrão de um arquivo: imagem inteira reduzida direto a 32x32 (como fazem as
    bibliotecas de pHash). Para vídeo, do quadro em `seek`. É o que decide a entrega."""
    graph = f"[0:v]{_TO_HASH}[out]"
    return _run_gray(ffmpeg, path, graph, 1, seek)[0]


def preview_hashes(ffmpeg: str, src: Path, chains: Sequence[str], *, mirror: bool,
                   seek: Optional[float] = None) -> list[int]:
    """pHash de cada cadeia de filtros aplicada sobre `src`, numa chamada só do ffmpeg."""
    n = len(chains)
    pre = "hflip," if mirror else ""
    parts = [f"[0:v]scale={PREVIEW_WIDTH}:-2:flags=area,split={n}"
             + "".join(f"[s{i}]" for i in range(n))]
    for i, chain in enumerate(chains):
        parts.append(f"[s{i}]{pre}{chain},{_TO_HASH}[g{i}]")
    parts.append("".join(f"[g{i}]" for i in range(n)) + f"vstack=inputs={n}[out]"
                 if n > 1 else "[g0]null[out]")
    return _run_gray(ffmpeg, src, ";".join(parts), n, seek)


def best_candidate(ffmpeg: str, base: Path, level: str, dims, *, mirror: bool,
                   refs: Sequence[int], need: int, rng: random.Random,
                   seek: Optional[float] = None,
                   should_stop=lambda: False) -> Optional[tuple[int, int]]:
    """(semente, distância prevista) do sorteio mais distante de `refs`.

    Testa pelo menos MIN_BATCHES lotes; continua até MAX_BATCHES enquanto o melhor não
    alcança `need`. Empate na distância mínima: fica com o de maior distância média.
    """
    best: Optional[tuple[tuple[int, float], int]] = None
    for batch in range(MAX_BATCHES):
        if should_stop():
            return None
        seeds = [rng.getrandbits(32) for _ in range(BATCH)]
        hashes = preview_hashes(ffmpeg, base, [visible_filter(level, dims, s) for s in seeds],
                                mirror=mirror, seek=seek)
        for s, h in zip(seeds, hashes):
            ds = [distance(h, r) for r in refs] or [64]
            score = (min(ds), sum(ds) / len(ds))
            if best is None or score > best[0]:
                best = (score, s)
        if batch + 1 >= MIN_BATCHES and best[0][0] >= need:
            break
    return (best[1], best[0][0]) if best else None
