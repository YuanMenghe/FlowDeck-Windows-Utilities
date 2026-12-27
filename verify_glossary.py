"""Reopen genuine Office packages after translation using the bundled offline model."""
import os
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import zipfile
from docx import Document
from pptx import Presentation
from pptx.util import Inches
from openpyxl import Workbook,load_workbook

ROOT=Path(__file__).resolve().parent
PARTS=("Pro","gression","-free ","sur","vival")
URL="https://example.invalid/fixture"

def create(root):
    doc=Document()
    para=doc.add_paragraph()
    for i,s in enumerate(PARTS):
        para.add_run(s).bold=bool(i%2)
    para.add_run(" 12.5%")
    doc.add_paragraph("The result was 12.5%.")
    doc.save(root/"sample.docx")
    deck=Presentation()
    slide=deck.slides.add_slide(deck.slide_layouts[6])
    p=slide.shapes.add_textbox(Inches(1),Inches(1),Inches(8),Inches(2)).text_frame.paragraphs[0]
    for i,s in enumerate(PARTS):
        r=p.add_run()
        r.text=s
        r.font.bold=bool(i%2)
    r=p.add_run()
    r.text=" 12.5%"
    r.hyperlink.address=URL
    deck.save(root/"sample.pptx")
    book=Workbook()
    sheet=book.active
    sheet["A1"]="".join(PARTS)
    sheet["B1"]=0.125
    sheet["B1"].number_format="0.0%"
    sheet["C1"]="=B1*2"
    book.save(root/"sample.xlsx")

def check(root):
    document=Document(root/"result.docx")
    assert "12.5%" in document.paragraphs[1].text and "The result" not in document.paragraphs[1].text
    para=document.paragraphs[0]
    assert para.text=="PFS 12.5%",para.text
    assert [r.bold for r in para.runs[:5]]==[False,True,False,True,False]
    p=Presentation(root/"result.pptx").slides[0].shapes[0].text_frame.paragraphs[0]
    assert p.text=="PFS 12.5%",p.text
    assert p.runs[-1].hyperlink.address==URL
    book=load_workbook(BytesIO((root/"result.xlsx").read_bytes()))
    s=book.active
    assert (s["A1"].value,s["B1"].value,s["B1"].number_format,s["C1"].value)==("PFS",0.125,"0.0%","=B1*2")
    book.close()

def check_office(root):
    import pymupdf

    def word(app):
        doc=app.Documents.Open(str(root/"result.docx"),ReadOnly=True,Visible=False,
                               AddToRecentFiles=False,ConfirmConversions=False)
        try:
            doc.Repaginate()
            assert doc.ComputeStatistics(2)==1
            text=doc.Paragraphs(1).Range.Text.strip()
            assert text=="PFS 12.5%",repr(text)
            assert doc.Paragraphs(2).Range.Text.count("12.5%")==1
            doc.ExportAsFixedFormat(str(root/"word.pdf"),17,False)
        finally:doc.Close(0)

    def slides(app):
        deck=app.Presentations.Open(str(root/"result.pptx"),-1,0,0)
        try:
            shape=deck.Slides(1).Shapes(1)
            frame=shape.TextFrame2
            text=frame.TextRange
            assert text.Text.strip()=="PFS 12.5%",repr(text.Text)
            width=shape.Width-frame.MarginLeft-frame.MarginRight
            height=shape.Height-frame.MarginTop-frame.MarginBottom
            assert text.BoundWidth<=width+1 and text.BoundHeight<=height+1
            assert deck.Slides(1).Hyperlinks(1).Address==URL
            print("PowerPoint text and usable box (pt)",text.BoundWidth,text.BoundHeight,width,height)
            deck.SaveCopyAs(str(root/"slides.pdf"),32)
        finally:deck.Close()

    def excel(app):
        book=app.Workbooks.Open(str(root/"result.xlsx"),UpdateLinks=0,ReadOnly=True,AddToMru=False)
        try:
            sheet=book.Worksheets(1)
            sheet.Calculate()
            assert sheet.Range("A1").Text=="PFS"
            assert sheet.Range("B1").Text.replace(",",".")=="12.5%"
            assert sheet.Range("C1").Formula=="=B1*2" and sheet.Range("C1").Value2==0.25
            print("Excel displayed percent and calculated value",sheet.Range("B1").Text,sheet.Range("C1").Text)
        finally:book.Close(False)

    run_office(word,excel,slides)
    check_pdf(root)

