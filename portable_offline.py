"""Local x64 offline edition. Run after package.py --models and portable_basic.py --ocr."""
import base64
import hashlib
import json
import importlib.metadata as meta
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parent
OUT=ROOT.parent
DEPS={"ctranslate2":("4.8.2",{"ctranslate2"}),
      "PyMuPDF":("1.27.2.3",{"pymupdf"}),
      "numpy":("2.5.5",{"numpy","numpy.libs"}),
      "PyYAML":("6.0.3",{"yaml","_yaml"})}

OFFICE={"openpyxl":("3.1.2",{"openpyxl"}),"et_xmlfile":("2.0.0",{"et_xmlfile"}),
        "python-pptx":("1.0.2",{"pptx"}),"xlsxwriter":("3.2.9",{"xlsxwriter"})}

CRT_SHA256="a4c2229bdc2a2a630acdc095b4d86008e5c3e3bc7773174354f3da4f5beb9cde"


def add_cpp_runtime(z):
    # The native PDF and translation bindings import the unversioned name.
    # Reuse the signed file already carried under a private name in NumPy.
    dist=meta.distribution("numpy")
    if dist.version!=DEPS["numpy"][0]:
        raise ValueError("Unexpected build-time NumPy version")
    source=f"numpy.libs/msvcp140-{CRT_SHA256[:32]}.dll"
    path=Path(dist.locate_file(source))
    if path.is_symlink() or "runtime/msvcp140.dll" in z.namelist():
        raise ValueError("Unexpected runtime layout")
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=CRT_SHA256:
        raise ValueError("Unexpected MSVCP140 binary")
    z.writestr("runtime/msvcp140.dll",data)
    z.writestr("runtime/NOTICE-MSVCP140.txt",
               f"Microsoft C++ runtime 14.40.33810.0, x64\nSource: NumPy {dist.version} / {source}\n"
               f"SHA256: {CRT_SHA256}\nLocal test only. Redistribution review pending.\n")


def add_runtime(z,deps=DEPS,manifest="translation-runtime.txt"):
    for name,(version,folders) in deps.items():
        dist=meta.distribution(name)
        if dist.version!=version:
            raise ValueError(f"Expected {name} {version}")
        if name=="ctranslate2":
            notice=ROOT/f"CTranslate2-{version}.LICENSE"
            content=notice.read_bytes()
            if hashlib.sha256(content).hexdigest()!="54aa79d9fe3c09e67a16dcd95b9e88676405a6ec174efda31036983cf7672ecb":
                raise ValueError("CTranslate2 license differs from upstream")
            z.writestr("runtime/"+notice.name,content)
        for item in dist.files:
            p=Path(item)
            if p.is_absolute() or ".." in p.parts:
                continue
            if p.parts[0].endswith(".dist-info"):
                if not (p.name.startswith(("LICENSE","LICENCE","NOTICE","COPYING")) or "licenses" in p.parts):
                    continue
            elif p.parts[0] not in folders or (p.suffix not in (".py",".pyd",".dll") and p.parts[:2]!=("pptx","templates")):
                continue
            if {"tests","test","__pycache__"}.intersection(p.parts):
                continue
            path=item.locate()
            if not item.hash or item.hash.mode!="sha256" or path.is_symlink():
                raise ValueError(p)
            data=path.read_bytes()
            if base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")!=item.hash.value:
                raise ValueError(p)
            z.writestr("runtime/"+p.as_posix(),data)
    z.writestr("runtime/"+manifest,"".join(f"{n} {v}\n" for n,(v,_) in deps.items()))

