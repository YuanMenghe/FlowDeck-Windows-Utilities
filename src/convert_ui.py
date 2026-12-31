"""A local-only, cancellable batch conversion page for FlowDeck."""
import os
import importlib.util
import re
import tkinter as tk
import shutil
import json
import tempfile
from pathlib import Path
import queue
import threading
from ui_theme import tone
from tkinter import filedialog, ttk, messagebox
from convert_local import convert, requirements, _calibre, source_version, check_version
from scan_local import IMAGES
import result_note


FORMATS = {
    ".docx": "Word", ".pdf": "PDF", ".md": "带图 Markdown",
    ".html": "单文件 HTML", ".epub": "EPUB", ".mobi": "MOBI",
    ".xlsx": "Excel 表格", ".pptx": "PowerPoint",
}


def preflight(files):
    inputs=sorted({f.suffix.lower() for f in files})
    routes={ext:requirements(ext) for ext in inputs}
    ready=[]
    details=[]
    for fmt,label in FORMATS.items():
        unsupported=[ext.upper().lstrip(".") or "无扩展名" for ext,row in routes.items() if fmt not in row]
        missing=sorted({dep for row in routes.values() for dep in row.get(fmt,[])})
        reasons=[]
        if unsupported:
            reasons.append("不适用 "+"、".join(unsupported[:5])+(" 等" if len(unsupported)>5 else ""))
        if missing:reasons.append("未检测到 "+"、".join(missing))
        if inputs and not reasons:ready.append(fmt)
        details.append(label+"    "+("，".join(reasons) or "可用"))
    if ".pdf" in inputs:
        details.append("\n扫描页另需 Tesseract 和中英文语言包。文字版 PDF 可直接提取。")
    return ready,"\n".join(details) if inputs else "请先选择文件。"


def common(files):
    return preflight(files)[0]


MODES = ("原目录", "子目录", "自定义")
SUBFOLDER = "FlowDeck 转换"


def pref_path():
    return Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"conversion.local.json"


def load_output():
    try:
        with pref_path().open(encoding="utf8") as f:
            data=json.loads(f.read(32768))
        mode,folder=data["mode"],data["folder"]
        if mode in MODES and isinstance(folder,str) and "\0" not in folder:
            if mode!="自定义" or Path(folder).is_absolute():
                return mode,folder
    except (KeyError,OSError,TypeError,ValueError):
        pass
    return MODES[0],""


def save_output(mode,folder):
    pref=pref_path()
    pref.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(dir=pref.parent,delete=False) as tmp:
        name=Path(tmp.name)
    try:
        name.write_text(json.dumps(dict(mode=mode,folder=folder),ensure_ascii=False),encoding="utf8")
        os.replace(name,pref)
    finally:
        name.unlink(missing_ok=True)


def occupied(path):
    return [path,path.with_name(path.stem+"_assets")] if path.suffix==".md" else [path]


DEFAULT_NAME="{原名}"
NAME_PRESETS=(DEFAULT_NAME,"{序号} {原名}","{目录} - {原名}","{原名}_{格式}","{序号} {原名}_转换版")
TOKENS=re.compile(r"\{(原名|序号|目录|格式)\}")


def output_stem(source,ext,pattern,index):
    if not isinstance(pattern,str) or not 1<=len(pattern)<=160:
        raise ValueError("命名规则需 1 至 160 个字符。")
    if re.search(r"[{}]",TOKENS.sub("",pattern)):
        raise ValueError("请使用列表中的占位符，检查花括号是否成对。")
    values={"原名":source.stem,"序号":f"{index+1:02}","目录":source.parent.name,
            "格式":ext.lstrip(".").upper()}
    stem=TOKENS.sub(lambda m:values[m[1]],pattern)
    if not stem.strip(" .") or stem.endswith((" ",".")) or re.search(r'[\\/:*?"<>|\x00-\x1f]',stem):
        raise ValueError(f"第 {index+1} 行文件名为空、含非法字符或末尾有空格或点。")
    if re.fullmatch(r"(?i:con|aux|nul|prn|conin\$|conout\$|(?:com|lpt)[0-9¹²³])",stem.partition(".")[0].rstrip()):
        raise ValueError(f"第 {index+1} 行使用了 Windows 保留名称。")
    return stem


