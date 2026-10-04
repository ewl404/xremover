"""Ponto de entrada da aplicação."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_ID, APP_NAME, APP_SHORT_NAME, APP_VERSION
from .ffmpeg_cmd import INSTALL_HINT, IS_MAC, ffmpeg_version, find_tool
from .ui import style
from .ui.main_window import MainWindow, expand_paths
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


class FileOpenFilter(QObject):
    """macOS: arquivos soltos no ícone do Dock/Finder chegam como QFileOpenEvent (não em argv)."""

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self.window: MainWindow | None = None
        self.pending: list[Path] = []

    def attach(self, window: MainWindow) -> None:
        self.window = window
        if self.pending:
            window.add_paths(expand_paths(self.pending))
            self.pending.clear()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.FileOpen:
            path = Path(event.file())
            if self.window is None:
                self.pending.append(path)
            elif not self.window.running:
                self.window.add_paths(expand_paths([path]))
                self.window.notifier.bring_to_front()
            return True
        return super().eventFilter(obj, event)


def create_app(argv: list[str]) -> QApplication:
    _set_app_id()
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName(APP_SHORT_NAME)
    app.setOrganizationName("for404")
    app.setStyle("Fusion")
    app.setPalette(_dark_palette())
    app.setStyleSheet(style.for_platform(style.STYLESHEET))
    if IS_MAC:
        font = QFont(app.font())  # fonte do sistema (San Francisco)
        font.setPointSize(13)     # 13pt no Mac ≈ 10pt no Windows
        app.setFont(font)
        try:  # Qt ≥ 6.8: barra de título nativa escura, combinando com o tema
            app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
        except AttributeError:
            pass
    else:
        app.setFont(QFont("Segoe UI", 10))
    app.setWindowIcon(QIcon(str(asset_path("icon.png"))))
    return app


def _selftest() -> int:
    """`Xremover --selftest`: abre a janela sem exibi-la e confere o ffmpeg (usado no build)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    create_app([sys.argv[0]])
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    settings = QSettings(QSettings.IniFormat, QSettings.UserScope, "for404", "Xremover-selftest")
    win = MainWindow(ffmpeg, ffprobe, ffmpeg_version(ffmpeg), settings=settings)
    win.notifier.hide()
    print(f"{APP_NAME} {APP_VERSION}")
    print(f"ffmpeg:  {ffmpeg or 'NÃO ENCONTRADO'} {ffmpeg_version(ffmpeg)}")
    print(f"ffprobe: {ffprobe or 'NÃO ENCONTRADO'}")
    return 0 if ffmpeg and ffprobe else 2


def main() -> int:
    if "--selftest" in sys.argv[1:]:
        return _selftest()
    app = create_app(sys.argv)
    opener = FileOpenFilter(app)
    app.installEventFilter(opener)
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    initial = [Path(a) for a in sys.argv[1:] if not a.startswith("-")]
    win = MainWindow(ffmpeg, ffprobe, ffmpeg_version(ffmpeg), initial_paths=initial)
    opener.attach(win)
    win.show()
    _dark_title_bar(win)
    if not ffmpeg:
        QMessageBox.warning(
            win, APP_NAME,
            "O ffmpeg não foi encontrado.\n\nInstale pelo terminal com:\n"
            f"{INSTALL_HINT}\n\ne abra o Xremover novamente.",
        )
    return app.exec()
