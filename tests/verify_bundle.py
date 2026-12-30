"""Read-only onedir checks. Run .venv\\Scripts\\python.exe -B -m tests.verify_bundle."""

import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import pefile
from PyInstaller.archive.readers import CArchiveReader, PKG_ITEM_PYZ


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "dist" / "PhotoWatermark"
EXE = BUNDLE / "PhotoWatermark.exe"
INTERNAL = BUNDLE / "_internal"
QT = INTERNAL / "PySide6"
PLATFORM = QT / "plugins" / "platforms" / "qwindows.dll"
SITE = Path(sys.prefix) / "Lib" / "site-packages"
PYVER = f"{sys.version_info.major}{sys.version_info.minor}"
CORE_FILES = (
    EXE, PLATFORM,
    INTERNAL / "python3.dll", INTERNAL / f"python{PYVER}.dll",
    INTERNAL / "shiboken6/Shiboken.pyd", INTERNAL / "shiboken6/shiboken6.abi3.dll",
    QT / "shiboken6.abi3.dll", QT / "pyside6.abi3.dll",
    *(QT / f"Qt{part}.pyd" for part in ("Core", "Gui", "Widgets")),
    *(QT / f"Qt6{part}.dll" for part in ("Core", "Gui", "Widgets")),
    *(INTERNAL / f"PIL/{name}.cp{PYVER}-win_amd64.pyd" for name in ("_imaging", "_imagingft")),
)
PHOTOS = {".png", ".jpg", ".jpeg", ".mpo", ".webp", ".gif", ".tif", ".tiff", ".bmp",
          ".heic", ".heif", ".avif", ".dng", ".cr2", ".cr3", ".arw", ".nef", ".raf", ".rw2"}
SETTINGS = {".ini", ".json", ".jsonl", ".reg", ".cfg", ".db", ".sqlite", ".plist"}
FONTS = {".ttc", ".ttf", ".otf", ".otc", ".woff", ".woff2", ".fon", ".fnt"}


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def relative(path):
    return path.relative_to(BUNDLE).as_posix()


def inspect_pe(path, errors):
    with pefile.PE(path, fast_load=True) as pe:
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ])
        machine = pe.FILE_HEADER.Machine
        imports = [x.dll.decode("ascii") for x in getattr(pe, "DIRECTORY_ENTRY_IMPORT", ())]
        delayed = [x.dll.decode("ascii") for x in getattr(pe, "DIRECTORY_ENTRY_DELAY_IMPORT", ())]
    if machine != pefile.MACHINE_TYPE["IMAGE_FILE_MACHINE_AMD64"]:
        errors.append(f"{relative(path)} has unexpected machine {machine:#x}")

    # Do not let a developer installation on PATH satisfy a missing bundled dependency.
    search = [path.parent, INTERNAL]
    if path == PLATFORM:
        # PySide6 adds its package directory to PATH for Qt-loaded plugins on Windows.
        search.append(QT)
    resolved = {}
    for dll in imports + delayed:
        if not dll.lower().startswith(("qt6", "pyside6", "shiboken6", "python", "vcruntime", "msvcp")):
            continue
        match = next((folder / dll for folder in search if (folder / dll).is_file()), None)
        resolved[dll] = relative(match) if match else None
        if not match:
            errors.append(f"{relative(path)} cannot resolve {dll} within the bundle")
    return dict(machine=pefile.MACHINE_TYPE.get(machine, hex(machine)), imports=imports,
                delay_imports=delayed, resolved=resolved)


def inspect_archive(errors):
    # Inspect the frozen code index and decompress requested modules without executing them.
    archive = CArchiveReader(EXE)
    pyz_name = next(name for name, entry in archive.toc.items() if entry[-1] == PKG_ITEM_PYZ)
    pyz = archive.open_embedded_archive(pyz_name)
    expected = {"PIL.MpoImagePlugin", "PIL.JpegImagePlugin", "PIL.PngImagePlugin",
                "PySide6", "shiboken6", "photowatermark"}
    expected.update(f"photowatermark.{file.stem}" for file in (ROOT / "photowatermark").glob("*.py")
                    if file.stem != "__init__")
    modules = {}
    for name in sorted(expected):
        blob = pyz.extract(name, raw=True) if name in pyz.toc else None
        if not blob:
            errors.append(f"Missing or empty frozen module: {name}")
        else:
            modules[name] = hashlib.sha256(blob).hexdigest()
    if "main" not in archive.toc:
        errors.append("Missing application entry point in executable")
    with ZipFile(INTERNAL / "base_library.zip") as library:
        names = [*archive.toc, *pyz.toc, *library.namelist()]
    for name in names:
        if Path(name).suffix.lower() in PHOTOS | SETTINGS | FONTS:
            errors.append(f"Unexpected data in archive: {name}")
    return dict(pyz=pyz_name, module_count=len(pyz.toc), module_sha256=modules)


def verify():
    errors = []
    files = sorted(path for path in BUNDLE.rglob("*") if path.is_file())
    report = dict(bundle=str(BUNDLE), python=sys.executable, file_count=len(files),
                  total_bytes=0, matched_qt_assets=0, pe={}, errors=errors)
    manifest = hashlib.sha256()
    for path in files:
        size = path.stat().st_size
        sha = digest(path)
        report["total_bytes"] += size
        manifest.update(f"{sha}  {relative(path)}\n".encode("utf-8"))
        if path == EXE:
            report.update(exe_sha256=sha, exe_bytes=size)
        if path.name.lower() in {"icuuc.dll", "icudt78.dll"}:
            errors.append(f"Unexpected private ICU library: {relative(path)}")
        if path.suffix.lower() in PHOTOS | SETTINGS | FONTS:
            # Qt ships PNG controls, a JPG icon and JSON metadata. Check their bytes,
            # rather than ignoring everything copied into the PySide6 directory.
            if path.is_relative_to(QT) and path.suffix.lower() not in FONTS:
                original = SITE / path.relative_to(INTERNAL)
                if original.is_file() and digest(original) == sha:
                    report["matched_qt_assets"] += 1
                    continue
            errors.append(f"Unexpected photo, settings or font file: {relative(path)}")

    report["manifest_sha256"] = manifest.hexdigest()
    for path in CORE_FILES:
        if not path.is_file():
            errors.append(f"Missing file: {relative(path)}")
            continue
        try:
            report["pe"][relative(path)] = inspect_pe(path, errors)
        except pefile.PEFormatError as exc:
            errors.append(f"Invalid PE {relative(path)}: {exc}")
    if EXE.is_file():
        report["archive"] = inspect_archive(errors)
    return report


if __name__ == "__main__":
    try:
        result = verify()
    except Exception as exc:
        result = {"errors": [f"{type(exc).__name__}: {exc}"]}
    result["ok"] = not result["errors"]
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
