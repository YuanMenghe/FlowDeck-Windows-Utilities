"""Build portable release candidates from explicit source files, without user state."""
from pathlib import Path
import argparse, zipfile, tempfile, subprocess, sys, os

app=Path(__file__).resolve().parent
runtime="""notes_ui document_handoff ui_theme siyuan sharehtml convert_ui convert_local epub2mobi scan_local pdf_local
layout_ui layout_drop slot_grid translate_ui harness doc_translate office_parts tree_ui rename_ui private_history visual_transfer video_record text_flow
note_import note_export result_note portable_ui selection file_formats text_translate webclip_ui local_translate capture_doc
desktop_ui doctor_ui versions note_search office_pdf office_current vdd translation_draft scan_table table_ui cell_review table_review scan_reader word_reader word_visibility word_layout codex_translate""".split()
docs="README.md README.en.md USER_GUIDE.zh-CN.md THIRD_PARTY_NOTICES.md 思源接口.md".split()
source="""BUILD.md verify_distribution.py .github/workflows/windows.yml ci.ps1 Cargo.toml Cargo.lock build.rs verify.ps1 verify_current.py verify_siyuan.py verify_result_share.py verify_explorer.py verify_word_basic.py verify_mobi.py package.py portable_basic.py portable_offline.py portable_rightclick.py profile_portable.py ROADMAP.md
.gitignore requirements-ci.txt audit_notices.py rust_notices.py verify_portable_siyuan.py verify_default_shortcuts.py verify_banner.py verify_history_capacity.py BannerFixture.cs
translation/NOTICE.md verify_web_selection.py verify_web_controls.py verify_capture_doc.py verify_capture_review.py verify_capture_collection.py verify_pin_collection.py verify_selection_editor.py verify_richedit.ps1 verify_word_selection.py verify_excel_selection.py verify_excel_recalc.py verify_slide_selection.py verify_glossary.py verify_slide_fit.py
verify_share_word_packages.py verify_word_isolation.py verify_office_isolation.py verify_office_startup.py verify_collection_offline.py verify_cache_sessions.py verify_browser_scroll.py verify_gif_cancel.py verify_everything.py verify_panel.py verify_domain.py verify_theme.py verify_runtime_repair.py verify_portable_harness.py
verify_memory.py verify_offline_browser.py verify_settings_transfer.py verify_private_transfer.py verify_office_render.py verify_office_roundtrip.py verify_scan_siyuan.py portable_personal.py portable_compact.py verify_compact.py verify_personal_documents.py verify_personal_release.py verify_personal_window.py verify_personal_move.py verify_personal_files.py make_move_check.py""".split()

runtime.append("app_audio")
runtime.extend(["capture_translate", "overlay"])
source.extend(["bundle_editor.py", "build_editions.py", "CONTRIBUTING.md", "docs/edit.gif"])
source.extend(["audit_python.py","docs/python-dependencies.zh-CN.md"])
source.extend(["optional-wheels.json","verify_extensions.py"])
source.append("verify_capture_translate.py")
source.append("verify_translate_overlay.py")
source.append("verify_personal_audio.py")
source.append("verify_audio_isolation.py")
source.append("verify_output_switch.py")
source.append("verify_compact_pdf.py")
source.extend(["compact-instructions.txt","compact-dependencies.json"])
source.append("verify_pin_restore.py")
source.extend(["verify_monitor_transitions.py", "verify_preview_response.py", "verify_recording_receipt.py"])
source.extend(["audio/Cargo.toml","audio/Cargo.lock","audio/src/main.rs","audio/src/recorder.rs","verify_offline_boundary.py"])
source.extend("editor/" + name for name in (
    "build.ps1", "Editor.cs", "page.html", "editor.js", "presets.js", "package.json", "package-lock.json"
))

