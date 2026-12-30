"""User-facing checks for the shared inspector, fonts and async desktop workflow."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.qt_helpers import isolated_window, wait_for_single


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"studio-{uuid4().hex}"
        self.root.mkdir(parents=True)
        self.source = self.root / "照片.png"
        with Image.new("RGB", (800, 480), "#1c2229") as photo:
            photo.save(self.source)
        w = self.window = isolated_window(self.root)
        self.addCleanup(w.close)
        w.show()
        self.assertTrue(w.font_picker._worker.wait(5000))
        self.app.processEvents()

    def test_empty_canvas_click_import_and_mode_defaults(self):
        w = self.window
        self.assertTrue(w.image_view._empty)
        with patch("photowatermark.app.QFileDialog.getOpenFileName", return_value=(str(self.source), "")):
            QTest.mouseClick(w.image_view, Qt.MouseButton.LeftButton, pos=w.image_view.rect().center())
        wait_for_single(w)
        self.assertEqual(w._photo.path, self.source)
        self.assertFalse(w.image_view._empty)
        self.assertEqual(w._settings().text, "© 署名")
        self.assertEqual(w._settings().opacity, 100)
        self.assertEqual(w._settings().font_size_percent, 5)
        self.assertEqual(w._settings().margin_percent, 3)
        w.opacity.setValue(80)
        w.mode_image_button.click()
        self.assertEqual(w._settings().opacity, 70)
        self.assertEqual(w._settings().image_scale_percent, 25)
        w.mode_text_button.click()
        self.assertEqual(w._settings().opacity, 80)
        w.tabs.setCurrentIndex(1)
        with patch("photowatermark.app.QFileDialog.getOpenFileNames", return_value=([str(self.source)], "")):
            QTest.mouseClick(w.image_view, Qt.MouseButton.LeftButton, pos=w.image_view.rect().center())
        self.assertEqual(w.batch_table.rowCount(), 1)

    def test_family_search_style_and_exact_export_in_both_modes(self):
        w = self.window
        w.load_image(self.source)
        wait_for_single(w)
        picker = w.font_picker
        self.assertGreater(picker.family.count(), 1)
        if picker.family.findText("Microsoft YaHei UI") < 0:
            self.skipTest("Microsoft YaHei UI not installed")
        edit = picker.family.lineEdit()
        edit.setFocus()
        edit.selectAll()
        QTest.keyClicks(edit, "microsoft yahei ui")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(picker.face.family, "Microsoft YaHei UI")
        self.assertGreater(picker.face.index, 0)
        normal = w._rendered_image.tobytes()
        bold = picker.style_combo.findText("Bold")
        self.assertGreaterEqual(bold, 0)
        picker.style_combo.setCurrentIndex(bold)
        self.assertEqual(picker.face.style, "Bold")
        self.assertEqual(w._settings().font_index, picker.face.index)
        self.assertEqual(w._settings().font_path, picker.face.path)
        expected = w._rendered_image.tobytes()
        self.assertNotEqual(normal, expected)
        single = self.root / "单张.png"
        with patch("photowatermark.app.QFileDialog.getSaveFileName", return_value=(str(single), "")):
            w.save_button.click()
        wait_for_single(w)
        w.tabs.setCurrentIndex(1)
        w.add_batch_paths([self.source])
        self.assertTrue(w._preview_loader.wait(5000))
        self.app.processEvents()
        self.assertEqual(w._rendered_image.tobytes(), expected)
        w.batch_export_button.click()
        self.assertTrue(w._batch_worker.wait(5000))
        self.app.processEvents()
        for path in (single, self.root / "照片_N.png"):
            with Image.open(path) as image:
                self.assertEqual(image.tobytes(), expected)

    def test_incomplete_or_unsupported_font_blocks_export_until_explicit_reset(self):
        w = self.window
        w.load_image(self.source)
        wait_for_single(w)
        picker = w.font_picker
        original = picker.face
        with patch("photowatermark.app.QMessageBox.warning") as warning, \
                patch("photowatermark.app.QFileDialog.getSaveFileName") as save:
            picker.family.setEditText("not-a-real-family")
            w.choose_save_path()
            self.assertIn("选择字体", warning.call_args.args[-1])
            picker.retry.click()
            if picker.family.findText("Arial") >= 0:
                picker.family.setCurrentIndex(picker.family.findText("Arial"))
                self.assertIn("不支持", picker.warning.text())
                self.assertIsNone(w._overlay_bounds)
                w.choose_save_path()
                self.assertIn("不支持", warning.call_args.args[-1])
                picker.retry.click()
            save.assert_not_called()
        self.assertEqual(picker.face, original)
        self.assertIsNotNone(w._overlay_bounds)
        self.assertIsNone(picker.validate("© 署名"))

    def test_inspector_fits_and_export_remains_reachable(self):
        w = self.window
        for width, height in ((1320, 840), (1024, 650), (880, 560), (1280, 720)):
            w.resize(width, height)
            for page in (0, 1):
                w.tabs.setCurrentIndex(page)
                for mode in (w.mode_text_button, w.mode_image_button):
                    mode.click()
                    self.app.processEvents()
                    self.assertEqual(w.control_scroll.horizontalScrollBar().maximum(), 0)
                    self.assertGreaterEqual(w.image_view.width(), 192)
                    button = w.batch_export_button if page else w.save_button
                    self.assertTrue(button.isVisible())
                    self.assertLessEqual(button.mapTo(w, button.rect().bottomRight()).y(), w.height())
                    self.assertFalse(w.tabs.geometry().intersects(w.batch_add_files_button.geometry())
                                     if page else w.tabs.geometry().intersects(w.open_button.geometry()))

    def test_superseded_single_decode_never_replaces_latest(self):
        w = self.window
        newest = self.root / "新照片.jpg"
        with Image.new("RGB", (2400, 3600), "black") as photo:
            photo.save(newest)
        w.load_image(self.source)
        w.load_image(newest)
        wait_for_single(w)
        self.assertEqual(w._photo.path, newest)
        self.assertEqual(w._photo.size, (1200, 1800))
        self.assertEqual(w._photo.original_size, (2400, 3600))
        with patch("photowatermark.workers.load_photo") as load:
            w.opacity.setValue(33)
            w.font_size.setValue(6)
            w._position_buttons["top-left"].click()
            self.assertEqual(w._overlay_bounds[:2], (36, 36))
            load.assert_not_called()
