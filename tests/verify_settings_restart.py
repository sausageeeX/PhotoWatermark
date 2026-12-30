"""Run three separate, visible Qt processes against one project-local settings file."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback
from uuid import uuid4

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from photowatermark.app import PhotoWatermarkWindow
from photowatermark.preferences import PreferencesStore
from tests.qt_helpers import wait_for_single
from tests.verify_desktop import make_sample


ARTIFACTS = Path(__file__).parent / "_artifacts" / "studio-review"


def phase(root, step):
    app = QApplication([])
    window = PhotoWatermarkWindow(preferences=PreferencesStore(root / "private.ini"))
    window.show()
    record = {}

    def inspect():
        try:
            assert window.font_picker._worker.wait(5000)
            QTest.qWait(220)
            frame = window.frameGeometry()
            record.update(
                pid=os.getpid(), hwnd=int(window.winId()), platform=app.platformName(),
                visible=window.isVisible(), minimized=window.isMinimized(),
                on_screen=window.screen().availableGeometry().contains(frame),
                geometry=frame.getRect(), scale=window.devicePixelRatioF(),
                initial=window._preference_values(), photos=window.batch_table.rowCount(),
            )
            assert record["platform"] == "windows" and record["hwnd"]
            assert record["visible"] and not record["minimized"] and record["on_screen"]
            assert window._photo is None and not record["photos"]
            if step == "edit":
                window.text_input.setText("© 山海影像")
                picker = window.font_picker
                picker.family.setCurrentIndex(picker.family.findText("Microsoft YaHei UI"))
                picker.style_combo.setCurrentIndex(picker.style_combo.findText("Bold"))
                assert picker.face.style == "Bold"
                window.font_size.setValue(4.75)
                window.margin.setValue(6)
                window.opacity.setValue(84)
                window._position_buttons["bottom-left"].click()
                window.output_format.setCurrentIndex(window.output_format.findData("PNG"))
                window.preserve_jpeg.setChecked(False)
                window.jpeg_quality.setValue(88)
                window._set_output_folder(root / "导出")
            if step != "check":
                if step == "restore":
                    assert window.grab().save(str(root / "restored-empty.png"))
                window.load_image(root / "山间日落.jpg")
                wait_for_single(window)
                assert window._export_settings() is not None
                record["preview"] = sha256(window._rendered_image.tobytes()).hexdigest()
                record["face"] = (window.font_picker.face.path, window.font_picker.face.index)
                if step == "restore":
                    QTest.qWait(90)
                    assert window.grab().save(str(root / "restored.png"))
                    window.reset_settings_button.click()
                    assert window._photo is not None
            record["end"] = window._preference_values()
        except Exception:
            traceback.print_exc()
            app.exit(1)
        finally:
            window.close()

    QTimer.singleShot(0, inspect)
    if app.exec():
        raise AssertionError(step)
    with (root / f"{step}.json").open("x", encoding="utf-8") as report:
        json.dump(record, report, ensure_ascii=False, indent=2)


def run():
    root = ARTIFACTS / uuid4().hex[:8]
    (root / "导出").mkdir(parents=True)
    make_sample(root / "山间日落.jpg", (1440, 900))
    report = {"cwd": str(Path.cwd()), "python": sys.executable,
              "command": r".\.venv\Scripts\python.exe -B -m tests.verify_settings_restart"}
    for step in ("edit", "restore", "check"):
        process = subprocess.run(
            [sys.executable, "-B", "-m", "tests.verify_settings_restart", root.name, step],
            capture_output=True, timeout=45,
        )
        if process.returncode or process.stderr:
            raise RuntimeError(process.stderr.decode("utf-8", "replace"))
        report[step] = json.loads((root / f"{step}.json").read_text(encoding="utf-8"))
    edit, restore, check = report["edit"], report["restore"], report["check"]
    assert edit["initial"]["text"] == "© 署名" and edit["initial"]["text_opacity"] == 100
    assert edit["end"] == restore["initial"]
    assert edit["face"] == restore["face"] and edit["preview"] == restore["preview"]
    assert edit["initial"] == restore["end"] == check["initial"]
    with (root / "restart.json").open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(root.resolve())


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    else:
        phase(ARTIFACTS / sys.argv[1], sys.argv[2])
