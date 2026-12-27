"""Explicit public release checks. Never extract, execute or replace an installation."""
import hashlib
import http.client
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

CURRENT = "0.1.0"
TAG = re.compile(r"v?((?:0|[1-9]\d{0,5})\.(?:0|[1-9]\d{0,5})\.(?:0|[1-9]\d{0,5}))",re.ASCII)
PACKAGE = re.compile(r"FlowDeck-(?:Connect|Basic(?:-MSVC)?|OCR|Documents|Offline)\.zip")
HOSTS = {"github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"}

@dataclass(frozen=True)
class Asset:
    repo: str
    tag: str
    name: str
    size: int
    digest: str

    @property
    def version(self):
        return tuple(map(int,self.tag.lstrip("v").split(".")))

    @property
    def label(self):
        current=tuple(map(int,CURRENT.split(".")))
        status="新版" if self.version>current else "旧版" if self.version<current else "同版本"
        return f"{status}   {self.tag}   {self.name}   {self.size/1048576:.1f} MiB"

def repository(value):
    name=value.strip().removeprefix("https://github.com/").rstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}",name) or name.split("/")[1] in (".",".."):
        raise ValueError("请填写可信的公开仓库，格式为 用户名/仓库名。")
    return name

def receive(url,write,limit,*,api=False):
    deadline=time.monotonic()+(20 if api else 600)
    for _ in range(4):
        u=urlsplit(url)
        if u.scheme!="https" or u.netloc not in ({"api.github.com"} if api else HOSTS) or u.fragment:
            raise ValueError("下载地址不在允许范围内。")
        conn=http.client.HTTPSConnection(u.netloc,timeout=12)
        try:
            conn.request("GET",u.path+("?"+u.query if u.query else ""),
                         headers={"User-Agent":"FlowDeck/"+CURRENT,"Accept":"application/vnd.github+json" if api else "application/octet-stream"})
            response=conn.getresponse()
            if not api and response.status in (301,302,303,307,308):
                url=response.getheader("Location") or ""
                continue
            if response.status!=200:
                raise ValueError(f"GitHub 返回 {response.status}，请检查仓库和网络后重试。")
            while True:
                if time.monotonic()>deadline:raise TimeoutError()
                part=response.read(min(262144,limit+1))
                if not part:return
                limit-=len(part)
                if limit<0:raise ValueError("返回数据超出预期大小。")
                write(part)
        finally:
            conn.close()
    raise ValueError("下载跳转次数过多。")

def releases(repo):
    repo=repository(repo)
    raw=bytearray()
    receive(f"https://api.github.com/repos/{repo}/releases?per_page=30",raw.extend,4<<20,api=True)
    rows=json.loads(raw)
    if not isinstance(rows,list):raise ValueError("无法识别版本列表。")
    items=[]
    for row in rows:
        if not isinstance(row,dict) or row.get("draft") is not False or row.get("prerelease") is not False:continue
        tag=row.get("tag_name")
        if not isinstance(tag,str) or not TAG.fullmatch(tag):continue
        for obj in row.get("assets") or []:
            if not isinstance(obj,dict) or obj.get("state")!="uploaded":continue
            name,size,digest=(obj.get(k) for k in ("name","size","digest"))
            if isinstance(name,str) and PACKAGE.fullmatch(name) and type(size) is int and 0<size<=2<<30 and isinstance(digest,str) and re.fullmatch("sha256:[0-9a-f]{64}",digest):
                items.append(Asset(repo,tag,name,size,digest[7:]))
    return sorted(items,key=lambda x:x.version,reverse=True)

def download(asset,directory,cancel=None,progress=None):
    folder=Path(directory)
    dest=folder/(asset.tag+"-"+asset.name)
    if dest.exists():raise FileExistsError()
    temp=None
    try:
        digest=hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=folder,prefix=".flowdeck-",suffix=".part",delete=False) as out:
            temp=Path(out.name)
            def write(part):
                if cancel is not None and cancel.is_set():raise ValueError("已取消下载。")
                digest.update(part)
                out.write(part)
                if progress:progress(out.tell())
            receive(f"https://github.com/{asset.repo}/releases/download/{asset.tag}/{asset.name}",write,asset.size)
            if cancel is not None and cancel.is_set():raise ValueError("已取消下载。")
            if out.tell()!=asset.size or digest.hexdigest()!=asset.digest:
                raise ValueError("下载不完整或校验值不符，未保留安装包。")
        # On Windows rename fails if a concurrent download already owns dest.
        if os.name=="nt":temp.rename(dest)
        else:os.link(temp,dest)
        return dest
    finally:
        if temp is not None:temp.unlink(missing_ok=True)

