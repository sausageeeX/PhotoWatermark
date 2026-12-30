"""Compare actual canvas pixels and exported JPEG pixels at camera resolution."""

import hashlib
import os
from pathlib import Path
import unittest
from uuid import uuid4

from PIL import Image, ImageDraw, ImageOps, JpegImagePlugin
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.qt_helpers import isolated_window


def _frame(canvas, photo):
    """Size and offset of a fitted photo, including any letterboxing."""
    width, height = canvas
    scale = min(width / photo[0], height / photo[1])
    w, h = photo[0] * scale, photo[1] * scale
    return (width - w) / 2, (height - h) / 2, w, h


def _visible_bounds(channel):
    # All photos are black. Ignore JPEG ringing, dark canvas and antialiased fringes.
    with channel.point(lambda p: 255 if p >= 80 else 0) as mask:
        return mask.getbbox()


class PreviewAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"alignment-{uuid4().hex}"
        self.output = self.root / "输出"
        self.output.mkdir(parents=True)
        self.photos = [
            (self.root / "横图.jpg", (6000, 4000), 1),
            (self.root / "竖图.jpg", (7008, 4672), 6),
        ]
        self.originals = {}
        for path, size, orientation in self.photos:
            exif = Image.Exif()
            exif[274] = orientation
            with Image.new("RGB", size, "black") as photo:
                photo.save(path, quality=93, subsampling=1, exif=exif,
                           dpi=(300, 300), icc_profile=b"alignment-icc")
            self.originals[path] = hashlib.sha256(path.read_bytes()).digest()

        w = self.window = isolated_window(self.root)
        self.addCleanup(w.close)
        w.resize(1350, 870)
        w.show()
        w.tabs.setCurrentIndex(1)
        w._set_output_folder(self.output)
        w.add_batch_paths([p for p, _, _ in self.photos])
        self.wait_for_io()

    def wait_for_io(self):
        for _ in range(5):
            self.app.processEvents()
            worker = self.window._preview_loader or self.window._batch_worker
            if worker is None:
                return
            self.assertTrue(worker.wait(30000))
        self.fail("Preview or batch export did not finish")

    def drag_to(self, target):
        view = self.window.image_view
        left, top, width, height = _frame(view.size().toTuple(), view._photo_size)
        point = QPoint(round(left + target[0] * width), round(top + target[1] * height))
        start = view._mark_rect().center().toPoint()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(view, point)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        center = self.window._settings().normalized_center
        self.assertIsNotNone(center)
        for actual, requested, extent in zip(center, target, (width, height)):
            self.assertAlmostEqual(actual, requested, delta=1.5 / extent)
        return center

    def capture(self, row, center):
        w = self.window
        path, size, orientation = self.photos[row]
        w.batch_table.selectRow(row)
        self.wait_for_io()
        self.assertEqual(w._batch_preview.path, path)
        display = size if orientation == 1 else size[::-1]
        preview = w.image_view._photo_size
        self.assertEqual(preview, (1800, 1200) if orientation == 1 else (1200, 1800))
        x0, y0, x1, y1 = w._overlay_bounds
        self.assertAlmostEqual((x0 + x1) / 2, center[0] * preview[0], delta=0.51)
        self.assertAlmostEqual((y0 + y1) / 2, center[1] * preview[1], delta=0.51)

        # Measure the painted layer, not just the drag rectangle. QImage dimensions
        # are device pixels and can differ from the logical widget dimensions.
        # Offscreen QTest may coalesce repeated moves to the same corner.
        # Leave the canvas so the resize handle is not mistaken for logo pixels.
        self.app.sendEvent(w.image_view, QEvent(QEvent.Type.Leave))
        shot = w.image_view.grab().toImage().convertToFormat(QImage.Format.Format_Grayscale8)
        dimensions = shot.width(), shot.height()
        with Image.frombytes("L", dimensions, shot.constBits().tobytes(),
                             "raw", "L", shot.bytesPerLine()) as canvas:
            bounds = _visible_bounds(canvas)
        self.assertIsNotNone(bounds)
        return bounds, _frame(dimensions, display)

    def check_export(self, row, mode, center, capture):
        source, size, orientation = self.photos[row]
        output = self.output / f"{source.stem}_{mode}.jpg"
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), self.originals[source])
        with Image.open(source) as original, Image.open(output) as saved:
            self.assertEqual(saved.size, size)
            self.assertEqual(saved.getexif()[274], orientation)
            for key in ("exif", "icc_profile", "dpi"):
                self.assertEqual(saved.info[key], original.info[key])
            self.assertEqual(saved.quantization, original.quantization)
            self.assertEqual(JpegImagePlugin.get_sampling(saved), JpegImagePlugin.get_sampling(original))
            # Rotate a single channel to avoid a second full-resolution RGB copy.
            with saved.getchannel("R") as red:
                ImageOps.exif_transpose(red, in_place=True)
                self.assertEqual(red.size, size if orientation == 1 else size[::-1])
                box = _visible_bounds(red)
                self.assertIsNotNone(box)
                left, top, right, bottom = box
                if mode == "image":
                    self.assertAlmostEqual(right - left, min(size) * 0.19, delta=1)
                    self.assertAlmostEqual(bottom - top, min(size) * 0.19 * 0.6, delta=1)
                    mid = (top + bottom) // 2
                    self.assertLess(red.getpixel(((left + right) // 2, mid)), 10)
                    self.assertAlmostEqual(red.getpixel((left + 20, mid)), 159, delta=4)

                pixels, (dx, dy, width, height) = capture
                # Text has side bearings and size-dependent hinting. Allow three
                # displayed pixels for text and two for the resampled PNG.
                tolerance = 3 if mode == "text" else 2
                for axis, (offset, extent) in enumerate(((dx, width), (dy, height))):
                    start, end = box[axis::2]
                    scale = extent / red.size[axis]
                    self.assertAlmostEqual((start + end) * scale / 2, center[axis] * extent,
                                           delta=tolerance)
                    lo, hi = pixels[axis::2]
                    self.assertAlmostEqual(lo, offset + start * scale, delta=tolerance)
                    self.assertAlmostEqual(hi, offset + end * scale, delta=tolerance)
                    self.assertAlmostEqual(hi - lo, (end - start) * scale, delta=tolerance)

    def test_drag_switch_resize_and_export_both_watermarks(self):
        w = self.window
        w.text_input.setText("W88W")
        w.font_size.setValue(8.5)
        logo = self.root / "透明水印.png"
        with Image.new("RGBA", (160, 96), (255, 255, 255, 192)) as mark:
            ImageDraw.Draw(mark).rectangle((40, 24, 119, 71), fill=(0, 0, 0, 0))
            mark.save(logo)
        cases = (
            ("text", (0.31, 0.68), (0, 1), (1210, 760)),
            ("image", (0.69, 0.28), (1, 0), (1350, 870)),
        )
        for mode, target, order, window_size in cases:
            if mode == "image":
                w._open_logo(logo)
                w.image_scale.setValue(19)
                w.opacity.setValue(83)
            w.batch_suffix.setText(f"_{mode}")
            self.app.processEvents()
            center = self.drag_to(target)
            w.resize(*window_size)
            captures = {row: self.capture(row, center) for row in order}
            w.batch_export_button.click()
            self.wait_for_io()
            for row in order:
                with self.subTest(mode=mode, path=self.photos[row][0].name):
                    self.check_export(row, mode, center, captures[row])