CHECK="""
import sys,threading
from pathlib import Path
root=Path.cwd()
sys.path.insert(0,str(root/'src'))
import local_translate as local, translation_draft as draft, scan_local, notes_ui
from docx import Document
stop=threading.Event()
assert scan_local.ocr_command()[1]==root/'ocr'
ui=notes_ui.Window()
ui.root.withdraw()
ui.start("translate")
ui.root.update_idletasks()
assert len(ui.buttons)>=2
ui.close()
for target,original,expected in [('zh','Open the file.','文件'),('en','请打开文件。','file')]:
    src=root/(target+".docx")
    dest=root/(target+"-dual.docx")
    doc=Document()
    doc.add_paragraph(original)
    doc.add_table(1,1).cell(0,0).text="12.5%"
    doc.save(src)
    draft.translate(src,dest,lambda b:local.translate(b,target,stop),stop,True)
    result=Document(dest)
    text=result.paragraphs[0].text
    assert original in text and expected in text.lower(),text
    assert result.tables[0].cell(0,0).text=="12.5%"
import numpy,yaml,pymupdf
for name in ('ctranslate2','numpy','yaml','sentencepiece','docx','pymupdf'):
    assert Path(sys.modules[name].__file__).resolve().is_relative_to(root),name
print('PASS isolated translation UI and bilingual DOCX in both directions')
from pptx import Presentation
from pptx.util import Inches
from openpyxl import Workbook,load_workbook
from io import BytesIO
src=root/'原文.pptx'
dest=root/'对照.pptx'
deck=Presentation()
page=deck.slides.add_slide(deck.slide_layouts[6])
page.shapes.add_textbox(0,0,Inches(5),Inches(2)).text='Open the file.'
deck.save(src)
draft.translate(src,dest,lambda b:local.translate(b,'zh',stop),stop,True)
text=Presentation(dest).slides[0].shapes[0].text
assert 'Open the file.' in text and '文件' in text,text
src=root/'原文.xlsx'
dest=root/'对照.xlsx'
book=Workbook()
book.active['A1']='请打开文件。'
book.active['B1']='=LEN(A1)'
book.save(src)
draft.translate(src,dest,lambda b:local.translate(b,'en',stop),stop,True)
result=load_workbook(BytesIO(dest.read_bytes()))
assert result.active['B1'].value=='=LEN(A1)' and result.active['A1'].value=='请打开文件。'
assert 'file' in result['双语对照']['D2'].value.lower()
print('PASS local bilingual PPTX and XLSX with original formula')
from PIL import Image,ImageDraw,ImageFont
img=Image.new('RGB',(950,180),'white')
ImageDraw.Draw(img).text((40,45),'Open the file. 12.5%',fill='black',font=ImageFont.truetype('arial.ttf',64))
src=root/'扫描 测试.pdf'
img.save(src)
dest=root/'扫描 对照.docx'
import word_layout
layout=dict(word_layout.DEFAULT,font='微软雅黑',size=12.5,spacing=1.5,left=22)
draft.translate(src,dest,lambda b:local.translate(b,'zh',stop),stop,True,layout=layout)
assert word_layout.read_sample(dest)==(layout,[])
text=''.join(p.text for p in Document(dest).paragraphs).replace(' ','')
assert '文件' in text and '12.5' in text and 'Openthefile' in text,text
print('PASS scanned PDF to bilingual Word with custom layout')
import convert_local
html=convert_local.convert(src,src.with_suffix(".html")).read_text(encoding="utf8")
assert '12.5' in html and 'data:image/png;base64,' in html
assert 'class="spot flag"' in html and 'class="line"' in html and '放大原页' in html
assert 'href="#s1-' in html and 'href="#t1-' in html and '<script' not in html
with pymupdf.open(convert_local.convert(src,src.with_suffix(".epub"))) as reader:
    assert '12.5' in ''.join(p.get_text() for p in reader)
print('PASS standalone scanned PDF to HTML and EPUB')
"""

