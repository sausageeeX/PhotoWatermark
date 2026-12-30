import unittest

from PIL import Image

from photowatermark.watermark import WatermarkSettings, watermark_validation_error


class WatermarkValidationTests(unittest.TestCase):
    def test_default_is_a_visible_signature(self):
        settings = WatermarkSettings()
        self.assertEqual(settings.text, "© 署名")
        self.assertEqual(settings.opacity, 100)
        self.assertEqual(settings.font_index, 0)
        self.assertIsNone(watermark_validation_error(settings))

    def test_text_requires_non_blank_content_even_after_using_an_image(self):
        with Image.new("RGBA", (2, 2), "white") as logo:
            for text in ("", "   ", "\t\n\u3000"):
                with self.subTest(text=text):
                    settings = WatermarkSettings(text=text, image=logo)
                    self.assertIn("水印文字", watermark_validation_error(settings))
        self.assertIsNone(watermark_validation_error(WatermarkSettings(text=" 署名 ")))

    def test_image_requires_loaded_visible_pixels_even_after_using_text(self):
        missing = WatermarkSettings(mode="image", text="署名")
        self.assertIn("导入", watermark_validation_error(missing))
        with Image.new("RGBA", (2, 2), (255, 255, 255, 0)) as logo:
            settings = WatermarkSettings(mode="image", image=logo)
            self.assertIn("完全透明", watermark_validation_error(settings))
            logo.putpixel((1, 1), (0, 0, 0, 128))
            self.assertIsNone(watermark_validation_error(settings))
            self.assertEqual(logo.getpixel((1, 1)), (0, 0, 0, 128))

    def test_zero_opacity_rejected_in_both_modes(self):
        with Image.new("RGB", (2, 2), "black") as logo:
            for mode in ("text", "image"):
                with self.subTest(mode=mode):
                    options = dict(mode=mode, text="署名", image=logo)
                    hidden = WatermarkSettings(**options, opacity=0)
                    visible = WatermarkSettings(**options, opacity=1)
                    self.assertIn("不透明度为 0%", watermark_validation_error(hidden))
                    self.assertIsNone(watermark_validation_error(visible))
