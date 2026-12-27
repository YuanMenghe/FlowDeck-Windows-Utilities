import tempfile,unittest,threading,os
from pathlib import Path
import pymupdf
from pdf_local import process,Error,merge_plan,grouped_default,remember_grouped
from unittest.mock import patch

class PasswordCopy(unittest.TestCase):
    def test_publish_retry(self):
        from pdf_local import _publish
        locked=PermissionError()
        locked.winerror=5
        self.source.write_bytes(b"new")
        with patch.object(Path,"rename",side_effect=locked),patch("pdf_local.time.sleep",side_effect=lambda _:self.target.write_bytes(b"old")):
            with self.assertRaisesRegex(Error,"冲突"):_publish(self.source,self.target,None)
        self.assertEqual(self.target.read_bytes(),b"old")
        self.target.unlink()
        with patch.object(Path,"rename",side_effect=[locked,None]) as rename:
            _publish(self.source,self.target,None)
        self.assertEqual(rename.call_count,2)

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.source=self.root/"加密.pdf"
        self.target=self.root/"副本.pdf"

    def sample(self,restricted=False):
        with pymupdf.open() as doc:
            for k in range(2):
                doc.new_page().insert_text((30,50),f"Page {k+1}  123.45")
            doc.set_toc([[1,"第一章",1],[1,"第二章",2]])
            doc.save(self.source,encryption=pymupdf.PDF_ENCRYPT_AES_256,
                     user_pw=" reader ",owner_pw="owner",permissions=4 if restricted else -1)
        original=self.source.read_bytes()
        self.addCleanup(lambda:self.assertEqual(self.source.read_bytes(),original))

    def test_copy(self):
        self.sample()
        self.assertEqual(process(9,[self.source],self.target," reader "),2)
        with pymupdf.open(self.source) as src,pymupdf.open(self.target) as out:
            self.assertTrue(src.needs_pass)
            self.assertTrue(src.authenticate(" reader "))
            self.assertFalse(out.needs_pass)
            self.assertEqual(src.get_toc(),out.get_toc())
            for a,b in zip(src,out):
                self.assertEqual(a.get_text(),b.get_text())
                self.assertEqual(a.get_pixmap().samples,b.get_pixmap().samples)

    def test_window(self):
        import notes_ui,tkinter.ttk as ttk
        import pdf_local
        self.sample()
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[self.source]
        pdf_local.present(ui,9)
        field=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry))
        self.assertTrue(field.cget("show"))
        field.insert(0," reader ")
        ui.run=lambda work,done:done(work())
        with patch.object(pdf_local.filedialog,"asksaveasfilename",side_effect=["",str(self.target)]):
            ui.buttons[-1].invoke()
            self.assertFalse(self.target.exists())
            ui.buttons[-1].invoke()
        self.assertEqual(field.get(),"")
        self.assertIn("2 页",ui.msg.get())
        with pymupdf.open(self.target) as doc:
            self.assertFalse(doc.needs_pass)

    def test_known_password_route(self):
        import time, notes_ui, pdf_local
        from tkinter import ttk
        from PIL import Image
        import io
        image=io.BytesIO()
        Image.new("RGB",(64,32),(42,147,130)).save(image,"PNG")
        password=" example 123 "
        with pymupdf.open() as doc:
            for n in range(2):
                page=doc.new_page(width=360,height=480)
                page.insert_text((20,45),f"Report {n+1}  12.50",fontsize=15)
                page.insert_image(pymupdf.Rect(20,80,180,160),stream=image.getvalue())
                page.add_text_annot((200,200),"Note "+str(n))
            doc[0].insert_link({"kind":pymupdf.LINK_GOTO,"from":pymupdf.Rect(20,30,180,48),
                                "page":1,"to":pymupdf.Point(0,0)})
            doc.set_toc([[1,"第一节",1],[1,"附图",2]])
            doc.save(self.source,encryption=pymupdf.PDF_ENCRYPT_AES_256,
                     user_pw=password,owner_pw="fixture owner",permissions=-1)
        original=self.source.read_bytes()
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        errors=[]
        ui.root.report_callback_exception=lambda *args:errors.append(args[1])
        with patch.dict(os.environ,FLOWDECK_SOURCE_VIEW=""):
            ui.start("pdf=9")
        field=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry))
        with patch.object(pdf_local.filedialog,"askopenfilename",return_value=str(self.source)), \
             patch.object(pdf_local.filedialog,"asksaveasfilename",return_value=str(self.target)) as save:
            field.insert(0,"previous")
            ui.buttons[0].invoke()
            self.assertEqual(field.get(),"")
            ui.buttons[-1].invoke()
            save.assert_not_called()
            field.insert(0,password)
            ui.buttons[-1].invoke()
            self.assertEqual(field.get(),"")
            deadline=time.monotonic()+20
            while ui.busy and time.monotonic()<deadline:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(ui.busy)
            self.assertFalse(errors,errors)
            self.assertNotIn(password,ui.msg.get())
            self.assertIn("已输出 2 页",ui.msg.get())
        self.assertEqual(self.source.read_bytes(),original)
        with pymupdf.open(self.source) as src,pymupdf.open(self.target) as out:
            self.assertTrue(src.needs_pass)
            self.assertTrue(src.authenticate(password))
            self.assertFalse(out.needs_pass)
            self.assertEqual(out.get_toc(),src.get_toc())
            self.assertEqual(out[0].get_links()[0]["page"],1)
            for index,(a,b) in enumerate(zip(src,out)):
                self.assertEqual([ann.info["content"] for ann in b.annots()],["Note "+str(index)])
                self.assertTrue(b.get_images())
                self.assertEqual(a.get_text(),b.get_text())
                self.assertEqual(a.get_pixmap().samples,b.get_pixmap().samples)

    def form(self,variant=""):
        with pymupdf.open() as doc:
            for i,kind in enumerate((pymupdf.PDF_WIDGET_TYPE_TEXT,pymupdf.PDF_WIDGET_TYPE_CHECKBOX)):
                page=doc.new_page(width=240,height=140)
                w=pymupdf.Widget()
                w.field_type=kind
                w.field_name=("amount","accepted")[i]
                w.rect=pymupdf.Rect(20,30,60 if i else 180,60)
                w.field_value=True if i else "12.50"
                page.add_widget(w)
            catalog=doc.pdf_catalog()
            if variant=="signed":doc.xref_set_key(catalog,"AcroForm/SigFlags","3")
            if variant=="xfa":doc.xref_set_key(catalog,"AcroForm/XFA","[]")
            if variant=="hidden":
                ref=doc.get_new_xref()
                doc.update_object(ref,"<< /FT /Sig /T (signature) >>")
                fields=doc.xref_get_key(catalog,"AcroForm/Fields")[1]
                doc.xref_set_key(catalog,"AcroForm/Fields",fields[:-1]+f" {ref} 0 R]")
            doc.save(self.source,encryption=pymupdf.PDF_ENCRYPT_AES_256,
                     user_pw="reader",owner_pw="owner",permissions=-1)

    def test_editable_form_copy(self):
        self.form()
        original=self.source.read_bytes()
        self.assertEqual(process(9,[self.source],self.target,"reader"),2)
        with pymupdf.open(self.source) as src,pymupdf.open(self.target) as copy:
            self.assertFalse(copy.needs_pass)
            self.assertTrue(src.authenticate("reader"))
            for a,b in zip(src,copy):
                self.assertEqual(a.get_pixmap().samples,b.get_pixmap().samples)
            page=copy[0]
            widget=next(page.widgets())
            self.assertEqual(widget.field_value,"12.50")
            widget.field_value="24.00"
            widget.update()
            self.assertEqual(next(copy[1].widgets()).field_value,"Yes")
            edited=copy.tobytes()
        with pymupdf.open(stream=edited,filetype="pdf") as doc:
            self.assertEqual(next(doc[0].widgets()).field_value,"24.00")
        self.assertEqual(original,self.source.read_bytes())

    def test_reject_complex_forms(self):
        for variant in ("signed","xfa","hidden"):
            with self.subTest(variant=variant):
                self.form(variant)
                with self.assertRaisesRegex(Error,"签名|XFA"):
                    process(9,[self.source],self.target,"owner")
                self.assertFalse(self.target.exists())
                self.source.unlink()

    def test_form_changed_before_publish(self):
        self.form()
        save=pymupdf.Document.save
        def altered(doc,*args,**kwargs):
            page=doc[0]
            widget=next(page.widgets())
            widget.field_value="99.99"
            widget.update()
            save(doc,*args,**kwargs)
        with patch.object(pymupdf.Document,"save",altered),self.assertRaisesRegex(Error,"表单字段"):
            process(9,[self.source],self.target,"reader")
        self.assertEqual(list(self.root.iterdir()),[self.source])

    def test_restricted(self):
        self.sample(True)
        with self.assertRaisesRegex(Error,"所有者"):
            process(9,[self.source],self.target," reader ")
        self.assertFalse(self.target.exists())
        self.assertEqual(process(9,[self.source],self.target,"owner"),2)

    def test_no_output(self):
        self.sample()
        for pw in ("","wrong"," reader \0extra"):
            with self.assertRaisesRegex(Error,"密码"):
                process(9,[self.source],self.target,pw)
        stop=threading.Event()
        original=pymupdf.Document.save
        def cancel(*args,**kw):
            original(*args,**kw)
            stop.set()
        with patch.object(pymupdf.Document,"save",cancel),self.assertRaisesRegex(Error,"取消"):
            process(9,[self.source],self.target,"owner",stop)
        self.assertEqual(list(self.root.iterdir()),[self.source])
        for existing in (self.source,self.target):
            if existing==self.target:existing.write_bytes(b"keep")
            with self.assertRaisesRegex(Error,"已存在"):
                process(9,[self.source],existing,"owner")
        self.assertEqual(self.target.read_bytes(),b"keep")

