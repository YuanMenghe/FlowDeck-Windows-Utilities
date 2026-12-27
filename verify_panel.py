"""Exercise the native panel without sending input to the interactive desktop."""
import argparse
import hashlib
import json
import os
import site
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile

import win32service
import win32process
import win32event
import win32api
import ctypes
import traceback
from contextlib import redirect_stdout

from verify_cache_sessions import ROOT, test_host
from verify_history_capacity import record, stream


def check_note_hotkeys(host,root,env,image=False,direct=False):
    import shutil
    sys.path.insert(0,str(ROOT/"src"))
    import test_siyuan as ts
    case=ts.Test()
    case.setUp()
    try:
        case.s.uploaded_files={}
        case.s.index_created=True
        with zipfile.ZipFile(ROOT.parent/"FlowDeck-Basic.zip") as package:
            package.extractall(root)
        draft=env.get("FD_NOTE_CASE")=="draft"
        if draft:
            original=stream([record(198,False),record(199,False),record(204,True)])
            def history(mode,data):
                return subprocess.run([root/"FlowDeck.exe","--history-"+mode],input=data,
                    cwd=root,env=env,check=True,timeout=30,stdout=subprocess.PIPE).stdout
            history("restore",original)
        runner=root/"fixture.exe"
        shutil.copyfile(host,runner)
        script=root/"src/notes_ui.py"
        assert script.read_bytes()==(ROOT/"src/notes_ui.py").read_bytes()
        script.rename(root/"src/fixture_ui.py")
        script.write_text(r'''
import os,sys,time,traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import fixture_ui as ui
import siyuan as sy
def run():
    assert sy.config_path().resolve().is_relative_to(Path.cwd()/"profile")
    mode=sys.argv[1]
    direct=os.environ["FD_NOTE_DIRECT"]=="1"
    if mode in ("quick_text","quick_image","text"):
        sy.configure("http://127.0.0.1:"+os.environ["FD_NOTE_FIXTURE"],"dummy-key",os.environ["FD_NOTE_BOOK"],quick=direct)
    data=ui.read_input(mode,"",sys.stdin.buffer)
    app=ui.Window()
    app.start(mode,data)
    def button(text):
        choices={b.cget("text"):b for b in app.buttons}
        assert text in choices,(text,list(choices),app.msg.get())
        choices[text].invoke()
        wait()
    def wait():
        deadline=time.monotonic()+10
        while app.busy:
            app.root.update()
            assert time.monotonic()<deadline
            time.sleep(.02)
    if os.environ.get("FD_NOTE_CASE")=="draft" and mode!="export":
        assert mode=="text" and app.collection_source=="剪贴历史" and not app.busy
        assert app.collection_editor.get("1.0","end-1c")=="临时改稿 😀\n复核 12.5%"
        app.collection_editor.insert("end"," 终稿")
        button("新建收藏")
        assert app.buttons[0].cget("text")=="完成",app.msg.get()
        result=7
    elif mode in ("quick_text","quick_image") and direct:
        assert app.busy and app.collection_source=="剪贴板"
        assert mode==("quick_image" if os.environ.get("FD_NOTE_IMAGE") else "quick_text")
        wait()
        assert not app.buttons and any(w.cget("text")=="已保存到思源" for w in app.main.winfo_children() if "text" in w.keys()),app.msg.get()
        result=7
    elif mode in ("quick_text","quick_image"):
        assert app.collection_source=="剪贴板"
        if os.environ.get("FD_NOTE_IMAGE"):
            assert mode=="quick_image" and (app.thumb.width(),app.thumb.height())==(137,73)
        else:
            assert mode=="quick_text"
            assert app.collection_editor.get("1.0","end-1c")=="快捷键样本 12.5%"
            app.collection_editor.insert("end"," 已复核")
        button("新建收藏")
        assert app.buttons[0].cget("text")=="完成",app.msg.get()
        result=7
    else:
        assert mode=="export"
        button("搜索 / 最近")
        box=next(w for w in app.main.winfo_children() if isinstance(w,ui.tk.Listbox))
        box.selection_set(0)
        ui.messagebox.askokcancel=lambda *a,**k:True
        button("选择")
        ui.filedialog.asksaveasfilename=lambda **k:str(Path.cwd()/"shared.html")
        button("另存 HTML")
        assert (Path.cwd()/"shared.html").is_file(),app.msg.get()
        result=8
    app.close()
    Path(f"note-{result}.ok").touch()
try:run()
except Exception:Path("note-failed").write_text(traceback.format_exc(),"utf8")
''',encoding="utf8")
        child=dict(env,FD_NOTE_FIXTURE=str(case.s.server_port),FD_NOTE_BOOK=ts.BOOK)
        child.pop("FD_NOTE_IMAGE",None)
        child["FD_NOTE_DIRECT"]=str(int(direct))
        if image:child["FD_NOTE_IMAGE"]="1"
        import win32gui as gui
        dialogs=[]
        with subprocess.Popen([runner,"--ignored","--exact","panel_fixture::panel_flow"],
                              cwd=root,env=child,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as result:
            def inspect(h,_):
                if win32process.GetWindowThreadProcessId(h)[1]!=result.pid or gui.GetClassName(h)!="#32770":return
                messages=[]
                gui.EnumChildWindows(h,lambda c,_:messages.append(gui.GetWindowText(c)) or True,None)
                print("fixture dialog",gui.GetWindowText(h),messages)
                dialogs.append(messages)
                gui.PostMessage(h,0x10,0,0)
            deadline=time.monotonic()+85
            while result.poll() is None:
                gui.EnumWindows(inspect,None)
                if time.monotonic()>deadline:
                    result.kill()
                    raise TimeoutError("note fixture")
                time.sleep(.2)
            output=result.stdout.read()
        if (root/"note-failed").exists():raise RuntimeError((root/"note-failed").read_text("utf8"))
        assert not dialogs,dialogs
        if result.returncode or b"1 passed" not in output:
            raise RuntimeError(output.decode("utf8","replace"))
        assert case.s.calls.count("filetree/createDocWithMd")==1
        assert case.s.calls.count("export/exportMdContent")==1
        assert case.s.calls.count("asset/upload")==int(image)
        assert case.s.calls.count("file/getFile")==int(image)
        if draft:
            assert history("export",bytes([3]))==original
            assert case.s.content==ts.sy.plain("临时改稿 😀\n复核 12.5% 终稿"),case.s.content
    finally:case.doCleanups()
    html=(root/"shared.html").read_text("utf8")
    if image:
        import base64,io,re
        from PIL import Image
        encoded=re.findall(r'src="data:image/png;base64,([^"]+)"',html)
        assert len(encoded)==1 and len(case.s.uploaded_files)==1
        expected=bytes(c for y in range(73) for x in range(137)
                       for c in (x^y,x,y,128 if x<30 else 255))
        for raw in [next(iter(case.s.uploaded_files.values())),base64.b64decode(encoded[0],validate=True)]:
            with Image.open(io.BytesIO(raw)) as img:
                assert img.size==(137,73)
                assert img.convert("RGBA").tobytes()==expected
        print("PASS N/H image, one upload and fetch, 10001 RGBA pixels offline")
    else:
        expected="复核 12.5% 终稿" if draft else "快捷键样本 12.5%"+("" if direct else " 已复核")
        if draft:
            assert "临时改稿 😀" in html and "合成记录" not in html and "快捷键样本" not in html
            print("PASS F2 history draft, preview, final edit and unchanged source records")
        assert expected in html
        print("PASS registered hotkeys, posted WM_HOTKEY, text collection, reopened config, offline HTML")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=pw.chromium.executable_path,headless=True,
                                   args=["--disable-background-networking","--disable-component-update"])
        try:
            context=browser.new_context(offline=True,service_workers="block")
            url=(root/"shared.html").as_uri()
            external=[]
            def guard(route):
                if route.request.url==url:return route.continue_()
                external.append(route.request.url)
                route.abort()
            context.route("**/*",guard)
            page=context.new_page()
            page.goto(url,timeout=12000)
            if image:
                pic=page.locator("img")
                assert pic.count()==1 and pic.is_visible()
                assert pic.evaluate("async el=>{await el.decode();return [el.naturalWidth,el.naturalHeight]}")==[137,73]
            else:assert expected in page.locator("body").inner_text()
            assert not external,external
            print("PASS offline Chromium, no external page requests, direct =",direct)
        finally:browser.close()


