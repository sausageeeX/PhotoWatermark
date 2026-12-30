"""Match Windows font names to the exact file and face that Pillow will draw."""

from __future__ import annotations

import logging
import os
import struct
from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Iterator

from PIL import ImageFont


_LOG = logging.getLogger(__name__)
_SYSTEM = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_USER = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts"
_FONT_ERRORS = (OSError, ValueError, IndexError, struct.error, OverflowError)


@dataclass(frozen=True)
class FontFace:
    family: str
    style: str
    path: str
    index: int = 0
    aliases: tuple[str, ...] = ()


def _installed_paths() -> Iterator[Path]:
    import winreg

    key_name = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
    # User-level registrations may be absolute paths outside the default directory.
    for hive, directory in ((winreg.HKEY_CURRENT_USER, _USER), (winreg.HKEY_LOCAL_MACHINE, _SYSTEM)):
        paths = set()
        try:
            with winreg.OpenKey(hive, key_name) as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    _, value, kind = winreg.EnumValue(key, i)
                    if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                        paths.add(directory / os.path.expandvars(value))
        except OSError as error:
            _LOG.debug("Cannot read installed font registry: %s", error)
        try:
            paths.update(directory.iterdir())
        except OSError as error:
            _LOG.debug("Cannot list %s: %s", directory, error)
        for path in sorted(paths):
            if path.suffix.lower() in {".ttf", ".otf", ".ttc", ".otc"}:
                yield path


def _offsets(file: BinaryIO) -> tuple[int, ...]:
    signature, count = struct.unpack(">4s4xI", file.read(12))
    if signature != b"ttcf":
        return (0,)
    if not 1 <= count <= 4096:
        raise ValueError("无效的字体集合")
    return struct.unpack(f">{count}I", file.read(4 * count))


def _table(file: BinaryIO, offset: int, tag: bytes) -> bytes:
    # TTC table offsets are absolute file offsets, including shared tables.
    file.seek(offset)
    count, = struct.unpack(">4xH6x", file.read(12))
    for name, start, length in struct.iter_unpack(">4s4xII", file.read(16 * count)):
        if name == tag and length <= 16 * 1024 * 1024:
            file.seek(start)
            return file.read(length)
    raise ValueError(f"找不到字体表 {tag!r}")


def _face(path: Path, index: int, names: bytes) -> FontFace:
    count, start = struct.unpack_from(">2xHH", names)
    labels = {1: {}, 2: {}, 16: {}, 17: {}}
    records = struct.iter_unpack(">6H", names[6:6 + count * 12])
    for platform, _, language, kind, length, offset in records:
        if platform not in (0, 3) or kind not in labels:
            continue
        try:
            value = names[start + offset:start + offset + length].decode("utf-16-be").strip()
        except UnicodeDecodeError:
            continue
        if value:
            labels[kind][language] = value

    # Typographic names group weights like YaHei Light under the same family.
    families = labels[1] | labels[16]
    styles = labels[2] | labels[17]
    if not families:
        raise ValueError("无法识别字体名称")
    zh, tw, en = 0x0804, 0x0404, 0x0409
    family = families.get(zh) or families.get(tw) or families.get(en) or next(iter(families.values()))
    style = styles.get(en) or next(iter(styles.values()), "Regular")
    aliases = tuple(dict.fromkeys(name for name in families.values() if name != family))
    return FontFace(family, style, str(path), index, aliases)


def _read_faces(path: Path) -> Iterator[FontFace]:
    try:
        with path.open("rb") as file:
            for i, offset in enumerate(_offsets(file)):
                try:
                    yield _face(path, i, _table(file, offset, b"name"))
                except _FONT_ERRORS as error:
                    _LOG.debug("Cannot read font %s #%d: %s", path, i, error)
    except _FONT_ERRORS as error:
        _LOG.debug("Cannot open font %s: %s", path, error)


@lru_cache(maxsize=1)
def installed_faces() -> tuple[FontFace, ...]:
    """Read only the name tables once, preferring user fonts on duplicate names."""
    by_label = {}
    for path in _installed_paths():
        for face in _read_faces(path):
            by_label.setdefault((face.family.casefold(), face.style.casefold()), face)
    return tuple(sorted(by_label.values(), key=lambda f: (
        f.family.casefold(), f.style != "Regular", f.style.casefold(),
    )))


