"""Localização do ffmpeg, montagem de comandos e leitura de progresso."""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

# Evita abrir janelas de console no Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_COMMON = ["-progress", "pipe:1", "-nostats", "-loglevel", "error"]

IS_MAC = sys.platform == "darwin"
# Comando sugerido ao usuário quando o ffmpeg não é encontrado.
INSTALL_HINT = "brew install ffmpeg" if IS_MAC else "winget install Gyan.FFmpeg"
# Apps abertos pelo Finder não herdam o PATH do terminal (Homebrew/MacPorts).
_POSIX_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")


def find_tool(name: str) -> Optional[str]:
    """Procura ffmpeg/ffprobe: ao lado do exe, no PATH e na instalação do winget/Homebrew."""
    exe = f"{name}.exe" if os.name == "nt" else name
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / exe)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:  # .app do macOS: binários embutidos ficam em Contents/Frameworks
            candidates.append(Path(meipass) / exe)
    for c in candidates:
        if c.is_file():
            return str(c)
    found = shutil.which(name)
    if found:
        return found
    if os.name != "nt":
        for d in _POSIX_DIRS:
            p = Path(d) / name
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links" / exe
        if link.is_file():
            return str(link)
        pattern = str(Path(local) / "Microsoft" / "WinGet" / "Packages" / "*FFmpeg*" / "**" / "bin" / exe)
        matches = sorted(glob.glob(pattern, recursive=True))
        if matches:
            return matches[-1]
    return None


def build_command(ffmpeg: str, src: Path, dst: Path, kind: str) -> list[str]:
    """Monta o comando ffmpeg que remove metadados de `src` gravando em `dst`."""
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostdin", "-i", str(src)]
    if kind == "video":
        cmd += [
            "-map_metadata", "-1",
            "-map_chapters", "-1",
            "-map", "0:v:0",
            "-map", "0:a?",
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-pix_fmt", "yuv420p",
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "18",
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            "-fflags", "+bitexact",
            "-flags:v", "+bitexact",
            "-flags:a", "+bitexact",
            # Sem isso o ffmpeg grava "Lavc libx264" no cabeçalho de cada stream.
            "-metadata:s", "encoder=",
        ]
    else:
        cmd += [
            "-map_metadata", "-1",
            "-map", "0:v:0",
            "-frames:v", "1",
            "-fflags", "+bitexact",
            "-flags:v", "+bitexact",
        ]
        ext = dst.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            cmd += ["-q:v", "1"]
        elif ext == ".webp":
            cmd += ["-c:v", "libwebp", "-quality", "95"]
        # PNG/BMP/TIFF: codec padrão do ffmpeg, sem perda.
        cmd += ["-update", "1"]
    cmd += _COMMON + [str(dst)]
    return cmd


def probe_duration(ffprobe: Optional[str], src: Path) -> Optional[float]:
    """Duração em segundos via ffprobe, ou None se indisponível."""
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(src)],
            capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW,
        )
        value = float(out.stdout.strip().splitlines()[0])
        return value if value > 0 else None
    except (ValueError, IndexError, OSError, subprocess.SubprocessError):
        return None


def parse_version(first_line: str) -> str:
    """'ffmpeg version 9.0-full_build-www.gyan.dev Copyright…' → '9.0'."""
    parts = first_line.split()
    if len(parts) >= 3 and parts[1] == "version":
        return parts[2].split("-")[0]
    return ""


def ffmpeg_version(ffmpeg: Optional[str]) -> str:
    if not ffmpeg:
        return ""
    try:
        out = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True,
                             timeout=15, creationflags=NO_WINDOW)
        return parse_version(out.stdout.splitlines()[0])
    except (IndexError, OSError, subprocess.SubprocessError):
        return ""


def parse_progress_line(line: str) -> Optional[float]:
    """Converte 'out_time_us=…' (ou out_time_ms, também em µs) em segundos."""
    line = line.strip()
    for key in ("out_time_us=", "out_time_ms="):
        if line.startswith(key):
            try:
                return int(line[len(key):]) / 1_000_000
            except ValueError:
                return None
    return None