def panel(ui,tabs):
    from tkinter import ttk,filedialog,messagebox
    tab=ttk.Frame(tabs,padding=12)
    tabs.add(tab,text="更新与回退")
    def info(text):
        label=ttk.Label(tab,text=text,wraplength=515)
        label.pack(anchor="w",pady=4)
        return label
    info(f"当前版本 {CURRENT}   ·   仅手动查询公开 GitHub 仓库，请自行核实发布者。")
    source=ttk.Entry(tab,width=50)
    source.pack(fill="x",pady=4)
    bar=ttk.Frame(tab)
    bar.pack(anchor="w",pady=5)
    cancel=threading.Event()
    stop=ttk.Button(bar,text="取消下载",command=cancel.set)
    choices=ttk.Combobox(tab,state="readonly")
    choices.pack(fill="x",pady=5)
    status=info("填写 用户名/仓库名，或粘贴 https://github.com/ 开头的仓库地址。")
    info("更新或回退前先导出配置。解压到新目录，退出托盘中的当前版本后再启动。保留旧目录即可切回。不同版本共用本机数据，旧版本可能不支持新配置。")
    items=[]
    def clear(*_):
        items.clear()
        choices.set("")
        choices.configure(values=())
        status.configure(text="只查询最近 30 条发布记录，不上传配置或文件。")
    from tkinter import StringVar
    address=StringVar(master=tab)
    source.configure(textvariable=address)
    address.trace_add("write",clear)
    def report(task):
        try:return task(),""
        except (ValueError,OSError,http.client.HTTPException) as e:
            if isinstance(e,FileExistsError):return None,"文件已存在，未覆盖。"
            return None,str(e) if type(e) is ValueError else "请求或保存失败，请检查网络及目录权限。当前版本未变。"
        except Exception:return None,"无法解析发布信息。当前版本未变。"
    def check():
        clear()
        value=source.get()
        def show(result):
            rows,error=result
            if error or not rows:
                status.configure(text=error or "没有提供 SHA-256 校验值的兼容正式版。")
                return
            items.extend(rows)
            choices.configure(values=[x.label for x in items])
            choices.current(0)
            status.configure(text=f"{items[0].repo}   ·   可选择新版本或历史版本。校验值来自同一仓库，不能证明发布者身份。")
        ui.run(lambda:report(lambda:releases(value)),show,locked=(source,choices))
    def save():
        index=choices.current()
        if index<0 or not items:
            status.configure(text="请先检查版本并选择安装包。")
            return
        item=items[index]
        if repository(address.get())!=item.repo:
            clear()
            return
        if not messagebox.askyesno("确认下载",f"{item.repo}\n{item.label}\n\n仅保存 ZIP，不会安装或运行。",default="no",parent=ui.root):return
        directory=filedialog.askdirectory(parent=ui.root,mustexist=True)
        if directory:
            cancel.clear()
            stop.pack(side="left")
            received=[0]
            def progress():
                status.configure(text="正在取消…" if cancel.is_set() else f"下载中   {received[0]/item.size:.0%}   ·   {item.name}")
                timer[0]=tab.after(200,progress)
            timer=[None]
            progress()
            def finish():
                tab.after_cancel(timer[0])
                stop.pack_forget()
            def show(result):
                path,error=result
                status.configure(text=error or f"校验通过，已保存到 {path}")
            def update(size):
                received[0]=size
            ui.run(lambda:report(lambda:download(item,directory,cancel,update)),show,locked=(source,choices),on_finish=finish)
    ui.button(bar,"检查 GitHub 版本",check,True)
    ui.button(bar,"下载所选版本",save)
