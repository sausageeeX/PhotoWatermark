"""Shared short-edge watermark layout and compositing for preview and export."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from .fonts import default_face
from .photo_io import PhotoSource, select_primary_image


POSITIONS = {
    "top-left": ("left", "top"),
    "top-center": ("center", "top"),
    "top-right": ("right", "top"),
    "middle-left": ("left", "center"),
    "center": ("center", "center"),
    "middle-right": ("right", "center"),
    "bottom-left": ("left", "bottom"),
    "bottom-center": ("center", "bottom"),
    "bottom-right": ("right", "bottom"),
}


@dataclass(frozen=True)
class WatermarkSettings:
    mode: str = "text"
    text: str = "© 署名"
    font_path: str | None = None
    font_index: int = 0
    font_size_percent: float = 5.0
    opacity: int = 100
    color: str = "#ffffff"
    position: str = "bottom-right"
    margin_percent: float = 3.0
    image: Image.Image | None = None
    image_scale_percent: float = 25.0
    rotation_degrees: int = 0
    normalized_center: tuple[float, float] | None = None


def watermark_validation_error(settings: WatermarkSettings) -> str | None:
    """Validate the active watermark for export while allowing incomplete previews."""
    if settings.opacity <= 0:
        return "水印不透明度为 0%，请调高不透明度后再导出。"
    if settings.mode == "text":
        if not settings.text.strip():
            return "请先输入水印文字，不能只输入空格。"
    elif settings.mode == "image":
        image = settings.image
        if image is None:
            return "请先导入 PNG 或 JPG 图片水印。"
        # Transparent pixels can contain RGB values. Only alpha determines visibility.
        if "A" in image.getbands() and image.getbbox(alpha_only=True) is None:
            return "水印图片完全透明，请换一张可见的水印图片。"
    else:
        return "水印模式无效，请选择文字或图片水印。"
    return None


@dataclass
class WatermarkRender:
    image: Image.Image
    bounds: tuple[int, int, int, int] | None


@dataclass
class WatermarkLayer:
    """A reusable RGBA mark, separate from the photograph it will be drawn on."""

    image: Image.Image
    size: tuple[int, int]
    # Oversized text stores just its visible pixels. Rebuild it when it moves.
    offset: tuple[int, int] = (0, 0)
    _is_text: bool = False

    def bounds(
        self, photo_size: tuple[int, int], settings: WatermarkSettings
    ) -> tuple[int, int, int, int]:
        x, y = _watermark_origin(photo_size, self.size, settings)
        return x, y, x + self.size[0], y + self.size[1]

    def composite(
        self, base: Image.Image, settings: WatermarkSettings
    ) -> tuple[int, int, int, int]:
        """Place the already opacity-adjusted layer on an upright image in place."""
        bounds = self.bounds(base.size, settings)
        _composite_overlay(base, self.image, bounds[0] + self.offset[0], bounds[1] + self.offset[1])
        return bounds

    def with_opacity(self, opacity: int) -> WatermarkLayer:
        """Make a snapshot from a full-opacity layer without modifying the cache."""
        image = self.image.copy()
        _apply_opacity(image, opacity, self._is_text)
        return replace(self, image=image)

    def close(self) -> None:
        self.image.close()


def render_watermark(photo: PhotoSource, settings: WatermarkSettings) -> Image.Image:
    return render_watermark_with_bounds(photo, settings).image


def upright_base(photo: PhotoSource) -> Image.Image:
    """Return an independent copy in the display orientation and a compositable mode."""
    # exif_transpose copies the image even without a rotation.
    base = ImageOps.exif_transpose(photo.image)
    if base.mode in {"RGB", "RGBA", "L", "CMYK"}:
        return base
    with closing(base):
        return base.convert("RGBA" if "transparency" in base.info else "RGB")


def render_watermark_with_bounds(
    photo: PhotoSource, settings: WatermarkSettings
) -> WatermarkRender:
    """Render onto a copy, scaling typography and margins with photo resolution."""
    base = upright_base(photo)
    layer = build_watermark_layer(base.size, settings)
    bounds = None
    if layer is not None:
        with closing(layer):
            bounds = layer.composite(base, settings)
    return WatermarkRender(restore_orientation(base, photo), bounds)


def build_watermark_layer(
    photo_size: tuple[int, int], settings: WatermarkSettings, *,
    preview_samples: tuple[Image.Image, ...] = (),
) -> WatermarkLayer | None:
    """Build a mark in display coordinates without loading or copying the photo."""
    if settings.mode not in {"text", "image"}:
        raise ValueError("水印模式无效。")
    if settings.position not in POSITIONS:
        raise ValueError("水印位置无效。")
    if settings.opacity <= 0:
        return None
    if settings.mode == "image":
        return _build_image_layer(photo_size, settings, preview_samples)

    text = settings.text
    if not text.strip():
        return None

    font_size = max(1, round(min(photo_size) * settings.font_size_percent / 100))
    font = _load_font(settings.font_path, font_size, settings.font_index)
    with Image.new("L", (1, 1)) as probe:
        bounds = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font)
    text_width = bounds[2] - bounds[0]
    text_height = bounds[3] - bounds[1]
    text_size = (text_width, text_height)
    left, top = _watermark_origin(photo_size, text_size, settings)

    # Allocate only the visible text rectangle, even for an unusually long signature.
    x, y = max(0, left), max(0, top)
    width = min(photo_size[0], left + text_width) - x
    height = min(photo_size[1], top + text_height) - y
    if width <= 0 or height <= 0:
        return None
    rgb = ImageColor.getcolor(settings.color, "RGB")
    alpha = round(min(100, settings.opacity) * 255 / 100)
    overlay = Image.new("RGBA", (width, height), (*rgb, 0))
    origin = (left - x - bounds[0], top - y - bounds[1])
    ImageDraw.Draw(overlay).text(origin, text, fill=(*rgb, alpha), font=font)
    return WatermarkLayer(overlay, text_size, (x - left, y - top), _is_text=True)


def load_watermark_image(path: str | Path) -> Image.Image:
    with Image.open(path) as source:
        return decode_watermark(source)


def decode_watermark(source: Image.Image) -> Image.Image:
    select_primary_image(source)
    source.load()
    return source.convert("RGBA")


def render_watermark_preview(
    photo: PhotoSource,
    settings: WatermarkSettings,
    *,
    max_dimension: int = 1800,
) -> WatermarkRender:
    """Render a bounded preview copy to keep high-resolution UI updates light."""
    if max(photo.image.size) <= max_dimension:
        return render_watermark_with_bounds(photo, settings)
    scale = min(max_dimension / photo.image.width, max_dimension / photo.image.height, 1.0)
    preview_size = (
        max(1, round(photo.image.width * scale)),
        max(1, round(photo.image.height * scale)),
    )
    preview = photo.image.resize(preview_size, Image.Resampling.LANCZOS)
    preview_source = PhotoSource(
        path=photo.path,
        image=preview,
        format=photo.format,
        size=preview.size,
        exif=photo.exif,
        icc_profile=photo.icc_profile,
        dpi=photo.dpi,
        jpeg_quantization=photo.jpeg_quantization,
        jpeg_subsampling=photo.jpeg_subsampling,
    )
    try:
        return render_watermark_with_bounds(preview_source, settings)
    finally:
        preview_source.close()


def _build_image_layer(
    photo_size: tuple[int, int], settings: WatermarkSettings, preview_samples: tuple[Image.Image, ...]
) -> WatermarkLayer | None:
    if settings.image is None:
        return None

    watermark = settings.image
    if watermark.mode != "RGBA":
        watermark = watermark.convert("RGBA")
    target_long_edge = max(1, round(min(photo_size) * settings.image_scale_percent / 100))
    target_scale = target_long_edge / max(watermark.size)
    target_width = max(1, round(watermark.width * target_scale))
    target_height = max(1, round(watermark.height * target_scale))
    # Compute geometry from the actual logo even when sampling a smaller preview.
    # Export never supplies samples and always uses the original RGBA pixels.
    for sample in preview_samples:
        if sample.width >= target_width and sample.height >= target_height:
            watermark = sample
            break
    watermark = watermark.resize(
        (target_width, target_height), Image.Resampling.LANCZOS
    )
    if settings.rotation_degrees % 360:
        watermark = watermark.rotate(
            settings.rotation_degrees,
            resample=Image.Resampling.BICUBIC,
            expand=True,
        )
    fit = min(photo_size[0] / watermark.width, photo_size[1] / watermark.height, 1.0)
    if fit < 1:
        watermark = watermark.resize(
            (max(1, round(watermark.width * fit)), max(1, round(watermark.height * fit))),
            Image.Resampling.LANCZOS,
        )
    _apply_opacity(watermark, settings.opacity)
    return WatermarkLayer(watermark, watermark.size)


def _apply_opacity(image: Image.Image, opacity: int, is_text: bool = False) -> None:
    if opacity >= 100:
        return
    # Text uses an 8-bit ink alpha before antialiasing. Logos scale their existing alpha.
    opacity = max(0, opacity)
    amount, scale = (round(opacity * 255 / 100), 255) if is_text else (opacity, 100)
    with image.getchannel("A") as alpha:
        image.putalpha(alpha.point(lambda value: round(value * amount / scale)))


def _watermark_origin(
    photo_size: tuple[int, int], mark_size: tuple[int, int], settings: WatermarkSettings
) -> tuple[int, int]:
    photo_width, photo_height = photo_size
    width, height = mark_size
    room_x, room_y = photo_width - width, photo_height - height
    if settings.normalized_center is not None:
        center_x, center_y = settings.normalized_center
        x = round(center_x * photo_width - width / 2)
        y = round(center_y * photo_height - height / 2)
    else:
        margin = round(min(photo_size) * settings.margin_percent / 100)
        horizontal, vertical = POSITIONS[settings.position]
        x = {"left": margin, "center": room_x // 2, "right": room_x - margin}[horizontal]
        y = {"top": margin, "center": room_y // 2, "bottom": room_y - margin}[vertical]
    # A center dragged near the edge of a landscape may clip on a portrait.
    if room_x >= 0:
        x = max(0, min(room_x, x))
    if room_y >= 0:
        y = max(0, min(room_y, y))
    return x, y


def _composite_overlay(
    base: Image.Image, overlay: Image.Image, x: int, y: int
) -> None:
    if base.mode == "RGBA":
        base.alpha_composite(overlay, dest=(x, y))
        return

    base.paste(overlay.convert(base.mode), (x, y), overlay.getchannel("A"))


def _load_font(font_path: str | None, size: int, font_index: int = 0) -> ImageFont.FreeTypeFont:
    if font_path is None:
        face = default_face()
        if not face.path:
            raise ValueError("未找到可用的默认字体，请选择字体后再试。")
        font_path, font_index = face.path, face.index
    if not isinstance(font_index, int) or font_index < 0:
        raise ValueError("字体索引无效，请重新选择字体。")
    try:
        # truetype() can search by basename on failure and silently use a different file.
        return ImageFont.FreeTypeFont(font_path, size=size, index=font_index)
    except (OSError, ValueError, OverflowError) as error:
        raise ValueError(
            f"无法读取字体文件“{font_path}”（索引 {font_index}），请重新选择字体。"
        ) from error


def restore_orientation(image: Image.Image, photo: PhotoSource) -> Image.Image:
    """Restore source metadata and pixel orientation. No rotation returns image itself."""
    exif = Image.Exif()
    if photo.exif:
        exif.load(photo.exif)
    inverse = {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_90,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_270,
    }
    operation = inverse.get(exif.get(274, 1))
    raw_oriented = image.transpose(operation) if operation else image
    raw_oriented.info = photo.image.info.copy()
    return raw_oriented
