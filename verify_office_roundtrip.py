"""Real offline inference in both directions, using only generated Office files."""
from pathlib import Path
from zipfile import ZipFile
from io import BytesIO
import hashlib
import json
import os
import re
import subprocess
import tempfile

from docx import Document
from docx.shared import Inches
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as ExcelImage
from pptx import Presentation
from pptx.util import Inches as SlideInches, Pt
from pptx.enum.text import MSO_AUTO_SIZE
from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parent
LINK="https://example.invalid/flowdeck"
TEXT={
    "en":["研究报告","试验结果","样本浓度为 12.5 mg/L。","结果汇总","项目名称"],
    "zh":["Study report","Study results","The sample concentration was 12.5 mg/L.","Summary of results","Project name"],
}

def create(root,target):
    title,subtitle,sentence,footer,label=TEXT[target]
    pic=root/"sample.png"
    image=Image.new("RGB",(180,64),"white")
    draw=ImageDraw.Draw(image)
    draw.rectangle((7,7,42,56),fill="teal")
    draw.rectangle((52,29,87,56),fill="orange")
    image.save(pic)
    doc=Document()
    section=doc.sections[0]
    section.header.paragraphs[0].text=title
    section.footer.paragraphs[0].text=footer
    doc.add_heading(subtitle,level=1)
    doc.add_paragraph(sentence)
    table=doc.add_table(rows=1,cols=2)
    table.cell(0,0).text=label
    table.cell(0,1).text="12.50%"
    doc.add_picture(str(pic),width=Inches(2))
    doc.save(root/f"{target}.docx")
    deck=Presentation()
    slide=deck.slides.add_slide(deck.slide_layouts[6])
    shape=slide.shapes.add_textbox(*map(SlideInches,(1,1,3.8,.55) if target=="en" else (1,1,8,2)))
    shape.text_frame.auto_size=MSO_AUTO_SIZE.NONE
    shape.text_frame.word_wrap=False
    run=shape.text_frame.paragraphs[0].add_run()
    run.text=sentence
    run.font.size=Pt(18)
    run.hyperlink.address=LINK
    slide.shapes.add_picture(str(pic),*map(SlideInches,(2,4,3)))
    deck.save(root/f"{target}.pptx")
    book=Workbook()
    sheet=book.active
    sheet.merge_cells("A1:C1")
    sheet["A1"]=title
    sheet["A2"]=sentence
    sheet["B2"]=0.125
    sheet["B2"].number_format="0.00%"
    sheet["C2"]="=B2*2"
    sheet.column_dimensions["A"].width=65
    sheet.add_image(ExcelImage(str(pic)),"A4")
    if target=="en":
        narrow=book.create_sheet("Narrow")
        narrow.column_dimensions["A"].width=22
        narrow["A1"]=sentence
        narrow["B1"]=1
    book.save(root/f"{target}.xlsx")
    book.close()

def check(root,target):
    outputs={ext:root/f"{target}-out.{ext}" for ext in ("docx","pptx","xlsx")}
    for ext,out in outputs.items():
        with ZipFile(root/f"{target}.{ext}") as src,ZipFile(out) as dst:
            files={f for f in src.namelist() if "/media/" in f}
            assert len(files)==1 and files=={f for f in dst.namelist() if "/media/" in f}
            assert all(src.read(f)==dst.read(f) for f in files)
            assert dst.testzip() is None
    doc=Document(outputs["docx"])
    section=doc.sections[0]
    paragraphs=[section.header.paragraphs[0].text,doc.paragraphs[0].text,doc.paragraphs[1].text,
                section.footer.paragraphs[0].text,doc.tables[0].cell(0,0).text]
    assert doc.tables[0].cell(0,1).text=="12.50%"
    assert doc.inline_shapes[0].width==Inches(2)
    assert doc.paragraphs[0].style.name=="Heading 1"
    shapes=Presentation(outputs["pptx"]).slides[0].shapes
    orig=Presentation(root/f"{target}.pptx").slides[0].shapes
    def geometry(items):
        return [(s.left,s.top,s.width,s.height) for s in items]
    assert geometry(shapes)==geometry(orig)
    assert shapes[0].text_frame.paragraphs[0].runs[0].hyperlink.address==LINK
    if target=="en":
        size=shapes[0].text_frame.paragraphs[0].runs[0].font.size.pt
        assert 10<=size<18,size
    book=load_workbook(BytesIO(outputs["xlsx"].read_bytes()))
    sheet=book.active
    assert str(sheet.merged_cells)=="A1:C1" and sheet.column_dimensions["A"].width==65
    assert (sheet["B2"].value,sheet["B2"].number_format,sheet["C2"].value)==(0.125,"0.00%","=B2*2")
    assert sheet["A1"].value==paragraphs[0]
    assert sheet["A2"].value==shapes[0].text==paragraphs[2]
    if target=="en":
        assert book["Narrow"]["A1"].value==paragraphs[2]
        assert book["Narrow"].column_dimensions["A"].width==22
        assert book["Narrow"]["A1"].alignment.wrap_text and not book["Narrow"]["B1"].alignment.wrap_text
        assert book["Narrow"]["B1"].value==1
    book.close()
    for source,value in zip(TEXT[target],paragraphs):
        assert source!=value and "FD_KEEP" not in value,(source,value)
        assert re.search("[a-zA-Z]" if target=="en" else "[一-鿿]",value.replace("mg/L","")),value
    assert paragraphs[2].count("12.5")==paragraphs[2].count("mg/L")==1,paragraphs
    return paragraphs

