"""PhotoWatermark desktop interface."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys

from PIL import Image
from PySide6.QtCore import QElapsedTimer, QRectF, QSignalBlocker, QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QButtonGroup,
    QAbstractItemView,
    QColorDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .batch import BatchItem, BatchProgress, inspect_image, process_batch
from .preferences import PreferencesStore
from .settings_values import normalized_settings, valid_suffix
from .photo_io import PhotoSource
from .preview import LARGE_LOGO_PIXELS, PreviewLayers, Texture, preview_snapshot
from .font_picker import FontPicker
from .theme import ACCENT, AnchorButton, PathLabel, StudioCombo, apply_theme, draw_drop_target, icon, label
from .workers import PreviewWorker, SingleExportWorker, WatermarkRestoreWorker
from .watermark import (
    WatermarkSettings,
    decode_watermark,
    watermark_validation_error,
)


IMAGE_FILTER = "Images (*.jpg *.jpeg *.png)"
SAVE_DELAY_MS = 500
POSITION_BUTTONS = (
    ("top-left", "左上"), ("top-center", "上中"), ("top-right", "右上"),
    ("middle-left", "左中"), ("center", "居中"), ("middle-right", "右中"),
    ("bottom-left", "左下"), ("bottom-center", "下中"), ("bottom-right", "右下"),
)


def _field(title, control):
    layout = QVBoxLayout()
    layout.setSpacing(6)
    control.setAccessibleName(title)
    layout.addWidget(label(title))
    layout.addWidget(control)
    return layout


def _fields(first_title, first, second_title, second):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    # Native spin boxes reserve the widest possible number, including the suffix.
    for control in (first, second):
        control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        control.setProperty("paired", True)
        control.setFixedHeight(36)
    layout.addLayout(_field(first_title, first), 1)
    layout.addLayout(_field(second_title, second), 1)
    return layout


def _rule():
    line = QWidget()
    line.setObjectName("rule")
    line.setFixedHeight(1)
    return line


def _existing_path(value: str, *, directory: bool = False) -> Path | None:
    if not value:
        return None
    path = Path(value)
    try:
        if path.is_absolute() and (path.is_dir() if directory else path.is_file()):
            return path
    except (OSError, ValueError):
        # Removable drives and previously accessible network paths may disappear.
        return None
    return None


class PhotoWatermarkWindow(QMainWindow):
    def __init__(self, *, preferences: PreferencesStore | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PhotoWatermark")
        screen = self.screen().availableGeometry()
        self.resize(min(1320, screen.width() - 40), min(840, screen.height() - 72))
        apply_theme(self)

        self._preferences = preferences if preferences is not None else PreferencesStore()
        self._restoring = True
        self._closing = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._last_edit = QElapsedTimer()
        self._save_timer.timeout.connect(self._save_when_idle)
        self._import_folder: Path | None = None
        self._batch_output_folder: Path | None = None
        self._watermark_path: Path | None = None
        self._logo_loader: WatermarkRestoreWorker | None = None
        self._recent_paths: list[Path] = []

        self._photo: PhotoSource | None = None
        self._batch_preview: PhotoSource | None = None
        self._preview_loader: PreviewWorker | None = None
        self._single_loader: PreviewWorker | None = None
        self._pending_single: Path | None = None
        self._single_export: SingleExportWorker | None = None
        self._preview: QPixmap | None = None
        self._single_base: QPixmap | None = None
        self._batch_base: QPixmap | None = None
        self._layers = PreviewLayers()
        self._texture: Texture | None = None
        self._logo_samples = ()
        self._checked_logo = None
        self._logo_error = None
        self._font_dirty = True
        self._font_error = None
        self._overlay_bounds: tuple[int, int, int, int] | None = None
        self._mode_opacity = {"text": 100, "image": 70}
        self._position = "bottom-right"
        self._color = "#ffffff"
        self._mode = "text"
        self._watermark_image = None
        self._watermark_center: tuple[float, float] | None = None
        self._batch_items: dict[str, BatchItem] = {}
        self._batch_status_items: dict[str, QTableWidgetItem] = {}
        self._batch_worker: BatchWorker | None = None

        self.image_view = ImagePreview()
        self.image_view.setObjectName("canvas")
        self.image_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_view.setMinimumSize(192, 180)
        self.image_view.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.image_view.import_requested.connect(self._import_from_canvas)
        self.image_view.setAcceptDrops(True)
        self.image_view.drag_position_changed.connect(self._watermark_dragged)
        self.image_view.resize_started.connect(self._watermark_resize_started)
        self.image_view.resize_changed.connect(self._watermark_resized)
        self.image_view.files_dropped.connect(self._handle_dropped_paths)
        self.preview_status = label("", "warn")
        self.preview_status.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_status.setWordWrap(True)

        self.open_button = QPushButton(icon("plus"), "导入照片")
        self.open_button.clicked.connect(self.choose_image)
        self.save_button = QPushButton("导出照片")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.choose_save_path)

        self.text_input = QLineEdit("© 署名")
        self.text_input.setAccessibleName("水印文字")
        self.text_input.setPlaceholderText("输入水印文字")
        self.text_input.setClearButtonEnabled(True)
        self.text_input.textChanged.connect(self._font_changed)
        self.font_picker = FontPicker()
        self.font_picker.changed.connect(self._font_changed)
        self.color_button = QPushButton()
        self.color_button.setAccessibleName("文字颜色")
        self.color_button.clicked.connect(self.choose_color)
        self._update_color_button()

        self.font_size = QDoubleSpinBox()
        self.font_size.setRange(0.5, 30.0)
        self.font_size.setSingleStep(0.5)
        self.font_size.setValue(5.0)
        self.font_size.setSuffix("%")
        self.font_size.setToolTip("字号按照片短边的百分比计算")
        self.font_size.valueChanged.connect(self._refresh_preview)
        self.text_controls = QWidget()
        text_layout = QVBoxLayout(self.text_controls)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(12)
        text_layout.addLayout(_field("水印文字", self.text_input))
        text_layout.addWidget(self.font_picker)
        text_layout.addLayout(_fields("字号 · 短边", self.font_size, "文字颜色", self.color_button))

        self.watermark_image_button = QPushButton(icon("plus"), "导入水印图片")
        self.watermark_image_button.clicked.connect(self.choose_watermark_image)
        self.recent_watermarks = StudioCombo()
        self.recent_watermarks.setMinimumWidth(100)
        self.recent_watermarks.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.recent_watermarks.setPlaceholderText("从最近使用中选择")
        self.recent_watermarks.setToolTip("最近使用的水印图片")
        self.recent_watermarks.activated.connect(self._load_recent_watermark)
        self.image_scale = QDoubleSpinBox()
        self.image_scale.setRange(1.0, 100.0)
        self.image_scale.setSingleStep(1.0)
        self.image_scale.setValue(25.0)
        self.image_scale.setSuffix("%")
        self.image_scale.setToolTip("图片水印最长边占照片短边的百分比")
        self.image_scale.valueChanged.connect(self._refresh_preview)
        self.image_rotation = QSpinBox()
        self.image_rotation.setRange(-180, 180)
        self.image_rotation.setValue(0)
        self.image_rotation.setSuffix("°")
        self.image_rotation.valueChanged.connect(self._refresh_preview)
        self.image_controls = QWidget()
        image_layout = QVBoxLayout(self.image_controls)
        image_layout.setContentsMargins(0, 0, 0, 0)
        image_layout.setSpacing(12)
        image_layout.addWidget(self.watermark_image_button)
        image_layout.addLayout(_field("最近使用", self.recent_watermarks))
        image_layout.addLayout(_fields("尺寸 · 短边", self.image_scale, "旋转角度", self.image_rotation))
        self.image_controls.hide()

        self.mode_text_button = QPushButton()
        self.mode_text_button.setText("文字")
        self.mode_text_button.setCheckable(True)
        self.mode_text_button.setChecked(True)
        self.mode_image_button = QPushButton()
        self.mode_image_button.setText("图片")
        self.mode_image_button.setCheckable(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.mode_text_button)
        self.mode_group.addButton(self.mode_image_button)
        self.mode_text_button.clicked.connect(lambda: self._set_mode("text"))
        self.mode_image_button.clicked.connect(lambda: self._set_mode("image"))

        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(self._mode_opacity["text"])
        self.opacity_value = label("100%", "value")
        self.opacity.valueChanged.connect(self._opacity_changed)

        self.margin = QSlider(Qt.Orientation.Horizontal)
        self.margin.setRange(0, 25)
        self.margin.setValue(3)
        self.margin.setToolTip("边距相对于照片短边的比例")
        self.margin.valueChanged.connect(self._margin_changed)
        self.margin_value = label("3%", "value")

        self.output_format = StudioCombo()
        self.output_format.addItem("沿用原格式", "source")
        self.output_format.addItem("JPEG", "JPEG")
        self.output_format.addItem("PNG", "PNG")
        self.output_format.setToolTip("单张和批量导出使用相同格式")
        self.output_format.currentIndexChanged.connect(self._quality_state_changed)

        self.preserve_jpeg = QCheckBox("保留原 JPEG 量化参数")
        self.preserve_jpeg.setChecked(True)
        self.preserve_jpeg.setEnabled(False)
        self.preserve_jpeg.toggled.connect(self._quality_state_changed)

        self.jpeg_quality = QSpinBox()
        self.jpeg_quality.setRange(1, 100)
        self.jpeg_quality.setValue(95)
        self.jpeg_quality.setSuffix(" / 100")

        self.batch_table = QTableWidget(0, 3)
        self.batch_table.setHorizontalHeaderLabels(("文件名", "尺寸", "状态"))
        self.batch_table.setToolTip("选择照片预览，导出时处理整个列表")
        self.batch_table.setShowGrid(False)
        self.batch_table.verticalHeader().setDefaultSectionSize(36)
        self.batch_table.setWordWrap(False)
        self.batch_table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )
        self.batch_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.batch_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.batch_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.batch_table.verticalHeader().setVisible(False)
        self.batch_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.batch_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.batch_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.batch_table.currentCellChanged.connect(self._batch_row_changed)

        self.batch_add_files_button = QPushButton(icon("plus"), "添加照片")
        self.batch_add_files_button.clicked.connect(self.choose_batch_images)
        self.batch_add_folder_button = QPushButton(icon("folder"), "文件夹")
        self.batch_add_folder_button.clicked.connect(self.choose_batch_folder)
        self.batch_remove_button = QPushButton("移除选中")
        self.batch_remove_button.clicked.connect(self.remove_batch_selection)
        self.batch_clear_button = QPushButton("清空列表")
        self.batch_clear_button.clicked.connect(self.clear_batch_list)

        self.batch_output_button = QPushButton(icon("folder"), "输出目录")
        self.batch_output_button.clicked.connect(self.choose_batch_output_folder)
        self.batch_output_label = PathLabel("未选择输出文件夹")
        self.batch_suffix = QLineEdit()
        self.batch_suffix.setPlaceholderText("输出文件名后缀")
        self.batch_suffix.setText("_N")
        self.batch_progress = QProgressBar()
        self.batch_progress.setRange(0, 1)
        self.batch_progress.setValue(0)
        self.batch_counts = QLabel("成功 0 张，失败 0 张")
        self.batch_progress_text = QLabel("等待处理")
        self.batch_export_button = QPushButton("开始批量导出")
        self.batch_export_button.clicked.connect(self.start_batch_export)

        self._position_buttons = self._build_position_grid()
        self._build_layout()
        self._queue_changed()
        self.setAcceptDrops(True)
        self._switch_page()
        self._apply_preferences(self._preferences.read())
        self._last_saved = self._preference_values()
        if self._preferences.warning:
            self._show_settings_warning(self._preferences.warning)
        if self._preferences.migrating:
            self._schedule_save()

        for signal in (
            self.text_input.textChanged, self.font_picker.changed, self.font_size.valueChanged,
            self.image_scale.valueChanged, self.image_rotation.valueChanged,
            self.opacity.valueChanged, self.margin.valueChanged,
            self.output_format.currentIndexChanged, self.preserve_jpeg.toggled,
            self.jpeg_quality.valueChanged, self.batch_suffix.textChanged,
        ):
            signal.connect(self._schedule_save)

    def _preference_values(self) -> dict:
        # Snapshot only editor state. Source photo paths and the batch queue stay in memory.
        family, style = self.font_picker.saved_selection()
        return {
            "mode": self._mode,
            "text": self.text_input.text(),
            "font_family": family,
            "font_style": style,
            "font_size": self.font_size.value(),
            "image_scale": self.image_scale.value(),
            "image_rotation": self.image_rotation.value(),
            "watermark_path": str(self._watermark_path or ""),
            "recent_watermarks": [str(path) for path in self._recent_paths],
            "text_opacity": self._mode_opacity["text"],
            "image_opacity": self._mode_opacity["image"],
            "color": self._color,
            "position": self._position,
            "center": list(self._watermark_center) if self._watermark_center else None,
            "margin": self.margin.value(),
            "output_format": self.output_format.currentData(),
            "jpeg_quality": self.jpeg_quality.value(),
            "preserve_jpeg": self.preserve_jpeg.isChecked(),
            "batch_suffix": self.batch_suffix.text(),
            "import_folder": str(self._import_folder or ""),
            "output_folder": str(self._batch_output_folder or ""),
        }

    def _apply_preferences(self, raw: dict) -> None:
        values = normalized_settings(raw)
        self._restoring = True
        self._save_timer.stop()
        self.settings_warning.hide()
        try:
            self.text_input.setText(values["text"])
            self.font_picker.restore_face(values["font_family"], values["font_style"])
            self.font_size.setValue(values["font_size"])
            self.image_scale.setValue(values["image_scale"])
            self.image_rotation.setValue(values["image_rotation"])
            self._color = values["color"]
            self._update_color_button()
            self._mode_opacity = {"text": values["text_opacity"], "image": values["image_opacity"]}
            self._set_mode(values["mode"])
            self.margin.setValue(values["margin"])
            self._position_changed(values["position"])
            if values["center"] is not None:
                self._watermark_dragged(*values["center"])

            self.output_format.setCurrentIndex(self.output_format.findData(values["output_format"]))
            self.jpeg_quality.setValue(values["jpeg_quality"])
            self.preserve_jpeg.setChecked(values["preserve_jpeg"])
            self.batch_suffix.setText(values["batch_suffix"])
            self._quality_state_changed()
            self._import_folder = _existing_path(values["import_folder"], directory=True)
            self._set_output_folder(_existing_path(values["output_folder"], directory=True))
            self._restore_logo(values)
        finally:
            self._restoring = False
        self._refresh_preview()

    def _schedule_save(self, *_args) -> None:
        if not self._restoring and not self._closing:
            # Do not tear down and recreate a native timer for every mouse move.
            self._last_edit.start()
            if not self._save_timer.isActive():
                self._save_timer.start(SAVE_DELAY_MS)

    def _save_when_idle(self) -> None:
        if self.image_view.manipulating or self.opacity.isSliderDown() or self.margin.isSliderDown():
            self._save_timer.start(SAVE_DELAY_MS)
            return
        remaining = SAVE_DELAY_MS - self._last_edit.elapsed()
        if remaining > 0:
            self._save_timer.start(remaining)
        else:
            self._flush_preferences()

    def _flush_preferences(self) -> None:
        self._save_timer.stop()
        values = self._preference_values()
        if values == self._last_saved and not self._preferences.migrating:
            return
        try:
            self._preferences.save(values)
        except OSError as error:
            self._show_settings_warning(str(error))
            if self._closing:
                print(f"PhotoWatermark: {error}", file=sys.stderr)
        else:
            self._last_saved = values
            self.settings_warning.hide()

    def _show_settings_warning(self, message: str) -> None:
        self.settings_warning.setText(message)
        self.settings_warning.show()

    def _reset_preferences(self) -> None:
        self._apply_preferences({})
        # Save an explicit reset even if all values already look like defaults.
        self._last_saved = None
        self._flush_preferences()

    def _build_position_grid(self) -> dict[str, QToolButton]:
        grid = QGridLayout()
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(2)
        self._position_group = QButtonGroup(self)
        self._position_group.setExclusive(True)
        buttons: dict[str, QToolButton] = {}
        self._position_widget = QWidget()
        self._position_widget.setObjectName("anchor")
        self._position_widget.setLayout(grid)
        for index, (position, tooltip) in enumerate(POSITION_BUTTONS):
            button = AnchorButton()
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setCheckable(True)
            button.setFixedSize(32, 26)
            button.setChecked(position == self._position)
            self._position_group.addButton(button)
            button.clicked.connect(
                lambda checked, value=position: self._position_changed(value)
            )
            grid.addWidget(button, index // 3, index % 3)
            buttons[position] = button
        return buttons

    def _build_layout(self) -> None:
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.addTab(icon("photo"), "单张处理")
        self.tabs.addTab(icon("grid"), "批量处理")
        self.tabs.currentChanged.connect(self._switch_page)
        toolbar = QWidget()
        toolbar.setObjectName("toolbar")
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(18, 12, 16, 12)
        row.setSpacing(10)
        self.emblem = QLabel()
        self.emblem.setPixmap(icon("aperture", ACCENT, 28).pixmap(QSize(28, 28), self.devicePixelRatioF()))
        row.addWidget(self.emblem)
        row.addSpacing(5)
        row.addWidget(self.tabs)
        row.addStretch()
        row.addWidget(self.open_button)
        row.addWidget(self.batch_add_files_button)
        row.addWidget(self.batch_add_folder_button)

        # The same canvas and inspector stay mounted when changing processing modes.
        preview = QWidget()
        column = QVBoxLayout(preview)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(0)
        column.addWidget(self.image_view, stretch=1)
        column.addWidget(self.preview_status)
        self.photo_info = QWidget()
        info = QHBoxLayout(self.photo_info)
        info.setContentsMargins(5, 12, 5, 0)
        self.preview_name = PathLabel()
        self.dimensions = label("", "subtle")
        self.fit_label = label("适应窗口", "subtle")
        info.addWidget(self.preview_name, stretch=1)
        info.addWidget(self.dimensions)
        info.addSpacing(12)
        info.addWidget(self.fit_label)
        column.addWidget(self.photo_info)
        self.batch_queue = self._build_batch_queue()
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(3)
        splitter.addWidget(self.batch_queue)
        splitter.addWidget(preview)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([274, 660])
        self.batch_footer = self._build_batch_footer()
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(toolbar)
        left.addWidget(splitter, stretch=1)
        left.addWidget(self.batch_footer)
        body = QWidget()
        body.setObjectName("workspace")
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(left, stretch=1)
        layout.addWidget(self._build_inspector())
        self.setCentralWidget(body)

    def _build_inspector(self):
        panel = QWidget()
        panel.setObjectName("inspector")
        panel.setFixedWidth(344)
        shell = QVBoxLayout(panel)
        shell.setContentsMargins(1, 0, 0, 0)
        shell.setSpacing(0)
        controls = QWidget()
        form = QVBoxLayout(controls)
        self.control_form = form
        form.setContentsMargins(20, 18, 20, 12)
        form.setSpacing(14)
        header = QHBoxLayout()
        sliders = QLabel()
        sliders.setPixmap(icon("sliders", ACCENT, 19).pixmap(QSize(19, 19), self.devicePixelRatioF()))
        header.addWidget(sliders)
        header.addWidget(label("水印设置", "title"))
        header.addStretch()
        self.batch_badge = label("应用到全部照片", "badge")
        header.addWidget(self.batch_badge)
        form.addLayout(header)
        segments = QWidget()
        segments.setObjectName("segments")
        modes = QHBoxLayout(segments)
        modes.setContentsMargins(4, 4, 4, 4)
        modes.setSpacing(3)
        for button, glyph in ((self.mode_text_button, "text"), (self.mode_image_button, "photo")):
            button.setProperty("segment", True)
            button.setIcon(icon(glyph))
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            modes.addWidget(button)
        form.addWidget(segments)
        form.addWidget(self.text_controls)
        form.addWidget(self.image_controls)
        opacity = QHBoxLayout()
        opacity.setSpacing(12)
        opacity.addWidget(label("不透明度"))
        self.opacity.setAccessibleName("不透明度")
        opacity.addWidget(self.opacity, stretch=1)
        self.opacity_value.setMinimumWidth(42)
        self.opacity_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        opacity.addWidget(self.opacity_value)
        form.addLayout(opacity)
        form.addWidget(_rule())
        anchors = QHBoxLayout()
        anchors.setSpacing(20)
        anchors.addWidget(self._position_widget)
        placement = QGridLayout()
        placement.setVerticalSpacing(7)
        placement.addWidget(label("位置"), 0, 0)
        self.position_name = label("右下", "value")
        placement.addWidget(self.position_name, 0, 1, Qt.AlignmentFlag.AlignRight)
        placement.addWidget(label("边距"), 1, 0)
        placement.addWidget(self.margin_value, 1, 1, Qt.AlignmentFlag.AlignRight)
        self.margin.setAccessibleName("边距")
        placement.addWidget(self.margin, 2, 0, 1, 2)
        anchors.addLayout(placement, stretch=1)
        form.addLayout(anchors)
        form.addWidget(_rule())
        form.addWidget(label("导出设置", "title"))
        form.addLayout(_fields("文件格式", self.output_format, "JPEG 质量", self.jpeg_quality))
        self.preserve_jpeg.setToolTip("沿用原始 JPEG 的量化参数，取消勾选后可手动指定质量")
        form.addWidget(self.preserve_jpeg)
        self.reset_settings_button = QPushButton("恢复默认设置")
        self.reset_settings_button.setProperty("quiet", True)
        self.reset_settings_button.setToolTip("重置水印和导出设置，清除目录及最近水印记录。保留已打开的照片和列表。")
        self.reset_settings_button.clicked.connect(self._reset_preferences)
        form.addWidget(self.reset_settings_button, alignment=Qt.AlignmentFlag.AlignRight)
        form.addStretch()
        self.control_scroll = QScrollArea()
        self.control_scroll.setWidgetResizable(True)
        self.control_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.control_scroll.setWidget(controls)
        shell.addWidget(self.control_scroll, stretch=1)
        actions = QVBoxLayout()
        actions.setContentsMargins(20, 10, 20, 18)
        actions.setSpacing(8)
        self.settings_warning = label("", "warn")
        self.settings_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.settings_warning.setWordWrap(True)
        self.settings_warning.hide()
        actions.addWidget(self.settings_warning)
        self.watermark_hint = label("", "warn")
        self.watermark_hint.setWordWrap(True)
        self.watermark_hint.setTextFormat(Qt.TextFormat.PlainText)
        actions.addWidget(self.watermark_hint)
        self.export_status = PathLabel(role="value")
        self.export_status.hide()
        actions.addWidget(self.export_status)
        for button in (self.save_button, self.batch_export_button):
            button.setProperty("primary", True)
            button.setIcon(icon("export", "#16312b"))
            actions.addWidget(button)
        shell.addLayout(actions)
        return panel

    def _build_batch_queue(self) -> QWidget:
        page = QWidget()
        page.setObjectName("queue")
        page.setMinimumWidth(184)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.queue_title = label("", "title")
        self.queue_title.setContentsMargins(14, 14, 8, 8)
        layout.addWidget(self.queue_title)
        layout.addWidget(self.batch_table, stretch=1)
        remove_row = QHBoxLayout()
        remove_row.setContentsMargins(6, 0, 6, 6)
        for button in (self.batch_remove_button, self.batch_clear_button):
            button.setProperty("quiet", True)
            remove_row.addWidget(button)
        layout.addLayout(remove_row)
        return page

    def _build_batch_footer(self) -> QWidget:
        page = QWidget()
        page.setObjectName("batchFooter")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 10, 14, 10)
        output_row = QHBoxLayout()
        output_row.addWidget(self.batch_output_button)
        output_row.addWidget(self.batch_output_label, stretch=1)
        output_row.addWidget(label("文件名后缀"))
        self.batch_suffix.setFixedWidth(86)
        output_row.addWidget(self.batch_suffix)
        layout.addLayout(output_row)
        self.progress_strip = QWidget()
        progress = QHBoxLayout(self.progress_strip)
        progress.setContentsMargins(0, 0, 0, 0)
        self.batch_progress.setTextVisible(False)
        self.batch_progress.setFixedHeight(5)
        progress.addWidget(self.batch_progress_text)
        progress.addWidget(self.batch_progress, stretch=1)
        progress.addWidget(self.batch_counts)
        layout.addWidget(self.progress_strip)
        return page

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        compact = self.width() < 950
        if compact != self.emblem.isHidden():
            self.emblem.setVisible(not compact)
            self.tabs.setTabText(0, "单张" if compact else "单张处理")
            self.tabs.setTabText(1, "批量" if compact else "批量处理")
            self.tabs.setTabIcon(0, QIcon() if compact else icon("photo"))
            self.tabs.setTabIcon(1, QIcon() if compact else icon("grid"))
            self.batch_add_files_button.setText("添加" if compact else "添加照片")
        self.control_form.setSpacing(max(7, min(20, (self.height() - 609) // 12)))
        self.fit_label.setVisible(not compact)

    def _switch_page(self) -> None:
        batch = self.tabs.currentIndex() == 1
        for widget in (self.batch_queue, self.batch_footer, self.batch_badge,
                       self.batch_add_files_button, self.batch_add_folder_button,
                       self.batch_export_button):
            widget.setVisible(batch)
        self.open_button.setVisible(not batch)
        self.save_button.setVisible(not batch)
        self.export_status.hide()
        self._quality_state_changed()
        self._batch_row_changed()

    def _current_batch_item(self) -> BatchItem | None:
        if self.tabs.currentIndex() != 1:
            return None
        row = self.batch_table.currentRow()
        name = self.batch_table.item(row, 0) if row >= 0 else None
        return self._batch_items.get(name.data(Qt.ItemDataRole.UserRole)) if name else None

    def _batch_row_changed(self) -> None:
        item = self._current_batch_item()
        if self._batch_preview is not None:
            if item and item.path == self._batch_preview.path:
                return
            self._batch_preview.close()
            self._batch_preview = None
            self._batch_base = None
        self.preview_status.clear()
        if self.tabs.currentIndex() == 0:
            self._refresh_preview()
            return
        self._clear_preview("", empty=item is None)
        self.preview_name.setText("批量预览")
        self.preview_name.setToolTip("")
        if item is None:
            return
        self.preview_name.setText(item.path.name)
        self.preview_name.setToolTip(str(item.path))
        if item.inspection_error:
            self.image_view.setText("无法预览这张照片")
            self.preview_status.setText(item.inspection_error)
            self.preview_status.show()
            return
        self.image_view.setText("正在加载预览…")
        # Only one decoder runs at a time. Fast scrolling skips intermediate rows.
        if self._preview_loader is None:
            loader = PreviewWorker(item.path)
            loader.finished.connect(self._batch_preview_loaded)
            self._preview_loader = loader
            loader.start()

    def _batch_preview_loaded(self) -> None:
        loader = self._preview_loader
        if loader is None:
            return
        self._preview_loader = None
        loader.deleteLater()
        item = self._current_batch_item()
        if item is None or item.path != loader.path:
            if loader.photo is not None:
                loader.photo.close()
            if item is not None:
                self._batch_row_changed()
            return
        if loader.photo is None:
            self.image_view.setText("无法预览这张照片")
            self.preview_status.setText(loader.error)
            self.preview_status.show()
            return
        self._batch_preview = loader.photo
        self._batch_base = QPixmap.fromImage(loader.background)
        self._refresh_preview()

    def _import_from_canvas(self):
        if self.tabs.currentIndex() == 1:
            if self.batch_add_files_button.isEnabled():
                self.choose_batch_images()
        else:
            self.choose_image()

    def choose_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择照片", str(self._import_folder or ""), IMAGE_FILTER)
        if path:
            self.load_image(path)

    def load_image(self, path: str | Path) -> None:
        self._pending_single = Path(path).resolve()
        # Remember the selection now. A late decoder must not undo a newer import or reset.
        self._remember_import(self._pending_single.parent)
        self.save_button.setEnabled(False)
        self.export_status.hide()
        if self._photo is not None:
            self._photo.close()
            self._photo = None
            self._single_base = None
        if self.tabs.currentIndex() == 0:
            self._clear_preview("正在加载预览…")
        if self._single_loader is None:
            self._start_single_preview()

    def _start_single_preview(self):
        self._single_loader = PreviewWorker(self._pending_single)
        self._single_loader.finished.connect(self._single_preview_loaded)
        self._single_loader.start()

    def _single_preview_loaded(self):
        worker = self._single_loader
        if worker is None:
            return
        self._single_loader = None
        worker.deleteLater()
        if self._pending_single != worker.path:
            if worker.photo is not None:
                worker.photo.close()
            self._start_single_preview()
            return
        self._pending_single = None
        self._photo = worker.photo
        if self._photo is not None:
            self._single_base = QPixmap.fromImage(worker.background)
        self._quality_state_changed()
        self.save_button.setEnabled(self._photo is not None and self._single_export is None)
        if self.tabs.currentIndex() == 0:
            self._refresh_preview()
        if worker.error:
            QMessageBox.warning(self, "无法打开照片", worker.error)

    def choose_watermark_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择水印图片",
            self._last_watermark_directory(),
            "Watermark images (*.png *.jpg *.jpeg)",
        )
        if path:
            self._open_logo(Path(path))

    def choose_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._color), self, "选择文字颜色")
        if not color.isValid():
            return
        self._color = color.name()
        self._schedule_save()
        self._update_color_button()
        self._refresh_preview()

    def choose_save_path(self) -> None:
        if self._photo is None or self._single_export is not None:
            return
        settings = self._export_settings()
        if settings is None:
            return

        suffix = _selected_output_suffix(self.output_format.currentData(), self._photo)
        default_name = f"{self._photo.path.stem}_N{suffix}"
        initial_path = (
            self._batch_output_folder / default_name
            if self._batch_output_folder is not None
            else self._photo.path.parent / default_name
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "保存新图片", str(initial_path), "Images (*.jpg *.jpeg *.png)"
        )
        if not path:
            return
        output_path = _with_selected_suffix(Path(path), suffix)

        worker = SingleExportWorker(
            self._photo.path, output_path, settings, self._single_jpeg_quality(output_path)
        )
        self._single_export = worker
        self.reset_settings_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.save_button.setText("正在导出…")
        self.export_status.hide()
        worker.finished.connect(self._single_export_finished)
        worker.start()

    def _single_export_finished(self):
        worker = self._single_export
        self._single_export = None
        self.reset_settings_button.setEnabled(self._batch_worker is None)
        self.save_button.setText("导出照片")
        self.save_button.setEnabled(self._photo is not None)
        worker.deleteLater()
        if worker.error:
            QMessageBox.critical(self, "无法保存照片", worker.error)
            return
        output = worker.destination.resolve()
        self.export_status.setText(f"已导出  {output.name}")
        self.export_status.setToolTip(str(output))
        self.export_status.setVisible(self.tabs.currentIndex() == 0)
        if self._batch_worker is None:
            self._set_output_folder(output.parent)

    def _settings(self) -> WatermarkSettings:
        return WatermarkSettings(
            mode=self._mode,
            text=self.text_input.text(),
            font_path=self.font_picker.face.path,
            font_index=self.font_picker.face.index,
            font_size_percent=self.font_size.value(),
            opacity=self.opacity.value(),
            color=self._color,
            position=self._position,
            margin_percent=float(self.margin.value()),
            image=self._watermark_image,
            image_scale_percent=self.image_scale.value(),
            rotation_degrees=self.image_rotation.value(),
            normalized_center=self._watermark_center,
        )

    def _export_settings(self) -> WatermarkSettings | None:
        settings = self._settings()
        error = watermark_validation_error(settings)
        if settings.mode == "text" and not error:
            error = self.font_picker.validate(settings.text)
        if error:
            QMessageBox.warning(self, "无法导出", error)
            return None
        return settings

    def _single_jpeg_quality(self, destination: Path) -> int | None:
        if destination.suffix.lower() not in {".jpg", ".jpeg"}:
            return None
        if (
            self._photo is not None
            and self._photo.format == "JPEG"
            and self.preserve_jpeg.isChecked()
        ):
            return None
        return self.jpeg_quality.value()

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._font_dirty = True
        (self.mode_text_button if mode == "text" else self.mode_image_button).setChecked(True)
        self._schedule_save()
        with QSignalBlocker(self.opacity):
            self.opacity.setValue(self._mode_opacity[mode])
        self.opacity_value.setText(f"{self.opacity.value()}%")
        self.text_controls.setVisible(mode == "text")
        self.image_controls.setVisible(mode == "image")
        self.color_button.setVisible(mode == "text")
        self._refresh_preview()

    def _opacity_changed(self, value: int) -> None:
        self._mode_opacity[self._mode] = value
        self.opacity_value.setText(f"{value}%")
        self._refresh_preview()

    def _position_changed(self, position: str) -> None:
        self._position = position
        self._schedule_save()
        self._watermark_center = None
        self._position_buttons[position].setChecked(True)
        self.position_name.setText(self._position_buttons[position].toolTip())
        self._move_overlay()

    def _margin_changed(self, _value: int) -> None:
        self.margin_value.setText(f"{self.margin.value()}%")
        self.position_name.setText(self._position_buttons[self._position].toolTip())
        self._watermark_center = None
        self._move_overlay()

    def _watermark_resized(self, scale_factor: float) -> None:
        base = getattr(self, "_resize_base_value", 1.0)
        if self._mode == "image":
            value = max(1.0, min(100.0, base * scale_factor))
            self.image_scale.setValue(value)
        else:
            value = max(0.5, min(30.0, base * scale_factor))
            self.font_size.setValue(value)

    def _watermark_resize_started(self) -> None:
        self._resize_base_value = (
            self.image_scale.value() if self._mode == "image" else self.font_size.value()
        )

    def _watermark_dragged(self, center_x: float, center_y: float) -> None:
        if self._watermark_center == (center_x, center_y):
            return
        self._watermark_center = (center_x, center_y)
        self._schedule_save()
        horizontal = "left" if center_x < 1 / 3 else "right" if center_x > 2 / 3 else "center"
        vertical = "top" if center_y < 1 / 3 else "bottom" if center_y > 2 / 3 else "middle"
        self._position = (
            "center" if vertical == "middle" and horizontal == "center"
            else f"{vertical}-{horizontal}"
        )
        button = self._position_buttons[self._position]
        if not button.isChecked():
            button.setChecked(True)
        if self.position_name.text() != "自定义":
            self.position_name.setText("自定义")
        self._move_overlay()

    def _quality_state_changed(self, _checked: bool = False) -> None:
        if self.tabs.currentIndex() == 1:
            source_paths = [item.path for item in self._batch_items.values()]
        else:
            source_paths = [self._photo.path] if self._photo else []
        has_jpeg = any(path.suffix.lower() in {".jpg", ".jpeg"} for path in source_paths)
        has_png = any(path.suffix.lower() == ".png" for path in source_paths)
        self.preserve_jpeg.setEnabled(has_jpeg)
        output_format = self.output_format.currentData()
        jpeg_output = output_format == "JPEG" or (output_format == "source" and has_jpeg)
        custom_quality = not self.preserve_jpeg.isChecked() or (
            output_format == "JPEG" and has_png
        )
        self.jpeg_quality.setEnabled(jpeg_output and custom_quality)

    def choose_batch_images(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "添加图片", str(self._import_folder or ""), IMAGE_FILTER
        )
        self.add_batch_paths(paths)

    def choose_batch_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择图片文件夹", str(self._import_folder or ""))
        if not folder:
            return
        root = Path(folder)
        try:
            photos = (
                path for path in root.rglob("*")
                if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png"}
            )
            self.add_batch_paths(photos, folder=root)
        except OSError as error:
            QMessageBox.warning(self, "读取文件夹失败", str(error))

    def add_batch_paths(self, paths, *, folder: Path | None = None) -> int:
        if self._batch_worker is not None:
            return 0
        added = 0
        self.batch_table.setUpdatesEnabled(False)
        try:
            for path in paths:
                item = inspect_image(path)
                if item is None:
                    continue
                key = _path_key(item.path)
                if key in self._batch_items:
                    continue

                row = self.batch_table.rowCount()
                self.batch_table.insertRow(row)
                name_item = QTableWidgetItem(item.path.name)
                name_item.setData(Qt.ItemDataRole.UserRole, key)
                name_item.setToolTip(str(item.path))
                size_text = (
                    f"{item.size[0]} × {item.size[1]}"
                    if item.size is not None
                    else "未知"
                )
                size_item = QTableWidgetItem(size_text)
                status_item = QTableWidgetItem(
                    "待读取（处理时报告失败）"
                    if item.inspection_error
                    else "待处理"
                )
                if item.inspection_error:
                    status_item.setToolTip(item.inspection_error)
                self.batch_table.setItem(row, 0, name_item)
                self.batch_table.setItem(row, 1, size_item)
                self.batch_table.setItem(row, 2, status_item)
                self._batch_items[key] = item
                self._batch_status_items[key] = status_item
                if not added:
                    self._remember_import(folder or item.path.parent)
                added += 1
        finally:
            self.batch_table.setUpdatesEnabled(True)

        if added:
            self._queue_changed()
            if self.batch_table.currentRow() < 0:
                first = next(
                    (row for row, item in enumerate(self._batch_items.values())
                     if not item.inspection_error), 0
                )
                self.batch_table.selectRow(first)
        return added

    def remove_batch_selection(self) -> None:
        rows = sorted({index.row() for index in self.batch_table.selectionModel().selectedRows()}, reverse=True)
        if not rows or self._batch_worker is not None:
            return
        # Avoid decoding transient selections while Qt removes several rows.
        with QSignalBlocker(self.batch_table):
            for row in rows:
                name_item = self.batch_table.item(row, 0)
                key = name_item.data(Qt.ItemDataRole.UserRole)
                self._batch_items.pop(key, None)
                self._batch_status_items.pop(key, None)
                self.batch_table.removeRow(row)
            if self._batch_items:
                self.batch_table.selectRow(min(rows[-1], len(self._batch_items) - 1))
        self._queue_changed()
        self._batch_row_changed()

    def clear_batch_list(self) -> None:
        if self._batch_worker is not None:
            return
        with QSignalBlocker(self.batch_table):
            self.batch_table.setRowCount(0)
        self._batch_items.clear()
        self._batch_status_items.clear()
        self._queue_changed()
        self._batch_row_changed()

    def _queue_changed(self) -> None:
        count = len(self._batch_items)
        self.queue_title.setText(f"照片列表  ·  {count} 张")
        self.batch_export_button.setText(f"导出全部 {count} 张" if count else "开始批量导出")
        self.batch_counts.setText("成功 0 张，失败 0 张")
        self.batch_progress.setRange(0, max(1, count))
        self.batch_progress.setValue(0)
        self.progress_strip.hide()
        self.batch_progress_text.setText("等待处理")
        self._set_batch_controls_enabled(True)
        self._quality_state_changed()

    def _update_batch_export_button(self) -> None:
        self.batch_export_button.setEnabled(
            self._batch_worker is None and bool(self._batch_items)
            and self._batch_output_folder is not None
        )

    def choose_batch_output_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "选择输出文件夹", str(self._batch_output_folder or "")
        )
        if folder:
            self._set_output_folder(Path(folder).resolve())

    def _set_output_folder(self, folder: Path | None) -> None:
        self._batch_output_folder = folder
        self.batch_output_label.setText(str(folder or "未选择输出文件夹"))
        self.batch_output_label.setToolTip(str(folder or ""))
        self._update_batch_export_button()
        self._schedule_save()

    def _remember_import(self, folder: Path) -> None:
        self._import_folder = folder
        self._schedule_save()

    def start_batch_export(self) -> None:
        if self._batch_worker is not None:
            return
        if not self._batch_items or self._batch_output_folder is None:
            return

        settings = self._export_settings()
        if settings is None:
            return
        suffix = self.batch_suffix.text()
        if not valid_suffix(suffix):
            QMessageBox.warning(self, "文件名后缀无效", "后缀不能包含路径分隔符或 Windows 文件名禁用字符。")
            return
        paths = [item.path for item in self._batch_items.values()]
        # The worker owns a snapshot so UI changes cannot close its watermark.
        logo = settings.image if settings.mode == "image" else None
        settings = replace(settings, image=logo.copy() if logo is not None else None)
        quality = self.jpeg_quality.value()
        self.progress_strip.show()
        self.batch_progress.setRange(0, len(paths))
        self.batch_progress.setValue(0)
        self.batch_progress_text.setText(f"处理 0 / {len(paths)}")
        self.batch_counts.setText("成功 0 张，失败 0 张")
        for status_item in self._batch_status_items.values():
            status_item.setText("等待处理")
            status_item.setToolTip("")

        worker = BatchWorker(
            paths,
            self._batch_output_folder,
            settings,
            suffix,
            quality,
            self.preserve_jpeg.isChecked(),
            self.output_format.currentData(),
        )
        worker.item_processed.connect(self._batch_item_processed)
        worker.summary_ready.connect(self._batch_summary_ready)
        worker.finished.connect(self._batch_worker_finished)
        self._batch_worker = worker
        self._set_batch_controls_enabled(False)
        worker.start()

    def _set_batch_controls_enabled(self, enabled: bool) -> None:
        for widget in (
            self.batch_add_files_button,
            self.batch_add_folder_button,
            self.batch_output_button,
            self.batch_suffix,
        ):
            widget.setEnabled(enabled)
        self.reset_settings_button.setEnabled(enabled and self._single_export is None)
        self.batch_remove_button.setEnabled(enabled and bool(self._batch_items))
        self.batch_clear_button.setEnabled(enabled and bool(self._batch_items))
        self._update_batch_export_button()

    def _batch_item_processed(
        self,
        path: str,
        succeeded: bool,
        message: str,
        completed: int,
        total: int,
        successes: int,
        failures: int,
    ) -> None:
        status_item = self._batch_status_items.get(_path_key(Path(path)))
        if status_item is not None:
            status_item.setText("成功" if succeeded else "失败")
            status_item.setToolTip(message)
        self.batch_progress.setRange(0, total)
        self.batch_progress.setValue(completed)
        self.batch_progress_text.setText(f"处理 {completed} / {total}")
        self.batch_counts.setText(f"成功 {successes} 张，失败 {failures} 张")

    def _batch_summary_ready(self, successes: int, failures: int) -> None:
        self.batch_counts.setText(f"成功 {successes} 张，失败 {failures} 张")
        self.batch_progress_text.setText("处理完成")

    def _batch_worker_finished(self) -> None:
        worker = self._batch_worker
        self._batch_worker = None
        self._set_batch_controls_enabled(True)
        if worker is not None:
            worker.deleteLater()


    def closeEvent(self, event) -> None:  # noqa: N802 - Qt event name
        if self._batch_worker is not None or self._single_export is not None:
            QMessageBox.information(self, "正在导出", "请等待导出完成后再关闭窗口。")
            event.ignore()
            return
        self._closing = True
        self._flush_preferences()
        self.font_picker.shutdown()
        if self._logo_loader is not None:
            self._logo_loader.wait()
            self._logo_loader.discard()
            self._logo_loader.deleteLater()
            self._logo_loader = None
        for loader in (self._preview_loader, self._single_loader):
            if loader is not None:
                loader.wait()
                if loader.photo is not None:
                    loader.photo.close()
                loader.deleteLater()
        self._preview_loader = self._single_loader = None
        if self._batch_preview is not None:
            self._batch_preview.close()
            self._batch_preview = None
        if self._photo is not None:
            self._photo.close()
            self._photo = None
        self._release_logo()
        self._single_base = self._batch_base = None
        self._clear_preview("")
        super().closeEvent(event)

    def _update_color_button(self) -> None:
        self.color_button.setIcon(icon("swatch", self._color, 18))
        self.color_button.setText(self._color.upper())

    def _font_changed(self, *_args) -> None:
        self._font_dirty = True
        if self._mode == "text":
            self._refresh_preview()

    def _clear_preview(self, message: str, *, empty=False) -> None:
        self.photo_info.hide()
        self.preview_status.clear()
        self.preview_status.hide()
        self.image_view.set_empty(empty)
        self._texture = None
        self._layers.clear()
        self._overlay_bounds = None
        self._preview = None
        self.image_view.set_background(None)
        self.image_view.setText(message)

    def _refresh_preview(self, *_args) -> None:
        if self._restoring or self._closing:
            return
        settings = self._settings()
        if self._mode == "text" and self._font_dirty:
            self._font_error = self.font_picker.validate(settings.text)
            self._font_dirty = False
        invalid_font = self._mode == "text" and self._font_error
        if self._mode == "image" and settings.image is not None and settings.opacity > 0:
            # Alpha scans are proportional to the original logo dimensions.
            if settings.image is not self._checked_logo:
                self._logo_error = watermark_validation_error(settings)
                self._checked_logo = settings.image
            error = self._logo_error
        else:
            error = watermark_validation_error(settings)
        if self._mode == "image" and self._watermark_image is None:
            if self._logo_warning:
                error = self._logo_warning
            elif self._watermark_path:
                error = "正在加载水印图片…"
        self.watermark_hint.setText(error or ("请检查水印字体" if invalid_font else ""))
        self.watermark_hint.setVisible(bool(self.watermark_hint.text()))
        batch = self.tabs.currentIndex() == 1
        photo = self._batch_preview if batch else self._photo
        if photo is None:
            if not batch:
                loading = self._single_loader is not None
                self._clear_preview("正在加载预览…" if loading else "", empty=not loading)
            return
        base = self._batch_base if batch else self._single_base
        if self._preview is not base:
            self._preview = base
            self.image_view.set_empty(False)
            self.image_view.set_background(base)
            self.photo_info.show()
            self.preview_name.setText(photo.path.name)
            self.preview_name.setToolTip(str(photo.path))
            width, height = photo.original_size or photo.size
            if photo.image.getexif().get(274, 1) in (5, 6, 7, 8):
                width, height = height, width
            self.dimensions.setText(f"{width} × {height} px")
        self._update_overlay(settings, visible=not (error or invalid_font))

    def _move_overlay(self) -> None:
        # Moving a mark never requires font validation, alpha scans or a new base image.
        if self._restoring or self._closing or self._texture is None:
            return
        self._update_overlay(self._settings())

    def _update_overlay(self, settings: WatermarkSettings, *, visible=True) -> None:
        photo = self._batch_preview if self.tabs.currentIndex() == 1 else self._photo
        if self._preview is None or photo is None:
            return
        size = self._preview.size().toTuple()
        try:
            texture = self._layers.texture(
                size, photo.image.mode, settings, self._logo_samples
            ) if visible else None
            self.preview_status.hide()
        except (OSError, ValueError, UnicodeError) as error:
            texture = None
            self.preview_status.setText(str(error))
            self.preview_status.show()
        self._texture = texture
        self._overlay_bounds = texture.layer.bounds(size, settings) if texture else None
        self.image_view.set_overlay(self._overlay_bounds, texture, settings.opacity)

    @property
    def _rendered_image(self) -> Image.Image | None:
        """Return a full preview snapshot only when requested by a diagnostic caller."""
        photo = self._batch_preview if self.tabs.currentIndex() == 1 else self._photo
        if self._preview is None or photo is None:
            return None
        return preview_snapshot(photo, self._texture, self._settings())

    def _handle_dropped_paths(self, values: list[Path]) -> None:
        if self._batch_worker is not None:
            QMessageBox.information(self, "批量处理中", "请等待当前批次完成后再添加照片。")
            return
        files: list[Path] = []
        for path in values:
            if path.is_dir():
                files.extend(
                    candidate
                    for candidate in path.rglob("*")
                    if candidate.is_file()
                    and candidate.suffix.lower() in {".jpg", ".jpeg", ".png"}
                )
            elif path.suffix.lower() in {".jpg", ".jpeg", ".png"}:
                files.append(path)
        unique_files = list(dict.fromkeys(files))
        if not unique_files:
            return
        if self.tabs.currentIndex() == 0 and len(unique_files) == 1 and not values[0].is_dir():
            self.load_image(unique_files[0])
            return
        folder = values[0] if len(values) == 1 and values[0].is_dir() else None
        self.add_batch_paths(unique_files, folder=folder)
        self.tabs.setCurrentIndex(1)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt event name
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt event name
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        self._handle_dropped_paths(paths)
        event.acceptProposedAction()

    def _last_watermark_directory(self) -> str:
        for path in self._recent_paths:
            if _existing_path(str(path.parent), directory=True):
                return str(path.parent)
        return ""

    def _sync_recent_watermarks(self) -> None:
        with QSignalBlocker(self.recent_watermarks):
            self.recent_watermarks.clear()
            for index, path in enumerate(self._recent_paths):
                self.recent_watermarks.addItem(path.name, str(path))
                self.recent_watermarks.setItemData(index, str(path), Qt.ItemDataRole.ToolTipRole)
            self.recent_watermarks.setCurrentIndex(
                self.recent_watermarks.findData(str(self._watermark_path or ""))
            )

    def _release_logo(self) -> None:
        if self._watermark_image is not None:
            self._watermark_image.close()
            self._watermark_image = None
        for sample in self._logo_samples:
            sample.close()
        self._logo_samples = ()
        self._checked_logo = None
        self._layers.forget_logo()

    def _restore_logo(self, values: dict) -> None:
        self._release_logo()
        self._recent_paths = [
            path for value in values["recent_watermarks"]
            if (path := _existing_path(value)) is not None
        ]
        self._watermark_path = _existing_path(values["watermark_path"])
        self._sync_recent_watermarks()
        self._logo_warning = ""
        self.watermark_image_button.setToolTip("")
        if self._watermark_path:
            self._start_logo_loader()
        elif values["watermark_path"]:
            self._logo_warning = "上次的水印图片已移动或不存在，请重新导入。"

    def _start_logo_loader(self) -> None:
        # One in flight. While busy only the latest requested path is retained.
        if self._logo_loader is None and self._watermark_path is not None:
            self._logo_loader = WatermarkRestoreWorker(self._watermark_path)
            self._logo_loader.finished.connect(self._logo_restored)
            self._logo_loader.start()

    def _logo_restored(self) -> None:
        loader = self._logo_loader
        if loader is None:
            return
        self._logo_loader = None
        loader.deleteLater()
        # A reset or a new selection while decoding takes precedence.
        if loader.path != self._watermark_path or self._watermark_image is not None:
            loader.discard()
            if self._watermark_image is None:
                self._start_logo_loader()
            return
        if loader.image is None:
            self._logo_warning = "水印图片无法读取，请重新导入。"
            self.watermark_image_button.setToolTip(loader.error)
            self._recent_paths = [path for path in self._recent_paths if path != loader.path]
            self._watermark_path = None
            self._sync_recent_watermarks()
        else:
            self._watermark_image = self._checked_logo = loader.image
            self._logo_error = loader.validation_error
            self._logo_samples = loader.samples
        self._refresh_preview()

    def _open_logo(self, path: Path) -> None:
        try:
            path = path.resolve()
            # Small logos are ready immediately. Large files are only inspected here.
            with Image.open(path) as source:
                large = source.width * source.height > LARGE_LOGO_PIXELS
                watermark = None if large else decode_watermark(source)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            self._sync_recent_watermarks()
            QMessageBox.warning(self, "无法读取水印", str(error))
            return
        self._release_logo()
        self._watermark_image = watermark
        self._watermark_path = path
        if large:
            self._start_logo_loader()
        self._logo_warning = ""
        self.watermark_image_button.setToolTip("")
        self._recent_paths = [path, *(item for item in self._recent_paths if item != path)][:8]
        self._sync_recent_watermarks()
        self._set_mode("image")

    def _load_recent_watermark(self, index: int) -> None:
        if index >= 0:
            self._open_logo(Path(self.recent_watermarks.itemData(index)))


class ImagePreview(QLabel):
    import_requested = Signal()
    drag_position_changed = Signal(float, float)
    resize_started = Signal()
    resize_changed = Signal(float)
    files_dropped = Signal(list)

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._base = self._fitted = None
        self._fit_key = None
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(90)
        self._resize_timer.timeout.connect(self.update)
        self._overlay = None
        self._overlay_offset = (0, 0)
        self._opacity = 100
        self._watermark_bounds: tuple[int, int, int, int] | None = None
        self._photo_size: tuple[int, int] | None = None
        self._drag_offset = (0.0, 0.0)
        self._dragging = False
        self._resizing = False
        self._resize_start_distance = 1.0
        self._resize_center = (0.5, 0.5)
        self._empty = False
        self._hover_mark = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("照片预览")

    def set_empty(self, empty):
        self._empty = empty
        self.setAccessibleName("点击导入照片" if empty else "照片预览")
        self.update()

    @property
    def manipulating(self):
        return self._dragging or self._resizing

    def keyPressEvent(self, event):
        if self._empty and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space):
            self.import_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def set_background(self, base: QPixmap | None) -> None:
        self._resize_timer.stop()
        self._base = base
        self._fitted = self._fit_key = None
        self._photo_size = base.size().toTuple() if base is not None else None
        self._overlay = self._watermark_bounds = None
        self._dragging = self._resizing = self._hover_mark = False
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._empty else Qt.CursorShape.ArrowCursor)
        self.setText("")
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._fit_key and self._fit_key == self._target_size(self._photo_rect()):
            return
        if self._fitted is not None or self._resize_timer.isActive():
            # While the window is changing size draw the source directly. Only
            # allocate the high-quality fitted pixmap after the last resize.
            self._fit_key = self._fitted = None
            self._resize_timer.start()

    def _invalidate_mark(self):
        rect = self._mark_rect()
        if not rect.isEmpty():
            # Also erase the dashed outline and the lower-right resize handle.
            self.update(rect.adjusted(-9, -9, 9, 9).toAlignedRect().intersected(self.rect()))

    def set_overlay(self, bounds, texture: Texture | None, opacity: int) -> None:
        pixmap = texture.pixmap if texture else None
        if (self._watermark_bounds == bounds and self._overlay is pixmap
                and self._opacity == opacity):
            return
        self._invalidate_mark()
        self._watermark_bounds = bounds
        self._overlay = pixmap
        self._overlay_offset = texture.layer.offset if texture else (0, 0)
        self._opacity = opacity
        if not texture:
            self._dragging = self._resizing = self._hover_mark = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self._invalidate_mark()

    def _photo_rect(self) -> QRectF:
        if not self._photo_size:
            return QRectF()
        width, height = self._photo_size
        scale = min(self.width() / width, self.height() / height)
        return QRectF((self.width() - width * scale) / 2, (self.height() - height * scale) / 2,
                      width * scale, height * scale)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt event name
        point = self._normalized_point(event.position().x(), event.position().y())
        if (
            event.button() == Qt.MouseButton.LeftButton
            and point is not None
            and self._watermark_bounds is not None
            and self._photo_size is not None
        ):
            x0, y0, x1, y1 = self._watermark_bounds
            width, height = self._photo_size
            handle_x = x1 / width
            handle_y = y1 / height
            frame = self._photo_rect()
            display_width, display_height = frame.width(), frame.height()
            inside_handle = (
                abs(point[0] - handle_x) * display_width <= 7
                and abs(point[1] - handle_y) * display_height <= 7
            )
            if inside_handle:
                center = ((x0 + x1) / (2 * width), (y0 + y1) / (2 * height))
                self._resize_center = center
                self._resize_start_distance = max(
                    1e-9,
                    ((point[0] - center[0]) ** 2 + (point[1] - center[1]) ** 2) ** 0.5,
                )
                self._resizing = True
                self.resize_started.emit()
                self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                event.accept()
                return
            if x0 / width <= point[0] <= x1 / width and y0 / height <= point[1] <= y1 / height:
                center = ((x0 + x1) / (2 * width), (y0 + y1) / (2 * height))
                self._drag_offset = (point[0] - center[0], point[1] - center[1])
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self._invalidate_mark()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt event name
        point = self._normalized_point(event.position().x(), event.position().y())
        if self._resizing and point is not None and self._watermark_bounds and self._photo_size:
            center = self._resize_center
            distance = ((point[0] - center[0]) ** 2 + (point[1] - center[1]) ** 2) ** 0.5
            self.resize_changed.emit(distance / self._resize_start_distance)
            event.accept()
            return
        if self._dragging and point is not None:
            self._emit_drag_position(point)
            event.accept()
            return
        self._update_hover(event.position())
        super().mouseMoveEvent(event)

    def _mark_rect(self):
        if not self._watermark_bounds or not self._photo_size:
            return QRectF()
        x0, y0, x1, y1 = self._watermark_bounds
        width, height = self._photo_size
        frame = self._photo_rect()
        sx, sy = frame.width() / width, frame.height() / height
        return QRectF(frame.left() + x0 * sx, frame.top() + y0 * sy,
                      (x1 - x0) * sx, (y1 - y0) * sy)

    def _update_hover(self, point):
        if self._empty:
            return
        rect = self._mark_rect()
        self._hover_mark = not rect.isEmpty() and rect.adjusted(-8, -8, 8, 8).contains(point)
        cursor = Qt.CursorShape.ArrowCursor
        if self._hover_mark:
            cursor = Qt.CursorShape.OpenHandCursor
            if abs(point.x() - rect.right()) <= 7 and abs(point.y() - rect.bottom()) <= 7:
                cursor = Qt.CursorShape.SizeFDiagCursor
        if self.cursor().shape() != cursor:
            self.setCursor(cursor)
            self._invalidate_mark()

    def leaveEvent(self, event):  # noqa: N802
        self._hover_mark = False
        self._invalidate_mark()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt event name
        if self._empty and event.button() == Qt.MouseButton.LeftButton:
            self.import_requested.emit()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._dragging:
                # The last mouse move may have been coalesced by the window system.
                point = self._normalized_point(event.position().x(), event.position().y())
                if point is not None:
                    self._emit_drag_position(point)
            self._dragging = self._resizing = False
            self._update_hover(event.position())
            self._invalidate_mark()
        super().mouseReleaseEvent(event)

    def _target_size(self, frame: QRectF):
        dpr = self.devicePixelRatioF()
        target = QSize(max(1, round(frame.width() * dpr)), max(1, round(frame.height() * dpr)))
        return target, dpr

    def _fit_background(self, frame: QRectF):
        key = self._target_size(frame)
        if key != self._fit_key:
            self._fitted = self._base.scaled(
                key[0], Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            self._fit_key = key
        return self._fitted

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt event name
        super().paintEvent(event)
        if self._empty:
            draw_drop_target(self)
            return
        if self._base is None:
            return
        frame = self._photo_rect()
        # Qt clips both draws to the dirty region scheduled by set_overlay().
        with QPainter(self) as painter:
            if self._resize_timer.isActive():
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                fitted = self._base
            else:
                fitted = self._fit_background(frame)
            painter.drawPixmap(frame, fitted, QRectF(fitted.rect()))
            if not self._overlay:
                return
            rect = self._mark_rect()
            scale = frame.width() / self._photo_size[0]
            dx, dy = self._overlay_offset
            target = QRectF(rect.left() + dx * scale, rect.top() + dy * scale,
                            self._overlay.width() * scale, self._overlay.height() * scale)
            painter.save()
            painter.setClipRect(frame)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setOpacity(self._opacity / 100)
            painter.drawPixmap(target, self._overlay, QRectF(self._overlay.rect()))
            painter.restore()
            if self._hover_mark or self._dragging or self._resizing:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(QColor(ACCENT), 1, Qt.PenStyle.DashLine))
                painter.drawRect(rect.adjusted(-2, -2, 2, 2))
                painter.setPen(QPen(QColor("#181a19"), 1))
                painter.setBrush(QColor(ACCENT))
                painter.drawEllipse(rect.bottomRight(), 5, 5)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt event name
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt event name
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        self.files_dropped.emit(paths)
        event.acceptProposedAction()

    def _emit_drag_position(self, point: tuple[float, float]) -> None:
        if self._watermark_bounds is None or self._photo_size is None:
            return
        x0, y0, x1, y1 = self._watermark_bounds
        width, height = self._photo_size
        half_width = min(0.5, (x1 - x0) / (2 * width))
        half_height = min(0.5, (y1 - y0) / (2 * height))
        center_x = point[0] - self._drag_offset[0]
        center_y = point[1] - self._drag_offset[1]
        center_x = max(half_width, min(1 - half_width, center_x))
        center_y = max(half_height, min(1 - half_height, center_y))
        self.drag_position_changed.emit(center_x, center_y)

    def _normalized_point(self, x: float, y: float) -> tuple[float, float] | None:
        if self._photo_size is None or self.width() <= 0 or self.height() <= 0:
            return None
        frame = self._photo_rect()
        if not frame.contains(x, y) and not (self._dragging or self._resizing):
            return None
        return ((x - frame.left()) / frame.width(), (y - frame.top()) / frame.height())


class BatchWorker(QThread):
    item_processed = Signal(str, bool, str, int, int, int, int)
    summary_ready = Signal(int, int)

    def __init__(
        self,
        paths: list[Path],
        output_folder: Path,
        settings: WatermarkSettings,
        suffix: str,
        jpeg_quality: int | None,
        preserve_jpeg_parameters: bool,
        output_format: str,
    ) -> None:
        super().__init__()
        self._paths = tuple(paths)
        self._output_folder = output_folder
        self._settings = settings
        self._suffix = suffix
        self._jpeg_quality = jpeg_quality
        self._preserve_jpeg_parameters = preserve_jpeg_parameters
        self._output_format = output_format

    def run(self) -> None:
        def emit_progress(progress: BatchProgress) -> None:
            self.item_processed.emit(
                str(progress.path),
                progress.succeeded,
                progress.message,
                progress.completed,
                progress.total,
                progress.successes,
                progress.failures,
            )

        try:
            successes, failures = process_batch(
                self._paths,
                self._output_folder,
                settings=self._settings,
                suffix=self._suffix,
                jpeg_quality=self._jpeg_quality,
                preserve_jpeg_parameters=self._preserve_jpeg_parameters,
                output_format=self._output_format,
                on_item=emit_progress,
            )
            self.summary_ready.emit(successes, failures)
        finally:
            if self._settings.image is not None:
                self._settings.image.close()


def _path_key(path: Path) -> str:
    return str(path.resolve()).casefold()


def _selected_output_suffix(output_format: str, photo: PhotoSource) -> str:
    if output_format == "source":
        return photo.path.suffix
    return ".jpg" if output_format == "JPEG" else ".png"


def _with_selected_suffix(path: Path, suffix: str) -> Path:
    if path.suffix.lower() in {".jpg", ".jpeg", ".png"}:
        return path.with_suffix(suffix)
    return Path(f"{path}{suffix}")


_MAIN_WINDOW: PhotoWatermarkWindow | None = None


def main() -> int:
    """Start the desktop application and keep the top-level window alive."""
    global _MAIN_WINDOW
    app = QApplication.instance() or QApplication(sys.argv)
    _MAIN_WINDOW = PhotoWatermarkWindow()
    _MAIN_WINDOW.show()
    # Ensure a window started outside an already active desktop app is exposed.
    app.processEvents()
    _MAIN_WINDOW.raise_()
    _MAIN_WINDOW.activateWindow()
    return app.exec()
