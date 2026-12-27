"""Build and check a local Windows x64 bundle from a verified Offline package."""
import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from package import audit_archive

DIST = "pyaudiowpatch-0.2.12.9.dist-info"
AUDIO = ("_portaudiowpatch.cp313-win_amd64.pyd", "pyaudiowpatch/__init__.py",
         "pyaudiowpatch/__main__.py", DIST+"/METADATA", DIST+"/WHEEL",
         DIST+"/licenses/LICENSE.txt", DIST+"/top_level.txt")
GUIDE = """FlowDeck 个人换机包 · Windows x64
完整解压到可写目录，运行 FlowDeck.exe。请勿在压缩包内直接启动。
中键打开动作盘，左键点击托盘图标查看剪贴历史。截图默认 F1，冲突时在托盘查看快捷键。
录屏请框选未标注区域，更多 → 录制 MP4。系统声音和麦克风默认关闭。
本包已附 FFmpeg 和 PyAudioWPatch，无需执行通用说明里的录音组件安装步骤。
默认只录选区。可选择整屏录制选区中心所在的显示器，最高支持 4K 像素总量。
跟随窗口时请从下拉框选择目标。窗口移动后仍录制它，缩放时保持原视频尺寸并补黑边。
关闭、最小化或返回全黑画面时会停止并保存已录部分。部分硬件加速窗口可能无法正常录制。
请将控制窗口移出录制范围或最小化。系统声音会录入默认输出设备的全部声音。

换机前在旧电脑导出配置与置顶规则，到新电脑导入。剪贴历史、截图、贴图请按需另选。
这个压缩包不含上述个人数据、思源凭据、AI 密钥或登录状态。思源连接要在新电脑重新设置。
Office、Everything、飞书、虚拟显示驱动、第三方 AI 命令行工具仍依赖目标电脑。
自用整合包，请勿作为公开发行包上传。FFmpeg 说明和许可见 tools，录音组件许可见 runtime 下的 dist-info。
"""


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def audio_files(folder):
    with (folder/DIST/"RECORD").open(encoding="utf8",newline="") as f:
        records={name:(checksum,size) for name,checksum,size in csv.reader(f)}
    for name in AUDIO:
        data=(folder/name).read_bytes()
        checksum=base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        if records[name]!=("sha256="+checksum,str(len(data))):
            raise ValueError("Audio package mismatch: "+name)
        yield "runtime/"+name,data


# The child can see only the extracted environment. No audio stream or screen is opened.
CHECK = r"""
import sys, threading, wave, subprocess
from pathlib import Path
base = Path.cwd()
sys.path.insert(0,str(base/'src'))
import video_record as v, pyaudiowpatch, _portaudiowpatch, notes_ui
from PIL import Image
for obj in (v, pyaudiowpatch, _portaudiowpatch, notes_ui, Image):
    assert Path(obj.__file__).resolve().is_relative_to(base)
assert Path(v.encoder()) == base/'tools/ffmpeg.exe'
ui=notes_ui.Window()
ui.root.withdraw()
try:
    ui.start('video=-321,12,321,121')
    assert len(ui.buttons)==3
finally:
    ui.root.destroy()
class Silent:
    def __init__(self, path):
        self.path=path
        self.stream=self
    def start_stream(self):
        with wave.open(str(self.path),'wb') as dst:
            dst.setparams((1,2,48000,0,'NONE',''))
            dst.writeframes(bytes(96000))
    def finish(self): pass
opened=[]
def tracks(stack,folder,system,mic,*,names):
    opened.append((system,mic,names))
    return [Silent(folder/(name+'.wav')) for name in names]
stop=threading.Event()
count=0
def image(box):
    global count
    count+=1
    if count==8:stop.set()
    return Image.new('RGB',(321,121),(10,100,120))
target=base/'样本.mp4'
v.record(v.rectangle('-321,12,321,121'),target,True,True,stop,threading.Event(),image,tracks)
assert opened==[(True,False,('system',)),(False,True,('microphone',))],opened
assert target.stat().st_size>0
subprocess.run([v.encoder(),'-v','error','-xerror','-i',target,'-map','0:v:0','-map','0:a:0',
                '-f','null','-'],check=True,timeout=30,creationflags=v.HIDDEN)
target.unlink()
display=v.screen_at((0,0,2,2))
assert display
x,y,r,b=display[1]
if (r-x)*(b-y)<=3840*2160 and max(r-x,b-y)<=8192:
    stop.clear()
    def synthetic(bounds):
        assert bounds==display[1]
        stop.set()
        return Image.new('RGB',(r-x,b-y),(30,80,120))
    v.record(display[1],target,False,False,stop,threading.Event(),synthetic,screen=display)
    raw=subprocess.check_output([v.encoder(),'-v','error','-xerror','-i',target,'-frames:v','1',
        '-pix_fmt','rgb24','-f','rawvideo','-'],timeout=30,creationflags=v.HIDDEN)
    assert len(raw)==((r-x+1)//2*2)*((b-y+1)//2*2)*3
    target.unlink()
assert not list(base.glob('.flowdeck-*'))
"""


