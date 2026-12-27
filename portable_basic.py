"""Build and exercise a local Windows x64 basic runtime. No site/profile copying."""
import importlib.metadata as meta
import os,sys,subprocess,tempfile,zipfile,hashlib
from pathlib import Path

ROOT=Path(__file__).resolve().parent
OUT=ROOT.parent
PY=Path(sys.base_prefix)
WHEELS={
    "python_docx-1.2.0-py3-none-any.whl":"3fd478f3250fbbbfd3b94fe1e985955737c145627498896a8a6bf81f4baf66c7",
    "typing_extensions-4.16.0-py3-none-any.whl":"481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
    "lxml-6.2.1-cp313-cp313-win_amd64.whl":"312dcab1b25318de631490c7ba849bf4fcaa93715a3f79ac1ef05c4f2835a368",
    "cffi-2.1.1-cp313-cp313-win_amd64.whl":"1aa5645c30469b09530c4ebca77ebf8f17618293c58f8549cb1a543a50236e7d",
    "cryptography-51.0.1-cp311-abi3-win_amd64.whl":"4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854",
    "pycparser-3.12-py3-none-any.whl":"a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    "pywin32-312-cp313-cp313-win_amd64.whl":"c53e878d15a1c44788082bfe712a905433473aa38f86375b7cf8b45e3acbaaf9",
}

def extra_dependencies(archive,wheels):
    for name,digest in WHEELS.items():
        path=wheels/name
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError(name)
        with zipfile.ZipFile(path) as z:
            for part in z.namelist():
                if part.endswith("/"):continue
                if (".dist-info/licenses/" in part or part=="typing_extensions.py"
                        or part.startswith("docx/") and (part.endswith(".py") or part.startswith("docx/templates/"))):
                    archive.writestr("runtime/"+part,z.read(part))
                    continue
                if part in ("pywin32_system32/pythoncom313.dll","pywin32_system32/pywintypes313.dll"):
                    archive.writestr("runtime/"+Path(part).name,z.read(part))
                    continue
                if not part.endswith((".py",".pyd")):continue
                if set(part.lower().split("/"))&{"test","tests","demos","demo","scripts"}:continue
                if part.startswith(("lxml/","cffi/","_cffi_backend.","cryptography/","pycparser/","win32com/","win32comext/shell/","win32/lib/")) or part=="pythoncom.py" or part in {
                    "win32/"+mod+".pyd" for mod in ("win32api","win32gui","win32process","win32job","win32event","win32file","win32security","_win32sysloader")
                }:
                    archive.writestr("runtime/"+part,z.read(part))

