"""Bounded preview textures. Only QImage conversion may run on a decoder thread."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace

from PIL import Image
from PySide6.QtGui import QImage, QPixmap

from .photo_io import PhotoSource
from .watermark import (
    WatermarkLayer, WatermarkSettings, build_watermark_layer, restore_orientation, upright_base,
)

PREVIEW_LIMIT = 1800
LARGE_LOGO_PIXELS = 1024 * 1024


def logo_samples(image: Image.Image) -> tuple[Image.Image, ...]:
    """Prepare at most two smaller RGBA sources once, off the GUI thread."""
    if image.width * image.height <= LARGE_LOGO_PIXELS:
        return ()
    samples = []
    source = image
    for edge in (PREVIEW_LIMIT, 800):
        if max(source.size) > edge:
            ratio = edge / max(image.size)
            size = tuple(max(1, round(n * ratio)) for n in image.size)
            source = source.resize(size, Image.Resampling.LANCZOS)
            samples.insert(0, source)
    return tuple(samples)


def _qt_image(image: Image.Image) -> QImage:
    # convertToFormat owns the pixels after the temporary Python bytes go away.
    data = image.tobytes("raw", "RGBA")
    view = QImage(data, image.width, image.height, image.width * 4, QImage.Format.Format_RGBA8888)
    return view.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def preview_background(photo: PhotoSource) -> QImage:
    """Orient and convert the limited preview once, without altering the source."""
    with upright_base(photo) as upright:
        if upright.mode == "RGBA":
            return _qt_image(upright)
        with upright.convert("RGBA") as rgba:
            return _qt_image(rgba)


def _pixmap(layer: WatermarkLayer, mode: str) -> QPixmap:
    if mode not in ("L", "CMYK"):
        return QPixmap.fromImage(_qt_image(layer.image))
    # Pillow converts the ink to the photograph's mode before pasting.
    with layer.image.convert(mode) as ink, ink.convert("RGBA") as rgba:
        with layer.image.getchannel("A") as alpha:
            rgba.putalpha(alpha)
        return QPixmap.fromImage(_qt_image(rgba))


@dataclass
class Texture:
    key: tuple
    layer: WatermarkLayer
    pixmap: QPixmap

    def fits(self, photo_size, settings):
        # Very long text is cropped to the visible slice before rasterization.
        if self.layer.size == self.layer.image.size:
            return True
        left, top, right, bottom = self.layer.bounds(photo_size, settings)
        offset = max(0, -left), max(0, -top)
        visible = (min(photo_size[0], right) - max(0, left),
                   min(photo_size[1], bottom) - max(0, top))
        return self.layer.offset == offset and self.layer.image.size == visible


class PreviewLayers:
    """Keep at most one texture per mode, independent of position and opacity."""

    def __init__(self):
        self._textures: dict[str, Texture] = {}
        self._logo = None

    def clear(self):
        for texture in self._textures.values():
            texture.layer.close()
        self._textures.clear()
        self._logo = None

    def forget_logo(self):
        cached = self._textures.pop("image", None)
        if cached:
            cached.layer.close()
        self._logo = None

    def texture(self, size: tuple[int, int], mode: str, settings: WatermarkSettings,
                samples: tuple[Image.Image, ...]) -> Texture | None:
        if settings.mode == "text":
            key = (size, mode, settings.text, settings.font_path, settings.font_index,
                   settings.font_size_percent, settings.color)
        else:
            key = (size, mode, settings.image_scale_percent, settings.rotation_degrees)
        cached = self._textures.get(settings.mode)
        same_source = settings.mode == "text" or settings.image is self._logo
        if cached and same_source and cached.key == key and cached.fits(size, settings):
            return cached

        layer = build_watermark_layer(size, replace(settings, opacity=100), preview_samples=samples)
        if layer is None:
            return None
        texture = Texture(key, layer, _pixmap(layer, mode))
        if cached:
            cached.layer.close()
        self._textures[settings.mode] = texture
        if settings.mode == "image":
            self._logo = settings.image
        return texture


def preview_snapshot(photo: PhotoSource, texture: Texture | None, settings: WatermarkSettings):
    """Materialize the current preview for pixel comparisons, never for live painting."""
    base = upright_base(photo)
    if texture is not None:
        with closing(texture.layer.with_opacity(settings.opacity)) as layer:
            layer.composite(base, settings)
    return restore_orientation(base, photo)
