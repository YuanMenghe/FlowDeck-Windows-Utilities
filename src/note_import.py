"""Explicit local selections only. Never open paths or URLs extracted from content."""
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from tkinter import ttk, filedialog, messagebox
from urllib.parse import unquote
import siyuan as sy

MIB = 1024 * 1024
IMAGES = {"png", "jpeg", "jpg", "gif"}
TYPES = IMAGES | {"md", "pdf", "docx", "xlsx", "pptx", "txt", "csv", "epub", "zip"}
IMAGE = re.compile(r"!\[([^\]\n]{0,300})\]\(([^()\r\n]{1,1024})\)")


@dataclass(frozen=True)
class File:
    path: Path
    ext: str
    size: int
    identity: tuple


def _identity(info):
    # CPython on Windows exposes different ctime semantics for lstat and fstat.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _file(path,*,types=TYPES):
    p = Path(path)
    sy.require(p.is_absolute() and ".." not in p.parts and not str(p).startswith(("//", "\\\\"))
               and not any(":" in s or re.search(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", s)
                           for s in p.parts[1:]), "仅允许本地普通文件")
    if os.name == "nt":
        sy.require(ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor)) in (2, 3),
                   "请先将网络文件保存到本机")
    ext = p.suffix.lower()[1:]
    sy.require(ext in types, "附件类型不支持，请检查文件扩展名")
    try:
        for parent in [*reversed(p.parents), p]:
            info = parent.lstat()
            sy.require(not stat.S_ISLNK(info.st_mode) and
                       not getattr(info, "st_file_attributes", 0) & 0x400,
                       "不自动跟随链接、联接和云端占位文件")
        sy.require(stat.S_ISREG(info.st_mode), "请选择普通文件")
        limit = 256 * 1024 if ext == "md" else 16 * MIB
        sy.require(0 < info.st_size <= limit, "文件为空或超限。Markdown 限 256 KiB，附件限 16 MiB")
        return File(p, ext, info.st_size, _identity(info))
    except OSError:
        raise sy.Error("不能访问所选文件，请检查权限并重新选择") from None


def preview(paths):
    sy.require(1 <= len(paths) <= 20, "每次选择 1 到 20 个文件")
    files = tuple(_file(p) for p in paths)
    sy.require(len(set(f.path for f in files)) == len(files), "有重复文件")
    sy.require(sum(f.size for f in files) <= 32 * MIB, "总大小不可超过 32 MiB")
    sy.require(sum(f.ext == "md" for f in files) <= 1, "一次只导入一篇 Markdown")
    return files


def _read(file):
    try:
        with file.path.open("rb") as stream:
            def check():
                sy.require(_identity(os.fstat(stream.fileno())) == file.identity,
                           "所选文件已变化，请重新选择")
            check()
            data = stream.read(file.size + 1)
            check()
            sy.require(len(data) == file.size, "文件大小发生变化")
        return data
    except OSError:
        raise sy.Error("本地文件读取失败，请重新选择") from None


def markdown_lines(text, *, keepends=False):
    """Keep code examples and indented OCR content out of attachment matching."""
    fence=None
    for line in text.splitlines(keepends=keepends):
        marker=re.match(r"^ {0,3}(" + chr(96) + r"{3,}|~{3,})",line)
        if marker:
            token=marker[1]
            if not fence:fence=token
            elif token.startswith(fence) and not line[marker.end():].strip():fence=None
        literal=bool(fence or marker or line.startswith(("    ","\t")))
        if literal:
            # Keep indentation visible without starting a new Markdown code
            # block, where the escapes added by sy.plain would be displayed.
            body=line.lstrip(" \t")
            line="\u00a0"*len(line[:len(line)-len(body)].expandtabs(4))+body
        yield line,literal


def _render(doc, text, assets):
    """Safe subset of Markdown. Match references against approved strings only."""
    lookup = {f.path.relative_to(doc.path.parent).as_posix(): f for f in assets
              if f.ext in IMAGES and f.path.is_relative_to(doc.path.parent)} if doc else {}
    used = set()
    missing = 0
    lines = []
    for line,literal in markdown_lines(text):
        if literal:
            lines.append(sy.plain(line)+"\n")
            continue
        line, html_count = re.subn(r"<img\b[^>]*>", "〔图片未导入〕", line, flags=re.I)
        missing += html_count
        prefix = re.match(r"^(#{1,6} |[-*+] |\d{1,6}\. )", line)
        rendered = prefix.group() if prefix else ""
        start = len(rendered)
        for match in IMAGE.finditer(line):
            rendered += sy.plain(line[start:match.start()])
            raw = unquote(match[2].strip().strip("<>")).replace("\\", "/").removeprefix("./")
            item = lookup.get(raw)
            if item:
                rendered += "![图片](" + assets[item] + ")"
                used.add(item)
            else:
                rendered += "〔图片未导入〕"
                missing += 1
            start = match.end()
        lines.append(rendered + sy.plain(line[start:]))
    for f, path in assets.items():
        if f not in used:
            lines.append(("\n!" if f.ext in IMAGES else "\n") + "[" +
                         sy.plain(f.path.name) + "](" + path + ")")
    return "\n".join(lines), missing


