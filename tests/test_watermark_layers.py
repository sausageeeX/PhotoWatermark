"""Layer reuse, clipping and preview snapshot parity without Qt or disk I/O."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from photowatermark.photo_io import PhotoSource
from photowatermark.watermark import (
    WatermarkSettings, build_watermark_layer, render_watermark_with_bounds,
    restore_orientation, upright_base,
)


class WatermarkLayerTests(unittest.TestCase):
    def setUp(self):
        # Use Pillow's embedded face, independent of the Windows font catalog.
        self.font = ImageFont.load_default(size=24)
        loader = patch("photowatermark.watermark._load_font", return_value=self.font)
        self.load_font = loader.start()
        self.addCleanup(loader.stop)

    def test_empty_or_hidden_marks_need_no_layer(self):
        for settings in (
            WatermarkSettings(text="  "),
            WatermarkSettings(opacity=0),
            WatermarkSettings(mode="image", image=None),
        ):
            self.assertIsNone(build_watermark_layer((400, 300), settings))
        self.load_font.assert_not_called()

    def test_drag_reuses_pixels_and_does_not_own_the_source_logo(self):
        size = (480, 320)
        with closing(Image.new("RGBA", (80, 40), (255, 0, 0, 180))) as logo:
            settings = WatermarkSettings(mode="image", image=logo, margin_percent=10, opacity=50)
            with closing(build_watermark_layer(size, settings)) as layer:
                self.assertEqual(layer.offset, (0, 0))
                self.assertEqual(layer.size, (80, 40))
                self.assertEqual(layer.bounds(size, settings), (368, 248, 448, 288))
                moved = replace(settings, normalized_center=(0.02, 0.01))
                with Image.new("RGB", size, "black") as base:
                    self.assertEqual(layer.composite(base, moved), (0, 0, 80, 40))
                    self.assertEqual(base.getpixel((0, 0)), (90, 0, 0))
                    self.assertEqual(base.getpixel((368, 248)), (0, 0, 0))
            self.assertEqual(logo.getpixel((0, 0)), (255, 0, 0, 180))
            with self.assertRaises(ValueError):
                layer.image.getpixel((0, 0))

    def test_clipped_layer_only_keeps_visible_pixels_and_preserves_logical_bounds(self):
        size = (152, 80)
        text = "\n".join(["ABCDE 0123456789 " * 4] * 6)
        with Image.new("L", (1, 1)) as probe:
            x0, y0, x1, y1 = ImageDraw.Draw(probe).textbbox((0, 0), text, font=self.font)
        width, height = x1 - x0, y1 - y0
        self.assertGreater(width, size[0])
        self.assertGreater(height, size[1])

        for position, left, top in (
            ("top-left", 8, 8),
            ("center", (size[0] - width) // 2, (size[1] - height) // 2),
            ("bottom-right", size[0] - width - 8, size[1] - height - 8),
        ):
            settings = WatermarkSettings(text=text, margin_percent=10, position=position)
            with self.subTest(position=position), closing(build_watermark_layer(size, settings)) as layer:
                self.assertEqual(layer.size, (width, height))
                self.assertEqual(layer.offset, (max(-left, 0), max(-top, 0)))
                visible = (
                    min(size[0], left + width) - max(0, left),
                    min(size[1], top + height) - max(0, top),
                )
                self.assertEqual(layer.image.size, visible)
                with Image.new("RGB", size, "black") as actual, actual.copy() as expected:
                    # Draw directly on the whole photo as an independent clipping reference.
                    ImageDraw.Draw(expected).text(
                        (left - x0, top - y0), text, font=self.font, fill="white",
                    )
                    bounds = layer.composite(actual, settings)
                    self.assertEqual(bounds, (left, top, left + width, top + height))
                    self.assertEqual(actual.tobytes(), expected.tobytes())

    def test_cached_opacity_matches_drawing_at_export_opacity(self):
        size = (360, 240)
        with Image.new("RGBA", (50, 40), (82, 31, 142, 207)) as logo:
            for mode in ("text", "image"):
                settings = WatermarkSettings(
                    mode=mode, text="Type AV", image=logo, rotation_degrees=27, color="#132abc",
                )
                with closing(build_watermark_layer(size, settings)) as layer:
                    original = layer.image.tobytes()
                    for opacity in (1, 17, 50, 73, 100):
                        adjusted = replace(settings, opacity=opacity)
                        with (
                            self.subTest(mode=mode, opacity=opacity),
                            closing(layer.with_opacity(opacity)) as snapshot,
                            closing(build_watermark_layer(size, adjusted)) as direct,
                        ):
                            self.assertEqual(snapshot.image.tobytes(), direct.image.tobytes())
                    self.assertEqual(layer.image.tobytes(), original)

    def test_exif_snapshot_matches_render_without_mutating_the_photo(self):
        exif = Image.Exif()
        exif[274] = 6
        with Image.new("RGB", (384, 240), "#152050") as source:
            source.info["exif"] = exif.tobytes()
            original = source.tobytes()
            photo = PhotoSource(Path("photo.jpg"), source, "JPEG", source.size,
                                source.info["exif"], None, None, None, None)
            settings = WatermarkSettings(text="Logo", normalized_center=(0.3, 0.7))
            result = render_watermark_with_bounds(photo, settings)
            with closing(result.image), closing(upright_base(photo)) as base:
                self.assertEqual(base.size, (240, 384))
                with closing(build_watermark_layer(base.size, settings)) as layer:
                    self.assertEqual(layer.composite(base, settings), result.bounds)
                with closing(restore_orientation(base, photo)) as snapshot:
                    self.assertEqual(snapshot.size, source.size)
                    self.assertEqual(snapshot.info, source.info)
                    self.assertEqual(snapshot.tobytes(), result.image.tobytes())
            self.assertEqual(source.tobytes(), original)
