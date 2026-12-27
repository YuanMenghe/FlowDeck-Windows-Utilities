"""Local-only PDF page operations. Output is staged next to a new destination."""
from pathlib import Path
from contextlib import ExitStack
import tempfile
import os
import threading
import time
import re
import tkinter as tk
from ui_theme import tone
from tkinter import ttk,filedialog,messagebox
from siyuan import Error
from scan_local import IMAGES
from office_pdf import OFFICE

from file_formats import MERGE_EXTS

def _preference():
    return Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"merge-by-folder"

def grouped_default():
    try:return _preference().read_bytes()==b"1"
    except (KeyError,OSError):return False

def remember_grouped(enabled):
    path=_preference()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        out.write(b"1")
    try:os.replace(out.name,path)
    finally:Path(out.name).unlink(missing_ok=True)

def merge_plan(sources):
    """Number groups in first-seen order so equally named folders stay distinct."""
    groups={}
    for source in sources:
        parent=source.absolute().parent
        groups.setdefault(parent,[]).append(source)
    return [(f"{i:03} - {(p.name[:80] or '根目录')}.pdf",batch)
            for i,(p,batch) in enumerate(groups.items(),1)]

TITLES={2:"合并 PDF",3:"拆分 PDF",4:"提取页面",5:"删除页面",6:"PDF 转图片",9:"无密码副本"}

def _form_snapshot(pdf,doc,check):
    """Accept only a flat AcroForm whose entire field list maps to page widgets."""
    catalog=doc.pdf_catalog()
    if doc.get_sigflags()>0 or doc.xref_get_key(catalog,"Perms")[0]!="null":
        raise Error("签名或认证文档不支持另存无密码副本。")
    if doc.xref_get_key(catalog,"AcroForm/XFA")[0]!="null":
        raise Error("动态 XFA 表单暂不支持另存。")
    kind,fields=doc.xref_get_key(catalog,"AcroForm/Fields")
    if kind=="null" and not doc.is_form_pdf:return ()
    unsupported="仅支持独立文本框和复选框，签名、分组或复杂表单暂不支持。"
    if kind!="array" or not re.fullmatch(r"\[\s*(?:\d+\s+\d+\s+R\s*)*\]",fields):
        raise Error(unsupported)
    refs=[int(n) for n in re.findall(r"(\d+)\s+\d+\s+R",fields)]
    pending=set(refs)
    if len(pending)!=len(refs) or len(refs)!=doc.is_form_pdf:raise Error(unsupported)
    result=[]
    for page in doc:
        check()
        for widget in page.widgets():
            check()
            ref=widget.xref
            if (ref not in pending or widget.field_type not in (pdf.PDF_WIDGET_TYPE_TEXT,pdf.PDF_WIDGET_TYPE_CHECKBOX)
                    or any(doc.xref_get_key(ref,key)[0]!="null" for key in ("Kids","Parent","A","AA"))):
                raise Error(unsupported)
            pending.remove(ref)
            result.append((page.number,widget.field_type,widget.field_name,widget.field_value,
                           widget.field_flags,tuple(widget.rect),widget.text_maxlen,
                           doc.xref_get_key(ref,"AS"),doc.xref_get_key(ref,"DV")))
    if pending:raise Error(unsupported)
    return tuple(result)

def _save_authenticated(pdf, doc, password, stage, check):
    if not doc.is_pdf or not doc.needs_pass:
        raise Error("请选择需要输入打开密码的 PDF。")
    if not password or "\0" in password:
        raise Error("请填写有效的 PDF 密码。")
    auth=doc.authenticate(password)
    if not auth:
        raise Error("密码不正确，未生成副本。")
    if not auth & 4 and doc.permissions & 0xf3c != 0xf3c:
        raise Error("此 PDF 有额外权限限制，请使用所有者密码。")
    if not doc.page_count:raise Error("空文档不支持此操作。")
    fields=_form_snapshot(pdf,doc,check)
    check()
    doc.save(stage,encryption=pdf.PDF_ENCRYPT_NONE,garbage=1)
    check()
    with pdf.open(stage) as saved:
        if (saved.needs_pass or saved.xref_get_key(-1,"Encrypt")[0]!="null"
                or len(saved)!=len(doc)):
            raise Error("副本复核失败，未输出文件。")
        if _form_snapshot(pdf,saved,check)!=fields:
            raise Error("副本的表单字段或填入内容发生变化，未输出文件。")
        for i in range(len(doc)):
            check()
            if saved[i].rect!=doc[i].rect:
                raise Error("副本页面尺寸不符，未输出文件。")
    return len(doc)

