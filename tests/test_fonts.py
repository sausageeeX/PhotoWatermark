import os
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import ImageFont

from photowatermark import fonts


@unittest.skipUnless(os.name == "nt", "Requires Windows installed fonts")
class InstalledFontTests(unittest.TestCase):
    def test_default_is_readable_and_cached_without_catalog_scan(self):
        fonts.default_face.cache_clear()
        with patch.object(fonts, "installed_faces", side_effect=AssertionError):
            face = fonts.default_face()
        self.assertTrue(Path(face.path).is_file())
        self.assertIs(face, fonts.default_face())
        if (Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc").exists():
            self.assertEqual(face.family, "微软雅黑")
            self.assertIn("Microsoft YaHei", face.aliases)
            self.assertIsNone(fonts.font_error(face, "© 署名 Photo 2026"))

    def test_installed_catalog_distinguishes_ttc_faces_and_weights(self):
        faces = fonts.installed_faces()
        self.assertIs(faces, fonts.installed_faces())
        self.assertTrue(faces)
        by_label = {(face.family, face.style): face for face in faces}
        self.assertEqual(len(by_label), len(faces))
        if not (Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc").exists():
            self.skipTest("Microsoft YaHei collection is not installed")
        regular = by_label["微软雅黑", "Regular"]
        ui = next(face for face in faces if face.path == regular.path and face.index == 1)
        self.assertEqual(regular.path, ui.path)
        self.assertNotEqual(regular.index, ui.index)
        for face in (regular, ui, by_label["微软雅黑", "Bold"]):
            actual = ImageFont.FreeTypeFont(face.path, size=32, index=face.index)
            family, style = actual.getname()
            self.assertIn(family, (face.family, *face.aliases))
            self.assertEqual(style, face.style)
            self.assertIsNone(fonts.font_error(face, "© 署名"))

    def test_user_registered_opentype_font_keeps_its_file_and_style(self):
        import winreg

        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
        except FileNotFoundError:
            self.skipTest("No user fonts installed")
        with key:
            values = (winreg.EnumValue(key, i)[1] for i in range(winreg.QueryInfoKey(key)[1]))
            paths = [Path(v) for v in values if isinstance(v, str) and v.lower().endswith(".otf")]
        path = next((path for path in paths if path.is_absolute() and path.is_file()), None)
        if path is None:
            self.skipTest("No user-installed OTF file available")
        face = next(f for f in fonts.installed_faces() if Path(f.path) == path)
        actual = ImageFont.FreeTypeFont(face.path, size=32, index=face.index)
        self.assertEqual(actual.getname()[1], face.style)

    def test_missing_chars_invalid_index_and_missing_file_are_explicit(self):
        face = fonts.default_face()
        self.assertIn("不支持", fonts.font_error(face, "\U0010ffff"))
        bad_index = fonts.FontFace("无效索引", "Regular", face.path, 9999)
        self.assertIn("无法读取", fonts.font_error(bad_index, "©"))
        missing = fonts.FontFace("丢失字体", "Regular", str(Path(__file__).with_suffix(".ttf")))
        self.assertIn("无法读取", fonts.font_error(missing, "©"))

    def test_latin_font_reports_missing_chinese_without_fallback(self):
        face = next(
            (f for f in fonts.installed_faces() if (f.family, f.style) == ("Arial", "Regular")),
            None,
        )
        if face is None:
            self.skipTest("Arial is not installed")
        self.assertIsNone(fonts.font_error(face, "© Photo 2026"))
        self.assertIn("署名", fonts.font_error(face, "© 署名"))
        with patch.object(ImageFont, "FreeTypeFont", side_effect=AssertionError):
            self.assertIsNone(fonts.font_error(face, "© Photo 2026"))
        with patch.object(fonts, "_table", side_effect=AssertionError):
            self.assertIsNone(fonts.font_error(face, "Other text"))

    def test_empty_glyph_mapped_by_a_font_is_not_accepted_as_visible(self):
        face = fonts.default_face()
        with patch.object(ImageFont.FreeTypeFont, "getmask") as mask:
            mask.return_value.getbbox.return_value = None
            self.assertIn("不支持", fonts.font_error(face, "© 署名 2027"))