def runtime(archive,wheels=None):
    if sys.version_info[:2]!=(3,13) or sys.maxsize<2**32 or os.name!="nt":
        raise RuntimeError("Requires Windows CPython 3.13 x64")
    def add(path,name):
        if not path.is_file() or path.is_symlink():raise ValueError(name)
        archive.write(path,"runtime/"+str(name).replace(os.sep,"/"))
    for name in ("python.exe","python313.dll","python3.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"):
        add(PY/name,name)
    archive.writestr("runtime/python313._pth","Lib\nDLLs\n.\nwin32\nwin32/lib\n")
    wheels=wheels or ROOT.parents[1]/"work/basic-deps"
    extra_dependencies(archive,wheels)
    wheel=wheels/"mistune-3.4.0-py3-none-any.whl"
    if hashlib.sha256(wheel.read_bytes()).hexdigest()!="d03cec4c8620f21517a996d82d14f3b59c30d79bda2cc6c56bd32b839f18ce6b":
        raise ValueError("Unexpected Mistune package")
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            if name.startswith("mistune/") and name.endswith(".py"):
                archive.writestr("runtime/"+name,z.read(name))
        archive.writestr("runtime/Mistune-LICENSE.txt",z.read("mistune-3.4.0.dist-info/licenses/LICENSE"))
    for name in ("_asyncio _bz2 _ctypes _decimal _elementtree _hashlib _lzma _multiprocessing _overlapped _queue _socket _sqlite3 _ssl _tkinter _uuid _wmi _zoneinfo pyexpat select unicodedata winsound").split():
        file=PY/"DLLs"/(name+".pyd")
        add(file,file.relative_to(PY))
    for name in "libcrypto-3 libffi-8 libssl-3 sqlite3 tcl86t tk86t zlib1".split():
        file=PY/"DLLs"/(name+".dll")
        add(file,file.relative_to(PY))
    for mod in sorted(sys.stdlib_module_names-{"ensurepip","idlelib","turtledemo","venv","test"}):
        path=PY/"Lib"/mod
        if path.with_suffix(".py").is_file():
            file=path.with_suffix(".py")
            add(file,file.relative_to(PY))
        if (path/"__init__.py").is_file():
            for file in sorted(path.rglob("*.py")):
                if not set(file.relative_to(path).parts)&{"test","tests","__pycache__"}:
                    add(file,file.relative_to(PY))
    for folder in ("tcl8.6","tk8.6","tcl8"):
        for file in sorted((PY/"tcl"/folder).rglob("*")):
            if (file.name=="tclIndex" or file.suffix in {".tcl",".enc",".msg",".terms",".tm"}) and "demos" not in file.parts:
                add(file,file.relative_to(PY))
    pillow=meta.distribution("Pillow")
    for file in pillow.files:
        if file.parts[0]=="PIL" and len(file.parts)==2 and file.suffix in {".py",".pyd",".dll"}:
            add(file.locate(),file)
        elif file.name=="LICENSE" and "licenses" in file.parts:
            add(file.locate(),"Pillow-LICENSE.txt")
    archive.writestr("runtime/versions.txt",f"CPython {sys.version.split()[0]}\nPillow {pillow.version}\nMistune 3.4.0\n"+"\n".join(WHEELS)+"\nLocal basic subset. Additional features require a full Python installation.\n")

def add_ocr(z):
    """Local-use copy. Bundle only linked DLLs and two language packs."""
    import re, shutil
    engine = shutil.which("tesseract.exe")
    if not engine or not shutil.which("objdump.exe"):
        raise RuntimeError("Building the OCR edition requires Tesseract and objdump")
    root = Path(engine).resolve().parent
    pending = [Path(engine).resolve()]
    files = set()
    while pending:
        binary = pending.pop()
        if binary in files:
            continue
        if binary.is_symlink() or binary.resolve().parent != root:
            raise ValueError(binary.name)
        files.add(binary)
        imports = subprocess.check_output(["objdump.exe","-p",binary],timeout=15)
        for dll in re.findall(rb"DLL Name:\s*([\w.+-]+\.dll)",imports,re.I):
            candidate = root/dll.decode("ascii")
            if candidate.is_file():
                pending.append(candidate)
    files.update(root/"tessdata"/part for part in ("chi_sim.traineddata","eng.traineddata","configs/tsv"))
    license_file = root/"doc"/"LICENSE"
    if license_file.resolve().parent != root/"doc" or not license_file.is_file() or license_file.is_symlink():
        raise ValueError("Missing Tesseract doc/LICENSE")
    files.add(license_file)
    from portable_offline import add_runtime,OFFICE
    add_runtime(z,OFFICE,"office-runtime.txt")
    for file in sorted(files):
        if not file.resolve().is_relative_to(root):
            raise ValueError(file.name)
        z.write(file,"ocr/"+file.relative_to(root).as_posix())
    z.writestr("ocr/使用说明.txt","仅供本机自用测试，未完成第三方组件再分发审核。仅含简体中文和英文。".encode("utf-8-sig"))