def pages(spec,n):
    if not spec.strip():raise Error("请指定页码。")
    seq=[]
    for part in spec.replace("，",",").split(","):
        m=re.fullmatch(r"\s*([0-9]{1,6})(?:\s*-\s*([0-9]{1,6}))?\s*",part)
        if not m:raise Error("页码格式示例  1, 3-5, 8")
        a,b=int(m[1]),int(m[2] or m[1])
        if not 1<=a<=b<=n:raise Error(f"页码需在 1 到 {n} 之间，区间请从小到大。")
        if len(seq)+b-a+1>n:raise Error("页码存在重复，请检查。")
        seq.extend(range(a-1,b))
    if len(seq)!=len(set(seq)):raise Error("页码重复，请检查。")
    return seq

def _publish(stage,target,stop):
    # Windows may briefly hold handles to a newly rendered image directory.
    for delay in (0,.05,.15,.4):
        if delay:time.sleep(delay)
        if stop and stop.is_set():raise Error("已取消，未生成输出。")
        if os.path.lexists(target):raise Error("保存时发生同名冲突。")
        try:
            stage.rename(target)
            return
        except PermissionError as exc:
            if delay==.4 or getattr(exc,"winerror",None) not in (5,32):
                raise Error("无法保存，请检查目录权限及文件占用。") from None

def process(op,sources,target,spec="",stop=None,*,grouped=False,dpi=144):
    sources=list(map(Path,sources))
    if op not in TITLES or not sources or (op==2 and len(sources)<2) or (op not in (2,6) and len(sources)!=1):
        raise Error("合并需至少两份文件，转图片可多选，其余操作请选择一份。")
    if grouped and op!=2:raise Error("仅合并支持按目录分组。")
    if op==6 and dpi not in (96,144,200,300):raise Error("请选择支持的分辨率。")
    if not grouped and not (op==6 and len(sources)>1):
        return _write(op,sources,Path(target),spec,stop,dpi)
    plan=merge_plan(sources) if grouped else [
        (f"{i:03} - {src.stem[:80].rstrip(' .') or 'PDF'}",[src]) for i,src in enumerate(sources,1)]
    target=Path(target)
    if os.path.lexists(target):raise Error("输出目录已存在，请另选新名称。")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage=Path(tmp)/"groups"
        stage.mkdir()
        total=0
        for name,batch in plan:
            try:total+=_write(op,batch,stage/name,spec,stop,dpi)
            except Error as exc:raise Error(f"{name}  {exc}") from None
        if stop and stop.is_set():raise Error("已取消，未生成输出。")
        if os.path.lexists(target):raise Error("保存时发生同名冲突。")
        _publish(stage,target,stop)
        return total

