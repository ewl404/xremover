"""Acesso a arquivos de recursos (funciona também dentro do .exe do PyInstaller)."""
from __future__ import annotations

import sys
from pathlib import Path


def asset_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    if getattr(sys, "_MEIPASS", None):
        return base / "xremover" / "assets" / name
    return base / "assets" / name