class PageTools(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.files=[]
        for title,count in (("A",4),("B",2)):
            f=self.root/(title+".pdf")
            self.files.append(f)
            if "FLOWDECK_TEST_PAGES" in os.environ:
                f.write_bytes((Path(os.environ["FLOWDECK_TEST_PAGES"])/f.name).read_bytes())
            else:
                make_pages(f,title,count)
        self.original=[f.read_bytes() for f in self.files]
    def tearDown(self):
        self.assertEqual([f.read_bytes() for f in self.files],self.original)
    def ids(self,path):
        with pymupdf.open(path) as doc:
            return [p.get_text().splitlines()[0] for p in doc]
    def test_merge_split(self):
        out=self.root/"合并.pdf"
        process(2,self.files[::-1],out)
        self.assertEqual(self.ids(out),["B 1","B 2","A 1","A 2","A 3","A 4"])
        folder=self.root/"split"
        process(3,[out],folder,"4")
        self.assertEqual([len(self.ids(p)) for p in sorted(folder.iterdir())],[4,2])
        if os.getenv("FLOWDECK_PDF_SAMPLE"):
            import subprocess
            subprocess.run(["pdftoppm","-singlefile","-png","-r","110",str(out),os.environ["FLOWDECK_PDF_SAMPLE"]],check=True)
    def test_extract_remove_render(self):
        files=self.files[:1]
        process(4,files,self.root/"ex.pdf","3, 1-2")
        self.assertEqual(self.ids(self.root/"ex.pdf"),["A 3","A 1","A 2"])
        process(5,files,self.root/"rest.pdf","1,3")
        self.assertEqual(self.ids(self.root/"rest.pdf"),["A 2","A 4"])
        process(6,files,self.root/"png","2,4")
        self.assertEqual(sorted(p.name for p in (self.root/"png").iterdir()),["p0002.png","p0004.png"])
    def test_multi_render(self):
        from PIL import Image
        dup=self.root/"同名"/"A.pdf"
        dup.parent.mkdir()
        dup.write_bytes(self.original[1])
        inputs=[self.files[0],dup]
        out=self.root/"输出"
        with self.assertRaisesRegex(Error,"002 - A"):
            process(6,inputs,out,"1,3")
        self.assertFalse(out.exists())
        self.assertEqual(process(6,inputs,out,"1-2",dpi=300),4)
        for i,source in enumerate(inputs,1):
            folder=out/f"{i:03} - A"
            self.assertEqual(sorted(p.name for p in folder.iterdir()),["p0001.png","p0002.png"])
            with pymupdf.open(source) as doc:
                for n in (1,2):
                    with Image.open(folder/f"p{n:04}.png") as img:
                        self.assertAlmostEqual(img.info["dpi"][0],300,delta=.1)
                        self.assertEqual(img.tobytes(),doc[n-1].get_pixmap(dpi=300).samples)
        with self.assertRaises(Error):process(6,inputs,out)
        self.assertEqual(process(6,inputs,self.root/"所有页",dpi=96),6)
        self.assertEqual(dup.read_bytes(),self.original[1])

    def test_first_last_and_split_order(self):
        out=self.root/"首尾.pdf"
        process(4,self.files[:1],out,"4，1")
        self.assertEqual(self.ids(out),["A 4","A 1"])
        process(3,self.files[:1],self.root/"parts","3")
        self.assertEqual([self.ids(p) for p in sorted((self.root/"parts").iterdir())],
                         [["A 1","A 2","A 3"],["A 4"]])

    def test_safety(self):
        out=self.root/"out.pdf"
        for spec in ("","0","1-5","2,2","2-1","1-4"):
            with self.assertRaises(Error):process(5,self.files[:1],out,spec)
        with self.assertRaises(Error):process(2,self.files,self.files[0])
        stop=threading.Event();stop.set()
        with self.assertRaises(Error):process(2,self.files,out,stop=stop)
        self.assertFalse(out.exists())
    def test_group_order_and_rollback(self):
        from PIL import Image
        a,b=[self.root/f/"示例" for f in ("x","y")]
        a.mkdir(parents=True);b.mkdir(parents=True)
        first=a/"first.pdf";last=a/"last.pdf"
        first.write_bytes(self.original[1]);last.write_bytes(self.original[0])
        img=b/"sample.png"
        Image.new("RGB",(300,180),"red").save(img)
        order=[first,img,last]
        out=self.root/"grouped"
        plan=merge_plan(order)
        self.assertEqual(len(plan),2)
        self.assertNotEqual(plan[0][0],plan[1][0])
        self.assertEqual(process(2,order,out,grouped=True),7)
        self.assertEqual(self.ids(out/plan[0][0]),["B 1","B 2","A 1","A 2","A 3","A 4"])
        with pymupdf.open(out/plan[1][0]) as pdf:
            self.assertEqual(len(pdf),1)
            self.assertTrue(pdf[0].get_images())
        self.assertRaises(Error,process,2,order,out,grouped=True)
        bad=self.root/"not-created"
        self.assertRaises(Error,process,2,[first,b/"missing.pdf"],bad,grouped=True)
        self.assertFalse(bad.exists())
    def test_group_preference(self):
        with patch.dict(os.environ,LOCALAPPDATA=str(self.root)):
            self.assertFalse(grouped_default())
            remember_grouped(True)
            self.assertTrue(grouped_default())
            remember_grouped(False)
            self.assertFalse(grouped_default())
    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD")=="1","isolated Word")
    def test_mixed_office(self):
        import docx
        from PIL import Image
        img=self.root/"photo.png"
        Image.new("RGB",(120,130),"blue").save(img)
        doc=self.root/"letter.docx"
        w=docx.Document()
        w.add_paragraph("WordSample")
        w.save(doc)
        before=(doc.read_bytes(),img.read_bytes())
        out=self.root/"mixed.pdf"
        self.assertEqual(process(2,[self.files[1],doc,img,self.files[0]],out),8)
        with pymupdf.open(out) as pdf:
            self.assertIn("B 1",pdf[0].get_text())
            self.assertIn("B 2",pdf[1].get_text())
            self.assertIn("WordSample",pdf[2].get_text())
            self.assertTrue(pdf[3].get_images())
            self.assertIn("A 1",pdf[4].get_text())
        self.assertEqual(before,(doc.read_bytes(),img.read_bytes()))
def make_pages(f,title,count):
    from reportlab.pdfgen.canvas import Canvas
    c=Canvas(str(f),pagesize=(300,160))
    for i in range(count):
        c.setFillColorRGB(.1,.3,.4)
        c.setFont("Helvetica-Bold",28)
        c.drawString(28,80,f"{title} {i+1}")
        c.setFont("Helvetica",13)
        c.drawString(28,50,"FlowDeck / Page order check")
        c.showPage()
    c.save()

if __name__=="__main__":unittest.main()
