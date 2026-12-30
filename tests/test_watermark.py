import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from photowatermark.fonts import FontFace, default_face
from photowatermark.photo_io import load_photo
from photowatermark.watermark import (
    POSITIONS,
    WatermarkSettings,
    render_watermark,
    render_watermark_preview,
    render_watermark_with_bounds,
)


ARTIFACTS = Path(__file__).parent / "_artifacts"
RUN_ID = uuid.uuid4().hex


class WatermarkRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        ARTIFACTS.mkdir(exist_ok=True)

    def test_nine_positions_and_zero_opacity(self):
        path = ARTIFACTS / f"positions-{RUN_ID}.png"
        Image.new("RGB", (360, 240), (20, 30, 40)).save(path)
        photo = load_photo(path)

        unchanged = render_watermark(
            photo, WatermarkSettings(text="X", opacity=0)
        )
        self.assertEqual(unchanged.tobytes(), photo.image.tobytes())

        for position, (horizontal, vertical) in POSITIONS.items():
            result = render_watermark(
                photo,
                WatermarkSettings(
                    text="X",
                    font_size_percent=10,
                    opacity=100,
                    position=position,
                    margin_percent=8,
                ),
            )
            self.assertEqual(result.size, photo.size)
            bounds = ImageChops.difference(photo.image, result).getbbox()
            self.assertIsNotNone(bounds, position)
            left, top, right, bottom = bounds
            center_x = (left + right) / 2
            center_y = (top + bottom) / 2
            self.assertEqual(
                _third(center_x, photo.size[0], ("left", "center", "right")),
                horizontal,
                position,
            )
            self.assertEqual(
                _third(center_y, photo.size[1], ("top", "center", "bottom")),
                vertical,
                position,
            )

    def test_type_and_margin_scale_with_resolution(self):
        small_path = ARTIFACTS / f"small-{RUN_ID}.png"
        large_path = ARTIFACTS / f"large-{RUN_ID}.png"
        Image.new("RGB", (320, 240), (20, 30, 40)).save(small_path)
        Image.new("RGB", (640, 480), (20, 30, 40)).save(large_path)
        settings = WatermarkSettings(
            text="WM", font_size_percent=10, opacity=100, position="top-left", margin_percent=10
        )
        small = render_watermark(load_photo(small_path), settings)
        large = render_watermark(load_photo(large_path), settings)
        small_bounds = ImageChops.difference(
            Image.new("RGB", small.size, (20, 30, 40)), small
        ).getbbox()
        large_bounds = ImageChops.difference(
            Image.new("RGB", large.size, (20, 30, 40)), large
        ).getbbox()
        self.assertEqual(small.size, (320, 240))
        self.assertEqual(large.size, (640, 480))
        self.assertAlmostEqual(large_bounds[2] / small_bounds[2], 2.0, delta=0.25)
        self.assertAlmostEqual(large_bounds[0] / small_bounds[0], 2.0, delta=0.25)

    def test_exif_orientation_positions_watermark_on_displayed_photo(self):
        path = ARTIFACTS / f"oriented-{RUN_ID}.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (120, 80), (20, 30, 40)).save(path, exif=exif)
        photo = load_photo(path)
        rendered = render_watermark(
            photo,
            WatermarkSettings(
                text="X", font_size_percent=10, opacity=100, position="top-left"
            ),
        )

        self.assertEqual(rendered.size, photo.size)
        upright_original = ImageOps.exif_transpose(photo.image)
        upright_output = ImageOps.exif_transpose(rendered)
        bounds = ImageChops.difference(upright_original, upright_output).getbbox()
        self.assertIsNotNone(bounds)
        self.assertLess(bounds[0] + bounds[2], upright_output.width)
        self.assertLess(bounds[1] + bounds[3], upright_output.height)

    def test_exact_ttc_face_and_short_edge_size_in_preview_and_export(self):
        path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyh.ttc"
        if not path.is_file():
            self.skipTest("Microsoft YaHei collection is not installed")
        source = ARTIFACTS / f"font-face-{RUN_ID}.png"
        Image.new("RGB", (480, 960), "black").save(source)
        photo = load_photo(source)
        self.addCleanup(photo.close)
        settings = WatermarkSettings(
            font_path=str(path), font_index=1, font_size_percent=10,
            position="top-left", margin_percent=5,
        )
        preview = render_watermark_preview(photo, settings, max_dimension=480)
        exported = render_watermark_with_bounds(photo, settings)
        for result, short_edge in ((preview, 240), (exported, 480)):
            with self.subTest(edge=short_edge), result.image as actual:
                # Compare to Pillow drawing the second face directly, independent of app layout.
                font = ImageFont.FreeTypeFont(str(path), size=short_edge // 10, index=1)
                margin = short_edge // 20
                left, top, right, bottom = font.getbbox(settings.text)
                self.assertEqual(
                    result.bounds, (margin, margin, margin + right - left, margin + bottom - top)
                )
                with Image.new("RGB", actual.size, "black") as expected:
                    ImageDraw.Draw(expected).text(
                        (margin - left, margin - top), settings.text, fill="white", font=font
                    )
                    self.assertIsNone(ImageChops.difference(expected, actual).getbbox())
        self.assertIsNone(photo.image.getbbox())

    def test_missing_font_or_invalid_face_does_not_substitute_another_font(self):
        source = ARTIFACTS / f"bad-font-{RUN_ID}.png"
        Image.new("RGB", (240, 120)).save(source)
        photo = load_photo(source)
        self.addCleanup(photo.close)
        # Even a matching basename in the system font directory must not be used.
        path = default_face().path
        missing = ARTIFACTS / RUN_ID / Path(path).name
        for filename, index in ((str(missing), 0), (str(source), 0), (path, -1), (path, 9999)):
            with self.subTest(file=filename, index=index), self.assertRaisesRegex(ValueError, "字体"):
                render_watermark(photo, WatermarkSettings(font_path=filename, font_index=index))
        with patch("photowatermark.watermark.default_face", return_value=FontFace("", "", "")):
            with self.assertRaisesRegex(ValueError, "默认字体"):
                render_watermark(photo, WatermarkSettings())


def _third(value: float, extent: int, labels: tuple[str, str, str]) -> str:
    if value < extent / 3:
        return labels[0]
    if value > extent * 2 / 3:
        return labels[2]
    return labels[1]


if __name__ == "__main__":
    unittest.main()
