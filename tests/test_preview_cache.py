"""Check hot-path work counts and invalidation, independent of machine speed."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, ImageDraw
from PySide6.QtCore import QEvent, QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from photowatermark import preview
from photowatermark.watermark import load_watermark_image, render_watermark_with_bounds
from tests.benchmark_preview import send
from tests.qt_helpers import isolated_window, wait_for_single


class PreviewCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"cache-{uuid4().hex}"
        self.root.mkdir(parents=True)
        self.source = self.root / "预览.png"
        self.logo = self.root / "透明.png"
        with Image.new("RGB", (960, 640), "#152935") as source:
            source.save(self.source)
        with Image.new("RGBA", (260, 112)) as logo:
            ImageDraw.Draw(logo).ellipse((5, 5, 100, 100), fill="#ffaabbcc")
            logo.save(self.logo)
        self.w = isolated_window(self.root)
        self.addCleanup(self.w.close)
        self.w.show()
        self.assertTrue(self.w.font_picker._worker.wait(5000))
        self.w.load_image(self.source)
        wait_for_single(self.w)
        self.app.processEvents()

    def test_mouse_bursts_reuse_background_and_both_textures(self):
        w = self.w
        view = w.image_view
        w._open_logo(self.logo)
        self.app.processEvents()
        fitted = view._fitted
        self.assertIsNotNone(fitted)
        with (
            patch("photowatermark.preview.build_watermark_layer") as build,
            patch("photowatermark.preview._qt_image") as convert,
            patch("photowatermark.workers.load_photo") as load,
            patch("photowatermark.app.preview_snapshot") as snapshot,
            patch.object(w._preferences, "save") as save,
        ):
            for mode in ("text", "image"):
                w._set_mode(mode)
                w._position_changed("center")
                with patch.object(w.font_picker, "validate") as validate:
                    send(view, QEvent.Type.MouseButtonPress, view._mark_rect().center())
                    self.assertTrue(view._dragging)
                    for i in range(100):
                        pos = view._photo_rect().center() + QPointF(i-45, i-65)
                        send(view, QEvent.Type.MouseMove, pos)
                        if i%10 == 0:
                            self.app.processEvents()
                    end = view._photo_rect().center()
                    send(view, QEvent.Type.MouseButtonRelease, end)
                    self.assertAlmostEqual(w._watermark_center[0], .5)
                    self.assertAlmostEqual(w._watermark_center[1], .5)
                    for value in range(1, 25):
                        w.margin.setValue(value)
                        w.opacity.setValue(value)
                    for anchor in w._position_buttons.values():
                        anchor.click()
                    self.app.processEvents()
                    validate.assert_not_called()
                self.assertIs(view._fitted, fitted)
            for operation in (build, convert, load, snapshot, save):
                operation.assert_not_called()

    def test_appearance_and_resize_invalidate_only_their_own_cache(self):
        w = self.w
        base, fitted = w._preview, w.image_view._fitted
        with patch("photowatermark.preview.build_watermark_layer", wraps=preview.build_watermark_layer) as build:
            w.text_input.setText("© 山海")
            w.font_size.setValue(8)
            self.assertEqual(build.call_count, 2)
            w._open_logo(self.logo)
            w.image_scale.setValue(42)
            w.image_rotation.setValue(33)
            self.assertEqual(build.call_count, 5)
            for i in range(10):
                w._set_mode("text" if i % 2 else "image")
            self.app.processEvents()
            self.assertIs(fitted, w.image_view._fitted)
            w.resize(964, 610)
            self.app.processEvents()
            QTest.qWait(160)
            self.assertIsNotNone(w.image_view._fitted)
            self.assertIsNot(w.image_view._fitted, fitted)
            self.assertIs(w._preview, base)
            self.assertEqual(build.call_count, 5)
            self.assertLessEqual(len(w._layers._textures), 2)

    def test_pausing_mid_drag_does_not_write_settings(self):
        w = self.w
        view = w.image_view
        end = view._photo_rect().center()
        with patch.object(w._preferences, "save", wraps=w._preferences.save) as save:
            send(view, QEvent.Type.MouseButtonPress, view._mark_rect().center())
            send(view, QEvent.Type.MouseMove, end)
            QTest.qWait(650)
            save.assert_not_called()
            send(view, QEvent.Type.MouseButtonRelease, end)
            QTest.qWait(650)
            save.assert_called_once()
            self.assertEqual(save.call_args.args[0]["center"], list(w._watermark_center))

    def test_clipped_text_and_zero_opacity_do_not_leave_stale_pixels(self):
        w = self.w
        w.text_input.setText("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        w.font_size.setValue(24)
        for anchor in ("top-left", "bottom-right", "center"):
            w._position_changed(anchor)
            rendered = render_watermark_with_bounds(w._photo, w._settings())
            with rendered.image, w._rendered_image as actual:
                self.assertEqual(actual.tobytes(), rendered.image.tobytes())
        w.opacity.setValue(0)
        self.assertIsNone(w.image_view._overlay)
        self.assertIsNone(w._overlay_bounds)
        w.opacity.setValue(80)
        self.assertIsNotNone(w.image_view._overlay)
        w.tabs.setCurrentIndex(1)
        self.assertIsNone(w.image_view._base)
        self.assertIsNone(w.image_view._fitted)
        self.assertFalse(w._layers._textures)

    def test_large_logos_skip_superseded_loads_and_preserve_original_geometry(self):
        w = self.w
        files = [self.root / f"{i}.png" for i in range(3)]
        for index, path in enumerate(files):
            with Image.new("RGBA", (2101+index, 897), "#ffaa0080") as mark:
                mark.save(path)
        with patch("photowatermark.workers.load_watermark_image", wraps=load_watermark_image) as load:
            for path in files:
                w._open_logo(path)
            self.assertIsNone(w.image_view._overlay)
            for _ in range(2):
                self.assertTrue(w._logo_loader.wait(10000))
                self.app.processEvents()
            self.assertEqual([call.args[0] for call in load.call_args_list], [files[0], files[-1]])
        self.assertIsNone(w._logo_loader)
        self.assertEqual(w._settings().image.size, (2103, 897))
        self.assertEqual([max(s.size) for s in w._logo_samples], [800, 1800])
        w.image_rotation.setValue(28)
        w.image_scale.setValue(32)
        rendered = render_watermark_with_bounds(w._photo, w._export_settings())
        with rendered.image:
            self.assertEqual(w._overlay_bounds, rendered.bounds)
        with patch.object(w._watermark_image, "resize") as full_resize:
            for i in range(10, 25):
                w.image_scale.setValue(i)
            full_resize.assert_not_called()
        w.reset_settings_button.click()
        self.assertFalse(w._logo_samples)
        self.assertNotIn("image", w._layers._textures)