def audit_archive(path):
    roots=(Path.home(), app)
    patterns={variant.lower().encode(enc) for root in roots
              for variant in (str(root),root.as_posix(),str(root).replace("\\","\\\\"))
              for enc in ("utf-8","utf-16-le")}
    private=(".dpapi",".fdhist",".fdpin",".fdshots",".log",".env")
    with zipfile.ZipFile(path) as z:
        seen=set()
        for item in z.infolist():
            name=item.filename.lower()
            # zipfile can extract these, but zipimport rejects empty DEFLATE streams.
            if item.compress_type==8 and not item.compress_size:
                raise ValueError("Missing DEFLATE stream: "+name)
            if (name in seen or name.endswith(private) or Path(name).name in {
                    "layout.tsv","pins.tsv","hotkeys.tsv","flowdeck-settings.json","history-v1.bin"}
                    or name.startswith(("shortcuts/","layout-backups/","historylab/"))
                    or Path(name).is_absolute() or ".." in Path(name).parts):
                raise ValueError("Unexpected archive member: "+name)
            seen.add(name)
            with z.open(item) as src:
                tail=b""
                while chunk:=src.read(1024*1024):
                    data=tail+chunk.lower()
                    if any(term in data for term in patterns):
                        raise ValueError("Local build path in "+name+"; rebuild via verify.ps1")
                    tail=data[-max(map(len,patterns)):]
    print("Checked local paths and private filenames:",path.name)