def import_files(client, files, *, agreed=False):
    sy.require(agreed is True, "未确认上传")
    sy.node(client.notebook)
    sy.require(preview([f.path for f in files]) == files, "文件已变化，请重新选择")
    doc = next((f for f in files if f.ext == "md"), None)
    parts = {}
    text = ""
    for f in files:
        data = _read(f)
        if f is doc:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeError:
                raise sy.Error("请先将 Markdown 另存为 UTF-8") from None
            sy.require(text.strip() and "\x00" not in text, "Markdown 没有有效文本")
        else:
            if f.ext == "pdf":
                sy.require(data.startswith(b"%PDF-"), "PDF 文件头无效")
            if f.ext in IMAGES:
                sy.require(data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")),
                           "图片文件头无效")
            parts[f] = data
    fake, _ = _render(doc, text, {f:"assets/" + "x"*160 for f in parts})
    sy.require(len(fake.encode()) <= MIB, "导入后的笔记超过 1 MiB，请拆分后重试")
    title = (doc or files[0]).path.stem
    assets = {}
    try:
        for file, content in parts.items():
            assets[file] = client.upload_attachment(content, file.ext)
        body, missing = _render(doc, text, assets)
        result = client.save(text=body, title=title, markdown=True)
    except sy.Error as err:
        raise sy.Error(f"{err}。已确认上传 {len(assets)} 个附件，可能有未关联资源。"
                       "请先在思源中核对再决定是否重试。") from None
    return dict(result, missing=missing, uploads=len(assets))


def present(ui, client):
    ui.page("导入本机文件")
    ui.label(f"{client.u.geturl()}   ·   目标笔记本 {client.notebook}")
    ui.label("一篇 UTF-8 Markdown 可配同目录或子目录的图片，请逐个选入。保留标题和列表，"
             "普通文字按纯文本导入，未选图片仅标缺失，不下载外链。")
    ui.label("支持 PDF、Office、图片、TXT、CSV、EPUB 和 ZIP 附件。单件 16 MiB，"
             "Markdown 256 KiB，合计 20 件、32 MiB。文件名、正文及所选附件将保存到思源。")
    table = ttk.Treeview(ui.main, columns=("name", "size"), show="headings", height=6, selectmode="extended")
    table.heading("name", text="所选文件 · 选中查看路径")
    table.heading("size", text="大小")
    table.column("name", width=380)
    table.column("size", width=110, anchor="e")
    scroll = ttk.Scrollbar(ui.main, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(fill="x")
    files = []

    def refresh():
        table.delete(*table.get_children())
        for i, f in enumerate(files):
            table.insert("", "end", iid=str(i), values=(f.path.name, f"{f.size:,} B"))
        ui.msg.set(f"已选 {len(files)} 个文件，共 {sum(f.size for f in files):,} 字节")

    def details(_event):
        if not ui.busy and table.selection():
            ui.msg.set(str(files[int(table.selection()[0])].path))

    def choose():
        names = filedialog.askopenfilenames(parent=ui.root, title="选择要存入思源的文件",
                    filetypes=[("支持的文件", " ".join("*."+x for x in sorted(TYPES)))])
        if names:
            try:
                files[:] = preview([f.path for f in files] + list(names))
                refresh()
            except sy.Error as err:
                ui.msg.set(str(err))

    def remove():
        for i in sorted(map(int, table.selection()), reverse=True):
            files.pop(i)
        refresh()

    def done(result):
        ui.page("已导入思源")
        ui.label(f"文档 ID   {result['id']}")
        ui.label(f"上传附件 {result['uploads']} 个，未导入图片 {result['missing']} 处。")
        ui.button(ui.row(), "完成", ui.close, True)

    def submit():
        if not files:
            ui.msg.set("请先选择文件。")
            return
        selected = tuple(files)
        ok = messagebox.askyesno("确认上传到思源",
                f"将清单中的 {len(files)} 份文件内容保存到 {client.u.geturl()} 的笔记本 "
                f"{client.notebook}，共 {sum(f.size for f in files):,} 字节。确认上传并新建一篇笔记？",
                parent=ui.root, default="no")
        if ok:
            ui.run(lambda: import_files(client, selected, agreed=ok), done)

    table.bind("<<TreeviewSelect>>", details)
    bar = ui.row()
    ui.button(bar, "添加文件…", choose)
    ui.button(bar, "移除所选", remove)
    ui.button(bar, "确认上传…", submit, True)
    ui.button(bar, "取消", ui.close)
    if getattr(ui,"selected",None):
        try:
            files[:]=preview(ui.selected)
            refresh()
        except sy.Error as err:
            ui.msg.set(str(err))
    else:
        choose()
