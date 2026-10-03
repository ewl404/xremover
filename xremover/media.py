"""Classificação de arquivos de mídia suportados."""
from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

MediaKind = Literal["video", "image"]

VIDEO_EXTS = frozenset({
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv",
    ".flv", ".3gp", ".ts", ".mts", ".m2ts",
})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"})


def classify(path: Path) -> Optional[MediaKind]:
    """Retorna 'video', 'image' ou None se a extensão não for suportada."""
    ext = path.suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    return None


def output_extension(path: Path) -> str:
    """Vídeos sempre saem como .mp4; imagens mantêm a extensão (minúscula)."""
    kind = classify(path)
    if kind == "video":
        return ".mp4"
    return path.suffix.lower()
