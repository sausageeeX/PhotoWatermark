import hashlib
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageOps, JpegImagePlugin

from photowatermark.watermark import WatermarkSettings, watermark_validation_error
from photowatermark.workers import PreviewWorker, SingleExportWorker


class SingleWorkerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"single-{uuid.uuid4().hex}"
        self.root.mkdir(parents=True)

    def run_worker(self, worker):
        worker.start()
        self.assertTrue(worker.wait(10000), "worker did not finish")

    def test_preview_is_bounded_but_export_uses_oriented_original_and_logo_snapshot(self):
        path = self.root / "竖向照片.jpg"
        output = self.root / "竖向照片_N.jpg"
        exif = Image.Exif()
        exif[274] = 6
        with Image.new("RGB", (2400, 1600), "black") as source:
            source.save(
                path, quality=89, subsampling=1, exif=exif,
                icc_profile=b"single-test-icc", dpi=(300, 300),
            )
        digest = hashlib.sha256(path.read_bytes()).digest()

        preview = PreviewWorker(path)
        self.run_worker(preview)
        self.assertEqual(preview.error, "")
        self.assertEqual(preview.path, path)
        with closing(preview.photo) as photo:
            self.assertEqual(preview.original_size, (2400, 1600))
            self.assertEqual(photo.size, (1800, 1200))
            self.assertEqual(photo.image.size, photo.size)
            self.assertEqual(photo.image.getexif()[274], 6)

        with closing(Image.new("RGBA", (80, 40), "white")) as logo:
            settings = WatermarkSettings(
                mode="image", image=logo, opacity=100, normalized_center=(0.25, 0.75),
            )
            export = SingleExportWorker(path, output, settings, None)
        # The GUI has now closed its logo and preview before the thread starts.
        self.run_worker(export)
        self.assertEqual(export.error, "")
        self.assertEqual(export.destination, output)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), digest)
        with Image.open(path) as source, Image.open(output) as saved:
            self.assertEqual(saved.size, source.size)
            for key in ("exif", "icc_profile", "dpi"):
                self.assertEqual(saved.info[key], source.info[key])
            self.assertEqual(saved.quantization, source.quantization)
            self.assertEqual(JpegImagePlugin.get_sampling(saved), JpegImagePlugin.get_sampling(source))
            with ImageOps.exif_transpose(saved) as shown:
                self.assertGreater(shown.getpixel((400, 1800))[0], 245)
                self.assertLess(shown.getpixel((100, 100))[0], 10)

    def test_explicit_jpeg_quality_and_original_path_protection(self):
        path = self.root / "source.jpg"
        output = self.root / "quality.jpg"
        with Image.new("RGB", (384, 96), "black") as source:
            source.save(path, quality=91, subsampling=0, dpi=(240, 240))
        original = path.read_bytes()
        with closing(Image.new("RGBA", (20, 10), "white")) as logo:
            settings = WatermarkSettings(mode="image", image=logo)
            blocked = SingleExportWorker(path, path, settings, 42)
            self.run_worker(blocked)
            self.assertTrue(blocked.error)
            export = SingleExportWorker(path, output, settings, 42)
            self.run_worker(export)
            self.assertEqual(export.error, "")
        self.assertEqual(path.read_bytes(), original)
        with Image.open(path) as source, Image.open(output) as saved:
            self.assertNotEqual(saved.quantization, source.quantization)
            self.assertEqual(JpegImagePlugin.get_sampling(saved), 0)
            self.assertEqual(saved.info["dpi"], source.info["dpi"])

    def test_unreadable_preview_reports_error_without_photo(self):
        path = self.root / "损坏.png"
        path.write_bytes(b"bad image")
        preview = PreviewWorker(path)
        self.run_worker(preview)
        self.assertTrue(preview.error)
        self.assertIsNone(preview.photo)
        self.assertIsNone(preview.original_size)

    def test_invalid_settings_rejected_before_opening_source(self):
        output = self.root / "blocked.png"
        for settings in (
            WatermarkSettings(text="  "),
            WatermarkSettings(mode="image", image=None),
            WatermarkSettings(text="sample", opacity=0),
        ):
            with self.subTest(settings=settings), patch("photowatermark.workers.load_photo") as load:
                worker = SingleExportWorker(self.root / "source.png", output, settings, None)
                self.run_worker(worker)
                self.assertEqual(worker.error, watermark_validation_error(settings))
                load.assert_not_called()
                self.assertFalse(output.exists())

    def test_existing_destination_survives_and_failed_export_releases_images(self):
        path = self.root / "source.png"
        output = self.root / "existing.png"
        with Image.new("RGB", (60, 40), "black") as image:
            image.save(path)
        output.write_bytes(b"keep")
        with closing(Image.new("RGBA", (20, 10), "white")) as logo:
            settings = WatermarkSettings(mode="image", image=logo)
            export = SingleExportWorker(path, output, settings, None)
            self.run_worker(export)
            self.assertTrue(export.error)
            self.assertEqual(output.read_bytes(), b"keep")
            with patch("photowatermark.workers.save_photo", side_effect=OSError("disk full")) as save:
                export = SingleExportWorker(path, self.root / "new.png", settings, None)
                self.run_worker(export)
                self.assertEqual(export.error, "disk full")
                original = save.call_args.args[0].image
                rendered = save.call_args.kwargs["image"]
                for released in (original, rendered, export._settings.image):
                    with self.assertRaises(ValueError):
                        released.getpixel((0, 0))
                self.assertEqual(logo.getpixel((0, 0)), (255, 255, 255, 255))
