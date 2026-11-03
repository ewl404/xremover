"""Fila de processamento sequencial executada em uma QThread."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from PySide6.QtCore import QObject, Signal, Slot

from .runner import FileRunner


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

    @Slot()
    def run(self) -> None:
        ok = failed = 0
        for job in self._jobs:
            if self._runner.cancelled:
                break
            self.file_started.emit(job.index)
            result = self._runner.run(
                job.src, job.dst, job.kind,
                lambda pct, i=job.index: self.file_progress.emit(i, pct),
                mirror_media=job.mirror_media,
                audio_noise=job.audio_noise,
                speed=job.speed,
                quality=job.quality,
            )
            if result.cancelled:
                self.file_finished.emit(job.index, False, "Cancelado")
                break
            if result.ok:
                ok += 1
            else:
                failed += 1
            self.file_finished.emit(job.index, result.ok, result.error)
        self.batch_finished.emit(ok, failed, self._runner.cancelled)