def targets(files, ext, mode="原目录", folder="", reserved=(), *,pattern=DEFAULT_NAME,indices=None):
    """Plan each name once. convert() also refuses late conflicts at publish."""
    planned = {p for old in reserved for p in occupied(old)}
    if mode not in MODES:
        raise ValueError("请选择输出位置。")
    if mode=="自定义" and not (Path(folder).is_absolute() and Path(folder).is_dir()):
        raise ValueError("请重新选择可用的输出文件夹。")
    output = []
    for row,f in enumerate(files):
        index=row if indices is None else indices[row]
        stem=output_stem(f,ext,pattern,index)
        base=f.parent if mode=="原目录" else f.parent/SUBFOLDER if mode=="子目录" else Path(folder)
        for n in range(1, 10001):
            name = stem if n == 1 else f"{stem} ({n})"
            dst = base/(name + ext)
            items = occupied(dst)
            if any(len(i.name.encode("utf-16-le"))>510 for i in items):
                raise ValueError(f"第 {index+1} 行名称过长，请缩短命名规则。")
            if not any(i in planned or os.path.lexists(i) for i in items):
                planned.update(items)
                output.append(dst)
                break
        else:
            raise ValueError("同名文件太多，请先调整源文件名称。")
    return output


def parse_table_pages(value):
    from scan_local import table_pages
    value=value.strip()
    if not value:return ()
    if not re.fullmatch(r"[0-9]{1,3}(?:\s*[,，、]\s*[0-9]{1,3})*",value):
        raise ValueError("请填写页码，用逗号分隔，例如 3，6。")
    return table_pages([int(n) for n in re.split("[,，、]",value)])


def table_label(pages):
    if pages is None:return "仅原表"
    if not pages:return "自动匹配"
    return "另起表 "+ "、".join(map(str,pages))


def run_batch(pairs, cancel, results, create_subfolder=False,layout=None,table_rules=None,*,capture_results=False):
    # Each explicit retry starts a fresh batch, so it sees the updated files.
    queued=[]
    for src,dst in pairs:
        if cancel.is_set():break
        version=source_version(src)
        source=result_note.snapshot(src) if capture_results else None
        if source and source.identity!=version:
            source=None
        queued.append((src,dst,version,source))
    for i, (src, dst, version, source) in enumerate(queued):
        if cancel.is_set():
            break
        results.put((i, "处理中", ""))
        try:
            check_version(src,version)
            if create_subfolder:
                if dst.parent!=src.parent/SUBFOLDER:
                    raise ValueError("输出子目录发生变化，请重新规划。")
                dst.parent.mkdir(exist_ok=True)
                if dst.parent.is_symlink() or dst.parent.is_junction():
                    raise ValueError("输出子目录是链接，请更换输出位置。")
            options={"layout":layout} if layout is not None else {}
            published=[]
            review_pages=[]
            if dst.suffix.lower() != ".xlsx" and src.suffix.lower() in (".pdf",*IMAGES):
                options["review_pages"]=review_pages
            if capture_results:options["on_ready"]=published.append
            if dst.suffix.lower()==".xlsx" and table_rules and src in table_rules:
                options["new_tables"]=table_rules[src]
            convert(src,dst,cancel=cancel,**options)
        except InterruptedError:
            cancel.set()
            break
        except (ValueError, RuntimeError, TimeoutError, FileExistsError, FileNotFoundError) as e:
            results.put((i, "失败", str(e)))
        except Exception:
            results.put((i, "失败", "无法转换，请检查文件权限、可用空间和转换组件。"))
        else:
            # Bind the handoff before starting the next file. Tk may not
            # process this message until much later, after a path is reused.
            detail=""
            status="完成"
            if review_pages:
                pages="、".join(map(str,review_pages[:12]))
                remaining=f" 等 {len(review_pages)} 页" if len(review_pages)>12 else " 页"
                detail=f"第 {pages}{remaining} OCR 未完成，已保留原图。"
                status="需复核"
            if capture_results:
                result=result_note.Result(dst,source,"转换结果")
                if result.output and published!=[result.output.identity]:
                    results.put((i,"失败","输出文件已被替换或无法核对。已保留现有文件，请检查后重试。"))
                    continue
                results.put((i,status,detail,result))
            else:
                results.put((i,status,detail))
    results.put(None)


