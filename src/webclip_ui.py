"""Read one explicit Windows HTML selection. No web fetch or browser automation."""
import ctypes
import base64
import io
import secrets
from dataclasses import dataclass
from ctypes import wintypes
from html.parser import HTMLParser
import ipaddress
import re
from urllib.parse import urlsplit, urljoin, unquote, quote
import tkinter as tk
from ui_theme import tone
from tkinter import ttk, messagebox

LIMIT = 4 * 1024 * 1024
REDACT = "〔已隐藏〕"
IMG_LIMIT = 12
PIXEL_LIMIT = 12_000_000
OUTPUT_LIMIT = 12 * 1024 * 1024


def _png(src, remaining):
    """Only consume self-contained bitmap bytes. Re-encode without EXIF, URLs or profiles."""
    m = re.fullmatch(r"data:image/(png|jpeg);base64,([a-zA-Z0-9+/=\r\n]+)", src, re.I)
    if not m:
        return None
    try:
        from PIL import Image, ImageOps
        raw = base64.b64decode(m[2].replace("\r","").replace("\n",""), validate=True)
        fmt = m[1].upper()
        with Image.open(io.BytesIO(raw), formats=[fmt]) as im:
            size = im.width * im.height
            if size > remaining or getattr(im, "n_frames", 1) != 1:
                return None
            im.verify()
        with Image.open(io.BytesIO(raw), formats=[fmt]) as im:
            rgba = ImageOps.exif_transpose(im).convert("RGBA")
            # Flatten transparent pixels, which otherwise may carry unseen data.
            clean_img = Image.new("RGB", rgba.size, "white")
            clean_img.paste(rgba,mask=rgba.getchannel("A"))
            result = io.BytesIO()
            clean_img.save(result, format="PNG", compress_level=2)
            return result.getvalue(),size
    except Exception:
        return None


@dataclass
class Clip:
    title: str
    text: str
    warnings: list
    images: list
    source: str

    def render(self, links=None):
        body = self.text
        for i,(marker,_) in enumerate(self.images,1):
            replacement = (f"![图片 {i}]({links[i-1]})" if links is not None else f"〔内嵌图 {i}〕")
            body = body.replace(marker,replacement)
        return body


def save_clip(client, clip, title, include=False, *, confirmed=False):
    import siyuan as sy
    sy.require(confirmed is True, "尚未确认剪藏。")
    paths = []
    try:
        if include is True:
            for _,data in clip.images:
                path = client.upload_attachment(data,"png")
                sy.require(isinstance(path,str) and re.fullmatch(r"assets/[\w.-]+",path),
                           "思源没有返回可用的图片路径")
                paths.append(path)
        body = clip.render(paths if include is True else None)
        if include is not True:
            body = clip.text
            for marker,_ in clip.images:
                body=body.replace(marker,"〔未保存图片〕")
        return client.save(text=body,title=title,markdown=True)
    except Exception as exc:
        hint = str(exc) if isinstance(exc, sy.Error) else "未能确认剪藏结果"
        raise sy.Error(f"{hint}。已确认上传 {len(paths)} 张图，可能有未关联资源。请先核对思源，未自动重试。") from None


def read_html():
    user = ctypes.WinDLL("user32",use_last_error=True)
    kernel = ctypes.WinDLL("kernel32",use_last_error=True)
    user.RegisterClipboardFormatW.argtypes=[wintypes.LPCWSTR]
    fmt = user.RegisterClipboardFormatW("HTML Format")
    user.GetClipboardData.argtypes=[wintypes.UINT]
    user.GetClipboardData.restype=wintypes.HANDLE
    kernel.GlobalLock.argtypes=[wintypes.HANDLE]
    kernel.GlobalLock.restype=ctypes.c_void_p
    kernel.GlobalSize.argtypes=[wintypes.HANDLE]
    kernel.GlobalSize.restype=ctypes.c_size_t
    kernel.GlobalUnlock.argtypes=[wintypes.HANDLE]
    if not fmt or not user.OpenClipboard(None):
        raise ValueError("剪贴板暂时被占用，请稍后重试。")
    try:
        handle=user.GetClipboardData(fmt)
        if not handle:
            raise ValueError("请先在浏览器选中网页正文并复制。")
        size=kernel.GlobalSize(handle)
        if not 0<size<=LIMIT:
            raise ValueError("请缩小选区，剪藏数据最多 4 MB。")
        addr=kernel.GlobalLock(handle)
        if not addr:
            raise ValueError("无法读取网页片段，请重新复制。")
        try:
            return ctypes.string_at(addr,size)
        finally:
            kernel.GlobalUnlock(handle)
    finally:
        user.CloseClipboard()


