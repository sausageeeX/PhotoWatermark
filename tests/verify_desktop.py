"""Capture this window only, using project-local fixtures on a Windows desktop."""

import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, ImageDraw
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.qt_helpers import isolated_window


def make_sample(path, size):
    with Image.new("RGB", size, "#d7cdc0") as photo:
        draw = ImageDraw.Draw(photo)
        w, h = size
        for level, points, color in (
            (0.39, [0.08, 0.19, -0.06, 0.12, 0.03, 0.23, 0.07], "#a5b5b6"),
            (0.53, [0.13, -0.08, 0.07, -0.09, 0.03, -0.04, 0.05], "#627e84"),
            (0.61, [-0.03, 0.11, 0.18, 0.11, -0.02, 0.05, -0.16], "#304f56"),
            (0.76, [-0.03, -0.04, 0.03, 0.05, 0.04, -0.08, -0.13], "#1d353d"),
        ):
            ridge = [(i * w / 6, (level + point) * h) for i, point in enumerate(points)]
            draw.polygon([*ridge, (w, h), (0, h)], fill=color)
        r = min(w, h) / 14
        x, y = 0.68 * w, 0.25 * h
        draw.ellipse((x-r, y-r, x+r, y+r), fill="#fff4db")
        photo.save(path)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    root = Path(__file__).parent / "_artifacts" / "studio-review" / uuid4().hex[:8]
    root.mkdir(parents=True)
    photos = [root / name for name in ("山间日落.jpg", "江畔.png", "远山.jpg", "晨光.jpg")]
    for path, size in zip(photos, [(3200, 2000), (960, 1440), (1800, 1200), (3000, 1800)]):
        make_sample(path, size)
    window = isolated_window(root)
    window.show()
    report = dict(cwd=str(Path.cwd()), python=sys.executable, platform=app.platformName(),
                  command=r".\.venv\Scripts\python.exe -B -m tests.verify_desktop", captures=[])

    def grab(name):
        for _ in range(400):
            app.processEvents()
            if not (window.font_picker._worker.isRunning() or window._single_loader or window._preview_loader):
                break
            time.sleep(.012)
        app.processEvents()
        QTest.qWait(150)
        scroll = window.control_scroll
        reset = window.reset_settings_button
        viewport = scroll.viewport()
        reset_rect = reset.rect().translated(reset.mapTo(viewport, reset.rect().topLeft()))
        frame = window.frameGeometry()
        report["captures"].append(dict(
            name=name, hwnd=int(window.winId()), visible=window.isVisible(),
            minimized=window.isMinimized(), geometry=frame.getRect(),
            on_screen=window.screen().availableGeometry().contains(frame),
            screen=window.screen().availableGeometry().getRect(), scale=window.devicePixelRatioF(),
            canvas=window.image_view.size().toTuple(), fonts=window.font_picker.family.count(),
            font=window.font_picker.family.currentText(), warning=window.font_picker.warning.text(),
            horizontal_overflow=scroll.horizontalScrollBar().maximum(),
            vertical_scroll=scroll.verticalScrollBar().maximum(),
            reset_visible=reset.isVisible() and viewport.rect().contains(reset_rect),
        ))
        assert window.grab().save(str(root / f"{name}.png"))

    try:
        grab("empty")
        window.load_image(photos[0])
        grab("single")
        picker = window.font_picker
        picker.family.showPopup()
        QTest.qWait(200)
        popup = picker.family.view().window()
        assert popup.grab().save(str(root / "fonts.png"))
        picker.family.hidePopup()
        if picker.family.findText("Microsoft YaHei UI") >= 0:
            edit = picker.family.lineEdit()
            edit.setFocus()
            edit.selectAll()
            QTest.keyClicks(edit, "microsoft yahei ui")
            QTest.keyClick(edit, Qt.Key.Key_Return)
            app.processEvents()
            report["search"] = (picker.face.family, picker.face.style, picker.face.index)
            assert picker.face.family == "Microsoft YaHei UI"
            picker.reset_face()
        single = root / "单张导出.jpg"
        with patch("photowatermark.app.QFileDialog.getSaveFileName", return_value=(str(single), "")):
            window.save_button.click()
        assert window._single_export and window._single_export.wait(15000)
        app.processEvents()
        with Image.open(single) as result:
            report["single"] = result.size
            assert result.size == (3200, 2000)
        window.tabs.setCurrentIndex(1)
        window.add_batch_paths(photos)
        grab("batch")
        window.batch_export_button.click()
        assert window._batch_worker and window._batch_worker.wait(30000)
        app.processEvents()
        report["batch"] = window.batch_counts.text()
        for path in photos:
            with Image.open(path) as source, Image.open(root / f"{path.stem}_N{path.suffix}") as saved:
                assert source.size == saved.size
        window.resize(1024, 680)
        window.batch_table.selectRow(1)
        window.mode_image_button.click()
        logo = root / "签章.png"
        with Image.new("RGBA", (240, 100), (0, 0, 0, 0)) as mark:
            draw = ImageDraw.Draw(mark)
            draw.ellipse((6, 6, 94, 94), outline="white", width=5)
            draw.line([(14, 70), (44, 35), (68, 60), (82, 45)], fill="white", width=5)
            draw.text((108, 26), "LENS", fill="white", font_size=46)
            mark.save(logo)
        with patch("photowatermark.app.QFileDialog.getOpenFileName", return_value=(str(logo), "")):
            window.choose_watermark_image()
        grab("small")
        window.mode_text_button.click()
        app.processEvents()
        window.control_scroll.ensureWidgetVisible(window.reset_settings_button)
        grab("reset-settings")
        assert report["captures"][-1]["reset_visible"], "Restore defaults button is clipped"
    finally:
        window.close()
    data = json.dumps(report, ensure_ascii=False, indent=2)
    with (root / "desktop.json").open("x", encoding="utf-8") as stream:
        stream.write(data)
    print(data)
    print(root.resolve())


if __name__ == "__main__":
    main()
