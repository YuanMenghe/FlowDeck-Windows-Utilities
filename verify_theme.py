"""Use a disposable profile and synthetic history. Never change Windows colors."""
import os,sys,tempfile,subprocess,shutil
from pathlib import Path
from PIL import Image

def verify(binary,output):
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        env=dict(os.environ,LOCALAPPDATA=str(root/"profile"))
        env.pop("FD_THEME_RESTART",None)
        for run in range(2):
            if run:env["FD_THEME_RESTART"]="1"
            result=subprocess.run([binary,"--ignored","--exact","theme::render_modes"],env=env,cwd=root,
                                  stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30)
            if result.returncode or b"1 passed" not in result.stdout:
                raise AssertionError(result.stdout.decode("utf8","replace"))
        for kind in ("panel","history","draft"):
            frames={}
            for mode in ("light","dark","system"):
                file=root/f"{mode}-{kind}.png"
                with Image.open(file) as im:
                    frames[mode]=im.convert("RGB")
                    assert len(im.getcolors(100000) or [])>50
            assert frames["system"].tobytes() in [frames[m].tobytes() for m in ("light","dark")]
            assert frames["dark"].tobytes()!=frames["light"].tobytes()
            assert (root/f"restored-{kind}.png").read_bytes()==(root/f"light-{kind}.png").read_bytes()
            assert (root/f"english-{kind}.png").read_bytes()!=(root/f"light-{kind}.png").read_bytes()
            if output:
                output.mkdir(parents=True,exist_ok=True)
                for mode in ("dark","light","english"):
                    shutil.copyfile(root/f"{mode}-{kind}.png",output/f"{mode}-{kind}.png")
        original=(root/"light-panel.png").read_bytes()
        assert original==(root/"restored-panel.png").read_bytes()
        english=(root/"english-panel.png").read_bytes()
        files=(root/"english-files-panel.png").read_bytes()
        assert len({original,english,files})==3
        if output:
            for mode in ("english","english-files"):
                shutil.copyfile(root/f"{mode}-panel.png",output/f"{mode}-panel.png")
        print("PASS light, dark, system, menus, restart, panel, history and live language change")

if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]) if len(sys.argv)>2 else None)