TOKEN = re.compile(
    r"(?i)(?:authorization|(?:api|access)[ _-]?(?:key|token)|token|password|bearer|secret|令牌|密钥|密码)"
    r"(?:[\s`'\"=:：])+(?:(?:bearer|token)\s+)?[\w+./=-]+"
    r"|\b(?:sk-[\w-]{10,}|[a-z\d_-]{30,}|\d{14}-[a-z0-9]{7})\b"
)
PRIVATE = re.compile(r"(?i)(?:^|\.)(?:localhost|local|internal|intranet|lan|home|corp|localdomain|ts\.net|home\.arpa|onion)$")
ADDR = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.-]*://|//|www\.|(?:[a-z]:|\\)\\|(?:\d{1,3}\.){3}\d{1,3}|localhost\b|\b[\w.-]+\.(?:lan|internal|local|corp|home|ts\.net)\b|\[?[a-f\d]*::)[^\s<>，。；）]*")


def safe_link(value,base=""):
    """Keep ordinary public DNS links only. Never resolve any name."""
    if not value or len(value)>2048 or "\\" in value or not value.isprintable():
        return ""
    try:
        u=urlsplit(urljoin(base,value.strip()))
        host=(u.hostname or "").encode("idna").decode("ascii").lower()
        if u.scheme not in ("http","https") or u.username is not None or u.port is not None:
            return ""
        if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,24}",host) or PRIVATE.search(host):
            return ""
        if TOKEN.search(host) or re.search(r"(?:\d{1,3}[.-]){3}\d{1,3}",host):
            return ""
        try:
            ipaddress.ip_address(host)
            return ""
        except ValueError:
            pass
        path=unquote(u.path)
        if TOKEN.search(path) or re.search(r"(?i)(?:token|secret|password|auth|key|access|share|invite)[=/]",path) or any(c in path for c in "?#%\\;"):
            return ""
        return f"{u.scheme}://{host}"+quote(path,safe="/-._~")
    except (ValueError,UnicodeError):
        return ""


def clean(value):
    value=re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]",""," ".join(value.split()))
    value=re.sub(r"(?i)\b(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}\b",REDACT,value)
    value=ADDR.sub(REDACT,value)
    value=re.sub(r"(?i)\b[\w.-]+\.[a-z]{2,}(?:/\S*?)?\?\S+",REDACT,value)
    value=TOKEN.sub(REDACT,value)
    return value


def literal(text):
    return re.sub(r"([\\`*_{}\[\]()<>#+!|~$])",r"\\\1",clean(text))


