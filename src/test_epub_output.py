"""Generated EPUBs only. No external reader or network required."""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import convert_local as c


class Output(unittest.TestCase):
    @unittest.skipUnless(c.shutil.which("pandoc"),"requires Pandoc")
    def test_pandoc_mixed_markdown(self):
        from docx import Document
        from lxml import html
        from urllib.parse import unquote
        from PIL import Image
        doc=Document()
        plain=doc.add_table(rows=2,cols=2)
        plain.cell(0,0).text="项目"
        plain.cell(1,0).text="普通行"
        doc.add_paragraph("合并表")
        grid=doc.add_table(rows=3,cols=4)
        grid.cell(0,0).merge(grid.cell(1,1)).text="合并标签"
        grid.cell(0,2).text="首月"
        grid.cell(1,2).text="0.50%"
        grid.cell(1,3).paragraphs[0].add_run().add_picture(str(self.root/"图.png"))
        doc.add_paragraph("嵌套表")
        nested=doc.add_table(rows=1,cols=2)
        nested.cell(0,0).add_table(rows=1,cols=1).cell(0,0).text="内表数值 12.30%"
        doc.add_paragraph("表后说明")
        src=self.root/"混排.docx"
        doc.save(src)
        before=src.read_bytes()
        dest=c.convert(src,self.root/"合并 图文 #1.md")
        text=dest.read_text("utf8")
        self.assertIn("| 普通行",text)
        self.assertIn("表后说明",text)
        page=html.fragment_fromstring(text,create_parent="div")
        self.assertEqual(len(page.xpath(".//table")),3)
        merged,=page.xpath('//*[@colspan="2" and @rowspan="2"]')
        self.assertEqual(merged.text_content().strip(),"合并标签")
        self.assertIn("内表数值 12.30%",page.xpath(".//table//table")[0].text_content())
        self.assertIn("0.50%",page.xpath(".//table")[0].text_content())
        uri,=page.xpath(".//table//img/@src")
        self.assertTrue(unquote(uri).startswith(dest.stem+"_assets/"),uri)
        with Image.open(dest.parent/unquote(uri)) as im:self.assertEqual(im.size,(60,45))
        self.assertEqual(src.read_bytes(),before)
        self.assertFalse(list(self.root.glob(".flowdeck-*")))

    @unittest.skipUnless(c.shutil.which("pandoc"),"requires Pandoc")
    def test_pandoc_body_spans_rendered(self):
        import subprocess
        from docx import Document
        from lxml import html
        source=self.root/"正文合并.docx"
        doc=Document()
        for dx,dy in ((0,1),(1,0),(1,1)):
            grid=doc.add_table(rows=4,cols=4)
            for i in range(4):grid.cell(0,i).text="列"+str(i)
            grid.cell(1,1).merge(grid.cell(1+dy,1+dx)).text="合并"
            grid.cell(3,3).text="1.20%"
            doc.add_paragraph("下段")
        doc.save(source)
        output=c.convert(source,self.root/"正文.md")
        rendered=subprocess.check_output([c.shutil.which("pandoc"),"-f","gfm","-t","html",str(output)])
        page=html.fromstring(rendered,parser=html.HTMLParser(encoding="utf-8"))
        tables=page.xpath("//table")
        self.assertEqual(len(tables),3)
        for table,(rows,cols) in zip(tables,[(2,1),(1,2),(2,2)]):
            cell,=table.xpath(".//td[@colspan or @rowspan]")
            self.assertEqual((int(cell.get("rowspan",1)),int(cell.get("colspan",1))),(rows,cols))
            self.assertEqual(cell.text_content().strip(),"合并")
            self.assertEqual(table.xpath(".//tr[last()]/td[last()]/text()")[-1].strip(),"1.20%")

    def test_merged_reading_copies(self):
        from docx import Document
        from lxml import html
        from urllib.parse import unquote
        from PIL import Image
        source=self.root/"合并与嵌套.docx"
        doc=Document()
        doc.add_heading("随访",1)
        t=doc.add_table(rows=3,cols=4)
        t.cell(0,0).merge(t.cell(1,1)).text="合并区域"
        t.cell(0,2).text="首月"
        t.cell(0,3).text="次月"
        t.cell(1,2).text="0.50%"
        t.cell(1,3).text="12.30%"
        inner=t.cell(2,0).add_table(rows=1,cols=2)
        inner.cell(0,0).text="内部 <注>"
        inner.cell(0,1).text="9.00%"
        t.cell(2,3).paragraphs[0].add_run().add_picture(str(self.root/"图.png"))
        doc.add_paragraph("后文")
        doc.save(source)
        before=source.read_bytes()
        for fmt in (".html",".epub",".md"):
            with self.subTest(fmt=fmt),patch.object(c.shutil,"which",return_value=None):
                dest=c.convert(source,self.root/("带图 阅读版"+fmt))
                if fmt==".epub":
                    with zipfile.ZipFile(dest) as book:
                        text=book.read("EPUB/p1.xhtml").decode()
                else:text=dest.read_text("utf8")
                page=html.fromstring(text.encode(),parser=html.HTMLParser(encoding="utf-8"))
                self.assertEqual(page.xpath('//td[@rowspan="2" and @colspan="2"]/text()'),["合并区域"])
                self.assertEqual(len(page.xpath("//table")),2)
                self.assertEqual(page.xpath("//table//table//td/text()"),["内部 <注>","9.00%"])
                self.assertEqual(page.xpath("(//table)[1]/tbody/tr[2]/td/text()"),["0.50%","12.30%"])
                self.assertIn("后文",text)
                src,=page.xpath("//td//img/@src")
                if fmt==".md":
                    with Image.open(dest.parent/unquote(src)) as image:self.assertEqual(image.size,(60,45))
                self.assertEqual(source.read_bytes(),before)

    def setUp(self):
        import docx
        from PIL import Image
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source=self.root/"中文 章节.docx"
        image=self.root/"图.png"
        Image.new("RGB",(60,45),"green").save(image)
        doc=docx.Document()
        doc.add_heading("第一章",1)
        doc.add_paragraph("合计 12.5%")
        doc.add_picture(str(image))
        doc.add_heading("第二章",1)
        doc.add_paragraph("End")
        doc.save(self.source)
        self.before=self.source.read_bytes()
        self.out=self.root/"output.epub"
        with patch.object(c.shutil,"which",return_value=None):
            c.convert(self.source,self.out)
        self.good=self.out.read_bytes()
        self.out.unlink()
        with zipfile.ZipFile(io.BytesIO(self.good)) as book:
            self.files={name:book.read(name) for name in book.namelist()}

    def broken(self,data):
        def converter(args,work,check,tool):
            (work/"result.epub").write_bytes(data)
        with patch.object(c,"_run",converter),self.assertRaisesRegex(RuntimeError,"EPUB"):
            c.convert(self.source,self.out)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.source.read_bytes(),self.before)
        self.assertFalse(list(self.root.glob(".flowdeck-*")))

    def test_truncated(self):
        self.broken(self.good[:-30])

    def test_crc_and_cancel(self):
        image=next(v for k,v in self.files.items() if k.endswith(".png"))
        pos=self.good.index(image)+10
        self.broken(self.good[:pos]+bytes([self.good[pos]^1])+self.good[pos+1:])
        self.out.write_bytes(self.good)
        calls=[]
        def cancel():
            calls.append(True)
            if len(calls)==3:raise InterruptedError
        with self.assertRaises(InterruptedError):
            c._check_generated_epub(self.out,cancel)
        self.assertEqual(self.out.read_bytes(),self.good)

    def test_invalid_book(self):
        opf="EPUB/book.opf"
        page="EPUB/p1.xhtml"
        image=next(n for n in self.files if n.endswith(".png"))
        for name,value in [
            ("mimetype",b"wrong"),("META-INF/container.xml",None),
            (opf,self.files[opf].replace(b'idref="p1"',b'idref="missing"')),
            (page,b"<broken>"),(page,None),(image,None),
            (page,self.files[page].replace(b'<img ',b'<img src="absent.png" /><img ',1)),
        ]:
            with self.subTest(name=name):
                assert self.files[name]!=value
                buf=io.BytesIO()
                with zipfile.ZipFile(buf,"w") as z:
                    for key,data in self.files.items():
                        if key!=name:z.writestr(key,data)
                        elif value is not None:z.writestr(key,value)
                self.broken(buf.getvalue())

    def test_pandoc(self):
        if not c.shutil.which("pandoc"):self.skipTest("Pandoc unavailable")
        c.convert(self.source,self.out)
        with zipfile.ZipFile(self.out) as z:
            text=b"".join(z.read(p) for p in z.namelist() if p.endswith(".xhtml"))
            self.assertIn(b"12.5%",text)
            self.assertIn("第二章".encode(),text)
            self.assertTrue(any(p.endswith(".png") for p in z.namelist()))
