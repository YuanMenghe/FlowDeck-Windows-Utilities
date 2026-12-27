import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, PngImagePlugin
import scan_local as scan


class OriginalPages(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / "out.md"
        self.sizes = []
        def recognize(image):
            self.sizes.append(image.size)
            return []
        self.enterContext(patch.object(scan, "_ocr", recognize))
        self.enterContext(patch.object(scan.scan_table, "detect_all", side_effect=AssertionError))

    def check_page(self, index, expected):
        name = f"images/page-{index:03}.png"
        self.assertIn(name, self.target.read_text("utf8"))
        with Image.open(self.root / name) as got:
            self.assertEqual(got.size, expected.size)
            self.assertNotIn("Comment", got.info)
            self.assertFalse(got.getexif())
            self.assertIsNone(ImageChops.difference(got.convert("RGB"), expected).getbbox())

    def test_fine_lines_and_exif(self):
        source = self.root / "source.png"
        image = Image.new("RGB", (4097, 320), "white")
        image.paste("black", (4095, 0, 4096, 320))
        meta = PngImagePlugin.PngInfo()
        meta.add_text("Comment", "private")
        exif = Image.Exif()
        exif[274] = 6
        image.save(source, pnginfo=meta, exif=exif)
        original = source.read_bytes()
        scan.extract(source, self.target)
        self.assertEqual(source.read_bytes(), original)
        self.check_page(1, image.transpose(Image.Transpose.ROTATE_270))
        self.assertEqual(max(map(max, self.sizes)), 3000)

    def test_tiff_pages(self):
        source = self.root / "sample.tiff"
        pages = [Image.new("RGB", size, color) for size, color in
                 [((2001, 230), "red"), ((180, 3301), "green")]]
        pages[0].save(source, save_all=True, append_images=pages[1:])
        scan.extract(source, self.target)
        for i, page in enumerate(pages, 1):
            self.check_page(i, page)

    def test_transparency_does_not_expose_hidden_pixels(self):
        source = self.root / "transparent.png"
        image = Image.new("RGBA", (240, 180), (255, 0, 0, 0))
        image.putpixel((1, 1), (0, 0, 0, 255))
        image.save(source)
        scan.extract(source, self.target)
        expected = Image.new("RGB", image.size, "white")
        expected.putpixel((1, 1), (0, 0, 0))
        self.check_page(1, expected)

    def test_pdf_render(self):
        import pymupdf
        source = self.root / "sample.pdf"
        with pymupdf.open() as pdf:
            pdf.new_page(width=200, height=900)
            pdf.save(source)
        scan.extract(source, self.target)
        self.check_page(1, Image.new("RGB", (560, 2520), "white"))

    def test_hybrid_pdf_uses_ocr_under_header_and_footer(self):
        import pymupdf
        source = self.root/"mixed.pdf"
        data = io.BytesIO()
        Image.new("RGB",(550,655),"gray").save(data,"PNG")
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=600,height=800)
            page.insert_image(pymupdf.Rect(25,65,575,720),stream=data.getvalue())
            page.insert_text((25,40),"Quarterly report with a searchable heading")
            page.insert_text((25,770),"Page one of the synthetic archive")
            page = pdf.new_page(width=600,height=800)
            page.insert_image(pymupdf.Rect(25,65,575,720),stream=data.getvalue())
            for y in (100,300,500,700):
                page.insert_text((90,y),"Searchable scan with original text layer")
            pdf.save(source)
        def recognize(image, *_):
            return image,[scan.Word(25,50,100,18,"RasterText",96)]
        with patch.object(scan,"orient",side_effect=recognize) as ocr:
            scan.extract(source,self.target)
        self.assertEqual(ocr.call_count,1)
        text=self.target.read_text("utf8")
        self.assertIn("第 1 页 · OCR",text)
        self.assertIn("RasterText",text)
        self.assertIn("第 2 页 · 文本层",text)
        self.assertIn("Searchable scan with original text layer",text)

    def test_pdf_original_orientation_is_kept_when_ocr_rotates(self):
        import pymupdf
        source = self.root/"turned.pdf"
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=200,height=400)
            page.draw_rect(pymupdf.Rect(10,10,50,60),color=None,fill=(0,0,0))
            pix=page.get_pixmap(matrix=pymupdf.Matrix(2.8,2.8),alpha=False,colorspace=pymupdf.csRGB)
            expected=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
            pdf.save(source)
        def recognize(image, *_):
            return image.transpose(Image.Transpose.ROTATE_90),[scan.Word(25,50,100,18,"TurnedText",96)]
        with patch.object(scan,"orient",side_effect=recognize):
            scan.extract(source,self.target)
        self.assertIn("TurnedText",self.target.read_text("utf8"))
        self.check_page(1,expected)

    def test_ocr_timeout_keeps_the_page_and_continues(self):
        import subprocess
        source=self.root/"source.tiff"
        pages=[Image.new("RGB",(240,180),color) for color in ("white","red","green")]
        pages[0].save(source,save_all=True,append_images=pages[1:])
        original=source.read_bytes()
        def recognize(image):
            if image.getpixel((0,0))==(255,0,0):
                raise subprocess.TimeoutExpired("tesseract",40)
            return [scan.Word(10,20,70,15,"PageAfter" if image.getpixel((0,0))[1]==128 else "PageBefore",95)]
        with patch.object(scan,"_ocr",side_effect=recognize):
            scan.extract(source,self.target)
        output=self.target.read_text("utf8")
        self.assertLess(output.index("PageBefore"),output.index("第 2 页 · OCR 超时"))
        self.assertLess(output.index("第 2 页 · OCR 超时"),output.index("PageAfter"))
        self.assertEqual(source.read_bytes(),original)
        for index,page in enumerate(pages,1):
            self.check_page(index,page)
