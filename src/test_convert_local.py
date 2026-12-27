import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
import zipfile
from urllib.parse import unquote
from convert_local import convert, supported_targets, _run

def Document(*args):
    from docx import Document as open_document
    return open_document(*args)


class SourceChanges(unittest.TestCase):
    def test_word_empty_open_releases_instance(self):
        from unittest.mock import MagicMock,patch
        import convert_local as c
        app=MagicMock()
        app.Visible=False
        app.Documents.Count=0
        app.Documents.Open.return_value=None
        app.Options.UpdateLinksAtOpen=True
        with patch("win32com.client.DispatchEx",return_value=app), \
             patch("win32process.EnumProcesses",return_value=[]), \
             patch("win32process.GetWindowThreadProcessId",return_value=(1,123)), \
             patch.object(c,"_office_cancelled",return_value=False),patch.object(c,"_job") as job:
            with self.assertRaises(SystemExit) as exc:
                c._word_worker(Path("fixture.docx"),Path("result.pdf"))
            self.assertEqual(exc.exception.code,34)
            app.Quit.assert_called_once_with(0)
            job.return_value.Close.assert_called_once()
            self.assertTrue(app.Options.UpdateLinksAtOpen)
        with TemporaryDirectory() as tmp,self.assertRaisesRegex(RuntimeError,"Word 未能打开文档"):
            _run([sys.executable,"-c","raise SystemExit(34)"],tmp,lambda:None,"Word",office=True)

    def test_scanned_image_examples_remain_literal(self):
        from unittest.mock import patch
        from PIL import Image
        import convert_local,scan_local
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            src=root/"input.png"
            dst=root/"扫描 (原图) #1.md"
            Image.new("RGB",(28,14),"white").save(src)
            literal='    ![原页](images/page-001.png) <img src="images/test.png">'
            def worker(args,work,*rest,**kw):
                (work/"images").mkdir()
                (work/"images"/"page-001.png").write_bytes(src.read_bytes())
                (work/"result.md").write_text("## 第 1 页\n\n"+literal+"\n\n![原页](images/page-001.png)",encoding="utf8")
            with patch.object(convert_local,"_run",worker),patch.object(convert_local,"requirements",return_value={".md":[]}),patch.object(scan_local,"available",return_value=[".md"]):
                convert(src,dst)
            lines=dst.read_text("utf8").splitlines()
            self.assertEqual(lines[2],literal)
            self.assertEqual(unquote(lines[4]),"![原页](扫描 (原图) #1_assets/page-001.png)")
            self.assertEqual((root/"扫描 (原图) #1_assets/page-001.png").read_bytes(),src.read_bytes())

    def test_before_publish(self):
        from unittest.mock import patch
        import convert_local
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"报告.docx"
            doc=Document()
            doc.add_paragraph("第一版")
            doc.save(source)
            for ext in (".md",".html"):
                def worker(args,work,check,*rest,**kwargs):
                    (work/("result"+ext)).write_text("stale",encoding="utf8")
                    if ext==".md":
                        (work/"images").mkdir()
                        (work/"images"/"fig.png").write_bytes(b"old")
                    doc.add_paragraph("新版本")
                    doc.save(source)
                with patch.object(convert_local,"_run",worker),self.assertRaisesRegex(ValueError,"源文件已变化"):
                    convert(source,root/("报告"+ext))
                self.assertEqual(list(root.iterdir()),[source])
                self.assertEqual(Document(source).paragraphs[-1].text,"新版本")


