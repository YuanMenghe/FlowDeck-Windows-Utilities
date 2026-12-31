"""Package a single note using only the inert, sanitized reader representation."""
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from ui_theme import tone
from tkinter import filedialog
import zipfile

import convert_local
import sharehtml

CHOICES = {".zip":"网页和图片 ZIP", ".docx":"Word", ".pdf":"PDF"}


def attachment_choices(payload):
    # Use the same Markdown parser and link checks as the final export.
    # Do not fetch any assets just to populate the chooser.
    found={}
    sharehtml.render(payload["title"],payload["markdown"],candidates=found)
    return tuple(found)


def _valid_file(data,ext):
    if ext=="pdf":
        return data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]
    if ext=="txt":
        return b"\0" not in data and bool(data.decode("utf-8-sig").strip())
    expected={"docx":"word/document.xml","pptx":"ppt/presentation.xml","xlsx":"xl/workbook.xml"}[ext]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names=z.namelist()
        return (expected in names and "[Content_Types].xml" in names
                and not any(n.lower().endswith("vbaproject.bin") for n in names))


def _read_originals(client,selected):
    total=0
    for number,asset in enumerate(selected,1):
        ext=asset.rsplit(".",1)[1].lower()
        try:
            data=client.asset(asset)
            total+=len(data)
            if len(data)>16*1024**2 or total>32*1024**2:
                raise OverflowError()
            if not _valid_file(data,ext):
                raise ValueError()
        except OverflowError:
            raise ValueError("单个附件限 16 MiB，合计限 32 MiB。未生成 ZIP。") from None
        except Exception:
            raise ValueError(f"附件 {number:02} 读取失败或格式不符，未生成 ZIP。") from None
        yield number,asset,ext,data
        del data


def original_versions(client,doc,revision,choices,selected):
    if not 1<=len(selected)<=10 or any(p not in choices or not sharehtml.ATTACHMENT.fullmatch(p)
                                       for p in selected):
        raise ValueError("请从当前列表选择 1 至 10 个附件。")
    _check_revision(client.export_selected(doc),revision)
    return {p:(len(data),hashlib.sha256(data).digest())
            for _,p,_,data in _read_originals(client,selected)}


def _archive(path, html, issues, client=None, selected=(), versions=None):
    # Keep HTML self-contained and add separate, sanitized image files for reuse.
    # No untrusted names or arbitrary attachments enter the archive.
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("index.html", html)
        seen = set()
        for match in re.finditer(r'(?:src|href)="data:image/png;base64,([A-Za-z0-9+=/]+)"',html):
            data = base64.b64decode(match[1],validate=True)
            if data not in seen:
                seen.add(data)
                z.writestr(f"images/image-{len(seen):03}.png",data)
        info = ["解压后用浏览器打开 index.html。网页已内嵌图片，images 文件夹另存去重图片。"
                if seen else "解压后用浏览器打开 index.html。本次没有可导出的图片。"]
        if versions is not None and tuple(versions)!=tuple(selected):
            raise ValueError("所选附件已变化，请重新核对版本。")
        for number,asset,ext,data in _read_originals(client,selected):
            if versions is not None and versions[asset]!=(len(data),hashlib.sha256(data).digest()):
                raise ValueError(f"附件 {number:02} 已变化，未生成 ZIP。请确认原件后重新核对版本。")
            z.writestr(f"attachments/file-{number:03}.{ext}",data,compress_type=zipfile.ZIP_STORED)
            del data
        if selected:
            issues.append(f"含 {len(selected)} 个原始附件，正文和元数据未经脱敏，请复核。")
            info.append("请完整解压文件夹，网页中的附件编号对应 attachments 目录中的文件。")
        info.extend(issues)
        z.writestr("阅读说明.txt","\r\n".join(info).encode("utf-8-sig"))