@lru_cache(maxsize=1)
def default_face() -> FontFace:
    """Find a usable default immediately, independent of the full catalog scan."""
    fallback = None
    candidates = (
        "msyh.ttc", "simsun.ttc", "simhei.ttf", "msjh.ttc", "msgothic.ttc",
        "segoeui.ttf", "arial.ttf",
    )
    for name in candidates:
        for face in _read_faces(_SYSTEM / name):
            if not font_error(face, "© 署名"):
                return face
            if fallback is None and not font_error(face, ""):
                fallback = face
    return fallback or FontFace("未找到默认字体", "Regular", "")


@lru_cache(maxsize=16)
def _cmap(path: str, index: int, modified: int, size: int) -> bytes:
    """Cache just the selected Unicode map, invalidated when its file changes."""
    with Path(path).open("rb") as file:
        if index < 0:
            raise ValueError("字体索引无效")
        cmap = _table(file, _offsets(file)[index], b"cmap")
    count, = struct.unpack_from(">2xH", cmap)
    # Prefer full Unicode over BMP-only maps, matching FreeType's Unicode choice.
    priority = ((3, 10), (0, 4), (0, 6), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0))
    tables = {(p, e): off for p, e, off in struct.iter_unpack(">HHI", cmap[4:4 + count * 8])}
    for key in priority:
        if key in tables:
            offset = tables[key]
            if struct.unpack_from(">H", cmap, offset)[0] in (4, 12, 13):
                return cmap[offset:]
    return b""  # Symbol fonts can load successfully but have no Unicode mapping.


def _has_glyph(cmap: bytes, code: int) -> bool:
    """Look up a single code point without expanding an entire CJK character set."""
    fmt, = struct.unpack_from(">H", cmap)
    if fmt in (12, 13):
        count, = struct.unpack_from(">I", cmap, 12)
        i = bisect_left(
            range(count), code, key=lambda j: struct.unpack_from(">I", cmap, 20 + j * 12)[0]
        )
        if i == count:
            return False
        first, _, glyph = struct.unpack_from(">III", cmap, 16 + i * 12)
        return first <= code and (glyph != 0 or (fmt == 12 and code > first))

    # Format 4 uses parallel arrays of segment ends, starts, deltas and offsets.
    stride, = struct.unpack_from(">H", cmap, 6)
    count = stride // 2
    i = bisect_left(
        range(count), code, key=lambda j: struct.unpack_from(">H", cmap, 14 + j * 2)[0]
    )
    if i == count:
        return False
    start = 16 + stride + 2 * i
    first, = struct.unpack_from(">H", cmap, start)
    if code < first:
        return False
    delta, = struct.unpack_from(">H", cmap, start + stride)
    pos = start + stride * 2
    offset, = struct.unpack_from(">H", cmap, pos)
    if offset == 0:
        return (code + delta) % 65536 != 0
    glyph, = struct.unpack_from(">H", cmap, pos + offset + 2 * (code - first))
    return glyph != 0 and (glyph + delta) % 65536 != 0


@lru_cache(maxsize=128)
def _check_text(face: FontFace, text: str, modified: int, size: int) -> str | None:
    cmap = _cmap(face.path, face.index, modified, size)
    if not cmap:
        return f"字体“{face.family}”不支持 Unicode 文字，请更换字体。"
    # FreeTypeFont opens this path only. truetype() can search by filename on failure.
    font = ImageFont.FreeTypeFont(face.path, size=32, index=face.index)
    # Some older Chinese fonts map © to a glyph with no visible strokes.
    missing = "".join(
        c for c in dict.fromkeys(text)
        if not c.isspace() and (not _has_glyph(cmap, ord(c)) or font.getmask(c).getbbox() is None)
    )
    if missing:
        return f"字体“{face.family}”不支持“{missing[:8]}”，请更换字体或修改文字。"
    return None


def font_error(face: FontFace, text: str) -> str | None:
    """Return an actionable warning instead of substituting another font."""
    try:
        info = os.stat(face.path)
        return _check_text(face, text, info.st_mtime_ns, info.st_size)
    except _FONT_ERRORS:
        return f"无法读取字体“{face.family}”，请重新选择字体。"
