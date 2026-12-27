"""Resolve an Explorer selection only for the exact visible shell view sent by Rust."""
import json, os, subprocess, sys
from pathlib import Path

def compatible(mode,paths):
    if not paths or len(paths)>512 or len(set(paths))!=len(paths):return False
    if not all(p.is_absolute() for p in paths):return False
    if mode=="tree":
        return (len(paths)==1 or all(p.name and p.parent==paths[0].parent for p in paths)) and all(p.is_dir() for p in paths)
    if not all(p.is_file() for p in paths):return False
    if mode.startswith("pdf="):
        if mode=="pdf=2":
            from file_formats import MERGE_EXTS
            return all(p.suffix.lower() in MERGE_EXTS for p in paths)
        return (mode=="pdf=6" or len(paths)==1) and all(p.suffix.lower()==".pdf" for p in paths)
    if mode=="translate":
        from file_formats import HANDOFF_DOCUMENTS
        return len(paths)==1 and paths[0].suffix.lower() in HANDOFF_DOCUMENTS
    if mode=="rename":return len({p.parent for p in paths})==1
    if mode=="import":return len(paths)<=20
    return mode=="convert"

def read_items(browser,limit=512):
    items=browser.Document.SelectedItems()
    n=items.Count
    if not 1<=n<=limit:return []
    paths=[]
    for i in range(n):
        entry=items.Item(i)
        if not entry.IsFileSystem or not entry.Path:return []
        paths.append(entry.Path)
    return paths

def exact(origin,windows,valid,view,read=read_items):
    if not valid(origin):return []
    matches=[]
    for browser in windows:
        try:
            if view(browser)==origin[2]:matches.append(browser)
        except Exception:
            continue
    if len(matches)!=1 or not valid(origin):return []
    selected=read(matches[0])
    if not valid(origin) or view(matches[0])!=origin[2]:return []
    # If navigation or a new selection occurred during enumeration, ask manually.
    return selected if read(matches[0])==selected and valid(origin) and view(matches[0])==origin[2] else []

def active_tab(g,hwnd,child):
    tab=g.FindWindowEx(hwnd,0,"ShellTabWindowClass",None)
    if not tab:return True
    _,_,width,height=g.GetClientRect(hwnd)
    # Explorer can leave background views visible, even at identical bounds.
    # Match Rust's direct child hit test, including while the panel has focus.
    return (width>0 and height>0 and not g.IsIconic(hwnd) and g.IsWindowVisible(tab)
            and g.IsChild(tab,child)
            and g.ChildWindowFromPointEx(hwnd,(width//2,height//2),7)==tab)

def context(origin):
    import win32gui as g, win32process, pythoncom as com, win32com.client as wc
    from win32com.shell import shell
    hwnd,pid,child=origin
    def valid(ids):
        if not g.IsWindow(hwnd) or not g.IsWindowVisible(child) or not g.IsChild(hwnd,child):return False
        return (g.GetClassName(child)=="SHELLDLL_DefView" and g.GetAncestor(child,2)==hwnd and
                active_tab(g,hwnd,child) and
                all(win32process.GetWindowThreadProcessId(h)[1]==pid for h in (hwnd,child)))
    def view(w):
        provider=w._oleobj_.QueryInterface(com.IID_IServiceProvider)
        browser=provider.QueryService(shell.SID_STopLevelBrowser,shell.IID_IShellBrowser)
        return browser.QueryActiveShellView().GetWindow()
    if not valid(origin):return [],valid,view
    name=g.GetClassName(hwnd)
    windows=wc.Dispatch("Shell.Application").Windows()
    found=[]
    if name in ("Progman","WorkerW"):
        handle=wc.VARIANT(com.VT_BYREF|com.VT_I4,0)
        found.append(windows.FindWindowSW(wc.VARIANT(com.VT_I4,0),wc.VARIANT(com.VT_I4,0),8,handle,1))
    elif name in ("CabinetWClass","ExploreWClass"):
        for i in range(windows.Count):
            try:
                w=windows.Item(i)
                if int(w.HWND)==hwnd:found.append(w)
            except Exception:continue
    return found,valid,view

def from_origin(origin,mode):
    if not origin:return []
    try:
        fields=origin.split(",")
        if len(fields)!=3 or not all(x.isascii() and x.isdecimal() and 1<=int(x)<2**64 for x in fields):return []
        result=subprocess.run([sys.executable,"-E","-P","-B",str(Path(__file__).resolve()),mode,*fields],
            timeout=6,check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        return [Path(s) for s in json.loads(result.stdout)]
    except Exception:return []

if __name__=="__main__":
    # -P excludes the source directory. Import sibling format lists from the
    # shipped application only, never from the selected file's folder.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    ids=tuple(map(int,sys.argv[2:]))
    candidates=exact(ids,*context(ids))
    ok=compatible(sys.argv[1],list(map(Path,candidates)))
    sys.stdout.buffer.write(json.dumps(candidates if ok else []).encode("ascii"))
