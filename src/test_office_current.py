from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock
import office_current as live


class TestCurrent(unittest.TestCase):
    def test_excel_rich_mapping(self):
        regular={"Bold":False}
        strong={"Bold":True,"Color":255}
        spans=[(0,8,regular),(8,13,strong),(13,15,regular)]
        self.assertEqual(live.translated_fonts(spans,"📊 Rate 12.5%\nX","📊 比例 12.5%\n结束"),
                         [[0,6,regular],[6,11,strong],[11,14,regular]])
        self.assertEqual(live.translated_fonts(spans,"📊 Rate 12.5%\nX","合并段落"),
                         [[0,4,regular]])
        self.assertEqual(live.translated_fonts([],"abc","def"),[])

    def test_slide_changes(self):
        for before,after in [
            ("📊 Rate 12.5% today","📊 比例 12.5% 今日"),
            ("摘要\r\rABC\vDEF","概述\r\r脚注\v第二行"),
            ("🦊a","🦊abc"),("a","aa"),("a1b","12"),
            ("99.00%","99.00%"),("a 12.5% 13%","a 12.5% and 13%"),
        ]:
            data=before.encode("utf-16-le")
            for offset,length,value in live.office_changes(before,after):
                data=data[:2*offset]+value.encode("utf-16-le")+data[2*(offset+length):]
            self.assertEqual(data.decode("utf-16-le"),after)
        self.assertIsNone(live.office_changes("段落","段\r落"))
        self.assertIsNone(live.office_changes("段\r落","段\r"))

    def test_excel_ui(self):
        import time,notes_ui,os
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def worker(token,commands,events,stop):
            self.assertEqual(token,"Excel,12,34")
            events.put(("ready",("样本.xlsx","数据",False)))
            self.selection=commands.get(timeout=6)
            events.put(("done",self.target))
        def wait(label):
            end=time.monotonic()+4
            while time.monotonic()<end:
                ui.root.update()
                if any(b.cget("text")==label for b in ui.buttons):return
                time.sleep(.01)
            self.fail(label)
        with patch.object(live,"worker",worker),patch.dict(os.environ,FLOWDECK_SOURCE_VIEW="Excel,12,34"):
            ui.start("office_current",b"")
            wait("另存 PDF…")
            radios=[w for row in ui.main.winfo_children() for w in row.winfo_children() if isinstance(w,live.ttk.Radiobutton)]
            self.assertTrue(radios[0].instate(["selected"]))
            radios[1].invoke()
            with patch.object(live.filedialog,"asksaveasfilename",side_effect=["",str(self.target)]):
                ui.buttons[0].invoke()
                self.assertFalse(ui.busy)
                ui.buttons[0].invoke()
            wait("关闭")
            self.assertEqual(self.selection,(self.target,"book"))

    def setUp(self):
        base=self.enterContext(tempfile.TemporaryDirectory())
        self.target=Path(base)/"临时文档.pdf"
        self.session=Mock()
        self.stop=threading.Event()

    def export(self):
        return live.export(self.session,self.target,"sheet",self.stop)

    def test_identity(self):
        self.assertEqual(live.origin("Excel,12,34"),("Excel",12,34))
        for raw in ("Excel,0,1","Word,1,0","Other,1,2","Excel,1,2,3",""):
            with self.assertRaises(live.Error):live.origin(raw)

    def pdf(self):
        from PIL import Image
        import io
        stream=io.BytesIO()
        Image.new("RGB",(32,18),"blue").save(stream,"PDF")
        return stream.getvalue()

    def test_rendered_pdf_integrity(self):
        import convert_local as converter
        import re,zipfile
        valid=self.pdf()
        marker=valid.rindex(b"startxref")
        offset=int(valid[marker:].splitlines()[1])
        bad=[b"garbage",b"%PDF-1.7\n%%EOF",valid[:-10],valid+b"junk",
             valid[:marker]+b"startxref\n999999999\n%%EOF",
             valid[:offset]+b"junk"+valid[offset+4:],
             re.sub(rb"startxref\s+\d+",b"startxref\n0",valid)]
        for n,data in enumerate(bad):
            with self.subTest(case=n,source="current"):
                self.session.render.side_effect=lambda p,m:p.write_bytes(data)
                with self.assertRaises(live.Error):self.export()
                self.assertFalse(self.target.exists())
            self.target.unlink(missing_ok=True)
        for ext in (".docx",".png"):
            source=self.target.with_suffix(ext)
            if ext==".docx":
                with zipfile.ZipFile(source,"w") as z:z.writestr("word/document.xml","<document/>")
            else:
                from PIL import Image
                Image.new("RGB",(32,18),"blue").save(source)
            original=source.read_bytes()
            def render(args,cwd,*args2,**kwargs):
                (cwd/"result.pdf").write_bytes(data)
            from unittest.mock import patch
            with patch.object(converter,"requirements",return_value={".pdf":[]}),patch.object(converter,"_run",render):
                for n,data in enumerate(bad):
                    with self.subTest(case=n,source=ext):
                        with self.assertRaisesRegex(RuntimeError,"PDF"):converter.convert(source,self.target)
                        self.assertFalse(self.target.exists())
                    self.target.unlink(missing_ok=True)
                data=valid
                converter.convert(source,self.target)
                self.assertEqual(self.target.read_bytes(),valid)
                self.target.unlink()
                self.assertEqual(source.read_bytes(),original)
                source.unlink()
                self.assertEqual(list(self.target.parent.iterdir()),[])

    def test_incremental_and_stream_index_without_optional_reader(self):
        import convert_local as converter
        from unittest.mock import patch
        data=self.pdf()
        previous=int(data.rsplit(b"startxref",1)[1].split()[0])
        base=data+b"\n"
        stream=b"22 0 obj\n<</Type/XRef/Size 23/Length 0>>\nstream\n\nendstream\nendobj\n"
        index=b"startxref\n%d\n%%%%EOF"
        hybrid=b"xref\n0 0\ntrailer\n<</Size 23/Prev %d/XRefStm %d>>\n"
        with patch.object(converter.importlib.util,"find_spec",return_value=None):
            self.target.write_bytes(base+stream+index%len(base))
            converter.check_generated_pdf(self.target,lambda:None)
            for p,x in [(previous,len(base)),(1,len(base)),(previous,1)]:
                self.target.write_bytes(base+stream+hybrid%(p,x)+index%(len(base)+len(stream)))
                if p==1 or x==1:
                    with self.assertRaises(RuntimeError):
                        converter.check_generated_pdf(self.target,lambda:None)
                else:
                    converter.check_generated_pdf(self.target,lambda:None)

    def test_cancel_after_render(self):
        def render(path,mode):
            path.write_bytes(self.pdf())
            self.stop.set()
        self.session.render.side_effect=render
        with self.assertRaises(live.Error):self.export()
        self.assertFalse(list(self.target.parent.iterdir()))

    def test_cancel_before_render(self):
        self.stop.set()
        with self.assertRaises(live.Error):self.export()
        self.session.render.assert_not_called()

    def test_corrupt(self):
        self.session.render.side_effect=lambda p,m:p.write_bytes(b"%PDF-1.7\n")
        with self.assertRaises(live.Error):self.export()
        self.assertFalse(list(self.target.parent.iterdir()))

    def test_existing(self):
        self.target.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):self.export()
        self.session.render.assert_not_called()
        self.assertEqual(self.target.read_bytes(),b"keep")

    def test_race(self):
        def render(path,mode):
            path.write_bytes(self.pdf())
            self.target.write_bytes(b"other")
        self.session.render.side_effect=render
        with self.assertRaises(FileExistsError):self.export()
        self.assertEqual(self.target.read_bytes(),b"other")

    def test_changed(self):
        self.session.render.side_effect=lambda p,m:p.write_bytes(self.pdf())
        self.session.verify.side_effect=live.Error(live.CHANGED)
        with self.assertRaises(live.Error):self.export()
        self.assertFalse(list(self.target.parent.iterdir()))
