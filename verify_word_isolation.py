"""Exercise real Word cancellation while a separate unsaved test document stays open."""
import json
from pathlib import Path
import sys
import tempfile
import time

import docx
import pymupdf
import win32api
import win32event
import win32process
from win32com.client import DispatchEx

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from convert_local import convert


def new_word(before):
    found = set()
    for pid in set(win32process.EnumProcesses()) - before:
        try:
            handle = win32api.OpenProcess(0x410, False, pid)
            try:
                if Path(win32process.GetModuleFileNameEx(handle, 0)).name.lower() == "winword.exe":
                    found.add(pid)
            finally:
                handle.Close()
        except win32api.error:
            continue
    return found


class StopBeforePublish:
    def __init__(self, folder, before):
        self.folder = folder
        self.before = before
        self.active = False
        self.triggered = False

    def is_set(self):
        if not any(self.folder.glob(".flowdeck-*/result.pdf")):
            return False
        self.active = bool(new_word(self.before))
        self.triggered = True
        return True


def exercise(folder, app, draft, pid):
    marker = "FlowDeck unsaved test 12.5%"
    draft.Content.Text = marker
    original = draft.Content.Text
    links = app.Options.UpdateLinksAtOpen
    before = set(win32process.EnumProcesses())
    source = folder / "示例.docx"
    sample = docx.Document()
    sample.add_paragraph("FlowDeck PDF 42.5%")
    sample.save(source)
    data = source.read_bytes()
    stop = StopBeforePublish(folder, before)
    for phase in ("cancel", "retry"):
        target = folder / (phase + ".pdf")
        print(phase, flush=True)
        if phase == "cancel":
            try:
                convert(source, target, stop, timeout=120)
            except InterruptedError:
                assert stop.triggered and not target.exists()
            else:
                raise AssertionError("Conversion was not cancelled")
        else:
            convert(source, target, timeout=120)
            with pymupdf.open(target) as pdf:
                assert "42.5%" in pdf[0].get_text() and marker not in pdf[0].get_text()
        end = time.monotonic() + 8
        while new_word(before) and time.monotonic() < end:
            time.sleep(.2)
        assert not new_word(before)
        assert not list(folder.glob(".flowdeck-*"))
        assert source.read_bytes() == data
        assert app.Documents.Count == 1 and not draft.Saved and draft.Content.Text == original
        assert app.Options.UpdateLinksAtOpen == links
        assert win32process.GetWindowThreadProcessId(draft.Windows(1).Hwnd)[1] == pid
    return dict(cancelled_before_publish=stop.triggered, second_word_alive_at_cancel=stop.active,
                retry_pdf_read=True, unsaved_text_preserved=True, staging_clean=True,
                source_unchanged=True, other_word_exited=True)


def main():
    existing = set(win32process.EnumProcesses())
    app = DispatchEx("Word.Application")
    if app.Visible or app.Documents.Count:
        raise RuntimeError("No isolated Word instance")
    draft = app.Documents.Add(Visible=False)
    pid = win32process.GetWindowThreadProcessId(draft.Windows(1).Hwnd)[1]
    if pid in existing or not pid:
        draft.Close(0)
        raise RuntimeError("Cannot verify test process")
    handle = None
    try:
        try:
            handle = win32api.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE only
            with tempfile.TemporaryDirectory() as folder:
                result = exercise(Path(folder), app, draft, pid)
        finally:
            draft.Close(0)
            if not app.Documents.Count and not app.Visible:
                app.Quit(0)
            del draft, app
        assert win32event.WaitForSingleObject(handle, 30000) == 0, "Draft Word did not exit"
        result["draft_word_exited"] = True
        assert result["second_word_alive_at_cancel"], "Cancellation came after Word exited"
    finally:
        if handle is not None:
            handle.Close()
    print(result)
    (ROOT.parent / "FlowDeck-word-isolation.json").write_text(json.dumps(result, indent=2), "utf8")


if __name__ == "__main__":
    main()
