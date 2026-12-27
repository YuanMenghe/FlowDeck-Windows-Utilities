"""Opt-in desktop check. Requires pywin32 and an indexed workspace on Windows."""
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

import win32api
import win32gui as gui
import win32process

from verify_cache_sessions import ROOT, test_host


def windows(parent=None):
    handles = []
    collect = lambda h, _: handles.append(h) or True
    if parent is None:
        gui.EnumWindows(collect, None)
    else:
        gui.EnumChildWindows(parent, collect, None)
    return set(handles)


def matches(hwnd, query, exe):
    try:
        if not gui.GetClassName(hwnd).upper().startswith("EVERYTHING"):
            return False
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        process = win32api.OpenProcess(0x410, False, pid)
        try:
            if Path(win32process.GetModuleFileNameEx(process, 0)) != exe:
                return False
        finally:
            process.Close()
        title = gui.GetWindowText(hwnd)
        return title == query or title.startswith(query + " - ")
    except (win32api.error, OSError):
        return False


def until(read, expected, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        value = read()
        if value == expected:
            return
        if time.monotonic() > deadline:
            raise RuntimeError(f"expected {expected}, observed {value}")
        time.sleep(.1)


def main(*, quoted=False, scoped=False):
    host = test_host()
    exe = next(p for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")
               if key in os.environ and
               (p := Path(os.environ[key]) / "Everything/Everything.exe").is_file())
    token = secrets.token_hex(12)
    phrase = f"FlowDeck{token} 测试"
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as folder:
        root = Path(folder)
        scope = root / "测试 文件夹" if scoped else root
        if scoped:
            scope.mkdir()
            (root / f"{phrase} 范围外.txt").touch()
            query = f'"{scope}\\\" {phrase}'
        else:
            query = f'"{phrase}"' if quoted else phrase
        (root / f"FlowDeck{token} other.txt").touch()
        if quoted:
            (root / f"FlowDeck{token} 分开 测试.txt").touch()
        first = scope / f"{phrase} 甲.txt"
        first.touch()
        second = scope / f"{phrase} 乙.txt"
        before = windows()
        env=dict(os.environ,FLOWDECK_EVERYTHING_FIXTURE=token)
        if quoted:
            env["FLOWDECK_EVERYTHING_QUOTED"]="1"
        if scoped:
            env["FLOWDECK_EVERYTHING_SCOPE"]=str(scope)
        subprocess.run([host, "--ignored", "--exact", "native::everything_fixture"],
                       env=env,
                       check=True, timeout=15)

        def candidates():
            return [h for h in windows() - before if matches(h, query, exe)]

        try:
            until(lambda: len(candidates()), 1)
            hwnd, = candidates()
            def count():
                if not matches(hwnd, query, exe):
                    raise RuntimeError("Search window changed")
                views = [h for h in windows(hwnd) if gui.GetClassName(h) == "SysListView32"
                         and gui.IsWindowVisible(h)]
                if len(views) != 1:
                    return None
                return gui.SendMessageTimeout(views[0], 0x1004, 0, 0, 2, 1000)[1]

            until(count, 1)
            second.touch()
            until(count, 2)
            second.unlink()
            until(count, 1)
            first.unlink()
            until(count, 0)
        finally:
            # Also close this run's window if the program parsed its quotes differently.
            for handle in windows()-before:
                if token in gui.GetWindowText(handle) and matches(handle,gui.GetWindowText(handle),exe):
                    gui.PostMessage(handle,0x10,0,0)
                    until(lambda: bool(gui.IsWindowVisible(handle)),False)
    print("Everything:", "folder scope" if scoped else "quoted phrase" if quoted else "Chinese query",
          "distractor excluded, count 1 -> 2 -> 1 -> 0, closed")


if __name__ == "__main__":
    import argparse
    parser=argparse.ArgumentParser()
    query=parser.add_mutually_exclusive_group()
    query.add_argument("--quoted",action="store_true")
    query.add_argument("--scoped",action="store_true")
    args=parser.parse_args()
    main(quoted=args.quoted,scoped=args.scoped)
