"""Execução do ffmpeg para um único arquivo (sem dependência de Qt)."""
from __future__ import annotations

import os
import re
import subprocess
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .ffmpeg_cmd import (DEFAULT_QUALITY, NO_WINDOW, build_command, normalize_speed,
                         parse_progress_line, probe_duration)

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


class FileRunner:
    """Processa arquivos um a um. `cancel()` é thread-safe e vale até o fim do lote."""

    def __init__(self, ffmpeg: str, ffprobe: Optional[str]):
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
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
            quality: str = DEFAULT_QUALITY) -> RunResult:
        if self.cancelled:
            return RunResult(ok=False, cancelled=True)

        tmp = temp_path_for(dst)
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            _safe_unlink(tmp)
        except OSError as exc:
            return RunResult(ok=False, error=f"Não foi possível usar a pasta de saída: {exc}")

        duration = probe_duration(self.ffprobe, src) if kind == "video" else None
        if duration:  # o progresso do ffmpeg é medido no tempo do arquivo de saída
            duration /= normalize_speed(speed)
        cmd = build_command(self.ffmpeg, src, tmp, kind,
                            mirror_media=mirror_media, audio_noise=audio_noise,
                            speed=speed, quality=quality)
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

        try:
            tmp.rename(dst)
        except OSError as exc:
            _safe_unlink(tmp)
            return RunResult(ok=False, error=f"Não foi possível salvar '{dst.name}': {exc}")

        on_progress(100.0)
        return RunResult(ok=True)
