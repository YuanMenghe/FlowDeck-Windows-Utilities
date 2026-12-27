"""Live opt-in smoke test using new Explorer windows and disposable sample files."""
from pathlib import Path
import os, subprocess,sys,tempfile,time,zipfile
import win32gui as g,win32process,win32com.client as wc
import pythoncom
from win32com.shell import shell

ROOT=Path(__file__).resolve().parent

def wait(check,timeout=8):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            result=check()
            if result:return result
        except (pythoncom.com_error,OSError,AttributeError):
            pass
        time.sleep(.1)
    raise RuntimeError("Explorer test state not reached: "+check.__name__)

def views():
    windows=wc.Dispatch("Shell.Application").Windows()
    for i in range(windows.Count):
        try:
            w=windows.Item(i)
            yield int(w.HWND),w
        except (pythoncom.com_error,AttributeError):continue

def view(w):
    provider=w._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider)
    browser=provider.QueryService(shell.SID_STopLevelBrowser,shell.IID_IShellBrowser)
    return browser.QueryActiveShellView().GetWindow()

def folder(w):
    return Path(w.Document.Folder.Self.Path)

def origin(w):
    return int(w.HWND),win32process.GetWindowThreadProcessId(w.HWND)[1],view(w)

def new_tab(w,path):
    h,_,old=origin(w)
    assert g.IsWindowVisible(old) and sum(hwnd==h for hwnd,_ in views())==1
    code=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$a=[Windows.Automation.AutomationElement]
$root=$a::FromHandle([IntPtr][long]$env:FD_TEST_HWND)
$condition=[Windows.Automation.PropertyCondition]::new($a::ControlTypeProperty,[Windows.Automation.ControlType]::Button)
$buttons=$root.FindAll([Windows.Automation.TreeScope]::Descendants,$condition)
$new=@($buttons | Where-Object {$_.Current.AutomationId -eq 'AddButton' -or $_.Current.Name -match '^(新建标签页|添加新标签页|New tab|Add new tab)(\s|\(|$)'})
if($new.Count -ne 1){
    $buttons | ForEach-Object {$_.Current.AutomationId} | Select-Object -First 15
    throw 'New tab button not identified'
}
$new[0].GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
"""
    import base64
    subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-EncodedCommand",
                    base64.b64encode(code.encode("utf-16le")).decode("ascii")],
                    env=dict(os.environ,FD_TEST_HWND=str(h)),check=True,timeout=12,
                    creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(.8)
    def fresh():
        tabs=[item for hwnd,item in views() if hwnd==h]
        if len(tabs)==2:
            return next((t for t in tabs if view(t)!=old and g.IsWindowVisible(view(t))),None)
    current=wait(fresh)
    current.Navigate2(str(path))
    ready=wait(lambda:current if folder(current)==path and g.IsWindowVisible(view(current)) else None)
    return ready

def verify_rust(ids):
    if binary:=os.environ.get("FD_EXPLORER_TEST_BINARY"):
        result=subprocess.run([binary,"--exact","notes::fixture_active_view"],check=True,timeout=6,
            stdout=subprocess.PIPE,env=dict(os.environ,FLOWDECK_EXPLORER_FIXTURE=f"{ids[0]},{ids[2]}"))
        assert b"1 passed" in result.stdout
        print("PASS Rust active view")

def expect(ids,kind,office=False):
    binary=os.environ["FD_EXPLORER_TEST_BINARY"]
    result=subprocess.run([binary,"--exact","suggest::real_selection"],timeout=12,
        stdout=subprocess.PIPE,env=dict(os.environ,FLOWDECK_SUGGEST_FIXTURE=f"{ids[0]},{ids[2]},{kind},{int(office)}"))
    if result.returncode or b"1 passed" not in result.stdout:
        raise RuntimeError(result.stdout.decode("utf8","replace"))

def verify_suggestion(w,root,other,check):
    binary=os.environ.get("FD_EXPLORER_TEST_BINARY")
    if not binary:return
    assert folder(w)==root
    ids=origin(w)
    expect(ids,1,True)
    expect(other,0)
    for name,kind in [("照片.png",2),("说明.txt",6),("笔记.md",3),("资料",4),("未知.xyz",0)]:
        path=root/name
        item=wait(lambda:w.Document.Folder.ParseName(name))
        assert folder(w)==root and Path(item.Path)==path
        w.Document.SelectItem(item,5)
        def single():
            selection=w.Document.SelectedItems()
            return selection.Count==1 and Path(selection.Item(0).Path)==path
        wait(single)
        expect(ids,kind,name in ("照片.png","未知.xyz"))
        w.Document.SelectItem(item,0)
        wait(lambda:w.Document.SelectedItems().Count==0)
        expect(ids,0)
    print("PASS PDF, image, text, Markdown, directory, unknown, empty and inactive selections")
    for names,kind,office,merge in [
        (("01 左.pdf","照片.png"),5,True,True),
        (("照片.png","插图.JPG"),2,False,True),
        (("照片.png","未知.xyz"),5,True,False),
        (("01 左.pdf","笔记.md","照片.png"),5,False,False),
        (("01 左.pdf","照片.png","资料"),0,False,False),
    ]:
        for order in (names,names[::-1]):
            selected=select(w,root,order)
            expect(ids,kind,office)
            if order==names:
                check(ids,selected if kind else [],"rename")
                check(ids,selected if merge else [],"pdf=2")
                if not kind:
                    check(ids,[],"convert")
                    check(ids,[],"tree")
        print("PASS both selection orders",names,"action",kind,"office",office,flush=True)

def switch_back(h,path):
    import base64
    code=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$a=[Windows.Automation.AutomationElement]
$root=$a::FromHandle([IntPtr][long]$env:FD_TEST_HWND)
$cond=[Windows.Automation.PropertyCondition]::new($a::ControlTypeProperty,[Windows.Automation.ControlType]::TabItem)
$items=$root.FindAll([Windows.Automation.TreeScope]::Descendants,$cond)
$tab=@($items | Where-Object {$_.Current.Name.Contains($env:FD_TEST_TAB)})
if($tab.Count -ne 1){throw 'Test tab not identified'}
$tab[0].GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
"""
    subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-EncodedCommand",
                    base64.b64encode(code.encode("utf-16le")).decode("ascii")],
                    env=dict(os.environ,FD_TEST_HWND=str(h),FD_TEST_TAB=path.name),check=True,timeout=12,
                    creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(.6)

