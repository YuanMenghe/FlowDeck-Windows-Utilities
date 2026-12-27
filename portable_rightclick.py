"""Windows integration probe. Instrument only a private copy of the packaged UI."""
import ctypes
import os
from pathlib import Path
import subprocess
import tempfile
import time
import zipfile

import win32gui as gui
import win32process

ROOT = Path(__file__).resolve().parent
HOOK = """
    ui.root.withdraw()
    editor=ui.start(mode,data)
    Path("observed.txt").write_text(
        f"{mode}|{editor.group}|{editor.index}|{editor.alias.get()}",encoding="utf-8")
    editor.alias.delete(0,"end")
    editor.alias.insert(0,"改名测试")
    editor.icon.set("思源笔记")
    editor.commit()
"""


def run():
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    with tempfile.TemporaryDirectory(prefix="fd-panel-") as folder:
        root=Path(folder)
        with zipfile.ZipFile(ROOT.parent/"FlowDeck-Basic.zip") as package:
            package.extractall(root)
        exe=next(root.rglob("FlowDeck.exe"))
        script=exe.parent/"src/notes_ui.py"
        src=script.read_text(encoding="utf-8")
        app,sep,_=src.partition("    ui.start(mode,data,sys.argv[2]")
        assert sep and app.rstrip().endswith('else b""')
        script.write_text('import sys; sys.stderr=open("trace.txt","w",encoding="utf8")\n'+app+HOOK,encoding="utf-8")
        local=root/"isolated-profile"
        env=dict(os.environ,LOCALAPPDATA=str(local),APPDATA=str(local),
                 PATH=str(Path(os.environ["SystemRoot"])/"System32"))
        subprocess.run([exe.parent/"runtime/python.exe","-E","-P","-B","-X","utf8",script,"layout=12:PDF 工具"],
                       cwd=exe.parent,env=env,check=True,timeout=10)
        (exe.parent/"trace.txt").unlink()
        for query,x,expected in [("",56,"layout=28:批量重命名|2|0|批量重命名"),
                                 ("PDF",56,"layout=12:PDF 工具|1|0|PDF 工具"),
                                 ("文件夹预览",56,"layout=30:文件夹预览|2|2|文件夹预览")]:
            output=exe.parent/"observed.txt"
            layout=local/"FlowDeck/layout.tsv"
            layout.unlink(missing_ok=True)
            output.unlink(missing_ok=True)
            idle=root/"test.idle"
            idle.unlink(missing_ok=True)
            with subprocess.Popen([exe,"--benchmark",idle,"96","0"],cwd=exe.parent,env=env) as p:
                windows=[]
                def collect(h,_):
                    if win32process.GetWindowThreadProcessId(h)[1]==p.pid and gui.GetClassName(h)=="FlowDeckRustLab":
                        windows.append(h)
                    return True
                deadline=time.monotonic()+4
                while time.monotonic()<deadline and not windows:
                    if idle.exists():
                        gui.EnumWindows(collect,None)
                    time.sleep(.05)
                assert windows and p.poll() is None
                h=windows[0]
                time.sleep(.6)
                dpi=max(96,ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(h)))
                if query:
                    edit=gui.FindWindowEx(h,0,"Edit",None)
                    assert edit
                    gui.SendMessage(edit,0xC,0,query)
                else:
                    gui.SendMessage(h,0x20A,(-120 & 65535)<<16,0)
                xy=round(x*dpi/96) | round(286*dpi/96)<<16
                gui.SendMessage(h,0x205,0,xy)
                assert p.wait(timeout=12)==0
            if not output.exists():
                trace=exe.parent/"trace.txt"
                raise RuntimeError(dpi,trace.read_text(encoding="utf-8") if trace.exists() else "no helper")
            observed=output.read_text(encoding="utf-8")
            assert observed==expected,observed
            rows=layout.read_text(encoding="utf-8").splitlines()
            slot,name=expected.partition("|")[0][7:].split(":")
            assert [line for line in rows if "改名测试" in line]==[f"{slot}\t{name}\t改名测试\t思源笔记"]
            print("PASS",expected)


if __name__=="__main__":
    run()
