from pathlib import Path
from io import BytesIO
import unittest
from tempfile import TemporaryDirectory
import pymupdf
from docx import Document
from pptx import Presentation
from openpyxl import load_workbook
from convert_local import convert
from scan_local import Word,cells


class ScanTests(unittest.TestCase):
    def test_nearby_ocr_scale_only_replaces_a_more_uncertain_reading(self):
        from PIL import Image
        from unittest.mock import patch
        from scan_local import orient

        page=Image.new("RGB",(1500,750),"white")
        preview=[Word(42,84,70,28,"样本",97),Word(120,84,56,28,"12.5",95),
                 Word(42,134,70,28,"资料",92),Word(120,134,56,28,"50",90)]
        original=[Word(45,90,75,30,"梓本",45),Word(128,90,60,30,"12.5",96),
                  Word(45,144,75,30,"资料",94),Word(128,144,60,30,"50",91)]
        with patch("scan_local._ocr",side_effect=[preview,original]) as recognize:
            image,words=orient(page)
        self.assertIs(image,page)
        self.assertEqual(recognize.call_count,2)
        self.assertEqual([word.text for word in words],["样本","12.5","资料","50"])
        self.assertAlmostEqual(words[0].x,45)
        self.assertAlmostEqual(words[0].y,90)
        self.assertAlmostEqual(words[0].h,30)

        preview[1].text="12.8"
        with patch("scan_local._ocr",side_effect=[preview,original]):
            _,words=orient(page)
        self.assertIs(words,original)

    def test_columns_and_boundaries(self):
        words=[Word(5,0,590,15,"通栏标题",99)]
        for i in range(4):
            words.extend([Word(10,30+i*25,225,12,f"左侧正文的第{i}行内容",99),
                          Word(330,31+i*25,220,12,f"右侧正文的第{i}行内容",99)])
        words.append(Word(10,145,570,15,"通栏结尾",99))
        boxes={}
        lines=cells(words,True,reading=True,boxes=boxes)
        self.assertEqual([row[0][0][:2] for row in lines],["通栏"]+["左侧"]*4+["右侧"]*4+["通栏"])
        self.assertEqual(boxes[5,0],(330,31,550,43))
        self.assertTrue(lines[5][0][1])
        self.assertEqual(len(cells(words,True)),6)
        for word in words[1:-1]:
            word.text="0.0034"
        self.assertEqual(cells(words,True,reading=True),cells(words,True))

    def test_two_column_pdf_formats(self):
        from scan_local import extract
        from zipfile import ZipFile
        source=self.root/"columns.pdf"
        with pymupdf.open() as doc:
            page=doc.new_page(width=600,height=360)
            for i in range(5):
                for x,side in [(24,"Left"),(330,"Right")]:
                    page.insert_text((x,55+32*i),f"{side} paragraph number {i} in the story",fontsize=12)
            doc.save(source)
        raw=source.read_bytes()
        for suffix in (".html",".docx",".md",".epub",".xlsx"):
            target=self.root/("order"+suffix)
            extract(source,target)
            if suffix==".xlsx":
                sheet=load_workbook(BytesIO(target.read_bytes())).active
                self.assertIn("Right paragraph",sheet["B2"].value)
                continue
            if suffix==".docx":
                text=" ".join(p.text for p in Document(target).paragraphs)
            elif suffix==".epub":
                with ZipFile(target) as archive:
                    text=archive.read("EPUB/p1.xhtml").decode()
            else:
                text=target.read_text(encoding="utf8")
            self.assertLess(text.index("Left paragraph number 4"),text.index("Right paragraph number 0"))
            if suffix==".html":
                self.assertEqual(text.count('class="spot"'),10)
        self.assertEqual(source.read_bytes(),raw)

    def test_scanned_columns(self):
        from PIL import Image, ImageDraw, ImageFont
        from scan_local import extract
        im=Image.new("RGB",(1500,900),"white")
        draw=ImageDraw.Draw(im)
        font=ImageFont.truetype("arial.ttf",32)
        for i in range(6):
            for x,side in [(40,"Left"),(800,"Right")]:
                draw.text((x,90+i*85),f"{side} column sample reading line {i+1}",font=font,fill="black")
        data=BytesIO()
        im.save(data,format="PNG")
        source=self.root/"scanned.pdf"
        with pymupdf.open() as doc:
            page=doc.new_page(width=750,height=450)
            page.insert_image(page.rect,stream=data.getvalue())
            doc.save(source)
        target=self.root/"scan.html"
        extract(source,target)
        html=target.read_text(encoding="utf8")
        self.assertIn("OCR",html)
        self.assertIn('class="spot flag"',html)
        self.assertEqual(html.count('class="line"'),12)
        self.assertLess(html.rindex("Left column"),html.index("Right column"))
        self.assertNotIn("<script",html)

    def test_standalone_readers(self):
        from unittest.mock import patch
        from xml.etree import ElementTree as et
        from zipfile import ZipFile,ZIP_STORED
        import shutil
        which=shutil.which
        def local(command,*args,**kwargs):
            return None if command=="pandoc" else which(command,*args,**kwargs)
        original=self.pdf.read_bytes()
        with patch("convert_local.shutil.which",side_effect=local),patch("convert_local._word_available",return_value=True):
            html=convert(self.pdf,self.root/"核对.html")
            epub=convert(self.pdf,self.root/"可移动.epub")
            with self.assertRaises(FileExistsError):
                convert(self.pdf,epub)
        self.assertEqual(original,self.pdf.read_bytes())
        self.pdf.unlink()
        self.img.unlink()
        self.assertEqual(set(self.root.iterdir()),{html,epub})
        page=html.read_text(encoding="utf-8")
        self.assertEqual(page.count('src="data:image/png;base64,'),2)
        self.assertIn("default-src 'none'",page)
        self.assertIn('href="#p2"',page)
        self.assertGreaterEqual(page.count("12.5%"),2)
        self.assertIn("文本层",page)
        self.assertIn("OCR",page)
        self.assertNotIn(self.pdf.name,page)
        with ZipFile(epub) as z:
            self.assertEqual(z.namelist()[0],"mimetype")
            self.assertEqual(z.getinfo("mimetype").compress_type,ZIP_STORED)
            self.assertEqual(z.read("mimetype"),b"application/epub+zip")
            opf=et.fromstring(z.read("EPUB/book.opf"))
            for item in opf.findall(".//{*}item"):
                self.assertIn("EPUB/"+item.get("href"),z.namelist())
            self.assertEqual([i.get("idref") for i in opf.findall(".//{*}itemref")],["p1","p2"])
            for n in (1,2):
                node=et.fromstring(z.read(f"EPUB/p{n}.xhtml"))
                self.assertIn("12.5%","".join(node.itertext()))
                self.assertIn("Alpha","".join(node.itertext()))
                self.assertEqual(node.find(".//{*}img").get("src"),f"p{n}.png")
        with pymupdf.open(epub) as document:
            self.assertEqual(document.chapter_count,2)
            self.assertIn("Alpha","".join(p.get_text() for p in document))

    def test_reader_inert_text(self):
        import scan_reader
        from scan_table import Table
        from xml.etree import ElementTree as et
        rows=[[("<script>alert(1)</script>",False),("",False)],[("中文 & 测试",False),("0.0034",True)]]
        table=Table(rows,[(0,0,0,1)],[],[])
        body=scan_reader._content(rows,[(table,0)])
        node=et.fromstring(body)
        self.assertIsNone(node.find(".//script"))
        self.assertEqual(node.find(".//td").get("colspan"),"2")
        self.assertIn("中文 & 测试","".join(node.itertext()))
        self.assertIn("0.0034",node.find(".//span").text)

    def test_reading_formats(self):
        import shutil,zipfile
        from unittest.mock import patch
        from convert_local import supported_targets
        if not shutil.which("pandoc"): self.skipTest("Pandoc not installed")
        with patch("convert_local._word_available",return_value=False):
            self.assertIn(".html",supported_targets(self.pdf))
            self.assertIn(".epub",supported_targets(self.img))
            html=convert(self.pdf,self.root/"混合.html").read_text(encoding="utf-8")
            self.assertGreaterEqual(html.count("Alpha"),2)
            self.assertIn("12.5%",html)
            self.assertIn("data:image/",html)
            self.assertNotIn('src="images/',html)
            epub=convert(self.img,self.root/"表格.epub")
            with zipfile.ZipFile(epub) as book:
                self.assertEqual(book.read("mimetype"),b"application/epub+zip")
                self.assertTrue(any(n.endswith(".png") for n in book.namelist()))
                self.assertTrue(any(b"Alpha" in book.read(n) for n in book.namelist() if n.endswith("xhtml")))
        self.assertFalse(list(self.root.glob(".flowdeck-*")))

    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.img=self.root/"test.png"
        self.pdf=self.root/"mix.pdf"
        with pymupdf.open() as doc:
            page=doc.new_page(width=560,height=240)
            for i,(a,b) in enumerate([("GROUP","VALUE"),("Alpha","12.5%"),("Beta","98.6%")]):
                page.insert_text((40,50+i*60),a,fontsize=24)
                page.insert_text((330,50+i*60),b,fontsize=24)
            pix=page.get_pixmap(matrix=pymupdf.Matrix(2,2))
            pix.save(str(self.img))
            page=doc.new_page(width=560,height=240)
            page.insert_image(page.rect,pixmap=pix)
            doc.save(str(self.pdf))

    def test_mixed(self):
        out=convert(self.pdf,self.root/"混合 文档.md")
        body=out.read_text(encoding="utf-8")
        self.assertIn("文本层",body)
        self.assertIn("OCR",body)
        self.assertGreaterEqual(body.count("Alpha"),2)
        self.assertIn("12.5% ⚑",body)
        self.assertEqual(len(list((self.root/"混合 文档_assets").glob("*.png"))),2)

    def test_sheets(self):
        out=convert(self.pdf,self.root/"demo.xlsx")
        book=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(len(book.sheetnames),2)
        for sh in book:
            self.assertEqual(sh["A3"].value,"Alpha")
            self.assertEqual(sh["B3"].value,"12.5%")
        self.assertEqual(book.worksheets[1]["B3"].fill.patternType,"solid")
        self.assertIsNone(book.worksheets[0]["B3"].fill.patternType)

    def test_editable(self):
        doc=Document(convert(self.img,self.root/"demo.docx"))
        self.assertTrue(any("Alpha" in p.text for p in doc.paragraphs))
        self.assertEqual(len(doc.inline_shapes),1)
        deck=Presentation(convert(self.img,self.root/"demo.pptx"))
        self.assertTrue(any("Alpha" in s.text for s in deck.slides[0].shapes if s.has_text_frame))

    def test_rotated(self):
        with pymupdf.open(self.pdf) as doc:
            doc[0].get_pixmap(matrix=pymupdf.Matrix(2,2).prerotate(90)).save(str(self.img))
        body=convert(self.img,self.root/"turned.md").read_text(encoding="utf-8")
        self.assertIn("Alpha",body)

    def test_uncertain(self):
        self.assertEqual(cells([Word(0,0,30,15,"unclear",30)],True),[[("unclear",True)]])

    def test_chinese(self):
        with pymupdf.open() as doc:
            page=doc.new_page(width=450,height=100)
            page.insert_text((20,62),"中文文档测试",fontname="china-s",fontsize=40)
            page.get_pixmap(matrix=pymupdf.Matrix(2,2)).save(str(self.img))
        body=convert(self.img,self.root/"zh.md").read_text(encoding="utf-8")
        self.assertIn("中文",body)


if __name__=="__main__":
    unittest.main()
