"""Launch the actual Windows EXE and check its own Win32 window on the desktop."""
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "dist" / "PhotoWatermark" / "PhotoWatermark.exe"


SINGLE = "--single" in sys.argv
if SINGLE:
    EXE = ROOT / "dist" / "PhotoWatermark-Windows-x64.exe"


def child_processes(pid):
    # PyInstaller onefile starts a second process after extraction.
    cmd = f'Get-CimInstance Win32_Process -Filter "ParentProcessId={pid}" | Select-Object -ExpandProperty ProcessId'
    result = subprocess.check_output(["powershell.exe", "-NoProfile", "-Command", cmd],
                                     creationflags=subprocess.CREATE_NO_WINDOW)
    return {int(value) for value in result.split()}


def check_window():
    user = ct.WinDLL("user32", use_last_error=True)
    user.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
    callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user.MonitorFromWindow.restype = wt.HMONITOR
    user.GetMonitorInfoW.argtypes = [wt.HMONITOR, ct.c_void_p]

    class MonitorInfo(ct.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]

    env = os.environ.copy()
    for name in ("QT_QPA_PLATFORM", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    # Do not let a Qt or Python installation on PATH satisfy a missing distribution DLL.
    windows = os.environ["SystemRoot"]
    env["PATH"] = os.pathsep.join([str(Path(windows) / "System32"), windows])
    started = time.monotonic()
    process = subprocess.Popen([str(EXE)], cwd=EXE.parent, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
    found = []
    owners = {process.pid}

    @callback
    def visit(handle, _):
        pid = wt.DWORD()
        user.GetWindowThreadProcessId(handle, ct.byref(pid))
        if pid.value in owners and user.IsWindowVisible(handle):
            title = ct.create_unicode_buffer(256)
            user.GetWindowTextW(handle, title, len(title))
            if title.value == "PhotoWatermark":
                found.append(handle)
        return True

    report = dict(python=sys.executable, command=str(EXE), cwd=str(EXE.parent), pid=process.pid)
    try:
        while process.poll() is None and not found and time.monotonic() - started < 30:
            if SINGLE and len(owners) == 1:
                owners.update(child_processes(process.pid))
            user.EnumWindows(visit, 0)
            if not found:
                time.sleep(0.08)
        if not found:
            raise RuntimeError("The packaged window did not appear")
        hwnd = found[0]
        report["first_visible_ms"] = round((time.monotonic() - started) * 1000)
        time.sleep(2.5)
        rect = wt.RECT()
        info = MonitorInfo(ct.sizeof(MonitorInfo))
        if not (user.GetWindowRect(hwnd, ct.byref(rect)) and
                user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 0), ct.byref(info))):
            raise RuntimeError("Cannot determine the window and display bounds")
        screen = info.monitor
        report.update(hwnd=hwnd, running=process.poll() is None, visible=bool(user.IsWindowVisible(hwnd)),
                      minimized=bool(user.IsIconic(hwnd)), hung=bool(user.IsHungAppWindow(hwnd)),
                      dpi=user.GetDpiForWindow(hwnd),
                      rect=[rect.left, rect.top, rect.right, rect.bottom],
                      screen=[screen.left, screen.top, screen.right, screen.bottom],
                      inside_screen=(screen.left <= rect.left < rect.right <= screen.right and
                                     screen.top <= rect.top < rect.bottom <= screen.bottom))
    finally:
        if found and process.poll() is None:
            user.PostMessageW(found[0], 0x0010, 0, 0)  # WM_CLOSE, only to the test process
        try:
            stdout, stderr = process.communicate(timeout=12)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.communicate()
            raise
        report.update(exit_code=process.returncode, stderr=stderr.decode("utf-8", "replace"),
                      stdout=stdout.decode("utf-8", "replace"))
        print(json.dumps(report, indent=2))
    if (not all(report[k] for k in ("running", "visible", "inside_screen"))
            or report["minimized"] or report["hung"] or process.returncode or stderr):
        raise RuntimeError("Packaged application did not pass the desktop check")


if __name__ == "__main__":
    check_window()
