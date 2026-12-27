"""Developer-only independent readback. Requires mobi 0.4.1, not shipped."""
import html
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import mobi
import docx
from PIL import Image, ImageDraw, ImageFont
from loguru import logger
sys.path.insert(0,str(Path(__file__).resolve().parent/"src"))
import convert_local as c

def verify(src,output,expected,dimensions=None,*,convert=c.convert):
    original=src.read_bytes()
    convert(src,output)
    assert src.read_bytes()==original
    tmp,book=mobi.extract(str(output))
    try:
        text=html.unescape(re.sub(r"<[^>]*>","",Path(book).read_text(encoding="utf8")))
        for token in expected:
            assert token in text,(src.suffix,token[:20],text[:180])
        images=[p for p in Path(tmp).rglob("*") if p.suffix.lower() in (".png",".jpg",".jpeg",".gif")]
        assert images
        if dimensions:
            sizes=[]
            for image in images:
                with Image.open(image) as im:
                    im.load()
                    sizes.append(im.size)
            assert dimensions in sizes,sizes
        print("PASS",output.name,len(text),len(images))
    finally:
        shutil.rmtree(tmp)

def failed_outputs(epub,valid):
    """Simulate a successful converter process leaving a broken book."""
    import threading
    raw=valid.read_bytes()
    source=epub.read_bytes()
    dest=epub.parent/"故障样本.mobi"
    first=int.from_bytes(raw[78:82],"big")
    count=int.from_bytes(raw[76:78],"big")
    last=int.from_bytes(raw[78+8*(count-1):82+8*(count-1)],"big")
    def replace(at,data):
        return raw[:at]+data+raw[at+len(data):]
    cases=[raw[:first+20],raw[:last],replace(86,raw[78:82]),
           replace(first+8,b"\xff\xff"),replace(first+20,b"\xff"*4)]
    for data in cases:
        def partial(args,work,check,tool):
            assert tool=="calibre"
            (work/args[-1]).write_bytes(data)
        with patch.object(c,"_calibre",return_value="fixture"),patch.object(c,"_run",partial):
            try:c.convert(epub,dest)
            except RuntimeError as err:assert "结构异常" in str(err)
            else:raise AssertionError("corrupt MOBI published")
        assert not dest.exists() and epub.read_bytes()==source
    for conflict in (True,False):
        cancel=threading.Event()
        def interrupted(args,work,check,tool):
            (work/args[-1]).write_bytes(raw)
            if conflict:dest.write_bytes(b"existing")
            else:cancel.set()
        with patch.object(c,"_calibre",return_value="fixture"),patch.object(c,"_run",interrupted):
            try:c.convert(epub,dest,cancel)
            except (FileExistsError if conflict else InterruptedError):pass
            else:raise AssertionError("publish guard skipped")
        if conflict:
            assert dest.read_bytes()==b"existing"
            dest.unlink()
        assert not dest.exists() and epub.read_bytes()==source
    assert not list(epub.parent.glob(".flowdeck-*"))
    print("PASS 5 corrupt outputs, concurrent name conflict and cancellation")


