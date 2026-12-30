"""Font settings survive the gap between startup and the queued catalog signal."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from photowatermark.font_picker import FontPicker
from photowatermark.fonts import FontFace, default_face


class FontRestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.default = default_face()
        self.regular = FontFace("测试字体", "Regular", self.default.path, aliases=("Test Font",))
        self.bold = FontFace("测试字体", "Bold", self.default.path, aliases=("Test Font",))
        self.missing = FontFace("失效字体", "Regular", str(Path(__file__).with_suffix(".ttf")))
        catalog = patch("photowatermark.font_picker.installed_faces",
                        return_value=(self.default, self.regular, self.bold, self.missing))
        self.scan = catalog.start()
        self.addCleanup(catalog.stop)
        self.picker = FontPicker()
        self.addCleanup(self.picker.close)
        self.addCleanup(self.picker.shutdown)

    def finish_scan(self):
        self.assertTrue(self.picker._worker.wait(5000))
        self.app.processEvents()
        self.scan.assert_called_once()

    def test_pending_selection_survives_immediate_shutdown_and_restores_exact_style(self):
        picker = self.picker
        picker.restore_face("测试字体", "Bold")
        self.assertTrue(picker.validate("Photo"))
        picker.shutdown()
        self.assertEqual(picker.saved_selection(), ("测试字体", "Bold"))
        self.finish_scan()
        self.assertEqual(picker.face, self.bold)
        self.assertEqual(picker.style_combo.currentText(), "Bold")
        self.assertIsNone(picker.validate("Photo"))

    def test_restore_defaults_cancels_pending_selection(self):
        picker = self.picker
        picker.restore_face("测试字体", "Bold")
        picker.restore_face("", "")
        self.assertIsNone(picker.validate("Photo"))
        self.finish_scan()
        self.assertEqual(picker.face, self.default)
        self.assertEqual(picker.saved_selection(), (self.default.family, self.default.style))
        self.assertTrue(picker.family.isEnabled())
        self.assertTrue(picker.style_combo.isEnabled())

    def test_restore_by_alias_and_ignore_unconfirmed_search_text(self):
        self.finish_scan()
        picker = self.picker
        picker.restore_face("test font", "Bold")
        self.assertEqual(picker.face, self.bold)
        picker.style_combo.setCurrentIndex(picker.style_combo.findText("Regular"))
        picker.family.setEditText("incomplete")
        self.assertEqual(picker.saved_selection(), ("测试字体", "Regular"))
        self.assertIn("选择字体", picker.validate("Photo"))
        self.scan.assert_called_once()

    def test_unavailable_family_weight_or_file_falls_back_with_warning(self):
        self.finish_scan()
        picker = self.picker
        for family, style in (("不存在", "Regular"), ("测试字体", "Heavy"), ("失效字体", "Regular")):
            with self.subTest(family=family, style=style):
                picker.restore_face(family, style)
                self.assertEqual(picker.face, self.default)
                self.assertIsNone(picker.validate("Photo"))
                self.assertIn("默认字体", picker.warning.text())
                self.assertIn(family, picker.warning.text())
                picker.reset_face()
                self.assertFalse(picker.warning.text())

    def test_invalid_setting_type_cancels_pending_restore(self):
        picker = self.picker
        picker.restore_face("测试字体", "Bold")
        picker.restore_face("测试字体", 700)
        self.finish_scan()
        self.assertEqual(picker.face, self.default)
        self.assertIn("默认字体", picker.warning.text())

    def test_missing_glyph_still_blocks_export_after_successful_restore(self):
        self.finish_scan()
        picker = self.picker
        picker.restore_face("测试字体", "Bold")
        self.assertIn("不支持", picker.validate("\U0010ffff"))
        self.assertEqual(picker.saved_selection(), ("测试字体", "Bold"))
