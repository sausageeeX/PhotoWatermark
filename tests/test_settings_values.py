import unittest

from photowatermark.settings_values import normalized_settings, valid_suffix
from photowatermark.watermark import POSITIONS


class SettingsValueTests(unittest.TestCase):
    def test_defaults_are_complete_and_ignore_unknown_keys(self):
        expected = {
            "mode": "text", "text": "© 署名", "font_family": "", "font_style": "",
            "font_size": 5.0, "image_scale": 25.0, "image_rotation": 0,
            "watermark_path": "", "import_folder": "", "output_folder": "",
            "recent_watermarks": [], "text_opacity": 100, "image_opacity": 70,
            "color": "#ffffff", "position": "bottom-right", "center": None,
            "margin": 3, "output_format": "source", "jpeg_quality": 95,
            "preserve_jpeg": True, "batch_suffix": "_N",
        }
        for raw in ({}, {"unknown": True}, None, ["bad"]):
            self.assertEqual(normalized_settings(raw), expected)

    def test_valid_values_include_empty_text_and_zero_opacity(self):
        raw = {
            "mode": "image", "text": "", "font_family": "测试字体", "font_style": "Bold",
            "font_size": 0.5, "image_scale": 100, "image_rotation": -180,
            "watermark_path": "未挂载的照片盘/签名.png", "import_folder": "照片",
            "output_folder": "导出", "recent_watermarks": ["签名.png", "Logo.jpg"],
            "text_opacity": 0, "image_opacity": 0, "color": "#aA01fE",
            "position": "top-left", "center": [0, 1], "margin": 25,
            "output_format": "JPEG", "jpeg_quality": 1, "preserve_jpeg": False,
            "batch_suffix": "",
        }
        restored = normalized_settings(raw)
        self.assertEqual(restored, raw)
        self.assertIsInstance(restored["image_scale"], float)
        self.assertIsNot(restored["center"], raw["center"])
        self.assertIsNot(restored["recent_watermarks"], raw["recent_watermarks"])
        for position in POSITIONS:
            self.assertEqual(normalized_settings({"position": position})["position"], position)

    def test_corrupt_fields_do_not_reset_valid_neighbors(self):
        raw = {
            "mode": ["image"], "text": "© 摄影师 📷", "font_family": "bad\ud800",
            "font_style": "Regular", "font_size": 31, "image_scale": 0.5,
            "image_rotation": -181, "watermark_path": "a\0b", "import_folder": 5,
            "output_folder": [], "recent_watermarks": "a.png", "text_opacity": -1,
            "image_opacity": 101, "color": "#12345g", "position": {},
            "center": [0.5, 1.1], "margin": 26, "output_format": "PNG",
            "jpeg_quality": 0, "preserve_jpeg": "false", "batch_suffix": "bad/",
        }
        expected = normalized_settings({})
        expected.update(text="© 摄影师 📷", font_style="Regular", output_format="PNG")
        self.assertEqual(normalized_settings(raw), expected)

    def test_numeric_fields_reject_coercion_nonfinite_and_overflow(self):
        defaults = normalized_settings({})
        keys = ("font_size", "image_scale", "image_rotation", "margin",
                "text_opacity", "image_opacity", "jpeg_quality")
        for value in (True, "12", 10**1000, float("nan"), float("inf"), None, {}):
            raw = dict.fromkeys(keys, value)
            raw["center"] = [value, 0.75]
            self.assertEqual(normalized_settings(raw), defaults)
        for center in ([1], [0, 1, 0], (0, 1), "01", [-0.1, 0.5]):
            self.assertIsNone(normalized_settings({"center": center})["center"])
        self.assertEqual(normalized_settings({"image_rotation": 12.5}), defaults)
        self.assertEqual(normalized_settings({"preserve_jpeg": 0}), defaults)

    def test_recent_paths_filter_bad_entries_and_keep_first_eight(self):
        names = [f"{index}.png" for index in range(10)]
        raw = {"recent_watermarks": [None, "", " ", "bad\0name", [], *names]}
        self.assertEqual(normalized_settings(raw)["recent_watermarks"], names[:8])

    def test_suffix_uses_same_rules_for_restore_and_export(self):
        for suffix in ("", "_N", "_副本 1", ".signed"):
            self.assertTrue(valid_suffix(suffix))
            self.assertEqual(normalized_settings({"batch_suffix": suffix})["batch_suffix"], suffix)
        for suffix in [*'<>:"/\\|?*', "_bad ", "_bad.", "a\tb", "\udfff", None, 4]:
            self.assertFalse(valid_suffix(suffix))
            self.assertEqual(normalized_settings({"batch_suffix": suffix})["batch_suffix"], "_N")
