"""Test real Rust selection, keyboard dispatch and PNG pipe in a disposable OCR package."""
import os,shutil,tempfile,subprocess,sys
from pathlib import Path
from zipfile import ZipFile
from PIL import Image

# Only replace the dialog and drive Tk controls in the disposable copy.
DRIVER="""
    import traceback
    try:
        assert mode=="capture_doc"
        assert data==Path("expected.png").read_bytes()
        ui.root.withdraw()
        ui.start(mode,data,arg)
        import capture_doc
        box=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Combobox))
        box.set(capture_doc.FORMATS[".md"])
        filedialog.asksaveasfilename=lambda **kw:str(Path.cwd()/"output.md")
        ui.buttons[0].invoke()
        while ui.busy:
            ui.root.update()
            ui.root.after(15)
        assert Path("output.md").is_file(),ui.msg.get()
    except Exception:
        Path("failed").write_text(traceback.format_exc(),encoding="utf8")
    finally:
        Path("finished").touch()
    sys.exit(0)
"""

def verify(binary,archive):
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        with ZipFile(archive) as z:z.extractall(root)
        script=root/"src/notes_ui.py"
        text=script.read_text(encoding="utf8")
        anchor="    ui.start(mode,data,arg)"
        assert text.count(anchor)==1
        script.write_text(text.replace(anchor,DRIVER),encoding="utf8")
        (root/"capture-test.marker").touch()
        test=root/"test.exe"
        shutil.copyfile(binary,test)
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),LOCALAPPDATA=str(root/"sandbox"),APPDATA=str(root/"sandbox"))
        subprocess.run([test,"--exact","capture::export_annotated_selection","--ignored","--nocapture"],cwd=root,env=env,check=True,timeout=85)
        if (root/"failed").exists():raise AssertionError((root/"failed").read_text(encoding="utf8"))
        assert "output_assets/page-001.png" in (root/"output.md").read_text(encoding="utf8")
        with Image.open(root/"expected.png") as expected,Image.open(root/"output_assets/page-001.png") as actual:
            assert expected.size==actual.size
            assert expected.convert("RGB").tobytes()==actual.convert("RGB").tobytes()
        print("PASS annotated crop -> Ctrl+D -> bundled helper -> Markdown image pixel comparison")

if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