WORKER="""
from pathlib import Path
import sys, threading
sys.path.insert(0,str(Path.cwd()/'src'))
import translate_ui as ui
for module in (ui,ui.local_translate):
    assert Path(module.__file__).resolve().parent==Path.cwd()/'src'
def deny(*args,**kwargs):raise AssertionError('unexpected external translation')
ui.harness.translate=deny
ui._exchange=lambda *args:None
for target in ('zh','en'):
    for ext in ('docx','pptx','xlsx'):
        print(target,ext,flush=True)
        result=ui._process(Path(target+'.'+ext),Path(target+'-out.'+ext),'local',
            ui.local_translate.model_id(target),target,threading.Event())
        assert result['hits']==result['sent']==0
        if target=='en' and ext in ('xlsx','pptx'):
            warnings=result.get('warnings',[])
            print(warnings,flush=True)
            if ext=='xlsx':assert any('A1 已自动换行' in w for w in warnings)
            else:assert any('缩小字号' in w for w in warnings)
ui._save_terms(Path("fixture.txt"),ui._load_terms(Path("fixture.tsv")))
review_terms=ui._load_terms(Path("fixture.txt"))
assert review_terms==("研究报告 => Study report",)
for ext in ('docx','xlsx'):
    result=ui._process(Path('en.'+ext),Path('en-reviewed.'+ext),'local',
        ui.local_translate.model_id('en'),'en',threading.Event(),
        terms=review_terms)
    assert result['matched_terms']==1 and result['sent']==0
result=ui._process(Path('pairs.xlsx'),Path('comparison.xlsx'),'local',
    ui.local_translate.model_id('en'),'en',threading.Event(),bilingual=True,
    terms=ui._terms('宽词 => '+'W'*30))
assert result['matched_terms']==1 and result['sent']==0
"""

def main(office=False,personal=False):
    if not __debug__:
        raise SystemExit("Assertions required")
    edition="Personal" if personal else "Offline"
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with (ROOT.parent/f"FlowDeck-{edition}.zip").open("rb") as f:
            digest=hashlib.file_digest(f,"sha256").hexdigest()
            f.seek(0)
            with ZipFile(f) as z:z.extractall(root)
        for target in TEXT:create(root,target)
        (root/"fixture.tsv").write_text("研究报告\tStudy report\n",encoding="utf-16")
        pairs=load_workbook(BytesIO((root/"en.xlsx").read_bytes()))
        pairs.active["A1"]="宽词 宽词 宽词"
        pairs.save(root/"pairs.xlsx")
        pairs.close()
        originals={p:p.read_bytes() for p in root.glob("??.*") if p.stem in TEXT}
        assert len(originals)==6
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(LOCALAPPDATA=str(root/"profile"),APPDATA=str(root/"profile"),USERPROFILE=str(root/"profile"),
                   TEMP=folder,TMP=folder,PATH=env["SystemRoot"]+"\\System32")
        subprocess.run([root/"runtime/python.exe","-I","-B","-X","utf8","-c",WORKER],
                       cwd=root,env=env,timeout=180,check=True)
        assert all(p.read_bytes()==data for p,data in originals.items())
        report=dict(sha256=digest,formats=["docx","pptx","xlsx"],translations={t:check(root,t) for t in TEXT})
        reviewed=Document(root/"en-reviewed.docx")
        header=reviewed.sections[0].header.paragraphs[0].text
        workbook=load_workbook(BytesIO((root/"en-reviewed.xlsx").read_bytes()))
        assert header==workbook.active["A1"].value=="Study report"
        assert workbook.active["A2"].value==reviewed.paragraphs[1].text==report["translations"]["en"][2]
        assert workbook.active["C2"].value=="=B2*2"
        workbook.close()
        report["glossary"]={"source":"研究报告","word_header_and_excel_title":header,
                            "imported_tsv_saved_txt":True}
        comparison=root/"comparison.xlsx"
        with ZipFile(root/"pairs.xlsx") as old,ZipFile(comparison) as new:
            for name in ("xl/worksheets/sheet1.xml","xl/worksheets/sheet2.xml"):
                assert old.read(name)==new.read(name)
        dual=load_workbook(BytesIO(comparison.read_bytes()))
        pair=dual["双语对照"]
        assert pair["C2"].value=="宽词 宽词 宽词" and pair["D2"].value==" ".join(["W"*30]*3)
        dual.close()
        report.update(edition=edition,originals_unchanged=len(originals),comparison_preserved=True)
        if office:
            from verify_office_render import render
            saved={p:p.read_bytes() for p in root.glob("??-out.*")}
            saved[comparison]=comparison.read_bytes()
            report["render"]=render(root,report["translations"])
            assert all(p.read_bytes()==data for p,data in {**originals,**saved}.items())
        text=json.dumps(report,ensure_ascii=False,indent=2)
        print(text)
        name=("FlowDeck-Personal-"+("render" if office else "translation")+".json"
              if personal else "FlowDeck-office-roundtrip.json")
        (ROOT.parent/name).write_text(text,"utf8")

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--office",action="store_true")
    parser.add_argument("--personal",action="store_true")
    args=parser.parse_args()
    main(args.office,args.personal)