def _write(op,sources,target,spec,stop,dpi):
    try:import pymupdf
    except (ImportError,OSError) as exc:
        raise Error("无法加载 PyMuPDF。请完整解压 Documents 或 Offline 版，使用系统 Python 时请安装 PyMuPDF。") from exc
    if op not in (3,6) and target.suffix.lower()!=".pdf":raise Error("请使用 PDF 扩展名。")
    if os.path.lexists(target):raise Error("输出已存在，请指定新的名称。")
    def check():
        if stop and stop.is_set():raise Error("已取消，未生成输出。")
    with ExitStack() as stack:
        work=Path(stack.enter_context(tempfile.TemporaryDirectory(dir=target.parent)))
        docs=[]
        for index,src in enumerate(sources):
            check()
            if not src.is_file():raise Error(f"找不到文件 {src.name}")
            item=src
            if src.suffix.lower()!=".pdf":
                if op!=2 or src.suffix.lower() not in MERGE_EXTS:raise Error(f"不支持此格式 {src.name}")
                from convert_local import convert
                try:item=convert(src,work/f"source-{index}.pdf",cancel=stop)
                except InterruptedError:raise Error("已取消，未生成输出。") from None
                except (RuntimeError,ValueError,OSError) as exc:
                    raise Error(f"无法转换 {src.name}。{exc}") from None
            check()
            try:doc=stack.enter_context(pymupdf.open(item))
            except (RuntimeError,ValueError,OSError):raise Error(f"无法读取 {src.name}，请检查文件是否损坏。") from None
            if op==9:
                stage=work/"copy.pdf"
                total=_save_authenticated(pymupdf,doc,spec,stage,check)
                check()
                if os.path.lexists(target):raise Error("保存时发生同名冲突。")
                _publish(stage,target,stop)
                return total
            if not doc.is_pdf or doc.needs_pass or not doc.page_count or doc.xref_get_key(-1,"Encrypt")[0]!="null":
                raise Error("请使用可直接打开且未加密的 PDF。")
            if op!=6 and (doc.is_form_pdf or doc.get_sigflags()>0):
                raise Error("表单或签名文档需要专门处理，已保留原件。")
            docs.append(doc)
        book=docs[0]
        count=len(book)
        parts=[]
        if op==2:parts=[[(d,0,len(d)-1) for d in docs]]
        elif op==3:
            if not re.fullmatch(r"[1-9]\d{0,5}",spec.strip()):raise Error("每份页数应为正整数。")
            size=int(spec)
            parts=[[(book,i,min(i+size,count)-1)] for i in range(0,count,size)]
        else:
            selected=pages(spec,count) if spec.strip() or op!=6 else list(range(count))
            if op==5:
                removed=set(selected)
                selected=[i for i in range(count) if i not in removed]
                if not selected:raise Error("至少保留一页。")
            parts=[[(book,i,i) for i in selected]]
        stage=work/"result"
        if op in (3,6):stage.mkdir()
        total=0
        for group in parts:
            check()
            if op==6:
                for doc,a,b in group:
                    check()
                    page=doc[a]
                    scale=dpi/72
                    if page.rect.get_area()*scale**2>32_000_000 or max(page.rect.width,page.rect.height)*scale>32000:
                        raise Error(f"第 {a+1} 页过大，请降低分辨率再导出。")
                    page.get_pixmap(dpi=dpi,alpha=False).save(stage/f"p{a+1:04}.png")
                    total+=1
                continue
            file=stage if op!=3 else stage/f"p{group[0][1]+1:04}-{group[-1][2]+1:04}.pdf"
            with pymupdf.open() as out:
                for doc,a,b in group:
                    check()
                    out.insert_pdf(doc,from_page=a,to_page=b)
                out.save(file,deflate=True,garbage=3)
            with pymupdf.open(file) as test:
                if len(test)!=sum(b-a+1 for _,a,b in group):raise Error("页数复核失败。")
                total+=len(test)
        check()
        if os.path.lexists(target):raise Error("保存时发生同名冲突。")
        _publish(stage,target,stop)
    return total

