import hashlib
import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from photowatermark.photo_io import load_photo, save_photo
from photowatermark.preferences import PreferencesStore
from photowatermark.watermark import (
    WatermarkSettings,
    load_watermark_image,
    render_watermark_preview,
    render_watermark_with_bounds,
)
from tests.qt_helpers import isolated_window, wait_for_single


ARTIFACTS = Path(__file__).parent / "_artifacts"
RUN_ID = uuid.uuid4().hex


class ImageWatermarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        ARTIFACTS.mkdir(exist_ok=True)

    def test_transparent_png_scale_rotation_and_export(self):
        source_path = ARTIFACTS / f"image-mode-photo-{RUN_ID}.png"
        watermark_path = ARTIFACTS / f"image-mode-mark-{RUN_ID}.png"
        output_path = ARTIFACTS / f"image-mode-output-{RUN_ID}.png"
        Image.new("RGB", (320, 240), (20, 40, 60)).save(source_path)
        mark = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
        draw = ImageDraw.Draw(mark)
        draw.rectangle((0, 0, 19, 19), fill=(255, 0, 0, 255))
        draw.rectangle((20, 0, 39, 19), fill=(0, 0, 255, 128))
        mark.save(watermark_path)
        original_digest = _digest(source_path)
        photo = load_photo(source_path)
        watermark = load_watermark_image(watermark_path)

        settings = WatermarkSettings(
            mode="image",
            image=watermark,
            image_scale_percent=25,
            opacity=50,
            position="top-left",
            margin_percent=10,
        )
        rendered = render_watermark_with_bounds(photo, settings)
        self.assertEqual(rendered.image.size, photo.size)
        self.assertEqual(rendered.bounds, (24, 24, 84, 54))
        self.assertEqual(rendered.image.getpixel((0, 0)), (20, 40, 60))
        self.assertNotEqual(rendered.image.getpixel((30, 30)), (20, 40, 60))
        self.assertNotEqual(rendered.image.getpixel((70, 30)), (20, 40, 60))

        rotated = render_watermark_with_bounds(
            photo, WatermarkSettings(mode="image", image=watermark, rotation_degrees=90)
        )
        self.assertEqual(rotated.image.size, photo.size)
        self.assertEqual(rotated.bounds[2] - rotated.bounds[0], 30)
        self.assertEqual(rotated.bounds[3] - rotated.bounds[1], 60)

        save_photo(photo, output_path, image=rendered.image)
        with Image.open(output_path) as saved:
            self.assertEqual(saved.size, (320, 240))
            self.assertEqual(saved.getpixel((0, 0)), (20, 40, 60))
        self.assertEqual(_digest(source_path), original_digest)

    def test_jpeg_watermark_with_chinese_photo_name_and_preview_shapes(self):
        photo_path = ARTIFACTS / f"风景名-横构图-{RUN_ID}.png"
        mark_path = ARTIFACTS / f"透明标记-{RUN_ID}.jpg"
        output_path = ARTIFACTS / f"风景名-横构图-{RUN_ID}_署名.jpg"
        Image.new("RGB", (6000, 400), (28, 48, 68)).save(photo_path)
        Image.new("RGB", (30, 12), (240, 120, 20)).save(mark_path)
        original_digest = _digest(photo_path)
        photo = load_photo(photo_path)
        mark = load_watermark_image(mark_path)
        settings = WatermarkSettings(
            mode="image", image=mark, opacity=73, image_scale_percent=12
        )

        preview = render_watermark_preview(photo, settings, max_dimension=900)
        self.assertEqual(max(preview.image.size), 900)
        self.assertEqual(preview.image.size[0] / preview.image.size[1], 15)
        self.assertEqual(photo.size, (6000, 400))
        save_photo(photo, output_path, image=render_watermark_with_bounds(photo, settings).image)
        with Image.open(output_path) as saved:
            self.assertEqual(saved.size, (6000, 400))
        self.assertEqual(_digest(photo_path), original_digest)

    def test_preview_limits_portrait_high_resolution_memory_dimensions(self):
        photo_path = ARTIFACTS / f"portrait-high-{RUN_ID}.png"
        Image.new("RGB", (420, 6300), (30, 60, 90)).save(photo_path)
        photo = load_photo(photo_path)
        preview = render_watermark_preview(
            photo,
            WatermarkSettings(text="署名", opacity=80, position="top-left"),
            max_dimension=1000,
        )
        self.assertEqual(preview.image.size, (67, 1000))
        self.assertEqual(photo.size, (420, 6300))

    def test_short_edge_is_consistent_for_landscape_and_portrait(self):
        image_paths = (
            ARTIFACTS / f"landscape-size-{RUN_ID}.png",
            ARTIFACTS / f"portrait-size-{RUN_ID}.png",
        )
        Image.new("RGB", (1200, 800), (20, 40, 60)).save(image_paths[0])
        Image.new("RGB", (800, 1200), (20, 40, 60)).save(image_paths[1])
        watermark_path = ARTIFACTS / f"relative-size-mark-{RUN_ID}.png"
        Image.new("RGBA", (160, 80), (255, 255, 255, 255)).save(watermark_path)
        watermark = load_watermark_image(watermark_path)

        text_heights = []
        for path in image_paths:
            photo = load_photo(path)
            self.addCleanup(photo.close)
            for mode in ("text", "image"):
                settings = WatermarkSettings(
                    mode=mode, image=watermark, text="署名", image_scale_percent=6,
                    font_size_percent=6, position="center",
                )
                rendered = render_watermark_with_bounds(photo, settings)
                self.addCleanup(rendered.image.close)
                left, top, right, bottom = rendered.bounds
                if mode == "image":
                    self.assertEqual((right - left, bottom - top), (48, 24))
                else:
                    text_heights.append(bottom - top)
                self.assertEqual(photo.size, (1200, 800) if path == image_paths[0] else (800, 1200))
        self.assertEqual(text_heights[0], text_heights[1])
        watermark.close()

    def test_qsettings_round_trip_for_output_folder_and_recent_watermarks(self):
        preferences_path = ARTIFACTS / f"preferences-{RUN_ID}.ini"
        store = PreferencesStore(preferences_path)
        output = str(ARTIFACTS.resolve())
        recent = [str(ARTIFACTS.resolve() / f"{name}-{RUN_ID}.png") for name in ("水印", "署名")]
        store.save({"output_folder": output, "recent_watermarks": recent})
        self.assertTrue(preferences_path.is_file())
        restored = PreferencesStore(preferences_path).read()
        self.assertEqual(restored["output_folder"], output)
        self.assertEqual(restored["recent_watermarks"], recent)

    def test_window_defaults_and_photo_or_folder_drop(self):
        photo = ARTIFACTS / f"拖放照片-{RUN_ID}.png"
        folder = ARTIFACTS / f"拖放文件夹-{RUN_ID}"
        folder.mkdir()
        queued = folder / f"队列照片-{RUN_ID}.jpg"
        Image.new("RGB", (120, 80), (30, 50, 70)).save(photo)
        Image.new("RGB", (90, 60), (80, 60, 40)).save(queued)
        window = isolated_window(ARTIFACTS)

        self.assertEqual(window.text_input.text(), "© 署名")
        self.assertEqual(window.opacity.value(), 100)
        self.assertEqual(window._position, "bottom-right")
        self.assertFalse(any(hasattr(window, key) for key in (
            "presets", "save_preset_button", "load_preset_button", "size_reference", "font_button",
        )))
        self.assertEqual(window.batch_suffix.text(), "_N")
        self.assertEqual(len(window._position_group.buttons()), 9)

        window._handle_dropped_paths([photo])
        wait_for_single(window)
        self.assertEqual(window._photo.path.name, photo.name)
        self.assertEqual(window.tabs.currentIndex(), 0)
        window._handle_dropped_paths([folder])
        self.assertEqual(window.tabs.currentIndex(), 1)
        self.assertEqual(window.batch_table.rowCount(), 1)
        window.close()

    def test_png_import_mode_switch_and_drag(self):
        source_path = ARTIFACTS / f"drag-photo-{RUN_ID}.png"
        watermark_path = ARTIFACTS / f"drag-mark-{RUN_ID}.png"
        output_path = ARTIFACTS / f"drag-output-{RUN_ID}.png"
        Image.new("RGB", (320, 240), (40, 50, 60)).save(source_path)
        Image.new("RGBA", (40, 20), (255, 255, 255, 220)).save(watermark_path)
        original_digest = _digest(source_path)

        window = isolated_window(ARTIFACTS)
        window.load_image(source_path)
        wait_for_single(window)
        with patch(
            "photowatermark.app.QFileDialog.getOpenFileName",
            return_value=(str(watermark_path), "PNG images (*.png)"),
        ):
            window.choose_watermark_image()
        self.assertEqual(window._mode, "image")
        self.assertFalse(window.image_controls.isHidden())
        self.assertTrue(window.text_controls.isHidden())

        window.show()
        self.app.processEvents()
        bounds = window._overlay_bounds
        self.assertIsNotNone(bounds)
        label = window.image_view
        image_width, image_height = label._photo_size
        scale = min(label.width() / image_width, label.height() / image_height)
        left = (label.width() - image_width * scale) / 2
        top = (label.height() - image_height * scale) / 2
        center_x = (bounds[0] + bounds[2]) / 2
        center_y = (bounds[1] + bounds[3]) / 2
        start = (round(left + center_x * scale), round(top + center_y * scale))
        before = window._watermark_center
        normalized_start = label._normalized_point(*start)
        self.assertIsNotNone(normalized_start)
        self.assertLessEqual(bounds[0] / image_width, normalized_start[0])
        self.assertGreaterEqual(bounds[2] / image_width, normalized_start[0])
        self.assertLessEqual(bounds[1] / image_height, normalized_start[1])
        self.assertGreaterEqual(bounds[3] / image_height, normalized_start[1])

        QTest.mousePress(label, Qt.MouseButton.LeftButton, pos=QPoint(*start))
        self.assertTrue(
            label._dragging or label._resizing,
            f"start={start}, bounds={bounds}, photo={label._photo_size}, "
            f"widget={(label.width(), label.height())}, normalized={normalized_start}",
        )
        QTest.mouseMove(label, QPoint(start[0] - 35, start[1] - 25), delay=40)
        QTest.mouseRelease(
            label,
            Qt.MouseButton.LeftButton,
            pos=QPoint(start[0] - 35, start[1] - 25),
        )
        self.app.processEvents()

        self.assertIsNotNone(window._watermark_center)
        self.assertNotEqual(window._watermark_center, before)

        bounds = window._overlay_bounds
        start_resize_value = window.image_scale.value()
        image_width, image_height = label._photo_size
        scale = min(label.width() / image_width, label.height() / image_height)
        left = (label.width() - image_width * scale) / 2
        top = (label.height() - image_height * scale) / 2
        resize_start = (
            round(left + bounds[2] * scale),
            round(top + bounds[3] * scale),
        )
        QTest.mousePress(label, Qt.MouseButton.LeftButton, pos=QPoint(*resize_start))
        QTest.mouseMove(
            label,
            QPoint(resize_start[0] + 20, resize_start[1] + 12),
            delay=40,
        )
        QTest.mouseRelease(
            label,
            Qt.MouseButton.LeftButton,
            pos=QPoint(resize_start[0] + 20, resize_start[1] + 12),
        )
        self.app.processEvents()
        self.assertGreater(window.image_scale.value(), start_resize_value)
        bounds = window._overlay_bounds
        with patch(
            "photowatermark.app.QFileDialog.getSaveFileName",
            return_value=(str(output_path), "Images (*.png)"),
        ):
            window.choose_save_path()
            wait_for_single(window)
        with Image.open(output_path) as saved:
            self.assertEqual(saved.size, (320, 240))
            point = ((bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2)
            self.assertNotEqual(saved.getpixel(point), (40, 50, 60))
        self.assertEqual(_digest(source_path), original_digest)
        window.close()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