def portable_check(folder,engine):
    """Only the host reads results. Conversion uses the archive's Python and tools."""
    import os,subprocess,zipfile
    root=folder/"portable"
    with zipfile.ZipFile(Path(__file__).resolve().parent.parent/"FlowDeck-Offline.zip") as z:
        z.extractall(root)
    assert (root/"src/convert_local.py").read_bytes()==Path(c.__file__).read_bytes()
    env=dict(os.environ,LOCALAPPDATA=str(folder/"profile"),APPDATA=str(folder/"profile"),
             PATH=str(Path(os.environ["SystemRoot"])/"System32"),
             ProgramFiles=str(folder/"empty"))
    env["ProgramFiles(x86)"]=env["ProgramFiles"]
    worker="""import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
import convert_local as c
assert Path(c.__file__).is_relative_to(Path.cwd())
if sys.argv[3]:
    assert Path(c._calibre()).samefile(sys.argv[3])
else:
    assert c._calibre() is None and c._builtin_mobi()
c.convert(Path(sys.argv[1]),Path(sys.argv[2]))
"""
    for tool in ([engine,None] if engine else [None]):
        mode="calibre" if tool else "builtin"
        path=str(Path(tool).parent)+os.pathsep+env["PATH"] if tool else env["PATH"]
        def convert(src,dst):
            subprocess.run([root/"runtime/python.exe","-E","-P","-B","-X","utf8","-c",
                            worker,src,dst,tool or ""],env=dict(env,PATH=path),cwd=root,
                           check=True,timeout=120)
        for source in ("中文 样例.docx","native.epub","scan.png","scan.pdf"):
            scan=source.startswith("scan.")
            verify(folder/source,folder/(mode+"-"+source+".mobi"),
                   ["12345"] if scan else ["中文目录","数值12.5%中文😀"*600,"组合标签","0.50%","12.30%","内表数据","9.00%"],
                   None if scan else (74,49),convert=convert)


def main(calibre=False,portable=False):
    import os
    from contextlib import nullcontext
    logger.remove()
    engine=c._calibre() if calibre else None
    if calibre and not engine:raise RuntimeError("ebook-convert is required for --calibre")
    with tempfile.TemporaryDirectory() as d,patch.object(c,"_calibre",return_value=engine),patch.dict(
            os.environ,CALIBRE_CONFIG_DIRECTORY=str(Path(d)/"settings"),CALIBRE_TEMP_DIR=d):
        root=Path(d)
        image=root/"图.png"
        Image.new("RGB",(74,49),"green").save(image)
        doc=docx.Document()
        doc.add_heading("中文目录",1)
        paragraph="数值12.5%中文😀"*600
        doc.add_paragraph(paragraph)
        doc.add_picture(str(image))
        grid=doc.add_table(rows=3,cols=3)
        grid.cell(0,0).merge(grid.cell(1,1)).text="组合标签"
        grid.cell(0,2).text="0.50%"
        grid.cell(1,2).text="12.30%"
        inner=grid.cell(2,0).add_table(rows=1,cols=2)
        inner.cell(0,0).text="内表数据"
        inner.cell(0,1).text="9.00%"
        src=root/"中文 样例.docx"
        doc.save(src)
        modes=["native"]+(["pandoc"] if shutil.which("pandoc") else [])
        for name in modes:
            with patch.object(c.shutil,"which",return_value=None) if name=="native" else nullcontext():
                epub=c.convert(src,root/(name+".epub"))
                for f in (epub,src):
                    verify(f,root/(name+f.suffix+".mobi"),
                           ["中文目录",paragraph,"组合标签","0.50%","12.30%","内表数据","9.00%"],(74,49))
                failed_outputs(epub,root/(name+".epub.mobi"))
        s=root/"scan.png"
        im=Image.new("RGB",(1200,460),"white")
        ImageDraw.Draw(im).text((55,72),"SAMPLE 12345",font=ImageFont.truetype("arial.ttf",90),fill="black")
        im.save(s)
        im.save(root/"scan.pdf",resolution=120)
        for f in (s,root/"scan.pdf"):
            verify(f,root/(f.name+".mobi"),["12345"])
        if portable:portable_check(root,engine)
        bad=root/"bad.epub"
        bad.write_bytes(b"invalid")
        dest=bad.with_suffix(".mobi")
        try:
            c.convert(bad,dest)
        except RuntimeError:
            assert not dest.exists()
        else:
            raise AssertionError("invalid EPUB accepted")
        assert not list(root.glob(".flowdeck-*"))

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--calibre",action="store_true")
    parser.add_argument("--portable",action="store_true")
    args=parser.parse_args()
    main(args.calibre,args.portable)
