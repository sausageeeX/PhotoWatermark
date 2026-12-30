import hashlib
import unittest
import uuid
from pathlib import Path

from PIL import Image, ImageOps, JpegImagePlugin

from photowatermark.batch import process_batch
from photowatermark.watermark import WatermarkSettings, load_watermark_image


class BatchFidelityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).parent / "_artifacts" / f"fidelity-{uuid.uuid4().hex}"
        self.root.mkdir(parents=True)

    def test_dragged_logo_preserves_display_position_and_jpeg_metadata(self):
        # Both files store landscape pixels, but the camera rotated the second shot.
        photos = {
            self.root / "横构图.jpg": ((3000, 2000), 1),
            self.root / "竖构图.jpg": ((3200, 2400), 6),
        }
        for path, (size, orientation) in photos.items():
            exif = Image.Exif()
            exif[274] = orientation
            exif[306] = "2026:12:14 10:00:00"
            with Image.new("RGB", size, "black") as photo:
                photo.save(
                    path, quality=89, subsampling=1, exif=exif,
                    icc_profile=b"batch-icc-profile", dpi=(300, 300),
                )
        original = {path: hashlib.sha256(path.read_bytes()).digest() for path in photos}
        logo_path = self.root / "署名.png"
        with Image.new("RGBA", (60, 30), (255, 255, 255, 192)) as logo:
            logo.save(logo_path)
        with load_watermark_image(logo_path) as logo:
            settings = WatermarkSettings(
                mode="image", image=logo, opacity=80, image_scale_percent=10,
                normalized_center=(0.25, 0.75),
            )
            result = process_batch(photos, self.root, settings=settings, suffix="_N", jpeg_quality=42)
        self.assertEqual(result, (2, 0))

        for path, (size, orientation) in photos.items():
            output = self.root / f"{path.stem}_N.jpg"
            with self.subTest(path=path), Image.open(path) as source, Image.open(output) as saved:
                self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), original[path])
                self.assertEqual(saved.size, size)
                self.assertEqual(saved.getexif()[274], orientation)
                for key in ("exif", "icc_profile", "dpi"):
                    self.assertEqual(saved.info[key], source.info[key])
                self.assertEqual(saved.quantization, source.quantization)
                self.assertEqual(JpegImagePlugin.get_sampling(saved), JpegImagePlugin.get_sampling(source))
                with ImageOps.exif_transpose(saved) as upright:
                    # Threshold away JPEG ringing before measuring the visible logo.
                    bounds = upright.convert("L").point(lambda p: 255 if p > 100 else 0).getbbox()
                    w, h = upright.size
                    cx, cy = w // 4, 3 * h // 4
                    dx, dy = min(w, h) // 20, min(w, h) // 40
                    self.assertEqual(bounds, (cx - dx, cy - dy, cx + dx, cy + dy))

    def test_existing_output_is_not_replaced_and_next_photo_is_exported(self):
        paths = [self.root / "first.png", self.root / "second.png"]
        with Image.new("RGB", (200, 150), "black") as photo:
            for path in paths:
                photo.save(path)
        existing = self.root / "first_N.png"
        existing.write_bytes(b"previous export")
        progress = []
        result = process_batch(
            paths, self.root, settings=WatermarkSettings(text="WM"),
            suffix="_N", on_item=progress.append,
        )
        self.assertEqual(result, (1, 1))
        self.assertEqual([item.succeeded for item in progress], [False, True])
        self.assertEqual(existing.read_bytes(), b"previous export")
        self.assertTrue((self.root / "second_N.png").is_file())


if __name__ == "__main__":
    unittest.main()
