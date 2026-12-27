"""Derive a personal, translation-free travel copy from a verified personal ZIP."""
import argparse
import hashlib
from contextlib import nullcontext
import json
import tempfile
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import portable_personal as personal

SKIP = ("translation/", "runtime/ctranslate2/", "runtime/numpy/", "runtime/numpy.libs/",
        "runtime/yaml/", "runtime/_yaml/", "runtime/pyyaml-")
COMPRESSION = 9
NOTICE = """个人精简版 · 未附离线翻译模型和推理引擎
文档翻译使用单独安装的 Antigravity CLI。请先核对登录账号及文件外发权限。
配置和置顶规则可从托盘迁移。请勿将两版覆盖解压到同一目录。
OCR、PDF、录屏组件已保留。仅供本机自用。

"""
EXTRA_CHECK = """
import doctor_ui, local_translate, pymupdf, docx, pptx, openpyxl, io
for lang in ('zh','en'):
    assert not local_translate.available(lang)
checks={}
doctor_ui._runtime_files(checks, Path(sys.executable), True)
assert checks.pop('便携翻译') is False and all(checks.values()), checks
doctor_ui._check_assets(checks,base/'ocr',doctor_ui.OCR_GROUPS)
assert all(checks.values()), checks
from PIL import ImageDraw, ImageFont
sample=Image.new('RGB',(800,180),'white')
import os
font=ImageFont.truetype(str(Path(os.environ['WINDIR'])/'Fonts/arial.ttf'),64)
ImageDraw.Draw(sample).text((35,40),'Sample 7284',fill='black',font=font)
sample.save('sample.png')
text=subprocess.check_output([base/'ocr/tesseract.exe','sample.png','stdout',
            '--tessdata-dir',base/'ocr/tessdata','-l','eng','--psm','7'],
            timeout=20,creationflags=v.HIDDEN)
assert b'7284' in text and b'Sample' in text,text
with pymupdf.open() as pdf:
    pdf.new_page().insert_text((70,70),'FlowDeck compact')
    with pymupdf.open(stream=pdf.tobytes(),filetype='pdf') as copy:
        assert 'FlowDeck compact' in copy[0].get_text()
for new,load in [(docx.Document,docx.Document),(pptx.Presentation,pptx.Presentation),
                 (openpyxl.Workbook,openpyxl.load_workbook)]:
    buf=io.BytesIO()
    new().save(buf)
    buf.seek(0)
    load(buf)
"""


REVIEW_CHECK = """
import json
standalone=json.loads(subprocess.check_output([sys.executable,"-I","-B",base/"src/doctor_ui.py","--check"],
    cwd=base,timeout=30,creationflags=v.HIDDEN))
assert standalone["tasks"]==doctor_ui.tasks(doctor_ui.probe(base))
rows={row['name']:row for row in doctor_ui.tasks(doctor_ui.probe(base))}
for name in ('截图校对 · 英文原图','截图校对 · 中文原图'):
    assert rows[name]['status']==doctor_ui.READY,rows[name]
for name in ('截图翻译 · Antigravity',doctor_ui.HANDOFF):
    assert rows[name]['missing']==['agy.exe'],rows[name]
cloud=rows[doctor_ui.CAPTURE_CLOUD]
assert cloud['status']==doctor_ui.AUTH and not cloud['missing'],cloud
assert cloud in standalone['checks']
print('PASS screenshot review, optional CLI and SiliconFlow setup reported independently')
"""


def component_files(source, *, from_base=False):
    """Read only source-pinned components. Never enumerate a local user profile."""
    lock=json.loads(Path(__file__).with_name("compact-dependencies.json").read_text("utf8"))
    assets={"tools/ffmpeg.exe","tools/FFmpeg-LICENSE.txt","tools/FFmpeg-README.txt"}
    required=assets|{"runtime/python.exe","ocr/tesseract.exe","ocr/tessdata/eng.traineddata",
                     "ocr/tessdata/chi_sim.traineddata","runtime/pdf-runtime.txt"}
    if not required.issubset(lock) or len({n.casefold() for n in lock})!=len(lock):
        raise ValueError("Incomplete or duplicate component inventory")
    with (nullcontext(None) if source.is_dir() else ZipFile(source)) as archive:
        if archive is not None:
            names=archive.namelist()
            if from_base:
                if any(n.startswith(SKIP) or n=="runtime/translation-runtime.txt" for n in names):
                    raise ValueError("Expected a Compact base without models")
                names=[n for n in names if n in assets or n.startswith(("runtime/","ocr/"))]
            if set(names)!=set(lock) or len(names)!=len(lock):
                raise ValueError("Unexpected component archive contents")
        for name,(length,sha) in lock.items():
            if (not (name in assets or name.startswith(("runtime/","ocr/"))) or
                name.startswith(SKIP) or name=="runtime/translation-runtime.txt" or
                "\\" in name or ":" in name or any(p in ("",".","..") for p in name.split("/"))):
                raise ValueError("Invalid component path")
            if archive is None:
                path=(source/name).resolve(strict=True)
                if not path.is_relative_to(source.resolve()) or not path.is_file():
                    raise ValueError("Component outside directory: "+name)
                handle=path.open("rb")
            else:
                handle=archive.open(name)
            with handle:
                data=handle.read(length+1)
            if len(data)!=length or hashlib.sha256(data).hexdigest()!=sha:
                raise ValueError("Component checksum mismatch: "+name)
            yield name,data