def verify(archive, root, *, extra_check="", offline=True):
    from profile_portable import measure
    audit_archive(archive)
    with ZipFile(archive) as z:
        size=sum(item.file_size for item in z.infolist())
        z.extractall(root)
    env={key:os.environ[key] for key in ("SystemRoot","WINDIR","COMSPEC","TMP","TEMP")}
    profile=root/"test-profile"
    profile.mkdir()
    env.update(PATH=str(Path(env["SystemRoot"])/"System32"),
               LOCALAPPDATA=str(profile),APPDATA=str(profile))
    subprocess.run([root/"runtime/python.exe","-I","-B","-X","utf8","-c",CHECK+extra_check],
                   cwd=root,env=env,check=True,timeout=90)
    print("PASS isolated MP4 configuration, two silent inputs, audio/video decode")
    return dict(archive_bytes=archive.stat().st_size, expanded_bytes=size,
                sha256=digest(archive), video="synthetic frames and two silent inputs",
                profile=measure(root,offline))


def consolidate(base, expected, patch, patch_digest, out, *, audio_update=False):
    """Rebuild a personal ZIP from pinned local inputs, without any user profile."""
    if out.suffix.lower()!=".zip" or out.exists() or out.with_suffix(".json").exists():
        raise FileExistsError("Choose a new output name")
    allowed={"FlowDeck.exe","LICENSE","FlowDeck-Rust-notices.zip",
             "src/doctor_ui.py","src/local_translate.py","src/translate_ui.py"}
    additions=set()
    if audio_update:
        additions={"src/app_audio.py","tools/flowdeck-audio.exe"}
        allowed=additions|{"FlowDeck.exe","src/grid.png","src/video_record.py","src/layout_ui.py"}
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp=Path(folder)
        archive=temp/out.name
        with base.open("rb") as a, patch.open("rb") as b:
            for stream, pinned in ((a,expected),(b,patch_digest)):
                if hashlib.file_digest(stream,"sha256").hexdigest()!=pinned:
                    raise ValueError("Unexpected input digest")
                stream.seek(0)
            with ZipFile(a) as src, ZipFile(b) as update:
                names=src.namelist()+sorted(additions)
                if (len({n.casefold() for n in names})!=len(names)
                        or set(update.namelist())!=allowed or len(update.namelist())!=len(allowed)
                        or not allowed.issubset(names)):
                    raise ValueError("Review changed archive layout")
                for n in allowed.intersection(("LICENSE","FlowDeck-Rust-notices.zip")):
                    if update.read(n)!=src.read(n):
                        raise ValueError("Notice changed")
                with ZipFile(archive,"w",compression=ZIP_DEFLATED,compresslevel=5) as dst:
                    for name in names:
                        origin=update if name in allowed else src
                        with origin.open(name) as reader,dst.open(name,"w") as writer:
                            shutil.copyfileobj(reader,writer,1024*1024)
                with ZipFile(archive) as rebuilt:
                    if rebuilt.namelist()!=names:
                        raise ValueError("Package layout mismatch")
                    for name in names:
                        origin=update if name in allowed else src
                        with origin.open(name) as left,rebuilt.open(name) as right:
                            if hashlib.file_digest(left,"sha256").digest()!=hashlib.file_digest(right,"sha256").digest():
                                raise ValueError("Unexpected content: "+name)
        probe="""
import app_audio, layout_ui
assert app_audio.HELPER.is_file()
assert '录音' in layout_ui.DEFAULT[0]
subprocess.run([str(app_audio.HELPER),'--probe-self'],check=True,timeout=15)
""" if audio_update else ""
        result=verify(archive,temp/"换机验证 新目录",extra_check=probe)
        result.update(base_sha256=expected,patch_sha256=patch_digest,verified_members=len(names))
        report=archive.with_suffix(".json")
        report.write_text(json.dumps(result,indent=2),encoding="utf8")
        archive.rename(out)
        report.rename(out.with_suffix(".json"))
        print(json.dumps(result,indent=2))


def add_media(z,ffmpeg,audio):
    z.write(ffmpeg/"bin/ffmpeg.exe","tools/ffmpeg.exe")
    z.write(ffmpeg/"LICENSE","tools/FFmpeg-LICENSE.txt")
    z.write(ffmpeg/"README.txt","tools/FFmpeg-README.txt")
    for name,data in audio_files(audio):
        z.writestr(name,data)
    z.writestr("换机说明.txt",GUIDE.encode("utf-8-sig"))


