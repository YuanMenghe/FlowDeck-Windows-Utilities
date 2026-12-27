"""Explicit, one-shot handoff of a finished local result to a new SiYuan note."""
import hashlib
import io
from html import unescape
import os
from pathlib import Path
import stat
from urllib.parse import unquote
import queue
import re
import threading
import tkinter as tk
from ui_theme import tone
from tkinter import ttk,messagebox
from zipfile import ZipFile
import note_import as files
import siyuan as sy

ARCHIVE={"html","htm","mobi","bmp","webp","tif","tiff"}
ALLOWED=files.TYPES|ARCHIVE|{"markdown"}


def snapshot(path):
    try:
        return files._file(Path(path).absolute(),types=ALLOWED)
    except (sy.Error,OSError,ValueError):
        return None


def checked(item):
    sy.require(item and snapshot(item.path)==item,"文件已变化或不再可用，请重新选择文件导入。")
    return files._read(item)


def readable(item):
    raw=checked(item)
    if item.ext=="docx":
        from lxml import etree
        from translation_draft import _paragraphs
        from word_visibility import Visibility
        with ZipFile(io.BytesIO(raw)) as z:
            visibility=Visibility(z)
            part=z.getinfo("word/document.xml")
            sy.require(part.file_size<=8*files.MIB,"正文太大，请只保存附件。")
            root=etree.fromstring(z.read(part),etree.XMLParser(resolve_entities=False,load_dtd=False,no_network=True))
            sy.require(not root.getroottree().docinfo.doctype,"文档结构不支持正文提取。")
        text="\n".join(t for _,t in _paragraphs(root,keep_breaks=True,visibility=visibility) if t.strip())
    else:
        sy.require(item.ext in ("md","markdown","txt"))
        text=raw.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n")
    sy.require(text.strip() and "\x00" not in text and len(text.encode())<=256*1024,
               "正文为空或超过 256 KiB，请只保存附件。")
    return text


def attachment(item):
    data=checked(item)
    ext=item.ext
    if ext in ARCHIVE:
        buf=io.BytesIO()
        with ZipFile(buf,"w") as z:
            z.writestr(item.path.name,data)
        data,ext=buf.getvalue(),"zip"
    elif ext in ("md","markdown"):
        ext="txt"
    if ext=="pdf":
        sy.require(data.startswith(b"%PDF-"),"PDF 文件头无效。")
    if ext in files.IMAGES:
        sy.require(data.startswith((b"\x89PNG\r\n\x1a\n",b"\xff\xd8\xff",b"GIF87a",b"GIF89a")),"图片格式无效。")
    sy.require(len(data)<=16*files.MIB,"打包后单个附件超过 16 MiB。")
    return data,ext


_PHOTO=re.compile(r"""!\[[^\]\n]{0,300}\]\(([^()\n]{1,1024})\)|<img\b[^>]{0,2048}>""",re.I)
_SRC=re.compile(r"""\ssrc\s*=\s*(["'])(.*?)\1""",re.I)


def _references(text):
    # Only return strings for matching against a local inventory. A document
    # cannot supply a path for a filesystem operation or a URL for a request.
    for line,literal in files.markdown_lines(text,keepends=True):
        if literal:
            yield line,None
            continue
        pos=last=0
        in_code=False
        for match in _PHOTO.finditer(line):
            in_code^=bool(line[last:match.start()].count(chr(96))%2)
            last=match.end()
            if in_code or (match.start() and line[match.start()-1]=="\\"):
                continue
            src=_SRC.search(match[0]) if match[1] is None else None
            raw=match[1] if match[1] is not None else unescape(src[2]) if src else ""
            key=unquote(raw.strip().strip("<>")).removeprefix("./")
            yield line[pos:match.start()],None
            yield "",key
            pos=match.end()
        yield line[pos:],None


def candidates(item,text):
    sy.require(item.ext in ("md","markdown") and text==readable(item),"请先预览当前 Markdown 正文。")
    refs=[key for _,key in _references(text) if key is not None]
    folder=item.path.with_name(item.path.stem+"_assets")
    inventory={}
    def scan(directory):
        try:
            info=directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or getattr(info,"st_file_attributes",0)&0x400:
                return
            with os.scandir(directory) as entries:
                for i,entry in enumerate(entries):
                    sy.require(i<4096,"配图目录文件过多，请使用手动导入。")
                    if directory==folder and entry.name=="media":
                        scan(folder/"media")
                    elif Path(entry.name).suffix.lower()[1:] in files.IMAGES:
                        inventory[Path(entry.path).relative_to(item.path.parent).as_posix()]=entry.path
        except OSError:
            return
    if refs:scan(folder)
    found={}
    for key in dict.fromkeys(refs):
        if key in inventory:
            value=snapshot(inventory[key])
            if value and value.ext in files.IMAGES:found[key]=value
    return tuple(found.values()),sum(key not in found for key in refs)