def refresh(base, expected, connect, connect_sha256, out,*,components=None):
    """Reuse only pinned Compact dependencies, replacing the entire application."""
    import package
    report=out.with_suffix(".json")
    if out.suffix.lower()!=".zip" or out.exists() or report.exists():
        raise ValueError("Choose a new ZIP and report path")
    inputs=[(connect,connect_sha256)]
    if components is None:inputs.append((base,expected))
    for path, checksum in inputs:
        if personal.digest(path)!=checksum.lower():
            raise ValueError(f"Checksum mismatch: {path.name}")
    required={"FlowDeck.exe","tools/flowdeck-audio.exe","FeishuBanner.exe","WebSelection.exe",
              "FlowDeck-Rust-notices.zip","LICENSE","src/epub2mobi.LICENSE","src/grid.png",
              "MadeWithSlint-logo-whitebg.png",*package.docs,*(f"src/{n}.py" for n in package.runtime)}
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp=Path(folder)
        archive=temp/out.name
        with ZipFile(connect) as app, ZipFile(archive,"w") as dst:
            if len(app.namelist())!=len(required) or set(app.namelist())!=required:
                raise ValueError("Unexpected Connect application contents")
            package.check_embedded_overlay(app.read("FlowDeck.exe"))
            for n in sorted(required):
                data=app.read(n)
                if n.endswith(".py") and data!=(Path(__file__).parent/n).read_bytes():
                    raise ValueError(f"Different source revision: {n}")
                package.add_member(dst,n,data,compresslevel=COMPRESSION)
            for n,data in component_files(components or base,from_base=components is None):
                package.add_member(dst,n,data,compresslevel=COMPRESSION)
            package.add_member(dst,"换机说明.txt",Path(__file__).with_name("compact-instructions.txt").read_bytes(),
                               compresslevel=COMPRESSION)
            if len(dst.namelist())!=len(set(dst.namelist())):
                raise ValueError("Duplicate archive member")
        result=personal.verify(archive,temp/"精简版 独立验证",extra_check=EXTRA_CHECK+REVIEW_CHECK,offline=False)
        result.update(connect_sha256=connect_sha256.lower())
        if components is None:result.update(base_sha256=expected)
        result["inventory_sha256"]=personal.digest(Path(__file__).with_name("compact-dependencies.json"))
        staged=temp/report.name
        staged.write_text(json.dumps(result,indent=2),encoding="utf8")
        archive.rename(out)
        staged.rename(report)
        print(json.dumps(result,indent=2))


def build(base, expected, out):
    report=out.with_suffix('.json')
    if out.suffix.lower()!='.zip' or out.exists() or report.exists():
        raise ValueError('Choose a new ZIP and report path')
    if personal.digest(base)!=expected:
        raise ValueError('Personal ZIP checksum mismatch')
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp=Path(folder)
        archive=temp/out.name
        with ZipFile(base) as src, ZipFile(archive,'w',ZIP_DEFLATED,compresslevel=COMPRESSION) as dst:
            versions=dict(line.split() for line in src.read('runtime/translation-runtime.txt').decode().splitlines())
            if set(versions)!={'ctranslate2','PyMuPDF','numpy','PyYAML'}:
                raise ValueError('Review new runtime dependencies')
            for info in src.infolist():
                name=info.filename
                if name.startswith(SKIP) or name=='runtime/translation-runtime.txt':
                    continue
                data=src.read(info)
                if name=='runtime/native-files.json':
                    kept={k:v for k,v in json.loads(data).items() if not k.startswith('ctranslate2/')}
                    data=json.dumps(kept,sort_keys=True).encode()
                elif name=='换机说明.txt':
                    data=(NOTICE+data.decode('utf-8-sig')).encode('utf-8-sig')
                dst.writestr(name,data)
            dst.writestr('runtime/pdf-runtime.txt',f"PyMuPDF {versions['PyMuPDF']}\n")
            license_path=Path(__file__).with_name('LICENSE')
            if 'LICENSE' not in src.namelist():
                dst.write(license_path,'LICENSE')
            elif src.read('LICENSE')!=license_path.read_bytes():
                raise ValueError('Personal license mismatch')
            if len(dst.namelist())!=len(set(dst.namelist())):
                raise ValueError('Duplicate compact archive member')
        result=personal.verify(archive,temp/'精简版 独立验证',extra_check=EXTRA_CHECK,offline=False)
        result.update(source_sha256=expected,omitted=['offline translation'],
                      saved_bytes=base.stat().st_size-archive.stat().st_size)
        staged=temp/report.name
        staged.write_text(json.dumps(result,indent=2),encoding='utf8')
        archive.rename(out)
        staged.rename(report)
        print(json.dumps(result,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument("--connect",type=Path)
    parser.add_argument("--connect-sha256")
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--base',type=Path)
    group.add_argument('--components',type=Path,help="Pinned dependency ZIP or directory")
    parser.add_argument('--sha256')
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if bool(args.connect)!=bool(args.connect_sha256):
        parser.error("--connect and --connect-sha256 must be used together")
    if bool(args.base)!=bool(args.sha256):parser.error("--base requires --sha256")
    if args.components and not args.connect:parser.error("--components requires --connect")
    if args.connect:
        refresh(args.base,args.sha256,args.connect,args.connect_sha256,args.out.resolve(),components=args.components)
    else:
        build(args.base,args.sha256,args.out.resolve())