class Conversion:
    def __init__(self, ui):
        self.ui = ui
        self.files = []
        self.paths = []
        self.ext = None
        self.errors = {}
        self.review_notes = {}
        self.finished={}
        self.pattern=DEFAULT_NAME
        self.layout=None
        self.table_rules={}
        self.mode,self.folder=load_output()
        self.cancel = threading.Event()
        ui.root.title("FlowDeck   ·   文档转换")
        ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    本机工具")
        ui.page("文档转换")
        header=ui.row()
        ttk.Label(header,text="仅在本机转换，重名自动加序号。").pack(side="left",padx=(0,16))
        ui.button(header,"Word 另存无密码副本…",self.word_copy)
        from ui_theme import offer_office
        offer_office(ui, header, self.plan)
        line=ui.row()
        ttk.Label(line,text="保存到").pack(side="left",padx=(0,8))
        self.where=ttk.Combobox(line,values=MODES,state="readonly",width=10)
        self.where.set(self.mode)
        self.where.pack(side="left",padx=(0,8))
        self.where.bind("<<ComboboxSelected>>",self.change_output)
        self.browse=ui.button(line,"指定目录…",self.choose_folder)
        self.location=ttk.Label(line,wraplength=280)
        self.location.pack(side="left")
        row = ui.row()
        ui.button(row, "选择文件…", self.pick)
        self.naming=ui.button(row,"输出命名…",self.edit_names)
        self.template=ui.button(row,"排版模板…",self.edit_layout)
        self.tables=ui.button(row,"续表设置…",self.edit_tables)
        ui.button(row,"校对提表…",self.review_table)
        self.count = ttk.Label(row, text="可多选文件")
        self.count.pack(side="left")
        self.formats = ui.row()
        self.formats.columnconfigure((0, 1, 2), weight=1)
        self.hint = ttk.Label(ui.main, wraplength=510, foreground=tone("#476785"))
        self.hint.pack(anchor="w", pady=(10,0))
        table = ui.row()
        self.tree = ttk.Treeview(table, columns=("input","output","status"),
                                 show="headings", height=6, selectmode="browse")
        for key,title,size in [("input","原文件",215), ("output","输出文件",225), ("status","状态",78)]:
            self.tree.heading(key, text=title, anchor="w")
            self.tree.column(key, width=size)
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.detail)
        self.tree.bind("<Double-1>",self.retry_one)
        self.progress = ttk.Progressbar(ui.main, maximum=1)
        self.progress.pack(fill="x", pady=(12,0))
        row = ui.row()
        self.start = ui.button(row,"开始转换", self.begin, True)
        self.retry = ui.button(row,"重试失败项",self.retry_failed)
        self.stop = ui.button(row,"取消转换", self.abort)
        self.stop.state(["disabled"])
        self.to_notes=ttk.Button(row,text="存到思源…",command=self.archive,state="disabled")
        self.to_notes.pack(side="left",padx=(0,6))
        ui.button(row,"关闭", self.close)
        ui.root.protocol("WM_DELETE_WINDOW",self.close)
        self.plan()

    def word_copy(self):
        if self.ui.busy:return
        from convert_local import word_copy
        from siyuan import Error
        from tkinter import simpledialog
        ui=self.ui
        if len(self.files)==1 and self.files[0].suffix.lower()==".docx":
            source=self.files[0]
        else:
            path=filedialog.askopenfilename(parent=ui.root,title="选择有打开密码的 Word 文档",
                                            filetypes=[("Word 文档","*.docx")])
            if not path:return
            source=Path(path)
        password=simpledialog.askstring("Word 另存无密码副本",
            f"{source.name}\n请输入打开密码。仅在本机使用，副本无需密码即可打开。",
            parent=ui.root,show="•")
        if not password:return
        target=filedialog.asksaveasfilename(parent=ui.root,title="另存无密码副本",
            initialdir=source.parent,initialfile=source.stem+"-无密码副本.docx",
            defaultextension=".docx",filetypes=[("Word 文档","*.docx")],confirmoverwrite=False)
        if not target:return
        self.cancel.clear()
        def work():
            try:return word_copy(source,target,password,self.cancel)
            except (RuntimeError,ValueError,InterruptedError,TimeoutError) as exc:
                raise Error(str(exc)) from None
        controls=[*self.formats.winfo_children(),self.where,self.to_notes]
        disabled=[b for b in [*ui.buttons,*controls] if b.instate(["disabled"])]
        def restore():
            for widget in disabled:
                if widget.winfo_exists():widget.state(["disabled"])
        ui.run(work,lambda path:ui.msg.set(f"已另存无密码副本，原件不变。\n{path}"),
               locked=controls,on_finish=restore)
        if ui.busy:self.stop.state(["!disabled"])

    def edit_tables(self):
        if self.ui.busy or self.ext!=".xlsx":return
        selected=self.tree.selection()
        if not selected and len(self.files)!=1:
            self.ui.msg.set("请先在列表中点选一份 PDF 或多页 TIFF。")
            return
        index=int(selected[0]) if selected else 0
        source=self.files[index]
        if source.suffix.lower() not in (".pdf",".tif",".tiff") or index in self.finished:
            self.ui.msg.set("请选择尚未完成的 PDF 或多页 TIFF。")
            return
        current=self.table_rules.get(source,())
        dlg=tk.Toplevel(self.ui.root)
        dlg.title("续表设置")
        dlg.transient(self.ui.root)
        body=ttk.Frame(dlg,padding=18)
        body.pack(fill="both",expand=True)
        ttk.Label(body,text=str(source),wraplength=420).pack(anchor="w")
        combine=tk.BooleanVar(dlg,value=current is not None)
        all_files=tk.BooleanVar(dlg,value=False)
        def toggle():
            entry.state(["!disabled" if combine.get() else "disabled"])
        ttk.Checkbutton(body,text="另附疑似续表",variable=combine,command=toggle).pack(anchor="w",pady=8)
        ttk.Label(body,text="从这些页另起表（留空自动匹配）").pack(anchor="w")
        entry=ttk.Entry(body,width=42)
        entry.pack(fill="x",pady=5)
        entry.insert(0,"，".join(map(str,current or ())))
        toggle()
        ttk.Label(body,text="例如填 3，6，第 3、6 页就不接上页。每页原表始终保留。",wraplength=420).pack(anchor="w")
        eligible=[f for i,f in enumerate(self.files) if i not in self.finished and f.suffix.lower() in (".pdf",".tif",".tiff")]
        if len(eligible)>1:
            ttk.Checkbutton(body,text=f"同时应用到全部 {len(eligible)} 份未完成的 PDF / TIFF",variable=all_files).pack(anchor="w",pady=6)
        error=ttk.Label(body,foreground=tone("#994420"),wraplength=420)
        error.pack(anchor="w")
        def apply():
            try:pages=parse_table_pages(entry.get()) if combine.get() else None
            except ValueError as exc:
                error.configure(text=str(exc))
                return
            for f in eligible if all_files.get() else [source]:
                if pages==():self.table_rules.pop(f,None)
                else:self.table_rules[f]=pages
            self.update_table_button()
            self.ui.msg.set(table_label(pages)+" · "+str(source))
            dlg.destroy()
        buttons=ttk.Frame(body)
        buttons.pack(fill="x",pady=(6,0))
        ttk.Button(buttons,text="应用",style="Go.TButton",command=apply).pack(side="right")
        ttk.Button(buttons,text="取消",command=dlg.destroy).pack(side="right",padx=8)
        dlg.bind("<Escape>",lambda _:dlg.destroy())
        dlg.bind("<Return>",lambda _:apply())
        dlg.grab_set()
        entry.focus_set()

    def update_table_button(self):
        count=len(self.table_rules)
        self.tables.configure(text=f"续表设置 · {count}…" if count else "续表设置…")

    def review_table(self):
        if self.ui.busy:return
        import scan_local,table_ui
        if len(self.files)!=1 or ".xlsx" not in (req:=scan_local.requirements(self.files[0].suffix.lower())):
            self.ui.msg.set("请先选择一个 PDF 或一张图片，再校对提表。")
            return
        if req[".xlsx"]:
            self.ui.msg.set("当前缺少 "+"、".join(req[".xlsx"])+"，请使用 OCR 或离线整合版。")
            return
        source=self.files[0]
        table_ui.present(self.ui,None,document=source,new_tables=self.table_rules.get(source,()))

    def edit_layout(self):
        if self.ui.busy:return
        import word_layout
        def apply(data):
            self.layout=data
            self.plan(self.ext)
        word_layout.edit(self.ui.root,self.layout,apply)

    def edit_names(self):
        if self.ui.busy:return
        dlg=tk.Toplevel(self.ui.root)
        dlg.title("输出命名")
        dlg.transient(self.ui.root)
        frame=ttk.Frame(dlg,padding=18)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="选择预设，或输入自己的规则。扩展名自动添加。").pack(anchor="w")
        pattern=tk.StringVar(dlg,self.pattern)
        entry=ttk.Combobox(frame,values=NAME_PRESETS,textvariable=pattern,width=48)
        entry.pack(fill="x",pady=8)
        row=ttk.Frame(frame)
        row.pack(fill="x")
        def insert(token):
            if entry.selection_present():
                entry.delete("sel.first","sel.last")
            entry.insert("insert",token)
            entry.focus_set()
        for token in ("{原名}","{序号}","{目录}","{格式}"):
            ttk.Button(row,text=token,command=lambda t=token:insert(t)).pack(side="left",padx=(0,5))
        preview=ttk.Label(frame,wraplength=450,justify="left",foreground=tone("#236b62"))
        preview.pack(anchor="w",pady=12)
        ttk.Label(frame,text="序号按原列表排列。重名自动避让。规则仅用于本窗口。").pack(anchor="w")
        actions=ttk.Frame(frame)
        actions.pack(fill="x",pady=(10,0))
        def refresh(*_,full=False):
            files=self.files or [Path("示例目录")/"示例文档.docx"]
            try:
                names=targets(files if full else files[:3],self.ext or ".html",self.mode,self.folder,
                              pattern=pattern.get())
            except (ValueError,OSError) as err:
                preview.configure(text=str(err),foreground=tone("#b44632"))
                apply.state(["disabled"])
                return False
            text="\n".join(p.name for p in names[:3])
            if len(files)>3:text+=f"\n… 共 {len(files)} 份"
            preview.configure(text=text,foreground=tone("#236b62"))
            apply.state(["!disabled"])
            return True
        def accept(*_):
            if not refresh(full=True):return
            if pattern.get()!=self.pattern:
                if any(self.tree.set(i,"status") in ("完成","需复核","失败","已取消") for i in self.tree.get_children()):
                    if not messagebox.askyesno("重新规划","所有文件都将按新规则重新排队，已有输出会保留。继续吗？",
                                              parent=dlg,default="no"):return
                self.pattern=pattern.get()
                self.plan(self.ext)
            dlg.destroy()
        apply=ttk.Button(actions,text="应用",style="Go.TButton",command=accept)
        apply.pack(side="right")
        ttk.Button(actions,text="取消",command=dlg.destroy).pack(side="right",padx=5)
        ttk.Button(actions,text="恢复原名",command=lambda:pattern.set(DEFAULT_NAME)).pack(side="left")
        pattern.trace_add("write",refresh)
        dlg.bind("<Escape>",lambda _:dlg.destroy())
        entry.bind("<Return>",accept)
        dlg.grab_set()
        entry.focus_set()
        entry.selection_range(0,"end")
        refresh()

    def choose_folder(self):
        if self.ui.busy:return
        chosen=filedialog.askdirectory(parent=self.ui.root,title="选择输出目录",mustexist=True)
        if not chosen:
            self.where.set(self.mode)
            return
        self.where.set("自定义")
        self.folder=str(chosen)
        self.apply_output()

    def change_output(self,*_):
        if self.ui.busy:return
        if self.where.get()=="自定义":
            return self.choose_folder()
        self.folder=""
        self.apply_output()

    def apply_output(self):
        self.mode=self.where.get()
        self.plan(self.ext)
        try:save_output(self.mode,self.folder)
        except (KeyError,OSError):self.ui.msg.set("输出位置仅本次生效，无法保存本机偏好。")

    def pick(self):
        files = filedialog.askopenfilenames(parent=self.ui.root,title="选择一份或多份文档",
            filetypes=[("可转换文档","*.docx *.pptx *.xlsx *.pdf *.epub "+" ".join("*"+ext for ext in IMAGES)),
                       ("Office","*.docx *.pptx *.xlsx"),
                       ("图片"," ".join("*"+ext for ext in IMAGES)),("Word","*.docx"),("PDF","*.pdf"),("EPUB","*.epub")])
        if files:
            self.files = list(dict.fromkeys(map(Path,files)))
            self.table_rules.clear()
            self.plan()

    def plan(self, ext=None):
        if self.ui.busy:
            return
        self.ui.msg.set("")
        self.errors.clear()
        self.review_notes.clear()
        self.finished.clear()
        self.to_notes.state(["disabled"])
        self.retry.state(["disabled"])
        self.start.configure(text="开始转换")
        self.location.configure(text={"原目录":"各文件所在目录","子目录":"各原目录下的「"+SUBFOLDER+"」","自定义":self.folder}[self.mode])
        self.progress.configure(value=0, maximum=max(1,len(self.files)))
        options,self.report = preflight(self.files)
        self.ext = ext if ext in options else (options[0] if options and not ext else None)
        self.template.pack_forget()
        self.tables.pack_forget()
        if self.ext==".xlsx" and any(f.suffix.lower() in (".pdf",".tif",".tiff") for f in self.files):
            self.update_table_button()
            self.tables.pack(side="left",before=self.count,padx=3)
        if self.ext==".docx" and all(p.suffix.lower() in IMAGES or
                (p.suffix.lower()==".pdf" and importlib.util.find_spec("pymupdf")) for p in self.files):
            self.template.pack(side="left",before=self.count,padx=3)
            self.template.configure(text="已套用模板…" if self.layout else "排版模板…")
        for item in self.formats.winfo_children():
            item.destroy()
        for i, (suffix, label) in enumerate(FORMATS.items()):
            button = ttk.Button(self.formats,text=label,
                style="Go.TButton" if suffix == self.ext else "TButton",
                command=lambda s=suffix:self.plan(s))
            button.grid(row=i//3, column=i%3, padx=3, pady=3, sticky="ew")
            if suffix not in options:
                button.state(["disabled"])
        self.check=ttk.Button(self.formats,text="查看格式支持",command=self.show_support)
        self.check.grid(row=2,column=2,padx=3,pady=3,sticky="ew")
        if self.files:
            self.count.configure(text=f"共 {len(self.files)} 份")
        tip = "图片、扫描件和 DOCX 可导出阅读格式，EPUB 可转 MOBI。"
        if self.files and not options:
            tip = "没有共同可用格式。点「查看格式支持」检查缺少的组件，或按文件类型分批选择。"
        elif self.files and not self.ext:
            tip = "原目标格式已不可用，请重新选择。"
        elif self.ext==".pdf":
            tip = "每份文件独立输出 PDF。图片保留画面，多页 TIFF 一页一图。Office 将只读打开副本，无法隔离时跳过。"
        elif self.ext==".docx" and self.layout and self.template.winfo_manager():
            tip = f"按模板重排，正文 {self.layout['font']} {self.layout['size']:g} 磅。保留原页缩略图，请核对表格和分页。"
        elif self.ext in (".md",".html",".epub",".mobi",".docx") and any(p.suffix.lower()==".pdf" for p in self.files) and not importlib.util.find_spec("pymupdf"):
            tip = "使用本机 Word 提取文字版 PDF，分页及表格可能变化。扫描件请使用离线整合版。"
        elif self.ext in (".md",".html",".epub",".mobi") and not shutil.which("pandoc") and any(p.suffix.lower()==".docx" for p in self.files):
            tip = "使用内置阅读排版，仅提取 Word 正文、普通表格和嵌入图片。页眉页脚、动态域和复杂对象可能省略。请核对输出。"
        elif self.ext==".xlsx":
            tip = "每页保留原表，表头和列宽匹配时另附疑似续表。"
            if self.tables.winfo_manager():tip+="点选文件后打开「续表设置」，可指定另起表页码或仅保留原表。"
        elif self.ext==".pptx" or (self.ext in (".md",".docx") and any(p.suffix.lower() in (*IMAGES,".pdf") for p in self.files)):
            tip = "图片与扫描页使用中英文识字，最多 150 页。请核对推测列、标记数值与原图。"+(" Markdown 配图在 _assets 文件夹。" if self.ext==".md" else "")
        elif self.ext == ".md":
            tip = "图片放在配套的 _assets 文件夹。移动或分享时请一起带上。"
        elif self.ext==".html" and any(p.suffix.lower() in (*IMAGES,".pdf") for p in self.files):
            tip = "生成离线对照网页。点击文字或原图可双向定位，支持放大并标出待核对位置。"
        elif self.ext in (".epub",".mobi") and any(p.suffix.lower() in (*IMAGES,".pdf") for p in self.files):
            tip = "扫描页在本机识字，使用内置排版并附原页图片，请核对识别结果和表格。"
        if self.ext==".mobi" and options:
            tip = ("使用本机 calibre。" if _calibre() else "内置 MOBI6 适合旧款阅读器，复杂表格和样式可能简化。")+tip
        self.hint.configure(text=tip)
        self.tree.delete(*self.tree.get_children())
        try:
            self.paths = targets(self.files,self.ext,self.mode,self.folder,pattern=self.pattern) if self.ext else []
        except (ValueError,OSError) as exc:
            self.paths = []
            self.ui.msg.set(str(exc))
        for i,f in enumerate(self.files):
            self.tree.insert("","end",iid=str(i),values=(f.name,
                self.paths[i].name if self.paths else "—", "待转换" if self.paths else "不可用"))
        self.start.state(["!disabled" if self.paths else "disabled"])

    def show_support(self):
        _,self.report=preflight(self.files)
        messagebox.showinfo("本机格式支持",self.report,parent=self.ui.root)

    def archive(self):
        selection=self.tree.selection()
        if not self.ui.busy:
            if not selection and len(self.finished)!=1:
                self.ui.msg.set("请先点选一行已完成的成品。")
                return
            index=int(selection[0]) if selection else next(iter(self.finished))
            result_note.present(self.ui,self.finished.get(index))

    def detail(self,*_):
        selected = self.tree.selection()
        ready=(int(selected[0]) in self.finished if selected else bool(self.finished)) and not self.ui.busy
        self.to_notes.state(["!disabled" if ready else "disabled"])
        if selected and not self.ui.busy:
            i = int(selected[0])
            text = self.errors.get(i) or self.review_notes.get(i)
            info=text or str(self.paths[i] if self.paths else self.files[i])
            if self.ext==".xlsx" and self.files[i] in self.table_rules:
                info=table_label(self.table_rules[self.files[i]])+" · "+info
            self.ui.msg.set(info)

    def retry_failed(self):
        self.begin(retry=True)

    def retry_one(self,event):
        row=self.tree.identify_row(event.y)
        if row and self.tree.set(row,"status")=="失败":
            self.begin(retry=True,only=int(row))

    def begin(self,retry=False,only=None):
        if self.ui.busy or not self.paths:
            return
        self.active=[i for i in range(len(self.files)) if (only is None or i==only) and
                     (self.tree.set(str(i),"status")=="失败" if retry else
                      self.tree.set(str(i),"status") in ("待转换","已取消"))]
        if not self.active:return
        if retry or self.tree.set(str(self.active[0]),"status")=="已取消":
            reserved=[path for i,path in enumerate(self.paths) if i not in self.active]
            try:
                paths=targets([self.files[i] for i in self.active],self.ext,self.mode,self.folder,reserved,
                              pattern=self.pattern,indices=self.active)
            except (ValueError,OSError) as exc:
                self.ui.msg.set(str(exc))
                return
            for i,path in zip(self.active,paths):
                self.paths[i]=path
                self.tree.set(str(i),"output",path.name)
        self.progress.configure(value=0,maximum=len(self.active))
        self.ui.busy = True
        self.to_notes.state(["disabled"])
        self.where.state(["disabled"])
        for b in self.ui.buttons + self.formats.winfo_children():
            b.state(["disabled"])
        self.stop.state(["!disabled"])
        self.cancel.clear()
        self.results = queue.Queue()
        pairs = [(self.files[i],self.paths[i]) for i in self.active]
        layout=self.layout if self.ext==".docx" and self.template.winfo_manager() else None
        rules=self.table_rules.copy() if self.ext==".xlsx" else None
        threading.Thread(target=run_batch,args=(pairs,self.cancel,self.results,self.mode=="子目录",layout,rules),
                         kwargs={"capture_results":True},daemon=True).start()
        self.poll()

    def poll(self):
        while True:
            try:
                item = self.results.get_nowait()
            except queue.Empty:
                self.ui.root.after(80,self.poll)
                return
            if item is None:
                self.ui.busy = False
                success = 0
                for row in self.tree.get_children():
                    status = self.tree.set(row,"status")
                    if status in ("完成","需复核"):
                        success += 1
                    elif status != "失败":
                        self.tree.set(row,"status","已取消")
                opts = common(self.files)
                self.check.state(["!disabled"])
                for widget, ext in zip(self.formats.winfo_children(),FORMATS):
                    if ext in opts:
                        widget.state(["!disabled"])
                for b in self.ui.buttons:
                    if b not in (self.start,self.stop,self.retry):
                        b.state(["!disabled"])
                self.where.state(["!disabled"])
                if self.errors:self.retry.state(["!disabled"])
                if success+len(self.errors)<len(self.files):
                    self.start.configure(text="继续转换")
                    self.start.state(["!disabled"])
                self.stop.state(["disabled"])
                self.detail()
                review=f"（{len(self.review_notes)} 份需复核）" if self.review_notes else ""
                self.ui.msg.set(f"完成 {success} 份{review}，失败 {len(self.errors)} 份，取消 "
                    f"{len(self.files)-success-len(self.errors)} 份。点击查看详情，双击失败行单独重试。")
                return
            position,status,error = item[:3]
            i=self.active[position]
            self.tree.set(str(i),"status",status)
            self.tree.see(str(i))
            if status == "处理中":
                self.errors.pop(i,None)
                self.review_notes.pop(i,None)
                self.ui.msg.set(f"正在转换 {position+1} / {len(self.active)}   {self.files[i].name}")
            else:
                self.progress.configure(value=position+1)
                if status in ("完成","需复核"):
                    self.finished[i]=item[3]
                if status=="需复核":
                    self.review_notes[i]=error
                elif error:
                    self.errors[i] = error

    def abort(self):
        self.cancel.set()
        self.stop.state(["disabled"])
        self.ui.msg.set("正在停止，已完成的输出将保留。")

    def close(self):
        if self.ui.busy:
            self.abort()
        else:
            self.ui.close()


def present(ui):
    page=Conversion(ui)
    items=getattr(ui,"selected",[])
    if items:
        page.files=items
        page.plan()
    return page
