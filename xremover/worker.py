"""Fila de processamento sequencial executada em uma QThread."""
from __future__ import annotations

import math
import random
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional, Sequence

from PySide6.QtCore import QObject, Signal, Slot

from .effects import EffectParams, randomize_per_pass, render_overlay_png, render_overlay_sequence
from .ffmpeg_cmd import VISIBLE_DEFAULT, probe_dimensions, probe_duration
from .runner import FileRunner

# Overlay de vídeo: taxa de quadros do overlay e teto de quadros renderizados
# (acima disso a taxa cai para cobrir o clipe inteiro sem estourar o tempo de render).
_OVERLAY_FPS = 12.0
_OVERLAY_MAX_FRAMES = 900


@dataclass
class _Overlay:
    """Overlay preparado do efeito: PNG único (imagem) ou sequência %05d (vídeo)."""
    path: Path            # arquivo PNG, ou padrão .../ov_%05d.png da sequência
    fps: Optional[float]  # taxa de quadros da sequência (vídeo); None para imagem
    seq_dir: Optional[Path] = None  # pasta da sequência, removida ao final

    def cleanup(self) -> None:
        if self.seq_dir is not None:
            shutil.rmtree(self.seq_dir, ignore_errors=True)
        else:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass


@dataclass(frozen=True)
class Job:
    index: int  # linha na tabela da interface
    src: Path
    dst: Path
    kind: str
    mirror_media: bool = False
    audio_noise: bool = False
    speed: float = 1.0
    quality: str = "maxima"
    effect: Optional[EffectParams] = None
    visible_level: Optional[str] = VISIBLE_DEFAULT  # "leve"/"media"/"forte"


class BatchWorker(QObject):
    file_started = Signal(int)
    file_progress = Signal(int, float)
    file_finished = Signal(int, bool, str)  # índice, ok, mensagem de erro
    batch_finished = Signal(int, int, bool)  # ok, falhas, cancelado

    def __init__(self, jobs: Sequence[Job], ffmpeg: str, ffprobe: Optional[str]):
        super().__init__()
        self._jobs = list(jobs)
        self._runner = FileRunner(ffmpeg, ffprobe)

    def cancel(self) -> None:
        """Pode ser chamado de qualquer thread."""
        self._runner.cancel()

    def _prepare_overlay(self, job: Job) -> Optional["_Overlay"]:
        """Prepara o overlay do efeito: PNG único (imagem) ou sequência animada (vídeo).

        None = sem efeito (também quando o render falha; o arquivo segue sem efeito).
        """
        if not (job.effect and job.effect.enabled):
            return None
        # Rede de pontos/bokeh sorteada a cada passada, e a opacidade de cada um sorteada
        # dentro da faixa escolhida: o efeito também sai diferente.
        job = replace(job, effect=randomize_per_pass(job.effect, random.Random()))
        if job.kind == "image":
            overlay = job.dst.with_name(f"{job.dst.stem}.ovl.png")
            try:
                size = render_overlay_png(job.src, overlay, job.effect, mirror=job.mirror_media)
            except Exception:  # falha no render não deve derrubar o lote: segue sem efeito
                size = None
            return _Overlay(overlay, None) if size else None
        if job.kind == "video":
            return self._prepare_video_overlay(job)
        return None

    def _prepare_video_overlay(self, job: Job) -> Optional["_Overlay"]:
        """Renderiza a sequência de PNGs do overlay animado no tamanho par do vídeo."""
        dims = probe_dimensions(self._runner.ffprobe, job.src)
        duration = probe_duration(self._runner.ffprobe, job.src)
        if not dims or not duration or duration <= 0:
            return None  # sem dimensão/duração não dá para dimensionar: segue sem efeito
        w, h = dims[0] - dims[0] % 2, dims[1] - dims[1] % 2  # mesmas dims pares do base
        if w < 2 or h < 2:
            return None
        frames = max(4, int(math.ceil(duration * _OVERLAY_FPS)) + 2)
        fps = _OVERLAY_FPS
        if frames > _OVERLAY_MAX_FRAMES:  # clipe longo: reduz a taxa para cobrir tudo
            frames = _OVERLAY_MAX_FRAMES
            fps = frames / duration
        out_dir = job.dst.with_name(f"{job.dst.stem}.ovlseq")
        shutil.rmtree(out_dir, ignore_errors=True)
        try:
            pattern = render_overlay_sequence((w, h), out_dir, job.effect, frames=frames)
        except Exception:
            pattern = None
        if not pattern:
            shutil.rmtree(out_dir, ignore_errors=True)
            return None
        return _Overlay(pattern, fps, out_dir)

    @Slot()
    def run(self) -> None:
        ok = failed = 0
        for job in self._jobs:
            if self._runner.cancelled:
                break
            self.file_started.emit(job.index)
            overlay = self._prepare_overlay(job)
            try:
                result = self._runner.run(
                    job.src, job.dst, job.kind,
                    lambda pct, i=job.index: self.file_progress.emit(i, pct),
                    mirror_media=job.mirror_media,
                    audio_noise=job.audio_noise,
                    speed=job.speed,
                    quality=job.quality,
                    effect=job.effect if overlay else None,
                    overlay_path=overlay.path if overlay else None,
                    overlay_fps=overlay.fps if overlay else None,
                    visible_level=job.visible_level,
                )
            finally:
                if overlay is not None:
                    overlay.cleanup()
            if result.cancelled:
                self.file_finished.emit(job.index, False, "Cancelado")
                break
            if result.ok:
                ok += 1
            else:
                failed += 1
            self.file_finished.emit(job.index, result.ok, result.error)
        self.batch_finished.emit(ok, failed, self._runner.cancelled)
