import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from docx import Document
from docx.shared import Pt,Mm
from docx.oxml.ns import qn
import pymupdf
import convert_local,convert_ui,notes_ui,translation_draft,word_layout


class LayoutTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.sample=self.root/"样例.docx"
        doc=Document()
        doc.add_paragraph("PRIVATE-SAMPLE-TEXT")
        doc.sections[0].header.paragraphs[0].text="PRIVATE-HEADER"
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        doc.part.relate_to("https://example.org/private-sample",RT.HYPERLINK,is_external=True)
        section=doc.sections[0]
        section.page_width=Mm(297)
        section.page_height=Mm(210)
        section.left_margin=Mm(19)
        section.right_margin=Mm(22)
        normal=doc.styles["Normal"]
        normal.font.name="Arial"
        normal.font.size=Pt(12.5)
        normal.element.rPr.rFonts.set(qn("w:eastAsia"),"微软雅黑")
        normal.paragraph_format.line_spacing=1.5
        doc.save(self.sample)
        self.source=self.root/"表格.pdf"
        with pymupdf.open() as pdf:
            page=pdf.new_page(width=580,height=280)
            page.insert_text((40,38),"Open the file.",fontsize=18)
            for x in (20,290,560):
                page.draw_line((x,60),(x,240),width=1)
            for y in (60,150,240):
                page.draw_line((20,y),(560,y),width=1)
            for x,y,value in [(42,112,"Name"),(320,112,"Rate"),(42,202,"Group"),(320,202,"12.5%")]:
                page.insert_text((x,y),value,fontsize=21)
            pdf.save(self.source)
        self.layout,missing=word_layout.read_sample(self.sample)
        self.assertFalse(missing)

    def check_output(self,path):
        doc=Document(path)
        self.assertEqual(len(doc.inline_shapes),1)
        self.assertEqual(doc.tables[0].cell(1,1).text,"12.5%")
        self.assertAlmostEqual(doc.sections[0].left_margin.mm,19,delta=.05)
        self.assertAlmostEqual(doc.sections[0].right_margin.mm,22,delta=.05)
        self.assertAlmostEqual(doc.sections[0].page_width.mm,297,delta=.05)
        self.assertEqual(doc.styles["Normal"].font.name,"Arial")
        self.assertEqual(doc.styles["Normal"].font.size.pt,12.5)
        self.assertEqual(doc.styles["Normal"].paragraph_format.line_spacing,1.5)
        self.assertEqual(doc.styles["Normal"].element.rPr.rFonts.get(qn("w:eastAsia")),"微软雅黑")
        self.assertEqual(word_layout.read_sample(path)[0],self.layout)
        with ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith((".xml",".rels")):
                    self.assertNotIn(b"private-",z.read(n).lower())

    def test_batch_and_private_parts(self):
        original=self.sample.read_bytes()
        out=self.root/"结果.docx"
        q=queue.Queue()
        convert_ui.run_batch([(self.source,out)],threading.Event(),q,layout=self.layout)
        q.get()
        self.assertEqual(q.get(),(0,"完成",""))
        self.check_output(out)
        self.assertEqual(self.sample.read_bytes(),original)
        self.assertFalse(list(self.root.glob(".flowdeck-*")))
        with self.assertRaises(FileExistsError):
            convert_local.convert(self.source,out,layout=self.layout)

    def test_translation(self):
        out=self.root/"译文.docx"
        def translate(blocks):
            return [dict(b,text=b["text"].replace("Open the file.","请打开文件。")) for b in blocks]
        translation_draft.translate(self.source,out,translate,threading.Event(),True,layout=self.layout)
        self.check_output(out)
        text="".join(p.text for p in Document(out).paragraphs)
        self.assertIn("请打开文件。",text)
        self.assertIn("Open the file.",text)

    def test_bad_settings(self):
        for bad in [dict(size=0),dict(spacing="nan"),dict(width=100,left=50,right=50),
                    dict(font="bad\nname"),dict(size=9.1),dict(extra=True)]:
            with self.assertRaises(ValueError):word_layout.validate({**self.layout,**bad})
        with self.assertRaises(ValueError):
            convert_local.convert(self.source,self.root/"bad.docx",layout={"size":10})
        self.assertFalse((self.root/"bad.docx").exists())

    def test_dialog(self):
        import tkinter as tk
        from tkinter import ttk
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        widget=convert_ui.present(ui)
        widget.files=[self.source]
        widget.plan(".docx")
        self.assertTrue(widget.template.winfo_manager())
        def controls():
            widget.template.invoke()
            dlg=next(w for w in ui.root.winfo_children() if isinstance(w,tk.Toplevel))
            frame=dlg.winfo_children()[0]
            return {w.cget("text"):w for w in frame.winfo_children()[-1].winfo_children() if isinstance(w,ttk.Button)}
        buttons=controls()
        with patch("tkinter.filedialog.askopenfilename",return_value=str(self.sample)):
            buttons["读取 DOCX…"].invoke()
        buttons["应用"].invoke()
        self.assertEqual(widget.layout,self.layout)
        widget.plan(".xlsx")
        self.assertFalse(widget.template.winfo_manager())
        widget.plan(".docx")
        controls()["取消"].invoke()
        self.assertEqual(widget.layout,self.layout)
        controls()["恢复自动"].invoke()
        self.assertIsNone(widget.layout)
