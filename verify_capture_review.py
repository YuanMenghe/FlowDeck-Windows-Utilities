"""Exercise the native capture window and the packaged Tk translation dialog."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
import win32event
import win32process
import win32service
from PIL import Image,ImageDraw,ImageFont

DRIVER="""
import tkinter as tk
import time
phase=Path('phase').read_text()
Path(phase+'.pid').write_text(str(os.getpid()))
if phase in ('escape','close'):
    Path(phase+'.ready').touch()
    time.sleep(60)
    raise AssertionError('review did not stop')
real_window=tk.Tk
def window():
    root=real_window()
    def failed(*error):
        import traceback
        Path("callback-error.txt").write_text("".join(traceback.format_exception(*error)),encoding="utf8")
        root.destroy()
    root.report_callback_exception=failed
    def walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from walk(child)
    def act():
        items=list(walk(root))
        tree=next(w for w in items if isinstance(w,ttk.Treeview))
        assert "Response" in tree.item(tree.get_children()[0],"values")[0]
        token=("11434:fixture","zh","Response rate")
        if phase=="cancel":
            assert overlay_cache(*token) is None
            overlay_cache(*token,result="响应率")
        else:
            assert phase=="apply" and overlay_cache(*token)=="响应率"
        Path(phase+'.ready').touch()
        label="取消" if phase=="cancel" else "应用译文"
        if phase=="apply" and os.environ.get("FD_MANUAL_REVIEW"):
            labels=[str(w.cget("text")) for w in items if w.winfo_ismapped() and isinstance(w,(ttk.Button,ttk.Checkbutton,ttk.Label))]
            assert not any("Antigravity" in s or "模型" in s or "后台试用" in s for s in labels),labels
            editor=next(w for w in items if isinstance(w,ttk.Entry))
            editor.insert(0,tree.item("0","values")[0].replace("Response rate","响应率"))
            assert "响应率" in tree.item("0","values")[1]
            next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="应用修改").invoke()
            return
        if phase=="apply" and os.environ.get("FD_REVIEW_NO_MODEL"):
            import document_handoff as ag,json,sys
            from unittest.mock import patch
            btn=next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="交给 Antigravity")
            check=next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="核对账号")
            if os.environ.get("FD_TEST_BACKGROUND"):
                quiet=next(w for w in items if isinstance(w,ttk.Checkbutton) and w.cget("text")=="后台试用")
                assert not quiet.instate(["selected"])
                quiet.invoke()
                def mock_run(args,payload,tmp,env,timeout,cancel):
                    assert "--print" in args and "--sandbox" in args
                    assert "Response" not in str(args)
                    rows=json.loads(payload)
                    assert "Response" in rows["blocks"][0]["text"]
                    for r in rows["blocks"]:r["text"]=r["text"].replace("Response rate","响应率")
                    return json.dumps(rows).encode()
                from contextlib import ExitStack
                with ExitStack() as stack:
                    stack.enter_context(patch.object(ag,"_exe",return_value=sys.executable))
                    run=stack.enter_context(patch.object(harness,"_run",side_effect=mock_run))
                    stack.enter_context(patch.object(messagebox,"askyesno",side_effect=[False,True]))
                    btn.invoke()
                    run.assert_not_called()
                    btn.invoke()
                    assert btn.instate(["disabled"])
                    def verify_background():
                        cleanup.close()
                        run.assert_called_once()
                        assert not btn.instate(["disabled"])
                        assert "响应率" in tree.item("0","values")[1]
                        next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")==label).invoke()
                    root.after(700,verify_background)
                    cleanup=stack.pop_all()
                return
            import threading
            called=threading.Event()
            with patch.object(ag,"account_status",side_effect=lambda:called.set() or "fixture") as account:
                check.invoke()
                assert check.instate(["disabled"])
                assert called.wait(2)
                account.assert_called_once()
            with patch.object(ag,"_exe",return_value=sys.executable), patch.object(ag.subprocess,"Popen") as launch, patch.object(messagebox,"askyesno",side_effect=[False,True]):
                btn.invoke()
                assert not launch.called
                btn.invoke()
                launch.assert_called_once()
                folder=launch.call_args.kwargs["cwd"]
            assert [x.name for x in folder.iterdir()]==["source.json"]
            rows=json.loads((folder/"source.json").read_text("utf8"))
            assert "Response" in rows[0]["text"]
            for r in rows:r["text"]=r["text"].replace("Response rate","响应率")
            (folder/"translated.json").write_text(json.dumps(rows),encoding="utf8")
            def finish():
                assert not check.instate(["disabled"])
                assert "响应率" in tree.item("0","values")[1],rows
                assert not (folder/"source.json").exists() and not (folder/"translated.json").exists()
                next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")==label).invoke()
            root.after(1200,finish)
            return
        next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")==label).invoke()
    root.after(250,act)
    root.after(8000,root.destroy)
    return root