def run_office(word,excel,slides):
    import gc
    import win32process,win32api,win32event
    from win32com.client import DispatchEx
    from verify_slide_selection import frames,new_frame
    for name,collection,run in (("Word","Documents",word),("Excel","Workbooks",excel),
                                ("PowerPoint","Presentations",slides)):
        if name=="PowerPoint" and frames():raise RuntimeError("PowerPoint already running")
        before=set(win32process.EnumProcesses())
        app=DispatchEx(name+".Application")
        if app.Visible or getattr(app,collection).Count:raise RuntimeError("Not isolated")
        handle=None
        if name!="Word":
            hwnd=new_frame(frames) if name=="PowerPoint" else app.Hwnd
            pid=win32process.GetWindowThreadProcessId(hwnd)[1]
            if not pid or pid in before:raise RuntimeError("Unexpected existing Office process")
            handle=win32api.OpenProcess(0x100000,False,pid)
        try:
            run(app)
        finally:
            if not app.Visible and not getattr(app,collection).Count:
                if name=="Word":app.Quit(0)
                else:app.Quit()
            del app
            gc.collect()
            if handle:
                try:assert win32event.WaitForSingleObject(handle,30000)==0
                finally:handle.Close()
        print("PASS",name,flush=True)

def check_pdf(root):
    import pymupdf
    for stem in ("word","slides"):
        with pymupdf.open(root/(stem+".pdf")) as pdf:
            assert len(pdf)==1
            page=pdf[0]
            text="".join(page.get_text().split())
            assert "PFS12.5%" in text and "FD_KEEP" not in text,text
            spans=[span for block in page.get_text("dict")["blocks"]
                   for line in block.get("lines",[]) for span in line["spans"]]
            assert all(page.rect.contains(pymupdf.Rect(s["bbox"])) for s in spans)
            print(stem,"one page, fonts",sorted({s["font"] for s in spans}),flush=True)

def main(office=False):
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with zipfile.ZipFile(ROOT.parent/"FlowDeck-Offline.zip") as z:z.extractall(root)
        for module in ("src/translate_ui.py","src/doc_translate.py"):
            assert (root/module).read_bytes()==(ROOT/module).read_bytes()
        create(root)
        originals={p:p.read_bytes() for p in root.glob("sample.*")}
        env=dict(os.environ,LOCALAPPDATA=str(root/"profile"),APPDATA=str(root/"profile"),
                 PATH=os.environ["SystemRoot"]+"\\System32")
        subprocess.run([root/"runtime/python.exe","-B","-X","utf8","-c","""
import threading,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/"src"))
import translate_ui as ui
ui._exchange=lambda *args:None
for ext in ("docx","pptx","xlsx"):
    result=ui._process(Path("sample."+ext),Path("result."+ext),"local",
        ui.local_translate.model_id("zh"),"zh",threading.Event(),
        terms=ui._terms("Progression-free survival => PFS"))
    assert result["matched_terms"]==1 and result["sent"]==0
"""],cwd=root,env=env,timeout=120,check=True)
        check(root)
        if office:
            results={p:p.read_bytes() for p in root.glob("result.*")}
            check_office(root)
            assert all(p.read_bytes()==data for p,data in results.items())
        assert all(p.read_bytes()==data for p,data in originals.items())
        print("PASS DOCX runs, PPTX hyperlink, XLSX formula and percent, unchanged originals")

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--office",action="store_true",help="Also run installed Windows Office on generated samples")
    main(parser.parse_args().office)
