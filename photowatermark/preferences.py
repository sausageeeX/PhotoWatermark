"""Per-user settings shared by source and packaged versions of PhotoWatermark."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings


PROJECT_ROOT = Path(__file__).resolve().parent.parent
PREFERENCES_PATH = PROJECT_ROOT / ".photowatermark-settings.jsonl"


class PreferencesStore:
    """Store one typed snapshot. An explicit INI path isolates tests from user data."""

    KEY = "editor/settings"

    def __init__(self, path: str | Path | None = None, *, legacy_path: Path | None = None):
        if path is None:
            # Never derive these identifiers from python.exe, the install path or a version.
            self._settings = QSettings(
                QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                "PhotoWatermark", "PhotoWatermark",
            )
            legacy_path = legacy_path or PREFERENCES_PATH
        else:
            self._settings = QSettings(str(path), QSettings.Format.IniFormat)
        self._settings.setFallbacksEnabled(False)
        self._legacy_path = legacy_path
        self.warning = ""
        self.migrating = False

    def read(self) -> dict[str, Any]:
        self.warning = ""
        self.migrating = False
        data = self._settings.value(self.KEY)
        if self._settings.status() != QSettings.Status.NoError:
            self.warning = "无法读取上次的设置，已使用默认值。"
            return {}
        if data is None and not self._settings.contains(self.KEY):
            legacy = self._read_legacy()
            self.migrating = bool(legacy)
            return legacy
        try:
            value = json.loads(data)
            if isinstance(value, dict):
                return value
        except (ValueError, TypeError, RecursionError):
            pass
        self.warning = "上次的设置已损坏，已使用默认值。"
        return {}

    def save(self, values: dict[str, Any]) -> None:
        # JSON preserves booleans, lists and numbers across Qt storage backends.
        self._settings.setValue(self.KEY, json.dumps(values, ensure_ascii=False))
        self._settings.sync()
        if self._settings.status() != QSettings.Status.NoError:
            raise OSError("无法保存设置，请检查当前用户的写入权限。")
        self.migrating = False

    def _read_legacy(self) -> dict[str, Any]:
        """Only import the two previously supported keys. Never edit the old file."""
        if self._legacy_path is None:
            return {}
        latest: dict[str, Any] = {}
        try:
            with self._legacy_path.open("rb") as source:
                for line in source:
                    try:
                        value = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(value, dict):
                        for name in ("output_folder", "recent_watermarks"):
                            if name in value:
                                latest[name] = value[name]
        except FileNotFoundError:
            return {}
        except OSError:
            self.warning = "无法读取旧版的输出目录和最近水印记录。"
        return latest