def check_pins(host, root, env, startup):
    receiver = r"""
import win32gui as gui, win32con as c
from pathlib import Path
def dispatch(hwnd, msg, w, l):
    if msg == c.WM_LBUTTONUP:
        with open("hits", "a", encoding="ascii") as output:
            print(l & 65535, l >> 16, file=output)
        return 0
    return gui.DefWindowProc(hwnd, msg, w, l)
wc = gui.WNDCLASS()
wc.lpszClassName = "FlowDeckPinReceiver"
wc.lpfnWndProc = dispatch
wc.hInstance = gui.GetModuleHandle(None)
gui.RegisterClass(wc)
hwnd = gui.CreateWindowEx(c.WS_EX_TOPMOST, wc.lpszClassName, "", c.WS_POPUP, 50, 50, 600, 250,
                        0, 0, wc.hInstance, None)
gui.ShowWindow(hwnd, c.SW_SHOWNOACTIVATE)
gui.UpdateWindow(hwnd)
Path("ready.tmp").write_text(str(hwnd), encoding="ascii")
Path("ready.tmp").rename("ready")
gui.PumpMessages()
"""
    with subprocess.Popen([sys.executable, "-B", "-c", receiver], cwd=root,
                          env=dict(env, PYTHONUSERBASE=site.getuserbase()), startupinfo=startup) as target:
        try:
            deadline = time.monotonic() + 5
            while not (root/"ready").exists():
                if target.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("pin receiver unavailable")
                time.sleep(.02)
            pins = subprocess.run([host,"--ignored","--nocapture","--exact","pin::tests::two_visible_pins"],
                                  cwd=root,env=dict(env, FD_PIN_PID=str(target.pid)),
                                  startupinfo=startup,timeout=15,
                                  stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            if pins.returncode or b"1 passed" not in pins.stdout:
                raise RuntimeError(pins.stdout.decode("utf8","replace"))
            for line in pins.stdout.decode("utf8","replace").splitlines():
                if "PIN PASS " in line:
                    print(line[line.index("PIN PASS "):])
            hits = (root/"hits").read_text(encoding="ascii").splitlines()
            if hits != ["150 100", "450 100"]:
                raise AssertionError(hits)
        finally:
            target.terminate()
    print("PASS two pins: wheel, lock, opacity, cross-process hit targets, recover, reset, close")


def verify_desktop(name):
    handle = win32service.GetThreadDesktop(win32api.GetCurrentThreadId()).Detach()
    buf = ctypes.create_unicode_buffer(128)
    size = ctypes.c_ulong()
    if not ctypes.windll.user32.GetUserObjectInformationW(
            ctypes.c_void_p(handle), 2, buf, ctypes.sizeof(buf), ctypes.byref(size)):
        raise ctypes.WinError()
    if not name.startswith("FlowDeck") or buf.value != name:
        raise RuntimeError("private desktop unavailable")


def main(archive=ROOT.parent/"FlowDeck-Basic.zip", report_path=None):
    archive=archive.resolve()
    with archive.open("rb") as source:
        digest=hashlib.file_digest(source,"sha256").hexdigest()
    host = test_host()
    name = "FlowDeck" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="fd-launch-") as folder:
        report = Path(folder)/"report.txt"
        desktop = win32service.CreateDesktop(name,0,0x1ff,None)
        try:
            # subprocess.STARTUPINFO does not forward lpDesktop to Windows.
            startup = win32process.STARTUPINFO()
            startup.lpDesktop = name
            args = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker",
                    name, host, str(report), str(archive)]
            process, thread, _, _ = win32process.CreateProcess(
                sys.executable, subprocess.list2cmdline(args), None, None, False,
                subprocess.CREATE_NO_WINDOW, None, str(ROOT), startup)
            thread.Close()
            try:
                if win32event.WaitForSingleObject(process, 300000) != 0:
                    win32api.TerminateProcess(process, 1)
                    raise TimeoutError("private desktop test")
                text = report.read_text("utf8") if report.exists() else ""
                print(text, end="")
                if win32process.GetExitCodeProcess(process) or "PASS private desktop:" not in text:
                    raise RuntimeError("desktop worker failed")
            finally:
                process.Close()
        finally:
            desktop.CloseDesktop()
    if report_path is not None:
        with archive.open("rb") as source:
            assert hashlib.file_digest(source,"sha256").hexdigest()==digest
        result={"archive":archive.name,"sha256":digest,"private_desktop":True,
                "interaction_host":"source-built test executable",
                "checks":[line for line in text.splitlines() if line.startswith("PASS ")]}
        with report_path.open("x",encoding="utf8") as output:
            json.dump(result,output,ensure_ascii=False,indent=2)


