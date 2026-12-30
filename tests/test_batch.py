import hashlib
import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from photowatermark.batch import inspect_image, process_batch
from photowatermark.watermark import WatermarkSettings, load_watermark_image
from tests.qt_helpers import isolated_window


ARTIFACTS = Path(__file__).parent / "_artifacts"
RUN_ID = uuid.uuid4().hex


class BatchProcessingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        ARTIFACTS.mkdir(exist_ok=True)

    def test_inspection_reads_dimensions_without_retaining_image(self):
        source = ARTIFACTS / f"inspect-{RUN_ID}.png"
        Image.new("RGB", (37, 29), (10, 20, 30)).save(source)

        item = inspect_image(source)
        self.assertEqual(item.size, (37, 29))
        self.assertFalse(hasattr(item, "image"))

    def test_batch_continues_after_failure_and_preserves_originals(self):
        first = ARTIFACTS / f"batch-first-{RUN_ID}.png"
        broken = ARTIFACTS / f"batch-broken-{RUN_ID}.jpg"
        last = ARTIFACTS / f"batch-last-{RUN_ID}.jpg"
        output = ARTIFACTS / f"batch-output-{RUN_ID}"
        output.mkdir()
        Image.new("RGB", (40, 30), (20, 30, 40)).save(first)
        broken.write_bytes(b"not an image")
        Image.new("RGB", (40, 30), (70, 80, 90)).save(last)
        originals = {path: _digest(path) for path in (first, broken, last)}
        progress = []

        successes, failures = process_batch(
            (first, broken, last),
            output,
            settings=WatermarkSettings(text="BATCH", opacity=80),
            suffix="_watermarked",
            on_item=progress.append,
        )

        self.assertEqual((successes, failures), (2, 1))
        self.assertEqual([item.path for item in progress], [first, broken, last])
        self.assertEqual([item.succeeded for item in progress], [True, False, True])
        self.assertEqual([item.completed for item in progress], [1, 2, 3])
        self.assertTrue((output / f"{first.stem}_watermarked.png").exists())
        self.assertTrue((output / f"{last.stem}_watermarked.jpg").exists())
        self.assertFalse((output / f"{broken.stem}_watermarked.jpg").exists())
        self.assertEqual({path: _digest(path) for path in originals}, originals)

    def test_output_format_override_keeps_chinese_base_name(self):
        source = ARTIFACTS / f"中文照片-{RUN_ID}.png"
        output = ARTIFACTS / f"format-output-{RUN_ID}"
        output.mkdir()
        Image.new("RGB", (48, 32), (80, 100, 120)).save(source)
        original_digest = _digest(source)

        result = process_batch(
            (source,),
            output,
            settings=WatermarkSettings(text="署名"),
            jpeg_quality=86,
            output_format="JPEG",
        )

        destination = output / f"{source.stem}.jpg"
        self.assertEqual(result, (1, 0))
        with Image.open(destination) as exported:
            self.assertEqual(exported.format, "JPEG")
            self.assertEqual(exported.size, (48, 32))
        self.assertEqual(_digest(source), original_digest)

    def test_processor_releases_each_photo_before_loading_the_next(self):
        paths = [ARTIFACTS / f"memory-{RUN_ID}-{index}.png" for index in range(3)]
        output = ARTIFACTS / f"memory-output-{RUN_ID}"
        output.mkdir()
        for index, path in enumerate(paths):
            Image.new("RGB", (32, 24), (index, 20, 30)).save(path)

        import photowatermark.batch as batch_module

        original_loader = batch_module.load_photo
        active_photos = 0
        max_active_photos = 0

        def tracked_load(path):
            nonlocal active_photos, max_active_photos
            photo = original_loader(path)
            active_photos += 1
            max_active_photos = max(max_active_photos, active_photos)
            original_close = photo.close

            def tracked_close():
                nonlocal active_photos
                original_close()
                active_photos -= 1

            photo.close = tracked_close
            return photo

        with patch("photowatermark.batch.load_photo", side_effect=tracked_load):
            result = process_batch(
                paths,
                output,
                settings=WatermarkSettings(text="MEMORY"),
                suffix="_out",
            )

        self.assertEqual(result, (3, 0))
        self.assertEqual(max_active_photos, 1)
        self.assertEqual(active_photos, 0)

    def test_batch_window_queue_and_background_export(self):
        first = ARTIFACTS / f"ui-batch-first-{RUN_ID}.png"
        broken = ARTIFACTS / f"ui-batch-broken-{RUN_ID}.png"
        last = ARTIFACTS / f"ui-batch-last-{RUN_ID}.png"
        output = ARTIFACTS / f"ui-batch-output-{RUN_ID}"
        output.mkdir()
        Image.new("RGB", (64, 48), (20, 30, 40)).save(first)
        broken.write_bytes(b"broken image data")
        Image.new("RGB", (64, 48), (50, 60, 70)).save(last)
        original_digest = _digest(first)

        window = isolated_window(ARTIFACTS)
        window.text_input.setText("BATCH")
        self.assertEqual(window.add_batch_paths((first, broken, last)), 3)
        self.assertEqual(window.add_batch_paths((first,)), 0)
        self.assertEqual(window.batch_table.rowCount(), 3)
        self.assertEqual(window.batch_table.item(0, 1).text(), "64 × 48")
        window._batch_output_folder = output
        window.batch_output_label.setText(str(output))
        window.batch_suffix.setText("_watermarked")
        window.start_batch_export()

        worker = window._batch_worker
        self.assertIsNotNone(worker)
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        if worker.isRunning():
            QTimer.singleShot(10000, loop.quit)
            loop.exec()
        self.app.processEvents()

        self.assertIsNone(window._batch_worker)
        self.assertIn("成功 2 张，失败 1 张", window.batch_counts.text())
        self.assertEqual(
            [window.batch_table.item(row, 2).text() for row in range(3)],
            ["成功", "失败", "成功"],
        )
        self.assertTrue((output / f"{first.stem}_watermarked.png").exists())
        self.assertTrue((output / f"{last.stem}_watermarked.png").exists())
        self.assertEqual(_digest(first), original_digest)

        window.batch_table.selectRow(1)
        window.remove_batch_selection()
        self.assertEqual(window.batch_table.rowCount(), 2)
        window.clear_batch_list()
        self.assertEqual(window.batch_table.rowCount(), 0)
        window.close()

    def test_worker_owns_watermark_snapshot_during_export(self):
        source = ARTIFACTS / f"snapshot-source-{RUN_ID}.png"
        watermark_path = ARTIFACTS / f"snapshot-watermark-{RUN_ID}.png"
        output = ARTIFACTS / f"snapshot-output-{RUN_ID}"
        output.mkdir()
        Image.new("RGB", (64, 48), (20, 30, 40)).save(source)
        Image.new("RGBA", (12, 8), (255, 255, 255, 180)).save(watermark_path)

        window = isolated_window(ARTIFACTS)
        window._watermark_image = load_watermark_image(watermark_path)
        window._set_mode("image")
        window.add_batch_paths((source,))
        window._batch_output_folder = output
        window.batch_output_label.setText(str(output))
        window.start_batch_export()

        worker = window._batch_worker
        self.assertIsNotNone(worker)
        self.assertIsNot(worker._settings.image, window._watermark_image)
        window._watermark_image.close()

        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        if worker.isRunning():
            QTimer.singleShot(10000, loop.quit)
            loop.exec()
        self.app.processEvents()

        self.assertIsNone(window._batch_worker)
        self.assertTrue((output / f"{source.stem}_N{source.suffix}").exists())
        window._watermark_image = None
        window.close()

    def test_batch_dialogs_add_multiple_files_and_recursive_folder(self):
        root = ARTIFACTS / f"folder-{RUN_ID}"
        nested = root / "nested"
        nested.mkdir(parents=True)
        first = root / "first.png"
        second = root / "second.jpg"
        third = nested / "third.png"
        Image.new("RGB", (20, 10), (1, 2, 3)).save(first)
        Image.new("RGB", (22, 11), (4, 5, 6)).save(second)
        Image.new("RGB", (24, 12), (7, 8, 9)).save(third)

        window = isolated_window(ARTIFACTS)
        with patch(
            "photowatermark.app.QFileDialog.getOpenFileNames",
            return_value=([str(first), str(second)], "Images (*.png *.jpg)"),
        ):
            window.choose_batch_images()
        self.assertEqual(window.batch_table.rowCount(), 2)

        with patch(
            "photowatermark.app.QFileDialog.getExistingDirectory",
            return_value=str(root),
        ):
            window.choose_batch_folder()
        self.assertEqual(window.batch_table.rowCount(), 3)
        self.assertIn("third.png", [window.batch_table.item(row, 0).text() for row in range(3)])
        window.close()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
