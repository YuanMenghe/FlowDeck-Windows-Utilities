from pathlib import Path
from unittest.mock import patch
import io,os,tempfile,threading,time,unittest
from urllib.parse import unquote
from PIL import Image
import capture_doc,notes_ui,siyuan

class CaptureDocument(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        buf=io.BytesIO()
        Image.new("RGB",(80,40),"red").save(buf,"PNG")
        self.data=notes_ui.read_input("capture_doc","",io.BytesIO(buf.getvalue()))

    def test_cancel_conflict_and_pdf(self):
        event=threading.Event()
        target=self.root/"截图.pdf"
        event.set()
        with self.assertRaisesRegex(siyuan.Error,"取消"):
            capture_doc.export(self.data,target,event)
        self.assertFalse(target.exists())
        event.clear()
        capture_doc.export(self.data,target,event)
        old=target.read_bytes()
        self.assertTrue(old.startswith(b"%PDF-"))
        with self.assertRaisesRegex(siyuan.Error,"已存在"):
            capture_doc.export(self.data,target,event)
        self.assertEqual(old,target.read_bytes())
        self.assertEqual(list(self.root.iterdir()),[target])

    @unittest.skipUnless(os.environ.get("FLOWDECK_TEST_OCR_SAMPLE"),"needs OCR fixture")
    def test_ui_document_and_markdown(self):
        if capture_doc.convert_local.requirements(".png").get(".docx",True):
            self.skipTest("requires OCR and Word export components")
        data=Path(os.environ["FLOWDECK_TEST_OCR_SAMPLE"]).read_bytes()
        ui=notes_ui.Window()
        ui.root.withdraw()
        try:
            ui.start("capture_doc",data)
            from tkinter import ttk
            box=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Combobox))
            with patch.object(capture_doc.filedialog,"asksaveasfilename",return_value=""):
                ui.buttons[0].invoke()
            self.assertFalse(ui.busy)
            for ext in (".md",".docx"):
                target=self.root/("截图 报告"+ext)
                box.set(capture_doc.FORMATS[ext])
                with patch.object(capture_doc.filedialog,"asksaveasfilename",return_value=str(target)):
                    ui.buttons[0].invoke()
                until=time.monotonic()+90
                while ui.busy and time.monotonic()<until:
                    ui.root.update()
                    time.sleep(.02)
                self.assertTrue(target.exists(),ui.msg.get())
                if ext==".md":
                    text=target.read_text(encoding="utf8")
                    self.assertIn("FlowDeck",text)
                    image=self.root/unquote(text.split("![原页](")[1].split(")")[0])
                    with Image.open(image) as im:im.verify()
                else:
                    from docx import Document
                    doc=Document(target)
                    self.assertIn("FlowDeck","".join(p.text for p in doc.paragraphs))
                    self.assertEqual(len(doc.inline_shapes),1)
        finally:
            for job in ui.root.tk.call("after","info"):ui.root.after_cancel(job)
            ui.root.destroy()
