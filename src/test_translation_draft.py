import os,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
import docx,pymupdf
import translation_draft as d
import translate_ui as ui
import local_translate as local
import selection

def fake(items):
    return [dict(x,text=x["text"].replace("Open the file","打开文件").replace("Read","阅读")) for x in items]

class Draft(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.stop=threading.Event()
        self.src=self.root/"测试.docx"
        doc=docx.Document()
        p=doc.add_paragraph("Open the file ")
        p.add_run("12.5 mg").bold=True
        p.add_run("HIDDEN").font.hidden=True
        doc.add_table(1,1).cell(0,0).text="Read"
        doc.sections[0].header.paragraphs[0].text="Read"
        doc.save(self.src)
        self.dest=self.root/"译文.docx"
    def test_parallel(self):
        original=self.src.read_bytes()
        r=d.translate(self.src,self.dest,fake,self.stop,True)
        result=docx.Document(self.dest)
        self.assertEqual(r["pairs"],3)
        p=result.paragraphs[0]
        self.assertEqual(p.text,"Open the file 12.5 mg\n打开文件 12.5 mgHIDDEN")
        self.assertTrue(p.runs[-1].font.hidden)
        self.assertTrue(p.runs[-2].bold)
        self.assertEqual(result.tables[0].cell(0,0).text,"Read\n阅读")
        self.assertEqual(result.sections[0].header.paragraphs[0].text,"Read\n阅读")
        self.assertEqual(original,self.src.read_bytes())
        self.assertEqual(len(list(self.root.iterdir())),2)
    def test_cancel_overwrite(self):
        def cancel(items):
            self.stop.set()
            return fake(items)
        with self.assertRaises(d.sy.Error):d.translate(self.src,self.dest,cancel,self.stop,True)
        self.assertFalse(self.dest.exists())
        self.stop.clear()
        self.dest.write_bytes(b"keep")
        with self.assertRaises(d.sy.Error):d.translate(self.src,self.dest,fake,self.stop,True)
        self.assertEqual(self.dest.read_bytes(),b"keep")
        self.assertFalse(list(self.root.glob(".flowdeck-*")))
    def test_consent(self):
        with patch.object(d.converter,"convert") as convert,self.assertRaises(d.sy.Error):
            ui._process("input.pdf",self.dest,"claude-login","sonnet","zh",self.stop)
        convert.assert_not_called()
    @unittest.skipUnless(os.environ.get("FLOWDECK_TEST_OFFICE")=="1","isolated PowerPoint")
    def test_render_translated_slide(self):
        from pptx import Presentation
        from pptx.util import Inches,Pt
        from pptx.enum.text import MSO_AUTO_SIZE
        deck=Presentation()
        page=deck.slides.add_slide(deck.slide_layouts[6])
        frame=page.shapes.add_textbox(Inches(1),Inches(1),Inches(4.5),Inches(.8)).text_frame
        frame.auto_size=MSO_AUTO_SIZE.NONE
        frame.word_wrap=False
        run=frame.paragraphs[0].add_run()
        run.font.name="Arial"
        run.font.size=Pt(26)
        run.text="查看记录"
        src,out=self.root/"in.pptx",self.root/"out.pptx"
        deck.save(src)
        sentence="Please review the complete record."
        info=d.translate(src,out,lambda items:[dict(x,text=sentence) for x in items],self.stop,False)
        self.assertTrue(info["warnings"])
        pdf=d.converter.convert(out,self.root/"render.pdf")
        with pymupdf.open(pdf) as render:
            self.assertEqual(len(render),1)
            page=render[0]
            self.assertIn(sentence,page.get_text())
            for x,y,r,b,*_ in page.get_text("words"):
                self.assertGreaterEqual(min(x,y),71)
                self.assertLessEqual(r,5.5*72+1)
                self.assertLessEqual(b,1.8*72+1)
    def test_blank_scan_does_not_translate_its_heading(self):
        from PIL import Image
        from unittest.mock import Mock
        img=self.root/"blank.png"
        Image.new("RGB",(550,300),"white").save(img)
        translate=Mock()
        with self.assertRaisesRegex(d.doc_translate.Error,"未找到可翻译"):
            d.translate(img,self.dest,translate,self.stop,False)
        translate.assert_not_called()
        self.assertFalse(self.dest.exists())
    def sample(self):
        with pymupdf.open() as doc:
            p=doc.new_page(width=540,height=180)
            p.insert_text((32,64),"Open the file.",fontsize=30)
            p.insert_text((32,125),"Read 12.5 mg",fontsize=28)
            pix=p.get_pixmap(matrix=pymupdf.Matrix(2,2))
            image=self.root/"合成.png"
            pix.save(str(image))
            p=doc.new_page(width=540,height=180)
            p.insert_image(p.rect,pixmap=pix)
            pdf=self.root/"混合.pdf"
            doc.save(str(pdf))
        return image,pdf
    @unittest.skipUnless(local.available("zh"),"optional local models")
    def test_offline_mixed_pdf(self):
        image,pdf=self.sample()
        self.assertTrue(selection.compatible("translate",[image]))
        self.assertTrue(selection.compatible("translate",[pdf]))
        original=pdf.read_bytes()
        with patch.object(ui,"_exchange",return_value=None),patch.object(ui.harness,"translate",side_effect=AssertionError):
            info=ui._process(pdf,self.dest,"local",local.model_id("zh"),"zh",self.stop,bilingual=True)
        result=docx.Document(self.dest)
        text="\n".join(p.text for p in result.paragraphs)
        self.assertEqual(original,pdf.read_bytes())
        self.assertGreaterEqual(info["pairs"],2)
        self.assertGreaterEqual(text.count("文件"),2)
        self.assertGreaterEqual(text.count("12.5 mg"),2)
        self.assertEqual(len(result.inline_shapes),2)
    @unittest.skipUnless(os.environ.get("FLOWDECK_TEST_WORD")=="1" and local.available("zh"),"optional local Word")
    def test_word_pdf(self):
        image,_=self.sample()
        dest=self.root/"中文.pdf"
        with patch.object(ui,"_exchange",return_value=None):
            ui._process(image,dest,"local",local.model_id("zh"),"zh",self.stop,bilingual=True)
        with pymupdf.open(dest) as output:
            text="".join(p.get_text() for p in output).replace(" ","")
            self.assertIn("文件",text)
            self.assertIn("12.5",text)
            self.assertIn("Openthefile",text)
        self.assertFalse(list(self.root.glob(".flowdeck-*")))