def worker(name,host,report,archive):
    with open(report,"x",encoding="utf8",buffering=1) as out, redirect_stdout(out):
        try:
            verify_desktop(name)
            exercise(name,host,Path(archive))
        except BaseException:
            traceback.print_exc(file=out)
            raise


def check_programs(host,root,env,exe):
    import win32gui,win32con
    from win32com.client import Dispatch
    shell=Dispatch("WScript.Shell")
    for group in ("A","B"):
        folder=root/"FixturePrograms"/group
        folder.mkdir(parents=True)
        link=shell.CreateShortcut(str(folder/"星河FD.lnk"))
        link.TargetPath=str(exe)
        link.WorkingDirectory=str(exe.parent)
        link.Arguments=group
        link.Save()
    output=exe.with_suffix(".txt")
    for case,expected in (("cancel",None),("first","A"),("second","B")):
        output.unlink(missing_ok=True)
        with subprocess.Popen([host,"--ignored","--exact","panel_fixture::panel_flow"],
                cwd=root,env=dict(env,FD_PROGRAM_CASE=case),stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT) as child:
            try:
                deadline=time.monotonic()+10
                menus=[]
                def inspect(hwnd,_):
                    if (win32process.GetWindowThreadProcessId(hwnd)[1]==child.pid and
                        win32gui.GetClassName(hwnd)=="#32768" and win32gui.IsWindowVisible(hwnd)):
                        menus.append(hwnd)
                    return True
                while not menus and child.poll() is None and time.monotonic()<deadline:
                    win32gui.EnumWindows(inspect,None)
                    time.sleep(.03)
                if not menus:
                    if child.poll() is not None:print(child.stdout.read().decode("utf8","replace"))
                    raise RuntimeError("no application menu: "+case)
                menu=menus[0]
                handle=win32gui.SendMessage(menu,0x01E1,0,0)  # MN_GETHMENU
                assert win32gui.GetMenuItemCount(handle)==2
                if expected:
                    index=int(expected=="B")
                    win32gui.SendMessage(menu,0x01E5,index,0)  # MN_SELECTITEM
                    state=ctypes.windll.user32.GetMenuState(ctypes.c_void_p(handle),index,0x400)
                    assert state!=-1 and state&0x80, state
                key=win32con.VK_RETURN if expected else win32con.VK_ESCAPE
                win32gui.PostMessage(menu,win32con.WM_KEYDOWN,key,1)
                result=child.communicate(timeout=10)[0]
                if child.returncode or b"1 passed" not in result:
                    raise RuntimeError(result.decode("utf8","replace"))
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        deadline=time.monotonic()+(5 if expected else .5)
        while time.monotonic()<deadline and not output.exists():time.sleep(.03)
        if expected:assert output.read_text("utf8")==expected
        else:assert not output.exists()
        print("PASS native application menu:",case)


