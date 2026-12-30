"""Shared Qt styling and resolution-independent studio controls."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QComboBox, QLabel, QSizePolicy, QToolButton


ACCENT = "#9ed5c6"


def apply_theme(window):
    palette = window.palette()
    role = QPalette.ColorRole
    for key, color in {
        role.Window: "#202326", role.WindowText: "#e3e7ea", role.Base: "#181b1e",
        role.Text: "#e3e7ea", role.Button: "#2d3135", role.ButtonText: "#e3e7ea",
        role.Highlight: "#34574f", role.HighlightedText: "#e9fff9",
        role.PlaceholderText: "#92999f", role.AlternateBase: "#23272b",
        role.ToolTipBase: "#313639", role.ToolTipText: "#eff5f6",
    }.items():
        palette.setColor(key, QColor(color))
    window.setPalette(palette)
    window.setStyleSheet(STYLE)
    window.setWindowIcon(icon("aperture", ACCENT, 32))


def label(text, role="caption"):
    widget = QLabel(text)
    widget.setProperty("role", role)
    return widget


def icon(name: str, color: str = "#c9d0d5", size: int = 18) -> QIcon:
    # Paint vectors at 3x so the button and its icon scale together on mixed-DPI desktops.
    pixmap = QPixmap(size * 3, size * 3)
    pixmap.setDevicePixelRatio(3)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 24, size / 24)
    p.setPen(QPen(QColor(color), 1.8, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "aperture":
        p.translate(12, 12)
        p.drawEllipse(QPointF(), 10, 10)
        for _ in range(6):
            p.drawLine(QPointF(-2, -9.8), QPointF(4, 0))
            p.rotate(60)
    elif name == "photo":
        p.drawRoundedRect(2, 3, 20, 18, 3, 3)
        p.drawEllipse(QPointF(8, 9), 1.5, 1.5)
        p.drawPolyline([QPointF(3, 18), QPointF(8, 14), QPointF(11, 16),
                        QPointF(16, 10), QPointF(22, 16)])
    elif name == "folder":
        p.drawPolygon([QPointF(x, y) for x, y in
                       ((2, 5), (9, 5), (11, 7), (22, 7), (22, 20), (2, 20))])
    elif name == "grid":
        for x in (3, 14):
            for y in (3, 14):
                p.drawRoundedRect(x, y, 7, 7, 1.4, 1.4)
    elif name == "plus":
        p.drawLine(5, 12, 19, 12)
        p.drawLine(12, 5, 12, 19)
    elif name == "export":
        p.drawLine(12, 3, 12, 15)
        p.drawPolyline([QPointF(7, 10), QPointF(12, 15), QPointF(17, 10)])
        p.drawPolyline([QPointF(3, 15), QPointF(3, 21), QPointF(21, 21), QPointF(21, 15)])
    elif name == "text":
        p.drawPolyline([QPointF(4, 8), QPointF(4, 5), QPointF(20, 5), QPointF(20, 8)])
        p.drawLine(12, 5, 12, 20)
        p.drawLine(8, 20, 16, 20)
    elif name == "sliders":
        for y, x in ((6, 8), (12, 16), (18, 10)):
            p.drawLine(3, y, x - 2, y)
            p.drawLine(x + 2, y, 21, y)
            p.drawEllipse(QPointF(x, y), 2, 2)
    elif name == "swatch":
        p.setBrush(QColor(color))
        p.setPen(QPen(QColor("#7c858c"), 1))
        p.drawRoundedRect(2, 2, 20, 20, 4, 4)
    p.end()
    return QIcon(pixmap)


class StudioCombo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        # A native Windows arrow can disappear against a dark QSS drop-down.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(self.width() - 14, self.height() / 2)
        p.setPen(QPen(QColor("#bac4ca"), 1.5, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(-4, -2), QPointF(0, 2), QPointF(4, -2)])
        p.end()


class PathLabel(QLabel):
    """Keep the end of a long file or folder name visible in narrow panes."""
    def __init__(self, text="", role="caption"):
        super().__init__(text)
        self.setProperty("role", role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event):
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, self.width())
        p = QPainter(self)
        p.setPen(self.palette().windowText().color())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        p.end()


class AnchorButton(QToolButton):
    """Each dot is a separate accessible button with a visible selection ring."""
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        center = QRectF(self.rect()).center()
        if self.isChecked() or self.underMouse() or self.hasFocus():
            p.setBrush(QColor("#38554f" if self.isChecked() else "#373e43"))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        if self.isChecked():
            p.setPen(QPen(QColor(ACCENT), 1.5))
            p.drawEllipse(center, 7, 7)
            p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT if self.isChecked() else "#889199"))
        p.drawEllipse(center, 3, 3)
        p.end()


def draw_drop_target(view):
    p = QPainter(view)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(view.rect())
    edge = QColor("#55766e" if view.underMouse() else "#3a4146")
    pen = QPen(edge, 1)
    pen.setDashPattern([6, 6])
    p.setPen(pen)
    p.drawRoundedRect(r.adjusted(12, 12, -12, -12), 12, 12)
    p.translate(r.center())
    # Stacked photographic frames drawn directly on the canvas, without raster assets.
    p.setBrush(QColor("#202a29"))
    p.setPen(QPen(QColor("#587a71"), 2))
    p.save()
    p.translate(-8, -45)
    p.rotate(-11)
    p.drawRoundedRect(-32, -24, 64, 48, 7, 7)
    p.restore()
    p.setPen(QPen(QColor(ACCENT), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(QColor("#21332f"))
    p.drawRoundedRect(-28, -64, 64, 49, 7, 7)
    p.drawEllipse(-16, -53, 7, 7)
    p.drawPolyline([QPointF(x, y) for x, y in
                    ((-27, -26), (-14, -38), (-4, -31), (13, -48), (35, -27))])
    p.setPen(QPen(QColor("#151719"), 3))
    p.setBrush(QColor(ACCENT))
    p.drawEllipse(QPointF(33, -18), 13, 13)
    p.setPen(QPen(QColor("#19332e"), 2))
    p.drawLine(28, -18, 38, -18)
    p.drawLine(33, -23, 33, -13)
    font = view.font()
    font.setPixelSize(18)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor("#e0e6e7"))
    p.drawText(QRectF(-150, 10, 300, 30), Qt.AlignmentFlag.AlignCenter, "拖放照片到这里")
    font.setBold(False)
    font.setPixelSize(13)
    p.setFont(font)
    p.setPen(QColor("#a1aaaf"))
    p.drawText(QRectF(-150, 44, 300, 25), Qt.AlignmentFlag.AlignCenter,
               "点击选择照片   ·   JPG / PNG")
    p.end()


STYLE = """
QWidget { color: #e0e5e8; font-family: "Microsoft YaHei UI", "Segoe UI"; font-size: 13px; }
QMainWindow, QWidget#workspace, QLabel#canvas { background: #151719; }
QMessageBox { background-color: #222528; }
QMessageBox QLabel { color: #edf2f3; background: transparent; }
QMessageBox QPushButton { min-width: 64px; }
QWidget#toolbar, QWidget#inspector, QWidget#queue, QWidget#batchFooter { background: #222528; }
QWidget#toolbar { border-bottom: 1px solid #32373b; }
QWidget#inspector { border-left: 1px solid #35393d; }
QWidget#queue { border-right: 1px solid #32373b; }
QWidget#batchFooter { border-top: 1px solid #35393d; }
QWidget#rule { background: #393e42; }
QLabel[role="title"] { font-size: 15px; font-weight: 600; color: #f1f4f5; }
QLabel[role="caption"] { color: #aeb7be; }
QLabel[role="subtle"] { color: #9ca6ad; font-size: 12px; }
QLabel[role="value"] { color: #b0dfd4; font-weight: 600; }
QLabel[role="warn"] { color: #f5bd86; font-size: 12px; }
QLabel[role="badge"] { color: #b7e6db; background: #2a403c; padding: 4px 8px; border-radius: 4px; font-size: 12px; }
QPushButton { background: #303438; border: 1px solid #43494f; border-radius: 6px; padding: 6px 11px; min-height: 19px; }
QPushButton:hover { background: #3a4044; border-color: #5c666d; }
QPushButton:pressed { background: #263d38; }
QPushButton:focus { border-color: #83bcad; }
QPushButton:disabled { color: #858d94; background: #282c2f; border-color: #363b40; }
QPushButton[primary="true"] { background: #9ed5c6; color: #132722; border: none; font-size: 14px; font-weight: 600; padding: 11px; border-radius: 7px; }
QPushButton[primary="true"]:hover { background: #b5e7d9; }
QPushButton[primary="true"]:pressed { background: #83bdae; }
QPushButton[primary="true"]:disabled { color: #aac1ba; background: #38544e; }
QPushButton[quiet="true"] { background: transparent; border-color: transparent; color: #bbc6cc; padding: 4px; }
QPushButton[quiet="true"]:hover { color: #b6e9dc; background: #30393b; }
QWidget#segments, QWidget#anchor { background: #171a1c; border: 1px solid #363c40; border-radius: 8px; }
QPushButton[segment="true"] { color: #aeb7be; background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 5px; }
QPushButton[segment="true"]:hover { background: #272e31; }
QPushButton[segment="true"]:checked { background: #304b45; color: #c4eee3; border-color: #41665e; font-weight: 600; }
QTabBar::tab { padding: 8px 14px; margin-right: 4px; color: #b0b8bf; border-radius: 6px; }
QTabBar::tab:hover { color: #eff4f4; background: #2c3134; }
QTabBar::tab:selected { color: #b5e6da; background: #304740; font-weight: 600; }
QComboBox, QLineEdit, QAbstractSpinBox { min-height: 20px; padding: 6px 9px; background: #181b1e; border: 1px solid #3a4146; border-radius: 6px; selection-background-color: #3e6c61; }
QComboBox { padding-right: 21px; }
QComboBox[paired="true"], QPushButton[paired="true"] { min-height: 22px; max-height: 22px; }
QComboBox::drop-down { border: none; width: 23px; }
QComboBox::down-arrow { image: none; width: 0; height: 0; }
QComboBox QLineEdit, QAbstractSpinBox QLineEdit { border: none; border-radius: 0px; padding: 0px; background: transparent; }
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover { border-color: #535e64; }
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus { border-color: #85baad; }
QAbstractSpinBox:disabled, QCheckBox:disabled { color: #868e94; }
QAbstractItemView { background: #222629; color: #e1e7e9; border: 1px solid #43494d; outline: 0; selection-background-color: #35554f; selection-color: #dcfff6; }
QListView::item { padding: 6px 9px; min-height: 20px; }
QTableWidget { background: #1d2023; border: none; font-size: 12px; }
QTableWidget::item { padding: 2px 4px; }
QTableWidget::item:selected { background: #304e48; color: #d0f2e9; }
QHeaderView::section { background: #292d31; color: #b0bac1; padding: 7px 4px; border: none; font-size: 12px; }
QCheckBox { spacing: 8px; }
QSlider::groove:horizontal { background: #454c51; height: 4px; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #8ac5b5; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; border-radius: 7px; background: #b4dfd4; }
QSlider::handle:horizontal:hover { background: #dbf8f1; }
QSlider:horizontal { min-height: 20px; }
QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: #4a5156; min-height: 26px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QSplitter::handle { background: #292d31; }
QProgressBar { border: none; background: #434a4e; height: 5px; border-radius: 2px; }
QProgressBar::chunk { background: #92cdbc; border-radius: 2px; }
QToolTip { background: #33383d; color: #e8edef; border: 1px solid #4e555b; padding: 5px; }
"""
