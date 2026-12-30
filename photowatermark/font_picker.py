"""Searchable Windows families and the exact faces Pillow can load."""

from PySide6.QtCore import QSignalBlocker, QSize, QThread, Qt, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QGridLayout, QListView, QPushButton, QSizePolicy,
    QStyledItemDelegate, QWidget,
)

from .fonts import FontFace, default_face, font_error, installed_faces
from .theme import StudioCombo, label


class _FamilyDelegate(QStyledItemDelegate):
    """Keep the name readable even for symbol fonts, with a sample at the right."""
    def sizeHint(self, option, index):
        return QSize(268, 34)

    def paint(self, painter, option, index):
        self.initStyleOption(option, index)
        painter.save()
        selected = bool(option.state & option.state.State_Selected)
        painter.fillRect(option.rect, option.palette.highlight() if selected else option.palette.base())
        painter.setPen(option.palette.highlightedText().color() if selected else option.palette.text().color())
        rect = option.rect.adjusted(10, 0, -9, 0)
        painter.setFont(option.widget.font())
        name = painter.fontMetrics().elidedText(index.data(), Qt.TextElideMode.ElideRight, rect.width() - 58)
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        sample = index.data(Qt.ItemDataRole.FontRole)
        if sample:
            sample.setPixelSize(17)
            painter.setFont(sample)
            painter.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "Aa")
        painter.restore()


class _CatalogWorker(QThread):
    def run(self):
        self.error = ""
        self.faces = ()
        try:
            self.faces = installed_faces()
        except (OSError, ValueError, RuntimeError) as exc:
            self.error = f"无法读取字体列表。{exc}"