tk.Tk=window
if os.environ.get("FD_REVIEW_NO_MODEL") and not os.environ.get("FD_MANUAL_REVIEW"):
    import layout_ui
    profile=Path(os.environ["LOCALAPPDATA"])/"FlowDeck"
    profile.mkdir(parents=True,exist_ok=True)
    group=layout_ui.parse(None)
    group[1].append(("AI 文档翻译",)*3)
    (profile/"layout.tsv").write_bytes(layout_ui.serialize(group))
"""

def verify(binary,archive,*,compact=False,background=False,manual=False):
    name="FlowDeckReview"+uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with zipfile.ZipFile(archive) as z:z.extractall(root)
        script=root/"src/translate_ui.py"
        assert script.read_bytes()==Path(__file__).with_name("src").joinpath("translate_ui.py").read_bytes()
        with script.open("a",encoding="utf8") as stream:stream.write("\n"+DRIVER)
        image=Image.new('RGBA',(538,241),'white')
        font=ImageFont.truetype(os.path.join(os.environ['WINDIR'],'Fonts','arial.ttf'),36)
        ImageDraw.Draw(image).text((30,90),'Response rate   12.5%',font=font,fill='black')
        (root/'review.bgra').write_bytes(image.tobytes('raw','BGRA'))
        test=root/"test.exe"
        shutil.copyfile(binary,test)
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),LOCALAPPDATA=str(root/'profile'),
                   APPDATA=str(root/'profile'),FD_PRIVATE_REVIEW="1",RUST_TEST_THREADS="1")
        if compact:
            assert not (root/"translation").exists() and not (root/"runtime/ctranslate2").exists()
            env["FD_REVIEW_NO_MODEL"]="1"
            if background:env["FD_TEST_BACKGROUND"]="1"
            if manual:env["FD_MANUAL_REVIEW"]="1"
        desktop=win32service.CreateDesktop(name,0,0x1ff,None)
        try:
            startup=win32process.STARTUPINFO()
            startup.lpDesktop=name
            args=[str(test),"--exact","capture::review_session","--ignored","--nocapture"]
            process,thread,_,_=win32process.CreateProcess(str(test),subprocess.list2cmdline(args),
                None,None,False,0x08000000,env,str(root),startup)
            thread.Close()
            try:
                if win32event.WaitForSingleObject(process,220000)!=0:
                    win32process.TerminateProcess(process,1)
                    raise TimeoutError("private review")
                status=win32process.GetExitCodeProcess(process)
                if (root/"callback-error.txt").exists():
                    raise AssertionError((root/"callback-error.txt").read_text(encoding="utf8"))
                if (root/"review-error.txt").exists():
                    raise AssertionError((root/"review-error.txt").read_text(encoding="utf8")[:600])
                marker="verified"
                assert status==0 and (root/marker).read_text()=="ok" and (root/"hotkeys.checked").is_file(),(
                    status,[p.name for p in root.glob("*.ready")],(root/"hotkeys.checked").exists())
                alive=set(win32process.EnumProcesses())
                assert (root/"retry.checked").read_text()=="ok"
                assert (root/"edits.checked").read_text()=="ok"
                print("PASS toolbar rectangle, undo/redo, text options and back, mosaic, pixel-exact recovery")
                print("PASS tray shortcut label, conflict, retry after release, unchanged settings, reload, capture, Escape, backup reopen")
                if manual:
                    print("PASS local OCR and manual overlay without AI controls")
                elif background:
                    print("PASS local OCR, opt-in background, deny then confirm, mocked stdin, overlay applied")
                elif compact:
                    print("PASS local OCR, deny then accept mocked CLI, text-only handoff, translated overlay, exchange cleanup")
                for phase in ("escape","cancel","apply","close"):
                    assert int((root/(phase+".pid")).read_text()) not in alive,phase
                primary="F1 conflict, test chord Ctrl+Alt+Shift+F24" if (root/"f1.conflict").exists() else "F1 registered"
                conflict=root/"backup.conflict"
                backup="Ctrl+Alt+S conflict, test chord "+conflict.read_text("utf8") if conflict.exists() else "Ctrl+Alt+S"
                print("PASS private capture:",primary,"and",backup,"WM_HOTKEY, timer, drag, cancel, reopen, repeated shortcut guard, apply, restore, close, 4 helpers exited")
                return {"primary":primary,"backup":backup}
            finally:
                process.Close()
        finally:
            desktop.CloseDesktop()

if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),compact="--compact" in sys.argv[3:])