def select(w,root,names=("03 中文.pdf","01 左.pdf")):
    assert folder(w)==root and g.IsWindowVisible(view(w))
    doc=w.Document
    for i,name in enumerate(names):
        path=root/name
        item=doc.Folder.ParseName(name)
        assert Path(item.Path)==path
        doc.SelectItem(item,1 if i else 5)
    def selected():
        items=doc.SelectedItems()
        result=[Path(items.Item(i).Path) for i in range(items.Count)]
        if len(result)==len(names) and set(result)=={root/name for name in names}:return result
    return wait(selected)

def run():
    original={h for h,_ in views()}
    owned=set()
    with tempfile.TemporaryDirectory(prefix="fd-explorer-") as tmp:
        base=Path(tmp)
        with zipfile.ZipFile(ROOT.parent/"FlowDeck-Basic.zip") as archive:
            archive.extractall(base)
        if "--source" in sys.argv:
            for filename in ("selection.py","file_formats.py"):
                (base/"src"/filename).write_bytes((ROOT/"src"/filename).read_bytes())
        folders=[base/x for x in ("样本甲","样本乙","样本丙")]
        for path in folders:
            path.mkdir()
            for name in ("照片.png","插图.JPG","说明.txt","笔记.md","未知.xyz"):
                (path/name).touch()
            (path/"资料").mkdir()
            for sub in ("资料","附录 乙","未选目录"):
                (path/sub/"深层").mkdir(parents=True)
                (path/sub/"深层"/"同名.txt").touch()
            for name in ("01 左.pdf","02 中.pdf","03 中文.pdf"):
                (path/name).write_bytes(b"fixture")
        def open_folder(path):
            subprocess.Popen([str(Path(os.environ["WINDIR"])/"explorer.exe"),"/n,",str(path)])
            def new_window():
                for h,w in views():
                    if h not in original|owned and folder(w)==path and g.IsWindowVisible(view(w)):
                        owned.add(h)
                        return w
            return wait(new_window)
        def check(ids,expected,mode,*,rename_sample=False):
            script="""import sys
from pathlib import Path
sys.path.insert(0,str(Path('src').absolute()))
import selection
import time
run=selection.subprocess.run
def timed(*args,**kwargs):
    start=time.monotonic()
    try:return run(*args,**kwargs)
    except Exception as error:
        print("Selection helper",type(error).__name__,round(time.monotonic()-start,2),flush=True)
        raise
selection.subprocess.run=timed
result=selection.from_origin(sys.argv[1],sys.argv[2])
assert result==list(map(Path,sys.argv[3:])),(len(result),len(sys.argv)-3)
import os
if sys.argv[2]=="rename" and os.environ.get("FD_VERIFY_RENAME_SAMPLE")=="1":
    import notes_ui,rename_ui
    from unittest.mock import patch
    root=Path.cwd()/"样本甲"
    samples={root/"报告 A.txt":b"sample-A",root/"报告 B.md":b"sample-B"}
    if set(result)!=set(samples) or any(p.is_symlink() or p.read_bytes()!=data for p,data in samples.items()):
        raise RuntimeError("Unexpected selection, refusing fixture rename")
    def snapshot():
        return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
    before=snapshot()
    ui=notes_ui.Window()
    ui.root.withdraw()
    ui.selected=result
    e=rename_ui.present(ui)
    assert [f.path for f in e.files]==result
    e.edit.insert("1.end"," 修订")
    ui.root.update()
    expected=[result[0].stem+" 修订",result[1].stem]
    assert e.lines()==expected
    e.mode.set("增加字符")
    e.rule_fields()
    e.opts["position"].set("-1")
    for version in ("_v4","_v4.1"):
        e.opts["value"].set(version)
        ui.root.update()
        assert e.lines()==[stem+version for stem in expected],e.lines()
        assert snapshot()==before
    names=[stem+"_v4.1"+p.suffix for stem,p in zip(expected,result)]
    assert e.full()==names
    with patch.object(rename_ui.messagebox,"showerror") as errors,patch.object(
            rename_ui.messagebox,"askokcancel",side_effect=[False,True,True]) as confirm:
        e.commit_button.invoke()
        assert confirm.call_count==1 and e.full()==names and snapshot()==before
        e.commit_button.invoke()
        after=before.copy()
        for p,new in zip(result,names):
            after[new]=after.pop(p.name)
        assert snapshot()==after and e.undo_plan
        e.undo_button.invoke()
        assert confirm.call_count==3 and snapshot()==before and not e.undo_plan
        errors.assert_not_called()
    ui.root.destroy()
    print("PASS actual file edit, suffix preview, cancel, confirm, undo, original bytes",flush=True)
if sys.argv[2]=="tree" and len(result)==2:
    import notes_ui,tree_ui
    from unittest.mock import patch
    ui=notes_ui.Window()
    ui.root.withdraw()
    ui.selected=result
    ui.run=lambda task,done:done(task())
    tree_ui.present(ui)
    combo=next(widget for row in ui.main.winfo_children() for widget in row.winfo_children()
               if isinstance(widget,tree_ui.ttk.Combobox))
    with patch.object(ui.root,"clipboard_clear"),patch.object(ui.root,"clipboard_append") as copied:
        for i in (0,1,2):
            combo.current(i)
            ui.buttons[1].invoke()
            ui.buttons[2].invoke()
            assert copied.call_count==i+1,ui.msg.get()
            text=copied.call_args.args[0]
            assert "未选目录" not in text and "照片.png" not in text
            assert all(p.name in text for p in result)
            assert text.count("同名.txt")== (0 if i==1 else 2)
            if i==2:
                assert set(text.splitlines())=={str(Path(p.name)/"深层"/"同名.txt") for p in result}
    ui.root.destroy()
"""
            env=dict(os.environ,LOCALAPPDATA=str(base),APPDATA=str(base),FD_VERIFY_RENAME_SAMPLE=str(int(rename_sample)),
                     PATH=str(Path(os.environ["WINDIR"])/"System32"))
            subprocess.run([base/"runtime/python.exe","-B","-X","utf8","-c",script,
                            ",".join(map(str,ids)),mode,*expected],env=env,cwd=base,check=True,timeout=45)
        try:
            if "--rename-only" in sys.argv:
                root=folders[0]
                names=("报告 A.txt","报告 B.md")
                for name,data in zip(names,(b"sample-A",b"sample-B")):
                    (root/name).write_bytes(data)
                w=open_folder(root)
                ids=origin(w)
                verify_rust(ids)
                chosen=select(w,root,names[::-1])
                expect(ids,5)
                check(ids,chosen,"rename",rename_sample=True)
                return
            if "--tree-only" in sys.argv:
                root=folders[0]
                w=open_folder(root)
                ids=origin(w)
                verify_rust(ids)
                for names in [("资料","附录 乙"),("附录 乙","资料"),("资料","说明.txt")]:
                    chosen=select(w,root,names)
                    mixed="说明.txt" in names
                    expect(ids,0 if mixed else 4)
                    check(ids,[] if mixed else chosen,"tree")
                    print("PASS live Explorer folder selection",names,flush=True)
                return
            a,b=map(open_folder,folders[:2])
            first,second=origin(a),origin(b)
            assert first[0]!=second[0]
            left,right=select(a,folders[0]),select(b,folders[1])
            for ids,expected in ((first,left),(second,right)):
                verify_rust(ids)
                for mode in ("rename","convert","pdf=2"):
                    check(ids,expected,mode)
            check((first[0],first[1],second[2]),[],"rename")
            check((first[0],first[1]+1,first[2]),[],"convert")
            print("PASS two windows, selection order, mismatched view and PID")
            c=new_tab(a,folders[2])
            third=origin(c)
            assert third[0]==first[0] and third[2]!=first[2]
            active=select(c,folders[2])
            verify_rust(third)
            check(first,[],"rename")
            check(third,active,"rename")
            check(third,active,"pdf=2")
            check(second,right,"convert")
            verify_suggestion(c,folders[2],first,check)
            switch_back(first[0],folders[0])
            verify_rust(first)
            check(third,[],"rename")
            check(first,left,"convert")
            print("PASS hidden tab rejected, active tab and second window preserved")
        finally:
            for attempt in range(4):
                for h,w in list(views()):
                    if h in owned and h not in original:
                        try:
                            if folder(w) in folders:
                                w.Quit()
                                break
                        except pythoncom.com_error:pass
                time.sleep(.4)
            assert not any(h in owned for h,w in views()),"test tab still open"

if __name__=="__main__":
    run()
