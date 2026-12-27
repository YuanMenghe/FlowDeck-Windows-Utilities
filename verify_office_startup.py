"""Cancel at the first observed Excel, Word or PowerPoint process during startup."""
from pathlib import Path
import json
import tempfile
import time
import unittest

import docx
import openpyxl
import pptx
from verify_office_isolation import ROOT, convert_local, office_pids, frames


class Startup(unittest.TestCase):
    def exercise(self, name, ext, create):
        self.assertFalse(office_pids(name), "Close existing test instances first")
        if name == "POWERPNT":
            self.assertFalse(frames())
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch)
            source = folder / ("启动测试" + ext)
            create(str(source))
            original = source.read_bytes()
            target = folder / "out.pdf"
            class Cancel:
                seen = False
                def is_set(self):
                    if not office_pids(name):
                        return False
                    self.seen = not any(folder.glob(".flowdeck-*/.office-ready"))
                    return True
            event = Cancel()
            with self.assertRaises(InterruptedError):
                convert_local.convert(source, target, event, timeout=120)
            self.assertTrue(event.seen, "Missed the startup window")
            deadline = time.monotonic() + 20
            while office_pids(name) and time.monotonic() < deadline:
                time.sleep(.2)
            self.assertFalse(office_pids(name))
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(list(folder.iterdir()), [source])

    def test_word(self):
        self.exercise("WINWORD", ".docx", docx.Document().save)

    def test_excel(self):
        self.exercise("EXCEL", ".xlsx", openpyxl.Workbook().save)

    def test_powerpoint(self):
        self.exercise("POWERPNT", ".pptx", pptx.Presentation().save)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    if result.testsRun == 3 and not result.skipped:
        report = dict(startup_cancel=["Excel", "PowerPoint", "Word"],
                      source_unchanged=True, staging_clean=True, remaining=0)
        (ROOT.parent / "FlowDeck-office-startup.json").write_text(json.dumps(report, indent=2), "utf8")