def csharp_compiler():
    base=os.environ.get("ProgramFiles(x86)")
    locator=Path(base)/"Microsoft Visual Studio/Installer/vswhere.exe" if base else None
    if locator and locator.is_file():
        result=subprocess.run([locator,"-latest","-products","*","-utf8","-find",
                               r"MSBuild\**\Roslyn\csc.exe"],capture_output=True,timeout=20)
        for line in result.stdout.decode("utf-8-sig").splitlines():
            compiler=Path(line.strip())
            if compiler.is_absolute() and compiler.is_file():
                return [compiler,"/deterministic+","/noconfig","/nostdlib+",
                        *["/r:"+str(Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319"/dll)
                          for dll in ("mscorlib.dll","System.dll","System.Core.dll")]]
    print("Legacy .NET compiler: helper binaries may differ between builds.")
    return [Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"]


def build_banner(output,source="FeishuBanner"):
    net=Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319"
    refs=["/r:"+str(net/"WPF"/(name+".dll")) for name in ("UIAutomationClient","UIAutomationTypes","WindowsBase")]
    subprocess.run([*csharp_compiler(),"/nologo","/codepage:65001","/optimize+","/target:winexe",
                    "/out:"+str(output),*refs,str(app/"src"/(source+".cs"))],check=True)
    if source=="FeishuBanner":
        subprocess.run([str(output),"--test"],check=True,timeout=10)
    elif subprocess.run([str(output),"0","0"],timeout=10).returncode!=2:
        raise ValueError("invalid browser handle accepted")

def verify(folder):
    code="""import sys, os
sys.path.insert(0,'src')
for name in sys.argv[1:]: __import__(name)
import notes_ui as n
for mode in ['setup','visuals','tree','pdf=2','pdf=3','pdf=4','pdf=5','pdf=6','pdf=9','translate','convert','layout=-1','rename','portable','display','feishu','doctor']:
    w=n.Window()
    w.root.withdraw()
    w.start(mode)
    w.root.update_idletasks()
    assert w.root.winfo_reqwidth()>350,mode
    while w.busy:
        w.root.update()
        w.root.after(10)
    w.close()
    del w
    import gc
    gc.collect()
print('Checked helper windows')
"""
    env=dict(os.environ, LOCALAPPDATA=str(folder/'sandbox'))
    subprocess.run([sys.executable,'-E','-P','-B','-X','utf8','-c',code,*runtime],cwd=folder,env=env,check=True,timeout=50)
    subprocess.run([str(folder/'FlowDeck.exe'),'--snapshot','panel'],cwd=folder,env=env,timeout=25,check=True)
    with (folder/'panel.bmp').open('rb') as f:
        if f.read(2)!=b'BM':raise ValueError('snapshot failed')
    verify_pages(folder,env)

def verify_pages(folder,env):
    """Check the extracted editor's format against the shipped renderer, not just the parser."""
    from PIL import Image,ImageChops
    code="""import sys,os
from pathlib import Path
sys.path.insert(0,'src')
import layout_ui as l, portable_ui as p
root=Path(os.environ['LOCALAPPDATA'])/'FlowDeck'
root.mkdir(exist_ok=True,parents=True)
pages,groups=l.decode_layout(None)
pages.extend([('extra'+str(i),'自定义'+str(i)) for i in range(3,13)])
groups.extend([[] for _ in range(10)])
groups[-1].append(groups[1].pop(0))
groups[0]=groups[0][:1]
data=l.encode_layout(pages,groups)
path=root/'layout.tsv'
path.write_bytes(data)
_,saved=p.current(path)
p.export_package(root/'sample.json',saved,[])
restored,_=p.load_package(root/'sample.json')
assert l.encode_layout(restored.pages,restored)==data
"""
    subprocess.run([sys.executable,'-E','-P','-B','-X','utf8','-c',code],cwd=folder,env=env,check=True,timeout=15)
    def render(page):
        subprocess.run([str(folder/'FlowDeck.exe'),'--snapshot','dynamic','96',str(page)],
                       cwd=folder,env=env,timeout=15,check=True)
        with Image.open(folder/'dynamic.bmp') as im:return im.convert("RGB")
    first,empty,last=map(render,(0,4,11))
    def different(a,b,box):
        return ImageChops.difference(a.crop(box),b.crop(box)).getbbox() is not None
    fixed=(0,0,400,224)
    bottom=(0,256,400,498)
    with Image.open(folder/'panel.bmp') as default:
        assert different(first,default.convert("RGB"),fixed)
    assert not different(first,last,fixed) and not different(first,empty,fixed)
    assert different(last,empty,bottom) and different(first,last,bottom)
    assert empty.crop(bottom).getextrema()==((255,255),)*3
    print("Checked portable layout and pages 1, 5, 12")

def grid_art(exe,stage):
    """Reuse the actual panel renderer for editor icons, with a synthetic layout."""
    from PIL import Image,ImageChops
    env=dict(os.environ,LOCALAPPDATA=str(stage),TEMP=str(stage),TMP=str(stage))
    pages=[]
    for page in range(2):
        subprocess.run([str(exe.resolve()),"--snapshot","default","96",str(page)],cwd=stage,env=env,timeout=15,check=True)
        with Image.open(stage/"default.bmp") as img:
            pages.append(img.convert("RGB"))
            for i in range(28):
                x,y=56+i%4*96,61+i//4*60+(32 if i>=12 else 0)
                occupied=img.crop((x-13,y-13,x+13,y+13)).getextrema()[0][0]<250
                if occupied!=(i<7 or 12<=i<17):raise ValueError(f"Unexpected default slot {page}/{i}")
    diff=ImageChops.difference(*pages)
    if diff.getbbox():
        raise ValueError("The single default page must not change on paging")
    code="""import sys
sys.path.insert(0,'src')
import layout_ui as l
from pathlib import Path
rows=[(name,name,name) for name in l.BUILTIN]
root=Path(sys.argv[1])/'FlowDeck'
root.mkdir(exist_ok=True)
(root/'layout.tsv').write_bytes(l.encode_layout(l.DEFAULT_PAGES,[rows[:12],rows[12:],[]]))
print(len(rows))"""
    count=int(subprocess.check_output([sys.executable,"-E","-P","-B","-c",code,str(stage)],cwd=app,env=env))
    subprocess.run([str(exe.resolve()),"--snapshot","icons","96","0"],cwd=stage,env=env,timeout=15,check=True)
    with Image.open(stage/"icons.bmp") as image:
        strip=Image.new("RGBA",(count*26,26))
        for i in range(count):
            x,y=56+i%4*96,61+i//4*60+(32 if i>=12 else 0)
            icon=image.crop((x-13,y-13,x+13,y+13)).convert("RGBA")
            if icon.getextrema()[0][0]==255:raise ValueError(f"Missing editor icon {i}")
            for v in range(26):
                for u in range(26):
                    if icon.getpixel((u,v))[:3]==(255,255,255):icon.putpixel((u,v),(0,0,0,0))
            strip.paste(icon,(i*26,0))
        strip.save(stage/"grid.png")

def add_member(archive,name,data,*,compresslevel=5):
    # Avoid recording the local build clock or source checkout mtimes.
    info=zipfile.ZipInfo(Path(name).as_posix(),date_time=(1980,1,1,0,0,0))
    archive.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=compresslevel)


def add_models(z, root):
    files=['MODEL.md','NOTICE.md','SENTENCEPIECE-LICENSE.txt','zh-en/README.md',
           'sentencepiece/__init__.py','sentencepiece/_version.py',
           'sentencepiece/sentencepiece_model_pb2.py','sentencepiece/sentencepiece_pb2.py',
           'sentencepiece/_sentencepiece.cp313-win_amd64.pyd',
           'sentencepiece.libs/msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll',
           'sentencepiece.libs/vcomp140-f96f3a14d88d8846f31f3ab38a490304.dll']
    files.extend('sentencepiece/package_data/'+name+'.bin' for name in ('nfkc','nfkc_cf','nmt_nfkc','nmt_nfkc_cf'))
    for folder in ('','zh-en/'):
        files.extend(folder+name for name in ('metadata.json','sentencepiece.model','model/config.json',
                                             'model/model.bin','model/shared_vocabulary.json'))
    for name in files:
        path=root/name
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError('Missing or invalid translation asset: '+name)
        z.write(path,'translation/'+name)

def check_embedded_overlay(binary):
    # capture.rs passes include_str!("overlay.py") to the local interpreter.
    script=Path(__file__).with_name("src").joinpath("overlay.py").read_bytes()
    if not script or script not in binary:
        raise ValueError("Embedded overlay.py differs from source. Rebuild FlowDeck.exe before packaging.")


def build(exe, output, models=False, both_targets=False):
    import rust_notices
    if not exe.is_file():raise FileNotFoundError(exe)
    check_embedded_overlay(exe.read_bytes())
    output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage=Path(tmp)
        host=subprocess.check_output(["rustc","-vV"],encoding="utf8")
        msvc="host: x86_64-pc-windows-msvc" in host.splitlines()
        if both_targets:
            targets=rust_notices.TARGETS
        else:
            targets=[t for t in rust_notices.TARGETS if "host: "+t in host.splitlines()]
            if not targets:raise ValueError("Expected Windows x64 Rust toolchain")
        notices=rust_notices.build(stage,targets)
        grid_art(exe,stage)
        build_banner(stage/'FeishuBanner.exe')
        build_banner(stage/'WebSelection.exe','WebSelection')
        flags=os.environ.get("CARGO_ENCODED_RUSTFLAGS","").split(chr(31))
        flags=[f for f in flags if f] or os.environ.get("RUSTFLAGS","").split()
        for prefix in (Path.home(),app,stage,Path(os.environ.get("CARGO_HOME",Path.home()/".cargo"))):
            for value in {str(prefix),prefix.as_posix()}:
                flags.append(f"--remap-path-prefix={value}=/flowdeck")
        subprocess.run(["cargo","rustc","--release","--locked","--offline","--manifest-path",
                        str(app/"audio/Cargo.toml"),"--target-dir",str(stage/"audio"),
                        *(["--","-C","target-feature=+crt-static"] if msvc else [])],
                       env=dict(os.environ,CARGO_ENCODED_RUSTFLAGS=chr(31).join(flags)),check=True)
        helper=(stage/"audio/release/flowdeck-audio.exe").read_bytes()
        if msvc and any(name in helper.lower() for name in (b'vcruntime140',b'msvcp140')):
            raise ValueError("Unexpected C++ runtime dependency in recording helper")
        for suffix in ('','-source'):
            archive=stage/('FlowDeck-Connect'+suffix+'.zip')
            files=[app/d for d in docs]
            files.extend([app/'LICENSE',app/'src'/'epub2mobi.LICENSE',app/'MadeWithSlint-logo-whitebg.png'])
            if suffix:
                files.extend([app/'CTranslate2-4.8.2.LICENSE',app/'.gitattributes',app/'audit_release.py'])
                files.extend(app/f for f in source)
                files.extend(rust_notices.EXTRA/f for f in [".gitattributes","upstream.json",*rust_notices.upstream()])
                for sub,exts in [('src',{'.rs','.py','.slint','.cs','.ps1'}),('icons',{'.svg','.png','.ico'})]:
                    files.extend(p for p in (app/sub).rglob('*') if p.suffix in exts)
            else:
                files.extend(app/'src'/(f+'.py') for f in runtime)
            with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
                add_member(z,"src/grid.png",(stage/"grid.png").read_bytes())
                add_member(z,notices.name,notices.read_bytes())
                if not suffix:
                    add_member(z,'FlowDeck.exe',exe.read_bytes())
                    add_member(z,'tools/flowdeck-audio.exe',helper)
                    for name in ('FeishuBanner.exe','WebSelection.exe'):
                        add_member(z,name,(stage/name).read_bytes())
                for p in sorted(files,key=lambda p:p.relative_to(app).as_posix()):
                    add_member(z,p.relative_to(app),p.read_bytes())
            with zipfile.ZipFile(archive) as z:
                for notice in ('LICENSE','src/epub2mobi.LICENSE',notices.name):
                    original=notices if notice==notices.name else app/notice
                    if z.read(notice)!=original.read_bytes():
                        raise ValueError(f"License mismatch: {notice}")
                if suffix:
                    # Keep the explicit allowlist. Flag missing checks without bundling local files automatically.
                    checks={p.name for pattern in ('verify*.py','verify*.ps1') for p in app.glob(pattern) if p.is_file()}
                    missing=checks.difference(z.namelist())
                    if missing:raise ValueError(f"Review omitted verification scripts: {sorted(missing)}")
                bad=z.testzip()
                if bad:raise ValueError(bad)
                if not suffix:
                    if z.read('FlowDeck.exe')!=exe.read_bytes():raise ValueError('binary mismatch')
                    folder=stage/'跨目录运行'
                    z.extractall(folder)
                    verify(folder)
            print(archive.name,archive.stat().st_size)
        def verify_translation(folder_path):
            # Exercise the same OCR/translation script embedded in the tray EXE.
            sample=os.environ.get("FLOWDECK_TRANSLATION_SAMPLE")
            if sample:
                from PIL import Image
                image=Image.open(sample).convert("RGBA")
                original=image.tobytes("raw","BGRA")
                code=(app/"src/overlay.py").read_text(encoding="utf-8")
                pixels=subprocess.run([sys.executable,"-E","-P","-B","-c",code,
                    str(folder_path/"translation"),"en-zh","replace"],input=Path(sample).read_bytes(),
                    stdout=subprocess.PIPE,cwd=folder_path,check=True,timeout=90).stdout
                if len(pixels)!=len(original) or pixels==original:raise ValueError("inline translation failed")
                print("Translated sample in Unicode directory")
                code="""import sys,threading
from pathlib import Path
from unittest.mock import patch
import docx,pymupdf
sys.path.insert(0,'src')
import translate_ui as ui
with pymupdf.open() as source:
    page=source.new_page(width=540,height=180)
    page.insert_text((32,64),'Open the file.',fontsize=30)
    page.insert_text((32,125),'Read 12.5 mg',fontsize=28)
    page.get_pixmap(matrix=pymupdf.Matrix(2,2)).save('sample.png')
with patch.object(ui,'_exchange',return_value=None),patch.object(ui.harness,'translate',side_effect=AssertionError):
    info=ui._process('sample.png','bilingual.docx','local',ui.local_translate.model_id('zh'),'zh',threading.Event(),bilingual=True)
doc=docx.Document('bilingual.docx')
text=''.join(p.text for p in doc.paragraphs)
assert len(doc.inline_shapes)==1 and '文件' in text and 'Open the file' in text and '12.5 mg' in text and info['pairs']>=1
"""
                subprocess.run([sys.executable,"-E","-P","-B","-X","utf8","-c",code],
                               cwd=folder_path,check=True,timeout=90)
                print("Checked packaged offline OCR and bilingual DOCX")
        if models:
            archive=stage/'FlowDeck-Models.zip'
            with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
                add_models(z,app/'translation')
            with zipfile.ZipFile(archive) as z:
                if z.testzip():raise ValueError('model archive failed')
                z.extractall(folder_path:=stage/'跨目录运行')
            subprocess.run([sys.executable,'-E','-P','-B','-X','utf8','-c',
                "import sys,threading;sys.path.insert(0,'src');import local_translate as l; assert all(l.translate([dict(id='b1',text=t)],lang,threading.Event())[0]['text']!=t for t,lang in [('Open the file.','zh'),('请选择一个文件夹。','en')])"],
                cwd=folder_path,check=True,timeout=60)
            verify_translation(folder_path)
            print(archive.name,archive.stat().st_size)
        for archive in stage.glob('*.zip'):
            audit_archive(archive)
        for archive in stage.glob('*.zip'):
            archive.replace(output/archive.name)

def refresh_candidates(output,msvc,*,editions=("Basic","Basic-MSVC","OCR","Documents","Offline")):
    """Refresh only the shared Connect layer of existing, trusted local builds."""
    import shutil
    from audit_notices import inventory
    if not set(editions).issubset({"Basic","Basic-MSVC","OCR","Documents","Offline"}):
        raise ValueError("Unexpected edition")
    core=output/"FlowDeck-Connect.zip"
    audit_archive(core)
    with zipfile.ZipFile(core) as base, tempfile.TemporaryDirectory(dir=output) as temp:
        common=set(base.namelist())
        core_msvc=base.read("FlowDeck.exe")==msvc.read_bytes()
        pending=[]
        for edition in editions:
            archive=output/f"FlowDeck-{edition}.zip"
            target=Path(temp)/archive.name
            with zipfile.ZipFile(archive) as old:
                # These files were added to the shared layer after the first builds.
                added={"LICENSE","FlowDeck-Rust-notices.zip","src/text_flow.py","src/ui_theme.py","src/versions.py","src/video_record.py"}
                if not (common-added).issubset(old.namelist()):
                    raise ValueError(f"{edition} has a different core manifest. Rebuild the edition.")
                extras=[i for i in old.infolist() if i.filename not in common]
                if any(not i.filename.startswith(("runtime/","ocr/","translation/"))
                       and i.filename!="文档版说明.txt" for i in extras):
                    raise ValueError(f"{edition} has unexpected extra files")
                shutil.copyfile(core,target)
                if edition=="Basic-MSVC":
                    with zipfile.ZipFile(target,"w",compression=zipfile.ZIP_DEFLATED) as z:
                        for name in base.namelist():
                            add_member(z,name,msvc.read_bytes() if name=="FlowDeck.exe" else base.read(name))
                with zipfile.ZipFile(target,"a",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
                    for info in extras:
                        with old.open(info) as src,z.open(info.filename,"w") as dest:
                            shutil.copyfileobj(src,dest)
            audit_archive(target)
            with zipfile.ZipFile(target) as z:
                if z.read("FlowDeck.exe")!=(msvc.read_bytes() if edition=="Basic-MSVC" else base.read("FlowDeck.exe")):
                    raise ValueError("Executable mismatch")
                for i in extras:
                    if z.getinfo(i.filename).CRC!=i.CRC:raise ValueError(i.filename)
                inventory(z,edition,core_msvc=core_msvc)
            pending.append((target,archive))
        for target,archive in pending:target.replace(archive)

if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--exe',type=Path,default=app/'FlowDeck.exe')
    args.add_argument('--output',type=Path,default=app.parent)
    args.add_argument('--models',action='store_true')
    args.add_argument('--refresh-msvc',type=Path,help="Refresh five existing runtime ZIPs using this remapped MSVC build for Basic-MSVC")
    opts=args.parse_args()
    build(opts.exe.resolve(),opts.output.resolve(),opts.models,both_targets=bool(opts.refresh_msvc))
    if opts.refresh_msvc:refresh_candidates(opts.output.resolve(),opts.refresh_msvc.resolve())
