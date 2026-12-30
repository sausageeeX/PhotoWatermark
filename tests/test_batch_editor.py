import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, ImageOps
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from photowatermark.batch import process_batch
from photowatermark.photo_io import load_photo
from photowatermark.watermark import WatermarkSettings
from tests.qt_helpers import isolated_window, wait_for_single


class BatchEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"editor-{uuid4().hex}"
        self.output = self.root / "输出"
        self.output.mkdir(parents=True)
        self.first = self.root / "横图.png"
        self.second = self.root / "竖图.png"
        with Image.new("RGB", (600, 400), "black") as image:
            image.save(self.first)
        with Image.new("RGB", (400, 600), "black") as image:
            image.save(self.second)
        self.window = isolated_window(self.root)
        self.addCleanup(self.window.close)
        self.window._batch_output_folder = self.output
        self.window.show()
        self.window.tabs.setCurrentIndex(1)
        self.app.processEvents()

    def wait_for_workers(self):
        # A stale preview can be followed by a load for the newest selection.
        for _ in range(5):
            self.app.processEvents()
            worker = self.window._preview_loader or self.window._batch_worker
            if worker is None:
                return
            self.assertTrue(worker.wait(5000))
        self.fail("Preview or batch export did not finish")

    def test_switch_row_edit_text_and_export_entire_queue(self):
        w = self.window
        w.add_batch_paths([self.first, self.second])
        self.wait_for_workers()
        self.assertEqual(w._batch_preview.path, self.first)
        self.assertTrue(w.text_input.isVisible() and w.image_view.isVisible())
        self.assertFalse(w.save_button.isVisible())
        self.assertIsNone(w._photo)
        w.text_input.setText("PHOTO")
        w.font_size.setValue(10)
        w._position_buttons["top-left"].click()
        self.assertEqual(w._overlay_bounds[:2], (12, 12))
        expected = {self.first: w._rendered_image.tobytes()}
        old_preview = w._batch_preview
        cell = w.batch_table.visualItemRect(w.batch_table.item(1, 0))
        QTest.mouseClick(w.batch_table.viewport(), Qt.MouseButton.LeftButton, pos=cell.center())
        self.wait_for_workers()
        with self.assertRaises(ValueError):
            old_preview.image.getpixel((0, 0))
        self.assertEqual(w._batch_preview.path, self.second)
        self.assertEqual(w.image_view._photo_size, (400, 600))
        self.assertEqual(w._overlay_bounds[:2], (12, 12))
        expected[self.second] = w._rendered_image.tobytes()
        w.batch_export_button.click()
        w.text_input.setText("Changed after starting")
        self.wait_for_workers()
        for source, pixels in expected.items():
            with Image.open(self.output / f"{source.stem}_N.png") as saved:
                self.assertEqual(saved.tobytes(), pixels)
                self.assertIsNotNone(saved.getbbox())

    def test_drag_on_rotated_preview_then_switch_and_export_full_size(self):
        w = self.window
        rotated = self.root / "相机方向.jpg"
        exif = Image.Exif()
        exif[274] = 6
        with Image.new("RGB", (2400, 1600), "black") as image:
            image.save(rotated, exif=exif, quality=92)
        logo = self.root / "水印.png"
        with Image.new("RGBA", (60, 40), (255, 255, 255, 224)) as image:
            image.save(logo)
        w.add_batch_paths([rotated, self.first])
        self.wait_for_workers()
        self.assertEqual(w.image_view._photo_size, (1200, 1800))
        with patch("photowatermark.app.QFileDialog.getOpenFileName", return_value=(str(logo), "")):
            w.choose_watermark_image()
        view = w.image_view
        x0, y0, x1, y1 = w._overlay_bounds
        scale = min(view.width() / 1200, view.height() / 1800)
        start = QPoint(
            round((view.width() + (x0 + x1 - 1200) * scale) / 2),
            round((view.height() + (y0 + y1 - 1800) * scale) / 2),
        )
        center = view.rect().center()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(view, center, delay=20)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=center)
        for coordinate in w._watermark_center:
            self.assertAlmostEqual(coordinate, 0.5, delta=0.01)
        w.batch_table.selectRow(1)
        self.wait_for_workers()
        self.assertEqual(w.image_view._photo_size, (600, 400))
        w.batch_export_button.click()
        self.wait_for_workers()
        for path, size in ((rotated, (2400, 1600)), (self.first, (600, 400))):
            with Image.open(self.output / f"{path.stem}_N{path.suffix}") as saved:
                self.assertEqual(saved.size, size)
                with ImageOps.exif_transpose(saved) as upright:
                    pixel = upright.getpixel((upright.width // 2, upright.height // 2))
                    self.assertGreater(pixel[0], 100)

    def test_dragged_mark_stays_inside_narrower_photo(self):
        w = self.window
        w.add_batch_paths([self.first, self.second])
        self.wait_for_workers()
        w.text_input.setText("WM")
        w.font_size.setValue(12)
        w._watermark_image = Image.new("RGBA", (100, 50), "white")
        for mode in ("text", "image"):
            w._set_mode(mode)
            w._watermark_dragged(0.91, 0.5)
            left, _, right, _ = w._overlay_bounds
            self.assertLess(right, 600)
            w.batch_table.selectRow(1)
            self.wait_for_workers()
            self.assertEqual(w._overlay_bounds[2], 400)
            self.assertEqual(w._overlay_bounds[0], 400 - (right - left))
            w.batch_table.selectRow(0)
            self.wait_for_workers()
            self.assertEqual(w._overlay_bounds[0], left)

    def test_rapid_switch_removal_bad_file_clear_and_single_photo_isolation(self):
        w = self.window
        bad = self.root / "坏图.jpg"
        bad.write_bytes(b"broken")
        w.tabs.setCurrentIndex(0)
        w.load_image(self.second)
        wait_for_single(w)
        with patch("photowatermark.workers.load_photo", wraps=load_photo) as load:
            w.add_batch_paths([self.first, bad, self.second])
            load.assert_not_called()
            w.tabs.setCurrentIndex(1)
            w.batch_table.selectRow(1)
            w.batch_table.selectRow(2)
            self.wait_for_workers()
            self.assertEqual(w._batch_preview.path, self.second)
            self.assertEqual([c.args[0] for c in load.call_args_list], [self.first, self.second])
        w.batch_table.selectRow(1)
        self.assertIsNone(w._preview)
        self.assertIsNone(w.image_view._photo_size)
        self.assertTrue(w.preview_status.text())
        w.remove_batch_selection()
        self.wait_for_workers()
        self.assertEqual(w._batch_preview.path, self.second)
        w.batch_table.selectRow(0)
        w.clear_batch_list()
        self.wait_for_workers()
        self.assertIsNone(w._preview)
        self.assertIsNone(w._batch_preview)
        self.assertFalse(w.batch_export_button.isEnabled())
        w._handle_dropped_paths([self.first])
        self.wait_for_workers()
        self.assertEqual(w._batch_preview.path, self.first)
        w.tabs.setCurrentIndex(0)
        self.assertIsNone(w._batch_preview)
        self.assertEqual(w._photo.path, self.second)
        self.assertEqual(w.image_view._photo_size, (400, 600))

    def test_invalid_watermark_blocks_both_buttons_and_batch_api(self):
        w = self.window
        w.add_batch_paths([self.first])
        self.wait_for_workers()
        w.load_image(self.second)
        wait_for_single(w)
        with patch("photowatermark.app.QMessageBox.warning") as warn, \
                patch("photowatermark.app.QFileDialog.getSaveFileName") as save:
            for mode, text, opacity, reason in (
                ("text", "", 70, "文字"), ("text", "  \u3000", 70, "文字"),
                ("text", "PHOTO", 0, "不透明度"), ("image", "PHOTO", 70, "导入"),
            ):
                w._set_mode(mode)
                w.text_input.setText(text)
                w.opacity.setValue(opacity)
                for tab, button in ((0, w.save_button), (1, w.batch_export_button)):
                    w.tabs.setCurrentIndex(tab)
                    warn.reset_mock()
                    button.click()
                    warn.assert_called_once()
                    self.assertIn(reason, warn.call_args.args[2])
                    self.assertIn(reason, w.watermark_hint.text())
                    self.assertIsNone(w._batch_worker)
            save.assert_not_called()
        for settings in (WatermarkSettings(text=""), WatermarkSettings(text="WM", opacity=0)):
            with self.assertRaises(ValueError):
                process_batch([self.first], self.output, settings=settings)
        self.assertEqual(list(self.output.iterdir()), [])
