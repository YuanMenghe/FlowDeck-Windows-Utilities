"""Run the Windows pin hotkey against a disposable helper with no live credentials."""
from pathlib import Path
import os,shutil,subprocess,sys,tempfile
from zipfile import ZipFile

DRIVER="""
    import traceback
    try:
        from unittest.mock import Mock,patch
        assert mode=="image" and data==Path("expected.png").read_bytes()
        ui.root.withdraw()
        client=Mock(quick=True,favorite=None,notebook="temporary")
        client.u.geturl.return_value="http://127.0.0.1"
        client.save_image_bytes.return_value={"id":"fixture"}
        with patch.object(sy.Client,"from_config",return_value=client):
            ui.start(mode,data,arg)
        assert ui.collection_source=="贴图" and not ui.busy
        client.save_image_bytes.assert_not_called()
        ui.buttons[0].invoke()
        while ui.busy:
            ui.root.update()
            ui.root.after(15)
        client.save_image_bytes.assert_called_once_with(data)
    except Exception:
        Path("failed").write_text(traceback.format_exc(),encoding="utf8")
    finally:
        ui.root.destroy()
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
        (root/"pin-test.marker").touch()
        test=root/"test.exe"
        shutil.copyfile(binary,test)
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),LOCALAPPDATA=str(root/"sandbox"),APPDATA=str(root/"sandbox"))
        subprocess.run([test,"--exact","pin::tests::pin_collection_pipe","--ignored","--nocapture"],cwd=root,env=env,check=True,timeout=60)
        if (root/"failed").exists():raise AssertionError((root/"failed").read_text(encoding="utf8"))
        assert (root/"finished").exists()
        print("PASS annotated long pin -> Ctrl+N -> bundled preview -> confirmed mock save")

if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
