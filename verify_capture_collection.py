"""Exercise the Rust capture-to-note pipe with synthetic pixels and a loopback notebook."""
import base64
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parent/"src"))
from test_siyuan import Test,BOOK

DRIVER="""
    import traceback,time
    try:
        assert mode=="quick_image"
        assert data==Path("expected.png").read_bytes()
        assert sy.config_path().resolve().is_relative_to(Path.cwd()/"profile")
        sy.configure("http://127.0.0.1:"+os.environ["FD_NOTE_FIXTURE"],"dummy-key",os.environ["FD_NOTE_BOOK"])
        ui.root.withdraw()
        ui.start(mode,data,arg)
        assert ui.collection_source=="截图选区"
        def click(name):
            choices={b.cget("text"):b for b in ui.buttons}
            assert name in choices,(list(choices),ui.msg.get())
            choices[name].invoke()
            deadline=time.monotonic()+10
            while ui.busy:
                ui.root.update()
                assert time.monotonic()<deadline
                time.sleep(.01)
        click("新建并导出…")
        if os.environ.get("FD_DROP_UPLOAD"):
            assert [b.cget("text") for b in ui.buttons]==["另存副本","关闭"]
            filedialog.asksaveasfilename=lambda **kw:str(Path.cwd()/"backup.png")
            click("另存副本")
            assert Path("backup.png").read_bytes()==data
        else:
            click("检查网页")
            filedialog.asksaveasfilename=lambda **kw:str(Path.cwd()/"shared.html")
            click("另存 HTML")
            assert Path("shared.html").exists(),ui.msg.get()
        ui.close()
    except Exception:
        Path("failed").write_text(traceback.format_exc(),encoding="utf8")
    finally:
        Path("finished").touch()
    sys.exit(0)
"""

def verify(binary,archive,drop=False):
    case=Test()
    case.setUp()
    try:
        case.s.uploaded_files={}
        case.s.drop_upload=drop
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            with ZipFile(archive) as z:z.extractall(root)
            script=root/"src/notes_ui.py"
            code=script.read_text("utf8")
            anchor="    ui.start(mode,data,arg)"
            assert code.count(anchor)==1
            script.write_text(code.replace(anchor,DRIVER),encoding="utf8")
            test=root/"test.exe"
            shutil.copyfile(binary,test)
            (root/"capture-test.marker").touch()
            env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
            env.update(PATH=str(Path(env["SystemRoot"])/"System32"),LOCALAPPDATA=str(root/"profile"),
                       APPDATA=str(root/"profile"),FD_NOTE_FIXTURE=str(case.s.server_port),FD_NOTE_BOOK=BOOK)
            if drop:env["FD_DROP_UPLOAD"]="1"
            subprocess.run([test,"--exact","capture::collect_annotated_selection","--ignored","--nocapture"],
                           cwd=root,env=env,check=True,timeout=50)
            if (root/"failed").exists():raise AssertionError((root/"failed").read_text("utf8"))
            if drop:
                assert case.s.calls==["asset/upload"],case.s.calls
                assert (root/"expected.png").read_bytes() in case.s.upload
                assert (root/"expected.png").read_bytes()==(root/"backup.png").read_bytes()
                assert not (root/"shared.html").exists()
                print("PASS",archive.name,"interrupted upload -> annotated backup only")
                return
            assert case.s.calls==["asset/upload","filetree/createDocWithMd"],case.s.calls
            [(asset,png)]=case.s.uploaded_files.items()
            assert case.s.content=="![FlowDeck]("+asset+")"
            assert png==(root/"expected.png").read_bytes()
            html=(root/"shared.html").read_text("utf8")
            [blob]=re.findall('src="data:image/png;base64,([^"]+)"',html)
            with Image.open(io.BytesIO(png)) as expected,Image.open(io.BytesIO(base64.b64decode(blob))) as actual:
                assert expected.size==actual.size
                assert expected.convert("RGBA").tobytes()==actual.convert("RGBA").tobytes()
                assert actual.convert("RGB").getpixel((400-52,100-35))==(24,52,88)
                print("PASS",archive.name,expected.size,"annotated selection -> upload -> offline HTML")
    finally:
        case.tearDown()

if __name__=="__main__":
    for drop in (False,True):
        verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),drop)
