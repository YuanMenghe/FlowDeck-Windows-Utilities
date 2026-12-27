"""Iterative, read-only folder preview. Skip junctions and reparse links."""
import json, os, stat, subprocess, sys, tempfile, threading, time
from pathlib import Path
from tkinter import StringVar,Toplevel
if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from ui_theme import tone
from tkinter import ttk, filedialog
from tkinter.scrolledtext import ScrolledText
from siyuan import Error

def _link(meta):
    return stat.S_ISLNK(meta.st_mode) or bool(getattr(meta,"st_file_attributes",0)&0x400)

def _native(root):
    if os.name!="nt":
        return Path(root)
    path=os.path.abspath(root)
    if path.startswith(("\\\\?\\","\\\\.\\")):
        return Path(path)
    if path.startswith("\\\\"):
        return Path("\\\\?\\UNC\\"+path[2:])
    return Path("\\\\?\\"+path)

def tree(root, files=True, cancel=None, limit=8*1024*1024, *, output=None, markdown=False, exclude=None, details=None):
    paths_only=files=="paths"
    selected=None
    if isinstance(root,(list,tuple)):
        selected=[Path(p) for p in root]
        if not 2<=len(selected)<=512 or len(set(selected))!=len(selected):
            raise Error("请重新选择同一目录下的文件夹。")
        root=selected[0].parent
        if not all(p.is_absolute() and p.name not in ("",".","..") and p.parent==root for p in selected):
            raise Error("请选择同一目录下的文件夹。")
    label=Path(root).name or str(root)
    root=_native(root)
    try:meta=root.lstat()
    except OSError:raise Error("无法读取根目录，请检查路径与权限。") from None
    if _link(meta):raise Error("根目录是链接或重解析点，请直接选择目标文件夹。")
    if not stat.S_ISDIR(meta.st_mode):raise Error("请选择可读取的文件夹。")
    lines=[]
    size=0
    def emit(line):
        nonlocal size
        if output is None:
            size+=len(line.encode("utf8",errors="replace"))+2
            if size>limit:raise Error("目录超出预览上限，请点「大目录导出」或选择较小的子目录。")
            lines.append(line)
        else:
            data=(("    "+line+"\n") if markdown else ("\n" if size else "")+line).encode("utf8")
            size+=len(data)
            if size>limit:raise Error("导出超过 512 MiB，请分文件夹导出。")
            output.write(data)
    if not paths_only:emit(label)
    counts=[0,0,0]
    # Keep only a bounded prefix of diagnostics, even for streamed exports.
    remaining=512*1024
    def note(path,reason):
        nonlocal remaining
        if details is None or remaining<=0 or len(details)>=1000:return
        relative=str(path.relative_to(root))
        line=reason+"    "+relative
        remaining-=len(line.encode("utf8",errors="replace"))+1
        if remaining>=0:details.append(line)
    if selected is None:
        stack=[(root, "", "", True, "")]
    else:
        # Build the visible root without enumerating any unselected siblings.
        stack=[]
        for p in reversed(sorted(selected,key=lambda x:x.name.casefold())):
            child=root/p.name
            try:meta=child.lstat()
            except OSError:raise Error("选中的文件夹已移动或不可读，请重新选择。") from None
            if _link(meta) or not stat.S_ISDIR(meta.st_mode):
                raise Error("选中项包含链接或非文件夹，请重新选择。")
            stack.append((child,"","├── " if stack else "└── ",True,""))
    while stack:
        if cancel and cancel.is_set():raise Error("已停止扫描。")
        path,prefix,branch,folder,skip=stack.pop()
        if branch:
            if not paths_only:
                emit(prefix+branch+path.name+skip)
            elif not folder and not skip:
                emit(str(path.relative_to(root)))
            counts[2 if skip else 0 if folder else 1]+=1
            if skip or not folder:continue
            if not paths_only:prefix+="    " if branch=="└── " else "│   "
        items=[]
        try:
            if _link(path.lstat()):
                if not paths_only:emit(prefix+"└── [跳过链接]")
                note(path,"链接或重解析点")
                counts[2]+=1
                continue
            with os.scandir(path) as entries:
                for e in entries:
                    if cancel and cancel.is_set():raise Error("已停止扫描。")
                    if exclude and e.name==exclude.name and path.samefile(exclude.parent):
                        continue
                    if len(items)>=200000:raise Error("单层目录超过 20 万项，请选择较小的子目录。")
                    try:meta=e.stat(follow_symlinks=False)
                    except OSError as exc:
                        reason="无访问权限" if isinstance(exc,PermissionError) else "无法读取属性"
                        if not files:
                            # Unknown entries may be files. Report only their parent
                            # in directory mode, including in copyable diagnostics.
                            note(path,reason+"（此目录内有条目类型未知，已隐藏名称）")
                            counts[2]+=1
                            continue
                        note(Path(e.path),reason)
                        items.append((True,e.name.casefold(),Path(e.path),"  [无法读取，已跳过]"))
                        continue
                    directory=stat.S_ISDIR(meta.st_mode)
                    if not files and not directory:continue
                    ref=_link(meta)
                    if ref:note(Path(e.path),"链接或重解析点")
                    items.append((not directory,e.name.casefold(),Path(e.path),"  [跳过链接]" if ref else ""))
        except OSError as exc:
            if not branch and not items:raise Error("无法读取根目录，请检查路径与权限。") from None
            note(path,"无访问权限" if isinstance(exc,PermissionError) else "目录未完整读取")
            items.append((True,"",Path("[无法读取，已跳过]")," "))
        items.sort(key=lambda i:(i[0],i[1]))
        for i in range(len(items)-1,-1,-1):
            not_dir,_,child,ref=items[i]
            stack.append((child,prefix,"└── " if i==len(items)-1 else "├── ",not not_dir,ref))
    return "\n".join(lines),counts