def _word_grid(node):
    """Map HTML cells to an unmerged Word grid before writing any content."""
    rows=node.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr")
    count=len(rows)
    occupied=[0]*63
    layout=[]
    columns=0
    if not 1<=count<=20000:
        raise ValueError("表格过大或结构不完整，请改用网页 ZIP")
    for y,row in enumerate(rows):
        x=0
        for content in row.xpath("./th|./td"):
            while x<63 and occupied[x]>y:
                x+=1
            bottom=y+int(content.get("rowspan","1"))
            right=x+int(content.get("colspan","1"))
            if not (x<right<=63 and y<bottom<=count) or right*count>20000:
                raise ValueError("表格合并范围超出限制，请改用网页 ZIP")
            if row.getparent()!=rows[bottom-1].getparent() or any(v>y for v in occupied[x:right]):
                raise ValueError("合并单元格跨行组或重叠，请核对原表或改用网页 ZIP")
            occupied[x:right]=[bottom]*(right-x)
            layout.append((y,x,bottom-1,right-1,content))
            columns=max(columns,right)
            x=right
    if not columns:
        raise ValueError("表格没有单元格，请改用网页 ZIP")
    return count,columns,layout


def _portable_word(text, path):
    """Render the reader's allowlisted HTML without file or URL resolution."""
    from io import BytesIO
    try:
        from docx import Document
        from docx.shared import Inches
        from lxml import html
        from PIL import Image
    except ImportError:
        raise RuntimeError("请使用便携基础包，或安装 Pandoc 后再导出 Word") from None

    doc = Document()
    section = doc.sections[0]
    width = section.page_width - section.left_margin - section.right_margin
    height = section.page_height - section.top_margin - section.bottom_margin - Inches(.5)

    def inline(node, paragraph, limit=width, styles=frozenset(), container=None):
        tags = styles | {node.tag}
        def write(value):
            if not value:
                return
            run = paragraph.add_run(value)
            if tags & {"b","strong","th"}: run.bold = True
            if tags & {"i","em"}: run.italic = True
            if tags & {"del","s"}: run.font.strike = True
            if "u" in tags: run.underline = True
            if "sub" in tags: run.font.subscript = True
            if "sup" in tags: run.font.superscript = True
            if "code" in tags: run.font.name = "Consolas"
        if node.tag == "img":
            src = node.get("src","")
            prefix = "data:image/png;base64,"
            if not src.startswith(prefix):
                raise ValueError("图片未内嵌，已停止导出")
            data = base64.b64decode(src[len(prefix):],validate=True)
            with Image.open(BytesIO(data),formats=("PNG",)) as image:
                size = min(Inches(image.width/96),Inches(5.5),limit,height*image.width/image.height)
            paragraph.add_run().add_picture(BytesIO(data),width=int(size))
        elif node.tag == "br":
            paragraph.add_run().add_break()
        write(node.text)
        for child in node:
            if child.tag=="table" and container is not None:
                render_table(child,limit,container)
                # python-docx appends a required paragraph after a nested table.
                paragraph=container.paragraphs[-1]
            elif child.tag not in ("ol","ul"):
                paragraph=inline(child,paragraph,limit,tags,container)
            write(child.tail)
        return paragraph

    remaining_cells=0
    def render_table(node,available,parent=None):
        nonlocal remaining_cells
        if parent is None:
            remaining_cells=20000
        count,columns,layout=_word_grid(node)
        remaining_cells-=count*columns
        if remaining_cells<0:
            raise ValueError("嵌套表格总量过大，请改用网页 ZIP")
        owner=doc if parent is None else parent
        table=owner.add_table(rows=count,cols=columns)
        table.style="Table Grid"
        # Capture references once, before merges change row.cells indices.
        grid=[row.cells for row in table.rows]
        for y,x,last_y,last_x,content in layout:
            cell=grid[y][x]
            if last_y!=y or last_x!=x:
                cell=cell.merge(grid[last_y][last_x])
            limit=max(Inches(.1),available*(last_x-x+1)//columns-Inches(.2))
            inline(content,cell.paragraphs[0],limit,container=cell)

    def block(node, depth=0):
        if node.tag in ("section","figure","blockquote","div"):
            if (node.text or "").strip(): doc.add_paragraph(node.text)
            for child in node:
                block(child, depth)
                if (child.tail or "").strip(): doc.add_paragraph(child.tail)
        elif node.tag in ("ol","ul"):
            start = int(node.get("start","1")) if node.tag=="ol" else 1
            for i,item in enumerate(node.findall("li"),start):
                p = doc.add_paragraph(f"{i}. " if node.tag=="ol" else "• ")
                p.paragraph_format.left_indent = Inches(.2*min(depth,8))
                inline(item,p)
                for child in item:
                    if child.tag in ("ol","ul"): block(child,depth+1)
        elif node.tag == "table":
            render_table(node,width)
        elif node.tag == "hr":
            doc.add_paragraph("────────")
        else:
            p = doc.add_heading("",int(node.tag[1])) if node.tag in sharehtml.HEADINGS else doc.add_paragraph()
            inline(node,p)

    block(html.fragment_fromstring(text,create_parent="div",parser=html.HTMLParser(no_network=True)))
    doc.save(path)


def _page_cuts(picture, rows, count):
    """Prefer quiet strips near each balanced break, keeping every page in bounds."""
    from PIL import Image, ImageChops

    cuts = [0]
    for left in range(count, 1, -1):
        top = cuts[-1]
        target = top + (picture.height - top) // left
        radius = min(120, rows // 8)
        # Leave enough capacity for the remaining pages even after an early cut.
        low = max(target - radius, picture.height - (left - 1) * rows)
        high = min(target + radius, top + rows)
        if low == high or picture.width < 8:
            cuts.append(target)
            continue
        band = picture.crop((0, low - 4, picture.width, high + 4)).convert("RGBA")
        gray = Image.new("L", band.size, 255)
        gray.paste(band.convert("L"), mask=band.getchannel("A"))

        def edges(dx, dy):
            delta = ImageChops.difference(gray, ImageChops.offset(gray, dx, dy))
            return delta.point(lambda v: 255 if v >= 12 else 0).resize(
                (1, gray.height), Image.Resampling.BOX).tobytes()

        # Stable vertical table dividers are acceptable. Reject crossbars and
        # changing text strokes throughout the six rows around a candidate.
        across, down = edges(1, 0), edges(0, 1)
        candidates = []
        for cut in range(low, high + 1):
            j = cut - low + 4
            if max(down[j-2:j+3]) > 1:
                continue
            ink = max(across[j-3:j+3])
            if ink <= 10:
                candidates.append((ink, abs(cut - target), cut))
        cuts.append(min(candidates)[2] if candidates else target)
    return cuts + [picture.height]


def _paginate_images(text):
    """Keep tall captures readable in Word without relying on its clipping rules."""
    remaining = 256

    def split(match):
        nonlocal remaining
        from PIL import Image
        raw = base64.b64decode(match[1], validate=True)
        with Image.open(io.BytesIO(raw), formats=("PNG",)) as picture:
            # Pandoc otherwise assumes 72 dpi. Leave room for paragraph spacing.
            width = min(5.5, picture.width / 96)
            rows = int(7.25 * picture.width / width)
            # Keep a normal portrait page (including A4) together.
            if picture.height <= rows or picture.height <= 1.6 * picture.width:
                width = min(width, 7.25 * picture.width / picture.height)
                return match[0].replace("<img ", f'<img width="{width:.4f}in" ')
            count = (picture.height + rows - 1) // rows
            remaining -= count
            if remaining < 0:
                raise ValueError("长图分段超过 256 段，请分篇导出或改用网页。")
            cuts = _page_cuts(picture, rows, count)
            pieces = []
            for top, bottom in zip(cuts, cuts[1:]):
                buf = io.BytesIO()
                picture.crop((0, top, picture.width, bottom)).save(buf, format="PNG")
                data = base64.b64encode(buf.getvalue()).decode("ascii")
                pieces.append(f'<img width="{width:.4f}in" alt="文中插图" src="data:image/png;base64,{data}">')
            return "<br>".join(pieces)

    return re.sub(r'<img alt="文中插图" src="data:image/png;base64,([A-Za-z0-9+=/]+)">', split, text)


def _picture_spacing(path):
    # Word applies paragraph widow/orphan rules to image-only lines too.
    from docx import Document
    from docx.shared import Pt
    doc = Document(path)
    changed = False
    for paragraph in doc.paragraphs:
        if not paragraph.text.strip() and paragraph._p.xpath(".//w:drawing"):
            fmt = paragraph.paragraph_format
            fmt.widow_control = False
            fmt.keep_together = False
            fmt.keep_with_next = False
            fmt.space_before = Pt(0)
            fmt.space_after = Pt(0)
            fmt.line_spacing = 1.0
            changed = True
    if changed:
        doc.save(path)


def _word(html, docx):
    # Discard reader navigation and theme. Only the sanitized article can be
    # supplied to the sandboxed renderer, never raw Markdown or remote URLs.
    text = html.partition("<article>")[2].partition("<footer>")[0]
    # Keep the image, omit controls used only by the offline reader.
    text = re.sub(r'<input type="checkbox" id="zoom-\d+"[^>]*><label [^>]*>[^<]*</label>', "", text)
    text = re.sub(r"<header>.*?<h1>", "<h1>", text, count=1, flags=re.S)
    text = text.replace("</header>","")
    if not text or re.search(r'<[^>]+\s(?:src|href)=(?!"data:image/png;base64,)',text,re.I):
        raise ValueError("网页结构不兼容，已停止导出")
    text = _paginate_images(text)
    exe = shutil.which("pandoc")
    if not exe:
        _portable_word(text,docx)
        if "<img " in text:
            _picture_spacing(docx)
        convert_local._check_docx(docx)
        return
    try:
        p = subprocess.run([exe,"--sandbox","-f","html","-t","docx","-o","-"],
                           input=text.encode("utf-8"),capture_output=True,timeout=45,
                           creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),check=True)
    except (subprocess.SubprocessError,OSError):
        raise RuntimeError("无法生成 Word，请检查 Pandoc 版本及文档大小") from None
    if b"could not fetch resource" in p.stderr.lower():
        raise RuntimeError("未能嵌入图片，请改用网页 ZIP")
    docx.write_bytes(p.stdout)
    if "<img " in text:
        _picture_spacing(docx)
    convert_local._check_docx(docx)
    with zipfile.ZipFile(docx) as z:
        if "<img " in text and not any(name.startswith("word/media/") for name in z.namelist()):
            raise RuntimeError("图片未嵌入，请改用网页 ZIP")


def _destination(target):
    target = Path(target).absolute()
    fmt = target.suffix.lower()
    if fmt not in CHOICES:
        raise ValueError("请选择 ZIP、DOCX 或 PDF")
    if os.path.lexists(target):
        raise FileExistsError("输出已存在，请换名")
    return target,fmt


def _revision(payload):
    return payload["title"], hashlib.sha256(payload["markdown"].encode()).digest()


def _check_revision(payload, expected):
    if _revision(payload) != expected:
        raise ValueError("思源文档已变化，未生成 ZIP。请重新预览后选择附件。")


def export(client, doc_id, target,theme="浅色",*,attachments=(),location=None,expected=None,versions=None):
    target,fmt=_destination(target)
    selected=tuple(dict.fromkeys(attachments))
    if selected and (fmt!=".zip" or len(selected)>10 or
                     not all(sharehtml.ATTACHMENT.fullmatch(x) for x in selected)):
        raise ValueError("仅 ZIP 可带附件，最多选 10 个有效文件。")
    if location is not None and location["id"]!=doc_id:raise ValueError("所选文档已变化，请重新选择。")
    def fetch():
        return client.export_selected(location) if location is not None else client.export(doc_id)
    payload = fetch()
    if expected is not None:
        _check_revision(payload, expected)
    found={}
    draft = sharehtml.prepare(payload["title"],payload["markdown"],client.asset,
                              theme=theme if fmt==".zip" else "浅色",candidates=found,selected=selected)
    html,issues=draft.output(expand=fmt!=".zip")
    if not set(selected).issubset(found):
        raise ValueError("文档附件已变化，请重新选择。")
    verify = None
    if selected:
        revision = _revision(payload)
        def verify():
            _check_revision(fetch(), revision)
    return _write(target,fmt,html,issues,client,selected,verify=verify,versions=versions)


def export_reviewed(draft,target):
    """Use the sanitized, reviewed snapshot only. No client or attachment fetch."""
    target,fmt=_destination(target)
    html,issues=draft.output(expand=fmt!=".zip")
    return _write(target,fmt,html,issues)


class ReviewedAttachments:
    """Keep private paths and the client out of the portable draft."""
    def __init__(self,client,doc,data,paths,draft):
        self.client,self.doc,self.draft=client,doc.copy(),draft
        self.paths={path:tuple(indices) for path,indices in paths.items()}
        self.revision=_revision(data)

    def verify(self):
        _check_revision(self.client.export_selected(self.doc), self.revision)

    def versions(self,selected):
        return original_versions(self.client,self.doc,self.revision,self.paths,selected)

    def save(self,target,selected,versions=None):
        target,fmt=_destination(target)
        selected=tuple(dict.fromkeys(selected))
        if fmt!=".zip" or not 1<=len(selected)<=10 or any(p not in self.paths for p in selected):
            raise ValueError("请从当前预览选择 1 至 10 个附件并另存为 ZIP。")
        self.verify()
        html,issues=self.draft.output(attachment_slots=[(p,self.paths[p]) for p in selected])
        return _write(target,fmt,html,issues,self.client,selected,verify=self.verify,versions=versions)


def _write(target,fmt,html,issues,client=None,selected=(),*,verify=None,versions=None):
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".fd-share-") as folder:
        tmp = Path(folder)
        out = tmp / ("result"+fmt)
        if fmt==".zip":
            _archive(out,html,issues,client,selected,versions)
        else:
            docx = tmp/"result.docx"
            _word(html,docx)
            if fmt==".pdf":
                convert_local.convert(docx,out,timeout=120)
        if verify:verify()
        convert_local._publish(out,target)
    return issues


