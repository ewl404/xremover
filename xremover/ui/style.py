"""Tema escuro do Xremover (QSS)."""

import re
import sys

BG = "#0b0d12"
SURFACE = "#12151d"
SURFACE_2 = "#181c27"
SURFACE_3 = "#202536"
BORDER = "#252a3a"
TEXT = "#e9ebf3"
MUTED = "#8b91a8"
ACCENT_A = "#7b3cff"
ACCENT_B = "#ff3d9a"
ACCENT_C = "#ff9a1f"
SUCCESS = "#2ee6a0"
ERROR = "#ff5c7a"
WARNING = "#ffb547"

STYLESHEET = f"""
* {{
    color: {TEXT};
    font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif;
    font-size: 10pt;
    outline: none;
}}
QMainWindow, #root {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #0d0f17, stop:0.55 {BG}, stop:1 #0a0f16);
}}
QToolTip {{
    background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER};
    padding: 6px 8px; border-radius: 6px;
}}

/* ---------- Header ---------- */
#appTitle {{ font-size: 20pt; font-weight: 700; letter-spacing: 0.5px; }}
#appBadge {{
    color: {ACCENT_B}; font-weight: 600; font-size: 9pt;
    background: rgba(255, 61, 154, 0.10);
    border: 1px solid rgba(255, 61, 154, 0.35);
    border-radius: 10px; padding: 2px 10px;
}}
#appSubtitle {{ color: {MUTED}; font-size: 10pt; }}
#chip {{
    border-radius: 12px; padding: 5px 12px; font-size: 9pt; font-weight: 600;
}}
#chip[state="ok"] {{
    color: {SUCCESS}; background: rgba(46, 230, 160, 0.10);
    border: 1px solid rgba(46, 230, 160, 0.35);
}}
#chip[state="error"] {{
    color: {ERROR}; background: rgba(255, 92, 122, 0.10);
    border: 1px solid rgba(255, 92, 122, 0.40);
}}

/* ---------- Cards ---------- */
#card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 16px;
}}
#cardTitle {{ font-size: 12pt; font-weight: 700; }}
#muted {{ color: {MUTED}; }}
#fieldLabel {{ color: {MUTED}; font-size: 9pt; font-weight: 600; letter-spacing: 0.6px; }}
#hint {{ color: {WARNING}; font-size: 9pt; }}
#preview {{
    color: {TEXT}; background: {SURFACE_2}; border: 1px dashed {BORDER};
    border-radius: 10px; padding: 10px 12px; font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 9pt;
}}
#statValue {{ font-size: 18pt; font-weight: 700; }}
#statLabel {{ color: {MUTED}; font-size: 8.5pt; }}
#statBox {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 12px;
}}

/* ---------- Inputs ---------- */
QLineEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 9px 12px; selection-background-color: {ACCENT_A};
}}
QLineEdit:hover {{ border-color: #343b52; }}
QLineEdit:focus {{ border-color: {ACCENT_A}; background: #1a1e2b; }}
QLineEdit:read-only {{ color: #c9cde0; }}
QLineEdit:disabled {{ color: {MUTED}; }}

/* ---------- Velocidade / modo ---------- */
QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 8px 12px; font-weight: 600;
}}
QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: #343b52; }}
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT_A}; }}
QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {MUTED}; }}
/* Campos compactos do efeito (faixas de opacidade, espaçamento, nós) */
QFrame#effectBox QSpinBox, QFrame#effectBox QDoubleSpinBox {{
    padding: 4px 8px; border-radius: 8px;
}}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px;
    selection-background-color: rgba(123, 60, 255, 0.35); padding: 4px;
}}
QPushButton#speedPreset {{ padding: 8px 4px; }}

/* ---------- Buttons ---------- */
QPushButton {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px;
    padding: 8px 14px; font-weight: 600;
}}
QPushButton:hover {{ background: {SURFACE_3}; border-color: #3a4260; }}
QPushButton:pressed {{ background: #262c40; }}
QPushButton:disabled {{ color: #5a6078; background: #141822; border-color: #1d2130; }}

QPushButton#primary {{
    border: none; border-radius: 12px; padding: 14px 18px;
    font-size: 12pt; font-weight: 700; color: white;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {ACCENT_A}, stop:0.55 {ACCENT_B}, stop:1 {ACCENT_C});
}}
QPushButton#primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9058ff, stop:0.55 #ff5aab, stop:1 #ffad45);
}}
QPushButton#primary:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6526e6, stop:0.55 #e62f86, stop:1 #e88710);
}}
QPushButton#primary:disabled {{ background: #1f2333; color: #5a6078; }}

QPushButton#danger {{
    border: 1px solid rgba(255, 92, 122, 0.55); border-radius: 12px; padding: 14px 18px;
    font-size: 12pt; font-weight: 700; color: {ERROR};
    background: rgba(255, 92, 122, 0.08);
}}
QPushButton#danger:hover {{ background: rgba(255, 92, 122, 0.16); }}

QPushButton#ghost {{ background: transparent; border: 1px solid transparent; color: {MUTED}; }}
QPushButton#ghost:hover {{ color: {TEXT}; background: {SURFACE_2}; border-color: {BORDER}; }}
QPushButton#ghost:disabled {{ color: #444a5e; background: transparent; border-color: transparent; }}

/* ---------- Table ---------- */
QTableView {{
    background: transparent; border: none;
    gridline-color: transparent;
    selection-background-color: rgba(123, 60, 255, 0.22);
    selection-color: {TEXT};
    alternate-background-color: rgba(255, 255, 255, 0.015);
}}
QTableView::item {{ padding: 0 8px; border-bottom: 1px solid #1a1e2a; }}
QTableView::item:selected {{ background: rgba(123, 60, 255, 0.22); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: transparent; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER};
    padding: 8px; font-size: 8.5pt; font-weight: 700;
}}
QTableCornerButton::section {{ background: transparent; border: none; }}

/* ---------- Scrollbars ---------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{ background: #2a3044; border-radius: 3px; min-height: 40px; }}
QScrollBar::handle:vertical:hover {{ background: #3a4260; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px 4px; }}
QScrollBar::handle:horizontal {{ background: #2a3044; border-radius: 3px; min-width: 40px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---------- Progress ---------- */
QProgressBar {{
    background: {SURFACE_2}; border: none; border-radius: 5px;
    height: 10px; text-align: center; color: transparent;
}}
QProgressBar::chunk {{
    border-radius: 5px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {ACCENT_A}, stop:0.55 {ACCENT_B}, stop:1 {ACCENT_C});
}}
QProgressBar#thin {{ height: 6px; border-radius: 3px; }}
QProgressBar#thin::chunk {{ border-radius: 3px; background: {ACCENT_B}; }}

/* ---------- Drop zone ---------- */
#dropZone {{
    border: 2px dashed #2b3147; border-radius: 14px; background: rgba(255, 255, 255, 0.012);
}}
#dropZone[active="true"] {{
    border-color: {ACCENT_B}; background: rgba(255, 61, 154, 0.06);
}}
#dropTitle {{ font-size: 13pt; font-weight: 700; }}

QMessageBox {{ background: {SURFACE}; }}
QMessageBox QLabel {{ min-width: 320px; }}
QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; padding: 6px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {SURFACE_3}; }}
"""

_PT = re.compile(r"(\d+(?:\.\d+)?)pt\b")


def for_platform(qss: str, platform: str = sys.platform) -> str:
    """Adapta o QSS ao macOS; no Windows devolve o texto sem alteração.

    No macOS o Qt usa 72 dpi (1pt = 1px) e no Windows 96 dpi (1pt ≈ 1,33px):
    converter pt→px mantém o mesmo tamanho visual. As fontes do Windows dão lugar
    à fonte do sistema (San Francisco) e ao Menlo.
    """
    if platform != "darwin":
        return qss
    qss = qss.replace('font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif;', "")
    qss = qss.replace('"Cascadia Mono", "Consolas", monospace', '"Menlo", monospace')
    return _PT.sub(lambda m: f"{round(float(m.group(1)) * 4 / 3)}px", qss)