def _command():
    return [sys.executable,"-E","-P","-B","-X","utf8",str(Path(__file__).resolve()),"--scan"]

def scan_isolated(root,files,cancel,timeout=60,*,output=None,markdown=False,details=None):
    """Bound blocking filesystem calls by owning a separate disposable child."""
    if cancel.is_set():raise Error("已停止扫描。")
    direct=output is not None
    source=list(map(str,root)) if isinstance(root,(list,tuple)) else str(root)
    payload=json.dumps([source,files,markdown,output.name if direct else None]).encode()
    deadline=time.monotonic()+timeout
    with subprocess.Popen(_command(),stdin=subprocess.PIPE,stdout=output if direct else subprocess.PIPE,
                          stderr=subprocess.PIPE if direct else subprocess.DEVNULL,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as p:
        while True:
            remaining=deadline-time.monotonic()
            if cancel.is_set() or remaining<=0:
                if p.poll() is None:p.kill()
                p.communicate()
                raise Error("已停止扫描。" if cancel.is_set() else "扫描超时，请检查网络或缩小目录范围。")
            try:
                stdout,stderr=p.communicate(payload,timeout=min(.08,remaining))
                raw=stderr if direct else stdout
                break
            except subprocess.TimeoutExpired:
                payload=None
        if cancel.is_set():raise Error("已停止扫描。")
        if p.returncode:raise Error("扫描进程未完成，请检查路径与权限。")
        try:result=json.loads(raw)
        except ValueError:raise Error("未收到完整扫描结果，请重试。") from None
        if "error" in result:raise Error(result["error"])
        if details is not None:details[:]=result["details"]
        return result["text"],result["counts"]

if __name__=="__main__" and sys.argv[1:]==["--scan"]:
    root,mode,markdown,temp=json.load(sys.stdin)
    channel=sys.stderr.buffer if temp else sys.stdout.buffer
    details=[]
    try:
        if temp:
            text,counts=tree(root,mode,limit=512<<20,output=sys.stdout.buffer,
                             markdown=markdown,exclude=Path(temp),details=details)
            sys.stdout.buffer.flush()
        else:
            text,counts=tree(root,mode,details=details)
        result=dict(text=text,counts=counts,details=details)
    except Error as err:result=dict(error=str(err))
    except (OSError,UnicodeError):result=dict(error="目录导出失败，请检查权限、文件名和磁盘空间。")
    channel.write(json.dumps(result,ensure_ascii=False).encode("utf8","replace"))


class EmptyExport(Error):
    def __init__(self,counts):
        self.counts=counts
        super().__init__(f"没有可导出的内容。跳过 {counts[2]} 项。")

def export_tree(root,files,target,cancel,timeout=600,*,details=None):
    dest=_native(target)
    if dest.suffix.lower() not in (".txt",".md"):raise Error("请选择 .txt 或 .md 文件。")
    if os.path.lexists(dest):raise FileExistsError(dest)
    if cancel.is_set():raise Error("已停止扫描。")
    # Parent owns the temporary file even if the scanner gets stuck on a share.
    tmp=tempfile.NamedTemporaryFile(dir=dest.parent,prefix=".flowdeck-tree-",suffix=".tmp",delete=False)
    try:
        with tmp:
            _,counts=scan_isolated(root,files,cancel,timeout,output=tmp,markdown=dest.suffix.lower()==".md",details=details)
            if not os.fstat(tmp.fileno()).st_size:
                raise EmptyExport(counts)
            os.fsync(tmp.fileno())
        if cancel.is_set():raise Error("已停止扫描。")
        if os.name=="nt":os.rename(tmp.name,dest)
        else:os.link(tmp.name,dest)
        return counts
    finally:
        Path(tmp.name).unlink(missing_ok=True)

def save_tree(path,text):
    """Publish a complete preview without re-reading the source directory."""
    target=Path(path)
    if target.suffix.lower() not in (".txt",".md"):
        raise Error("请选择 .txt 或 .md 文件。")
    if not text:
        raise Error("目录树为空，请先刷新。")
    if target.suffix.lower()==".md":
        # An indented code block keeps literal backticks and HTML-like names inert.
        text="\n".join("    "+line for line in text.split("\n"))+"\n"
    dest=_native(target)
    fd,name=tempfile.mkstemp(dir=dest.parent,prefix=".flowdeck-tree-",suffix=".tmp")
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(text.encode("utf-8"))
        if os.name=="nt":
            os.rename(name,dest)
            name=None
        else:
            os.link(name,dest)
    finally:
        if name is not None:Path(name).unlink(missing_ok=True)
    return target


def report_window(ui,reports):
    dialog=Toplevel(ui.root)
    dialog.title("文件夹预览 · 跳过明细")
    dialog.transient(ui.root)
    body=ttk.Frame(dialog,padding=16)
    body.pack(fill="both",expand=True)
    ttk.Label(body,text="以下为扫描时的相对路径，未跟随链接。子目录无法读取时，里面的文件数量未知。",wraplength=520).pack(anchor="w")
    text=ScrolledText(body,width=72,height=16,wrap="char",font=("Microsoft YaHei UI",10),
                      bg=tone("#f5f8fc"),fg=tone("#203552"),relief="flat",padx=8,pady=8)
    text.pack(fill="both",expand=True,pady=10)
    chunks=[]
    for title,(count,lines) in reports.items():
        if not count:continue
        chunks.append(f"{title} · 跳过 {count} 项")
        chunks.extend(lines)
        if count>len(lines):chunks.append(f"另有 {count-len(lines)} 项未列出，明细最多显示 1000 项或 512 KiB。")
        chunks.append("")
    value="\n".join(chunks)
    text.insert("1.0",value)
    text.configure(state="disabled")
    def copy_details():
        dialog.clipboard_clear()
        dialog.clipboard_append(value)
        copy.configure(text="已复制明细")
    copy=ttk.Button(body,text="复制明细",command=copy_details)
    copy.pack(side="left")
    ttk.Button(body,text="关闭",command=dialog.destroy).pack(side="right")
    dialog.bind("<Escape>",lambda _:dialog.destroy())
    return dialog


def present(ui):
    ui.root.title("FlowDeck   ·   文件夹预览")
    ui.root.resizable(True,True)
    ui.main.pack_configure(fill="both",expand=True)
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    文件工具")
    ui.page("文件夹预览")
    path=ui.entry()
    entered=StringVar(master=ui.root)
    path.configure(textvariable=entered)
    bar=ui.row()
    mode=ttk.Combobox(bar,values=["文件夹和文件","仅文件夹","仅文件 · 相对路径"],state="readonly",width=18)
    mode.current(0)
    mode.pack(side="left",padx=(0,10))
    skipped=StringVar(master=ui.root)
    reports={}
    preview_details=[]
    view=ScrolledText(ui.main,width=70,height=17,wrap="none",font=("Consolas",10),relief="flat",bg=tone("#f5f8fc"),padx=10,pady=8)
    view.pack(fill="both",expand=True,pady=(12,0))
    horizontal=ttk.Scrollbar(ui.main,orient="horizontal",command=view.xview)
    horizontal.pack(fill="x",pady=(0,8))
    view.configure(xscrollcommand=horizontal.set)
    view.tag_configure("hit",background="#ffe49c",foreground="#243952")
    stop=threading.Event()
    completed=None
    selected=tuple(map(Path,getattr(ui,"selected",None) or ()))
    multiple=selected if len(selected)>1 else ()
    def options():
        return multiple or entered.get().strip().strip('"'),(True,False,"paths")[mode.current()]
    def unlock():
        path.state(["!disabled"])
        mode.state(["!disabled","readonly"])
    def show(value):
        view.configure(state="normal")
        view.delete("1.0","end")
        view.insert("1.0",value)
        view.xview_moveto(0)
        view.yview_moveto(0)
        view.configure(state="disabled")
    def invalidate(*_):
        nonlocal completed
        reports.clear()
        detail_button.pack_forget()
        if completed is not None:
            completed=None
            skipped.set("")
            show("")
            ui.msg.set("路径已改变，请按 Enter 刷新。")
    entered.trace_add("write",invalidate)
    def finish(pair):
        nonlocal completed
        if stop.is_set() or options()!=current:
            ui.msg.set("已停止扫描。")
            return
        data,(dirs,files,skip)=pair
        completed=current
        show(data)
        skipped.set(f"跳过 {skip} 项" if skip else "")
        record("当前预览",skip,preview_details)
        tip="Ctrl+F 查找，F3 下一项"
        if current[1]=="paths":
            tip="每行一个相对路径" if files else "没有可列出的文件"
        if skip:tip+="。点「跳过明细」查看原因"
        ui.msg.set(f"{dirs} 个文件夹    {files} 个文件    跳过 {skip} 项    ·    "+tip)
    current=None
    def released():
        if ui.busy:ui.root.after(50,released)
        else:unlock()
    def scan(*_):
        nonlocal completed,current
        if ui.busy:return
        completed=None
        skipped.set("")
        reports.clear()
        preview_details.clear()
        detail_button.pack_forget()
        show("")
        current=options()
        root,everything=current
        copy_button.configure(text="复制相对路径" if everything=="paths" else "复制目录树")
        if not root:
            ui.msg.set("请先选择文件夹。")
            return
        stop.clear()
        path.state(["disabled"])
        mode.state(["disabled"])
        ui.run(lambda:scan_isolated(root,everything,stop,details=preview_details),finish)
        released()
    def choose():
        nonlocal multiple
        folder=filedialog.askdirectory(mustexist=True,parent=ui.root)
        if folder:
            multiple=()
            path.state(["!readonly"])
            entered.set(folder)
            scan()
    def snapshot():
        if completed!=options():
            ui.msg.set("请先刷新当前目录。")
            return ""
        text=view.get("1.0","end-1c")
        if not text:ui.msg.set("没有可列出的文件。")
        return text
    def copy():
        text=snapshot()
        if not text:return
        ui.root.clipboard_clear()
        ui.root.clipboard_append(text)
        warning="。"+skipped.get()+"，可查看跳过明细。" if skipped.get() else ""
        ui.msg.set(("已复制相对路径" if completed[1]=="paths" else "已复制目录树")+warning)
    ui.button(bar,"选择文件夹…",choose,True)
    ui.button(bar,"刷新",scan)
    ttk.Button(bar,text="停止",command=stop.set).pack(side="left")
    ttk.Label(bar,textvariable=skipped,foreground=tone("#a64b24")).pack(side="left",padx=8)
    actions=ui.row()
    copy_button=ui.button(actions,"复制目录树",copy,True)
    def save(ext):
        text=snapshot()
        if not text:return
        label="相对路径" if completed[1]=="paths" else "目录树"
        dest=filedialog.asksaveasfilename(parent=ui.root,title="另存"+label,
            initialfile=label+ext,defaultextension=ext,confirmoverwrite=False,
            filetypes=[("文本文件" if ext==".txt" else "Markdown","*"+ext)])
        if not dest:return
        if Path(dest).suffix.lower()!=ext:
            ui.msg.set("请使用 "+ext+" 扩展名。")
            return
        if completed!=options():
            ui.msg.set("路径已改变，请先刷新。")
            return
        path.state(["disabled"])
        mode.state(["disabled"])
        ui.run(lambda:save_tree(dest,text),lambda p:ui.msg.set("已另存 "+p.name))
        released()
    ui.button(actions,"另存 TXT",lambda:save(".txt"))
    ui.button(actions,"另存 MD",lambda:save(".md"))
    query=ttk.Entry(actions,width=18)
    query.pack(side="left",fill="x",expand=True,padx=(8,4))
    def find(event=None):
        needle=query.get()
        if not needle:
            query.focus_set()
            ui.msg.set("输入要查找的名称，再按 Enter。")
            return "break"
        if completed!=options():
            ui.msg.set("请先刷新当前目录。")
            return "break"
        old=view.tag_ranges("hit")
        start=old[1] if old and view.get(*old).casefold()==needle.casefold() else "1.0"
        view.tag_remove("hit","1.0","end")
        pos=view.search(needle,start,stopindex="end",nocase=True,exact=True)
        if not pos and old:
            pos=view.search(needle,"1.0",stopindex="end",nocase=True,exact=True)
        if pos:
            view.tag_add("hit",pos,f"{pos}+{len(needle)}c")
            view.see(pos)
            ui.msg.set("定位到第 "+pos.split(".")[0]+" 行，按 Enter 继续查找。")
        else:
            ui.msg.set("当前目录树中没有匹配项。")
        return "break"
    def focus_search(event):
        query.focus_set()
        query.selection_range(0,"end")
        return "break"
    ui.button(actions,"查找下一个",find)
    def export():
        if ui.busy:return
        root,scope=options()
        if not root:
            ui.msg.set("请先选择文件夹。")
            return
        target=filedialog.asksaveasfilename(parent=ui.root,title="重新扫描并直接导出（最多 512 MiB，限时 10 分钟）",
            initialfile="相对路径" if scope=="paths" else "目录树",defaultextension=".txt",
            filetypes=[("文本文件","*.txt"),("Markdown","*.md")],confirmoverwrite=False)
        if not target:return
        stop.clear()
        path.state(["disabled"])
        mode.state(["disabled"])
        export_details=[]
        def task():
            try:return export_tree(root,scope,target,stop,details=export_details)
            except EmptyExport as exc:return EmptyExport(exc.counts)
        def done(counts):
            if isinstance(counts,EmptyExport):
                record("最近一次大目录导出",counts.counts[2],export_details)
                ui.msg.set(str(counts)+"未生成文件。"+("可查看跳过明细。" if counts.counts[2] else ""))
                return
            dirs,n,skip=counts
            record("最近一次大目录导出",skip,export_details)
            ui.msg.set(f"已导出 {Path(target).name} · {dirs} 个文件夹，{n} 个文件，跳过 {skip} 项。预览未更新。")
        ui.run(task,done)
        ui.msg.set("正在重新扫描并直接导出，按 Esc 可停止。")
        released()
    ui.button(bar,"大目录导出…",export)
    detail_button=ttk.Button(bar,text="跳过明细",command=lambda:report_window(ui,reports))
    def record(title,count,lines):
        reports[title]=(count,tuple(lines))
        if any(n for n,_ in reports.values()):detail_button.pack(side="left")
        else:detail_button.pack_forget()
    ui.root.bind("<Control-f>",focus_search)
    query.bind("<Return>",find)
    ui.root.bind("<F3>",find)
    def close():
        if ui.busy:
            stop.set()
            ui.root.after(80,close)
        else:ui.close()
    ui.root.protocol("WM_DELETE_WINDOW",close)
    ui.root.bind("<Escape>",lambda _:stop.set() if ui.busy else ui.close())
    mode.bind("<<ComboboxSelected>>",scan)
    path.bind("<Return>",scan)
    show("")
    ui.msg.set("扫描限时 60 秒，按 Esc 停止。不会展开快捷方式或目录链接。")
    if multiple:
        entered.set(f"仅预览选中的 {len(multiple)} 个文件夹 · "+"、".join(p.name for p in multiple))
        path.state(["readonly"])
        scan()
    elif selected:
        path.insert(0,str(selected[0]))
        scan()
