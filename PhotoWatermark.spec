# PyInstaller configuration for the Windows desktop build.
import sys
from pathlib import Path

onefile = '--single' in sys.argv
from PyInstaller.utils.hooks import collect_all


project_root = Path(SPECPATH)
qt_datas, qt_binaries, qt_hiddenimports = collect_all("PySide6")
shiboken_datas, shiboken_binaries, shiboken_hiddenimports = collect_all("shiboken6")
# QtCore.pyd loads shiboken6.abi3.dll by name. Keep a copy beside the
# PySide6 extension modules so the Windows DLL loader can resolve it.
shiboken_runtime_binaries = [
    (source, "PySide6")
    for source, _destination in shiboken_binaries
    if Path(source).suffix.lower() in {".dll", ".pyd"}
]


a = Analysis(
    [str(project_root / "main.py")],
    pathex=[str(project_root)],
    binaries=qt_binaries + shiboken_binaries + shiboken_runtime_binaries,
    datas=qt_datas + shiboken_datas,
    hiddenimports=qt_hiddenimports + shiboken_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

# Pillow's optional native hooks can pull Poppler's ICU 78 DLLs into the
# bundle. They are unrelated to this Qt Widgets app and can conflict with
# the Qt ICU ABI on the target machine, so leave them out of the build.
a.binaries = type(a.binaries)(
    entry for entry in a.binaries if entry[0].lower() not in {"icuuc.dll", "icudt78.dll"}
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    *([a.binaries, a.datas] if onefile else []),
    exclude_binaries=not onefile,
    name="PhotoWatermark-Windows-x64" if onefile else "PhotoWatermark",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

if not onefile:
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="PhotoWatermark",
    )
