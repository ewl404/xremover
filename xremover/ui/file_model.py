"""Modelo da lista de arquivos e delegate que desenha a coluna de status."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..media import classify
from . import style

PENDING, PROCESSING, DONE, ERROR, CANCELLED = "pending", "processing", "done", "error", "cancelled"

_STATUS_TEXT = {
    PENDING: "Aguardando",
    PROCESSING: "Processando",
    DONE: "Concluído",
    ERROR: "Erro",
    CANCELLED: "Cancelado",
}
_STATUS_COLOR = {
    PENDING: style.MUTED,
    PROCESSING: style.ACCENT_B,
    DONE: style.SUCCESS,
    ERROR: style.ERROR,
    CANCELLED: style.WARNING,
}


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


@dataclass
class FileItem:
    path: Path
    kind: str
    size: int
    status: str = PENDING
    progress: float = 0.0
    output: Optional[Path] = None
    error: str = ""


class FileTableModel(QAbstractTableModel):
    COLUMNS = ["#", "ARQUIVO", "TIPO", "TAMANHO", "STATUS"]
    COL_STATUS = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[FileItem] = []
        self._keys: set[str] = set()

    # ----- API -----
    @property
    def items(self) -> list[FileItem]:
        return self._items

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(str(path.resolve()))

    def add_paths(self, paths: Iterable[Path]) -> tuple[int, int]:
        """Adiciona arquivos suportados. Retorna (adicionados, ignorados)."""
        new: list[FileItem] = []
        skipped = 0
        for p in paths:
            p = Path(p)
            kind = classify(p)
            if kind is None or not p.is_file():
                skipped += 1
                continue
            key = self._key(p)
            if key in self._keys:
                skipped += 1
                continue
            self._keys.add(key)
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            new.append(FileItem(p, kind, size))
        if new:
            start = len(self._items)
            self.beginInsertRows(QModelIndex(), start, start + len(new) - 1)
            self._items.extend(new)
            self.endInsertRows()
        return len(new), skipped

    def remove_rows(self, rows: Iterable[int]) -> None:
        valid = sorted({r for r in rows if 0 <= r < len(self._items)}, reverse=True)
        # Agrupa em blocos contíguos (de trás para frente) e remove cada bloco de uma vez.
        ranges: list[tuple[int, int]] = []
        for r in valid:
            if ranges and ranges[-1][0] == r + 1:
                ranges[-1] = (r, ranges[-1][1])
            else:
                ranges.append((r, r))
        if len(ranges) > 20:
            drop = set(valid)
            self.beginResetModel()
            for r in drop:
                self._keys.discard(self._key(self._items[r].path))
            self._items = [it for i, it in enumerate(self._items) if i not in drop]
            self.endResetModel()
            return
        for first, last in ranges:
            self.beginRemoveRows(QModelIndex(), first, last)
            for item in self._items[first:last + 1]:
                self._keys.discard(self._key(item.path))
            del self._items[first:last + 1]
            self.endRemoveRows()
        self._refresh_numbers()

    def clear(self) -> None:
        self.beginResetModel()
        self._items.clear()
        self._keys.clear()
        self.endResetModel()

    def set_status(self, row: int, status: str, progress: Optional[float] = None,
                   output: Optional[Path] = None, error: Optional[str] = None) -> None:
        item = self._items[row]
        item.status = status
        if progress is not None:
            item.progress = progress
        if output is not None:
            item.output = output
        if error is not None:
            item.error = error
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.COLUMNS) - 1))

    def set_progress(self, row: int, progress: float) -> None:
        self._items[row].progress = progress
        idx = self.index(row, self.COL_STATUS)
        self.dataChanged.emit(idx, idx)

    def count_by_kind(self) -> tuple[int, int]:
        videos = sum(1 for i in self._items if i.kind == "video")
        return videos, len(self._items) - videos

    def _refresh_numbers(self) -> None:
        if self._items:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._items) - 1, 0))

    # ----- Qt -----
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.COLUMNS[section]
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item = self._items[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return str(index.row() + 1)
            if col == 1:
                return item.path.name
            if col == 2:
                return "Vídeo" if item.kind == "video" else "Imagem"
            if col == 3:
                return human_size(item.size)
            if col == 4:
                return _STATUS_TEXT[item.status]
        elif role == Qt.ToolTipRole:
            if col == 1:
                tip = str(item.path)
                if item.output:
                    tip += f"\n→ {item.output.name}"
                return tip
            if col == 4 and item.error:
                return item.error
        elif role == Qt.ForegroundRole and col in (0, 2, 3):
            return QColor(style.MUTED)
        elif role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        elif role == Qt.UserRole:
            return item
        return None


class StatusDelegate(QStyledItemDelegate):
    """Desenha o status como uma pílula colorida, com barra durante o processamento."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        item: FileItem = index.data(Qt.UserRole)
        if item is None:
            return super().paint(painter, option, index)
        painter.save()
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, QColor(124, 92, 255, 56))
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor(_STATUS_COLOR[item.status])
        r = QRectF(option.rect).adjusted(8, 8, -8, -8)
        pill_w = min(r.width(), 150.0)
        pill = QRectF(r.left(), r.top(), pill_w, r.height())

        bg = QColor(color)
        bg.setAlpha(26)
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)

        if item.status == PROCESSING and item.progress > 0:
            fill = QRectF(pill)
            fill.setWidth(max(pill.height(), pill_w * min(item.progress, 100) / 100))
            fc = QColor(color)
            fc.setAlpha(60)
            painter.setBrush(fc)
            painter.drawRoundedRect(fill, pill.height() / 2, pill.height() / 2)

        border = QColor(color)
        border.setAlpha(90)
        painter.setPen(QPen(border, 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)

        text = _STATUS_TEXT[item.status]
        if item.status == PROCESSING:
            text = f"{text} {item.progress:.0f}%"
        painter.setPen(color)
        f = painter.font()
        f.setPointSizeF(8.5)
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(pill, Qt.AlignCenter, text)
        painter.restore()