def _photo(item):
    from PIL import Image,ImageOps
    with Image.open(io.BytesIO(checked(item)),formats=("JPEG","PNG","GIF")) as original:
        sy.require(original.width*original.height<=16_000_000 and not getattr(original,"is_animated",False),
                   "配图超过 1600 万像素或为动图，请移除后再试。")
        pic=ImageOps.exif_transpose(original).convert("RGBA")
        pic.info.clear()
        data=io.BytesIO()
        pic.save(data,format="PNG")
    sy.require(data.tell()<=12_000_000,"单张配图处理后超过 12 MB，请缩小后重试。")
    return data.getvalue()


def illustrated(text,paths):
    parts=[]
    for fragment,key in _references(text):
        if key is not None:
            parts.append("\n\n![配图]("+paths[key]+")\n\n" if key in paths else "〔图片未导入〕")
        elif fragment:
            parts.append(sy.plain(fragment)+("\n\n" if fragment.endswith(("\n","\r")) else ""))
    return "".join(parts).strip()


def body_digest(text):
    # SiYuan exports can add a trailing newline or use CRLF.
    return hashlib.sha256(text.replace("\r\n","\n").rstrip("\n").encode("utf-8")).digest()


class Result:
    def __init__(self,output,source,role):
        self.output=snapshot(output)
        self.source=source
        self.role=role
        self.doc_id=""
        self.receipt=None
        self.assets={}
        self.links_hash=None
        self.body_hash=None
        self.started=False
        self.target=None
        self.sent_options=(False,False)
        self.sent_images=0
        self.lock=threading.Lock()

    def send(self,client,*,agreed=False,include=False,body="",pictures=()):
        sy.require(agreed is True,"未确认上传")
        with self.lock:
            sy.require(not self.started,"已提交，请先核对思源，未重复写入。")
            client.check_config()
            sy.node(client.notebook)
            chosen=[(self.role,self.output)]
            if include:chosen.append(("原文件",self.source))
            payloads=[(label,item,*attachment(item)) for label,item in chosen]
            if body:
                sy.require(body==readable(self.output),"正文发生变化，请重新预览。")
            content=sy.plain(body) if body else ""
            image_data={}
            if pictures:
                allowed,_=candidates(self.output,body)
                sy.require(len(set(pictures))==len(pictures)<=18 and all(f in allowed for f in pictures),
                           "配图已变化、重复或超过 18 张，请重新选择。")
                total=sum(len(data) for _,_,data,_ in payloads)
                for item in pictures:
                    key=item.path.relative_to(self.output.path.parent).as_posix()
                    try:data=_photo(item)
                    except (OSError,ValueError):raise sy.Error("配图损坏，请检查后重试。") from None
                    total+=len(data)
                    sy.require(total<=32*files.MIB,"附件及配图合计超过 32 MiB。")
                    image_data[key]=data
                size=sum(len(image_data[key]) for _,key in _references(body) if key in image_data)
                sy.require(size<=24_000_000,"配图合计超过离线分享上限 24 MB（含重复显示）。")
                content=illustrated(body,{key:"assets/"+"x"*180 for key in image_data})
            sy.require(len(content.encode())<files.MIB-8192,"正文过长，请只保存附件。")
            self.target=(client.u.geturl(),client.notebook)
            self.sent_options=(include,bool(body))
            self.sent_images=len(image_data)
            self.started=True
            links=[]
            try:
                def upload(data,ext):
                    path=sy.safe_asset(client.upload_attachment(data,ext))
                    sy.require(re.fullmatch(r"assets/[\w.-]{1,180}",path),"思源资源路径异常。")
                    sy.require(path not in self.assets or self.assets[path]==hashlib.sha256(data).digest(),
                               "不同附件返回了同一路径，尚未创建文档。")
                    self.assets[path]=hashlib.sha256(data).digest()
                    return path
                for label,item,data,ext in payloads:
                    path=upload(data,ext)
                    name=item.path.name+(".zip" if item.ext in ARCHIVE else ".txt" if item.ext in ("md","markdown") else "")
                    links.append(label+"  ["+sy.plain(name)+"]("+path+")")
                text="\n\n".join(links)
                # Bind each role and displayed filename to its exact destination.
                self.links_hash=body_digest(text)
                if image_data:
                    content=illustrated(body,{key:upload(data,"png") for key,data in image_data.items()})
                if content:
                    self.body_hash=body_digest(content)
                    text+="\n\n## 正文\n\n"+content
                result=client.save(text=text,title=self.role+" "+self.output.path.stem,markdown=True)
                self.doc_id=sy.node(result["id"])
                return self.doc_id
            except sy.Unconfirmed as exc:
                if exc.book and exc.path:
                    self.receipt=sy.Unconfirmed("待核对",exc.book,exc.path)
                raise sy.Error("未收到完整写入回执。可能已保存，请先核对，未自动重试。") from None
            except sy.Error as exc:
                raise sy.Error(f"{exc} 已确认上传 {len(self.assets)} 个附件。请检查思源后再决定是否重新导入。") from None

    def verify(self,client):
        sy.require(self.target==(client.u.geturl(),client.notebook),"保存目标已变更，无法核对。")
        client.check_config()
        if self.receipt:
            doc=client.check_creation(self.receipt)
        else:
            sy.require(self.doc_id,"缺少文档回执，请在思源中手动核对。")
            doc=client.resolve(self.doc_id)
        sy.require(doc["notebook"]==client.notebook,"文档不在原笔记本。")
        exported=client._export(doc["id"])
        sy.require(exported["hPath"]==doc["path"],"文档路径已变化。")
        links,heading,body=sy.export_body(exported).partition("\n\n## 正文\n\n")
        if self.body_hash is not None:
            sy.require(heading and body_digest(body)==self.body_hash,
                       "正文与提交时不一致，可能尚未同步或排版已变化。请在思源核对，未重复写入。")
        sy.require(body_digest(links)==self.links_hash,
                   "附件名称、顺序或链接与提交时不一致，请在思源核对。未重复写入。")
        for path,digest in self.assets.items():
            sy.require("]("+path+")" in exported["content"],"未找到匹配的附件引用，请稍后再核对。")
            sy.require(hashlib.sha256(client.asset(path)).digest()==digest,"附件与提交内容不符，请人工核对。")
        self.doc_id=doc["id"]
        self.receipt=None
        return self.doc_id


