"""Ponto de entrada da aplicação."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_ID, APP_NAME, APP_SHORT_NAME
from .ffmpeg_cmd import ffmpeg_version, find_tool
from .ui import style
from .ui.main_window import MainWindow
from .ui.resources import asset_path


def _set_app_id() -> None:
    """Faz o Windows agrupar a janela e as notificações sob o ícone do Xremover."""
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass


def _dark_title_bar(widget) -> None:
    if os.name != "nt":
        return
    try:
        value = ctypes.c_int(1)
        hwnd = int(widget.winId())
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 antigo)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), 4) == 0:
                break
    except (AttributeError, OSError):
        pass


def _dark_palette() -> QPalette:
    p = QPalette()
    bg, surface, text = QColor(style.SURFACE), QColor(style.SURFACE_2), QColor(style.TEXT)
    p.setColor(QPalette.Window, bg)
    p.setColor(QPalette.WindowText, text)
    p.setColor(QPalette.Base, surface)
    p.setColor(QPalette.AlternateBase, bg)
    p.setColor(QPalette.Text, text)
    p.setColor(QPalette.Button, surface)
    p.setColor(QPalette.ButtonText, text)
    p.setColor(QPalette.Highlight, QColor(style.ACCENT_A))
    p.setColor(QPalette.HighlightedText, QColor("white"))
    p.setColor(QPalette.ToolTipBase, surface)
    p.setColor(QPalette.ToolTipText, text)
    p.setColor(QPalette.PlaceholderText, QColor(style.MUTED))
    return p


def create_app(argv: list[str]) -> QApplication:
    _set_app_id()
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName(APP_SHORT_NAME)
    app.setOrganizationName("for404")
    app.setStyle("Fusion")
    app.setPalette(_dark_palette())
    app.setStyleSheet(style.STYLESHEET)
    app.setFont(QFont("Segoe UI", 10))
    app.setWindowIcon(QIcon(str(asset_path("icon.png"))))
    return app


def main() -> int:
    app = create_app(sys.argv)
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    initial = [Path(a) for a in sys.argv[1:] if not a.startswith("-")]
    win = MainWindow(ffmpeg, ffprobe, ffmpeg_version(ffmpeg), initial_paths=initial)
    win.show()
    _dark_title_bar(win)
    if not ffmpeg:
        QMessageBox.warning(
            win, APP_NAME,
            "O ffmpeg não foi encontrado.\n\nInstale pelo terminal com:\n"
            "winget install Gyan.FFmpeg\n\ne abra o Xremover novamente.",
        )
    return app.exec()
