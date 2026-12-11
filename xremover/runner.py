"""Execução do ffmpeg para um único arquivo (sem dependência de Qt)."""
from __future__ import annotations

import os
import random
import re
import subprocess
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .diversity import (ENCODE_ATTEMPTS, MIN_DISTANCE, VariationHistory, best_candidate,
                        file_phash, levels_from, min_distance, source_key)
from .ffmpeg_cmd import (DEFAULT_QUALITY, probe_dimensions, FIXED_SIZE_EXTS, MIN_SIZE_CHANGE, NO_WINDOW,
                         build_command, normalize_speed, parse_progress_line, probe_duration)

# Prioridade abaixo do normal: o PC continua responsivo durante o processamento.
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
# Equivalente no macOS/Linux (nice 0 = normal, 19 = mínima).
POSIX_NICENESS = 10
_PROGRESS_KV = re.compile(r"^[a-z0-9_]+=\S*$")


@dataclass
class RunResult:
    ok: bool
    cancelled: bool = False
    error: str = ""


def temp_path_for(dst: Path) -> Path:
    """Arquivo temporário usado durante a gravação: 'X 1.tmp.mp4'."""
    return dst.with_name(f"{dst.stem}.tmp{dst.suffix}")


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _lower_priority(pid: int) -> None:
    """No Windows a prioridade já vem do creationflags; no macOS/Linux usa nice."""
    if os.name == "nt" or not hasattr(os, "setpriority"):
        return
    try:
        os.setpriority(os.PRIO_PROCESS, pid, POSIX_NICENESS)
    except OSError:
        pass


class _SizePlan:
    """Escolhe o ajuste de tamanho (knob de -1 a 1) de cada tentativa de codificação.

    Imagens: sorteia um alvo (±11 KB a ±11 KB + 15% do arquivo) e faz uma busca
    binária no knob até chegar perto dele; cada tentativa leva só centésimos de segundo.
    Vídeos: um CRF sorteado já basta quase sempre; só recodifica se não mudou 10 KB.
    """

    MAX_IMAGE_TRIES = 12

    def __init__(self, rng: random.Random, kind: str, dst: Path, src_size: Optional[int]):
        self.src_size = src_size
        self.direction = rng.choice((1, -1))
        self.fixed = src_size is None or (kind == "image"
                                          and dst.suffix.lower() in FIXED_SIZE_EXTS)
        self.video = kind == "video"
        self.tries = 0
        self.lo, self.hi = -1.0, 1.0
        extra = rng.uniform(0, max(4096, 0.15 * (src_size or 0)))
        self.target = self.direction * (MIN_SIZE_CHANGE + 1024 + extra)
        self.flipped = False
        self.rng = rng

    def _ok(self, size: int) -> bool:
        return self.src_size is None or abs(size - self.src_size) >= MIN_SIZE_CHANGE

    def score(self, size: int) -> tuple:
        """Maior é melhor: primeiro mudar ≥10 KB, depois ficar perto do alvo sorteado."""
        if self.src_size is None:
            return (1, 0)
        delta = size - self.src_size
        if self._ok(size):
            return (1, -abs(delta - self.target) if not self.video else 0)
        return (0, abs(delta))

    def first_knob(self) -> float:
        if self.fixed:
            return 0.0
        if self.video:
            return self.direction * self.rng.uniform(0.25, 0.7)
        return 0.0

    def next_knob(self, knob: float, size: int) -> Optional[float]:
        self.tries += 1
        if self.fixed:
            return None
        if self.video:  # no máximo 3 codificações: sorteada, mais forte, direção oposta
            if self._ok(size) or self.tries >= 3:
                return None
            return self.direction * (1.0 if self.tries == 1 else -1.0)
        delta = size - self.src_size
        close = abs(delta - self.target) <= max(2048, 0.03 * abs(self.target))
        if (self._ok(size) and close) or self.tries >= self.MAX_IMAGE_TRIES:
            return None
        if delta < self.target:
            self.lo = knob
        else:
            self.hi = knob
        if self.hi - self.lo < 0.02:  # alvo inalcançável nesta direção
            if self._ok(size) or self.flipped:
                return None
            self.flipped = True
            self.direction = -self.direction
            self.target = -self.target
            self.lo, self.hi = -1.0, 1.0
            return 0.0
        return (self.lo + self.hi) / 2


