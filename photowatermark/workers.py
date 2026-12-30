"""Background photo I/O. The GUI consumes results after QThread.finished."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QThread

from .photo_io import PhotoSource, load_photo, save_photo
from .preview import PREVIEW_LIMIT, logo_samples, preview_background
from .watermark import (
    WatermarkSettings, load_watermark_image, render_watermark, watermark_validation_error,
)


class WatermarkRestoreWorker(QThread):
    """Decode saved or large logos and prepare bounded sources for interactive resizing."""

    def __init__(self, path: Path):
        super().__init__()
        self.path = path
        self.image = None
        self.samples = ()
        self.validation_error = None
        self.error = ""

    def run(self):
        try:
            self.image = load_watermark_image(self.path)
            self.validation_error = watermark_validation_error(WatermarkSettings(mode="image", image=self.image))
            if not self.validation_error:
                self.samples = logo_samples(self.image)
        except Exception as error:
            self.discard()
            self.error = str(error) or type(error).__name__

    def discard(self):
        if self.image is not None:
            self.image.close()
            self.image = None
        for sample in self.samples:
            sample.close()
        self.samples = ()


class PreviewWorker(QThread):
    """The receiver owns the preview and must close it even for stale requests."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.photo: PhotoSource | None = None
        self.background = None
        self.original_size: tuple[int, int] | None = None
        self.error = ""

    def run(self) -> None:
        try:
            self.photo = load_photo(self.path, preview_limit=PREVIEW_LIMIT)
            self.original_size = self.photo.original_size
            self.background = preview_background(self.photo)
            if self.background.isNull():
                raise ValueError("无法生成图片预览。")
        except Exception as error:
            if self.photo is not None:
                self.photo.close()
                self.photo = None
            self.error = str(error) or type(error).__name__


class SingleExportWorker(QThread):
    def __init__(
        self,
        path: Path,
        destination: Path,
        settings: WatermarkSettings,
        jpeg_quality: int | None,
    ) -> None:
        super().__init__()
        self._path = path
        self.destination = destination
        self.error = ""
        self._jpeg_quality = jpeg_quality
        # The user may replace or close the logo immediately after starting export.
        logo = settings.image if settings.mode == "image" else None
        self._settings = replace(settings, image=logo.copy() if logo is not None else None)

    def run(self) -> None:
        try:
            message = watermark_validation_error(self._settings)
            if message:
                raise ValueError(message)
            # Always reopen the original, regardless of the active preview's size.
            with (
                closing(load_photo(self._path)) as photo,
                closing(render_watermark(photo, self._settings)) as rendered,
            ):
                save_photo(photo, self.destination, image=rendered, jpeg_quality=self._jpeg_quality)
        except Exception as error:
            self.error = str(error) or type(error).__name__
        finally:
            if self._settings.image is not None:
                self._settings.image.close()