def choose_attachments(ui,paths,save,back,*,reviewed=False,inspect):
    import tkinter as tk
    from tkinter import ttk,messagebox
    if not paths:
        ui.msg.set("当前文档没有可打包的 PDF、UTF-8 TXT 或 Office 附件。")
        return
    ui.page("选择随网页分享的附件")
    if reviewed:
        ui.label("沿用当前预览的正文、选图和补图。需联网读取所选原件，原件内的图片不受选图设置影响。")
    ui.label("默认不选。单击选择或取消，最多 10 个，单个 16 MiB，合计 32 MiB。")
    ui.label("附件按编号保存原件，可能包含作者、批注、修订和其他私人信息。仅选择你信任且可以分享的文件。")
    ui.label("可点「核对版本」先读取所选原件。保存时再次读取，内容有变化就停止打包。")
    row=ui.row()
    listing=tk.Listbox(row,selectmode="multiple",exportselection=False,height=9,activestyle="none",
                       relief="flat",bg=tone("#f4f8fc"),selectbackground=tone("#cdeae4"),selectforeground=tone("#183f45"))
    scrollbar=ttk.Scrollbar(row,command=listing.yview)
    listing.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right",fill="y")
    listing.pack(fill="x",expand=True)
    for i,p in enumerate(paths,1):
        listing.insert("end",f"  {i:02}   {p[7:]}")
    horizontal=ttk.Scrollbar(ui.main,orient="horizontal",command=listing.xview)
    horizontal.pack(fill="x")
    listing.configure(xscrollcommand=horizontal.set)
    versions=None
    def check():
        nonlocal versions
        selected=tuple(paths[i] for i in listing.curselection())
        if not 1<=len(selected)<=10:
            ui.msg.set("请先选择 1 到 10 个附件。")
            return
        versions={}  # A failed refresh must never silently disable verification.
        def task():
            import siyuan
            try:return inspect(selected)
            except ValueError as exc:raise siyuan.Error(str(exc)) from None
        def done(result):
            nonlocal versions
            versions=result
            total=sum(size for size,_ in result.values())
            ui.msg.set(f"已记录 {len(result)} 个原件版本，共 {total:,} 字节。更改选择后请重新核对。")
        ui.run(task,done)
    def confirm():
        selected=tuple(paths[i] for i in listing.curselection())
        if not 1<=len(selected)<=10:
            ui.msg.set("请选择 1 到 10 个附件。若不带附件，请返回并选网页和图片 ZIP。")
            return
        if versions is not None and tuple(versions)!=selected:
            ui.msg.set("所选附件已变化，请重新核对版本。")
            return
        status="将逐一检查版本，变化时停止保存。" if versions is not None else "未核对版本，按下载时的内容保存。"
        if messagebox.askokcancel("确认附带原件","以下文件的内容和元数据将原样保存。"+status+"\n\n"+
                "\n".join(f"{n:02}   {p[7:]}" for n,p in enumerate(selected,1)),
                parent=ui.root,default="cancel"):
            save(".zip",selected,versions)
    row=ui.row()
    ui.button(row,"另存含附件的 ZIP",confirm,True)
    ui.button(row,"核对版本",check)
    ui.button(row,"返回",back)
    return listing


