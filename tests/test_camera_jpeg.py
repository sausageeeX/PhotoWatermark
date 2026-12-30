"""A camera JPG can contain a full-size JPEG followed by an MPF thumbnail."""

from contextlib import closing
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, JpegImagePlugin, MpoImagePlugin

from photowatermark.batch import inspect_image, process_batch
from photowatermark.photo_io import load_photo, save_photo
from photowatermark.watermark import WatermarkSettings, load_watermark_image
from photowatermark.workers import PreviewWorker


class CameraJpegTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"mpf-{uuid4().hex}"
        self.root.mkdir(parents=True)
        self.source = self.root / "相机原片.JPG"

    def make_photo(self, size=(720, 480)):
        exif = Image.Exif()
        exif[274] = 6
        exif[271] = "TEST"
        with Image.new("RGB", size, "#183d51") as primary, Image.new("RGB", (96, 64), "red") as thumb:
            primary.save(self.source, format="MPO", save_all=True, append_images=[thumb],
                         exif=exif, icc_profile=b"camera-icc", dpi=(350, 350),
                         quality=91, subsampling=1)
        with Image.open(self.source) as raw:
            self.assertEqual((raw.format, raw.n_frames), ("MPO", 2))
            self.tables = raw.quantization
            self.info = {key: raw.info[key] for key in ("exif", "icc_profile", "dpi")}

    def test_60mp_header_and_oriented_preview_use_primary(self):
        self.make_photo((9504, 6336))
        with patch.object(MpoImagePlugin.MpoImageFile, "load", side_effect=AssertionError):
            item = inspect_image(self.source)
            self.assertIsNone(item.inspection_error)
            self.assertEqual(item.size, (9504, 6336))
        worker = PreviewWorker(self.source)
        worker.start()
        self.assertTrue(worker.wait(20000))
        self.assertFalse(worker.error, worker.error)
        with closing(worker.photo) as photo:
            self.assertEqual(photo.format, "JPEG")
            self.assertEqual(photo.original_size, item.size)
            self.assertEqual(photo.size, (1800, 1200))
            self.assertEqual(worker.background.size().toTuple(), (1200, 1800))
            self.assertLess(photo.image.getpixel((10, 10))[0], 50)
            self.assertEqual(photo.jpeg_quantization, self.tables)
            self.assertEqual(photo.jpeg_subsampling, 1)

    def test_copy_and_watermarked_output_preserve_original_and_jpeg_options(self):
        self.make_photo()
        original = self.source.read_bytes()
        exact = self.root / "copy.jpg"
        with closing(load_photo(self.source)) as photo:
            save_photo(photo, exact)
        self.assertEqual(exact.read_bytes(), original)
        settings = WatermarkSettings(text="TEST")
        for keep in (True, False):
            suffix = "_keep" if keep else "_quality"
            self.assertEqual(process_batch(
                [self.source], self.root, settings=settings, suffix=suffix,
                jpeg_quality=54, preserve_jpeg_parameters=keep,
            ), (1, 0))
            output = self.root / (self.source.stem + suffix + ".JPG")
            with Image.open(output) as saved:
                self.assertEqual((saved.format, saved.size), ("JPEG", (720, 480)))
                self.assertEqual(JpegImagePlugin.get_sampling(saved), 1)
                self.assertEqual(saved.quantization == self.tables, keep)
                for key, value in self.info.items():
                    self.assertEqual(saved.info[key], value)
        self.assertEqual(self.source.read_bytes(), original)

    def test_camera_jpeg_is_also_usable_as_image_watermark(self):
        self.make_photo()
        with load_watermark_image(self.source) as logo:
            self.assertEqual((logo.mode, logo.size), ("RGBA", (720, 480)))
            self.assertLess(logo.getpixel((10, 10))[0], 50)

    def test_wrong_extension_does_not_bypass_format_validation(self):
        with Image.new("RGB", (24, 16)) as img:
            img.save(self.source, format="BMP")
        self.assertIn("BMP", inspect_image(self.source).inspection_error)
        with self.assertRaisesRegex(ValueError, "BMP"):
            load_photo(self.source)
