"""Visual style. Quiet, utilitarian – closer to an ops tool than to a landing page."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPen, QPixmap

INK = "#1c1f23"
PAPER = "#f2f1ed"
SURFACE = "#ffffff"
LINE = "#d9d6cd"
MUTED = "#6a6e72"
SIDEBAR = "#1f2328"
SIDEBAR_TEXT = "#b9bec4"
ACCENT = "#2d5a87"
ACCENT_DARK = "#234a70"
OK = "#3a7550"
WARN = "#a86a12"
BAD = "#a3392d"

MONO = "Cascadia Mono, Consolas, monospace"

QSS = f"""
* {{ font-family: 'Segoe UI'; font-size: 10pt; color: {INK}; }}
QMainWindow, QDialog, #content {{ background: {PAPER}; }}

#sidebar {{ background: {SIDEBAR}; }}
#brand {{ color: #ffffff; font-size: 11pt; font-weight: 600; padding: 0 0 2px 0; }}
#brandSub {{ color: #7d848b; font-size: 8.5pt; }}
#navButton {{
    color: {SIDEBAR_TEXT}; background: transparent; border: none; text-align: left;
    padding: 9px 18px; border-left: 3px solid transparent; font-size: 10pt;
}}
#navButton:hover {{ color: #ffffff; background: #262b31; }}
#navButton:checked {{ color: #ffffff; background: #2a3037; border-left: 3px solid #6f9cc9; }}
#sideLabel {{ color: #7d848b; font-size: 8pt; letter-spacing: 1px; }}
#sidePath {{ color: {SIDEBAR_TEXT}; font-family: {MONO}; font-size: 8.5pt; }}
#sideLink {{ color: #8fb4da; background: transparent; border: none; text-align: left; padding: 0; }}
#sideLink:hover {{ color: #ffffff; text-decoration: underline; }}

#pageTitle {{ font-size: 15pt; font-weight: 600; }}
#pageSub {{ color: {MUTED}; }}
#sectionTitle {{ font-size: 10.5pt; font-weight: 600; }}
#muted {{ color: {MUTED}; }}

#panel {{ background: {SURFACE}; border: 1px solid {LINE}; }}
#panelCaption {{ color: {MUTED}; font-size: 8pt; letter-spacing: 1px; }}
#bigValue {{ font-family: {MONO}; font-size: 22pt; font-weight: 600; }}
#monoSmall {{ font-family: {MONO}; font-size: 8.5pt; color: {MUTED}; }}