def remote_plain(panel,env):
    """Host two native input fields outside the Rust process on the private desktop."""
    import win32gui as gui, win32con as wc
    from concurrent.futures import ThreadPoolExecutor
    switches=[]
    def proc(hwnd,msg,w,l):
        if msg==wc.WM_APP+42:
            gui.SetFocus(second)
            switches.append(gui.GetFocus())
            return 0
        return gui.DefWindowProc(hwnd,msg,w,l)
    cls=gui.WNDCLASS()
    cls.lpszClassName="FlowDeckPasteReceiver"+uuid.uuid4().hex
    cls.lpfnWndProc=proc
    cls.hInstance=win32api.GetModuleHandle(None)
    atom=gui.RegisterClass(cls)
    target=gui.CreateWindow(atom,"",wc.WS_POPUP,0,0,540,120,0,0,cls.hInstance,None)
    try:
        def field(text,y):
            return gui.CreateWindow("EDIT",text,wc.WS_CHILD|wc.WS_VISIBLE|wc.ES_AUTOHSCROLL,
                                    0,y,520,44,target,0,cls.hInstance,None)
        first=field("前原文后",0)
        second=field("保持不变",50)
        gui.ShowWindow(target,wc.SW_SHOWNOACTIVATE)
        gui.SetFocus(first)
        assert gui.GetFocus()==first
        env.update(FD_REMOTE_WINDOW=str(target),FD_REMOTE_FIRST=str(first),
                   FD_REMOTE_SECOND=str(second),FD_REMOTE_PID=str(os.getpid()))
        with ThreadPoolExecutor(max_workers=1) as pool:
            task=pool.submit(panel,"remote")
            while not task.done():
                gui.PumpWaitingMessages()
                time.sleep(.001)
            task.result()
        assert switches==[second]
        assert gui.GetWindowText(first)=="前原文后" and gui.GetWindowText(second)=="保持不变"
    finally:
        gui.DestroyWindow(target)
        gui.UnregisterClass(cls.lpszClassName,cls.hInstance)
        for key in list(env):
            if key.startswith("FD_REMOTE_"):env.pop(key)