def from_components(exe,wheels,models,ffmpeg,audio,out,*,suite=False):
    """Build directly from local dependencies without any earlier FlowDeck distribution."""
    import package,portable_basic,portable_offline
    from PIL import Image,ImageDraw,ImageFont
    if not __debug__ or os.getenv("PYTHONOPTIMIZE"):
        raise RuntimeError("Assertions required")
    if suite:
        if out.suffix.lower()==".zip" or os.path.lexists(out):
            raise FileExistsError("Choose a new directory for --suite")
    elif out.suffix.lower()!=".zip" or out.exists() or out.with_suffix(".json").exists():
        raise FileExistsError("Choose a new output name")
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp=Path(folder)
        core=temp/"core"
        package.build(exe.resolve(),core)
        archive=temp/("FlowDeck-Personal.zip" if suite else out.name)
        shutil.copyfile(core/"FlowDeck-Connect.zip",archive)
        with ZipFile(archive,"a",compression=ZIP_DEFLATED,compresslevel=5) as z:
            portable_basic.runtime(z,wheels)
            portable_basic.add_ocr(z)
            portable_offline.add_cpp_runtime(z)
            package.add_models(z,models)
            portable_offline.add_runtime(z)
            add_media(z,ffmpeg,audio)
        # Reopen before reading: ZipFile.write can keep Windows separators
        # in orig_filename until the central directory has been parsed.
        with ZipFile(archive,"a",compression=ZIP_DEFLATED,compresslevel=5) as z:
            portable_offline.add_assets(z,"ocr")
            portable_offline.add_assets(z,"translation")
            portable_offline.add_inventory(z,False)
            count=len(z.namelist())
            if len({n.casefold() for n in z.namelist()})!=count:
                raise ValueError("Duplicate archive member")
        print("Assembled",count,"members",flush=True)
        extracted=temp/"独立验证 新目录"
        result=verify(archive,extracted)
        sample=temp/"sample.png"
        image=Image.new("RGB",(760,170),"white")
        font=ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts/arial.ttf"),58)
        ImageDraw.Draw(image).text((40,40),"Open the file.",font=font,fill="black")
        image.save(sample)
        portable_offline.check(extracted,sample=sample)
        result.update(build="local components",exe_sha256=digest(exe),members=count)
        report=archive.with_suffix(".json")
        report.write_text(json.dumps(result,indent=2),encoding="utf8")
        if suite:
            import audit_release, verify_distribution
            release=temp/"release"
            release.mkdir()
            for path in (archive,report,core/"FlowDeck-Connect.zip",core/"FlowDeck-Connect-source.zip"):
                path.rename(release/path.name)
            inventory=verify_distribution.verify(release)
            (release/"distribution.json").write_text(json.dumps(inventory,indent=2),"utf8")
            audit=audit_release.audit(release)
            (release/"notices.json").write_text(json.dumps(audit,ensure_ascii=False,indent=2),"utf8")
            subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("make_move_check.py")),
                            str(release)],check=True)
            release.rename(out)
        else:
            archive.rename(out)
            report.rename(out.with_suffix(".json"))
        print(json.dumps(result,indent=2))


def build(base, expected, ffmpeg, audio, out):
    if out.exists() or out.with_suffix(".json").exists():
        raise FileExistsError("Choose a new output name")
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        temp=Path(folder)
        archive=temp/out.name
        shutil.copyfile(base,archive)
        if digest(archive)!=expected:
            raise ValueError("Offline archive checksum mismatch")
        with ZipFile(archive,"a",compression=ZIP_DEFLATED,compresslevel=5) as z:
            add_media(z,ffmpeg,audio)
        result=verify(archive,temp/"换机验证 新目录")
        result["offline_sha256"]=expected
        report=archive.with_suffix(".json")
        report.write_text(json.dumps(result,indent=2),encoding="utf8")
        archive.rename(out)
        report.rename(out.with_suffix(".json"))
        print(json.dumps(result,indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--base",type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--exe",type=Path)
    parser.add_argument("--wheels",type=Path)
    parser.add_argument("--models",type=Path)
    parser.add_argument("--ffmpeg-root",type=Path)
    parser.add_argument("--audio-runtime",type=Path)
    parser.add_argument("--patch",type=Path,help="Merge the 435 to 439 update into a verified Personal base")
    parser.add_argument("--patch-sha256",help="Expected SHA256 of the local cumulative update")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--suite",action="store_true",
                        help="Build all three archives, reports and move check into a new directory")
    a=parser.parse_args()
    if a.suite or a.exe or a.wheels or a.models:
        if not all((a.exe,a.wheels,a.models,a.ffmpeg_root,a.audio_runtime)) or any(
                (a.base,a.sha256,a.patch,a.patch_sha256)):
            parser.error("Use --exe --wheels --models --ffmpeg-root --audio-runtime together without archives")
        from_components(a.exe,a.wheels,a.models,a.ffmpeg_root,a.audio_runtime,a.out.absolute(),suite=a.suite)
    elif not (a.base and a.sha256):
        parser.error("An archive requires --base and --sha256")
    elif a.patch or a.patch_sha256:
        if not (a.patch and a.patch_sha256) or a.ffmpeg_root or a.audio_runtime:
            parser.error("Use --patch with --patch-sha256 and no media arguments")
        consolidate(a.base,a.sha256,a.patch,a.patch_sha256,a.out.resolve())
    elif a.ffmpeg_root and a.audio_runtime:
        build(a.base,a.sha256,a.ffmpeg_root,a.audio_runtime,a.out.resolve())
    else:
        parser.error("Provide both --ffmpeg-root and --audio-runtime, or a verified patch")
