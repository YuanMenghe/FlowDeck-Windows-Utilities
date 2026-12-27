import tempfile
import threading
import unittest
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE

import result_note
import translation_draft
import word_reader


class VisibilityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.src = self.root/"sample.docx"
        doc = Document()
        private = doc.styles.add_style("Internal",WD_STYLE_TYPE.CHARACTER)
        private.font.hidden = True
        child = doc.styles.add_style("InternalChild",WD_STYLE_TYPE.CHARACTER)
        child.base_style = private
        hidden_paragraph = doc.styles.add_style("InternalParagraph",WD_STYLE_TYPE.PARAGRAPH)
        hidden_paragraph.font.hidden = True
        p = doc.add_paragraph("Public ")
        p.add_run("SENSITIVE_ONE",style=child)
        p.add_run("Visible").font.hidden = False
        doc.add_paragraph("SENSITIVE_TWO",style=hidden_paragraph)
        cell = doc.add_table(1,1).cell(0,0).paragraphs[0]
        cell.add_run("Cell")
        cell.add_run("SENSITIVE_THREE",style=private)
        head = doc.sections[0].header.paragraphs[0]
        head.add_run("Header")
        head.add_run("SENSITIVE_FOUR",style=child)
        doc.save(self.src)

    def test_bilingual_and_note(self):
        original = self.src.read_bytes()
        dst = self.root/"dual.docx"
        seen = []
        def batch(items):
            seen.extend(i["text"] for i in items)
            return [dict(i,text=i["text"].upper()) for i in items]
        result = translation_draft.translate(self.src,dst,batch,threading.Event(),True)
        self.assertEqual(sum("隐藏文字" in w for w in result["warnings"]),1)
        self.assertEqual(original,self.src.read_bytes())
        self.assertNotIn("SENSITIVE","".join(seen))
        self.assertCountEqual(seen,["Public [[FD1]]Visible","Cell","Header"])
        with ZipFile(dst) as archive:
            raw = archive.read("word/document.xml")+archive.read("word/header1.xml")
            self.assertEqual(raw.count(b"SENSITIVE"),4)
        for path in (self.src,dst):
            text = result_note.readable(result_note.snapshot(path))
            self.assertNotIn("SENSITIVE",text)
            self.assertIn("Public Visible",text)
        self.assertIn("PUBLIC VISIBLE",text)

    def test_reading_copy(self):
        for suffix in (".md",".html"):
            dest = self.root/("copy"+suffix)
            word_reader.Reader(self.src,dest).write()
            output = dest.read_text("utf8")
            self.assertNotIn("SENSITIVE",output)
            self.assertIn("Visible",output)
            self.assertIn("Cell",output)