def exercise(name,host,archive):
    with tempfile.TemporaryDirectory(prefix="fd-panel-") as folder:
        root = Path(folder)
        if os.environ.get("FD_ONLY_PINS")=="1":
            verify_desktop(name)
            env=dict(os.environ,LOCALAPPDATA=folder,APPDATA=folder,FD_PANEL_DESKTOP=name)
            check_pins(host,root,env,None)
            print("PASS private desktop: two pin windows and an independent receiver")
            return
        exe = root/"Everything/Everything.exe"
        exe.parent.mkdir()
        stub = root/"receiver.rs"
        stub.write_text(r'''
fn main() {
    let path = std::env::current_exe().unwrap().with_extension("txt");
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    std::fs::write(path, args.join("\n")).unwrap();
}
''',encoding="utf8")
        subprocess.run(["rustc",stub,"-o",exe],check=True,cwd=root)
        def run_cases():
            startup = None
            subprocess.run([sys.executable,"-B","-c",
                            "from verify_panel import verify_desktop; import sys; verify_desktop(sys.argv[1])",
                            name],cwd=ROOT,check=True,timeout=10)
            env = dict(os.environ, LOCALAPPDATA=str(root/"profile"), APPDATA=str(root/"profile"),
                       ProgramW6432=folder, ProgramFiles=folder)
            env["ProgramFiles(x86)"] = folder
            env["FD_PANEL_DESKTOP"] = name
            if os.environ.get("FD_ONLY_PROGRAMS")=="1":
                check_programs(host,root,env,exe)
                return
            if os.environ.get("FD_ONLY_NOTES")=="1":
                check_note_hotkeys(host,root,env,image=os.environ.get("FD_NOTE_CASE")=="image",
                                   direct=os.environ.get("FD_NOTE_DIRECT")=="1")
                return
            draft_only = os.environ.get("FD_ONLY_HISTORY_DRAFT") == "1"
            monitors_only = os.environ.get("FD_ONLY_MONITORS") == "1"
            if not (draft_only or monitors_only):
                fields=subprocess.run([host,"--exact","history::paste_cross_process_target"],
                                  cwd=root,env=dict(env,FD_VISIBLE_TARGET="1"),startupinfo=startup,
                                  timeout=15,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
                if fields.returncode or b"1 passed" not in fields.stdout:
                    raise RuntimeError(fields.stdout.decode("utf8","replace"))
                print("PASS separate process: visible, switched, read-only, disabled, hidden, restored, closed")
                check_pins(host, root, env, startup)
            with zipfile.ZipFile(archive) as package:
                portable=package.extract("FlowDeck.exe",root)
            def transfer(mode,data):
                return subprocess.run([portable,"--history-"+mode],input=data,stdout=subprocess.PIPE,
                                      startupinfo=startup,cwd=root,env=env,check=True,timeout=60).stdout
            ordinary=[record(i,False) for i in range(200)]
            pinned=[record(i,True) for i in range(200,205)]
            transfer("restore",stream(ordinary+pinned))
            def panel(phase):
                env["FD_HISTORY_PHASE"]=phase
                output=exe.with_suffix(".txt")
                output.unlink(missing_ok=True)
                args=[host,"--ignored","--exact","panel_fixture::panel_flow"]
                if phase=="monitors":args.append("--nocapture")
                result = subprocess.run(args,
                                        cwd=root,env=env,startupinfo=startup,timeout=20,
                                        stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
                if result.returncode or b"1 passed" not in result.stdout:
                    raise RuntimeError(result.stdout.decode("utf8","replace"))
                if phase=="monitors":
                    checks=[line for line in result.stdout.decode("utf8").splitlines() if "PASS monitor " in line]
                    assert checks
                    for line in checks:print(line)
                    return
                deadline=time.monotonic()+5
                while not output.exists() and time.monotonic()<deadline:
                    time.sleep(.05)
                assert output.read_text(encoding="utf8").splitlines()==["-new-window","-search","FlowDeck 中文"]
            if monitors_only:
                panel("monitors")
                print("PASS private desktop: action panel and history at monitor edges")
                return
            if draft_only:
                panel("draft")
                assert transfer("export",bytes([3]))==stream(ordinary+pinned)
                print("PASS private desktop: paste button, double-click, Enter and draft")
                return
            panel("monitors")
            assert transfer("export",bytes([3]))==stream(ordinary+pinned)
            panel("plain")
            assert transfer("export",bytes([3]))==stream(ordinary+pinned)
            print("PASS F3 search, repeat guard, selection replacement, undo, caret movement, history unchanged")
            remote_plain(panel,env)
            assert transfer("export",bytes([3]))==stream(ordinary+pinned)
            print("PASS cross-process F3 replacement, undo, stale caret and switched field, 205 records unchanged")
            panel("draft")
            assert transfer("export",bytes([3]))==stream(ordinary+pinned)
            print("PASS draft cleanup, restore, Escape repeat, reopen, 205 records unchanged")
            panel("pin")
            pinned.extend([record(198,True),record(199,True)])
            for mask,expected in [(1,ordinary[:198]),(2,pinned),(3,ordinary[:198]+pinned)]:
                if transfer("export",bytes([mask]))!=stream(expected):
                    raise AssertionError(f"post-restart history mismatch for mask {mask}")
            print("PASS 205 records: filter, search, page, pin text and image, restart, 198 + 7")
            panel("unpin")
            assert transfer("export",bytes([3]))==stream(ordinary[:198]+[ordinary[199],ordinary[198]]+pinned[:5])
            panel("delete")
            restored=ordinary[:198]+[ordinary[199]]+pinned[:2]+pinned[3:5]
            assert transfer("export",bytes([3]))==stream(restored)
            print("PASS unpin, ignore Ctrl+P repeat, double delete guard, filtered confirmation, restart 199 + 4")
        run_cases()
    if os.environ.get("FD_ONLY_PROGRAMS")=="1":
        print("PASS private desktop: shortcut search, cancel, launch, reopen")
        return
    if os.environ.get("FD_ONLY_NOTES")=="1":
        print("PASS private desktop: note shortcuts")
        return
    if os.environ.get("FD_ONLY_HISTORY_DRAFT")=="1" or os.environ.get("FD_ONLY_MONITORS")=="1":
        return
    print("PASS private desktop: hook registration, middle callback, wheel, search, Ctrl+Enter, reopen, Escape, tray history")


if __name__=="__main__":
    if sys.argv[1:2]==["--worker"]:
        worker(*sys.argv[2:])
    else:
        parser=argparse.ArgumentParser()
        parser.add_argument("--archive",type=Path,default=ROOT.parent/"FlowDeck-Basic.zip")
        parser.add_argument("--report",type=Path)
        args=parser.parse_args()
        main(args.archive,args.report)
