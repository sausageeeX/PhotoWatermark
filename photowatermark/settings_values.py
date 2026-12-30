"""Validate saved editor values independently, without accessing the filesystem."""

import re

from .watermark import POSITIONS


def _valid_string(value: object) -> bool:
    # Reject control characters and unpaired surrogates before passing text to Qt.
    return (
        isinstance(value, str)
        and len(value) <= 32767
        and not re.search(r"[\x00-\x1f\ud800-\udfff]", value)
    )


def valid_suffix(value: str) -> bool:
    return (
        _valid_string(value)
        and not re.search(r'[<>:"/\\|?*]', value)
        and not value.endswith((".", " "))
    )


def _in_range(value: object, minimum: float, maximum: float) -> bool:
    # Check bounds before float conversion so even arbitrarily large ints are safe.
    return type(value) in (int, float) and minimum <= value <= maximum


def normalized_settings(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raw = {}

    def string(key: str, default: str = "") -> str:
        value = raw.get(key)
        return value if _valid_string(value) else default

    def integer(key: str, low: int, high: int, default: int) -> int:
        value = raw.get(key)
        return value if type(value) is int and low <= value <= high else default

    def decimal(key: str, low: float, high: float, default: float) -> float:
        value = raw.get(key)
        return float(value) if _in_range(value, low, high) else default

    center = raw.get("center")
    if isinstance(center, list) and len(center) == 2 and all(_in_range(v, 0, 1) for v in center):
        center = [float(v) for v in center]
    else:
        center = None

    recent = []
    paths = raw.get("recent_watermarks")
    if isinstance(paths, list):
        for path in paths:
            if _valid_string(path) and path.strip():
                recent.append(path)
                if len(recent) == 8:
                    break

    mode = string("mode")
    color = string("color")
    position = string("position")
    output_format = string("output_format")
    preserve = raw.get("preserve_jpeg")
    suffix = raw.get("batch_suffix")
    return {
        "mode": mode if mode in ("text", "image") else "text",
        "text": string("text", "© 署名"),
        "font_family": string("font_family"),
        "font_style": string("font_style"),
        "font_size": decimal("font_size", 0.5, 30, 5.0),
        "image_scale": decimal("image_scale", 1, 100, 25.0),
        "image_rotation": integer("image_rotation", -180, 180, 0),
        "watermark_path": string("watermark_path"),
        "import_folder": string("import_folder"),
        "output_folder": string("output_folder"),
        "recent_watermarks": recent,
        "text_opacity": integer("text_opacity", 0, 100, 100),
        "image_opacity": integer("image_opacity", 0, 100, 70),
        "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "#ffffff",
        "position": position if position in POSITIONS else "bottom-right",
        "center": center,
        "margin": integer("margin", 0, 25, 3),
        "output_format": output_format if output_format in ("source", "JPEG", "PNG") else "source",
        "jpeg_quality": integer("jpeg_quality", 1, 100, 95),
        "preserve_jpeg": preserve if isinstance(preserve, bool) else True,
        "batch_suffix": suffix if valid_suffix(suffix) else "_N",
    }