def present(ui,client):
    def choose(doc):
        ui.page("导出笔记副本")
        ui.label(doc["path"])
        ui.label("只导出当前文档。内嵌思源图片，默认省略附件、外链和动态内容。保存后请复核再分享。")
        ui.label("ZIP 含离线网页和单独图片。Word 和 PDF 使用阅读排版，可能改变原有分页。")
        from notes_ui import reading_theme
        theme=reading_theme(ui)
        def save(fmt,attachments=(),style=None,expected=None,versions=None):
            from notes_ui import share_components
            if not share_components(ui):return
            from ui_theme import ensure_component
            if fmt != ".zip" and not ensure_component(ui, "office"):return
            name = sharehtml.suggested_name(doc["title"])
            path = filedialog.asksaveasfilename(parent=ui.root, initialfile=name+fmt,defaultextension=fmt,
                filetypes=[(CHOICES[fmt],"*"+fmt)],confirmoverwrite=False)
            if not path:
                return
            if Path(path).suffix.lower()!=fmt:
                ui.msg.set(f"请选择以 {fmt} 结尾的文件名。")
                return
            if style is None:
                style=theme.get()
            def task():
                import siyuan
                try:
                    return export(client,doc["id"],path,theme=style,attachments=attachments,location=doc,expected=expected,versions=versions)
                except (RuntimeError,ValueError,TimeoutError) as exc:
                    raise siyuan.Error(str(exc)) from None
            def done(issues):
                ui.msg.set("已保存到 "+path+"\n"+("\n".join(issues) if issues else "完成。请核对内容后再分享。"))
            ui.run(task,done)
        row = ui.row()
        for fmt,label in CHOICES.items():
            b = ui.button(row,label,lambda f=fmt:save(f),fmt==".zip")
            if fmt==".pdf" and not convert_local._word_available():
                b.state(["disabled"])
                # Window.run re-enables all registered buttons on task completion.
                ui.buttons.remove(b)
                ui.label("PDF 需要本机 Word 及 pywin32。")
        def pick_files():
            # Capture Tk values before changing pages.
            style=theme.get()
            def load():
                payload=client.export_selected(doc)
                return attachment_choices(payload),_revision(payload)
            def loaded(result):
                paths,revision=result
                choose_attachments(ui,paths,lambda fmt,items,v:save(fmt,items,style,revision,v),lambda:choose(doc),
                                   inspect=lambda items:original_versions(client,doc,revision,paths,items))
            ui.run(load,loaded)
        ui.button(row,"选择附件…",pick_files)
        ui.button(row,"关闭",ui.close)
        ui.button(ui.row(),"先预览或补图…",lambda:ui.prepare_review(client,doc,theme.get()))
    ui.pick(client,choose,"选择要导出的思源文档")