def describe(item):
    if not item:return "文件不可用，需本机普通文件，单件至多 16 MiB，.md 至多 256 KiB"
    kind="（单文件 ZIP）" if item.ext in ARCHIVE else "（TXT 附件）" if item.ext in ("md","markdown") else ""
    return f"{item.path.name}  ·  {item.size:,} 字节{kind}"


def present(ui,result):
    if ui.busy or not result:return
    if not result.output:
        ui.msg.set(describe(None))
        return
    try:
        client=sy.Client.from_config()
        sy.node(client.notebook)
    except sy.Error:
        ui.msg.set("请从托盘的思源菜单设置连接和默认笔记本。成品仍在本机，未上传。")
        return
    dlg=tk.Toplevel(ui.root)
    dlg.title("存到思源")
    dlg.transient(ui.root)
    panel=ttk.Frame(dlg,padding=18)
    panel.pack(fill="both",expand=True)
    def label(value):
        ttk.Label(panel,text=value,wraplength=490).pack(anchor="w",pady=3)
    target=client.u.geturl()+"  ·  "+client.notebook
    if result.started:
        label("已提交到 "+"  ·  ".join(result.target))
    else:
        label("新建笔记到 "+target)
    label(result.role+"    "+describe(result.output))
    label("整份附件可能含原文、原页图片或批注。配图需另选，不下载外链。")
    include=tk.BooleanVar(dlg,result.sent_options[0])
    original=ttk.Checkbutton(panel,text="另附原文件",variable=include)
    original.pack(anchor="w",pady=(8,0))
    label(describe(result.source))
    if not result.source:original.state(["disabled"])
    msg=tk.StringVar(dlg)
    body=tk.Text(panel,width=58,height=7,wrap="word",state="disabled")
    inline=tk.BooleanVar(dlg,result.sent_options[1])
    pictures=[]
    def select_photos():
        if ui.busy or result.started:return
        if not inline.get():
            inline.set(True)
            preview()
        if not inline.get():return
        try:
            available,missing=candidates(result.output,body.get("1.0","end-1c"))
        except sy.Error as exc:
            msg.set(str(exc))
            return
        if not available:
            pictures.clear()
            choose.configure(text="选择配图…")
            msg.set(f"未找到可选配图。{missing} 处引用未匹配。请检查同名 _assets 目录。")
            return
        picker=tk.Toplevel(dlg)
        picker.title("选择正文配图")
        picker.transient(dlg)
        frame=ttk.Frame(picker,padding=15)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text=f"只列出正文引用的同名 _assets 目录图片。{missing} 处未匹配。\n"
                  "点击选择或取消，最多 18 张。未选图片不会随正文上传。").pack(anchor="w")
        box=tk.Listbox(frame,width=62,height=min(10,len(available)),selectmode="multiple",exportselection=False)
        box.pack(fill="both",expand=True,pady=8)
        for i,item in enumerate(available):
            box.insert("end",f"{item.path.relative_to(result.output.path.parent)}   ·   {item.size:,} B")
            if item in pictures:box.selection_set(i)
        def leave_picker():
            picker.destroy()
            dlg.grab_set()
        def picked():
            if len(box.curselection())>18:
                messagebox.showwarning("配图过多","请最多选择 18 张图片。",parent=picker)
                return
            pictures[:]=[available[i] for i in box.curselection()]
            choose.configure(text=f"已选 {len(pictures)} 张配图…" if pictures else "选择配图…")
            msg.set("配图在确认后以静态 PNG 上传，保留正文中的相对位置。" if pictures else "未选择配图。")
            leave_picker()
        for title,command in (("全选",lambda:box.selection_set(0,"end")),("清空",lambda:box.selection_clear(0,"end")),
                              ("取消",leave_picker),("应用选择",picked)):
            ttk.Button(frame,text=title,command=command).pack(side="left",padx=3)
        picker.protocol("WM_DELETE_WINDOW",leave_picker)
        picker.bind("<Escape>",lambda _:leave_picker())
        picker.grab_set()
    def preview():
        body.pack_forget()
        pictures.clear()
        choose.configure(text="选择配图…")
        if not inline.get():return
        try:
            text=readable(result.output)
        except Exception:
            inline.set(False)
            msg.set("正文无法提取或超过 256 KiB，仍可保存附件。")
            return
        body.configure(state="normal")
        body.delete("1.0","end")
        body.insert("1.0",text)
        body.configure(state="disabled")
        body.pack(before=status,pady=5)
    show=ttk.Checkbutton(panel,text="把成品正文同时写进笔记（纯文字预览）",variable=inline,command=preview)
    if result.output.ext in ("docx","md","markdown","txt"):show.pack(anchor="w",pady=6)
    choose=ttk.Button(panel,text=f"已选 {result.sent_images} 张配图…" if result.sent_images else "选择配图…",command=select_photos)
    if result.output.ext in ("md","markdown"):choose.pack(anchor="w")
    status=ttk.Label(panel,textvariable=msg,wraplength=490,foreground=tone("#315f7b"))
    status.pack(anchor="w",pady=8)
    bar=ttk.Frame(panel)
    bar.pack(fill="x")
    def state():
        for b in (show,original,choose,send,verify,close):b.state(["disabled"] if ui.busy else ["!disabled"])
        if result.started:
            for b in (show,original,choose,send):b.state(["disabled"])
        if not result.source:original.state(["disabled"])
        if not (result.doc_id or result.receipt):verify.state(["disabled"])
    def start(check):
        if ui.busy:return
        extra=include.get()
        text=body.get("1.0","end-1c") if inline.get() else ""
        selected=tuple(pictures) if text else ()
        if not check:
            detail=describe(result.output)+("\n原文件    "+describe(result.source) if extra else "")
            if text:detail+="\n包含已预览的正文"
            if selected:
                detail+=f"\n附 {len(selected)} 张配图（静态 PNG）\n"+"\n".join(
                    str(f.path.relative_to(result.output.path.parent)) for f in selected)
            if not messagebox.askyesno("确认上传并新建笔记",target+"\n\n"+detail+"\n\n确认发送吗？",
                                       parent=dlg,default="no"):return
        ui.busy=True
        state()
        msg.set("正在只读核对…" if check else "正在保存…")
        responses=queue.Queue()
        def work():
            try:
                doc=result.verify(client) if check else result.send(client,agreed=True,include=extra,body=text,pictures=selected)
                responses.put(("已核对文档和附件" if check else "已保存")+"  ·  "+doc)
            except sy.Error as exc:responses.put(str(exc))
            except Exception:responses.put("未能确认结果，请在思源中检查。")
        def poll():
            if responses.empty():dlg.after(80,poll);return
            ui.busy=False
            msg.set(responses.get())
            state()
        threading.Thread(target=work,daemon=True).start()
        poll()
    send=ttk.Button(bar,text="确认上传…",command=lambda:start(False),style="Go.TButton")
    verify=ttk.Button(bar,text="只读核对",command=lambda:start(True))
    def leave():
        if not ui.busy:dlg.destroy()
    close=ttk.Button(bar,text="关闭",command=leave)
    for b in (send,verify,close):b.pack(side="left",padx=3)
    if result.started:msg.set("已提交，未重复写入。"+(result.doc_id or "请在思源中核对。"))
    state()
    dlg.protocol("WM_DELETE_WINDOW",leave)
    dlg.bind("<Escape>",lambda _:leave())
    dlg.grab_set()
    return dlg
