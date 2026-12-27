"""Move package windows between actual monitor work areas on a private desktop."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
import uuid


def private_desktop(expected):
    user = c.windll.user32
    user.GetThreadDesktop.restype = w.HANDLE
    desk = user.GetThreadDesktop(c.windll.kernel32.GetCurrentThreadId())
    name = c.create_unicode_buffer(128)
    length = w.DWORD()
    assert user.GetUserObjectInformationW(w.HANDLE(desk), 2, name, c.sizeof(name), c.byref(length))
    assert expected.startswith("FlowDeckMonitorTransition") and name.value == expected


def monitors():
    import ui_theme

    _, info_type, _, read = ui_theme._work_area_api()
    scale_for_monitor = c.windll.shcore.GetScaleFactorForMonitor
    scale_for_monitor.argtypes = [w.HANDLE, c.POINTER(c.c_int)]
    callback = c.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, c.POINTER(w.RECT), w.LPARAM)
    screens = {}

    @callback
    def visit(handle, *_):
        info = info_type(c.sizeof(info_type))
        scale = c.c_int()
        if read(handle, c.byref(info)) and scale_for_monitor(handle, c.byref(scale)) == 0:
            work = info.work
            screens[scale.value] = (handle, (work.left, work.top, work.right, work.bottom))
        return True

    assert c.windll.user32.EnumDisplayMonitors(None, None, visit, 0)
    assert len(screens) >= 2, "Two monitors with different scaling are required"
    return screens


def descendants(root):
    for child in root.winfo_children():
        yield child
        yield from descendants(child)


def pump(root):
    for _ in range(32):
        root.update()
        time.sleep(.012)


def moves(root, screens, check):
    import ui_theme

    user = c.WinDLL("user32")
    user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
    user.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
    _, _, nearest, _ = ui_theme._work_area_api()
    ordered = sorted(screens)
    snapshots = []
    pump(root)
    for index, scale in enumerate((ordered[0], ordered[-1], ordered[0])):
        hwnd = int(root.frame(), 0)
        handle, (left,top,right,bottom) = screens[scale]
        x = left + 75
        y = top + 75 if index == 0 else bottom - 150
        assert user.SetWindowPos(hwnd, None, x, y, 820, 580, 0x0004 | 0x0010)
        pump(root)
        assert int(root.frame(), 0) == hwnd, "Tk changed the top-level window during the move"
        assert nearest(hwnd, 2) == handle, f"Did not reach {scale}% monitor"
        rect = w.RECT()
        assert user.GetWindowRect(hwnd, c.byref(rect))
        inside = left <= rect.left and top <= rect.top and rect.right <= right and rect.bottom <= bottom
        size = rect.right - rect.left, rect.bottom - rect.top
        snapshots.append(dict(scale=scale, size=size, inside_work_area=inside))
        assert inside, (snapshots, (rect.left,rect.top,rect.right,rect.bottom), (left,top,right,bottom))
        check()
    return snapshots


def exercise(package, work, desktop):
    private_desktop(desktop)
    sys.path.insert(0, str(package / "src"))
    from io import BytesIO
    from tkinter import Text
    from unittest.mock import patch
    from PIL import Image
    import capture_translate
    import notes_ui
    import rename_ui

    screens = monitors()
    paths = [work / "示例一.txt", work / "示例二.txt"]
    for path in paths:
        path.touch()

    def shown(root, widgets):
        for widget in widgets:
            x = widget.winfo_rootx() - root.winfo_rootx()
            y = widget.winfo_rooty() - root.winfo_rooty()
            assert widget.winfo_ismapped() and x >= 0 and y >= 0
            assert x + widget.winfo_width() <= root.winfo_width(), widget.cget("text")
            assert y + widget.winfo_height() <= root.winfo_height(), widget.cget("text")

    ui = notes_ui.Window()
    try:
        editor = rename_ui.present(ui)
        editor.load(paths)
        editor.replace(["改名一", "改名二"])
        editor.edit.tag_add("sel", "2.0", "2.end")
        expected = editor.edit.get("sel.first", "sel.last")
        def check_editor():
            shown(ui.root, (editor.apply_button, editor.commit_button))
            assert editor.edit.winfo_viewable()
            assert editor.edit.get("sel.first", "sel.last") == expected
            assert all(path.exists() for path in paths)
        rename = moves(ui.root, screens, check_editor)
    finally:
        ui.root.destroy()

    ui = notes_ui.Window()
    try:
        image = Image.new("RGB", (640,160), "white")
        rects = [(20,20,220,46), (20,60,220,86)]
        pages = (image, rects, ["Original one", "Original two"])
        stream = BytesIO()
        image.save(stream, "PNG")
        capture_translate.store_key("flowdeck-private-fixture-key")
        with patch.object(capture_translate,"recognize",return_value=pages), \
             patch.object(capture_translate,"request_batch",return_value=["初稿一","初稿二"]):
            ui.start("capture_translate", stream.getvalue())
            pump(ui.root)
            next(button for button in ui.buttons if button.cget("text")=="发送文字并翻译").invoke()
            pump(ui.root)
        area = next(child for child in descendants(ui.main) if isinstance(child, Text))
        area.insert("2.end", " · 已修订")
        expected = area.get("1.0","end-1c")
        def check_translation():
            shown(ui.root, ui.buttons)
            assert area.get("1.0","end-1c") == expected
        translation = moves(ui.root, screens, check_translation)
    finally:
        ui.root.destroy()

    ui = notes_ui.Window()
    try:
        recording = work / "合成回执.mp4"
        recording.write_bytes(b"fixture for receipt layout only")
        ui.start("recorded="+str(recording))
        receipt = moves(ui.root, screens, lambda: shown(ui.root, ui.buttons))
        assert [widget.cget("text") for widget in ui.buttons] == ["播放","打开文件夹","外部编辑","关闭"]
    finally:
        ui.root.destroy()
    return {"rename": rename, "translation": translation, "recording_receipt": receipt}


def verify(package, report):
    import win32event
    import win32process
    import win32service

    desktop = "FlowDeckMonitorTransition" + uuid.uuid4().hex
    handle = win32service.CreateDesktop(desktop, 0, 0x1ff, None)
    try:
        with tempfile.TemporaryDirectory(prefix="fd-monitor-transition-") as tmp:
            root = Path(tmp)
            runtime = package / "runtime" / "python.exe"
            args = [str(runtime), "-I", "-B", str(Path(__file__).resolve()),
                    "--worker", str(package), tmp, desktop]
            startup = win32process.STARTUPINFO()
            startup.lpDesktop = desktop
            proc, thread, _, _ = win32process.CreateProcess(
                str(runtime), subprocess.list2cmdline(args), None, None, False, 0x08000000,
                dict(os.environ, LOCALAPPDATA=tmp, APPDATA=tmp), tmp, startup,
            )
            thread.Close()
            try:
                if win32event.WaitForSingleObject(proc, 30000) != 0:
                    win32process.TerminateProcess(proc, 1)
                    win32event.WaitForSingleObject(proc, 5000)
                    raise TimeoutError("Monitor transition test")
                if win32process.GetExitCodeProcess(proc):
                    raise RuntimeError((root / "error").read_text(encoding="utf-8"))
            finally:
                proc.Close()
            result = json.loads((root / "result.json").read_text(encoding="utf-8"))
    finally:
        handle.CloseDesktop()
    report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(result)


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        package, work, desktop = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
        try:
            data = exercise(package, work, desktop)
            (work / "result.json").write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            (work / "error").write_text(traceback.format_exc(), encoding="utf-8")
            raise
    else:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]))
