from pathlib import Path
from uuid import uuid4

from PySide6.QtWidgets import QApplication

from photowatermark.app import PhotoWatermarkWindow
from photowatermark.preferences import PreferencesStore


def isolated_window(root: Path) -> PhotoWatermarkWindow:
    """Isolate settings before startup so no test loads or changes user preferences."""
    path = root / f"settings-{uuid4().hex}.ini"
    return PhotoWatermarkWindow(preferences=PreferencesStore(path))


def wait_for_single(window):
    """Deliver queued finished signals after all requested single-photo operations."""
    for _ in range(6):
        QApplication.processEvents()
        worker = window._single_loader or window._single_export
        if worker is None:
            return
        if not worker.wait(10000):
            break
    raise AssertionError("Timed out waiting for the photo worker")
