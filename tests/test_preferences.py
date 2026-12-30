"""Exercise complete editor lifecycles with a private QSettings store per test."""

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from photowatermark.app import PhotoWatermarkWindow
from photowatermark.fonts import default_face
from photowatermark.preferences import PreferencesStore
from tests.qt_helpers import wait_for_single


class PreferencesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"prefs-{uuid4().hex}"
        self.output = self.root / "导出"
        self.output.mkdir(parents=True)
        self.ini = self.root / "settings.ini"
        self.source = self.root / "不记住这张照片.jpg"
        self.mark = self.root / "图章.png"
        with Image.new("RGB", (640, 400), "#202022") as photo:
            photo.save(self.source)
        with Image.new("RGBA", (100, 60), (241, 201, 194, 140)) as logo:
            logo.save(self.mark)

    def start(self, *, wait=True, legacy_path=None):
        store = PreferencesStore(self.ini, legacy_path=legacy_path)
        w = PhotoWatermarkWindow(preferences=store)
        self.addCleanup(lambda: w.close() if not w._closing else None)
        w.show()
        if wait:
            self.finish_loading(w)
        return w

    def finish_loading(self, w):
        self.assertTrue(w.font_picker._worker.wait(5000))
        if w._logo_loader:
            self.assertTrue(w._logo_loader.wait(5000))
        self.app.processEvents()

    def test_initial_defaults_edits_close_and_reopen(self):
        w = self.start()
        self.assertTrue(w.mode_text_button.isChecked())
        self.assertEqual((w.text_input.text(), w.opacity.value()), ("© 署名", 100))
        self.assertTrue(w.preserve_jpeg.isChecked())
        self.assertFalse(self.ini.exists())
        w.text_input.setText("© 夜景 2026")
        w.font_size.setValue(6.25)
        w.opacity.setValue(81)
        w.margin.setValue(7)
        w._position_buttons["top-center"].click()
        with patch("photowatermark.app.QColorDialog.getColor", return_value=QColor("#bac401")):
            w.color_button.click()
        w.load_image(self.source)
        wait_for_single(w)
        w.output_format.setCurrentIndex(w.output_format.findData("JPEG"))
        w.preserve_jpeg.setChecked(False)
        w.jpeg_quality.setValue(82)
        w.batch_suffix.setText("_已签名")
        w.add_batch_paths([self.source])
        with patch("photowatermark.app.QFileDialog.getExistingDirectory", return_value=str(self.output)):
            w.choose_batch_output_folder()
        with patch("photowatermark.app.QFileDialog.getOpenFileName", return_value=(str(self.mark), "")):
            w.choose_watermark_image()
        w.image_scale.setValue(13.75)
        w.image_rotation.setValue(-30)
        w.opacity.setValue(39)
        expected = w._rendered_image.tobytes()
        self.assertTrue(w.close())

        values = PreferencesStore(self.ini).read()
        self.assertNotIn(self.source.name, json.dumps(values, ensure_ascii=False))
        w = self.start()
        self.assertIsNone(w._photo)
        self.assertEqual(w.batch_table.rowCount(), 0)
        self.assertTrue(w.image_view._empty)
        self.assertTrue(w.mode_image_button.isChecked())
        self.assertEqual(w.recent_watermarks.currentData(), str(self.mark))
        self.assertEqual(w._watermark_image.getpixel((1, 1)), (241, 201, 194, 140))
        self.assertEqual((w.image_scale.value(), w.image_rotation.value(), w.opacity.value()), (13.75, -30, 39))
        self.assertEqual((w._import_folder, w._batch_output_folder), (self.root, self.output))
        self.assertEqual(w.batch_suffix.text(), "_已签名")
        self.assertEqual(w.output_format.currentData(), "JPEG")
        self.assertFalse(w.preserve_jpeg.isChecked())
        self.assertEqual(w.jpeg_quality.value(), 82)
        self.assertTrue(w._position_buttons["top-center"].isChecked())
        self.assertEqual(w.margin.value(), 7)
        w.load_image(self.source)
        wait_for_single(w)
        self.assertEqual(w._rendered_image.tobytes(), expected)
        self.assertTrue(w.jpeg_quality.isEnabled())
        w.mode_text_button.click()
        self.assertEqual((w.text_input.text(), w.font_size.value()), ("© 夜景 2026", 6.25))
        self.assertEqual((w.opacity.value(), w._color), (81, "#bac401"))
        self.assertIsNotNone(w._export_settings())

    def test_reset_keeps_open_photos_and_saves_immediately(self):
        w = self.start()
        defaults = w._preference_values()
        w.load_image(self.source)
        wait_for_single(w)
        w.add_batch_paths([self.source])
        w._set_output_folder(self.output)
        w.text_input.setText("custom")
        w._open_logo(self.mark)
        w._watermark_dragged(0.1, 0.4)
        w.preserve_jpeg.setChecked(False)
        w.image_scale.setValue(55)
        w.opacity.setValue(46)
        w.reset_settings_button.click()
        self.assertEqual(w._preference_values(), defaults)
        self.assertEqual(PreferencesStore(self.ini).read(), defaults)
        self.assertIsNone(w._watermark_image)
        self.assertEqual(w.recent_watermarks.count(), 0)
        self.assertEqual(w._photo.path, self.source)
        self.assertEqual(w.batch_table.rowCount(), 1)
        self.assertFalse(w.batch_export_button.isEnabled())
        self.assertTrue(self.mark.exists() and self.source.exists())
        w.close()
        self.assertEqual(self.start()._preference_values(), defaults)

    def test_no_writes_on_preview_and_one_write_per_burst_then_close(self):
        w = self.start()
        with patch.object(w._preferences, "save", wraps=w._preferences.save) as save:
            for i in range(90):
                w.opacity.setValue(i)
            save.assert_not_called()
            QTest.qWait(700)
            save.assert_called_once()
            self.assertEqual(PreferencesStore(self.ini).read()["text_opacity"], 89)
            w.tabs.setCurrentIndex(1)
            w.tabs.setCurrentIndex(0)
            w._flush_preferences()
            save.assert_called_once()
            w.text_input.clear()
            w.opacity.setValue(0)
            w.close()
            self.assertEqual(save.call_count, 2)
        w = self.start()
        self.assertEqual((w.text_input.text(), w.opacity.value()), ("", 0))
        with patch("photowatermark.app.QMessageBox.warning"):
            self.assertIsNone(w._export_settings())

    def test_last_import_survives_immediate_close_and_respects_reset_during_decode(self):
        w = self.start()
        w.load_image(self.source)
        w.close()
        w = self.start()
        self.assertEqual(w._import_folder, self.source.parent)
        w.load_image(self.source)
        w.reset_settings_button.click()
        wait_for_single(w)
        self.assertIsNone(w._import_folder)
        self.assertEqual(w._photo.path, self.source)
        w.close()
        self.assertEqual(PreferencesStore(self.ini).read()["import_folder"], "")

    def test_restore_last_dialog_locations_and_custom_center(self):
        w = self.start()
        nested = self.root / "相册" / "活动"
        nested.mkdir(parents=True)
        with Image.new("RGB", (300, 200)) as photo:
            photo.save(nested / "照片.png")
        with patch("photowatermark.app.QFileDialog.getExistingDirectory", return_value=str(nested.parent)):
            w.choose_batch_folder()
        w._set_output_folder(self.output)
        w._watermark_dragged(0.17, 0.71)
        w.close()
        w = self.start()
        self.assertEqual(w._watermark_center, (0.17, 0.71))
        self.assertEqual(w.position_name.text(), "自定义")
        with patch("photowatermark.app.QFileDialog.getOpenFileName", return_value=("", "")) as single, \
                patch("photowatermark.app.QFileDialog.getOpenFileNames", return_value=([], "")) as batch, \
                patch("photowatermark.app.QFileDialog.getExistingDirectory", return_value="") as folder:
            w.choose_image()
            w.choose_batch_images()
            w.choose_batch_folder()
            for dialog in (single, batch, folder):
                self.assertEqual(dialog.call_args.args[2], str(nested.parent))
            w.choose_batch_output_folder()
            self.assertEqual(folder.call_args.args[2], str(self.output))
        w.load_image(self.source)
        wait_for_single(w)
        with patch("photowatermark.app.QFileDialog.getSaveFileName", return_value=("", "")) as save:
            w.choose_save_path()
            self.assertEqual(Path(save.call_args.args[2]).parent, self.output)

    def test_invalid_fields_missing_directories_font_and_logo(self):
        missing = str(self.root / "不存在")
        PreferencesStore(self.ini).save(dict(
            mode="image", text="保留", watermark_path=missing, import_folder=missing,
            output_folder=missing, recent_watermarks=[missing, str(self.mark)],
            position=["bad"], font_family="MissingFont-12345", font_style="Heavy",
            jpeg_quality=1234, text_opacity="73", color="bad", preserve_jpeg="false",
        ))
        w = self.start()
        self.assertEqual(w.text_input.text(), "保留")
        self.assertEqual(w.font_picker.face, default_face())
        self.assertIn("默认字体", w.font_picker.warning.text())
        self.assertEqual((w._position, w._color, w.jpeg_quality.value()), ("bottom-right", "#ffffff", 95))
        self.assertTrue(w.preserve_jpeg.isChecked())
        self.assertIsNone(w._import_folder)
        self.assertIsNone(w._batch_output_folder)
        self.assertIn("重新导入", w.watermark_hint.text())
        self.assertEqual(w.recent_watermarks.count(), 1)
        self.assertEqual(w.recent_watermarks.currentIndex(), -1)
        with patch("photowatermark.app.QMessageBox.warning"):
            self.assertIsNone(w._export_settings())
        w._load_recent_watermark(0)
        self.assertIsNotNone(w._export_settings())

    def test_corrupt_logo_and_reset_during_background_restore(self):
        corrupt = self.root / "损坏.png"
        corrupt.write_bytes(b"bad")
        store = PreferencesStore(self.ini)
        store.save({"mode": "image", "watermark_path": str(corrupt)})
        w = self.start()
        self.assertIn("无法读取", w.watermark_hint.text())
        self.assertIsNone(w._watermark_image)
        w.close()
        store.save({"mode": "image", "watermark_path": str(self.mark)})
        w = self.start(wait=False)
        w.reset_settings_button.click()
        self.finish_loading(w)
        self.assertIsNone(w._watermark_image)
        self.assertEqual(w._mode, "text")
        self.assertEqual(store.read()["watermark_path"], "")

    def test_broken_snapshot_and_write_failure(self):
        settings = QSettings(str(self.ini), QSettings.Format.IniFormat)
        settings.setValue(PreferencesStore.KEY, '{"mode":')
        settings.sync()
        w = self.start()
        self.assertIn("损坏", w.settings_warning.text())
        self.assertEqual(w.text_input.text(), "© 署名")
        with patch.object(w._preferences, "save", side_effect=OSError("无法写入")):
            w.text_input.setText("新签名")
            w._flush_preferences()
            self.assertIn("无法写入", w.settings_warning.text())
        w.close()
        w = self.start()
        self.assertTrue(w.settings_warning.isHidden())
        self.assertEqual(w.text_input.text(), "新签名")

    def test_one_time_legacy_migration_and_no_reimport_after_reset(self):
        legacy = self.root / "old.jsonl"
        raw = b'\xff\n' + json.dumps(dict(output_folder=str(self.output), recent_watermarks=[str(self.mark)],
                                         mode="image", text="忽略")).encode()
        legacy.write_bytes(raw)
        w = self.start(legacy_path=legacy)
        self.assertEqual(w._mode, "text")
        self.assertEqual(w.recent_watermarks.count(), 1)
        self.assertIsNone(w._watermark_image)
        w.close()
        self.assertEqual(PreferencesStore(self.ini).read()["output_folder"], str(self.output))
        w = self.start(legacy_path=legacy)
        w.reset_settings_button.click()
        w.close()
        w = self.start(legacy_path=legacy)
        self.assertEqual(w.recent_watermarks.count(), 0)
        self.assertIsNone(w._batch_output_folder)
        self.assertEqual(legacy.read_bytes(), raw)

    def test_fixed_native_user_scope_independent_of_executable(self):
        # Observe production constructor arguments without opening the real registry.
        with patch("photowatermark.preferences.QSettings") as factory:
            factory.Format = QSettings.Format
            factory.Scope = QSettings.Scope
            PreferencesStore()
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", "updated.exe"):
                PreferencesStore()
            self.assertEqual(factory.call_count, 2)
            for call in factory.call_args_list:
                self.assertEqual(call.args, (QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                                             "PhotoWatermark", "PhotoWatermark"))