def with_ocr(basic, sample):
    import shutil
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        folder = Path(temp)/"便携 识别"
        package = Path(temp)/"FlowDeck-OCR.zip"
        shutil.copyfile(basic,package)
        with zipfile.ZipFile(package,"a",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            add_ocr(z)
        with zipfile.ZipFile(package,"a",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            from portable_offline import add_assets
            add_assets(z,"ocr")
        with zipfile.ZipFile(package) as z:
            assert not z.testzip()
            z.extractall(folder)
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),TESSDATA_PREFIX="invalid",
                   LOCALAPPDATA=str(folder/"isolated"),APPDATA=str(folder/"isolated"))
        shutil.copyfile(sample,folder/"识别 样本.png")
        code="""
from pathlib import Path
import sys,subprocess
sys.path.insert(0,str(Path.cwd()/'src'))
import scan_local,doctor_ui,convert_local
from docx import Document
src=Path.cwd()/'识别 样本.png'
exe,cwd=scan_local.ocr_command()
assert cwd == Path.cwd()/'ocr'
checks=doctor_ui.probe(Path.cwd())
assert all(checks[k] for k in ('Tesseract','eng','chi_sim'))
result=subprocess.run(exe+['-l','chi_sim+eng','--psm','6'],input=src.read_bytes(),cwd=cwd,capture_output=True,timeout=30,check=True)
text=result.stdout.decode().replace(' ','')
assert '文字' in text and '2026' in text,text
for suffix in ('.docx','.md'):
    target=convert_local.convert(src,src.with_suffix(suffix))
    text=''.join(p.text for p in Document(target).paragraphs) if suffix=='.docx' else target.read_text(encoding='utf8')
    assert '文字' in text.replace(' ','') and '2026' in text,text
import word_layout
layout=dict(word_layout.DEFAULT,font="微软雅黑",size=13.5,right=21)
custom=convert_local.convert(src,Path.cwd()/"模板排版.docx",layout=layout)
assert word_layout.read_sample(custom)==(layout,[])
assert len(Document(custom).inline_shapes)==1
print("PASS packaged OCR image to formatted Word and template reimport")
import table_ui
from openpyxl import load_workbook
from pptx import Presentation
book=table_ui.recognize(src.read_bytes())
sheet=load_workbook(table_ui.save(book,src.with_suffix('.xlsx'))).active
assert any("2026" in str(cell.value) for row in sheet for cell in row)
from PIL import Image,ImageDraw,ImageFont
from io import BytesIO
import notes_ui
from unittest.mock import patch
grid=Image.new("RGB",(660,350),"white")
pen=ImageDraw.Draw(grid)
for x in (12,330,648):
    pen.line((x,10,x,340),fill="black",width=2)
pen.line((330,230,648,230),fill="black",width=2)
for y in (10,120,340):
    pen.line((12,y,648,y),fill="black",width=2)
for x,y,word in [(40,36,"Count"),(370,36,"Value"),(40,145,"123"),(370,145,"12.5"),(370,258,"34.25")]:
    pen.text((x,y),word,fill="black",font=ImageFont.truetype("arial.ttf",42))
sample=BytesIO()
grid.save(sample,format="PNG")
ui=notes_ui.Window()
ui.root.withdraw()
ui.run=lambda task,done:done(task())
reviews=[]
review_type=table_ui.Review
def track(*args):
    reviews.append(review_type(*args))
    return reviews[-1]
with patch.object(table_ui,"Review",side_effect=track):
    ui.start("scan_table",sample.getvalue())
ui.root.update_idletasks()
review=reviews[0]
assert "A4" not in review.cells and "A3" in review.cells
review.select("B3")
assert review.photo is not None
import cell_review
assert cell_review.local(review.crop)[0]=="12.5"
import table_review
mapped={k:review.bounds(c,right) for k,(c,right,*_) in review.cells.items()}
assert set(mapped)=={"A2","B2","A3","B3","B4"} and all(mapped.values())
assert mapped["A3"][3]==mapped["B4"][3]
def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)
review.sheet["B3"].value="12.50"
review.select("B3",True)
proof=table_review.present(review)
assert proof and proof.winfo_exists()
widgets=list(descendants(proof))
buttons={b.cget("text"):b for b in widgets if isinstance(b,table_review.ttk.Button)}
tree=next(b for b in widgets if isinstance(b,table_review.ttk.Treeview))
import time
buttons["本机复读"].invoke()
until=time.monotonic()+40
while buttons["本机复读"].instate(["disabled"]) and time.monotonic()<until:
    ui.root.update()
    time.sleep(.02)
assert "B3" in tree.get_children() and review.sheet["B3"].value=="12.50"
tree.selection_set("B3")
ui.root.update()
assert tree.set("B3","state")=="核对数字" and tree.set("B3","new")=="12.5"
assert buttons["采用此格文字"].instate(["disabled"])
print("PASS packaged full table second read, numeric difference kept")
proof.destroy()
dialog=review.recheck()
assert dialog is not None
dialog.destroy()
review.editor.delete("1.0","end")
review.editor.insert("1.0","0012.50")
review.confirm_btn.invoke()
with patch.object(table_ui.filedialog,"asksaveasfilename",return_value="checked.xlsx"):
    ui.buttons[0].invoke()
ui.close()
verified=load_workbook(BytesIO(Path("checked.xlsx").read_bytes())).active
assert verified["B3"].value=="0012.50" and not verified["B3"].fill.patternType
assert "A3:A4" in verified.merged_cells and verified["B4"].value=="34.25"
print("PASS packaged table crop, correction and export")
pair=Image.new("RGB",(660,740),"white")
pair.paste(grid,(0,0))
pair.paste(grid,(0,390))
sample=BytesIO()
pair.save(sample,format="PNG")
locations={}
tables=table_ui.recognize(sample.getvalue(),locations)
assert [start for start,_ in locations["locations"]]==[2,6]
assert "A7:A8" in tables.active.merged_cells
assert tables.active["B8"].value=="34.25"
print("PASS isolated screenshot with two separate grids")
tilted=pair.rotate(2.5,expand=True,resample=Image.Resampling.BICUBIC,fillcolor="white")
sample=BytesIO()
tilted.save(sample,format="PNG")
checked=table_ui.recognize(sample.getvalue()).active
assert "纠偏" in checked["A1"].value and "A7:A8" in checked.merged_cells
assert checked["B8"].value=="34.25"
print("PASS portable small-angle deskew on two grids")
from zipfile import ZipFile
import shutil
assert not shutil.which("pandoc")
html=convert_local.convert(src,src.with_suffix(".html")).read_text(encoding="utf8")
assert "data:image/png;base64," in html and "2026" in html
with ZipFile(convert_local.convert(src,src.with_suffix(".epub"))) as z:
    assert b"2026" in z.read("EPUB/p1.xhtml") and z.read("EPUB/p1.png").startswith(b"\\x89PNG")
print("PASS standalone image to HTML and EPUB without Pandoc")
slides=Presentation(convert_local.convert(src,src.with_suffix('.pptx')))
assert any("2026" in getattr(shape,"text","") for slide in slides.slides for shape in slide.shapes)
print('PASS portable OCR, editable Word, Markdown, screenshot to Excel and PPTX')
"""
        subprocess.run([folder/"runtime/python.exe","-B","-X","utf8","-c",code],
                       cwd=folder,env=env,check=True,timeout=150)
        from package import audit_archive
        audit_archive(package)
        package.replace(OUT/package.name)
        print(package.name,(OUT/package.name).stat().st_size)