QPushButton {{
    background: {SURFACE}; border: 1px solid #c4c0b5; padding: 6px 14px; min-height: 18px;
}}
QPushButton:hover {{ border-color: #8f8a7d; }}
QPushButton:pressed {{ background: #ebe9e3; }}
QPushButton:disabled {{ color: #a5a39c; border-color: #dedbd3; }}
QPushButton#primary {{ background: {ACCENT}; border: 1px solid {ACCENT_DARK}; color: #ffffff; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_DARK}; }}
QPushButton#primary:disabled {{ background: #9fb1c3; border-color: #9fb1c3; color: #eef2f6; }}

QProgressBar {{ background: #e4e1d9; border: none; height: 4px; max-height: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; }}

QTreeWidget, QTableWidget, QPlainTextEdit, QListWidget {{
    background: {SURFACE}; border: 1px solid {LINE}; alternate-background-color: #faf9f6;
    selection-background-color: #dde6ef; selection-color: {INK};
}}
QHeaderView::section {{
    background: #ecebe6; border: none; border-bottom: 1px solid {LINE}; border-right: 1px solid {LINE};
    padding: 5px 8px; color: {MUTED}; font-size: 8.5pt;
}}
QTreeWidget::item, QTableWidget::item {{ padding: 3px 2px; }}
QPlainTextEdit {{ font-family: {MONO}; font-size: 9pt; }}
QComboBox {{ background: {SURFACE}; border: 1px solid #c4c0b5; padding: 2px 6px; combobox-popup: 0; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox::down-arrow {{ image: url(@ARROW@); width: 9px; height: 6px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE}; border: 1px solid #b9b5aa; outline: 0; padding: 2px;
    selection-background-color: #dde6ef; selection-color: {INK};
}}
QComboBox QAbstractItemView::item {{ min-height: 22px; padding: 0 6px; }}
QTreeWidget QComboBox {{ background: transparent; border: 1px solid transparent; padding: 0 6px; }}
QTreeWidget QComboBox:hover {{ background: {SURFACE}; border: 1px solid #c4c0b5; }}
QCheckBox::indicator, QTreeView::indicator {{ width: 13px; height: 13px; border: 1px solid #a9a597; background: {SURFACE}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT_DARK}; image: url(@CHECK@); }}
QTreeView::indicator:indeterminate {{ background: #b9c9d9; border-color: {ACCENT_DARK}; }}
QCheckBox::indicator:disabled {{ background: #eeece6; border-color: #d6d3ca; }}
QToolTip {{ background: {INK}; color: #ffffff; border: none; padding: 4px 6px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: #cdc9bf; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


def palette() -> QPalette:
    """Our own light palette: with Windows in dark mode, parts that the stylesheet does not cover
    (message boxes, tree arrows) would come out dark on dark."""
    p = QPalette()
    for role, color in ((QPalette.Window, PAPER), (QPalette.WindowText, INK), (QPalette.Base, SURFACE),
                        (QPalette.AlternateBase, "#faf9f6"), (QPalette.Text, INK), (QPalette.Button, SURFACE),
                        (QPalette.ButtonText, INK), (QPalette.Highlight, "#dde6ef"), (QPalette.HighlightedText, INK),
                        (QPalette.ToolTipBase, INK), (QPalette.ToolTipText, "#ffffff"), (QPalette.Link, ACCENT),
                        (QPalette.PlaceholderText, MUTED)):
        p.setColor(role, QColor(color))
    return p


def qss() -> str:
    """Stylesheet with a generated check-mark image (Qt can't take inline SVG here)."""
    from ..paths import app_data

    def draw(name, w, h, color, points, width):
        path = app_data() / name
        if not path.exists():
            pm = QPixmap(w, h)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            pen = QPen(QColor(color))
            pen.setWidthF(width)
            p.setPen(pen)
            p.drawPolyline([QPointF(x, y) for x, y in points])
            p.end()
            pm.save(str(path))
        return path.as_posix()

    check = draw("check.png", 26, 26, "#ffffff", [(6, 13.5), (11, 18.5), (20, 8)], 3.4)
    arrow = draw("arrow.png", 18, 12, MUTED, [(3, 3), (9, 9), (15, 3)], 2.2)
    return QSS.replace("@CHECK@", check).replace("@ARROW@", arrow)


def mono(size: float = 9.0, bold: bool = False) -> QFont:
    f = QFont("Cascadia Mono")
    f.setStyleHint(QFont.Monospace)
    f.setPointSizeF(size)
    f.setBold(bold)
    return f


def app_icon() -> QIcon:
    """Range rings + a sweep line – drawn, so no binary assets are needed."""
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(s, s)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(SIDEBAR))
        p.drawRoundedRect(QRectF(0, 0, s, s), s * 0.18, s * 0.18)
        c = s / 2
        pen = QPen(QColor("#6f9cc9"))
        pen.setWidthF(max(1.0, s / 22))
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for r in (0.36, 0.22):
            p.drawEllipse(QRectF(c - s * r, c - s * r, 2 * s * r, 2 * s * r))
        pen.setColor(QColor("#ffffff"))
        p.setPen(pen)
        p.drawLine(int(c), int(c), int(c + s * 0.30), int(c - s * 0.24))
        p.setBrush(QColor("#e0a33a"))
        p.setPen(Qt.NoPen)
        d = max(2.0, s / 10)
        p.drawEllipse(QRectF(c - s * 0.2 - d / 2, c + s * 0.12 - d / 2, d, d))
        p.end()
        icon.addPixmap(pm)
    return icon
