"""Time injected Qt mouse events and canvas paint completions on a visible desktop.

Run with python -B -m tests.benchmark_preview. Paint completions are not monitor
presentations, and generated mouse events are not a manual responsiveness test.
"""

import ctypes
import gc
import inspect
from ctypes import wintypes
import json
import math
from pathlib import Path
import statistics
import sys
from time import perf_counter, process_time, thread_time
from unittest.mock import patch
from uuid import uuid4

from PIL import Image, ImageDraw
from PySide6.QtCore import QEvent, QEventLoop, QPointF, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from photowatermark.app import ImagePreview
from tests.qt_helpers import isolated_window, wait_for_single
from tests.verify_desktop import make_sample


class Memory(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in
        ("peak", "working", "pp", "p", "pnp", "np", "page", "peakpage", "private")
    ]


def memory_mib():
    data = Memory()
    data.cb = ctypes.sizeof(data)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        wintypes.HANDLE(-1), ctypes.byref(data), data.cb
    ):
        raise ctypes.WinError()
    return [round(getattr(data, name) / 2**20, 2) for name in ("working", "private")]


def stats(samples):
    ordered = sorted(samples)
    return {key: round(value * 1000, 3) for key, value in (
        ("mean", statistics.mean(samples)), ("median", statistics.median(samples)),
        ("p95", ordered[math.ceil(len(samples) * .95) - 1]), ("max", ordered[-1]),
    )}


class TimedCanvas(ImagePreview):
    trace = None

    def paintEvent(self, event):
        start = perf_counter()
        super().paintEvent(event)
        end = perf_counter()
        # Count at most one paint for each new position. Ignore unrelated repaints.
        if self.trace is not None and self.trace and len(self.trace[-1]) == 2:
            self.trace[-1].extend([end, end - start])


def send(view, kind, pos):
    left = Qt.MouseButton.LeftButton
    event = QMouseEvent(kind, pos, view.mapToGlobal(pos),
                        Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else left,
                        Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else left,
                        Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view, event)


def drag(window, *, seconds=2, hz=60):
    view = window.image_view
    q = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    center = QPointF(view.rect().center())
    width, height = view._photo_size
    scale = min(view.width() / width, view.height() / height)
    send(view, QEvent.Type.MouseButtonPress, view._mark_rect().center())
    assert view._dragging

    def position(t):
        return center + QPointF(width * scale * .27 * math.sin(8*t),
                                height * scale * .24 * math.sin(13*t))

    for i in range(4):
        send(view, QEvent.Type.MouseMove, position((i - 4) / hz))
        QApplication.processEvents()
    QTest.qWait(50)
    trace = view.trace = []
    next_slot = 0

    def tick():
        nonlocal next_slot
        now = perf_counter()
        if now - begin >= seconds:
            q.quit()
            return
        if next_slot >= seconds * hz:
            timer.start(max(1, math.ceil((seconds - (now-begin)) * 1000)))
            return
        # Pace at 60 requests/s, skipping late input slots instead of building a backlog.
        next_slot = max(next_slot, int((now - begin) * hz))
        point = position(next_slot / hz)
        start = perf_counter()
        trace.append([start])
        send(view, QEvent.Type.MouseMove, point)
        trace[-1].append(perf_counter() - start)
        next_slot += 1
        delay = min(next_slot / hz, seconds) - (perf_counter() - begin)
        timer.start(max(0, round(delay * 1000)))

    timer.timeout.connect(tick)
    before = memory_mib()
    with patch.object(window._preferences, "save", wraps=window._preferences.save) as saves:
        main_cpu, cpu, begin = thread_time(), process_time(), perf_counter()
        timer.start(0)
        q.exec()
        QApplication.processEvents()
        elapsed = perf_counter() - begin
        cpu_used, main_used = process_time() - cpu, thread_time() - main_cpu
        writes = saves.call_count
    after = memory_mib()
    view.trace = None
    send(view, QEvent.Type.MouseButtonRelease, position((next_slot-1) / hz))
    QApplication.processEvents()
    painted = [entry for entry in trace if len(entry) == 4]
    assert len(painted) > 2 and window._watermark_center
    return dict(
        elapsed_s=round(elapsed, 5), sent=len(trace), painted=len(painted),
        paint_hz=round(len(painted)/elapsed, 2),
        input_interval_ms=stats([b[0]-a[0] for a,b in zip(trace, trace[1:])]),
        handler_ms=stats([row[1] for row in trace]),
        paint_ms=stats([row[3] for row in painted]),
        input_to_paint_ms=stats([row[2]-row[0] for row in painted]),
        frame_interval_ms=stats([b[2]-a[2] for a,b in zip(painted, painted[1:])]),
        cpu_one_core_pct=round(cpu_used*100/elapsed, 2),
        gui_one_core_pct=round(main_used*100/elapsed, 2),
        before_mib=before, after_mib=after, settings_writes=writes,
    )


def edits(update, count=20):
    samples = []
    for i in range(count):
        start = perf_counter()
        update(i)
        QApplication.processEvents()
        samples.append(perf_counter()-start)
    return stats(samples)