DOCUMENT_CHECK="""
from pathlib import Path
from io import BytesIO
import sys,importlib.util
sys.path.insert(0,str(Path.cwd()/'src'))
import convert_local,scan_local,pymupdf,notes_ui
from PIL import Image,ImageDraw,ImageFont
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
assert not importlib.util.find_spec('ctranslate2')
assert not Path('translation').exists()
assert scan_local.ocr_command()[1]==Path.cwd()/'ocr'
assert Path(pymupdf.__file__).resolve().is_relative_to(Path.cwd()/'runtime')
ui=notes_ui.Window()
ui.root.withdraw()
ui.start('convert')
ui.root.update_idletasks()
assert any(b['text']=='校对提表…' for b in ui.buttons)
ui.close()
img=Image.new('RGB',(950,180),'white')
ImageDraw.Draw(img).text((40,45),'Open the file. 12.5%',fill='black',font=ImageFont.truetype('arial.ttf',64))
source=Path.cwd()/'扫描 测试.pdf'
img.save(source)
original=source.read_bytes()
def as_file(ext):
    return convert_local.convert(source,source.with_suffix(ext))
doc=Document(as_file('.docx'))
assert '12.5' in ''.join(p.text for p in doc.paragraphs)
book=load_workbook(BytesIO(as_file('.xlsx').read_bytes()))
assert any('12.5' in str(c.value) for row in book.active for c in row)
slides=Presentation(as_file('.pptx'))
assert len(slides.slides)==1 and any(getattr(s,'image',None) for s in slides.slides[0].shapes)
html=as_file('.html').read_text(encoding='utf8')
assert '12.5' in html and 'data:image/png;base64,' in html and '<script' not in html
with pymupdf.open(as_file('.epub')) as reader:
    assert '12.5' in ''.join(p.get_text() for p in reader)
assert original==source.read_bytes()
print('PASS isolated Documents: PDF OCR, DOCX, XLSX, PPTX, HTML, EPUB')
"""


PDF_CHECK="""
import sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
import doctor_ui,pdf_local
doctor_ui._office=lambda *_:False
expected=sys.argv[1]=='included'
assert doctor_ui.probe(Path.cwd())['PyMuPDF']==expected
with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
    root=Path(tmp)
    src=root/'原件 A.pdf'
    if not expected:
        try:pdf_local.process(4,[src],root/'out.pdf','1')
        except pdf_local.Error as exc:assert 'Documents' in str(exc) and 'Offline' in str(exc)
        else:raise AssertionError('Missing PDF dependency not reported')
        assert not list(root.iterdir())
        print('PASS missing PDF guidance')
        sys.exit(0)
    import pymupdf
    from PIL import Image
    assert Path(pymupdf.__file__).resolve().is_relative_to(Path.cwd()/'runtime')
    other=root/'B.pdf'
    for path,labels in ((src,'ABC'),(other,'D')):
        with pymupdf.open() as doc:
            for label in labels:doc.new_page(width=144,height=144).insert_text((24,48),label)
            doc.save(path)
    before=[p.read_bytes() for p in (src,other)]
    def labels(path):
        with pymupdf.open(path) as doc:return ''.join(p.get_text().strip() for p in doc)
    run=pdf_local.process
    run(2,[other,src],root/'合并.pdf')
    assert labels(root/'合并.pdf')=='DABC'
    run(3,[src],root/'拆分','2')
    assert [labels(p) for p in sorted((root/'拆分').glob('*.pdf'))]==['AB','C']
    run(4,[src],root/'提取.pdf','3,1')
    assert labels(root/'提取.pdf')=='CA'
    run(5,[src],root/'副本.pdf','2')
    assert labels(root/'副本.pdf')=='AC'
    run(6,[src],root/'图片','2',dpi=144)
    with Image.open(root/'图片/p0002.png') as im:
        assert im.size==(288,288) and im.convert('L').getextrema()[0]<128
    assert before==[p.read_bytes() for p in (src,other)]
    print('PASS isolated PDF operations')
"""

CRT_CHECK="""
import importlib,sys
from pathlib import Path
importlib.import_module(sys.argv[1])
import win32api
for dll in ('msvcp140.dll','vcruntime140.dll'):
    loaded=Path(win32api.GetModuleFileName(win32api.GetModuleHandle(dll)))
    if not loaded.samefile(Path(sys.executable).with_name(dll)):
        raise RuntimeError(f"{sys.argv[1]} uses external {dll}")
print("PASS bundled C++ runtime",sys.argv[1])
"""