class Selection(HTMLParser):
    SKIP={"script","style","iframe","object","template","noscript","svg","math","audio","video","canvas","select","textarea","form","button","head"}
    VOID={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    BLOCK={"p","div","section","main","blockquote","article","header","footer","pre","hr","li","ol","ul","tr","table","h1","h2","h3","h4","h5","h6"}

    def __init__(self,source):
        super().__init__()
        self.source=source
        self.title=""
        self.skip=[]
        self.parts=[]
        self.prefix=""
        self.lines=[]
        self.lists=[]
        self.link=""
        self.refs={}
        self.row=None
        self.rows=[]
        self.notes=set()
        self.images=[]
        self.missing=0
        self.pixels=0
        self.size=0
        self.attempts=0
        self.nonce=secrets.token_hex(6)

    def emit(self):
        text="".join(self.parts)
        self.parts.clear()
        if self.row is not None:
            return literal(text)
        if self.prefix.startswith("#") and not self.title:
            heading=clean(text)
            for marker,_ in self.images:
                heading=heading.replace(marker,"")
            self.title=heading.strip()[:75]
        if text.strip():
            self.lines.append(self.prefix+literal(text))
        self.prefix=""
        return ""

    def table(self):
        if not self.rows:
            return
        width=max(len(r) for r in self.rows)
        if width>100 or width*len(self.rows)>30000:
            raise ValueError("表格过大，请分段复制。")
        for i,row in enumerate(self.rows):
            self.lines.append("| "+" | ".join(row+[""]*(width-len(row)))+" |")
            if not i:
                self.lines.append("|"+" --- |"*width)
        self.rows.clear()
        self.lines.append("")

    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        css=re.sub(r"\s+","",a.get("style") or "").lower()
        if self.skip or tag in self.SKIP or "hidden" in a or a.get("aria-hidden")=="true" or "display:none" in css or "visibility:hidden" in css:
            if tag not in self.VOID:
                self.skip.append(tag)
            return
        if tag=="img":
            src=a.get("src") or ""
            item=None
            if src[:11].lower()=="data:image/" and self.attempts<IMG_LIMIT:
                self.attempts+=1
                item=_png(src, PIXEL_LIMIT-self.pixels)
            if item and self.size+len(item[0])<=OUTPUT_LIMIT:
                marker=f"〔FD{self.nonce}I{len(self.images)}〕"
                self.pixels+=item[1]
                self.size+=len(item[0])
                self.images.append((marker,item[0]))
                self.parts.append(marker)
            else:
                self.missing+=1
                self.parts.append("〔图片缺失〕")
        if tag=="a":
            self.link=safe_link(a.get("href"),self.source)
            if not self.link:
                self.notes.add("部分链接地址已省略")
        if tag=="br":
            self.parts.append(" ")
        if tag in ("td","th") and self.row is None:
            self.row=[]
        if self.row is not None and tag in ("td","th"):
            if "rowspan" in a or "colspan" in a:
                self.notes.add("合并单元格请复核")
        if tag in self.BLOCK and self.row is None:
            self.emit()
            if tag in ("ol","ul"):
                self.lists.append(tag)
            if tag=="li":
                self.prefix="  "*min(6,max(0,len(self.lists)-1))+("1. " if self.lists[-1:]==["ol"] else "- ")
            if tag=="tr":
                self.row=[]
            if re.fullmatch("h[1-6]",tag):
                self.prefix="#"*int(tag[1])+" "

    def handle_endtag(self,tag):
        if self.skip:
            if tag==self.skip[-1]:
                self.skip.pop()
            return
        if tag=="a" and self.link:
            number=self.refs.setdefault(self.link,len(self.refs)+1)
            self.parts.append(f"〔{number}〕")
            self.link=""
        if tag in ("td","th") and self.row is not None:
            self.row.append(self.emit())
        if tag=="tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row=None
        if tag in self.BLOCK and self.row is None:
            self.emit()
            if tag=="table":
                self.table()
            if tag in ("ul","ol") and self.lists:
                self.lists.pop()
            if tag not in ("li","tr") and not self.lists:
                self.lines.append("")

    def handle_data(self,text):
        if not self.skip:
            self.parts.append(text)

    def result(self):
        if self.row:
            self.rows.append(self.row)
        self.row=None
        self.emit()
        self.table()
        body=re.sub("\n{3,}","\n\n","\n".join(self.lines)).strip()
        if not body:
            raise ValueError("选区中没有可剪藏的文字。")
        if self.refs:
            body+="\n\n"+"\n".join(f"- [链接 {n}]({target})" for target,n in self.refs.items())
        if self.source:
            body+=f"\n\n---\n\n[来源网页]({self.source})"
        else:
            self.notes.add("无可保留的公开来源地址")
        if len(body.encode())>1024*1024:
            raise ValueError("正文超过 1 MB，请分段复制。")
        images=sorted(((marker,data) for marker,data in self.images if marker in body),
                      key=lambda item:body.index(item[0]))
        self.missing += len(self.images)-len(images)
        if self.missing:
            self.notes.add(f"{self.missing} 张图缺失（外链、本地路径、格式不支持或超限），未下载")
        return Clip(self.title or "网页剪藏",body,sorted(self.notes),images,self.source)


def parse_clip(raw):
    if len(raw)>LIMIT:
        raise ValueError("请缩小选区。")
    # CF_HTML offsets are byte offsets, including CRLF and any non-ASCII metadata.
    header={}
    for line in raw[:32768].splitlines():
        name,_,value=line.partition(b":")
        if name not in (b"Version",b"StartHTML",b"EndHTML",b"StartFragment",b"EndFragment",b"StartSelection",b"EndSelection",b"SourceURL"):
            break
        header[name]=value.strip()
    try:
        start=int(header.get(b"StartFragment",-1))
        end=int(header.get(b"EndFragment",-1))
        if not 0<=start<end<=len(raw):
            start=raw.index(b"<!--StartFragment-->")+len(b"<!--StartFragment-->")
            end=raw.index(b"<!--EndFragment-->",start)
        if b"StartSelection" in header and b"EndSelection" in header:
            a,b=int(header[b"StartSelection"]),int(header[b"EndSelection"])
            if start<=a<b<=end:
                start,end=a,b
        frag=raw[start:end].decode("utf-8")
    except (UnicodeError,ValueError):
        raise ValueError("网页选区不完整，请重新复制。") from None
    reader=Selection(safe_link(header.get(b"SourceURL",b"").decode("utf-8","replace")))
    reader.feed(frag)
    reader.close()
    return reader.result()


def parse(raw):
    clip=parse_clip(raw)
    return clip.title,clip.render(),clip.warnings


def read_browser(origin,*,plain=False):
    import subprocess
    from pathlib import Path
    import siyuan as sy
    if not re.fullmatch(r"[1-9]\d{0,19},[1-9]\d{0,9}",origin):
        raise sy.Error("浏览器窗口已变化，请重新打开动作盘。")
    exe=Path(__file__).resolve().parent.parent/"WebSelection.exe"
    try:
        result=subprocess.run([str(exe),*origin.split(",")],capture_output=True,
                              creationflags=subprocess.CREATE_NO_WINDOW,timeout=8)
        if result.returncode:
            if plain and result.returncode not in (2,3,4,5,8):
                raise sy.Error("请单独打开正文页，选中较短的连续文字后重试。")
            reason={
                2:"浏览器已关闭、最小化或窗口已变化。请回到原网页重新选择。",
                3:"未找到网页正文。请等页面加载完成后重试。",
                4:"未读到连续的正文选区。请在网页中选中一段文字。",
                5:"读取时网页或选区已变化。请重新选择并保持当前标签页。",
                7:"窗口内有多个可见文档。请单独打开正文页，或复制后剪藏。",
                8:"不读取输入框或密码框。请在网页正文中选择文字。",
                9:"浏览器未提供文字读取接口。请复制后剪藏。",
                10:"选中文字过长。请分段剪藏，每次不超过 65,535 个 UTF-16 单元。",
            }.get(result.returncode,"浏览器未能返回选区。请复制后使用「剪藏已复制的网页选区」。")
            raise sy.Error(reason)
        if len(result.stdout)>300000:
            raise ValueError()
        url,body=result.stdout.decode("utf-8").split("\n",1)
        if plain:
            if not body.strip() or "\0" in body or len(body.encode("utf-16-le"))>131070:
                raise sy.Error("请重新选择一段有效的网页正文。")
            return body
        source=safe_link(url)
        lines=[literal(s) for s in body.splitlines() if s.strip()]
        text="\n\n".join(lines).strip()
        if not text or len(text.encode())>1024*1024:
            raise ValueError()
        if source:
            text+=f"\n\n---\n\n[来源网页]({source})"
        return Clip("网页剪藏",text,[],[],source)
    except subprocess.TimeoutExpired:
        raise sy.Error("等待浏览器响应超过 8 秒。请等网页加载完成后重试。") from None
    except OSError:
        raise sy.Error("无法启动 WebSelection.exe，请检查便携包是否完整。") from None
    except ValueError:
        raise sy.Error("网页选区内容不完整，请缩小选区后重试。") from None


def present(ui, client, browser=None, ready=None):
    if browser is not None:
        ui.page("剪藏当前网页选区")
        ui.label("只读取当前选中的正文，保存前请核对文字和来源。")
        if ready is None:
            ui.button(ui.row(),"关闭",ui.close)
            return ui.run(lambda:read_browser(browser),lambda value:present(ui,client,browser,value))
    else:
        ui.page("剪藏已复制的网页选区")
    try:
        clip=ready if browser is not None else parse_clip(read_html())
        title,body,warnings=clip.title,clip.render(),clip.warnings
    except (ValueError,OSError) as exc:
        ui.msg.set(str(exc))
        bar=ui.row()
        ui.button(bar,"重新读取",lambda:present(ui,client),True)
        ui.button(bar,"关闭",ui.close)
        return
    ui.label("笔记标题")
    name=ui.entry(title)
    ui.label("来源  "+(clip.source or "无可保留的公开地址")+"  ·  不请求原网页，链接去掉查询参数。")
    row=ui.row()
    preview=tk.Text(row,width=58,height=13,wrap="word",bg=tone("#f4f8fc"),borderwidth=0,padx=10,pady=8)
    scroll=ttk.Scrollbar(row,command=preview.yview)
    preview.configure(yscrollcommand=scroll.set)
    photos=[]
    if clip.images:
        from PIL import Image, ImageTk
        body=clip.text
        # Markers are unique to this parse and do not originate in HTML.
        for i,(marker,data) in enumerate(clip.images,1):
            prefix,_,body=body.partition(marker)
            preview.insert("end",prefix+f"〔内嵌图 {i}〕")
            with Image.open(io.BytesIO(data)) as im:
                im.thumbnail((290,125))
                photos.append(ImageTk.PhotoImage(im,master=ui.root))
            preview.image_create("end",image=photos[-1])
        preview.photos=photos
    preview.insert("end",body)
    preview.configure(state="disabled")
    scroll.pack(side="right",fill="y")
    preview.pack(fill="both",expand=True)
    if warnings:
        ui.label("，".join(warnings))
    keep=tk.BooleanVar(master=ui.root,value=False)
    if clip.images:
        ttk.Checkbutton(ui.main,text=f"将 {len(clip.images)} 张内嵌图片一起上传到思源（默认仅文字）",
                        variable=keep).pack(anchor="w",pady=4)
    def submit():
        if ui.busy:
            return
        chosen=clean(name.get())[:80] or "网页剪藏"
        name.delete(0,"end")
        name.insert(0,chosen)
        include=bool(clip.images and keep.get())
        scope=f"正文和 {len(clip.images)} 张图片" if include else "仅正文，不含图片"
        if not messagebox.askokcancel("确认保存",f"确认已复核敏感内容，并将「{chosen}」存入思源默认笔记本？\n{scope}",
                                      parent=ui.root,default="cancel"):
            return
        def done(_):
            ui.page("网页选区已保存")
            ui.label(chosen)
            ui.button(ui.row(),"完成",ui.close,True)
        ui.run(lambda:save_clip(client,clip,chosen,include,confirmed=True),done)
    bar=ui.row()
    ui.button(bar,"保存到思源",submit,True)
    if browser is None:
        ui.button(bar,"重新读取",lambda:present(ui,client))
    ui.button(bar,"取消",ui.close)