def build():
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        folder=Path(temp)/"便携 验收"
        package=Path(temp)/"FlowDeck-Basic.zip"
        with zipfile.ZipFile(OUT/"FlowDeck-Connect.zip") as core,zipfile.ZipFile(package,"w",zipfile.ZIP_DEFLATED,compresslevel=5) as target:
            for name in core.namelist():target.writestr(name,core.read(name))
            runtime(target)
        with zipfile.ZipFile(package) as z:
            assert not z.testzip()
            for required in ["runtime/Pillow-LICENSE.txt","runtime/LICENSE.txt","runtime/tcl/tk8.6/license.terms"]:
                assert required in z.namelist(),required
            z.extractall(folder)
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),LOCALAPPDATA=str(folder/"isolated"),APPDATA=str(folder/"isolated"))
        env["FLOWDECK_HISTORY_EXE"]=str(folder/"FlowDeck.exe")
        code="""
import sys,os
from pathlib import Path
base=Path.cwd()
assert sys.flags.isolated and all(Path(p).is_relative_to(base) for p in sys.path),sys.path
sys.path.insert(0,str(base/'src'))
import ssl,ctypes,tkinter as tk,notes_ui,doctor_ui,siyuan,sharehtml
from PIL import Image,ImageTk
import win32gui,win32process,win32job,pythoncom,win32com.client,pywintypes
from win32com.shell import shell
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
for module in (win32gui,win32process,win32job,pythoncom,win32com.client,pywintypes,shell):
    assert Path(module.__file__).is_relative_to(base),module.__file__
if sys.argv[1]:
    mode=sys.argv[1]
    w=notes_ui.Window()
    w.root.withdraw()
    w.start(mode)
    w.root.update_idletasks()
    assert w.root.winfo_reqwidth()>350,mode
    assert Path(w.root.tk.eval('info library')).is_relative_to(base)
    while w.busy:
        w.root.update()
        w.root.after(10)
    w.close()
    sys.exit(0)
assert doctor_ui.probe(base)['Python 同环境']
assert siyuan.dpapi(siyuan.dpapi(b'demo',True),False)==b'demo'
print('PASS isolated Python/Tk, 10 pages, DPAPI')
"""
        # Match the desktop launcher: each helper owns a single Tcl interpreter.
        for mode in ('setup','tree','rename','layout=-1','portable','doctor','visuals','pdf=2','convert','translate',''):
            subprocess.run([folder/"runtime/python.exe","-E","-P","-B","-X","utf8","-c",code,mode],cwd=folder,env=env,check=True,timeout=60)
        word_check="""
import sys,shutil,zipfile
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
from docx import Document
from PIL import Image
from convert_local import convert
assert not shutil.which("pandoc")
doc=Document()
doc.add_heading("中文示例",1)
doc.add_table(1,1).cell(0,0).text="12.5%"
Image.new("RGB",(32,32),"blue").save("demo.png")
doc.add_picture("demo.png")
source=Path("测试 文件.docx")
doc.save(source)
for fmt in (".html",".md",".epub"):
    result=convert(source,source.with_suffix(fmt))
    if fmt==".epub":
        with zipfile.ZipFile(result) as z:
            text=z.read("EPUB/p1.xhtml").decode()
            assert "EPUB/figure-1.png" in z.namelist()
    else:
        text=result.read_text(encoding="utf8")
        if fmt==".html":assert "data:image/png;base64," in text
        else:assert Path("测试 文件_assets/figure-1.png").is_file()
    assert "中文示例" in text and "12.5%" in text
from unittest.mock import patch
with patch("convert_local._calibre",return_value=None):
    for book in (source,source.with_suffix(".epub")):
        mobi=convert(book,book.with_name(book.name+".mobi"))
        data=mobi.read_bytes()
        first=int.from_bytes(data[78:82],"big")
        assert data[60:68]==b"BOOKMOBI" and data[first+28:first+32]==(65001).to_bytes(4,"big")
print("PASS isolated DOCX to HTML, EPUB and Markdown plus built-in MOBI6 from DOCX and EPUB")
"""
        subprocess.run([folder/"runtime/python.exe","-B","-X","utf8","-c",word_check],cwd=folder,env=env,check=True,timeout=60)
        with zipfile.ZipFile(OUT/"FlowDeck-Connect-source.zip") as src:
            for module in ("test_layout_drop","test_pages_ui","test_notes_ui","test_siyuan","test_tree_ui","test_rename_ui","test_portable_ui","test_sharehtml","test_selection","test_private_history","test_visual_transfer","test_note_export","test_convert_ui","test_harness","test_translate_ui","test_cell_review","test_result_note"):
                src.extract("src/"+module+".py",folder)
            src.extract("icons/petal32.png",folder)
        subprocess.run([folder/"runtime/python.exe","-B","-X","utf8","-m","unittest","discover","-s","src"],cwd=folder,env=env,check=True,timeout=300)
        from package import audit_archive
        audit_archive(package)
        package.replace(OUT/package.name)
        print("FlowDeck-Basic.zip",(OUT/package.name).stat().st_size)

if __name__=="__main__":
    build()
    if "--ocr" in sys.argv:
        with_ocr(OUT/"FlowDeck-Basic.zip",Path(os.environ["FLOWDECK_TEST_OCR_SAMPLE"]))