def check(folder,documents=False,*,sample=None):
    env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
    env.update(PATH=str(Path(env["SystemRoot"])/"System32"),TESSDATA_PREFIX="invalid",
               LOCALAPPDATA=str(folder/"isolated"),APPDATA=str(folder/"isolated"))
    python=[folder/"runtime/python.exe","-P","-B","-X","utf8","-c"]
    for module in (["pymupdf"] if documents else ["pymupdf","ctranslate2"]):
        subprocess.run(python+[CRT_CHECK,module],cwd=folder,env=env,check=True,timeout=60)
    subprocess.run(python+[PDF_CHECK,"included"],cwd=folder,env=env,check=True,timeout=60)
    if documents:
        subprocess.run(python+[DOCUMENT_CHECK],cwd=folder,env=env,check=True,timeout=180)
        return
    subprocess.run(python+[CHECK],cwd=folder,env=env,check=True,timeout=120)
    from PIL import Image
    sample=sample or Path(os.environ["FLOWDECK_TRANSLATION_SAMPLE"])
    with Image.open(sample) as image:
        pixels=image.convert("RGBA").tobytes("raw","BGRA")
    overlay=(ROOT/"src/overlay.py").read_text(encoding="utf8")
    output=subprocess.run(python+[overlay,folder/"translation","en-zh","replace"],
                          input=sample.read_bytes(),stdout=subprocess.PIPE,cwd=folder,env=env,check=True,timeout=90)
    assert len(output.stdout)==len(pixels) and output.stdout!=pixels
    print("PASS isolated OCR and screenshot translation")

def add_assets(z,folder):
    from src.doctor_ui import INVENTORY, OCR_GROUPS, MODEL_GROUPS
    groups={"ocr":OCR_GROUPS,"translation":MODEL_GROUPS}[folder]
    entries={}
    for names in groups.values():
        for name in names:
            with z.open(folder+"/"+name) as stream:
                entries[name]=hashlib.file_digest(stream,"sha256").hexdigest()
    z.writestr(folder+"/"+INVENTORY,json.dumps(entries,sort_keys=True))


def add_inventory(z,documents):
    from src.doctor_ui import INVENTORY, PDF_FILES, TRANSLATE_FILES
    entries={}
    for name in dict.fromkeys(PDF_FILES+(() if documents else TRANSLATE_FILES)):
        with z.open("runtime/"+name) as stream:
            entries[name]=hashlib.file_digest(stream,"sha256").hexdigest()
    z.writestr("runtime/"+INVENTORY,json.dumps(entries,sort_keys=True))


def build(documents=False):
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        folder=Path(temp)/"便携 翻译"
        package=Path(temp)/("FlowDeck-Documents.zip" if documents else "FlowDeck-Offline.zip")
        shutil.copyfile(OUT/"FlowDeck-OCR.zip",package)
        with zipfile.ZipFile(package,"a",zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            with zipfile.ZipFile(OUT/"FlowDeck-Connect.zip") as core:
                if z.read("FlowDeck.exe")!=core.read("FlowDeck.exe"):
                    raise ValueError("Please rebuild OCR with the current executable")
            add_cpp_runtime(z)
            if documents:
                add_runtime(z,{"PyMuPDF":DEPS["PyMuPDF"]},"pdf-runtime.txt")
                z.writestr("文档版说明.txt",(
                    "FlowDeck 文档版 · Windows x64 本地候选包\r\n"
                    "完整解压后运行 FlowDeck.exe。包含 OCR、扫描 PDF 提取和 Office 文档工具。\r\n"
                    "不含本机翻译模型。需要离线翻译时请选择 Offline 版。\r\n"
                    "部分格式仍依赖已安装的 Office。此版本仅供本机测试，未完成第三方发布许可核对。\r\n"
                ).encode("utf-8-sig"))
            else:
                with zipfile.ZipFile(OUT/"FlowDeck-Models.zip") as models:
                    for name in models.namelist():
                        if name.startswith("translation/"):
                            z.writestr(name,models.read(name))
                add_runtime(z)
                add_assets(z,"translation")
            add_inventory(z,documents)
        from package import audit_archive
        audit_archive(package)
        with zipfile.ZipFile(package) as z:
            assert len(z.namelist())==len(set(z.namelist()))
            z.extractall(folder)
        check(folder,documents)
        package.replace(OUT/package.name)
        print(package.name,(OUT/package.name).stat().st_size)

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--documents",action="store_true",help="Build OCR plus PDF, without translation models")
    build(parser.parse_args().documents)
