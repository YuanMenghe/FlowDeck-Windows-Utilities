"""Integration test with hidden, synthetic Excel and PowerPoint drafts only."""
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest

import openpyxl
import pptx
import pymupdf
import win32api
import win32event
import win32gui
import win32process
from win32com.client import DispatchEx

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
import convert_local
import office_pdf


def frames():
    windows = []
    def visit(hwnd, _):
        if win32gui.GetClassName(hwnd) == "PPTFrameClass":
            windows.append(hwnd)
    win32gui.EnumWindows(visit, None)
    return windows


def office_pids(name):
    found = set()
    for pid in win32process.EnumProcesses():
        try:
            handle = win32api.OpenProcess(0x410, False, pid)
            try:
                if Path(win32process.GetModuleFileNameEx(handle, 0)).stem.upper() == name:
                    found.add(pid)
            finally:
                handle.Close()
        except win32api.error:
            continue
    return found


class Cancel:
    def __init__(self, folder):
        self.folder = folder
        self.seen = False

    def is_set(self):
        self.seen = any(self.folder.glob(".flowdeck-*/result.pdf"))
        return self.seen


class Isolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def clean(self, name, expected):
        deadline = time.monotonic() + 20
        while office_pids(name) != expected and time.monotonic() < deadline:
            time.sleep(.25)
        self.assertEqual(office_pids(name), expected)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertFalse(list(self.folder.glob(".flowdeck-*")))

    def draft(self, name):
        self.assertFalse(office_pids(name), "Office already running, defer this test")
        excel = name == "EXCEL"
        if not excel:
            self.assertFalse(frames())
        before = set(win32process.EnumProcesses())
        app = DispatchEx("Excel.Application" if excel else "PowerPoint.Application")
        hwnd = app.HWND if excel else office_pdf.new_frame(frames)
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        self.assertTrue(pid and pid not in before)
        docs = app.Workbooks if excel else app.Presentations
        self.assertFalse(app.Visible or docs.Count)
        self.app, self.docs, self.pid = app, docs, pid
        self.handle = win32api.OpenProcess(0x100000, False, pid)
        self.addCleanup(self.close_draft)
        self.doc = docs.Add() if excel else docs.Add(0)

    def close_draft(self):
        if not hasattr(self, "app"):
            return
        try:
            if hasattr(self, "doc"):
                if self.doc_is_excel:
                    self.doc.Close(False)
                else:
                    self.doc.Saved = -1
                    self.doc.Close()
                del self.doc
            if not self.docs.Count and not self.app.Visible:
                self.app.Quit()
            del self.docs, self.app
            self.assertEqual(win32event.WaitForSingleObject(self.handle, 30000), 0)
        finally:
            self.handle.Close()

    def retry(self):
        dest = self.folder / "retry.pdf"
        convert_local.convert(self.source, dest, timeout=120)
        with pymupdf.open(dest) as pdf:
            self.assertEqual(len(pdf), 1)
            text = pdf[0].get_text()
            self.assertIn("42.5%", text)
            self.assertNotIn("DRAFT", text)

    def cancel(self):
        stop = Cancel(self.folder)
        dest = self.folder / "cancel.pdf"
        with self.assertRaises(InterruptedError):
            convert_local.convert(self.source, dest, stop, timeout=120)
        self.assertTrue(stop.seen)
        self.assertFalse(dest.exists())

    def test_excel(self):
        self.source = self.folder / "临时表格.xlsx"
        book = openpyxl.Workbook()
        book.active["A1"] = .425
        book.active["A1"].number_format = "0.0%"
        book.save(self.source)
        self.original = self.source.read_bytes()
        self.doc_is_excel = True
        self.draft("EXCEL")
        self.doc.Worksheets(1).Cells(1, 1).Value = "DRAFT"
        self.doc.Worksheets(1).Cells(2, 1).Formula = "=21*2"
        self.assertFalse(self.doc.Saved)
        for operation in (self.cancel, self.retry):
            operation()
            self.clean("EXCEL", {self.pid})
            self.assertEqual(self.docs.Count, 1)
            self.assertFalse(self.doc.Saved)
            self.assertEqual(self.doc.Worksheets(1).Cells(1, 1).Value, "DRAFT")
            self.assertEqual(self.doc.Worksheets(1).Cells(2, 1).Formula, "=21*2")
        self.close_draft()
        self.clean("EXCEL", set())

    def test_powerpoint(self):
        self.source = self.folder / "临时幻灯片.pptx"
        deck = pptx.Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(300000, 300000, 4000000, 1000000).text = "42.5%"
        deck.save(self.source)
        self.original = self.source.read_bytes()
        self.doc_is_excel = False
        self.draft("POWERPNT")
        self.doc.Slides.Add(1, 12).Shapes.AddTextbox(1, 20, 20, 200, 50).TextFrame.TextRange.Text = "DRAFT"
        self.assertFalse(self.doc.Saved)
        dest = self.folder / "busy.pdf"
        with self.assertRaises(RuntimeError) as busy:
            convert_local.convert(self.source, dest, timeout=120)
        self.assertEqual(str(busy.exception), office_pdf.FAILURES[41])
        self.assertFalse(dest.exists())
        self.clean("POWERPNT", {self.pid})
        self.assertFalse(self.doc.Saved)
        self.assertEqual(self.docs.Count, 1)
        self.assertEqual(self.doc.Slides(1).Shapes(1).TextFrame.TextRange.Text, "DRAFT")
        self.close_draft()
        self.clean("POWERPNT", set())
        for operation in (self.cancel, self.retry):
            operation()
            self.clean("POWERPNT", set())


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    if result.testsRun == 2 and not result.skipped:
        report = dict(excel=["preserve_text_formula", "cancel", "retry"],
                      powerpoint=["refuse_existing", "preserve_slide", "cancel", "retry"],
                      source_unchanged=True, staging_clean=True, hidden_drafts=True)
        (ROOT.parent / "FlowDeck-office-isolation.json").write_text(json.dumps(report, indent=2), "utf8")
