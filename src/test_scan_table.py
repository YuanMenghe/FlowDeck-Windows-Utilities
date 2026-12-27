"""Synthetic vector tables, image-only PDFs and real Tesseract. No input fixtures."""
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
import unittest
import pymupdf
from docx import Document
from openpyxl import load_workbook
from convert_local import convert
from scan_local import Word
import scan_table


def ruled(page, changed=False):
    for y in (20,80,140,200,260):
        page.draw_line((20,y),(560,y),width=1)
    for x in (20,200,380,560):
        page.draw_line((x,80 if x==200 else 20),(x,260),width=1)
    for x,y,text in [(50,57,"Summary"),(405,57,"Score"),(45,117,"Alpha"),
                     (240,117,"34.25"),(415,117,"12.5%"),(45,177,"Beta"),
                     (415,177,"90.75" if changed else "88.14"),(45,237,"Gamma"),
                     (240,237,"0.034"),(415,237,"5.0%")]:
        page.insert_text((x,y),text,fontsize=21)


class GridTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.mixed=self.root/"mixed.pdf"
        self.vector=self.root/"native.pdf"
        self.raster=self.root/"table.png"
        with pymupdf.open() as pdf:
            page=pdf.new_page(width=580,height=280)
            ruled(page)
            pdf.save(self.vector)
            with pymupdf.open() as temp:
                p=temp.new_page(width=580,height=280)
                ruled(p,True)
                pix=p.get_pixmap(matrix=pymupdf.Matrix(2,2))
                pix.save(str(self.raster))
                page=pdf.new_page(width=580,height=280)
                page.insert_image(page.rect,pixmap=pix)
            pdf.save(self.mixed)

    def merged_sample(self):
        src=self.root/"merged.pdf"
        with pymupdf.open() as pdf:
            page=pdf.new_page(width=600,height=280)
            for y in (20,80,140,200,260):
                page.draw_line((300 if y==140 else 20,y),(440 if y==200 else 580,y),width=1)
            for x in (20,160,300,440,580):
                if x==160:
                    page.draw_line((x,20),(x,80),width=1)
                    page.draw_line((x,200),(x,260),width=1)
                else:
                    page.draw_line((x,20),(x,260),width=1)
            for x,y,text in ((40,57,"First"),(180,57,"Name"),(320,57,"Value"),(460,57,"Rate"),
                             (179,147,"Group"),(320,117,"34.25"),(460,117,"12.5%"),
                             (320,177,"88.14"),(460,237,"5.0%"),(40,237,"Beta"),(320,237,"0.034")):
                page.insert_text((x,y),text,fontsize=19)
            pdf.save(src)
            return src,page.get_pixmap(matrix=pymupdf.Matrix(2,2)).tobytes("png")

    def test_merge_exports(self):
        from zipfile import ZipFile
        src,_=self.merged_sample()
        sheet=load_workbook(BytesIO(convert(src,self.root/"merged.xlsx").read_bytes())).active
        self.assertEqual({str(s) for s in sheet.merged_cells.ranges},{"A3:B4","D4:D5"})
        self.assertEqual(sheet["A3"].value,"Group")
        self.assertEqual(sheet["D4"].value,"5.0%")
        self.assertEqual(sheet["C5"].value,"0.034")
        self.assertIsNone(sheet["B5"].value)
        table=Document(convert(src,self.root/"merged.docx")).tables[0]
        self.assertEqual(table.cell(2,1).text,"Group")
        self.assertEqual(table.cell(3,3).text,"5.0%")
        self.assertEqual(table.cell(3,1).text,"")
        import shutil
        from unittest.mock import patch
        from lxml import html
        which=shutil.which
        for mode in ("native","installed"):
            def resolve(cmd,*args,**kwargs):
                return None if mode=="native" and cmd=="pandoc" else which(cmd,*args,**kwargs)
            with patch("convert_local.shutil.which",side_effect=resolve):
                page=convert(src,self.root/(mode+".html")).read_text(encoding="utf-8")
                with ZipFile(convert(src,self.root/(mode+".epub"))) as book:
                    epub="".join(book.read(p).decode() for p in book.namelist() if p.endswith(".xhtml") and b"<table" in book.read(p))
            for text in (page,epub):
                cells=html.fromstring(text.encode()).xpath("//td|//th")
                merged=[(td.get("colspan","1"),td.get("rowspan","1"),td.text_content().strip().removesuffix(" ⚑")) for td in cells if td.get("rowspan")]
                self.assertEqual(merged,[("2","2","Group"),("1","2","5.0%")],mode)
                self.assertEqual(len(cells),12)

    def test_document_review(self):
        import notes_ui,table_ui,convert_ui
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.run=lambda task,done:done(task())
        panel=convert_ui.Conversion(ui)
        panel.files=[self.mixed]
        initial=self.mixed.read_bytes()
        seen=[]
        actual=table_ui.Review
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        def click(name):
            next(w for row in ui.main.winfo_children() for w in row.winfo_children()
                 if w.winfo_class()=="TButton" and w.cget("text")==name).invoke()
        def edit(value):
            e=seen[-1].editor
            e.delete("1.0","end")
            e.insert("1.0",value)
        with patch.object(table_ui,"Review",side_effect=track):
            panel.review_table()
            key=seen[-1].active
            old=seen[-1].sheet[key].value
            self.assertIsNotNone(seen[-1].crop)
            self.check_page_map(ui,seen[-1],"A2")
            edit("changed")
            click("下一页")
            self.assertEqual(seen[-1].sheet.title,"第2页")
            self.assertIsNotNone(seen[-1].crop)
            self.check_page_map(ui,seen[-1],"C5")
            self.check_document_scope(ui,seen[-1],click)
            second=seen[-1].active
            edit("=123")
            click("上一页")
            seen[-1].select(key)
            self.assertEqual(seen[-1].sheet[key].value,"changed")
            seen[-1].restore()
            self.assertEqual(seen[-1].sheet[key].value,old)
            out=self.root/"checked.xlsx"
            with patch.object(table_ui.filedialog,"asksaveasfilename",return_value=str(out)):
                click("另存 Excel")
        book=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(len(book.worksheets),2)
        cell=book.worksheets[1][second]
        self.assertEqual((cell.value,cell.data_type,cell.fill.patternType),("=123","s","solid"))
        self.assertEqual(self.mixed.read_bytes(),initial)
        self.assertFalse(Path(ui.preview_dir.name).exists())

    def check_page_map(self,ui,review,target):
        import table_ui,tkinter as tk
        active=review.active
        dlg=table_ui.page_map(review)
        dlg.withdraw()
        children=[w for row in dlg.winfo_children() for w in row.winfo_children()]
        canvas=next(w for w in children if isinstance(w,tk.Canvas))
        buttons={w.cget("text"):w for w in children if isinstance(w,(tk.ttk.Button,tk.ttk.Checkbutton))}
        self.assertEqual(len(canvas.find_withtag(target)),1)
        buttons["只看待核对"].invoke()
        self.assertEqual({canvas.gettags(i)[1] for i in canvas.find_withtag("region")},
                         set(review.pending))
        buttons["只看待核对"].invoke()
        buttons["原始大小"].invoke()
        self.assertEqual(canvas.photo.width(),review.source["image"].width)
        left,top,right,bottom=canvas.coords(target)
        canvas.xview_moveto(.25)
        canvas.yview_moveto(.15)
        canvas.select_at(int((left+right)/2-canvas.canvasx(0)),int((top+bottom)/2-canvas.canvasy(0)))
        self.assertEqual(review.active,target)
        self.assertFalse(dlg.winfo_exists())
        review.select(active)

    def test_page_click_event(self):
        import notes_ui,table_ui,tkinter as tk
        from unittest.mock import patch
        ui=notes_ui.Window()
        self.addCleanup(ui.close)
        ui.root.attributes("-alpha",0)
        ui.root.geometry("+32000+32000")
        ui.run=lambda task,done:done(task())
        seen=[]
        actual=table_ui.Review
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        with patch.object(table_ui,"Review",side_effect=track):
            table_ui.present(ui,None,document=self.vector)
        ui.root.update()
        review=seen[-1]
        review.select("A2")
        dlg=table_ui.page_map(review)
        dlg.attributes("-alpha",0)
        dlg.geometry("600x420+32000+32000")
        ui.root.update()
        children=[w for row in dlg.winfo_children() for w in row.winfo_children()]
        canvas=next(w for w in children if isinstance(w,tk.Canvas))
        next(w for w in children if isinstance(w,tk.ttk.Button) and w.cget("text")=="原始大小").invoke()
        ui.root.update()
        canvas.xview_moveto(1)
        canvas.yview_moveto(1)
        x,y,r,b=canvas.coords("C5")
        px,py=int((x+r)/2-canvas.canvasx(0)),int((y+b)/2-canvas.canvasy(0))
        self.assertTrue(0<px<canvas.winfo_width() and 0<py<canvas.winfo_height())
        canvas.event_generate("<Button-1>",x=px,y=py)
        ui.root.update()
        self.assertFalse(dlg.winfo_exists())
        self.assertEqual(review.active,"C5")
        self.assertEqual(review.editor.get("1.0","end-1c"),"5.0%")

    def test_text_page_map(self):
        import table_ui,notes_ui
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.run=lambda task,done:done(task())
        doc=self.root/"text.pdf"
        with pymupdf.open() as pdf:
            page=pdf.new_page()
            page.insert_text((80,90),"Overview of the clinical results",fontsize=18)
            page.insert_text((80,200),"Follow up at week twelve",fontsize=18)
            pdf.save(doc)
        seen=[]
        actual=table_ui.Review
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        with patch.object(table_ui,"Review",side_effect=track):
            table_ui.present(ui,None,document=doc)
        review=seen[0]
        self.assertFalse(review.source["locations"])
        self.assertIn("Overview",review.sheet["A2"].value)
        self.assertIn("Follow",review.sheet["A3"].value)
        self.assertIsNotNone(review.crop)
        self.check_page_map(ui,review,"A3")
        review.editor.delete("1.0","end")
        dlg=table_ui.page_map(review)
        dlg.withdraw()
        canvas=next(w for row in dlg.winfo_children() for w in row.winfo_children()
                    if w.winfo_class()=="Canvas")
        self.assertEqual(canvas.itemcget("A2","outline"),"#c93645")
        self.assertEqual(canvas.itemcget("A3","outline"),"#408db6")
        x,y,r,b=canvas.coords("A3")
        canvas.select_at((x+r)/2-canvas.canvasx(0),(y+b)/2-canvas.canvasy(0))
        self.assertEqual(review.active,"A3")
        self.assertIsNone(canvas.photo)

    def check_document_scope(self,ui,review,click):
        import table_review as table,cell_review,time,tkinter as tk
        from unittest.mock import patch
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        def dialog():
            dlg=next(w for w in ui.root.winfo_children() if isinstance(w,tk.Toplevel))
            self.assertIn("第2页",dlg.title())
            buttons={w.cget("text"):w for w in descendants(dlg)
                     if isinstance(w,(tk.ttk.Button,tk.ttk.Checkbutton))}
            model=next(w for w in descendants(dlg) if isinstance(w,tk.ttk.Entry))
            model.insert(0,"fixture")
            return buttons
        review.check_btn.invoke()
        controls=dialog()
        with patch.object(cell_review.messagebox,"askyesno",return_value=False) as prompt,patch.object(cell_review,"external") as send:
            controls["AI 复核…"].invoke()
            self.assertIn("第2页",prompt.call_args.args[1])
            send.assert_not_called()
        controls["关闭"].invoke()
        click("本页复核…")
        controls=dialog()
        self.assertTrue(controls["只核对标黄格"].instate(["selected"]))
        boxes={k:review.bounds(cell,right) for k,(cell,right,*_) in review.cells.items()
               if k in review.pending and review.bounds(cell,right)}
        self.assertTrue(boxes)
        self.assertLess(len(boxes),len(review.cells))
        expected=list(table.sheets(review.source["image"],boxes))
        with patch.object(table.messagebox,"askyesno",return_value=False) as prompt,patch.object(table,"external") as send:
            controls["AI 复核…"].invoke()
            self.assertIn("第2页 · 标黄格",prompt.call_args.args[1])
            self.assertNotIn("mixed.pdf",prompt.call_args.args[1])
            send.assert_not_called()
        def fake(keys,*args,**kw):
            return {k:"999.9" for k in keys},False
        before={k:review.sheet[k].value for k in boxes}
        with patch.object(table,"confirm",return_value="fixture"),patch.object(table,"external",side_effect=fake) as send:
            controls["AI 复核…"].invoke()
            end=time.monotonic()+5
            while controls["本机复读"].instate(["disabled"]) and time.monotonic()<end:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(controls["本机复读"].instate(["disabled"]))
            self.assertEqual([call.args[:2] for call in send.call_args_list],expected)
        self.assertEqual(before,{k:review.sheet[k].value for k in boxes})
        controls["关闭"].invoke()

    def test_merged_capture(self):
        import notes_ui,table_ui
        from unittest.mock import patch
        from types import SimpleNamespace
        _,data=self.merged_sample()
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        actual=table_ui.Review
        seen=[]
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        with patch.object(table_ui,"Review",side_effect=track):
            ui.start("scan_table",data)
        ui.root.update_idletasks()
        review=seen[0]
        self.assertNotIn("B4",review.cells)
        self.assertNotIn("D5",review.cells)
        review.clicked(SimpleNamespace(x=186,y=113))
        self.assertEqual(review.active,"A3")
        self.assertEqual(review.editor.get("1.0","end-1c"),"Group")
        self.assertAlmostEqual(review.photo.width()/review.photo.height(),280/120,delta=.05)
        self.assertEqual(review.sheet["C5"].value,"0.034")
        self.assertIn("C5",review.pending)
        self.assertEqual(review.sheet["D4"].value,"5.0%")
        self.assertIsNone(review.sheet["B5"].value)

    def test_reject_l_shape(self):
        from PIL import Image,ImageDraw
        im=Image.new("L",(400,400),255)
        draw=ImageDraw.Draw(im)
        for v in (20,140,260,380):
            start=140 if v==140 else 20
            draw.line((start,v,380,v),fill=0,width=2)
            draw.line((v,start,v,380),fill=0,width=2)
        self.assertIsNone(scan_table.detect(im))

    def two_tables(self,side=False):
        src=self.root/"two.pdf"
        with pymupdf.open() as pdf:
            page=pdf.new_page(width=1100 if side else 580,height=280 if side else 540)
            ruled(page)
            left,top=(620,20) if side else (70,330)
            if not side:
                page.insert_text((55,302),"Second group",fontsize=20)
            for x in (left,left+220,left+440):
                page.draw_line((x,top),(x,top+180),width=1)
            for y in (top,top+60,top+120,top+180):
                page.draw_line((left,y),(left+440,y),width=1)
            for x,y,text in [(40,38,"Name"),(260,38,"Value"),(40,98,"Delta"),
                             (260,98,"45.25"),(40,158,"Last")]:
                page.insert_text((left+x,top+y),text,fontsize=21)
            pdf.save(src)
            return src,page.get_pixmap(matrix=pymupdf.Matrix(2,2)).tobytes("png")

    def test_multiple_exports(self):
        from zipfile import ZipFile
        from lxml import html
        src,_=self.two_tables()
        sh=load_workbook(BytesIO(convert(src,self.root/"two.xlsx").read_bytes())).active
        self.assertIn("A2:B2",sh.merged_cells)
        self.assertEqual([sh[k].value for k in ("B5","A6","A7","B8","B9")],
                         ["0.034","Second group","Name","45.25",None])
        doc=Document(convert(src,self.root/"two.docx"))
        self.assertEqual([len(t.columns) for t in doc.tables],[3,2])
        self.assertEqual(doc.tables[1].cell(1,1).text,"45.25")
        self.assertEqual(sum(p.text=="Second group" for p in doc.paragraphs),1)
        page=convert(src,self.root/"two.html").read_bytes()
        with ZipFile(convert(src,self.root/"two.epub")) as book:
            epub=book.read("EPUB/p1.xhtml")
        for raw in (page,epub):
            nodes=html.fromstring(raw).xpath("//table|//p[normalize-space()='Second group']")
            self.assertEqual([n.tag for n in nodes],["table","p","table"])
            self.assertEqual(nodes[1].text_content(),"Second group")
            self.assertEqual(nodes[2].xpath(".//tr[2]/td[2]")[0].text_content(),"45.25")

    def test_side_by_side(self):
        src,_=self.two_tables(True)
        sh=load_workbook(BytesIO(convert(src,self.root/"side.xlsx").read_bytes())).active
        self.assertIn("A2:B2",sh.merged_cells)
        self.assertEqual([sh[k].value for k in ("B5","A6","A7","B8","B9")],
                         ["0.034",None,"Name","45.25",None])

    def test_two_crops(self):
        import notes_ui,table_ui
        from unittest.mock import patch
        _,data=self.two_tables()
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        actual=table_ui.Review
        seen=[]
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        with patch.object(table_ui,"Review",side_effect=track):
            ui.start("scan_table",data)
        ui.root.update_idletasks()
        review=seen[0]
        self.assertEqual([s for s,_ in review.source["locations"]],[2,7])
        review.select("A6")
        self.assertEqual(review.editor.get("1.0","end-1c"),"Second group")
        self.assertIsNotNone(review.photo)
        left,top,right,bottom=review.bounds(review.sheet["A6"],1)
        self.assertTrue(100<=left<right<420 and 520<top<bottom<660)
        review.select("B6")
        self.assertIsNone(review.photo)
        review.select("B8")
        self.assertAlmostEqual(review.photo.width()/review.photo.height(),220/60,delta=.05)
        self.assertEqual(review.editor.get("1.0","end-1c"),"45.25")
        review.editor.delete("1.0","end")
        review.editor.insert("1.0","0045.250")
        review.confirm()
        out=self.root/"checked.xlsx"
        with patch.object(table_ui.filedialog,"asksaveasfilename",return_value=str(out)):
            ui.buttons[0].invoke()
        sh=load_workbook(BytesIO(out.read_bytes())).active
        self.assertEqual(sh["B8"].value,"0045.250")
        self.assertEqual(sh["B5"].value,"0.034")

    def continuation_sample(self):
        source=self.root/"pages.pdf"
        with pymupdf.open() as pdf:
            for i in range(4):
                page=pdf.new_page(width=580,height=280)
                for y in (20,80,140,200,260):
                    page.draw_line((20,y),(560,y),width=1)
                for x in (20,200 if i<2 else 250,380,560):
                    page.draw_line((x,20),(x,140 if x==380 else 260),width=1)
                for x,y,text in ((40,58,"Name"),(270,58,"Item"),(410,58,"Rate" if i<3 else "Year"),
                                 (40,118,"Alpha"),(270,118,"34.25"),(410,118,"12.5%"),
                                 (40,178,"Beta"),(270,178,"Group"),(40,238,"Total"),(270,238,"0.034")):
                    page.insert_text((x,y),text,fontsize=19)
                if i==1:
                    pix=page.get_pixmap(matrix=pymupdf.Matrix(2,2))
                    pdf.delete_page(1)
                    page=pdf.new_page(width=580,height=280)
                    page.insert_image(page.rect,pixmap=pix)
            pdf.save(source)
        return source

    def test_years_continuation(self):
        import scan_local,table_ui
        state={}
        book=scan_local.extract(self.continuation_sample(),self.root/"year.xlsx",review=state)
        def groups():
            grids=scan_table.reviewed_grids(book,state["grids"])
            return list(scan_table.continuation_groups(grids))
        for labels in (("地区","2025","2024"),("Region","2024","2025")):
            for sheet in book.worksheets[:2]:
                for c,text in enumerate(labels,1):sheet.cell(2,c).value=text
            self.assertEqual(groups(),[(0,2)])
        book.worksheets[1]["C2"]="2026"
        self.assertFalse(groups())
        for labels in (("Region","2024","2026"),("Region","2024","2024"),
                       ("2023","2024","2025"),("地区","12","13"),("地区","2024","2025%")):
            for sheet in book.worksheets[:2]:
                for c,text in enumerate(labels,1):sheet.cell(2,c).value=text
            self.assertFalse(groups())

    def test_review_continuation(self):
        import scan_local,table_ui
        from unittest.mock import patch
        state={}
        book=scan_local.extract(self.continuation_sample(),self.root/"stage.xlsx",review=state)
        def grids():
            return scan_table.reviewed_grids(book,state["grids"])
        second=book.worksheets[1]
        second["B2"]="Different"
        self.assertEqual(list(scan_table.continuation_groups(grids())),[])
        second["B2"]="Item"
        second["B5"]="=1+2"
        second["B5"].data_type="s"
        self.assertEqual(list(scan_table.continuation_groups(grids())),[(0,2)])
        target=self.root/"combined.xlsx"
        with patch.object(book,"save",side_effect=OSError("disk full")),self.assertRaises(OSError):
            table_ui.save(book,target,grids())
        self.assertFalse(target.exists())
        self.assertEqual(len(book.worksheets),4)
        table_ui.save(book,target,grids())
        result=load_workbook(BytesIO(target.read_bytes()))
        self.assertEqual(len(result.worksheets),5)
        sheet=result["疑似续表 1-2"]
        self.assertEqual(sheet["A8"].value,"第2页 / 5")
        self.assertEqual((sheet["C8"].value,sheet["C8"].data_type),("=1+2","s"))
        self.assertEqual(sheet["C8"].fill.patternType,"solid")
        self.assertIn("C7:D7",sheet.merged_cells)
        second["B2"]="ltem"
        second["B5"]="0.0034"
        from openpyxl.styles import PatternFill
        second["B5"].fill=PatternFill()
        other=self.root/"ambiguous.xlsx"
        table_ui.save(book,other,grids())
        check=load_workbook(BytesIO(other.read_bytes())).worksheets[-1]
        self.assertEqual(check["C6"].value,"ltem")
        self.assertEqual(check["C9"].value,"0.0034")
        self.assertIsNone(check["C9"].fill.patternType)
        plain=self.root/"plain.xlsx"
        table_ui.save(book,plain)
        self.assertEqual(len(load_workbook(BytesIO(plain.read_bytes())).worksheets),4)

    def test_continuation_units(self):
        import scan_local,table_ui
        from openpyxl.comments import Comment
        from openpyxl.styles import PatternFill
        state={}
        book=scan_local.extract(self.grouped_sample(),self.root/"stage.xlsx",review=state)
        first,second=book.worksheets[:2]
        first["B4"]="0.25 mg"
        first["B5"]="1毫克"
        second["B4"]="250 µg"
        second["B5"]="1000 ug"
        second["B4"].comment=Comment("小数点待核","FlowDeck")
        second["B4"].fill=PatternFill("solid",fgColor="FFD6CB")
        grids=scan_table.reviewed_grids(book,state["grids"])
        self.assertEqual(list(scan_table.continuation_groups(grids)),[(0,2)])
        self.assertEqual(scan_table.unit_conflicts(book,grids,0,2),{2:{0:{"mg"},1:{"μg"}}})
        target=self.root/"units.xlsx"
        table_ui.save(book,target,grids)
        saved=load_workbook(BytesIO(target.read_bytes()))
        joined=saved["疑似续表 1-2"]
        self.assertIn("跨页单位不同",joined["A1"].value)
        self.assertIn("C 列",joined["A1"].comment.text)
        self.assertIn("第2页 μg",joined["A1"].comment.text)
        self.assertEqual(joined["C6"].value,"250 µg")
        self.assertIn("小数点待核",joined["C6"].comment.text)
        self.assertIn("未换算",joined["C6"].comment.text)
        self.assertTrue(joined["C6"].fill.fgColor.rgb.endswith("FFD6CB"))
        self.assertTrue(joined["A6"].hyperlink.location.endswith("!A4"))
        self.assertEqual(saved.worksheets[1]["B4"].comment.text,"小数点待核")
        self.assertIn("C2:D2",joined.merged_cells)
        second["B4"]="0.25 mg"
        second["B5"]="1 mg"
        self.assertFalse(scan_table.unit_conflicts(book,grids,0,2))
        other=self.root/"corrected.xlsx"
        table_ui.save(book,other,grids)
        corrected=load_workbook(BytesIO(other.read_bytes())).worksheets[-1]
        self.assertNotIn("跨页单位",corrected["A1"].value)
        self.assertIsNone(corrected["A1"].comment)
        self.assertEqual(corrected["C6"].comment.text,"小数点待核")

    def test_unit_column_review_and_export(self):
        import scan_local,table_ui
        state={}
        book=scan_local.extract(self.grouped_sample(),self.root/"stage.xlsx",review=state)
        first,second=book.worksheets[:2]
        for sheet,symbol,group in ((first,"毫克","m"),(second,"µg","g")):
            sheet["B3"]="单位"
            sheet["B4"]=symbol
            sheet["B5"]=None
            sheet["A4"]=group
            sheet["C4"]="0.0250"
        grids=scan_table.reviewed_grids(book,state["grids"])
        self.assertEqual(scan_table.unit_conflicts(book,grids,0,2),{2:{0:{"mg"},1:{"μg"}}})
        target=self.root/"unit-column.xlsx"
        table_ui.save(book,target,grids)
        saved=load_workbook(BytesIO(target.read_bytes()))
        joined=saved["疑似续表 1-2"]
        self.assertIn("第2页 μg",joined["A1"].comment.text)
        self.assertEqual(joined["C6"].value,"µg")
        self.assertIn("未换算",joined["C6"].comment.text)
        self.assertEqual(joined["D6"].value,"0.0250")
        self.assertTrue(joined["A6"].hyperlink.location.endswith("!A4"))
        self.assertIsNone(joined["C7"].value)
        self.assertIsNone(joined["C7"].comment)
        self.assertIsNone(saved.worksheets[1]["B4"].comment)
        for sheet in (first,second):sheet["B3"]="Group"
        self.assertFalse(scan_table.unit_conflicts(book,grids,0,2))
        for sheet in (first,second):sheet["B3"]=" UNITS "
        self.assertTrue(scan_table.unit_conflicts(book,grids,0,2))
        second["B4"]="mg"
        self.assertFalse(scan_table.unit_conflicts(book,grids,0,2))

    def test_uncertain_unit_preserves_prior_warning(self):
        table=scan_table.Table([[("Group",False),("单位",False)],
                                [("Hg",False),("Hg",False)],
                                [("A",False),("",False)],
                                [("B",False),("µg",False)]],[],[],[],warnings={(1,1):"原提示"})
        scan_table._warn_scanned_units(table)
        self.assertEqual(table.rows[1],[("Hg",False),("Hg",True)])
        self.assertIn("原提示",table.warnings[1,1])
        self.assertIn("首字符",table.warnings[1,1])
        self.assertEqual(set(table.warnings),{(1,1)})
        self.assertEqual(table.rows[2][1],("",False))
        self.assertEqual(table.rows[3][1],("µg",False))

    def test_raster_unit_column_review(self):
        import scan_local,table_ui
        source=self.root/"units-scan.pdf"
        with pymupdf.open() as pdf:
            for unit in ("mg","ug","µg"):
                with pymupdf.open() as d:
                    a=d.new_page(width=580,height=280)
                    for y in (20,80,140,200,260):a.draw_line((20,y),(560,y),width=1)
                    for x in (20,200,380,560):a.draw_line((x,20),(x,260),width=1)
                    for i,row in enumerate([("Name","Unit","Result"),("Alpha",unit,"0.0250"),
                                             ("Beta",unit,""),("Gamma",unit,"-1.25")]):
                        for j,t in enumerate(row):a.insert_text((40+180*j,58+60*i),t,fontsize=19)
                    page=pdf.new_page(width=580,height=280)
                    page.insert_image(page.rect,pixmap=a.get_pixmap(matrix=pymupdf.Matrix(3,3)))
            pdf.save(source)
        with pymupdf.open(source) as pdf:
            self.assertTrue(all(not p.get_text().strip() for p in pdf))
        state={}
        book=scan_local.extract(source,self.root/"stage.xlsx",review=state)
        target=self.root/"review.xlsx"
        table_ui.save(book,target,state["grids"])
        saved=load_workbook(BytesIO(target.read_bytes()))
        joined=saved["疑似续表 1-3"]
        self.assertIn("跨页单位",joined["A1"].value)
        for n,s in enumerate(saved.worksheets[:3]):
            self.assertEqual([s[f"C{i}"].value for i in range(3,6)],["0.0250",None,"-1.25"])
            for row in range(3,6):
                cell=s[f"B{row}"]
                copy=joined[f"C{row+n*3}"]
                self.assertTrue(cell.value)
                self.assertEqual(copy.value,cell.value)
                if scan_table._quantity_unit(cell.value,standalone=True)!=("mg" if not n else "μg"):
                    for item in (cell,copy):
                        self.assertIsNotNone(item.comment)
                        self.assertIn("单位未能自动核对",item.comment.text)
                        self.assertTrue(item.fill.fgColor.rgb.endswith("FFD6CB"))

    def test_unit_spellings(self):
        for text,unit in (("≤ 3 mg / kg / day","mg/kg/day"),("2.3 mmol/l","mmol/L"),
                          ("−1.25 μmol/L","μmol/L"),("0.4 mg/m2","mg/m²"),
                          ("5％","%"),("18‰","‰"),("250微克","μg"),("5 µl","μL"),
                          ("2.1E+4 IU/mL","IU/mL"),("0.25",None),("2 mg extra",None),
                          ("10 mL/min/1.73m²",None),("=1+2",None),("4 MG",None)):
            self.assertEqual(scan_table._quantity_unit(text),unit,text)

    def test_continuation(self):
        source=self.continuation_sample()
        out=convert(source,self.root/"pages.xlsx")
        book=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(book.sheetnames,["第1页","第2页","第3页","第4页","疑似续表 1-2"])
        combined=book.worksheets[-1]
        delta=int(book.worksheets[1]["B2"].value!="Item")
        if delta:
            self.assertEqual(combined["C6"].value,book.worksheets[1]["B2"].value)
            self.assertEqual(combined["C6"].fill.patternType,"solid")
            self.assertIn("待核",combined["A6"].value)
        self.assertEqual([combined[k].value for k in ("B2","C5",f"A{6+delta}",f"D{6+delta}",f"C{8+delta}")],
                         ["Name","0.034","第2页 / 3","12.5%","0.034"])
        self.assertEqual(combined[f"C{8+delta}"].fill.patternType,"solid")
        self.assertEqual(combined[f"C{8+delta}"].data_type,"s")
        self.assertIn(f"C{7+delta}:D{7+delta}",combined.merged_cells)
        self.assertEqual(book.worksheets[1]["A2"].value,"Name")

    def test_recheck_unit_hint(self):
        import notes_ui,table_ui
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        actual=table_ui.Review
        seen=[]
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        with patch.object(table_ui,"Review",side_effect=track):
            table_ui.present(ui,None,document=self.grouped_sample(units=("10 mg","25 ug","50 ug")))
        self.addCleanup(ui.preview_dir.cleanup)
        children=[w for row in ui.main.winfo_children() for w in row.winfo_children()]
        refresh=next(b for b in children if b.winfo_class()=="TButton" and b["text"]=="重新匹配")
        hint=next(b for b in children if b.winfo_class()=="TLabel" and "重新匹配" in b["text"])
        self.assertIn("单位不同",hint["text"])
        self.assertIn("B 列 mg、μg",hint["text"])
        editor=seen[0]
        editor.select("B4")
        editor.editor.replace("1.0","end","10 ug")
        refresh.invoke()
        self.assertNotIn("单位不同",hint["text"])
        self.assertIn("1–2",hint["text"])
        editor.editor.replace("1.0","end","10 mg")
        refresh.invoke()
        self.assertIn("单位不同",hint["text"])

    def test_tiff_table_break(self):
        from PIL import Image
        from unittest.mock import patch
        import scan_local
        source=self.root/"表格.tiff"
        with pymupdf.open(self.grouped_sample(same=True)) as pdf:
            pix=pdf[0].get_pixmap(matrix=pymupdf.Matrix(3,3))
            image=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
            image.save(source,save_all=True,append_images=[image.copy(),image.copy()],compression="tiff_deflate")
        with patch.object(scan_local,"orient",side_effect=AssertionError("unexpected OCR")):
            with self.assertRaises(scan_local.TablePageError):
                scan_local.extract(source,self.root/"invalid.xlsx",new_tables=(4,))
        out=convert(source,self.root/"tiff.xlsx",new_tables=(2,))
        result=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(result.sheetnames,["第1页","第2页","第3页","疑似续表 2-3"])
        self.assertEqual(result.worksheets[-1]["A4"].hyperlink.location,"'第2页'!A4")

    def test_batch_table_rules(self):
        import convert_ui,queue,threading
        from shutil import copyfile
        a=self.grouped_sample(same=True)
        b=Path(copyfile(a,self.root/"b.pdf"))
        c=Path(copyfile(a,self.root/"c.pdf"))
        d=Path(copyfile(a,self.root/"d.pdf"))
        pairs=[(p,p.with_suffix(".xlsx")) for p in (a,b,c,d)]
        results=queue.Queue()
        convert_ui.run_batch(pairs,threading.Event(),results,table_rules={a:(4,),b:None,c:(2,)})
        items=list(iter(results.get_nowait,None))
        self.assertEqual([s for _,s,_ in items if s!="处理中"],["失败","完成","完成","完成"],items)
        self.assertIn("页码超出",items[1][2])
        self.assertFalse(pairs[0][1].exists())
        for (_,path),extra in zip(pairs[1:],[[],["疑似续表 2-3"],["疑似续表 1-3"]]):
            result=load_workbook(BytesIO(path.read_bytes()))
            self.assertEqual(result.sheetnames,["第1页","第2页","第3页"]+extra)
            self.assertEqual(result["第2页"]["C4"].value,"12.5%")
        self.assertFalse(list(self.root.glob(".flowdeck-*")))

    def test_split_continuation_in_review(self):
        import notes_ui,table_ui
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        table_ui.present(ui,None,document=self.grouped_sample(units=("10 mg","25 ug","50 ug"),same=True))
        self.addCleanup(ui.preview_dir.cleanup)
        def widget(text):
            return next(w for row in ui.main.winfo_children() for w in row.winfo_children()
                        if "text" in w.keys() and text in str(w["text"]))
        def hint():
            return widget("保存时重新匹配")["text"]
        self.assertIn("1–3",hint())
        self.assertIn("单位不同",hint())
        widget("下一页").invoke()
        widget("本页不接上页").invoke()
        self.assertIn("2–3",hint())
        self.assertNotIn("单位不同",hint())
        widget("下一页").invoke()
        self.assertFalse(widget("本页不接上页").instate(["selected"]))
        widget("本页不接上页").invoke()
        self.assertIn("未匹配",hint())
        widget("本页不接上页").invoke()
        widget("上一页").invoke()
        self.assertTrue(widget("本页不接上页").instate(["selected"]))
        widget("另附疑似续表").invoke()
        self.assertTrue(widget("本页不接上页").instate(["disabled"]))
        widget("另附疑似续表").invoke()
        self.assertIn("手动断开 1 处",hint())
        widget("本页不接上页").invoke()
        self.assertIn("1–3",hint())
        widget("本页不接上页").invoke()
        target=self.root/"split.xlsx"
        with patch.object(table_ui.filedialog,"asksaveasfilename",side_effect=["",str(target)]):
            widget("另存 Excel").invoke()
            self.assertFalse(target.exists())
            widget("另存 Excel").invoke()
        result=load_workbook(BytesIO(target.read_bytes()))
        self.assertEqual(result.sheetnames,["第1页","第2页","第3页","疑似续表 2-3"])
        self.assertEqual(result["第1页"]["B4"].value,"10 mg")
        summary=result.worksheets[-1]
        self.assertEqual([summary[k].value for k in ("C4","C6")],["25 ug","50 ug"])
        self.assertEqual(summary["A4"].hyperlink.location,"'第2页'!A4")
        self.assertEqual(summary["A6"].hyperlink.location,"'第3页'!A4")
        self.assertIn("C2:D2",summary.merged_cells)

    def test_review_nearest_continuation(self):
        import notes_ui,table_ui
        source=self.grouped_sample(same=True)
        path=self.root/"many.pdf"
        with pymupdf.open(source) as sample,pymupdf.open() as pdf:
            for i in range(9):
                pdf.insert_pdf(sample,from_page=0,to_page=0)
            pdf.save(path)
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        table_ui.present(ui,None,document=path)
        self.addCleanup(ui.preview_dir.cleanup)
        def widget(text):
            return next(w for row in ui.main.winfo_children() for w in row.winfo_children()
                        if "text" in w.keys() and text in str(w["text"]))
        for page in range(2,10):
            widget("下一页").invoke()
            if page%2:widget("本页不接上页").invoke()
        hint=widget("保存时重新匹配")["text"]
        self.assertIn("7–8",hint)
        self.assertIn("本页未匹配",hint)
        widget("上一页").invoke()
        hint=widget("保存时重新匹配")["text"]
        self.assertIn("7–8",hint)
        self.assertNotIn("本页未匹配",hint)

    def grouped_sample(self,scan=False,units=None,same=False):
        source=self.root/"groups.pdf"
        with pymupdf.open() as pdf:
            for i in range(3):
                page=pdf.new_page(width=580,height=280)
                for y in (20,80,140,200,260):
                    page.draw_line((200 if y==80 else 20,y),(560,y),width=1)
                for x in (20,200,380,560):
                    page.draw_line((x,80 if x==380 else 20),(x,260),width=1)
                for x,y,text in ((40,88,"Name"),(240,58,"Response"),(230,118,"Count"),
                                 (410,118,"Rate" if i<2 or same else "Change"),(40,178,"Group"+str(i)),
                                 (230,178,units[i] if units else "10"),(410,178,"12.5%"),(40,238,"Beta"),
                                 (230,238,"0"),(410,238,"0.034")):
                    page.insert_text((x,y),text,fontsize=19)
                if scan and i==1:
                    pix=page.get_pixmap(matrix=pymupdf.Matrix(3,3))
                    pdf.delete_page(1)
                    page=pdf.new_page(width=580,height=280)
                    page.insert_image(page.rect,pixmap=pix)
            pdf.save(source)
        return source

    def nested_pdf(self, scanned):
        source=self.root/"nested.pdf"
        with pymupdf.open() as pdf:
            for i in range(3):
                page=pdf.new_page(width=820,height=340)
                for y in (20,80,140,200,260,320):
                    page.draw_line((180 if y in (80,140) else 20,y),(800,y),width=1)
                for x,y in ((20,20),(180,20),(335,140),(490,80),(645,140),(800,20)):
                    page.draw_line((x,y),(x,320),width=1)
                for x,y,text in ((40,118,"Name"),(340,58,"Response"),(250,118,"Early"),
                                 (550,118,"Late" if i!=2 else "Final"),(210,178,"Count"),
                                 (360,178,"Rate"),(520,178,"Count"),(675,178,"Rate"),
                                 (40,238,"Alpha"),(210,238,"10"),(360,238,"12.5%"),
                                 (520,238,"20"),(675,238,"25%"),(40,298,"Beta"),
                                 (210,298,"0"),(360,298,"0.034"),(520,298,"2"),(675,298,"3%")):
                    page.insert_text((x,y),text,fontsize=19)
                if scanned and i==1:
                    pix=page.get_pixmap(matrix=pymupdf.Matrix(3,3))
                    pdf.delete_page(1)
                    page=pdf.new_page(width=820,height=340)
                    page.insert_image(page.rect,pixmap=pix)
            pdf.save(source)
        return source

    def test_nested_headers(self):
        import scan_local,table_ui
        source=self.nested_pdf(False)
        state={}
        book=scan_local.extract(source,self.root/"stage.xlsx",review=state)
        def groups():
            return scan_table.reviewed_grids(book,state["grids"])
        self.assertEqual(list(scan_table.continuation_groups(groups())),[(0,2)])
        book.worksheets[1]["E4"]="0.034"
        self.assertFalse(list(scan_table.continuation_groups(groups())))
        book.worksheets[1]["E4"]="Rate"
        book.worksheets[2]["D3"]="Late"
        self.assertEqual(list(scan_table.continuation_groups(groups())),[(0,3)])
        out=self.root/"nested.xlsx"
        table_ui.save(book,out,groups())
        sheet=load_workbook(BytesIO(out.read_bytes()))["疑似续表 1-3"]
        self.assertEqual(sheet.freeze_panes,"B5")
        self.assertEqual(set(map(str,sheet.merged_cells.ranges)),{"B2:B4","C2:F2","C3:D3","E3:F3"})
        self.assertEqual([sheet[f"B{i}"].value for i in range(5,11)],["Alpha","Beta"]*3)
        self.assertEqual(sheet["A10"].hyperlink.location,"'第3页'!A6")
        self.assertEqual(sheet["D10"].value,"0.034")
        self.assertEqual(len(book.worksheets),3)

    def test_multiple_tables_at_page_edges(self):
        import scan_local,table_ui
        from dataclasses import replace
        path=self.root/"edges.pdf"
        with pymupdf.open() as pdf:
            for i,names in enumerate([("Other","Control"),("Control","Trial"),("Trial","Other")]):
                page=pdf.new_page(width=580,height=460)
                for top,name in zip([20,260],names):
                    for y in range(top,top+181,60):
                        page.draw_line((20,y),(560,y))
                    for x in (20,200,380,560):
                        page.draw_line((x,top),(x,top+180))
                    for r,row in enumerate([(name,"Count","Rate"),("Alpha","10","12.5%"),("Beta","20","0.034")]):
                        for col,value in enumerate(row):
                            page.insert_text((45+180*col,top+38+r*60),value,fontsize=19)
                if i==1:
                    pix=page.get_pixmap(matrix=pymupdf.Matrix(3,3))
                    pdf.delete_page(i)
                    page=pdf.new_page(width=580,height=460)
                    page.insert_image(page.rect,pixmap=pix)
            pdf.save(path)
        with pymupdf.open(path) as pdf:self.assertFalse(pdf[1].get_text().strip())
        state={}
        book=scan_local.extract(path,self.root/"stage.xlsx",review=state)
        def grids():return scan_table.reviewed_grids(book,state["grids"])
        def groups():return list(scan_table.continuation_groups(grids()))
        self.assertEqual([len(g) for g in grids()],[2,2,2])
        self.assertEqual(groups(),[(0,2),(1,3)])
        self.assertEqual(list(scan_table.continuation_groups(grids(),break_before={1})),[(1,3)])
        self.assertEqual(list(scan_table.continuation_groups(grids(),break_before={2})),[(0,2)])
        first,second=grids()[1]
        lower=second[1]+2
        sheet=book.worksheets[1]
        sheet.cell(lower,1).value="Control"
        self.assertEqual(groups(),[])
        sheet.cell(lower,1).value="Trial"
        sheet["A2"]="Other"
        self.assertEqual(groups(),[(1,3)])
        sheet["A2"]="Control"
        adjacent=grids()
        adjacent[1][1]=(replace(second[0],vertical=first[0].vertical),second[1])
        self.assertEqual(list(scan_table.continuation_groups(adjacent)),[])
        out=self.root/"combined.xlsx"
        table_ui.save(book,out,grids())
        result=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(len(book.worksheets),3)
        for i,name in enumerate(["Control","Trial"]):
            merged=result[f"疑似续表 {i+1}-{i+2}"]
            self.assertEqual(merged["B2"].value,name)
            self.assertEqual(merged.max_row,6)
            self.assertEqual(merged["D3"].value,"12.5%")
            self.assertEqual(merged["D6"].value,"0.034")
            self.assertIn("表2",merged["A3"].value)
            self.assertIn("表1",merged["A5"].value)
            self.assertEqual(merged["A3"].hyperlink.location,f"'第{i+1}页'!A{grids()[i][1][1]+3}")
            self.assertEqual(merged["A5"].hyperlink.location,f"'第{i+2}页'!A3")

    def deep_pdf(self,scan):
        source=self.root/"deep.pdf"
        with pymupdf.open() as pdf:
            for page_no in range(3):
                page=pdf.new_page(width=1120,height=400)
                for row in range(7):
                    y=20+60*row
                    page.draw_line((140 if 1<=row<=3 else 20,y),(1100,y),width=1)
                for col,start in enumerate([0,0,3,2,3,1,3,2,3,0]):
                    x=20+120*col
                    page.draw_line((x,20+60*start),(x,380),width=1)
                page.insert_text((35,148),"Name",fontsize=18)
                for row,values in enumerate([
                    ["Response"],["Control","Trial" if page_no<2 else "Other"],
                    ["Early","Late"]*2,["Count","Rate"]*4]):
                    for col,word in enumerate(values):
                        page.insert_text((155+960*col/len(values),58+60*row),word,fontsize=18)
                for row,values in enumerate([["Alpha"]+["20","12.5%"]*4,["Beta"]+["10","0.034"]*4]):
                    for col,word in enumerate(values):
                        page.insert_text((35+120*col,298+60*row),word,fontsize=18)
                if scan and page_no==1:
                    pix=page.get_pixmap(matrix=pymupdf.Matrix(3,3))
                    pdf.delete_page(1)
                    page=pdf.new_page(width=1120,height=400)
                    page.insert_image(page.rect,pixmap=pix)
            pdf.save(source)
        return source

    def test_four_level_continuation(self):
        import scan_local,table_ui
        for scan in (False,True):
            with self.subTest(scan=scan):
                source=self.deep_pdf(scan)
                with pymupdf.open(source) as pdf:
                    self.assertEqual(not pdf[1].get_text().strip(),scan)
                state={}
                book=scan_local.extract(source,self.root/"stage.xlsx",review=state)
                def current():return scan_table.reviewed_grids(book,state["grids"])
                self.assertEqual(list(scan_table.continuation_groups(current())),[(0,2)])
                dest=self.root/f"deep-{scan}.xlsx"
                table_ui.save(book,dest,current())
                out=load_workbook(BytesIO(dest.read_bytes()))
                sheet=out["疑似续表 1-2"]
                self.assertEqual(sheet.freeze_panes,"B6")
                self.assertEqual(len(sheet.merged_cells.ranges),8)
                self.assertIn("B2:B5",sheet.merged_cells)
                self.assertEqual(sheet["A9"].hyperlink.location,"'第2页'!A7")
                self.assertEqual(sheet["D8"].value,"12.5%")
                self.assertEqual(sheet["J9"].value,"0.034")
                self.assertEqual(sheet["J9"].data_type,"s")
                if scan:self.assertEqual(sheet["J9"].fill.patternType,"solid")
                book.worksheets[1]["B4"]="Changed"
                self.assertFalse(list(scan_table.continuation_groups(current())))
                book.worksheets[1]["B4"]="Early"
                book.worksheets[2]["F3"]="Trial"
                self.assertEqual(list(scan_table.continuation_groups(current())),[(0,3)])

    def test_deep_header_rejects_ambiguous_shapes(self):
        rows=[[(v,False) for v in row] for row in (
            ["Name","Summary","","",""],["","Early","","","Late"],
            ["","First","","Second","Third"],["","Count","Rate","Count","Count"],
            ["Group","1","2","3","4"])]
        spans=[(0,0,3,0),(0,1,0,4),(1,1,1,3),(2,1,2,2)]
        def valid(shape):
            return scan_table._signature([(scan_table.Table(rows,shape,[],[],(.2,.4,.6,.8)),0)])
        self.assertIsNotNone(valid(spans))
        self.assertIsNone(valid(spans[:-1]))
        self.assertIsNone(valid(spans[:-1]+[(2,3,2,4)]))
        self.assertIsNone(valid(spans[:-1]+[(2,1,2,3)]))
        self.assertIsNone(valid(spans+[(3,2,4,2)]))
        rows[3][2]=("0.034",True)
        self.assertIsNone(valid(spans))

    def test_nested_boundaries(self):
        spans=[(0,0,2,0),(0,1,0,4),(1,1,1,2),(1,3,1,4)]
        labels=[["Name","Response","","",""],["","Early","","Late",""],
                ["","Count","Rate","Count","Rate"],["Alpha","10","12.5%","20","25%"]]
        def signature(shape, values=labels):
            rows=[[(v,False) for v in row] for row in values]
            return scan_table._signature([(scan_table.Table(rows,shape,[],[],(.2,.4,.6,.8)),0)])
        self.assertIsNotNone(signature(spans))
        self.assertIsNone(signature(spans,labels[:3]))
        self.assertIsNone(signature(spans,labels[:2]+[labels[3]]*2))
        self.assertIsNone(signature(spans[1:]))
        self.assertIsNone(signature(spans[:2]))
        self.assertIsNone(signature(spans+[(2,1,3,1)]))
        self.assertIsNone(signature([spans[0],(0,1,0,2),(0,3,0,4),(1,2,1,3)]))

    def test_nested_scan(self):
        source=self.nested_pdf(True)
        with pymupdf.open(source) as pdf:
            self.assertFalse(pdf[1].get_text().strip())
        out=convert(source,self.root/"mixed.xlsx")
        result=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(result.sheetnames,["第1页","第2页","第3页","疑似续表 1-2"])
        sheet=result.worksheets[-1]
        self.assertEqual(sheet["A7"].hyperlink.location,"'第2页'!A5")
        self.assertEqual(sheet["D7"].value,"12.5%")
        self.assertEqual(sheet["D8"].value,"0.034")
        self.assertEqual(sheet["D8"].fill.patternType,"solid")

    def test_scanned_two_level_continuation(self):
        source=self.grouped_sample(True)
        with pymupdf.open(source) as doc:
            self.assertFalse(doc[1].get_text().strip())
        out=convert(source,self.root/"scan-groups.xlsx")
        result=load_workbook(BytesIO(out.read_bytes()))
        sheet=result["疑似续表 1-2"]
        self.assertEqual(sheet["A7"].hyperlink.location,"'第2页'!A5")
        self.assertEqual(sheet["D7"].value,"0.034")
        self.assertEqual(sheet["D7"].fill.patternType,"solid")

    def test_two_level_continuation(self):
        import scan_local,table_ui
        source=self.grouped_sample()
        out=convert(source,self.root/"groups.xlsx")
        result=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(result.sheetnames,["第1页","第2页","第3页","疑似续表 1-2"])
        sheet=result.worksheets[-1]
        self.assertEqual(sheet.freeze_panes,"B4")
        self.assertEqual(set(map(str,sheet.merged_cells.ranges)),{"B2:B3","C2:D2"})
        self.assertEqual([sheet[k].value for k in ("B2","C2","D3","B4","B6","D7")],
                         ["Name","Response","Rate","Group0","Group1","0.034"])
        self.assertEqual(sheet["A6"].hyperlink.location,"'第2页'!A4")
        self.assertIsNone(sheet["A6"].hyperlink.target)
        self.assertEqual(result.worksheets[1]["C4"].value,"12.5%")
        state={}
        book=scan_local.extract(source,self.root/"stage.xlsx",review=state)
        def current():
            return scan_table.reviewed_grids(book,state["grids"])
        book.worksheets[1]["C3"]="Other"
        self.assertEqual(list(scan_table.continuation_groups(current())),[])
        book.worksheets[1]["C3"]="Rate"
        book.worksheets[2]["C3"]="Rate"
        self.assertEqual(list(scan_table.continuation_groups(current())),[(0,3)])
        other=self.root/"reviewed.xlsx"
        table_ui.save(book,other,current())
        merged=load_workbook(BytesIO(other.read_bytes())).worksheets[-1]
        self.assertEqual(merged["A9"].hyperlink.location,"'第3页'!A5")
        self.assertEqual(merged["D9"].value,"0.034")
        self.assertEqual(len(book.worksheets),3)

    def test_grouped_year_scans(self):
        source=self.root/"annual.pdf"
        with pymupdf.open() as pdf:
            for i in range(3):
                page=pdf.new_page(width=820,height=280)
                for y in (20,80,140,200,260):
                    page.draw_line((180 if y==80 else 20,y),(800,y),width=1)
                for x in (20,180,335,490,645,800):
                    page.draw_line((x,80 if x in (335,645) else 20),(x,260),width=1)
                for x,y,text in ((40,88,"Name"),(220,58,"North"),(535,58,"South"),
                        (210,118,"2023"),(365,118,"2024"),(520,118,"2023"),
                        (675,118,"2024" if i<2 else "2022"),(40,178,"Alpha"),
                        (210,178,"12.50%"),(520,178,"0.034"),(675,178,"10"),
                        (40,238,"Beta"),(210,238,"0"),(365,238,"42"),(675,238,"1")):
                    page.insert_text((x,y),text,fontsize=19)
                if i==1:
                    pix=page.get_pixmap(matrix=pymupdf.Matrix(3,3))
                    pdf.delete_page(i)
                    page=pdf.new_page(width=820,height=280)
                    page.insert_image(page.rect,pixmap=pix)
            pdf.save(source)
        out=convert(source,self.root/"annual.xlsx")
        result=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(result.sheetnames,["第1页","第2页","第3页","疑似续表 1-2"])
        sheet=result.worksheets[-1]
        self.assertEqual(set(map(str,sheet.merged_cells.ranges)),{"B2:B3","C2:D2","E2:F2"})
        self.assertEqual(sheet["A6"].hyperlink.location,"'第2页'!A4")
        self.assertEqual([sheet[k].value for k in ("C6","D6","E6","F6")],
                         ["12.50%",None,"0.034","10"])
        self.assertEqual(result["第3页"]["E3"].value,"2022")

    def test_grouped_year_bounds(self):
        def signature(left,right):
            raw=[["地区","门诊","","住院",""],["",*left,*right],["甲","4","5","6","7"]]
            rows=[[(text,False) for text in line] for line in raw]
            spans=[(0,0,1,0),(0,1,0,2),(0,3,0,4)]
            return scan_table._signature([(scan_table.Table(rows,spans,[],[],(.2,.4,.6,.8)),0)])
        pair=("2024","2023")
        self.assertIsNotNone(signature(pair,pair))
        for invalid in (("2024","2024"),("2024","2021"),("2023",""),("12","13"),("2023","0.034")):
            self.assertIsNone(signature(pair,invalid))

    def test_two_level_ambiguous_header(self):
        def signature(leaf,spans):
            rows=[[("Name",False),("Response",False),("",False)],
                  [("",False),("Count",False),(leaf,False)],
                  [("A",False),("0",False),("1",False)]]
            return scan_table._signature([(scan_table.Table(rows,spans,[],[],(.3,.6)),0)])
        spans=[(0,0,1,0),(0,1,0,2)]
        self.assertIsNone(signature("Count",spans))
        self.assertIsNone(signature("0.5",spans))
        self.assertIsNone(signature("Rate",spans+[(1,1,2,1)]))
        self.assertIsNone(signature("Rate",spans[:1]))
        self.assertFalse(scan_table._match_header(signature("Item",spans),signature("ltem",spans)))

    def test_header_matching(self):
        key=(("Name","Item","Rate"),(.3,.6))
        match=scan_table._match_header
        self.assertTrue(match(key,key))
        self.assertTrue(match(key,(("Name","ltem","Rate"),(.3,.6))))
        self.assertFalse(match(key,(("Name","Item","Year"),(.3,.6))))
        self.assertFalse(match(key,(key[0],(.4,.6))))
        self.assertFalse(match((("A1","Item","Rate"),key[1]),(("A2","Item","Rate"),key[1])))

    def test_deskew(self):
        from PIL import Image,ImageDraw
        import table_ui
        for sample,angle in ((self.merged_sample(),1),(self.two_tables(),4.7),(self.two_tables(True),-2.5)):
            with Image.open(BytesIO(sample[1])) as im:
                tilted=im.rotate(angle,expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC)
                buf=BytesIO()
                tilted.save(buf,"PNG")
                sh=table_ui.recognize(buf.getvalue()).active
                self.assertIn("纠偏",sh["A1"].value)
                if angle==1:
                    self.assertIn("A3:B4",sh.merged_cells)
                    self.assertEqual(sh["C5"].value,"0.034")
                    self.assertEqual(sh["D4"].value,"5.0%")
                else:
                    self.assertEqual(sh["B5"].value,"0.034")
                    self.assertEqual(sh["B8"].value,"45.25")
        plain=Image.new("RGB",(500,240),"white")
        ImageDraw.Draw(plain).line((10,50,485,75),fill="black",width=3)
        self.assertIs(scan_table.deskew(plain)[0],plain)

    def test_mixed_ocr_excel(self):
        xlsx=convert(self.mixed,self.root/"output.xlsx")
        book=load_workbook(BytesIO(xlsx.read_bytes()))
        self.assertEqual(len(book.worksheets),2)
        for sheet,number in zip(book,["88.14","90.75"]):
            self.assertIn("A2:B2",sheet.merged_cells)
            self.assertEqual(sheet["A2"].value,"Summary")
            self.assertIsNone(sheet["B4"].value)
            self.assertIsNone(sheet["B4"].fill.patternType)
            self.assertEqual(sheet["B3"].value,"34.25")
            self.assertEqual(sheet["C3"].value,"12.5%")
            self.assertEqual(sheet["C4"].value,number)
            self.assertEqual(sheet["B5"].value,"0.034")
        self.assertEqual(book.worksheets[1]["B5"].fill.patternType,"solid")
        self.assertIsNone(book.worksheets[0]["B5"].fill.patternType)

    def test_capture_review_and_save(self):
        import table_ui,notes_ui
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        dest=self.root/"另存.xlsx"
        before=set(self.root.iterdir())
        with patch.object(table_ui.filedialog,"asksaveasfilename",side_effect=["",str(dest)]):
            ui.start("scan_table",self.raster.read_bytes())
            ui.root.update_idletasks()
            self.assertEqual(set(self.root.iterdir()),before)
            ui.buttons[0].invoke()
            self.assertFalse(dest.exists())
            ui.buttons[0].invoke()
        raw=dest.read_bytes()
        book=load_workbook(BytesIO(raw))
        sh=book.active
        self.assertIn("A2:B2",sh.merged_cells)
        self.assertIsNone(sh["B4"].value)
        self.assertEqual(sh["B3"].value,"34.25")
        self.assertEqual(sh["C3"].value,"12.5%")
        self.assertEqual(sh["B5"].value,"0.034")
        self.assertEqual(sh["B5"].fill.patternType,"solid")
        with self.assertRaises(FileExistsError):
            table_ui.save(book,dest)
        self.assertEqual(raw,dest.read_bytes())

    def test_sparse_block_alignment(self):
        from scan_local import cells
        def row(i,*items):
            return [Word(x,i*40,width,18,value,99) for x,width,value in items]
        def full(i):
            return row(i,(10,55,"A001"),(160,70,"12.50"),(320,90,"100.00%"))
        words=(row(0,(320,80,"Title"))+full(1)+row(2,(320,48,".5%"))+
               row(3,(160,65,"−0.75"))+row(4,(375,35,"4%"))+
               full(5)+row(6,(160,80,"Footnote")))
        boxes={}
        rows=cells(words,True,boxes=boxes,offset=3)
        self.assertEqual([[v for v,_ in r] for r in rows],
                         [["Title"],["A001","12.50","100.00%"],["","",".5%"],
                          ["","−0.75"],["","","4%"],["A001","12.50","100.00%"],["Footnote"]])
        self.assertEqual(boxes[7,2],(375,160,410,178))
        self.assertNotIn((7,0),boxes)
        self.assertTrue(rows[3][1][1])
        self.assertEqual(cells(words,True,reading=True)[2],[(".5%",True)])

    def test_sparse_block_boundaries(self):
        from scan_local import cells
        def row(y,x=300):
            return [Word(10,y,30,18,"ID",99),Word(x,y,50,18,"Rate",99)]
        def single(y,text):
            return [Word(300,y,40,18,text,99)]
        for words in (row(0)+single(40,"2024")+single(80,"2025")+row(120,500),
                      row(0)+single(40,"2024")+single(80,"2025")+row(900),
                      row(0)+single(40,"Section")+single(80,"Notes")+row(120)):
            self.assertEqual([len(r) for r in cells(words,True)[1:3]],[1,1])
        warnings={}
        ambiguous=row(0)+[Word(10,40,340,18,"00123",99)]+row(80)
        self.assertEqual(cells(ambiguous,False,warnings=warnings)[1],[("00123",True)])
        self.assertIn("列位置",warnings[1,0])
        self.assertEqual(cells(row(0)+single(40,"N/A")+row(80),False)[1],
                         [("",False),("N/A",False)])

    def test_borderless_sparse_numeric_and_capture(self):
        import scan_local,table_ui
        from PIL import Image,ImageDraw
        from unittest.mock import patch
        image=Image.new("RGB",(500,260),"white")
        words=[]
        for r,line in enumerate([["Code","Value","Rate"],["00123","-12.50","0.05%"],
                                 ["","","5%"],["00456","< 0.01","12.50%"]]):
            for c,text in enumerate(line):
                if text:words.append(Word(15+c*160,15+r*60,65,20,text,98))
        pen=ImageDraw.Draw(image)
        pen.rectangle((335,152,337,154),fill="black")
        pen.rectangle((345,135,354,154),fill="black")
        data={}
        with patch.object(scan_local,"orient",return_value=(image,words)):
            book=scan_local.extract(None,self.root/"draft.xlsx",capture=image,review=data)
        sheet=book.active
        self.assertIsNone(sheet["A4"].value)
        self.assertIsNone(sheet["B4"].value)
        self.assertEqual(sheet["C4"].value,"5%")
        self.assertEqual(data["boxes"][2,2],(335,135,400,155))
        self.assertNotIn((2,0),data["boxes"])
        self.assertEqual(data["image"].size,image.size)
        path=self.root/"out.xlsx"
        table_ui.save(book,path)
        saved=load_workbook(BytesIO(path.read_bytes())).active
        self.assertEqual(saved["A3"].value,"00123")
        self.assertIn("小数点",saved["C4"].comment.text)
        self.assertIn("等号",saved["B5"].comment.text)
        self.assertIsNone(saved["B3"].comment)
        self.assertEqual(scan_local.cells(words,True,reading=True)[2][0][0],"5%")
        import notes_ui,tkinter as tk
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        seen=[]
        actual=table_ui.Review
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        buf=BytesIO()
        image.save(buf,"PNG")
        with patch.object(scan_local,"orient",return_value=(image,words)),patch.object(table_ui,"Review",side_effect=track):
            ui.start("scan_table",buf.getvalue())
        editor=seen[0]
        self.assertEqual(editor.active,"C4")
        self.assertEqual(editor.crop.size,(65,20))
        editor.select("A3")
        next(b for b in ui.buttons if b.cget("text")=="截图原图…").invoke()
        dlg=next(w for w in ui.root.winfo_children() if isinstance(w,tk.Toplevel))
        dlg.withdraw()
        canvas=next(w for row in dlg.winfo_children() for w in row.winfo_children() if isinstance(w,tk.Canvas))
        x,y,r,b=canvas.coords("C4")
        canvas.select_at((x+r)/2,(y+b)/2)
        self.assertEqual(editor.active,"C4")
        self.assertIn("小数点",editor.status.get())

    def wide_pdf(self):
        pdf=self.root/"长宽表.pdf"
        with pymupdf.open() as doc:
            page=doc.new_page(width=1595,height=1472)
            lines=page.new_shape()
            for x in range(10,1586,35):
                lines.draw_line((x,10),(x,1462))
            for y in range(10,1463,12):
                lines.draw_line((10,y),(1585,y))
            lines.finish(width=1)
            lines.commit()
            for row in range(121):
                for col,value in [(0,f"A{row}"),(22,"12.5%"),(44,f"{row}.23")]:
                    page.insert_text((12+35*col,19+12*row),value,fontsize=7)
            doc.save(pdf)
        return pdf

    def test_strip_boundaries(self):
        import scan_local
        from PIL import Image,ImageDraw
        from unittest.mock import patch
        im=Image.new("L",(2000,1500),255)
        grid=scan_table.Grid([10,60,110],[0,700,1200,1499],[],set())
        pen=ImageDraw.Draw(im)
        pen.line((1800,1190,1800,1210),fill=0)
        with patch.object(scan_local,"_ocr",return_value=[Word(10,20,40,16,"X",88)]) as read:
            words=scan_local._small_table_ocr(im,grid)
            self.assertEqual([w.y for w in words],[10,710])
            self.assertEqual([args.args[0].size for args in read.call_args_list],[(4000,1400),(4000,1600)])
            pen.line((1800,690,1800,710),fill=0)
            self.assertIsNone(scan_local._small_table_ocr(im,grid))
            self.assertEqual(read.call_count,2)

    def test_column_outliers(self):
        rows=[[(f"A{i}",False),("1.23",False)] for i in range(12)]
        rows.extend([[("Al4",False),("12,34",False)],[("Title",False),("Other",False)]])
        warnings={}
        scan_table._column_warnings(rows,warnings)
        self.assertEqual(set(warnings),{(12,0),(12,1)})
        self.assertEqual(rows[12],[("Al4",True),("12,34",True)])
        self.assertEqual(rows[-1],[("Title",False),("Other",False)])

    def test_wide_image_pdf(self):
        import scan_local,table_ui
        path=self.root/"raster-wide.pdf"
        with pymupdf.open(self.wide_pdf()) as src,pymupdf.open() as doc:
            page=doc.new_page(width=1595,height=1472)
            page.insert_image(page.rect,stream=src[0].get_pixmap(matrix=pymupdf.Matrix(2,2)).tobytes())
            self.assertFalse(page.get_text())
            doc.save(path)
        context={}
        out=self.root/"raster-wide.xlsx"
        book=scan_local.extract(path,out,review=context)
        sh=book.active
        self.assertEqual((sh.max_row,sh.max_column),(122,45))
        self.assertEqual(len(context["grids"][0]),1)
        self.assertIn((120,44),context["pages"][0]["boxes"])
        self.assertFalse(any(c.value for c in sh._cells.values() if c.column not in (1,23,45)))
        table_ui.save(book,out)
        saved=load_workbook(BytesIO(out.read_bytes())).active
        exact=0
        for i in range(121):
            for col,expected in [(1,f"A{i}"),(23,"12.5%"),(45,f"{i}.23")]:
                cell=saved.cell(i+2,col)
                if cell.value==expected:exact+=1
                else:self.assertTrue(cell.fill.patternType,(cell.coordinate,cell.value))
        self.assertGreaterEqual(exact,340)

    def test_wide_ruled_pdf(self):
        import scan_local,table_ui
        pdf=self.wide_pdf()
        context={}
        out=self.root/"长宽表.xlsx"
        book=scan_local.extract(pdf,out,review=context)
        self.assertEqual(len(context["grids"][0]),1)
        sh=book.active
        self.assertEqual((sh.max_row,sh.max_column),(122,45))
        self.assertEqual(sh["AS122"].value,"120.23")
        self.assertEqual(sh["W102"].value,"12.5%")
        self.assertIn((120,44),context["pages"][0]["boxes"])
        sh["AS122"]="120.24"
        table_ui.save(book,out)
        saved=load_workbook(BytesIO(out.read_bytes())).active
        self.assertEqual(saved["AS122"].value,"120.24")
        self.assertEqual(saved["A122"].value,"A120")

    def test_scroll_review(self):
        import notes_ui,table_ui,scan_local
        from PIL import Image
        from unittest.mock import patch
        im=Image.new("RGB",(520,1250),"white")
        words=[Word(0,0,10,10,"A",99)]
        def layout(*args,boxes,warnings,**kwargs):
            boxes.update({(0,0):(0,0,10,10),(120,44):(440,1200,450,1210)})
            warnings[120,44]="核对小数点"
            return [[("A",True)]]+[[] for _ in range(119)]+[[("",False)]*44+[("023",True)]],[],[]
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        actual=table_ui.Review
        seen=[]
        def track(*args):
            editor=actual(*args)
            editor.sheet.merge_cells("AL99:AR112")
            seen.append(editor)
            return editor
        with patch.object(scan_local,"_layout",layout),patch.object(scan_local,"_pages",return_value=[(im,words)]),patch.object(table_ui,"Review",side_effect=track):
            table_ui.present(ui,None,document=self.vector)
        self.addCleanup(ui.preview_dir.cleanup)
        review=seen[0]
        c=review.canvas
        ui.root.update_idletasks()
        self.assertEqual(review.active,"AS122")
        self.assertEqual(review.crop.size,(10,10))
        self.assertEqual(review.pending,["AS122","A2"])
        self.assertIn("AS122",review.visible)
        review.editor.replace("1.0","end","0.23")
        c.xview_moveto(41/45)
        c.yview_moveto(104/122)
        ui.root.update_idletasks()
        self.assertIn("AL99",review.visible)
        self.assertNotIn("AS122",review.visible)
        self.assertLess(len(c.find_all()),200)
        review.advance()
        self.assertEqual(review.active,"A2")
        self.check_page_map(ui,review,"AS122")
        review.confirm()
        self.assertEqual(review.active,"AS122")
        self.assertEqual(review.editor.get("1.0","end-1c"),"0.23")
        review.restore()
        self.assertEqual(review.editor.get("1.0","end-1c"),"023")
        review.editor.replace("1.0","end","0.23")
        review.confirm()
        self.assertFalse(review.pending)
        dest=self.root/"长表.xlsx"
        with patch.object(table_ui.filedialog,"asksaveasfilename",return_value=str(dest)):
            ui.buttons[0].invoke()
        sheet=load_workbook(BytesIO(dest.read_bytes())).active
        self.assertEqual(sheet["AS122"].value,"0.23")
        self.assertIsNone(sheet["AS122"].comment)
        self.assertIn("AL99:AR112",sheet.merged_cells)
        capture={}
        with patch.object(scan_local,"_layout",layout),patch.object(scan_local,"orient",return_value=(im,words)):
            scan_local.extract(None,dest,capture=im,review=capture)
        self.assertIn((120,44),capture["boxes"])

    def test_decimal_ink_and_percent(self):
        from PIL import Image,ImageDraw,ImageFont,ImageOps
        import os
        if os.name!="nt":self.skipTest("Windows Arial fixture")
        for size in (18,24,32,48,64):
            for printed,recognized in (("12.5","125"),("12.5%","125%"),("125","125"),
                                       ("12.5","12.5"),("125%","125%")):
                im=Image.new("L",(280,110),255)
                ImageDraw.Draw(im).text((12,12),printed,font=ImageFont.truetype("arial.ttf",size),fill=0)
                x,y,r,b=ImageOps.invert(im).getbbox()
                part=[Word(x,y,r-x,b-y,recognized,99)]
                reason=scan_table.numeric_warning(im,part,recognized)
                self.assertEqual("小数点" in reason,printed!=recognized,(size,printed,recognized))

    def test_missing_marks_across_pages(self):
        from PIL import Image,ImageDraw
        from openpyxl import Workbook
        book=Workbook()
        sections=[]
        for page in (0,1):
            im=Image.new("L",(240,160),255)
            pen=ImageDraw.Draw(im)
            grid=scan_table.Grid([0,100,240],[0,40,80,120,160],[],set())
            words=[Word(10,10,45,20,"Name",99),Word(120,10,45,20,"Dose",99)]
            for row in range(1,4):
                y=row*40+10
                for x in (130,142,158):
                    pen.rectangle((x,y,x+7,y+19),fill=0)
                words.extend([Word(10,y,45,20,"Group"+str(row+3*page),99),
                              Word(130,y,36,20,"125",99),Word(177,y,30,20,"mg",99)])
            pen.rectangle((117,59,125,61),fill=0)
            pen.rectangle((152,107,154,109),fill=0)
            table=scan_table.assemble(grid,words,True,im)
            self.assertIn("负号",table.warnings[1,1])
            self.assertIn("小数点",table.warnings[2,1])
            self.assertNotIn((3,1),table.warnings)
            self.assertEqual(table.rows[2][1],("125 mg",True))
            self.assertFalse(scan_table.numeric_warning(im,words[3:5],"125 mg",left_edge=127))
            self.assertFalse(scan_table.assemble(grid,words,False,im).warnings)
            sections.append([(table,0)])
            sheet=book.create_sheet() if page else book.active
            for r,row in enumerate(table.rows,2):
                for c,(text,_) in enumerate(row,1):sheet.cell(r,c,text)
            scan_table.to_xlsx(sheet,table,2)
        scan_table.continuation_sheets(book,sections)
        out=self.root/"symbols.xlsx"
        book.save(out)
        saved=load_workbook(BytesIO(out.read_bytes()))
        self.assertEqual(len(saved.worksheets),3)
        for addr,mark in (("C3","负号"),("C4","小数点"),("C6","负号"),("C7","小数点")):
            cell=saved.worksheets[-1][addr]
            self.assertEqual(cell.value,"125 mg")
            self.assertIn(mark,cell.comment.text)
            self.assertEqual(cell.fill.patternType,"solid")

    def test_symbol_priority_and_restore(self):
        import notes_ui,table_ui
        from unittest.mock import patch
        from PIL import Image,ImageDraw
        im=Image.new("L",(40,24),255)
        pen=ImageDraw.Draw(im)
        pen.rectangle((10,0,18,19),fill=0)
        part=[Word(0,0,20,20,"5%",99)]
        self.assertFalse(scan_table.numeric_warning(im,part,"5%"))
        pen.rectangle((0,17,2,19),fill=0)
        self.assertIn("小数点",scan_table.numeric_warning(im,part,"5%"))
        pen.rectangle((0,0,8,19),fill=255)
        pen.rectangle((0,9,7,11),fill=0)
        self.assertIn("负号",scan_table.numeric_warning(im,part,"5%"))
        self.assertIn("等号",scan_table.numeric_warning(im,part,"< 5%"))
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        seen=[]
        register=table_ui.Review.register
        def track(editor,*args):
            if not seen:seen.append(editor)
            return register(editor,*args)
        with patch.object(table_ui.Review,"register",track),patch.object(scan_table,"numeric_warning",
                side_effect=lambda gray,part,text,**kw:"请核对小数点" if text=="0.034" else ""):
            ui.start("scan_table",self.raster.read_bytes())
        review=seen[0]
        self.assertEqual(review.active,"B5")
        self.assertIn("小数点",review.status.get())
        review.confirm()
        self.assertIsNone(review.sheet["B5"].comment)
        self.assertNotIn("B5",review.pending)
        review.select("B5")
        review.restore()
        self.assertEqual(review.pending[0],"B5")
        path=self.root/"标记.xlsx"
        table_ui.save(review.sheet.parent,path)
        cell=load_workbook(BytesIO(path.read_bytes())).active["B5"]
        self.assertIn("小数点",cell.comment.text)
        self.assertEqual(cell.value,"0.034")
        self.assertTrue(cell.fill.fgColor.rgb.endswith("FFD6CB"))

    def test_edit_from_crop_and_export(self):
        import notes_ui,table_ui
        from unittest.mock import patch
        from types import SimpleNamespace
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        actual=table_ui.Review
        seen=[]
        def track(*args):
            seen.append(actual(*args))
            return seen[-1]
        with patch.object(table_ui,"Review",side_effect=track):
            ui.start("scan_table",self.raster.read_bytes())
        ui.root.update_idletasks()
        review=seen[0]
        self.assertIsNotNone(review.photo)
        self.assertIn("B3",review.pending)
        self.assertNotIn("B2",review.cells)
        def edit(value):
            review.editor.delete("1.0","end")
            review.editor.insert("1.0",value)
        review.select("A2")
        review.clicked(SimpleNamespace(x=185,y=48))
        self.assertEqual(review.active,"A2")
        self.assertEqual(review.editor.get("1.0","end-1c"),"Summary")
        edit("合并标题")
        review.confirm_btn.invoke()
        self.assertIn(review.active,review.pending)
        review.select("B3")
        edit("35.25")
        review.confirm_btn.invoke()
        self.assertNotIn("B3",review.pending)
        self.assertNotEqual(review.active,"B3")
        review.select("B3")
        review.reset_btn.invoke()
        self.assertIn("B3",review.pending)
        self.assertEqual(review.editor.get("1.0","end-1c"),"34.25")
        edit("0034.250")
        review.confirm()
        review.select("B4")
        edit("=1+2")
        review.select("B5")
        self.assertIn("B4",review.pending)
        edit("X"*32768)
        with patch.object(table_ui.filedialog,"asksaveasfilename") as ask:
            ui.buttons[0].invoke()
            ask.assert_not_called()
        self.assertEqual(review.sheet["B5"].value,"0.034")
        edit("0.035")
        dest=self.root/"核对稿.xlsx"
        with patch.object(table_ui.filedialog,"asksaveasfilename",return_value=str(dest)):
            ui.buttons[0].invoke()
        sheet=load_workbook(BytesIO(dest.read_bytes())).active
        self.assertIn("A2:B2",sheet.merged_cells)
        self.assertEqual(sheet["A2"].value,"合并标题")
        self.assertEqual(sheet["B3"].value,"0034.250")
        self.assertIsNone(sheet["B3"].fill.patternType)
        self.assertEqual(sheet["B4"].data_type,"s")
        self.assertEqual(sheet["B4"].value,"=1+2")
        self.assertEqual(sheet["B5"].value,"0.035")
        self.assertEqual(sheet["B5"].fill.patternType,"solid")

    def test_capture_blank(self):
        import table_ui
        from PIL import Image
        buf=BytesIO()
        Image.new("RGB",(230,90),"white").save(buf,"PNG")
        with self.assertRaises(table_ui.sy.Error):
            table_ui.recognize(buf.getvalue())

    def test_docx_tables(self):
        for i,src in enumerate((self.vector,self.raster)):
            doc=Document(convert(src,self.root/f"doc{i}.docx"))
            self.assertEqual(len(doc.tables),1)
            t=doc.tables[0]
            self.assertEqual(len(t.rows),4)
            self.assertEqual(len(t.columns),3)
            self.assertEqual(t.cell(0,1).text,"Summary")
            self.assertEqual(t.cell(2,1).text,"")
            self.assertEqual(t.cell(3,1).text,"0.034")
            self.assertEqual("FFE7A3" in t.cell(3,1)._tc.xml,bool(i))

    def test_empty_uncertain(self):
        from PIL import Image
        with Image.open(self.raster) as im:
            grid=scan_table.detect(im)
            self.assertIsNotNone(grid)
            table=scan_table.assemble(grid,[],True,im)
            self.assertEqual(table.rows[2][1],("",False))
            self.assertEqual(table.rows[2][2],("",True))

    def test_decimal_join(self):
        words=[Word(i*20,0,20,20,text,95) for i,text in enumerate(["12",".","50","%"])]
        self.assertEqual(scan_table._text(words),"12.50%")


if __name__=="__main__":
    unittest.main()
