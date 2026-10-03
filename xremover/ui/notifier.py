"""Notificações do Windows via ícone na bandeja."""
from __future__ import annotations

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .. import APP_NAME


class Notifier:
    def __init__(self, window: QWidget, icon: QIcon):
        self._window = window
        self.tray = QSystemTrayIcon(icon, window)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu(window)
        show = QAction("Mostrar janela", menu)
        show.triggered.connect(self.bring_to_front)
        menu.addAction(show)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.Trigger and self.bring_to_front())
        self.tray.messageClicked.connect(self.bring_to_front)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def set_tooltip(self, text: str) -> None:
        self.tray.setToolTip(text)

    def notify(self, title: str, message: str, error: bool = False) -> None:
        kind = QSystemTrayIcon.Warning if error else QSystemTrayIcon.Information
        if self.tray.isVisible():
            self.tray.showMessage(title, message, kind, 10_000)
        QApplication.alert(self._window, 0)  # pisca na barra de tarefas

    def bring_to_front(self) -> None:
        w = self._window
        if w.isMinimized():
            w.showNormal()
        w.show()
        w.raise_()
        w.activateWindow()

    def hide(self) -> None:
        self.tray.hide()
