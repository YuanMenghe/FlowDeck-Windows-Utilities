from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import os
import threading
import zipfile
from unittest.mock import Mock,patch
import pymupdf
from PIL import Image
from pptx import Presentation
from openpyxl import Workbook
import office_pdf
from convert_local import convert,supported_targets
from convert_ui import common


class Tests(unittest.TestCase):
    def test_startup_handshake(self):
        import convert_local as c
        from contextlib import chdir
        proc=Mock()
        proc.poll.return_value=None
        with chdir(self.folder),patch.dict(os.environ,FLOWDECK_OFFICE_STAGE=str(self.folder)):
            self.assertFalse(c._office_cancelled())
            c._wait_office_startup(proc,self.folder,grace=0)
            self.assertTrue(c._office_cancelled(isolated=True))
            self.assertFalse(Path(".office-ready").exists())
            Path(".office-cancel").unlink()
            self.assertFalse(c._office_cancelled(isolated=True))
            with patch.object(c.time,"sleep",side_effect=AssertionError):
                c._wait_office_startup(proc,self.folder)
            self.assertTrue(c._office_cancelled())
            with patch.dict(os.environ,FLOWDECK_OFFICE_STAGE=str(self.folder.parent)):
                self.assertFalse(c._office_cancelled())

    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder=Path(directory.name)
        self.pdf=self.folder/"测试.pdf"
        self.xlsx=self.folder/"图表.xlsx"
        self.pptx=self.folder/"讲义.pptx"
        self.png=Path(__file__).resolve().parents[1]/"icons/petal32.png"

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_OFFICE") and os.getenv("FLOWDECK_TEST_WORD"),"isolated Office batch")
    def test_same_stem_batch(self):
        from docx import Document
        from convert_ui import targets,run_batch
        import queue
        sources=[self.pdf.with_suffix(ext) for ext in (".docx",".xlsx",".pptx")]
        doc=Document()
        doc.add_paragraph("Word204")
        doc.save(sources[0])
        book=Workbook()
        book.active["A1"]="Excel205"
        book.active.column_dimensions["A"].width=30
        book.save(sources[1])
        deck=Presentation()
        deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text="PPT206"
        deck.save(sources[2])
        before=[p.read_bytes() for p in sources]
        self.pdf.write_bytes(b"keep")
        self.assertEqual(common(sources),[".pdf"])
        outputs=targets(sources,".pdf")
        self.assertEqual([p.name for p in outputs],[f"测试 ({n}).pdf" for n in (2,3,4)])
        events=queue.Queue()
        run_batch(list(zip(sources,outputs)),threading.Event(),events)
        self.assertEqual([p.read_bytes() for p in sources],before)
        self.assertEqual(self.pdf.read_bytes(),b"keep")
        self.assertEqual([r for r in iter(events.get,None) if r[1]!="处理中"],
                         [(i,"完成","") for i in range(3)])
        for output,marker in zip(outputs,("Word204","Excel205","PPT206")):
            with pymupdf.open(output) as pdf:
                self.assertIn(marker,pdf[0].get_text())

    def test_image(self):
        self.assertIn(".pdf",supported_targets(self.png))
        convert(self.png,self.pdf)
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(len(doc),1)
            self.assertTrue(doc[0].get_images())
        with self.assertRaises(FileExistsError):
            convert(self.png,self.pdf)

    def test_multipage(self):
        tiff=self.folder/"multi.tiff"
        with Image.open(self.png) as im:
            im.save(tiff,save_all=True,append_images=[im.copy()])
        convert(tiff,self.pdf)
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(len(doc),2)

    def test_cancel(self):
        flag=threading.Event()
        flag.set()
        with self.assertRaises(InterruptedError):
            convert(self.png,self.pdf,flag)
        self.assertFalse(self.pdf.exists())

    def test_delayed_and_ambiguous_frames(self):
        with patch("office_pdf.time.sleep"):
            self.assertEqual(office_pdf.new_frame(Mock(side_effect=[[],[],[17]])),17)
            for value in ([],[19,20]):
                with self.assertRaises(office_pdf.IsolationError) as error:
                    office_pdf.new_frame(Mock(return_value=value))
                self.assertEqual(error.exception.code,42)

    def test_refuse_existing(self):
        app=Mock()
        app.HWND=99
        with patch("win32com.client.DispatchEx",return_value=app),\
             patch("win32process.EnumProcesses",return_value=[111]),\
             patch("win32process.GetWindowThreadProcessId",return_value=(1,111)):
            with self.assertRaises(RuntimeError):
                office_pdf._office(self.xlsx,self.pdf)
        app.Workbooks.Open.assert_not_called()
        app.Quit.assert_not_called()
        app.Presentations.Open.assert_not_called()

    def test_external(self):
        book=Workbook()
        book.active["B2"]='=WEBSERVICE("https://example.invalid/")'
        book.save(self.xlsx)
        with self.assertRaises(ValueError):
            office_pdf.check_office(self.xlsx)
        with zipfile.ZipFile(self.pptx,"w") as f:
            f.writestr("ppt/_rels/x.xml.rels",'<Relationships><Relationship Type="image" TargetMode="External"/></Relationships>')
        with self.assertRaises(ValueError):
            office_pdf.check_office(self.pptx)

    def office_output(self,source,marker):
        self.assertIn(".pdf",common([source,self.png]))
        original=source.read_bytes()
        convert(source,self.pdf,timeout=100)
        self.assertEqual(source.read_bytes(),original)
        with pymupdf.open(self.pdf) as doc:
            self.assertIn(marker,"".join(p.get_text() for p in doc))

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_OFFICE"),"isolated Excel opt-in")
    def test_excel(self):
        book=Workbook()
        book.active["A1"]="Alpha128"
        book.active.column_dimensions["A"].width=40
        book.save(self.xlsx)
        self.office_output(self.xlsx,"Alpha128")

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_OFFICE"),"isolated PowerPoint opt-in")
    def test_powerpoint(self):
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[0])
        slide.shapes.title.text="Alpha128"
        deck.save(self.pptx)
        self.office_output(self.pptx,"Alpha128")


if __name__=="__main__":
    unittest.main()