@dataclass
class _EncodeJob:
    """O que não muda entre as tentativas de codificação de um arquivo."""
    src: Path
    tmp: Path
    best: Path
    dst: Path
    kind: str
    src_size: Optional[int]
    duration: Optional[float]
    on_progress: Callable[[float], None]
    rng: random.Random
    seed: int
    opts: dict


class FileRunner:
    """Processa arquivos um a um. `cancel()` é thread-safe e vale até o fim do lote."""

    def __init__(self, ffmpeg: str, ffprobe: Optional[str],
                 history: Optional[VariationHistory] = None):
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        # Memória das passadas de cada origem (variação visível sempre longe das anteriores).
        self.history = history if history is not None else VariationHistory()
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._cancelled = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def run(self, src: Path, dst: Path, kind: str,
            on_progress: Callable[[float], None], *, mirror_media: bool = False,
            audio_noise: bool = False, speed: float = 1.0,
            quality: str = DEFAULT_QUALITY, effect=None,
            overlay_path: Optional[Path] = None,
            overlay_fps: Optional[float] = None,
            visible_level: Optional[str] = None) -> RunResult:
        if self.cancelled:
            return RunResult(ok=False, cancelled=True)

        tmp = temp_path_for(dst)
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            _safe_unlink(tmp)
        except OSError as exc:
            return RunResult(ok=False, error=f"Não foi possível usar a pasta de saída: {exc}")

        speed = normalize_speed(speed) if kind == "video" else speed
        src_duration = probe_duration(self.ffprobe, src) if kind == "video" else None
        # O progresso do ffmpeg é medido no tempo do arquivo de saída.
        duration = src_duration / speed if src_duration else None
        try:
            src_size: Optional[int] = src.stat().st_size
        except OSError:
            src_size = None

        best = dst.with_name(f"{dst.stem}.tmp-best{dst.suffix}")
        _safe_unlink(best)
        rng = random.Random()
        job = _EncodeJob(src=src, tmp=tmp, best=best, dst=dst, kind=kind, src_size=src_size,
                         duration=duration, on_progress=on_progress, rng=rng,
                         seed=rng.getrandbits(32),  # mesma variação de pixels nas tentativas
                         opts=dict(mirror_media=mirror_media, audio_noise=audio_noise,
                                   speed=speed, quality=quality, effect=effect,
                                   overlay_path=overlay_path, overlay_fps=overlay_fps))
        try:
            if visible_level:
                return self._run_unique(job, visible_level, src_duration)
            result = self._encode_best(job, None, None, None)
            return self._deliver(job) if result.ok else result
        finally:
            _safe_unlink(best)
            _safe_unlink(tmp)

    def _deliver(self, job: "_EncodeJob") -> RunResult:
        try:
            job.best.rename(job.dst)
        except OSError as exc:
            return RunResult(ok=False, error=f"Não foi possível salvar '{job.dst.name}': {exc}")
        job.on_progress(100.0)
        return RunResult(ok=True)

    def _encode_best(self, job: "_EncodeJob", level: Optional[str], visible_seed: Optional[int],
                     dims) -> RunResult:
        """Codifica até acertar o tamanho e deixa o melhor resultado em `job.best`.

        O tamanho final tem que mudar pelo menos MIN_SIZE_CHANGE em relação à entrada,
        para mais ou para menos, e cair num valor diferente a cada execução.
        """
        _safe_unlink(job.best)
        best_score: Optional[tuple] = None
        plan = _SizePlan(job.rng, job.kind, job.dst, job.src_size)
        knob = plan.first_knob()
        while knob is not None:
            cmd = build_command(self.ffmpeg, job.src, job.tmp, job.kind, **job.opts,
                                seed=job.seed, size_knob=knob, visible_level=level,
                                dims=dims, visible_seed=visible_seed)
            result = self._encode(cmd, job.tmp, job.duration, job.on_progress)
            if not result.ok:
                return result
            size = job.tmp.stat().st_size
            score = plan.score(size)
            if best_score is None or score > best_score:
                try:
                    job.tmp.replace(job.best)
                except OSError as exc:
                    return RunResult(ok=False,
                                     error=f"Não foi possível salvar '{job.dst.name}': {exc}")
                best_score = score
            else:
                _safe_unlink(job.tmp)
            if self.cancelled:
                return RunResult(ok=False, cancelled=True)
            knob = plan.next_knob(knob, size)
        return RunResult(ok=True)

    def _run_unique(self, job: "_EncodeJob", level: str,
                    src_duration: Optional[float]) -> RunResult:
        """Garantia de mídia nova: só entrega se o pHash do ARQUIVO FINAL ficar a pelo menos
        MIN_DISTANCE da origem e de todas as saídas anteriores dessa origem.

        Nível esgotado -> sobe de nível. Tudo esgotado -> falha, sem salvar nada repetido.
        """
        mirror = bool(job.opts["mirror_media"])
        # Vídeo: compara por um quadro do começo/meio (na origem e no tempo da saída).
        seek_src = min(src_duration / 4, 5.0) if src_duration else None
        seek_out = seek_src / job.opts["speed"] if seek_src else None
        base_png = job.dst.with_name(f"{job.dst.stem}.tmp-base.png")
        try:
            # Proporção da origem: define quanto a variação visível pode girar sem borda preta.
            dims = probe_dimensions(self.ffprobe, job.src)
            key = source_key(job.src, mirror)
            history = self.history.get(key)
            refs = [file_phash(self.ffmpeg, job.src, seek_src), *history]
            base, base_mirror = job.src, mirror
            effect = job.opts["effect"]
            if (job.kind == "image" and effect is not None and effect.enabled
                    and job.opts["overlay_path"] is not None):
                # A variação visível entra depois do efeito: a prévia parte da imagem já
                # composta (efeito + espelho), para prever o arquivo final com exatidão.
                cmd = build_command(self.ffmpeg, job.src, base_png, "image", **job.opts,
                                    seed=job.seed)
                result = self._encode(cmd, base_png, None, lambda _p: None)
                if not result.ok:
                    return result
                base, base_mirror = base_png, False
            rejected: list[int] = []
            for lvl in levels_from(level):
                need = MIN_DISTANCE[lvl]
                for _attempt in range(ENCODE_ATTEMPTS):
                    cand = best_candidate(self.ffmpeg, base, lvl, dims, mirror=base_mirror,
                                          refs=refs + rejected, need=need, rng=job.rng,
                                          seek=seek_src if base is job.src else None,
                                          should_stop=lambda: self.cancelled)
                    if self.cancelled:
                        return RunResult(ok=False, cancelled=True)
                    if cand is None or cand[1] < need:
                        break  # este nível não tem mais variação nova para essa origem
                    result = self._encode_best(job, lvl, cand[0], dims)
                    if not result.ok:
                        return result
                    final = file_phash(self.ffmpeg, job.best, seek_out)
                    if min_distance(final, refs) >= need:
                        delivered = self._deliver(job)
                        if delivered.ok:
                            self.history.add(key, final)
                        return delivered
                    rejected.append(final)
            return RunResult(ok=False, error=(
                f"Esta mídia já saiu {len(history)} vezes e não há mais variação nova "
                "(nem no nível Forte). Nada repetido foi salvo."))
        except Exception as exc:  # sem conseguir verificar, não entrega
            if self.cancelled:
                return RunResult(ok=False, cancelled=True)
            return RunResult(ok=False, error=f"Não foi possível garantir uma saída nova: {exc}")
        finally:
            _safe_unlink(base_png)

    def _encode(self, cmd: list[str], tmp: Path, duration: Optional[float],
                on_progress: Callable[[float], None]) -> RunResult:
        """Roda um ffmpeg até o fim; ok=True quando `tmp` foi gravado."""
        _safe_unlink(tmp)
        errors: deque[str] = deque(maxlen=12)

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=NO_WINDOW | BELOW_NORMAL,
            )
        except OSError as exc:
            return RunResult(ok=False, error=f"Falha ao iniciar o ffmpeg: {exc}")

        with self._lock:
            self._proc = proc
        _lower_priority(proc.pid)
        if self.cancelled:  # cancelado entre o início e o registro do processo
            proc.kill()

        assert proc.stdout is not None
        for line in proc.stdout:
            seconds = parse_progress_line(line)
            if seconds is not None:
                if duration:
                    on_progress(min(99.9, seconds / duration * 100))
                continue
            text = line.strip()
            if text and not _PROGRESS_KV.match(text):
                errors.append(text)
        code = proc.wait()

        with self._lock:
            self._proc = None

        if self.cancelled:
            _safe_unlink(tmp)
            return RunResult(ok=False, cancelled=True)

        if code != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            _safe_unlink(tmp)
            msg = "\n".join(errors) or f"ffmpeg terminou com código {code}"
            return RunResult(ok=False, error=msg)
        return RunResult(ok=True)
