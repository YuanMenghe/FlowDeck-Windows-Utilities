"""Validate PNG-to-helper-to-native-overlay handoff without accessing the host screen."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
from zipfile import ZipFile

import win32api
import win32event
import win32process
import win32service

DRIVER = '''
    import capture_translate as translate_fixture
    from PIL import Image
    import io
    recognized=[]
    def synthetic_ocr(data):
        with Image.open(io.BytesIO(data)) as source:
            image=source.convert("RGB")
        result=(image, [(20, 20, 160, 65)], ["Synthetic text"])
        recognized[:] = result
        return result
    def synthetic_reply(lines,target):
        assert tuple(lines)==("Synthetic text",)
        if Path("fixture-applied").exists() and not Path("fixture-canceled").exists():
            raise translate_fixture.sy.Error("Simulated network outage")
        return ["Translated text"]
    translate_fixture.recognize=synthetic_ocr
    translate_fixture.request_batch=synthetic_reply
    translate_fixture.credential=lambda: Path(__file__)
    sentinel=Path("fixture-applied")
    def visit(widget):
        for child in widget.winfo_children():
            yield child
            yield from visit(child)
    def fail(kind,error,tb):
        import traceback
        Path("fixture-failure.txt").write_text(
            "".join(traceback.format_exception(kind,error,tb)),encoding="utf8")
        ui.root.destroy()
        sys.exit(1)
    def drive():
        labels=[widget.cget("text") for widget in visit(ui.main) if widget.winfo_class()=="TButton"]
        Path("fixture-driver.txt").write_text(repr((mode,ui.busy,labels,ui.msg.get())),encoding="utf8")
        pin_test=Path("fixture-canceled").exists()
        if Path("fixture-returned").exists() and not pin_test:
            if ui.busy:
                ui.root.after(50,drive)
                return
            Path("fixture-canceled").touch()
            ui.close()
        else:
            for widget in visit(ui.main):
                if widget.winfo_class() != "TButton":
                    continue
                if widget.cget("text")=="贴到桌面" and pin_test:
                    from tkinter import Text
                    area=next(w for w in visit(ui.main) if isinstance(w,Text))
                    area.delete("1.0","end")
                    area.insert("1.0","Edited text")
                    expected=translate_fixture.render(*recognized,["Edited text"])
                    Path("fixture-pin-expected.bgra").write_bytes(expected.convert("RGBA").tobytes("raw","BGRA"))
                    widget.invoke()
                    assert ui.restored_pin.startswith(b"FDP1")
                    return
                if widget.cget("text")=="应用到选区" and not pin_test:
                    widget.invoke()
                    assert ui.translated_capture.startswith(b"FDT1")
                    sentinel.touch()
                    return
                if sentinel.exists() and ui.msg.get()=="Simulated network outage":
                    if widget.cget("text")=="返回截图":
                        widget.invoke()
                        assert ui.translated_capture == b"FDT0"
                        Path("fixture-returned").touch()
                        return
                elif widget.cget("text")=="发送文字并翻译" and not ui.busy:
                    widget.invoke()
                    break
            ui.root.after(50,drive)
    ui.root.report_callback_exception=fail
    ui.root.after(50,drive)
    ui.root.after(12000,lambda:fail(TimeoutError,TimeoutError(ui.msg.get() or "Translation UI"),None))
'''


def verify(archive, test_host):
    name = "FlowDeckTranslation" + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, 0x1ff, None)
    try:
        with tempfile.TemporaryDirectory(prefix="fd-translation-") as tmp:
            root = Path(tmp) / "翻译 测试"
            with ZipFile(archive) as files:
                files.extractall(root,[item for item in files.namelist()
                                      if item.startswith(("src/","runtime/"))])
            script = root / "src/notes_ui.py"
            original = script.read_text(encoding="utf8")
            anchor = '    ui.start(mode,data,arg)\n'
            assert original.count(anchor) == 1
            script.write_text(original.replace(anchor, DRIVER + anchor).replace(
                '    ui=Window()','    sys.stderr=open("fixture-stderr.txt","w",encoding="utf8",buffering=1)\n    ui=Window()'), encoding="utf8")
            host = root / "CaptureFixture.exe"
            shutil.copyfile(test_host,host)
            profile = str(root / "隔离数据")
            Path(profile).mkdir()
            env = {key: os.environ[key] for key in ("SystemRoot","WINDIR","COMSPEC")}
            env.update(PATH=str(Path(env["SystemRoot"])/"System32"), LOCALAPPDATA=profile,
                       APPDATA=profile, USERPROFILE=profile, TEMP=profile, TMP=profile,
                       FD_TRANSLATE_FIXTURE="1", RUST_TEST_THREADS="1")
            args = [str(host),"--ignored","--exact","capture::cloud_overlay_helper_round_trip"]
            startup = win32process.STARTUPINFO()
            startup.lpDesktop = name
            process,thread,_,_ = win32process.CreateProcess(
                str(host),subprocess.list2cmdline(args),None,None,False,
                subprocess.CREATE_NO_WINDOW,env,str(root),startup)
            thread.Close()
            try:
                if win32event.WaitForSingleObject(process,45000)!=0:
                    win32api.TerminateProcess(process,1)
                    win32event.WaitForSingleObject(process,5000)
                    for item in ("fixture-stage.txt","fixture-failure.txt","native-translation-error.txt","fixture-stderr.txt"):
                        if (root/item).exists():
                            print(item,(root/item).read_text("utf8",errors="replace"))
                    raise TimeoutError("Native overlay test")
                failure = root/"fixture-failure.txt"
                if failure.exists():
                    for item in ("fixture-stage.txt","fixture-driver.txt","native-translation-error.txt","fixture-stderr.txt"):
                        if (root/item).exists():
                            print(item,(root/item).read_text("utf8",errors="replace"))
                    raise RuntimeError(failure.read_text("utf8"))
                if win32process.GetExitCodeProcess(process):
                    for item in ("fixture-stage.txt","native-translation-error.txt","fixture-stderr.txt"):
                        if (root/item).exists():
                            print(item,(root/item).read_text("utf8",errors="replace"))
                    raise RuntimeError("Native overlay assertions failed")
                assert all((root/name).is_file() for name in (
                    "fixture-applied","fixture-returned","fixture-canceled","fixture-pin-expected.bgra"))
                assert not (root/"native-translation-error.txt").exists()
            finally:
                process.Close()
    finally:
        desktop.CloseDesktop()
    with archive.open("rb") as stream:
        print("Archive SHA256:",hashlib.file_digest(stream,"sha256").hexdigest())
    print("PASS private desktop: apply, compare, return after network failure, cancel, show and zoom edited pin")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("archive",type=Path)
    parser.add_argument("test_host",type=Path)
    args=parser.parse_args()
    verify(args.archive.resolve(),args.test_host.resolve())
