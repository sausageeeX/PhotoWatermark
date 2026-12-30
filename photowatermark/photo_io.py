"""Image loading and export with explicit photo preservation rules."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, JpegImagePlugin


@dataclass
class PhotoSource:
    path: Path
    image: Image.Image
    format: str
    size: tuple[int, int]
    exif: bytes | None
    icc_profile: bytes | None
    dpi: tuple[float, float] | None
    jpeg_quantization: dict[int, list[int]] | None
    jpeg_subsampling: int | None
    original_size: tuple[int, int] | None = None

    def close(self) -> None:
        self.image.close()


def select_primary_image(image: Image.Image) -> str:
    """Select the main JPEG in a camera JPG containing an MPF thumbnail."""
    if image.format == "MPO":
        # Pillow exposes these JPEGs as multiple frames. Keep the primary frame's
        # EXIF and encoding tables, never the embedded preview's.
        image.seek(0)
        return "JPEG"
    if image.format in {"JPEG", "PNG"}:
        return image.format
    raise ValueError(f"检测到的图片格式为 {image.format or '未知'}，请选择 JPG 或 PNG 图片。")


def load_photo(path: str | Path, *, preview_limit: int | None = None) -> PhotoSource:
    source_path = Path(path)
    # Release the multi-frame file handle after decoding. PhotoSource owns the pixels.
    with Image.open(source_path) as opened:
        photo_format = select_primary_image(opened)
        original_size = opened.size
        # Only preview callers opt in. JPEG can decode at reduced resolution here.
        if preview_limit is not None:
            opened.thumbnail((preview_limit, preview_limit), Image.Resampling.LANCZOS)
        opened.load()
        exif = opened.info.get("exif")
        if exif is None:
            exif_object = opened.getexif()
            exif = exif_object.tobytes() if exif_object else None

        sampling = (
            JpegImagePlugin.get_sampling(opened)
            if photo_format == "JPEG"
            else None
        )
        quantization = (
            {key: list(values) for key, values in opened.quantization.items()}
            if photo_format == "JPEG" and opened.quantization
            else None
        )
        return PhotoSource(
            path=source_path.resolve(),
            image=opened,
            format=photo_format,
            size=opened.size,
            exif=exif,
            icc_profile=opened.info.get("icc_profile"),
            dpi=opened.info.get("dpi"),
            jpeg_quantization=quantization,
            jpeg_subsampling=sampling,
            original_size=original_size,
        )


def save_photo(
    photo: PhotoSource,
    destination: str | Path,
    *,
    image: Image.Image | None = None,
    allow_resize: bool = False,
    jpeg_quality: int | None = None,
) -> None:
    """Export to a new file; resizing requires explicit caller opt-in."""
    output_path = Path(destination)
    resolved_output = output_path.resolve(strict=False)
    if resolved_output == photo.path:
        raise ValueError("输出路径不能指向原始照片。")
    if output_path.exists():
        raise FileExistsError(f"文件已存在，不能覆盖：{output_path}")

    output_format = _format_from_suffix(output_path.suffix)
    if jpeg_quality is not None and not 1 <= jpeg_quality <= 100:
        raise ValueError("JPEG 质量必须在 1 到 100 之间。")
    output_image = image if image is not None else photo.image
    if output_image.size != photo.size and not allow_resize:
        raise ValueError("默认不允许改变照片尺寸；缩放必须由用户主动选择。")

    # An unchanged same-format export must not pass through a lossy encoder.
    if image is None and output_format == photo.format:
        with photo.path.open("rb") as source, output_path.open("xb") as target:
            shutil.copyfileobj(source, target)
        return

    options: dict[str, object] = {}
    if photo.exif:
        options["exif"] = photo.exif
    if photo.icc_profile:
        options["icc_profile"] = photo.icc_profile
    if photo.dpi:
        options["dpi"] = photo.dpi

    if output_format == "JPEG":
        if output_image.mode not in {"RGB", "L"}:
            # JPEG has no alpha channel, so transparent pixels use a white background.
            rgba = output_image.convert("RGBA")
            background = Image.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            output_image = background
        if jpeg_quality is not None:
            options["quality"] = jpeg_quality
            if photo.format == "JPEG" and photo.jpeg_subsampling is not None:
                options["subsampling"] = photo.jpeg_subsampling
        elif photo.format == "JPEG" and photo.jpeg_quantization:
            options["qtables"] = photo.jpeg_quantization
            if photo.jpeg_subsampling is not None:
                options["subsampling"] = photo.jpeg_subsampling

    with output_path.open("xb") as target:
        output_image.save(target, format=output_format, **options)


def _format_from_suffix(suffix: str) -> str:
    suffix = suffix.lower()
    if suffix == ".png":
        return "PNG"
    if suffix in {".jpg", ".jpeg"}:
        return "JPEG"
    raise ValueError("保存格式必须是 JPG 或 PNG。")
