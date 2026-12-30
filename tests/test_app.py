import hashlib
import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, JpegImagePlugin
from PySide6.QtWidgets import QApplication

from photowatermark.photo_io import load_photo, save_photo
from tests.qt_helpers import isolated_window, wait_for_single


ARTIFACTS = Path(__file__).parent / "_artifacts"
RUN_ID = uuid.uuid4().hex


class PhotoWatermarkWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_load_preview_and_save_png(self):
        ARTIFACTS.mkdir(exist_ok=True)
        source = ARTIFACTS / f"source-{RUN_ID}.png"
        output = ARTIFACTS / f"copy-{RUN_ID}.png"
        Image.new("RGB", (24, 16), (12, 100, 220)).save(source)

        window = isolated_window(ARTIFACTS)
        window.load_image(source)
        wait_for_single(window)
        self.assertTrue(window.save_button.isEnabled())
        self.assertFalse(window._preview.isNull())

        save_photo(window._photo, output)
        with Image.open(output) as saved:
            self.assertEqual(saved.size, (24, 16))
            self.assertEqual(saved.getpixel((0, 0)), (12, 100, 220))

        window.close()

    def test_load_jpeg_and_save_jpeg(self):
        ARTIFACTS.mkdir(exist_ok=True)
        source = ARTIFACTS / f"source-{RUN_ID}.jpg"
        output = ARTIFACTS / f"copy-{RUN_ID}.jpg"
        _make_metadata_jpeg(source)
        original_digest = _digest(source)

        window = isolated_window(ARTIFACTS)
        window.load_image(source)
        wait_for_single(window)
        self.assertEqual(window._preview.size().width(), 24)
        self.assertEqual(window._preview.size().height(), 32)
        save_photo(window._photo, output)
        with Image.open(output) as saved:
            self.assertEqual(saved.format, "JPEG")
            self.assertEqual(saved.size, (32, 24))
            self.assertEqual(saved.getexif().get(274), 6)
            self.assertEqual(saved.info["icc_profile"], b"test-icc-profile")
            self.assertAlmostEqual(saved.info["dpi"][0], 300, delta=1)
            self.assertAlmostEqual(saved.info["dpi"][1], 300, delta=1)
            self.assertEqual(saved.quantization, window._photo.jpeg_quantization)
            self.assertEqual(
                JpegImagePlugin.get_sampling(saved), window._photo.jpeg_subsampling
            )
        self.assertEqual(_digest(source), original_digest)
        self.assertEqual(source.read_bytes(), output.read_bytes())

        window.close()

    def test_edited_export_retains_metadata_and_rejects_resize_or_overwrite(self):
        ARTIFACTS.mkdir(exist_ok=True)
        source = ARTIFACTS / f"edited-source-{RUN_ID}.jpg"
        output = ARTIFACTS / f"edited-copy-{RUN_ID}.jpg"
        _make_metadata_jpeg(source)
        original_digest = _digest(source)
        photo = load_photo(source)
        changed = photo.image.copy()
        ImageDraw.Draw(changed).point((0, 0), fill=(255, 0, 0))

        save_photo(photo, output, image=changed)
        with Image.open(output) as saved:
            self.assertEqual(saved.size, photo.size)
            self.assertEqual(saved.getexif().get(274), 6)
            self.assertEqual(saved.info["icc_profile"], b"test-icc-profile")
            self.assertAlmostEqual(saved.info["dpi"][0], 300, delta=1)
            self.assertAlmostEqual(saved.info["dpi"][1], 300, delta=1)
            self.assertEqual(saved.quantization, photo.jpeg_quantization)
            self.assertEqual(JpegImagePlugin.get_sampling(saved), photo.jpeg_subsampling)

        self.assertEqual(_digest(source), original_digest)
        self.assertNotEqual(_digest(source), _digest(output))

        quality_output = ARTIFACTS / f"quality-{RUN_ID}.jpg"
        save_photo(photo, quality_output, image=changed, jpeg_quality=75)
        with Image.open(quality_output) as quality_saved:
            self.assertNotEqual(quality_saved.quantization, photo.jpeg_quantization)
            self.assertEqual(
                JpegImagePlugin.get_sampling(quality_saved), photo.jpeg_subsampling
            )

        wrong_size = photo.image.resize((16, 12))
        rejected_output = ARTIFACTS / f"rejected-resize-{RUN_ID}.jpg"
        with self.assertRaises(ValueError):
            save_photo(photo, rejected_output, image=wrong_size)
        self.assertFalse(rejected_output.exists())

        scaled_output = ARTIFACTS / f"scaled-{RUN_ID}.jpg"
        save_photo(photo, scaled_output, image=wrong_size, allow_resize=True)
        with Image.open(scaled_output) as scaled:
            self.assertEqual(scaled.size, (16, 12))

        with self.assertRaises(ValueError):
            save_photo(photo, source)
        with self.assertRaises(FileExistsError):
            save_photo(photo, output)
        self.assertEqual(_digest(source), original_digest)

    def test_controls_update_watermark_preview(self):
        ARTIFACTS.mkdir(exist_ok=True)
        source = ARTIFACTS / f"controls-{RUN_ID}.png"
        Image.new("RGB", (320, 240), (20, 30, 40)).save(source)
        window = isolated_window(ARTIFACTS)
        window.load_image(source)
        wait_for_single(window)
        baseline = window._photo.image.tobytes()
        self.assertNotEqual(window._rendered_image.tobytes(), baseline)

        window.text_input.setText("SAMPLE")
        self.assertNotEqual(window._rendered_image.tobytes(), baseline)
        window.opacity.setValue(0)
        self.assertEqual(window._rendered_image.tobytes(), baseline)
        for position, button in window._position_buttons.items():
            window._position_changed(position)
            self.assertTrue(button.isChecked())
            self.assertEqual(sum(item.isChecked() for item in window._position_buttons.values()), 1)

        window.close()

    def test_single_export_format_selection_keeps_metadata_and_chinese_name(self):
        ARTIFACTS.mkdir(exist_ok=True)
        source = ARTIFACTS / f"單張來源-{RUN_ID}.jpg"
        requested = ARTIFACTS / f"署名輸出-{RUN_ID}.jpg"
        expected = requested.with_suffix(".png")
        _make_metadata_jpeg(source)
        original_digest = _digest(source)

        window = isolated_window(ARTIFACTS)
        window.load_image(source)
        wait_for_single(window)
        window.text_input.setText("攝影作品署名")
        window.output_format.setCurrentIndex(window.output_format.findData("PNG"))
        with patch(
            "photowatermark.app.QFileDialog.getSaveFileName",
            return_value=(str(requested), "Images (*.jpg *.jpeg *.png)"),
        ):
            window.choose_save_path()
            wait_for_single(window)

        self.assertTrue(expected.exists())
        self.assertEqual(_digest(source), original_digest)
        with Image.open(expected) as saved:
            self.assertEqual(saved.format, "PNG")
            self.assertEqual(saved.size, (32, 24))
            self.assertEqual(saved.getexif().get(274), 6)
            self.assertEqual(saved.info["icc_profile"], b"test-icc-profile")
            self.assertAlmostEqual(saved.info["dpi"][0], 300, delta=1)
            self.assertAlmostEqual(saved.info["dpi"][1], 300, delta=1)
        window.close()

    def test_single_save_dialog_defaults_to_n_suffix(self):
        ARTIFACTS.mkdir(exist_ok=True)
        source = ARTIFACTS / f"相对尺寸来源-{RUN_ID}.jpg"
        _make_metadata_jpeg(source)
        window = isolated_window(ARTIFACTS)
        window.load_image(source)
        wait_for_single(window)
        window.text_input.setText("Sample")

        with patch(
            "photowatermark.app.QFileDialog.getSaveFileName",
            return_value=("", "Images (*.jpg *.jpeg *.png)"),
        ) as save_dialog:
            window.choose_save_path()
            wait_for_single(window)

        initial_path = Path(save_dialog.call_args.args[2])
        self.assertEqual(initial_path.name, f"{source.stem}_N.jpg")
        window.close()


def _make_metadata_jpeg(path: Path) -> None:
    exif = Image.Exif()
    exif[274] = 6
    exif[306] = "2025:01:02 03:04:05"
    image = Image.new("RGB", (32, 24), (30, 90, 160))
    image.save(
        path,
        format="JPEG",
        quality=87,
        subsampling=2,
        exif=exif,
        icc_profile=b"test-icc-profile",
        dpi=(300, 300),
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
