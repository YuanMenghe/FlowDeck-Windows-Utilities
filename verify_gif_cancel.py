"""Run the GIF control test in a non-input Windows desktop. Pass the Rust test exe."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import win32event
import win32process
import win32service


def verify(exe):
    name = "FlowDeckGifTest" + uuid.uuid4().hex
    desk = win32service.CreateDesktop(name, 0, 0x1ff, None)
    try:
        for language in ("zh", "en", "zh"):
            run_session(exe, name, language)
    finally:
        desk.CloseDesktop()


def run_session(exe, name, language):
    with tempfile.TemporaryDirectory() as folder:
        profile = Path(folder) / "FlowDeck"
        if language == "en":
            profile.mkdir()
            (profile / "language.txt").write_bytes(b"en")
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = name
        args = [exe, "gif_cancel_on_private_desktop", "--ignored", "--test-threads=1"]
        proc, thread, _, _ = win32process.CreateProcess(
            exe, subprocess.list2cmdline(args), None, None, False, 0x08000000,
            dict(os.environ, FD_GIF_DESKTOP=name, LOCALAPPDATA=folder), folder, startup)
        thread.Close()
        try:
            if win32event.WaitForSingleObject(proc, 90000) != 0:
                win32process.TerminateProcess(proc, 1)
                win32event.WaitForSingleObject(proc, 5000)
                trace = Path(folder) / "stage"
                raise TimeoutError(trace.read_text() if trace.exists() else os.listdir(folder))
            assert win32process.GetExitCodeProcess(proc) == 0
        finally:
            proc.Close()
        if language == "en":
            assert (profile / "language.txt").read_bytes() == b"en"
            (profile / "language.txt").unlink()
            profile.rmdir()
        assert sorted(os.listdir(folder)) == [f"route-{i}.txt" for i in range(3)]
        results = [p.read_text() for p in sorted(Path(folder).iterdir())]
        assert all(result.startswith(language + " ") for result in results)
        print(results)


if __name__ == "__main__":
    verify(str(Path(sys.argv[1]).resolve(strict=True)))