def controls(w):
    w.mode_text_button.click()
    result = {}
    result["font_size"] = edits(lambda i: w.font_size.setValue(3 + i*.25))
    result["opacity"] = edits(lambda i: w.opacity.setValue(20 + 4*i))
    result["margin"] = edits(lambda i: w.margin.setValue(i))
    anchors = tuple(w._position_buttons.values())
    result["anchor"] = edits(lambda i: anchors[i%9].click())
    result["text"] = edits(lambda i: w.text_input.setText(f"© 山海影像 {i}"))
    picker = w.font_picker
    styles = picker.style_combo
    if styles.count() >= 2:
        result["style"] = edits(lambda i: styles.setCurrentIndex((i+1)%2))
    families = (picker.family.currentIndex(), picker.family.findText("Microsoft YaHei UI"))
    if min(families) >= 0 and families[0] != families[1]:
        result["family"] = edits(lambda i: picker.family.setCurrentIndex(families[(i+1)%2]))
    result["mode"] = edits(lambda i: w._set_mode("text" if i%2 else "image"))
    w.mode_image_button.click()
    result["logo_size"] = edits(lambda i: w.image_scale.setValue(15+i))
    result["logo_opacity"] = edits(lambda i: w.opacity.setValue(40+i))
    result["window"] = edits(lambda i: w.resize(1160 + 6*i, 750 + 4*i))
    return result


def main():
    app = QApplication([])
    root = Path(__file__).parent / "_artifacts" / "preview-perf" / uuid4().hex[:10]
    root.mkdir(parents=True)
    sources = []
    for mp, size in ((24, (6000, 4000)), (33, (7040, 4688))):
        horizontal = root / f"{mp}-横.jpg"
        make_sample(horizontal, size)
        vertical = root / f"{mp}-竖.jpg"
        with Image.open(horizontal) as photo:
            exif = Image.Exif()
            exif[274] = 6
            photo.save(vertical, exif=exif, quality=90)
        sources.extend((horizontal, vertical))
    logo = root / "印章.png"
    with Image.new("RGBA", (1200, 480)) as stamp:
        draw = ImageDraw.Draw(stamp)
        draw.ellipse((28, 24, 450, 448), outline="#ffffffdd", width=22)
        draw.text((490, 52), "LENS", fill="white", font_size=264)
        stamp.save(logo)
    with patch("photowatermark.app.ImagePreview", TimedCanvas):
        w = isolated_window(root)
    try:
        w.show()
        w.resize(1320, 840)
        assert w.font_picker._worker.wait(5000)
        QTest.qWait(180)
        frame = w.frameGeometry()
        report = dict(python=sys.executable, cwd=str(Path.cwd()), platform=app.platformName(),
                      implementation=inspect.getfile(ImagePreview), command=[sys.executable, *sys.orig_argv[1:]],
                      visible=w.isVisible(), minimized=w.isMinimized(), hwnd=int(w.winId()),
                      on_screen=w.screen().availableGeometry().contains(frame), geometry=frame.getRect(),
                      scale=w.devicePixelRatioF(), runs={})
        assert report["visible"] and report["hwnd"] and report["on_screen"] and not report["minimized"]
        assert report["platform"] == "windows"
        w._open_logo(logo)
        w.text_input.setText("© 山海影像")
        for path in sources:
            w.load_image(path)
            wait_for_single(w)
            for mode in ("text", "image"):
                w._set_mode(mode)
                w._position_changed("center")
                QTest.qWait(90)
                measures = drag(w)
                measures.update(preview=w.image_view._photo_size, original=w._photo.original_size,
                                canvas=w.image_view.size().toTuple())
                report["runs"][f"{path.stem}-{mode}"] = measures
        report["edits_ms"] = controls(w)
        large = root / "大印章.png"
        with Image.new("RGBA", (4096, 2048), "#ffffff90") as stamp:
            stamp.save(large)
        w._open_logo(large)
        if w._logo_loader:
            assert w._logo_loader.wait(15000)
        QApplication.processEvents()
        assert w._watermark_image.size == (4096, 2048) and w._overlay_bounds
        report["edits_ms"]["large_logo_size"] = edits(lambda i: w.image_scale.setValue(15+i))
        if "--stress" in sys.argv:
            report["stress_mib"] = []
            report["stress_runs"] = []
            for cycle in range(12):
                w._set_mode("image" if cycle%2 else "text")
                record = drag(w, seconds=1, hz=240)
                report["stress_runs"].append(record)
                edits(lambda i: w.opacity.setValue(16+i%80), 160)
                edits(lambda i: w.font_size.setValue(3+(i%40)*.1), 40)
                gc.collect()
                report["stress_mib"].append(memory_mib())
            # Unpaced burst. Keep only ten samples; use the event loop for coalescing.
            report["burst_mib"] = []
            view = w.image_view
            for cycle in range(10):
                w._set_mode("image" if cycle%2 else "text")
                w._position_changed("center")
                send(view, QEvent.Type.MouseButtonPress, view._mark_rect().center())
                assert view._dragging
                for j in range(1000):
                    point = view._photo_rect().center() + QPointF(j%100, 5)
                    send(view, QEvent.Type.MouseMove, point)
                    w.opacity.setValue(20+j%80)
                    if j%20 == 0:
                        app.processEvents()
                send(view, QEvent.Type.MouseButtonRelease, point)
                app.processEvents()
                gc.collect()
                report["burst_mib"].append(memory_mib())
    finally:
        w.close()
    with (root / "report.json").open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    print(root)


if __name__ == "__main__":
    main()