class FontPicker(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.family = StudioCombo()
        self.family.setView(QListView())
        self.family.view().setMinimumWidth(278)
        self.family.setItemDelegate(_FamilyDelegate(self.family))
        self.family.setEditable(True)
        self.family.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.family.lineEdit().setPlaceholderText("搜索字体")
        self.family.setToolTip("输入中文或英文字体名称搜索")
        self.style_combo = StudioCombo()
        for box in (self.family, self.style_combo):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            box.setMaxVisibleItems(12)
        self.family.setAccessibleName("字体")
        self.style_combo.setAccessibleName("字形")
        self.retry = QPushButton("恢复默认字体")
        self.retry.setProperty("quiet", True)
        self.retry.hide()
        self.retry.clicked.connect(self.reset_face)
        self.warning = label("", "warn")
        self.warning.setWordWrap(True)
        self.warning.setTextFormat(Qt.TextFormat.PlainText)
        self.warning.hide()
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(6)
        layout.addWidget(label("字体"), 0, 0)
        layout.addWidget(label("字形"), 0, 1)
        layout.addWidget(self.family, 1, 0)
        layout.addWidget(self.style_combo, 1, 1)
        layout.addWidget(self.warning, 2, 0, 1, 2)
        layout.addWidget(self.retry, 3, 0, 1, 2)
        layout.setColumnStretch(0, 5)
        layout.setColumnStretch(1, 3)
        self.face = default_face()
        self._catalog_error = ""
        self._catalog_ready = False
        self._pending_face: tuple[str, str] | None = None
        self._restore_warning = ""
        self._populate((self.face,))
        self.family.currentIndexChanged.connect(self._family_changed)
        self.family.lineEdit().textEdited.connect(self.changed)
        self.family.lineEdit().editingFinished.connect(self._commit_search)
        self.style_combo.currentIndexChanged.connect(self._style_changed)
        self._worker = _CatalogWorker(self)
        self._worker.finished.connect(self._ready)
        self._worker.start()

    def shutdown(self):
        self._worker.wait()

    def _ready(self):
        self._catalog_error = self._worker.error
        if self._worker.faces:
            self._populate(self._worker.faces)
        elif not self._catalog_error:
            self._catalog_error = "未读取到已安装的字体，请检查系统字体。"
        self._catalog_ready = True
        if self._pending_face:
            self.restore_face(*self._pending_face)
        else:
            self.changed.emit()

    def _populate(self, faces):
        previous = self.face
        typed = self.family.currentText()
        self._families: dict[str, list[FontFace]] = {}
        self._aliases = {}
        for face in (*faces, previous):
            styles = self._families.setdefault(face.family, [])
            if face not in styles:
                styles.append(face)
            for name in (*face.aliases, face.family):
                self._aliases.setdefault(name.casefold(), face.family)
        with QSignalBlocker(self.family):
            self.family.clear()
            names = set(QFontDatabase.families())
            search = []
            for family, styles in sorted(self._families.items(), key=lambda pair: pair[0].casefold()):
                self.family.addItem(family)
                aliases = (family, *(alias for face in styles for alias in face.aliases))
                search.extend(aliases)
                display = next((name for name in aliases if name in names), family)
                self.family.setItemData(self.family.count() - 1, QFont(display), Qt.ItemDataRole.FontRole)
            # Search localised and English names without adding duplicate families to the list.
            self.completer = QCompleter(list(dict.fromkeys(search)), self.family)
            self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
            self.family.setCompleter(self.completer)
            self.completer.popup().setPalette(self.palette())
            self.completer.popup().setStyleSheet(
                "QListView { background: #202426; color: #edf2f3; border: 1px solid #485056; "
                "selection-background-color: #35554f; selection-color: #dcfff6; }"
                "QListView::item { padding: 5px 8px; }"
            )
            self.completer.activated.connect(self._commit_search)
            self.family.setCurrentText(previous.family)
            self.family.setCurrentIndex(self.family.findText(previous.family))
            self._set_styles(previous.family, previous)
            if typed and typed != previous.family:
                self.family.setEditText(typed)

    def _set_styles(self, family, preferred=None):
        styles = self._families[family]
        preferred = preferred or next(
            (face for face in styles if face.style.casefold() in ("regular", "normal", "常规", "book")),
            styles[0],
        )
        with QSignalBlocker(self.style_combo):
            self.style_combo.clear()
            for face in styles:
                self.style_combo.addItem(face.style, face)
            self.style_combo.setCurrentIndex(styles.index(preferred))
        self.face = preferred
        self.style_combo.setToolTip(preferred.style)

    def _family_changed(self, index):
        if index >= 0:
            self._restore_warning = ""
            self._set_styles(self.family.itemText(index))
            self.changed.emit()

    def _style_changed(self, index):
        if index >= 0:
            self._restore_warning = ""
            self.face = self.style_combo.itemData(index)
            self.style_combo.setToolTip(self.face.style)
            self.changed.emit()

    def _commit_search(self, text=None):
        name = self._aliases.get((text or self.family.currentText()).strip().casefold())
        if name:
            self.family.setCurrentIndex(self.family.findText(name))
            self.family.setEditText(name)
        self.changed.emit()

    def reset_face(self):
        self.restore_face("", "")

    def saved_selection(self) -> tuple[str, str]:
        """Keep the requested style even if the window closes before the scan finishes."""
        return self._pending_face or (self.face.family, self.face.style)

    def restore_face(self, family: str, style: str) -> None:
        """Restore an exact family and style, never a partially typed search."""
        face = default_face()
        self._pending_face = None
        self._restore_warning = ""
        if not isinstance(family, str) or not isinstance(style, str):
            self._restore_warning = f"上次的字体设置无效，已恢复默认字体“{face.family}”。"
        elif (family or style) and (family, style) != (face.family, face.style):
            if not self._catalog_ready:
                self._pending_face = (family, style)
            else:
                name = self._aliases.get(family.strip().casefold())
                styles = self._families.get(name, ())
                target = style.strip().casefold()
                saved = next((f for f in styles if f.style.casefold() == target), None)
                # Test the font file separately. Missing text glyphs still require
                # an explicit change of font or text before export.
                if saved is None or font_error(saved, ""):
                    self._restore_warning = (
                        f"上次的字体“{family} {style}”不可用，已恢复默认字体“{face.family}”。"
                    )
                else:
                    face = saved

        self.family.setEnabled(self._pending_face is None)
        self.style_combo.setEnabled(self._pending_face is None)
        if self._pending_face is None:
            with QSignalBlocker(self.family):
                self.family.setCurrentIndex(self.family.findText(face.family))
                self.family.setEditText(face.family)
                self._set_styles(face.family, face)
        self.validate("")
        self.changed.emit()

    def validate(self, text):
        if self._pending_face:
            error = "正在恢复上次使用的字体，请稍候。"
        elif self.family.currentText().strip() != self.face.family:
            error = "请从搜索结果中选择字体。"
        else:
            error = font_error(self.face, text)
        message = error or self._restore_warning or self._catalog_error
        self.warning.setText(message or "")
        self.warning.setVisible(bool(message))
        self.retry.setVisible(bool(error))
        return error
