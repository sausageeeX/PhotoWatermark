"""Compare Qt input gaps with a background heartbeat on a single portrait."""

import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import perf_counter, thread_time
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, ImageDraw
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.benchmark_preview import TimedCanvas, drag
from tests.qt_helpers import isolated_window, wait_for_single


class DiagnosticApp(QApplication):
    def notify(self, receiver, event):
        name, kind = type(receiver).__name__, event.type().name
        start, cpu = perf_counter(), thread_time()
        result = super().notify(receiver, event)
        finish = perf_counter()
        if finish - start > .04:
            self.slow.append([name, kind, start, finish, thread_time()-cpu])
        return result

    slow = []


def main():
    root = Path(__file__).parent / "_artifacts" / "preview-perf" / uuid4().hex[:10]
    root.mkdir(parents=True)
    app = DiagnosticApp([])
    source = root / "竖图.jpg"
    logo = root / "印章.png"
    exif = Image.Exif()
    exif[274] = 6
    with Image.new("RGB", (7040, 4688), "#364856") as photo:
        photo.save(source, exif=exif)
    with Image.new("RGBA", (1200, 480)) as image:
        ImageDraw.Draw(image).ellipse((20, 10, 470, 460), outline="white", width=20)
        image.save(logo)
    with patch("photowatermark.app.ImagePreview", TimedCanvas):
        w = isolated_window(root)
    stop = Event()
    beats = []

    def heartbeat():
        last = perf_counter()
        while not stop.wait(.008):
            now = perf_counter()
            if now - last > .04:
                beats.append([last, now])
            last = now

    thread = Thread(target=heartbeat)
    thread.start()
    try:
        w.show()
        w.load_image(source)
        wait_for_single(w)
        w._open_logo(logo)
        QTest.qWait(250)
        report = dict(cwd=str(Path.cwd()), python=sys.executable, platform=app.platformName(),
                      hwnd=int(w.winId()), geometry=w.frameGeometry().getRect(), scale=w.devicePixelRatioF(),
                      visible=w.isVisible(), minimized=w.isMinimized(),
                      on_screen=w.screen().availableGeometry().contains(w.frameGeometry()))
        assert report["platform"] == "windows" and report["visible"] and report["on_screen"]
        app.slow.clear()
        beats.clear()
        report["start"] = perf_counter()
        report["run"] = drag(w, seconds=20)
        report["end"] = perf_counter()
        report["heartbeat_gaps"] = beats.copy()
        report["slow_events"] = app.slow.copy()
        with (root / "diagnostic.json").open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2, ensure_ascii=False)
    finally:
        stop.set()
        thread.join()
        w.close()
    print(root)


if __name__ == "__main__":
    main()
