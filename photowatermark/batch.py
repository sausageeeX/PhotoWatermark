"""Sequential batch discovery and export helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from PIL import Image

from .photo_io import PhotoSource, load_photo, save_photo, select_primary_image
from .watermark import WatermarkSettings, render_watermark_with_bounds, watermark_validation_error


SUPPORTED_SUFFIXES = {".jpg", ".jpeg", ".png"}


@dataclass(frozen=True)
class BatchItem:
    path: Path
    size: tuple[int, int] | None
    inspection_error: str | None = None


@dataclass(frozen=True)
class BatchProgress:
    path: Path
    succeeded: bool
    message: str
    completed: int
    total: int
    successes: int
    failures: int


def inspect_image(path: str | Path) -> BatchItem | None:
    """Read image headers only, without decoding or retaining pixel data."""
    image_path = Path(path)
    if image_path.suffix.lower() not in SUPPORTED_SUFFIXES:
        return None
    try:
        with Image.open(image_path) as image:
            select_primary_image(image)
            return BatchItem(image_path.resolve(), image.size)
    except Exception as error:
        return BatchItem(image_path.resolve(), None, str(error))


def process_batch(
    paths: Iterable[Path],
    output_folder: Path,
    *,
    settings: WatermarkSettings,
    suffix: str = "",
    jpeg_quality: int | None = None,
    preserve_jpeg_parameters: bool = True,
    output_format: str | None = None,
    on_item: Callable[[BatchProgress], None] | None = None,
) -> tuple[int, int]:
    """Process paths sequentially and close each source before moving on."""
    error = watermark_validation_error(settings)
    if error:
        raise ValueError(error)
    path_list = tuple(Path(path) for path in paths)
    total = len(path_list)
    successes = 0
    failures = 0

    for index, path in enumerate(path_list, start=1):
        photo: PhotoSource | None = None
        rendered: Image.Image | None = None
        message = ""
        succeeded = False
        try:
            photo = load_photo(path)
            output_suffix = _output_suffix(path, output_format)
            destination = output_folder / f"{path.stem}{suffix}{output_suffix}"
            effective_quality = jpeg_quality
            if (
                output_suffix.lower() in {".jpg", ".jpeg"}
                and photo.format == "JPEG"
                and preserve_jpeg_parameters
            ):
                effective_quality = None
            rendered = render_watermark_with_bounds(photo, settings).image
            save_photo(
                photo,
                destination,
                image=rendered,
                jpeg_quality=(
                    effective_quality
                    if output_suffix.lower() in {".jpg", ".jpeg"}
                    else None
                ),
            )
            succeeded = True
            message = str(destination)
        except Exception as error:
            message = str(error)
        finally:
            if rendered is not None:
                rendered.close()
            if photo is not None:
                photo.close()

        if succeeded:
            successes += 1
        else:
            failures += 1
        if on_item is not None:
            on_item(
                BatchProgress(
                    path=path,
                    succeeded=succeeded,
                    message=message,
                    completed=index,
                    total=total,
                    successes=successes,
                    failures=failures,
                )
            )

    return successes, failures


def _output_suffix(path: Path, output_format: str | None) -> str:
    if output_format is None or output_format == "source":
        return path.suffix
    if output_format.upper() in {"JPEG", "JPG"}:
        return ".jpg"
    if output_format.upper() == "PNG":
        return ".png"
    raise ValueError(f"不支持的输出格式：{output_format}")