class WordCopy(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD")=="1","isolated Word")
    def test_authenticated_copy(self):
        import time
        from convert_local import word_copy
        from win32com.client import DispatchEx
        from win32process import EnumProcesses,GetWindowThreadProcessId
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"有密码.docx"
            target=root/"副本.docx"
            existing=set(EnumProcesses())
            app=DispatchEx("Word.Application")
            self.assertFalse(app.Visible or app.Documents.Count)
            doc=app.Documents.Add(Visible=False)
            self.assertNotIn(GetWindowThreadProcessId(doc.Windows(1).Hwnd)[1],existing)
            try:
                doc.Content.Text="合成样本 12.5%"
                doc.Password="Test1234"
                doc.SaveAs2(str(source),16,False,"Test1234",False)
                doc.Close(0)
                for _ in range(100):
                    if not app.BackgroundSavingStatus:break
                    time.sleep(.1)
                self.assertEqual(source.read_bytes()[:2],b"\xd0\xcf")
                doc=app.Documents.Open(str(source),False,True,False,"Test1234",Visible=False)
                self.assertTrue(doc.HasPassword)
                doc.Close(0)
                sentinel=app.Documents.Add(Visible=False)
                sentinel.Content.Text="独立窗口"
                before=source.read_bytes()
                stop=threading.Event()
                with self.assertRaisesRegex(RuntimeError,"打开密码"):
                    word_copy(source,target,"wrong",stop,timeout=30)
                self.assertEqual(list(root.iterdir()),[source])
                timer=threading.Timer(.3,stop.set)
                timer.start()
                with self.assertRaises(InterruptedError):
                    word_copy(source,target,"Test1234",stop)
                timer.join()
                self.assertEqual(list(root.iterdir()),[source])
                stop.clear()
                word_copy(source,target,"Test1234",stop)
                self.assertEqual(source.read_bytes(),before)
                self.assertEqual(sentinel.Content.Text.strip(),"独立窗口")
                self.assertFalse(sentinel.Saved)
                out=app.Documents.Open(str(target),ReadOnly=True,Visible=False,AddToRecentFiles=False,PasswordDocument="unused")
                self.assertFalse(out.HasPassword)
                self.assertEqual(out.Content.Text.strip(),"合成样本 12.5%")
                out.Close(0)
                with self.assertRaises(FileExistsError):word_copy(source,target,"Test1234",stop)
            finally:
                app.Quit(0)
                time.sleep(.5)

class Tests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "含 图.docx"
        doc = Document()
        doc.add_heading("示例文档", 1)
        doc.add_paragraph("Summary 12.5%")
        doc.add_picture(str(Path(__file__).resolve().parents[1] / "icons/petal32.png"))
        t = doc.add_table(rows=2, cols=2)
        t.style = "Table Grid"
        for cell, label in zip(t._cells, ["Group", "Value", "甲", "0.034"]):
            cell.text = label
        doc.save(self.src)

    def test_three_targets(self):
        for suffix in [".md", ".epub", ".html"]:
            self.assertIn(suffix, supported_targets(self.src))
            out = convert(self.src, self.src.with_suffix(suffix))
            if suffix == ".epub":
                with zipfile.ZipFile(out) as e:
                    self.assertIsNone(e.testzip())
                    self.assertTrue(any(f.endswith(".png") for f in e.namelist()))
                    content = "".join(e.read(f).decode() for f in e.namelist() if f.endswith(".xhtml"))
            else:
                content = out.read_text(encoding="utf8")
                if suffix == ".md":
                    img, = (self.root / "含 图_assets").rglob("*.png")
                    self.assertIn(img.relative_to(self.root).as_posix(), unquote(content))
                else:
                    self.assertIn("data:image/png;base64", content)
            self.assertIn("0.034", content)
            self.assertIn("12.5%", content)

    def test_no_pandoc(self):
        from unittest.mock import patch
        from xml.etree import ElementTree as ET
        import pymupdf
        doc=Document(self.src)
        doc.add_heading("中文 & English",1)
        doc.add_paragraph("项目一",style="List Bullet")
        t=doc.add_table(2,2)
        t.cell(0,0).merge(t.cell(0,1)).text="合并标题"
        t.cell(1,0).text="分组"
        t.cell(1,1).text="中文 | 读数"
        doc.add_table(1,2).cell(0,0).text="普通 | 读数"
        p=doc.add_paragraph()
        p.add_run("内部注释").font.hidden=True
        p.add_run("保留文字").bold=True
        doc.add_paragraph("<script>bad()</script>")
        doc.add_picture(str(Path(__file__).resolve().parents[1]/"icons/petal32.png"))
        doc.save(self.src)
        original=self.src.read_bytes()
        with patch("convert_local.shutil.which",return_value=None),patch("convert_local._word_available",return_value=False):
            self.test_three_targets()
        self.assertEqual(original,self.src.read_bytes())
        md=self.src.with_suffix(".md").read_text(encoding="utf8")
        self.assertIn("# 示例文档",md)
        self.assertIn("- 项目一",md)
        self.assertIn("普通 \\| 读数",md)
        self.assertIn('<td colspan="2">合并标题</td>',md)
        self.assertIn('<td colspan="1">中文 | 读数</td>',md)
        self.assertIn("| 甲 | 0.034 |",md)
        self.assertEqual(md.count("![插图]"),2)
        html=self.src.with_suffix(".html").read_text(encoding="utf8")
        self.assertEqual(html.count("data:image/png;base64,"),2)
        self.assertIn('href="#p2"',html)
        self.assertIn("<strong>保留文字</strong>",html)
        self.assertIn('<td colspan="2">合并标题</td>',html)
        with zipfile.ZipFile(self.src.with_suffix(".epub")) as z:
            content=z.read("EPUB/p2.xhtml").decode()
            ET.fromstring(content)
            self.assertIn("中文 &amp; English",content)
            self.assertEqual(len([n for n in z.namelist() if n.endswith(".png")]),1)
        for text in (content,html,md):
            self.assertNotIn("内部注释",text)
            self.assertNotIn("<script>",text)
        with pymupdf.open(self.src.with_suffix(".epub")) as reader:
            self.assertEqual(reader.chapter_count,2)
            self.assertIn("0.034","".join(p.get_text() for p in reader))
        self.assertFalse(list(self.root.glob(".flowdeck-*")))

    def test_existing(self):
        target = self.root/"a.md"
        target.write_text("keep")
        with self.assertRaises(FileExistsError):
            convert(self.src,target)
        self.assertEqual(target.read_text(),"keep")
        (self.root / "b_assets").mkdir()
        with self.assertRaises(FileExistsError):
            convert(self.src,self.root/"b.md")

    def test_cancel_timeout(self):
        target = self.src.with_suffix(".md")
        with self.assertRaises(TimeoutError):
            convert(self.src,target,timeout=0)
        event = threading.Event()
        event.set()
        with self.assertRaises(InterruptedError):
            convert(self.src,target,event)
        self.assertFalse(target.exists())
        def stop():
            if event.is_set():
                raise InterruptedError()
        event.clear()
        threading.Timer(.15,event.set).start()
        with self.assertRaises(InterruptedError):
            _run([sys.executable, "-c","import time;time.sleep(10)"],self.root,stop,"test")

    def test_linked_media_rejected(self):
        with zipfile.ZipFile(self.src,"a") as z:
            z.writestr("word/_rels/extra.xml.rels",'<Relationships><Relationship Type="image" TargetMode="External"/></Relationships>')
        with self.assertRaisesRegex(ValueError,"外部加载项"):
            convert(self.src,self.src.with_suffix(".md"))
        self.assertFalse(list(self.root.glob(".flowdeck-*")))

    def test_image_only_word_result(self):
        from convert_local import _check_word_text
        only=Document()
        only.add_picture(str(Path(__file__).resolve().parents[1]/"icons/petal32.png"))
        path=self.root/"扫描.docx"
        only.save(path)
        with self.assertRaisesRegex(ValueError,"可编辑文字"):_check_word_text(path)
        _check_word_text(self.src)

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "opt-in isolated Word probe")
    def test_word(self):
        before=self.src.read_bytes()
        pdf=convert(self.src,self.src.with_suffix(".pdf"))
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        out=convert(pdf,self.root/"new.docx")
        self.assertIn("0.034",Document(out).tables[0].cell(1,1).text)
        self.assertEqual(before,self.src.read_bytes())
        md=convert(pdf,self.root/"again.md")
        self.assertIn("0.034",md.read_text(encoding="utf8"))


if __name__ == "__main__":
    unittest.main()