def present(ui,op):
    ui.root.title("FlowDeck   ·   PDF 工具")
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    PDF 工具")
    ui.page(TITLES[op])
    ui.label("仅在本机处理，不保存密码。副本可直接打开，含已填写的内容。支持独立文本框和复选框，暂不支持签名及复杂表单。"
             if op==9 else "仅在本机处理，输出为新文件。请核对页码和顺序。书签、跨页链接和交互元素可能丢失。")
    sources=[]
    multi=op in (2,6)
    box=tk.Listbox(ui.main,width=57,height=6 if multi else 2,exportselection=False,bg=tone("#f3f7fc"),borderwidth=0,relief="flat")
    box.pack(fill="x",pady=5)
    def refresh(selected):
        box.delete(0,"end")
        for i,f in enumerate(sources):
            prefix=f"{f.parent.name} / " if multi else ""
            box.insert("end",f"  {i+1}    {prefix}{f.name}")
        if sources:box.selection_set(selected);box.see(selected)
        ui.msg.set(str(sources[selected]) if sources else "请选择文件")
    def choose():
        types=[("PDF","*.pdf")]
        if op==2:types.insert(0,("PDF、图片与 Office"," ".join("*"+e for e in MERGE_EXTS)))
        files=filedialog.askopenfilenames(parent=ui.root,filetypes=types) if multi else [filedialog.askopenfilename(parent=ui.root,filetypes=types)]
        if not files or not files[0]:return
        if op==9:field.delete(0,"end")
        if not multi:sources.clear()
        sources.extend(Path(f) for f in files if Path(f) not in sources)
        refresh(len(sources)-1)
    def move(d):
        if not box.curselection():return
        i=box.curselection()[0]
        if d==0:sources.pop(i);refresh(max(0,i-1))
        elif 0<=i+d<len(sources):sources[i],sources[i+d]=sources[i+d],sources[i];refresh(i+d)
    row=ui.row()
    ui.button(row,"选择文件…",choose)
    if multi:
        for label,delta in (("上移",-1),("下移",1),("移除",0)):
            ui.button(row,label,lambda d=delta:move(d))
    if op==6:
        line=ui.row()
        ttk.Label(line,text="分辨率 (DPI)  ").pack(side="left")
        resolution=ttk.Combobox(line,values=(96,144,200,300),width=6,state="readonly")
        resolution.set("144")
        resolution.pack(side="left")
        ui.label("多份 PDF 各存一个子目录。页码应用于每份文件，任一超出范围时整批不输出。")
    if op==2:
        grouped=tk.BooleanVar(ui.root,value=grouped_default())
        option=ttk.Checkbutton(ui.row(),text="每个父文件夹合成一份 PDF，统一放入新目录",variable=grouped)
        option.pack(side="left")
        ui.buttons.append(option)
        ui.label("可多次添加 PDF、图片、DOCX、XLSX、PPTX。仅合并列表内文件，组内按列表顺序。Office 文件需安装对应桌面程序。")
    if op==9:
        ui.label("PDF 打开密码或所有者密码")
        field=ui.entry(hide=True)
        field.focus_set()
    elif op!=2:
        ui.label({3:"每份页数",4:"按输入顺序提取，例如 3, 1, 5-8",5:"副本中要去掉的页码，例如 2, 4-6",6:"导出 PNG 的页码，留空为全部"}[op])
        field=ui.entry("1" if op==3 else "")
    stop=threading.Event()
    def start():
        if not sources or (op==2 and len(sources)<2):ui.msg.set("请先选择足够的文件。");return
        spec=field.get() if op!=2 else ""
        if op==9 and not spec:
            ui.msg.set("请填写 PDF 密码。")
            field.focus_set()
            return
        dpi=int(resolution.get()) if op==6 else 144
        per_folder=op==2 and grouped.get()
        folder=op in (3,6) or per_folder
        opts=dict(title="指定新目录名称" if folder else "另存为",initialdir=sources[0].parent,
                  initialfile=sources[0].stem+"-"+TITLES[op]+("" if folder else ".pdf"))
        if not folder:opts.update(filetypes=[("PDF","*.pdf")],defaultextension=".pdf")
        name=filedialog.asksaveasfilename(parent=ui.root,confirmoverwrite=False,**opts)
        if not name:return
        if op==9:field.delete(0,"end")
        if op==5 and not messagebox.askokcancel("核对副本",f"副本将去掉第 {spec} 页，原件不变。"):return
        batch=tuple(sources)
        outputs=merge_plan(batch) if per_folder else []
        if per_folder:
            preview="\n".join(f"{file}    {len(items)} 个来源" for file,items in outputs[:8])
            if not messagebox.askokcancel("核对分组",f"共生成 {len(outputs)} 份 PDF\n{preview}",parent=ui.root):return
        stop.clear()
        def done(n):
            note=""
            if op==2:
                try:remember_grouped(per_folder)
                except (OSError,KeyError):note="（未保存分组偏好）"
            count=f"{len(outputs)} 份 PDF，共 " if per_folder else (f"{len(batch)} 份 PDF，共 " if op==6 else "")
            ui.msg.set(f"已输出 {count}{n} 页{note}\n{name}")
        ui.run(lambda:process(op,batch,name,spec,stop,grouped=per_folder,dpi=dpi),done)
    row=ui.row()
    ui.button(row,"选择输出位置并执行…",start,True)
    ttk.Button(row,text="取消",command=lambda:stop.set() if ui.busy else ui.close()).pack(side="left")
    if getattr(ui,"selected",None):
        sources.extend(ui.selected)
        refresh(0)
