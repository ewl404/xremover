"""Janela principal do Xremover."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Slot
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
    QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLayout, QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QTableView, QVBoxLayout, QWidget,
)

from .. import APP_NAME, APP_SHORT_NAME, APP_VERSION
from ..ffmpeg_cmd import (DEFAULT_QUALITY, INSTALL_HINT, SPEED_MAX, SPEED_MIN, VISIBLE_DEFAULT,
                          VISIBLE_LEVELS, normalize_speed)
from ..media import IMAGE_EXTS, VIDEO_EXTS
from ..naming import plan_output_paths, sanitize_base_name
from ..worker import BatchWorker, Job
from .file_model import CANCELLED, DONE, ERROR, PENDING, PROCESSING, FileTableModel, StatusDelegate
from .notifier import Notifier
from .resources import asset_path
from .style import for_platform
from ..effects import DUOTONE_HIGH, DUOTONE_MID, DUOTONE_SHADOW, EffectParams, hex_to_rgb, rgb_to_hex

# Faixa padrão de opacidade (de, até) do plexus e do bokeh, sorteada a cada passada.
PLEXUS_RANGE_DEFAULT = (30, 55)
BOKEH_RANGE_DEFAULT = (15, 35)

_NAT = re.compile(r"(\d+)")


def natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in _NAT.split(p.name)]


def list_folder(folder: Path) -> list[Path]:
    """Arquivos do nível superior da pasta, em ordem natural."""
    try:
        return sorted((p for p in folder.iterdir() if p.is_file()), key=natural_key)
    except OSError:
        return []


def expand_paths(paths: Iterable[Path]) -> list[Path]:
    """Troca cada pasta pelos arquivos do seu nível superior; arquivos ficam como estão."""
    out: list[Path] = []
    for p in paths:
        p = Path(p)
        out.extend(list_folder(p) if p.is_dir() else [p])
    return out


def format_eta(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"~{seconds} s restantes"
    minutes = seconds // 60
    if minutes < 60:
        return f"~{minutes} min restantes"
    return f"~{minutes // 60} h {minutes % 60:02d} min restantes"


def _card() -> QFrame:
    f = QFrame()
    f.setObjectName("card")
    shadow = QGraphicsDropShadowEffect(f)
    shadow.setBlurRadius(32)
    shadow.setOffset(0, 8)
    shadow.setColor(QColor(0, 0, 0, 110))
    f.setGraphicsEffect(shadow)
    return f


def _label(text: str, name: str = "") -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    return lb


class DropZone(QFrame):
    def __init__(self, icon: QIcon):
        super().__init__()
        self.setObjectName("dropZone")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(10)
        pic = QLabel()
        pic.setPixmap(icon.pixmap(72, 72))
        pic.setAlignment(Qt.AlignCenter)
        title = _label("Arraste vídeos e imagens aqui", "dropTitle")
        title.setAlignment(Qt.AlignCenter)
        sub = _label("ou use os botões “Adicionar arquivos” e “Adicionar pasta”", "muted")
        sub.setAlignment(Qt.AlignCenter)
        exts = sorted(e.lstrip(".").upper() for e in VIDEO_EXTS | IMAGE_EXTS)
        fmt = _label(" · ".join(exts), "muted")
        fmt.setAlignment(Qt.AlignCenter)
        fmt.setWordWrap(True)
        fmt.setStyleSheet(for_platform("font-size: 8pt;"))
        for w in (pic, title, sub, fmt):
            lay.addWidget(w)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class MainWindow(QMainWindow):
    def __init__(self, ffmpeg: Optional[str], ffprobe: Optional[str],
                 ffmpeg_version: str = "", settings: Optional[QSettings] = None,
                 initial_paths: Iterable[Path] = ()):
        super().__init__()
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        self.settings = settings or QSettings("for404", "Xremover")
        self.icon = QIcon(str(asset_path("icon.png")))
        self.model = FileTableModel(self)

        self._thread: Optional[QThread] = None
        self._worker: Optional[BatchWorker] = None
        self._jobs: dict[int, Job] = {}
        self._total = 0
        self._done = 0
        self._current_pct = 0.0
        self._start = 0.0
        self._failures: list[tuple[Job, str]] = []
        self._batch_out: Optional[Path] = None
        self._pending_summary: Optional[tuple] = None
        self._closing = False

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(self.icon)
        self.resize(1260, 800)
        # Só a altura mínima é fixa: a largura mínima vem do layout, então a janela nunca
        # fica estreita a ponto de cortar os botões ou o painel de configurações.
        self.setMinimumHeight(660)
        self.setAcceptDrops(True)

        self._build_ui(ffmpeg_version)
        self.notifier = Notifier(self, self.icon)
        self._restore_settings()
        self.model.rowsInserted.connect(self._on_list_changed)
        self.model.rowsRemoved.connect(self._on_list_changed)
        self.model.modelReset.connect(self._on_list_changed)
        self._on_list_changed()
        initial = list(initial_paths)
        if initial:
            self.add_paths(expand_paths(initial))

    # ------------------------------------------------------------------ UI
    def _build_ui(self, ffmpeg_version: str) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(28, 22, 28, 24)
        outer.setSpacing(18)

        outer.addLayout(self._build_header(ffmpeg_version))

        body = QHBoxLayout()
        body.setSpacing(18)
        body.addWidget(self._build_files_card(), 1)
        body.addWidget(self._build_output_card())
        outer.addLayout(body, 1)
        outer.addWidget(self._build_footer())

    def _build_header(self, ffmpeg_version: str) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(14)
        logo = QLabel()
        logo.setPixmap(self.icon.pixmap(52, 52))
        h.addWidget(logo)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(_label(APP_SHORT_NAME, "appTitle"))
        badge = _label("@forever404.exe", "appBadge")
        row.addWidget(badge, 0, Qt.AlignVCenter)
        row.addStretch()
        titles.addLayout(row)
        titles.addWidget(_label("Remova metadados de vídeos e imagens em lote, com um clique.", "appSubtitle"))
        h.addLayout(titles, 1)

        if self.ffmpeg:
            text = f"●  ffmpeg {ffmpeg_version} pronto" if ffmpeg_version else "●  ffmpeg pronto"
            state = "ok"
        else:
            text, state = "●  ffmpeg não encontrado", "error"
        self.ffmpeg_chip = _label(text, "chip")
        self.ffmpeg_chip.setProperty("state", state)
        self.ffmpeg_chip.setToolTip(self.ffmpeg or f"Instale com: {INSTALL_HINT}")
        h.addWidget(self.ffmpeg_chip, 0, Qt.AlignVCenter)
        ver = _label(f"v{APP_VERSION}", "muted")
        h.addWidget(ver, 0, Qt.AlignVCenter)
        return h

    def _build_files_card(self) -> QFrame:
        card = _card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        top = QHBoxLayout()
        top.addWidget(_label("Arquivos", "cardTitle"))
        self.count_label = _label("", "muted")
        top.addWidget(self.count_label)
        top.addStretch()
        self.add_files_btn = QPushButton("＋  Adicionar arquivos")
        self.add_files_btn.setObjectName("addFilesButton")
        self.add_folder_btn = QPushButton("📁  Adicionar pasta")
        self.add_folder_btn.setObjectName("addFolderButton")
        self.remove_btn = QPushButton("Remover")
        self.remove_btn.setObjectName("ghost")
        self.remove_btn.setToolTip("Remover selecionados (Delete)")
        self.clear_btn = QPushButton("Limpar")
        self.clear_btn.setObjectName("ghost")
        top.setSpacing(6)
        for b in (self.add_files_btn, self.add_folder_btn, self.remove_btn, self.clear_btn):
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)  # nunca corta o texto
            top.addWidget(b)
        lay.addLayout(top)

        self.import_info = _label("", "muted")
        self.import_info.setStyleSheet(for_platform("font-size: 9pt;"))
        self.import_info.hide()
        lay.addWidget(self.import_info)

        self.stack = QStackedWidget()
        self.drop_zone = DropZone(self.icon)
        self.table = QTableView()
        self.table.setObjectName("fileTable")
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(FileTableModel.COL_STATUS, StatusDelegate(self.table))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setSectionResizeMode(QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, w in ((0, 60), (2, 90), (3, 100), (4, 175)):
            self.table.setColumnWidth(col, w)
        self.stack.addWidget(self.drop_zone)
        self.stack.addWidget(self.table)
        lay.addWidget(self.stack, 1)

        self.add_files_btn.clicked.connect(self.pick_files)
        self.add_folder_btn.clicked.connect(self.pick_folder)
        self.remove_btn.clicked.connect(self.remove_selected)
        self.clear_btn.clicked.connect(self.clear_list)
        QShortcut(QKeySequence.Delete, self.table, activated=self.remove_selected)
        if sys.platform == "darwin":  # teclado do Mac não tem a tecla Delete
            QShortcut(QKeySequence(Qt.Key_Backspace), self.table, activated=self.remove_selected)
        self.table.selectionModel().selectionChanged.connect(self._update_state)
        return card

    def _build_output_card(self) -> QFrame:
        card = _card()
        card.setFixedWidth(460)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(22, 18, 22, 22)
        card_lay.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(6)
        lay.setSizeConstraint(QLayout.SetMinimumSize)
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        card_lay.addWidget(scroll, 1)
        lay.addWidget(_label("Saída", "cardTitle"))
        metadata_hint = _label("Metadados removidos de imagens e vídeos.", "muted")
        metadata_hint.setWordWrap(True)
        metadata_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(metadata_hint)
        self._build_presets_section(lay)
        lay.addSpacing(4)

        lay.addWidget(_label("PASTA DE DESTINO", "fieldLabel"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.out_edit = QLineEdit()
        self.out_edit.setObjectName("outputFolderInput")
        self.out_edit.setReadOnly(True)
        self.out_edit.setPlaceholderText("Nenhuma pasta escolhida")
        self.out_btn = QPushButton("Escolher…")
        self.out_btn.setObjectName("chooseFolderButton")
        self.out_btn.setCursor(Qt.PointingHandCursor)
        row.addWidget(self.out_edit, 1)
        row.addWidget(self.out_btn)
        lay.addLayout(row)
        lay.addSpacing(8)

        lay.addWidget(_label("NOME DOS ARQUIVOS", "fieldLabel"))
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("baseNameInput")
        self.name_edit.setPlaceholderText("Ex.: VIDEO-TAL")
        self.name_edit.setMaxLength(120)
        lay.addWidget(self.name_edit)
        self.name_hint = _label("", "hint")
        self.name_hint.hide()
        lay.addWidget(self.name_hint)

        lay.addSpacing(6)
        self.mirror_check = QCheckBox("Espelhar imagens e vídeos")
        self.mirror_check.setObjectName("mirrorMediaCheckBox")
        self.mirror_check.setCursor(Qt.PointingHandCursor)
        self.mirror_check.setToolTip("Espelhamento horizontal: troca esquerda e direita de imagens e vídeos.")
        lay.addWidget(self.mirror_check)
        mirror_hint = _label("Troca esquerda e direita, inclusive textos.", "muted")
        mirror_hint.setWordWrap(True)
        mirror_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(mirror_hint)

        lay.addSpacing(8)
        lay.addWidget(_label("VARIAÇÃO VISÍVEL", "fieldLabel"))
        self.visible_combo = QComboBox()
        self.visible_combo.setObjectName("visibleLevelCombo")
        self.visible_combo.setCursor(Qt.PointingHandCursor)
        for key, text in (("leve", "Leve · parece a mesma foto"),
                          ("media", "Média · leve mudança de corte e cor"),
                          ("forte", "Forte · corte, giro e cor notáveis")):
            self.visible_combo.addItem(text, key)
        self.visible_combo.setToolTip(
            "Cada imagem/vídeo sai com enquadramento (zoom, deslocamento, leve giro)\n"
            "e cor sorteados a cada passada, com ou sem o efeito Tech / Digital.\n"
            "Forte pode cortar textos encostados na borda.")
        lay.addWidget(self.visible_combo)
        visible_hint = _label("Mesma origem, resultado diferente a cada passada.", "muted")
        visible_hint.setWordWrap(True)
        visible_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(visible_hint)

        lay.addSpacing(6)
        self.noise_check = QCheckBox("Adicionar ruído leve ao áudio")
        self.noise_check.setObjectName("audioNoiseCheckBox")
        self.noise_check.setCursor(Qt.PointingHandCursor)
        self.noise_check.setToolTip("Aplica ruído em volume muito baixo às faixas de áudio dos vídeos.")
        lay.addWidget(self.noise_check)
        noise_hint = _label("Pode ser perceptível em trechos silenciosos.", "muted")
        noise_hint.setWordWrap(True)
        noise_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(noise_hint)

        lay.addSpacing(8)
        lay.addWidget(_label("VELOCIDADE DO VÍDEO", "fieldLabel"))
        speed_row = QHBoxLayout()
        speed_row.setSpacing(6)
        self.speed_spin = QDoubleSpinBox()
        self.speed_spin.setObjectName("speedSpinBox")
        self.speed_spin.setRange(SPEED_MIN, SPEED_MAX)
        self.speed_spin.setSingleStep(0.05)
        self.speed_spin.setDecimals(2)
        self.speed_spin.setSuffix("x")
        self.speed_spin.setValue(1.0)
        self.speed_spin.setToolTip("1,00x = normal · 1,10x = 10% mais rápido · 0,90x = 10% mais lento.\n"
                                   "O tom da voz é mantido.")
        self.speed_spin.setMinimumWidth(96)
        speed_row.addWidget(self.speed_spin, 1)
        self.speed_buttons = []
        for value in (0.9, 1.0, 1.1):
            b = QPushButton(f"{value:.1f}x".replace(".", ","))
            b.setObjectName("speedPreset")
            b.setFixedWidth(54)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=value: self.speed_spin.setValue(v))
            speed_row.addWidget(b)
            self.speed_buttons.append(b)
        lay.addLayout(speed_row)
        self.speed_hint = _label("", "muted")
        self.speed_hint.setWordWrap(True)
        self.speed_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(self.speed_hint)

        lay.addSpacing(8)
        lay.addWidget(_label("MODO DE CODIFICAÇÃO", "fieldLabel"))
        self.quality_combo = QComboBox()
        self.quality_combo.setObjectName("qualityCombo")
        self.quality_combo.setCursor(Qt.PointingHandCursor)
        for key, text in (("maxima", "Máxima qualidade (mais lento)"),
                          ("equilibrada", "Equilibrado · ~35% mais rápido"),
                          ("rapida", "Rápido · ~75% mais rápido")):
            self.quality_combo.addItem(text, key)
        self.quality_combo.setToolTip("Os modos mais rápidos mantêm qualidade visual quase idêntica\n"
                                      "(testado: 99,8% / 99,8% / 99,7% de similaridade).")
        lay.addWidget(self.quality_combo)

        self._build_effect_section(lay)

        lay.addSpacing(6)
        lay.addWidget(_label("PRÉ-VISUALIZAÇÃO", "fieldLabel"))
        self.preview = _label("", "preview")
        self.preview.setObjectName("preview")
        self.preview.setWordWrap(True)
        self.preview.setTextFormat(Qt.PlainText)
        self.preview.setMinimumHeight(96)
        self.preview.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        lay.addWidget(self.preview)

        lay.addSpacing(6)
        stats = QHBoxLayout()
        stats.setSpacing(8)
        self.stat_total = self._stat_box(stats, "Total")
        self.stat_videos = self._stat_box(stats, "Vídeos")
        self.stat_images = self._stat_box(stats, "Imagens")
        lay.addLayout(stats)

        lay.addStretch()
        self.process_btn = QPushButton("Processar")
        self.process_btn.setObjectName("primary")
        self.process_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.hide()
        card_lay.addWidget(self.process_btn)
        card_lay.addWidget(self.cancel_btn)
        self.ready_hint = _label("", "muted")
        self.ready_hint.setAlignment(Qt.AlignCenter)
        self.ready_hint.setWordWrap(True)
        self.ready_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        card_lay.addWidget(self.ready_hint)

        self.out_btn.clicked.connect(self.pick_output)
        self.name_edit.textChanged.connect(self._update_state)
        self.speed_spin.valueChanged.connect(self._update_speed_hint)
        self.process_btn.clicked.connect(self.start_processing)
        self.cancel_btn.clicked.connect(self.request_cancel)
        return card

    # -------------------------------------------- edições salvas (presets)
    def _build_presets_section(self, lay: QVBoxLayout) -> None:
        lay.addSpacing(4)
        lay.addWidget(_label("EDIÇÕES SALVAS", "fieldLabel"))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.preset_combo = QComboBox()
        self.preset_combo.setObjectName("presetCombo")
        self.preset_combo.setCursor(Qt.PointingHandCursor)
        self.preset_combo.setToolTip("Escolha uma edição salva para voltar a ela na hora.")
        # Não deixa nomes longos alargarem o painel: a lista ocupa só o espaço que sobra.
        self.preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(8)
        self.preset_combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        row.addWidget(self.preset_combo, 1)
        self.preset_save_btn = QPushButton("Salvar edição")
        self.preset_save_btn.setObjectName("presetSaveButton")
        self.preset_save_btn.setCursor(Qt.PointingHandCursor)
        self.preset_save_btn.setToolTip(
            "Guarda espelhar, variação visível, ruído, velocidade, modo de codificação\n"
            "e todo o efeito Tech / Digital com um nome. Mesmo nome = atualiza.")
        row.addWidget(self.preset_save_btn)
        self.preset_delete_btn = QPushButton("Excluir")
        self.preset_delete_btn.setObjectName("ghost")
        self.preset_delete_btn.setCursor(Qt.PointingHandCursor)
        self.preset_delete_btn.setToolTip("Apaga a edição salva escolhida.")
        row.addWidget(self.preset_delete_btn)
        lay.addLayout(row)
        self.preset_hint = _label("Salve a edição atual e volte a ela com um clique.", "muted")
        self.preset_hint.setWordWrap(True)
        self.preset_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(self.preset_hint)
        self.preset_combo.activated.connect(self._on_preset_chosen)
        self.preset_save_btn.clicked.connect(self._ask_and_save_preset)
        self.preset_delete_btn.clicked.connect(self._ask_and_delete_preset)

    _PRESET_PLACEHOLDER = "— Escolher edição salva —"

    def _presets(self) -> dict[str, dict]:
        try:
            data = json.loads(self.settings.value("edit_presets", "{}", str) or "{}")
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
        except (ValueError, AttributeError):
            return {}

    def _store_presets(self, presets: dict[str, dict]) -> None:
        self.settings.setValue("edit_presets", json.dumps(presets, ensure_ascii=False))
        self.settings.sync()

    def _refresh_presets(self, select: str = "") -> None:
        names = sorted(self._presets(), key=str.lower)
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem(self._PRESET_PLACEHOLDER if names
                                  else "Nenhuma edição salva ainda", "")
        for name in names:
            self.preset_combo.addItem(name, name)
        idx = self.preset_combo.findData(select) if select else 0
        self.preset_combo.setCurrentIndex(max(0, idx))
        self.preset_combo.blockSignals(False)
        self.preset_delete_btn.setEnabled(bool(self.preset_combo.currentData()))

    def save_preset(self, name: str) -> bool:
        """Salva (ou atualiza) a edição atual com esse nome."""
        name = name.strip()
        if not name:
            return False
        presets = self._presets()
        presets[name] = self._edit_state()
        self._store_presets(presets)
        self._refresh_presets(select=name)
        self.settings.setValue("edit_preset_current", name)
        self.preset_hint.setText(f"Edição “{name}” salva.")
        return True

    def apply_preset(self, name: str) -> bool:
        """Volta para a edição salva com esse nome."""
        state = self._presets().get(name)
        if state is None:
            return False
        self._apply_edit_state(state)
        self._refresh_presets(select=name)
        self.settings.setValue("edit_preset_current", name)
        self._save_settings()
        self.preset_hint.setText(f"Usando a edição “{name}”.")
        self._update_state()
        return True

    def delete_preset(self, name: str) -> bool:
        presets = self._presets()
        if name not in presets:
            return False
        del presets[name]
        self._store_presets(presets)
        self._refresh_presets()
        if self.settings.value("edit_preset_current", "", str) == name:
            self.settings.setValue("edit_preset_current", "")
        self.preset_hint.setText(f"Edição “{name}” excluída.")
        return True

    @Slot(int)
    def _on_preset_chosen(self, _index: int) -> None:
        name = self.preset_combo.currentData()
        if name:
            self.apply_preset(name)
        else:
            self.preset_delete_btn.setEnabled(False)

    @Slot()
    def _ask_and_save_preset(self) -> None:
        current = self.preset_combo.currentData() or ""
        name, ok = QInputDialog.getText(self, APP_NAME, "Nome desta edição:", text=current)
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self._presets() and name != current:
            answer = QMessageBox.question(
                self, APP_NAME, f"Já existe uma edição “{name}”. Substituir?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.save_preset(name)

    @Slot()
    def _ask_and_delete_preset(self) -> None:
        name = self.preset_combo.currentData()
        if not name:
            return
        answer = QMessageBox.question(self, APP_NAME, f"Excluir a edição “{name}”?",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.delete_preset(name)

    # -------------------------------------------- efeito "Tech / Digital"
    def _pct_slider(self, label: str, value: int) -> tuple[QSlider, QHBoxLayout]:
        row = QHBoxLayout()
        row.setSpacing(8)
        name = _label(label, "muted")
        name.setMinimumWidth(78)
        row.addWidget(name)
        s = QSlider(Qt.Horizontal)
        s.setRange(0, 100)
        s.setValue(value)
        s.setCursor(Qt.PointingHandCursor)
        val = _label(f"{value}%", "muted")
        val.setMinimumWidth(38)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        s.valueChanged.connect(lambda v, lb=val: lb.setText(f"{v}%"))
        row.addWidget(s, 1)
        row.addWidget(val)
        return s, row

    def _pct_range(self, label: str, low: int, high: int) -> tuple[QSpinBox, QSpinBox, QHBoxLayout]:
        """Linha "Nome  de [x%] até [y%]": cada passada sorteia um valor dentro da faixa."""
        row = QHBoxLayout()
        row.setSpacing(6)
        name = _label(label, "muted")
        name.setMinimumWidth(78)
        row.addWidget(name)
        spins = []
        for text, value in (("de", low), ("até", high)):
            row.addWidget(_label(text, "muted"))
            sp = QSpinBox()
            sp.setRange(0, 100)
            sp.setSuffix("%")
            sp.setValue(value)
            sp.setToolTip("A cada passada a opacidade é sorteada entre os dois valores.\n"
                          "Valores iguais = opacidade fixa.")
            row.addWidget(sp, 1)
            spins.append(sp)
        lo, hi = spins
        # Mantém de ≤ até: mexer num empurra o outro.
        lo.valueChanged.connect(lambda v: hi.setValue(v) if hi.value() < v else None)
        hi.valueChanged.connect(lambda v: lo.setValue(v) if lo.value() > v else None)
        return lo, hi, row

    def _apply_swatch(self, btn: QPushButton, hex_color: str) -> None:
        btn.setText(hex_color)
        btn.setStyleSheet(f"QPushButton{{background:{hex_color}; color:#fff;"
                          "border:1px solid rgba(255,255,255,0.3); border-radius:6px;}")

    def _pick_color(self, key: str) -> None:
        btn = self.color_btns[key]
        chosen = QColorDialog.getColor(QColor(btn.property("rgb")), self, "Escolher cor")
        if chosen.isValid():
            self._apply_swatch(btn, chosen.name().upper())
            btn.setProperty("rgb", chosen.name().upper())

    def _build_effect_section(self, lay: QVBoxLayout) -> None:
        d = EffectParams()
        lay.addSpacing(10)
        self.effect_check = QCheckBox("Efeito visual: Tech / Digital")
        self.effect_check.setObjectName("techEffectCheckBox")
        self.effect_check.setCursor(Qt.PointingHandCursor)
        self.effect_check.setToolTip("Overlay de dados/IA: duotone azul + halftone nas bordas + "
                                     "rede de pontos (plexus) + bokeh.")
        lay.addWidget(self.effect_check)
        hint = _label("Duotone azul, halftone nas bordas, rede de pontos e bokeh. "
                      "Por enquanto só em imagens.", "muted")
        hint.setWordWrap(True)
        hint.setStyleSheet(for_platform("font-size: 9pt;"))
        lay.addWidget(hint)

        self.effect_box = QFrame()
        self.effect_box.setObjectName("effectBox")
        box = QVBoxLayout(self.effect_box)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(4)

        self.effect_intensity, row = self._pct_slider("INTENSIDADE", int(d.intensity * 100))
        box.addLayout(row)

        box.addWidget(_label("CAMADAS", "fieldLabel"))
        self.layer_checks: dict[str, QCheckBox] = {}
        layers_row = QHBoxLayout()
        layers_row.setSpacing(12)
        for key, text in (("duotone", "Duotone"), ("halftone", "Halftone"),
                          ("plexus", "Plexus"), ("bokeh", "Bokeh")):
            cb = QCheckBox(text)
            cb.setChecked(getattr(d, key))
            cb.setCursor(Qt.PointingHandCursor)
            self.layer_checks[key] = cb
            layers_row.addWidget(cb)
        layers_row.addStretch()
        box.addLayout(layers_row)

        box.addWidget(_label("CORES DO DUOTONE · sombra · meio · luz", "fieldLabel"))
        colors_row = QHBoxLayout()
        colors_row.setSpacing(8)
        self.color_btns: dict[str, QPushButton] = {}
        for key, rgb in (("shadow", d.shadow), ("mid", d.mid), ("high", d.high)):
            btn = QPushButton()
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.setProperty("rgb", rgb_to_hex(rgb))
            self._apply_swatch(btn, rgb_to_hex(rgb))
            btn.clicked.connect(lambda _=False, k=key: self._pick_color(k))
            self.color_btns[key] = btn
            colors_row.addWidget(btn, 1)
        box.addLayout(colors_row)

        box.addWidget(_label("OPACIDADE DAS CAMADAS", "fieldLabel"))
        self.op_halftone, r1 = self._pct_slider("Halftone", int(d.halftone_opacity * 100))
        box.addLayout(r1)
        range_hint = _label("Plexus e bokeh: posição e opacidade sorteadas a cada passada, "
                            "dentro da faixa.", "muted")
        range_hint.setWordWrap(True)
        range_hint.setStyleSheet(for_platform("font-size: 9pt;"))
        box.addWidget(range_hint)
        self.op_plexus, self.op_plexus_max, r2 = self._pct_range(
            "Plexus", *PLEXUS_RANGE_DEFAULT)
        self.op_bokeh, self.op_bokeh_max, r3 = self._pct_range(
            "Bokeh", *BOKEH_RANGE_DEFAULT)
        for r in (r2, r3):
            box.addLayout(r)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        self.spin_dotspacing = QDoubleSpinBox()
        self.spin_dotspacing.setRange(0.4, 5.0)
        self.spin_dotspacing.setSingleStep(0.1)
        self.spin_dotspacing.setDecimals(1)
        self.spin_dotspacing.setSuffix("%")
        self.spin_dotspacing.setValue(d.dot_spacing * 100)
        self.spin_nodes = QSpinBox()
        self.spin_nodes.setRange(0, 200)
        self.spin_nodes.setValue(d.node_count)
        self.spin_linkdist = QDoubleSpinBox()
        self.spin_linkdist.setRange(2.0, 40.0)
        self.spin_linkdist.setSingleStep(0.5)
        self.spin_linkdist.setDecimals(1)
        self.spin_linkdist.setSuffix("%")
        self.spin_linkdist.setValue(d.link_distance * 100)
        # Uma linha só: nome em cima de cada campo (mais compacto).
        for c, (text, tip, widget) in enumerate((
                ("Espaçamento", "Espaçamento dos pontos do halftone", self.spin_dotspacing),
                ("Nº de nós", "Nº de nós da rede (plexus)", self.spin_nodes),
                ("Ligação", "Distância máxima para ligar dois nós", self.spin_linkdist))):
            name = _label(text, "muted")
            name.setToolTip(tip)
            widget.setToolTip(tip)
            grid.addWidget(name, 0, c)
            grid.addWidget(widget, 1, c)
            grid.setColumnStretch(c, 1)
        box.addLayout(grid)

        lay.addWidget(self.effect_box)
        self.effect_check.toggled.connect(self.effect_box.setVisible)
        self.effect_box.setVisible(self.effect_check.isChecked())

    def _effect_params(self) -> Optional[EffectParams]:
        if not self.effect_check.isChecked():
            return None

        def rgb(key: str) -> tuple[int, int, int]:
            return hex_to_rgb(self.color_btns[key].property("rgb"))

        return EffectParams(
            enabled=True,
            intensity=self.effect_intensity.value() / 100,
            duotone=self.layer_checks["duotone"].isChecked(),
            halftone=self.layer_checks["halftone"].isChecked(),
            plexus=self.layer_checks["plexus"].isChecked(),
            bokeh=self.layer_checks["bokeh"].isChecked(),
            shadow=rgb("shadow"), mid=rgb("mid"), high=rgb("high"),
            halftone_opacity=self.op_halftone.value() / 100,
            line_opacity=self.op_plexus.value() / 100,
            line_opacity_max=self.op_plexus_max.value() / 100,
            bokeh_opacity=self.op_bokeh.value() / 100,
            bokeh_opacity_max=self.op_bokeh_max.value() / 100,
            dot_spacing=self.spin_dotspacing.value() / 100,
            node_count=self.spin_nodes.value(),
            link_distance=self.spin_linkdist.value() / 100,
        )

    def _stat_box(self, layout: QHBoxLayout, label: str) -> QLabel:
        box = QFrame()
        box.setObjectName("statBox")
        v = QVBoxLayout(box)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(0)
        value = _label("0", "statValue")
        v.addWidget(value)
        v.addWidget(_label(label, "statLabel"))
        layout.addWidget(box, 1)
        return value

    def _build_footer(self) -> QFrame:
        card = _card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 16, 22, 18)
        lay.setSpacing(8)

        r1 = QHBoxLayout()
        self.overall_label = _label("Pronto para começar", "cardTitle")
        self.overall_label.setStyleSheet(for_platform("font-size: 11pt;"))
        self.eta_label = _label("", "muted")
        r1.addWidget(self.overall_label)
        r1.addStretch()
        r1.addWidget(self.eta_label)
        lay.addLayout(r1)

        self.overall_bar = QProgressBar()
        self.overall_bar.setObjectName("overallProgress")
        self.overall_bar.setRange(0, 100)
        self.overall_bar.setValue(0)
        self.overall_bar.setTextVisible(False)
        self.overall_bar.setFixedHeight(10)
        lay.addWidget(self.overall_bar)

        r2 = QHBoxLayout()
        self.current_label = _label("Nenhum arquivo em processamento", "muted")
        self.current_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.current_pct = _label("", "muted")
        r2.addWidget(self.current_label, 1)
        r2.addWidget(self.current_pct)
        lay.addLayout(r2)

        self.current_bar = QProgressBar()
        self.current_bar.setObjectName("thin")
        self.current_bar.setRange(0, 1000)
        self.current_bar.setValue(0)
        self.current_bar.setTextVisible(False)
        self.current_bar.setFixedHeight(6)
        lay.addWidget(self.current_bar)
        return card

    # ------------------------------------------------------------- settings
    def _restore_settings(self) -> None:
        out = self.settings.value("output_dir", "", str)
        if out:
            self.out_edit.setText(out)
            self.out_edit.setToolTip(out)
        self.name_edit.setText(self.settings.value("base_name", "", str))
        self._apply_edit_state(self._settings_edit_state())
        self._refresh_presets(select=self.settings.value("edit_preset_current", "", str))

    def _settings_edit_state(self) -> dict:
        """A edição gravada nas configurações (com os padrões e a migração das versões antigas)."""
        v = self.settings.value
        d = EffectParams()
        state = {
            "mirror_media": v("mirror_media", v("mirror_video", True, bool), bool),
            "audio_noise": v("audio_noise", False, bool),
            "visible_level": v("visible_level", VISIBLE_DEFAULT, str),
            "speed": v("speed", 1.0, float),
            "quality": v("quality", "equilibrada", str),
            "effect_enabled": v("effect_enabled", False, bool),
            "effect_intensity": v("effect_intensity", int(d.intensity * 100), int),
            "effect_op_halftone": v("effect_op_halftone", int(d.halftone_opacity * 100), int),
            "effect_dotspacing": v("effect_dotspacing", d.dot_spacing * 100, float),
            "effect_nodes": v("effect_nodes", d.node_count, int),
            "effect_linkdist": v("effect_linkdist", d.link_distance * 100, float),
        }
        for key in ("duotone", "halftone", "plexus", "bokeh"):
            state[f"effect_layer_{key}"] = v(f"effect_layer_{key}", getattr(d, key), bool)
        for key, rgb in (("shadow", d.shadow), ("mid", d.mid), ("high", d.high)):
            state[f"effect_color_{key}"] = v(f"effect_color_{key}", rgb_to_hex(rgb), str)
        for key, default in (("plexus", PLEXUS_RANGE_DEFAULT), ("bokeh", BOKEH_RANGE_DEFAULT)):
            # 1.4.0 guardava um valor só ("effect_op_plexus"): vira o "de" da faixa.
            low = v(f"effect_op_{key}", default[0], int)
            state[f"effect_op_{key}"] = low
            state[f"effect_op_{key}_max"] = v(f"effect_op_{key}_max", max(low, default[1]), int)
        return state

    def _edit_state(self) -> dict:
        """Tudo o que é "edição" (não inclui pasta de destino nem nome dos arquivos)."""
        state = {
            "mirror_media": self.mirror_check.isChecked(),
            "audio_noise": self.noise_check.isChecked(),
            "visible_level": self.visible_combo.currentData(),
            "speed": self.speed_spin.value(),
            "quality": self.quality_combo.currentData(),
            "effect_enabled": self.effect_check.isChecked(),
            "effect_intensity": self.effect_intensity.value(),
            "effect_op_halftone": self.op_halftone.value(),
            "effect_op_plexus": self.op_plexus.value(),
            "effect_op_plexus_max": self.op_plexus_max.value(),
            "effect_op_bokeh": self.op_bokeh.value(),
            "effect_op_bokeh_max": self.op_bokeh_max.value(),
            "effect_dotspacing": self.spin_dotspacing.value(),
            "effect_nodes": self.spin_nodes.value(),
            "effect_linkdist": self.spin_linkdist.value(),
        }
        for key in ("duotone", "halftone", "plexus", "bokeh"):
            state[f"effect_layer_{key}"] = self.layer_checks[key].isChecked()
        for key in ("shadow", "mid", "high"):
            state[f"effect_color_{key}"] = self.color_btns[key].property("rgb")
        return state

    def _apply_edit_state(self, state: dict) -> None:
        """Coloca uma edição na tela. Campos ausentes (edições antigas) ficam como estão."""
        def has(key):
            return key in state and state[key] is not None

        def as_bool(x):
            return x if isinstance(x, bool) else str(x).lower() in ("1", "true", "yes")

        if has("mirror_media"):
            self.mirror_check.setChecked(as_bool(state["mirror_media"]))
        if has("audio_noise"):
            self.noise_check.setChecked(as_bool(state["audio_noise"]))
        if has("visible_level"):
            level = state["visible_level"]
            idx = self.visible_combo.findData(level if level in VISIBLE_LEVELS else VISIBLE_DEFAULT)
            self.visible_combo.setCurrentIndex(max(0, idx))
        if has("speed"):
            self.speed_spin.setValue(normalize_speed(float(state["speed"])))
        if has("quality"):
            idx = self.quality_combo.findData(state["quality"])
            self.quality_combo.setCurrentIndex(idx if idx >= 0 else 0)
        if has("effect_enabled"):
            self.effect_check.setChecked(as_bool(state["effect_enabled"]))
            self.effect_box.setVisible(self.effect_check.isChecked())
        for key, widget in (("effect_intensity", self.effect_intensity),
                            ("effect_op_halftone", self.op_halftone),
                            ("effect_nodes", self.spin_nodes)):
            if has(key):
                widget.setValue(int(state[key]))
        for key, widget in (("effect_dotspacing", self.spin_dotspacing),
                            ("effect_linkdist", self.spin_linkdist)):
            if has(key):
                widget.setValue(float(state[key]))
        for key in ("duotone", "halftone", "plexus", "bokeh"):
            if has(f"effect_layer_{key}"):
                self.layer_checks[key].setChecked(as_bool(state[f"effect_layer_{key}"]))
        for key in ("shadow", "mid", "high"):
            if has(f"effect_color_{key}"):
                hexv = str(state[f"effect_color_{key}"])
                self.color_btns[key].setProperty("rgb", hexv)
                self._apply_swatch(self.color_btns[key], hexv)
        for lo, hi, key in ((self.op_plexus, self.op_plexus_max, "plexus"),
                            (self.op_bokeh, self.op_bokeh_max, "bokeh")):
            if has(f"effect_op_{key}"):
                low = int(state[f"effect_op_{key}"])
                high = int(state.get(f"effect_op_{key}_max") or low)
                hi.setValue(max(low, high))
                lo.setValue(low)
        self._update_speed_hint()

    def _save_settings(self) -> None:
        self.settings.setValue("output_dir", self.out_edit.text())
        self.settings.setValue("base_name", self.name_edit.text())
        for key, value in self._edit_state().items():
            self.settings.setValue(key, value)

    @Slot()
    def _update_speed_hint(self, *args) -> None:
        speed = normalize_speed(self.speed_spin.value())
        if speed == 1.0:
            text = "Normal — duração original."
        else:
            pct = abs(speed - 1) * 100
            word = "mais rápido" if speed > 1 else "mais lento"
            text = f"{pct:.0f}% {word} · 60 s viram {60 / speed:.1f} s. Só afeta vídeos."
        self.speed_hint.setText(text.replace(".", ",", 1) if speed != 1.0 else text)

    # ---------------------------------------------------------------- input
    @property
    def running(self) -> bool:
        return self._thread is not None

    def add_paths(self, paths: Iterable[Path]) -> tuple[int, int]:
        added, skipped = self.model.add_paths(paths)
        if added or skipped:
            parts = [f"{added} adicionado(s)"]
            if skipped:
                parts.append(f"{skipped} ignorado(s) — formato não suportado ou já na lista")
            self.import_info.setText("  ·  ".join(parts))
            self.import_info.show()
        return added, skipped

    @Slot()
    def pick_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTS | IMAGE_EXTS))
        start = self.settings.value("last_input_dir", "", str)
        files, _ = QFileDialog.getOpenFileNames(
            self, "Adicionar vídeos e imagens", start,
            f"Vídeos e imagens ({exts});;Todos os arquivos (*.*)",
        )
        if files:
            self.settings.setValue("last_input_dir", str(Path(files[0]).parent))
            self.add_paths(Path(f) for f in files)

    @Slot()
    def pick_folder(self) -> None:
        start = self.settings.value("last_input_dir", "", str)
        folder = QFileDialog.getExistingDirectory(self, "Adicionar todos os arquivos de uma pasta", start)
        if folder:
            self.settings.setValue("last_input_dir", folder)
            self.add_paths(list_folder(Path(folder)))

    @Slot()
    def pick_output(self) -> None:
        start = self.out_edit.text() or self.settings.value("last_input_dir", "", str)
        folder = QFileDialog.getExistingDirectory(self, "Escolher pasta de saída", start)
        if folder:
            self.out_edit.setText(str(Path(folder)))
            self.out_edit.setToolTip(str(Path(folder)))
            self._save_settings()
            self._update_state()

    @Slot()
    def remove_selected(self) -> None:
        if self.running:
            return
        rows = [i.row() for i in self.table.selectionModel().selectedRows()]
        self.model.remove_rows(rows)

    @Slot()
    def clear_list(self) -> None:
        if not self.running:
            self.model.clear()
            self.import_info.hide()

    # ------------------------------------------------------------ drag/drop
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and not self.running:
            e.acceptProposedAction()
            self.drop_zone.set_active(True)

    def dragLeaveEvent(self, e) -> None:
        self.drop_zone.set_active(False)

    def dropEvent(self, e) -> None:
        self.drop_zone.set_active(False)
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        self.add_paths(expand_paths(paths))
        e.acceptProposedAction()

    # ---------------------------------------------------------------- state
    def _pending_rows(self) -> list[int]:
        return [i for i, it in enumerate(self.model.items) if it.status != DONE]

    @Slot()
    def _on_list_changed(self, *args) -> None:
        n = self.model.rowCount()
        videos, images = self.model.count_by_kind()
        self.stack.setCurrentWidget(self.table if n else self.drop_zone)
        self.count_label.setText(f"· {n}" if n else "")
        self.stat_total.setText(str(n))
        self.stat_videos.setText(str(videos))
        self.stat_images.setText(str(images))
        self._update_state()

    @Slot()
    def _update_state(self, *args) -> None:
        raw = self.name_edit.text()
        base = sanitize_base_name(raw)
        if raw.strip() and base != raw.strip():
            self.name_hint.setText("Caracteres inválidos ( \\ / : * ? \" < > | ) serão removidos.")
            self.name_hint.show()
        else:
            self.name_hint.hide()

        pending = self._pending_rows()
        out = self.out_edit.text()
        self._update_preview(base, out, pending)

        problems = []
        if not self.ffmpeg:
            problems.append(f"ffmpeg não encontrado — instale com: {INSTALL_HINT}")
        if not self.model.rowCount():
            problems.append("Adicione vídeos ou imagens")
        elif not pending:
            problems.append("Todos os arquivos já foram processados")
        if not out:
            problems.append("Escolha a pasta de saída")
        if not base:
            problems.append("Digite o nome dos arquivos")

        running = self.running
        self.process_btn.setEnabled(not problems and not running)
        self.process_btn.setText(f"Processar {len(pending)} arquivo(s)" if pending else "Processar")
        if not running:
            self.ready_hint.setText(problems[0] if problems else "Você será notificado quando terminar.")
        for w in (self.add_files_btn, self.add_folder_btn, self.clear_btn, self.out_btn,
                  self.name_edit, self.mirror_check, self.noise_check,
                  self.visible_combo, self.speed_spin, self.quality_combo, *self.speed_buttons,
                  self.preset_combo, self.preset_save_btn):
            w.setEnabled(not running)
        self.preset_delete_btn.setEnabled(not running and bool(self.preset_combo.currentData()))
        has_sel = bool(self.table.selectionModel().selectedRows())
        self.remove_btn.setEnabled(not running and has_sel)
        self.clear_btn.setEnabled(not running and self.model.rowCount() > 0)

    def _update_preview(self, base: str, out: str, pending: list[int]) -> None:
        if not base:
            self.preview.setText("Digite um nome para ver como os arquivos vão ficar.")
            return
        items = self.model.items
        if items and not pending:
            self.preview.setText("Todos os arquivos já foram processados.\nAdicione novos ou clique em Limpar.")
            return
        out_dir = Path(out) if out else Path("__sem_pasta__")
        srcs = [items[i].path for i in pending] or [Path("a.mp4"), Path("b.jpg"), Path("c.mp4")]
        planned = plan_output_paths(srcs, out_dir, base)
        lines = [p.name for p in planned[:4]]
        if len(planned) > 5:
            lines.append("…")
        if len(planned) > 4:
            lines.append(planned[-1].name)
        self.preview.setText("\n".join(lines))

    # ----------------------------------------------------------- processing
    @Slot()
    def start_processing(self) -> None:
        if self.running or not self.ffmpeg:
            return
        base = sanitize_base_name(self.name_edit.text())
        out_dir = Path(self.out_edit.text())
        rows = self._pending_rows()
        if not base or not rows or not self.out_edit.text():
            return
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, f"Não foi possível usar a pasta de saída:\n{exc}")
            return

        self._save_settings()
        items = self.model.items
        dsts = plan_output_paths([items[r].path for r in rows], out_dir, base)
        effect = self._effect_params()
        jobs = [Job(r, items[r].path, d, items[r].kind,
                    mirror_media=self.mirror_check.isChecked(),
                    audio_noise=self.noise_check.isChecked(),
                    speed=normalize_speed(self.speed_spin.value()),
                    quality=self.quality_combo.currentData() or DEFAULT_QUALITY,
                    effect=effect,
                    visible_level=self.visible_combo.currentData() or VISIBLE_DEFAULT)
                for r, d in zip(rows, dsts)]
        for job in jobs:
            self.model.set_status(job.index, PENDING, progress=0.0, error="")

        self._jobs = {j.index: j for j in jobs}
        self._total = len(jobs)
        self._done = 0
        self._current_pct = 0.0
        self._failures = []
        self._batch_out = out_dir
        self._start = time.monotonic()

        self._thread = QThread(self)
        self._worker = BatchWorker(jobs, self.ffmpeg, self.ffprobe)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.file_started.connect(self._on_file_started)
        self._worker.file_progress.connect(self._on_file_progress)
        self._worker.file_finished.connect(self._on_file_finished)
        self._worker.batch_finished.connect(self._on_batch_finished)
        self._worker.batch_finished.connect(self._thread.quit)
        self._thread.finished.connect(self._on_thread_finished)

        self.process_btn.hide()
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setText("Cancelar")
        self.cancel_btn.show()
        self.ready_hint.setText("Pode minimizar — você será notificado ao terminar.")
        self.overall_bar.setRange(0, self._total * 100)
        self.overall_bar.setValue(0)
        self._refresh_overall()
        self._update_state()
        self._thread.start()

    @Slot()
    def request_cancel(self) -> None:
        if not self._worker:
            return
        answer = QMessageBox.question(
            self, "Cancelar processamento",
            "Deseja cancelar?\n\nOs arquivos já concluídos ficam salvos; o arquivo atual é descartado.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer == QMessageBox.Yes and self._worker:
            self._worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText("Cancelando…")

    @Slot(int)
    def _on_file_started(self, row: int) -> None:
        self._current_pct = 0.0
        self.model.set_status(row, PROCESSING, progress=0.0)
        self.table.scrollTo(self.model.index(row, 0), QAbstractItemView.PositionAtCenter)
        job = self._jobs[row]
        text = f"{job.src.name}  →  {job.dst.name}"
        self.current_label.setText(self.current_label.fontMetrics().elidedText(
            text, Qt.ElideMiddle, max(200, self.current_label.width())))
        self.current_label.setToolTip(text)
        self.current_bar.setValue(0)
        self.current_pct.setText("0%")

    @Slot(int, float)
    def _on_file_progress(self, row: int, pct: float) -> None:
        self._current_pct = pct
        self.model.set_progress(row, pct)
        self.current_bar.setValue(int(pct * 10))
        self.current_pct.setText(f"{pct:.0f}%")
        self._refresh_overall()

    @Slot(int, bool, str)
    def _on_file_finished(self, row: int, ok: bool, error: str) -> None:
        job = self._jobs[row]
        cancelled = not ok and error == "Cancelado"
        if ok:
            self.model.set_status(row, DONE, progress=100.0, output=job.dst, error="")
        elif cancelled:
            self.model.set_status(row, CANCELLED, progress=0.0)
        else:
            self.model.set_status(row, ERROR, error=error)
            self._failures.append((job, error))
        if not cancelled:
            self._done += 1
        self._current_pct = 0.0
        self._refresh_overall()

    def _refresh_overall(self) -> None:
        units = self._done + self._current_pct / 100
        self.overall_bar.setValue(int(units * 100))
        self.overall_label.setText(f"Processando {min(self._done + 1, self._total)} de {self._total}")
        self.notifier.set_tooltip(f"{APP_SHORT_NAME} — {self._done}/{self._total} concluídos")
        elapsed = time.monotonic() - self._start
        if units >= 0.05 and elapsed > 2:
            self.eta_label.setText(format_eta(elapsed / units * (self._total - units)))
        else:
            self.eta_label.setText("Calculando tempo restante…")

    @Slot(int, int, bool)
    def _on_batch_finished(self, ok: int, failed: int, cancelled: bool) -> None:
        elapsed = time.monotonic() - self._start
        for row, job in self._jobs.items():
            if self.model.items[row].status == PENDING and cancelled:
                self.model.set_status(row, CANCELLED)

        log_path = self._write_log() if self._failures else None
        mins, secs = divmod(int(elapsed), 60)
        took = f"{mins} min {secs:02d} s" if mins else f"{secs} s"

        if cancelled:
            title = "Processamento cancelado"
            self.overall_label.setText(f"Cancelado — {ok} concluído(s), {failed} com erro")
        else:
            title = "Processamento concluído" if not failed else "Concluído com erros"
            errs = f", {failed} com erro" if failed else ""
            self.overall_label.setText(f"Concluído — {ok} arquivo(s) processado(s){errs} · {took}")
            self.overall_bar.setValue(self.overall_bar.maximum())
        self.eta_label.setText("")
        self.current_label.setText("Nenhum arquivo em processamento")
        self.current_label.setToolTip("")
        self.current_pct.setText("")
        self.current_bar.setValue(0)
        self.notifier.set_tooltip(APP_NAME)

        body = f"{ok} arquivo(s) processado(s)"
        if failed:
            body += f", {failed} com erro"
        body += f" em {took}."
        self.notifier.notify(f"{APP_SHORT_NAME} — {title}", body, error=bool(failed))
        self._pending_summary = (title, body, log_path)

    @Slot()
    def _on_thread_finished(self) -> None:
        if self._worker:
            self._worker.deleteLater()
        if self._thread:
            self._thread.deleteLater()
        self._worker = None
        self._thread = None
        self.cancel_btn.hide()
        self.process_btn.show()
        self._update_state()
        summary = self._pending_summary
        self._pending_summary = None
        if summary and not self._closing:
            self._show_summary(*summary)

    def _show_summary(self, title: str, body: str, log_path: Optional[Path]) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Warning if self._failures else QMessageBox.Information)
        text = body
        if self._failures:
            names = "\n".join(f"• {j.src.name}" for j, _ in self._failures[:8])
            more = f"\n… e mais {len(self._failures) - 8}" if len(self._failures) > 8 else ""
            text += f"\n\nArquivos com erro:\n{names}{more}"
            if log_path:
                text += f"\n\nDetalhes salvos em:\n{log_path.name}"
        box.setText(text)
        open_btn = box.addButton("Abrir pasta", QMessageBox.AcceptRole)
        box.addButton("Fechar", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn and self._batch_out:
            if hasattr(os, "startfile"):
                try:
                    os.startfile(str(self._batch_out))  # type: ignore[attr-defined]
                except OSError:
                    pass
            else:  # macOS/Linux: abre no Finder / gerenciador de arquivos
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._batch_out)))

    def _write_log(self) -> Optional[Path]:
        if not self._batch_out:
            return None
        path = self._batch_out / f"xremover-log-{datetime.now():%Y%m%d-%H%M%S}.txt"
        lines = [f"{APP_NAME} — arquivos com erro ({len(self._failures)})", ""]
        for job, err in self._failures:
            lines += [f"ARQUIVO: {job.src}", f"SAÍDA:   {job.dst.name}", "ERRO:", err, "-" * 60]
        try:
            path.write_text("\n".join(lines), encoding="utf-8")
            return path
        except OSError:
            return None

    # ---------------------------------------------------------------- close
    def closeEvent(self, e) -> None:
        if self.running:
            answer = QMessageBox.question(
                self, APP_NAME,
                "O processamento ainda está em andamento.\nDeseja cancelar e sair?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                e.ignore()
                return
            self._closing = True
            if self._worker:
                self._worker.cancel()
            if self._thread:
                self._thread.quit()
                self._thread.wait(15_000)
        self._save_settings()
        self.notifier.hide()
        e.accept()
