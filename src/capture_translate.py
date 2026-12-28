"""On-demand local OCR and opt-in text-only screenshot translation."""
import io
import json
import os
import re
import struct
from threading import Event
from functools import lru_cache
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, simpledialog, messagebox
from urllib import request, error

import siyuan as sy

ENDPOINT = "https://api.siliconflow.cn/v1/chat/completions"
MODEL = "tencent/Hunyuan-MT-7B"


def credential():
    return Path(os.environ["LOCALAPPDATA"]) / "FlowDeck" / "siliconflow.dpapi"


def store_key(value):
    if not re.fullmatch(r"[\x21-\x7e]{20,256}", value):
        raise sy.Error("请检查密钥格式。")
    target = credential()
    protected = sy.dpapi(value.encode(), True)
    target.parent.mkdir(exist_ok=True, parents=True)
    import tempfile
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(protected)
    try:
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class AlignmentError(sy.Error):
    pass


def check_stopped(stop):
    if stop is not None and stop.is_set():
        raise sy.Error("已停止翻译，原文仍保留。")


def translate(lines, target, request_fn=None, *, stop=None):
    # Short batches limit the cost of misalignment. Retry only malformed batches.
    output = []
    send = request_fn or request_batch

    def checked_send(batch):
        check_stopped(stop)
        try:
            return send(batch,target)
        finally:
            check_stopped(stop)

    start = 0
    while start < len(lines):
        end = min(start + 12, len(lines))
        while end > start + 1 and sum(map(len,lines[start:end])) > 900:
            end -= 1
        batch = tuple(lines[start:end])
        try:
            output.extend(checked_send(batch))
        except AlignmentError:
            if len(batch) == 1:
                raise
            for line in batch:
                output.extend(checked_send((line,)))
        start = end
    return output


def request_batch(lines, target):
    try:
        key = sy.dpapi(credential().read_bytes(), False).decode()
    except (OSError, ValueError, sy.Error):
        raise sy.Error("请先设置当前 Windows 账户的硅基流动密钥。") from None
    # Preserve a one-to-one mapping. Never guess positions if the model joins lines.
    numbered = len(lines) > 1
    payload = "\n".join(f"{i}. {s}" for i, s in enumerate(lines, 1)) if numbered else lines[0]
    prompt = (
        f"Translate the following text into {target}. Return only the translation. "
        "Preserve numbers, dates, times, units, and any ambiguity in the source. "
        "Do not add details such as AM or PM when the source does not specify them."
    )
    if numbered:
        prompt += " Preserve the line numbers and translate one line per input line."
    body = dict(model=MODEL, stream=False, max_tokens=4096,
                messages=[dict(role="user", content=prompt + "\n\n" + payload)])
    req = request.Request(ENDPOINT, json.dumps(body).encode(),
                          {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with request.build_opener(NoRedirect).open(req, timeout=35) as response:
            obj = json.loads(response.read(1024 * 1024))
        choice = obj["choices"][0]
        result = choice["message"]["content"].strip()
        finish = choice.get("finish_reason")
    except error.HTTPError as exc:
        raise sy.Error({401:"密钥无效，请重新设置。", 403:"请检查模型权限和余额。",
                        429:"请求频繁或额度不足，请稍后再试。"}.get(exc.code,
                        f"翻译服务返回 {exc.code}，请稍后再试。")) from None
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, OSError):
        raise sy.Error("连接超时或响应异常，原图仍保留。") from None
    if finish == "length" and numbered:
        raise AlignmentError("整批译文被截断，改为逐行翻译。")
    if finish not in (None,"stop") or not result or len(result) > 16000:
        raise sy.Error("译文为空或不完整。原图仍保留，可以检查原文后重试。")
    if not numbered:
        return [" ".join(result.splitlines())]
    rows = [re.fullmatch(r"(\d+)[.、．)]\s*(.+)", s.strip())
            for s in result.splitlines() if s.strip()]
    if len(rows) != len(lines) or any(not m or m[1] != str(i) or not m[2].strip()
                                      for i, m in enumerate(rows, 1)):
        raise AlignmentError("译文行号与原文不符。")
    return [m[2].strip() for m in rows]


def recognize(data):
    import scan_local, overlay
    from PIL import Image
    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
        if im.width * im.height > 16_000_000:
            raise sy.Error("选区过大，请缩小后重试。")
        image = im.convert("RGB")
    try:
        tsv = scan_local.recognize_tsv(data).stdout.decode("utf8")
    except Exception:
        raise sy.Error("本地识别失败，请检查 Tesseract 中英文语言包。") from None
    lines = {}
    for row in tsv.splitlines()[1:]:
        p = row.split("\t", 11)
        if len(p) != 12 or p[0] != "5" or not p[-1].strip():
            continue
        x,y,w,h = map(int,p[6:10])
        lines.setdefault(tuple(p[1:5]), []).append((x,y,x+w,y+h,p[-1]))
    boxes, texts = [], []
    for words in lines.values():
        for group in overlay.split_labels(image,words):
            text = overlay.source_line(group,"zh-en") or " ".join(w[4] for w in group)
            boxes.append((min(w[0] for w in group),min(w[1] for w in group),
                          max(w[2] for w in group),max(w[3] for w in group)))
            texts.append(text)
    if not texts:
        raise sy.Error("没有识别到文字，请放大后重新框选。")
    return image, boxes, texts


def render(image, boxes, source, target):
    return render_with_bounds(image,boxes,source,target)[0]


def render_with_bounds(image,boxes,source,target):
    import overlay
    output = image.copy()
    neighbours = boxes.copy()
    painted=[]
    for box, old, new in zip(boxes, source, target, strict=True):
        footprint=overlay.render_label(output,box,new,neighbours) if new and new!=old else None
        painted.append(footprint or box)
    return output,painted


def selection(widget):
    return widget.get("sel.first","sel.last") if widget.tag_ranges("sel") else ""


def line_at(boxes, original_size, preview_size, x, y):
    width,height=preview_size
    if not (0<=x<width and 0<=y<height):
        return None
    x=x*original_size[0]/width
    y=y*original_size[1]/height
    return next((i for i,(l,t,r,b) in enumerate(boxes) if l<=x<r and t<=y<b),None)


def save_file(path, kind, picture, full, part):
    from notes_ui import write_copy

    suffix = ".png" if kind == "image" else ".txt"
    if path.suffix.lower() != suffix:
        raise sy.Error("请选择 " + suffix + " 文件。")
    if kind == "image":
        buf = io.BytesIO()
        picture.save(buf, "PNG")
        content = buf.getvalue()
    else:
        text = part if kind == "part" else full
        if not text:
            raise sy.Error("请先拖选要保存的译文。")
        content = text.encode("utf-8")
    write_copy(path, content, suffix)


def pin_bytes(image,x,y,screen):
    from visual_transfer import HEADER, pin_info
    zoom=min(1.,screen[0]*.8/image.width,screen[1]*.8/image.height)
    raw=HEADER.pack(b"FDP1",*image.size,x,y,zoom,255,0)+image.convert("RGBA").tobytes("raw","BGRA")
    pin_info(raw)
    return raw


def capture_bytes(image):
    return struct.pack("<4sII",b"FDT1",*image.size)+image.convert("RGBA").tobytes("raw","BGRA")


def present(ui, data):
    from PIL import ImageTk
    from ui_theme import follow_work_area, text_selection_style
    root = ui.root
    root.title("FlowDeck   ·   截图翻译")
    ui.section.configure(text="FLOWDECK    /    截图翻译")
    root.resizable(True,True)
    follow_work_area(root,minimum=(480,350))
    max_w = root.maxsize()[0]
    ui.frame.configure(padding=(14,10))
    ui.main.pack_configure(pady=(4,0))
    ui.main.pack_configure(fill="both",expand=True)
    ui.status_label.pack_configure(side="bottom",before=ui.main,pady=(6,0))
    ui.page("正在本机识别…")
    # Capture hides its overlay before the helper maps. Give this explicitly
    # requested window one foreground handoff without keeping it topmost.
    max_width, max_height = root.maxsize()
    width = min(max_width, round(root.winfo_fpixels("510p")))
    height = min(max_height, round(root.winfo_fpixels("410p")))
    root.geometry(f"{width}x{height}")
    root.attributes("-topmost", True)
    root.deiconify()
    root.lift()
    root.after(350, lambda: root.attributes("-topmost", False))
    cached_request = lru_cache(maxsize=50)(request_batch)
    last_edit = {}
    target = tk.StringVar(root,"Simplified Chinese")

    def resume_capture():
        ui.translated_capture = b"FDT0"
        ui.close()

    def controls(parent):
        frame = ttk.Frame(parent)
        frame.pack(fill="x", pady=(4,0))
        return frame

    def footer_for_page():
        frame = ttk.Frame(ui.main)
        frame.pack(side="bottom", fill="x", pady=(6,0))
        return frame

    def page(title):
        ui.page(title)
        ui.main.winfo_children()[0].configure(font=("Microsoft YaHei UI",10,"bold"))

    def review(image, boxes, texts, detected_texts=None):
        if detected_texts is None:
            detected_texts = tuple(texts)
        current = [image]

        def content():
            body = ttk.Frame(ui.main)
            body.pack(fill="both", expand=True, pady=(4,0))
            body.columnconfigure(0,weight=1)
            body.rowconfigure(2,weight=1)
            return body

        def show(picture):
            current[0] = picture
            width,height = body.winfo_width(),body.winfo_height()
            # Preserve an editable text area even when the monitor is short
            # or uses a large text scale. Let the image use the space left over.
            reserved = area.winfo_reqheight() + (prompt.winfo_reqheight() if prompt else 0)
            bounds = (max(1,min(680,width)),max(1,min(245,height-reserved)))
            previous = getattr(preview,"rendered",None)
            if previous is not None and previous[0] is picture and previous[1] == bounds:
                return
            thumb = picture.copy()
            thumb.thumbnail(bounds)
            preview.image = ImageTk.PhotoImage(thumb,master=root)
            preview.rendered = (picture,bounds)
            if isinstance(preview,tk.Canvas):
                preview.configure(width=thumb.width,height=thumb.height)
                preview.itemconfigure("picture",image=preview.image)
                preview.delete("row")
            else:
                preview.configure(image=preview.image)

        def editor(lines, readonly):
            frame = ttk.Frame(body)
            frame.grid(row=2,column=0,sticky="nsew")
            area = tk.Text(frame, width=54, height=2, wrap="word", undo=True,
                           padx=10,pady=8,relief="flat",exportselection=False,
                           font=("Microsoft YaHei UI",10),**text_selection_style())
            scroll = ttk.Scrollbar(frame,command=area.yview)
            area.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right",fill="y")
            area.pack(fill="both",expand=True)
            area.insert("1.0","\n".join(lines))
            if readonly:
                area.configure(state="disabled")
            return area

        def configure_key():
            value = simpledialog.askstring("硅基流动","API Key · 仅保存在本机当前账户",show="•",parent=root)
            if value:
                try:
                    store_key(value.strip())
                    cached_request.cache_clear()
                    ui.msg.set("已加密保存密钥。")
                except (sy.Error,OSError):
                    ui.msg.set("密钥保存失败，请检查输入和本机权限。")

        def completed(result):
            nonlocal preview, footer, body, prompt, area
            (picture,rendered_boxes), translated = result
            page("翻译结果")
            footer = footer_for_page()
            body = content()
            preview = tk.Canvas(body,highlightthickness=0,borderwidth=0,width=1,height=1)
            preview.create_image(0,0,anchor="nw",tags="picture")
            preview.grid(row=0,column=0)
            original = tk.BooleanVar(root,False)
            actions=controls(footer)
            ttk.Checkbutton(actions,text="对照原图",variable=original,
                            command=lambda:show(image if original.get() else picture)).pack(side="left")
            prompt=ttk.Label(body,text="点击图中文字",anchor="center")
            prompt.grid(row=1,column=0,sticky="ew")
            area = editor(translated,False)
            area.focus_set()

            def point_at(event):
                size=(preview.image.width(),preview.image.height())
                areas=boxes if original.get() else rendered_boxes
                return line_at(areas,image.size,size,event.x,event.y)

            def clear_highlight():
                preview.delete("row")
                prompt.configure(text="点击图中文字")

            def highlight(event):
                index=point_at(event)
                clear_highlight()
                preview.configure(cursor="hand2" if index is not None else "")
                if index is None:
                    return
                x_scale=preview.image.width()/image.width
                y_scale=preview.image.height()/image.height
                l,t,r,b=(boxes if original.get() else rendered_boxes)[index]
                preview.create_rectangle(l*x_scale,t*y_scale,r*x_scale,b*y_scale,
                                         outline="#477cc7",width=2,tags="row")
                source=texts[index]
                prompt.configure(text=source if len(source)<=18 else source[:17]+"…")

            def pick_preview(event):
                index=point_at(event)
                if index is None:
                    return
                if len(area.get("1.0","end-1c").split("\n"))!=len(boxes):
                    ui.msg.set("请先恢复译文行数，再从图片定位文字。")
                    return
                start=f"{index+1}.0"
                area.tag_remove("sel","1.0","end")
                area.tag_add("sel",start,f"{index+1}.end")
                area.mark_set("insert",start)
                area.see(start)
                area.focus_set()

            preview.bind("<Motion>",highlight)
            preview.bind("<Leave>",lambda _: clear_highlight())
            preview.bind("<Button-1>",pick_preview)
            pending = [None]
            def refresh():
                nonlocal picture,rendered_boxes
                if pending[0]:
                    root.after_cancel(pending[0])
                    pending[0]=None
                if not area.winfo_exists():
                    return False
                rows=area.get("1.0","end-1c").split("\n")
                if rows==translated:
                    ui.msg.set("PNG 保留原始尺寸  ·  文字保存为 UTF-8 TXT")
                    return True
                if len(rows)!=len(boxes) or any(not line.strip() or len(line)>3000 for line in rows):
                    ui.msg.set("保存图片前请恢复原行数并检查空行或超长行。文字仍可另存。")
                    return False
                try:
                    picture,rendered_boxes=render_with_bounds(image,boxes,detected_texts,rows)
                except (ValueError,OSError):
                    ui.msg.set("译图排版失败，仍可保存文字。")
                    return False
                translated[:]=rows
                last_edit.clear()
                last_edit[(tuple(texts),target.get())]=rows.copy()
                if not original.get():
                    show(picture)
                ui.msg.set("译图已更新  ·  本次修改仅在本机处理")
                return True
            def changed(_):
                if not area.edit_modified():
                    return
                area.edit_modified(False)
                if pending[0]:
                    root.after_cancel(pending[0])
                pending[0]=root.after(350,refresh)
            area.edit_modified(False)
            area.bind("<<Modified>>",changed)
            bar = controls(footer)

            def save(kind):
                if kind=="image" and not refresh():
                    return
                part = selection(area)
                if kind == "part" and not part:
                    ui.msg.set("请先拖选要保存的译文。")
                    return
                ext = ".png" if kind == "image" else ".txt"
                title = {"image":"翻译截图","full":"全部译文","part":"选中译文"}[kind]
                name = filedialog.asksaveasfilename(parent=root,title="保存"+title,initialfile=title+ext,
                    defaultextension=ext,filetypes=[(title,"*"+ext)],confirmoverwrite=False)
                if not name:
                    return
                try:
                    save_file(Path(name),kind,picture,area.get("1.0","end-1c"),part)
                    ui.msg.set("已保存  ·  "+Path(name).name)
                except FileExistsError:
                    ui.msg.set("文件已存在，请另选名称。")
                except sy.Error as exc:
                    ui.msg.set(str(exc))
                except OSError:
                    ui.msg.set("保存失败，请检查目录权限与磁盘空间。")

            ui.button(bar,"保存译图",lambda:save("image"),True)
            ui.button(bar,"保存全部译文",lambda:save("full"))
            part = ui.button(bar,"保存选中",lambda:save("part"))
            part.state(["disabled"])
            area.bind("<<Selection>>",lambda _:part.state(["!disabled" if selection(area) else "disabled"]))
            def pin():
                if not refresh():
                    return
                ui.restored_pin=pin_bytes(picture,root.winfo_x(),root.winfo_y(),
                                          (root.winfo_screenwidth(),root.winfo_screenheight()))
                ui.close()
            ttk.Button(actions,text="贴到桌面",command=pin).pack(side="right")
            def apply_capture():
                if not refresh():
                    return
                ui.translated_capture=capture_bytes(picture)
                ui.close()
            ttk.Button(actions,text="应用到选区",command=apply_capture).pack(side="right",padx=(0,4))
            def back():
                if refresh():
                    review(image,boxes,texts,detected_texts)
                elif messagebox.askyesno(
                        "返回原文","译文行数有变化。放弃本次未排版的修改？",parent=root,default="no"):
                    review(image,boxes,texts,detected_texts)
            navigation = controls(footer)
            ui.button(navigation,"返回原文",back)
            ui.button(navigation,"返回截图",resume_capture)
            body.bind("<Configure>", lambda _: show(current[0]))
            show(picture)
            ui.msg.set("PNG 保留原始尺寸  ·  文字保存为 UTF-8 TXT")

        page("核对原文")
        footer = footer_for_page()
        body = content()
        prompt = None
        preview = ttk.Label(body)
        preview.grid(row=0,column=0)
        area = editor(texts,False)
        languages = controls(footer)
        for name,lang in [("译成中文","Simplified Chinese"),("译成英文","English")]:
            ttk.Radiobutton(languages,variable=target,text=name,value=lang).pack(side="left",padx=(0,12))
        ttk.Label(footer,text="翻译仅发送文字给硅基流动。多行可能分批计费。",
                  wraplength=min(400,max(1,max_w-28))).pack(anchor="w",pady=(4,0))
        submit_row = controls(footer)
        ui.button(submit_row,"设置密钥",configure_key)
        ui.button(submit_row,"返回截图",resume_capture)

        def submit():
            lines = area.get("1.0","end-1c").split("\n")
            if len(lines) != len(boxes) or any(not s.strip() for s in lines):
                ui.msg.set("请保留原来的行数，每行都需要有文字。")
                return
            if len(lines)>100 or sum(map(len,lines))>3000:
                ui.msg.set("请将选区缩小到 100 行、3000 字以内。")
                return
            if not credential().is_file():
                configure_key()
                return
            lang = target.get()
            texts[:] = lines
            stop = Event()
            ui.edit_stop = stop

            def cancel():
                stop.set()
                submit_button.state(["disabled"])
                ui.msg.set("正在停止翻译。已发送的请求会等到返回。")

            def work():
                translated = last_edit.get((tuple(lines),lang)) or translate(
                    lines, lang, cached_request, stop=stop
                )
                translated = translated.copy()
                result = render_with_bounds(image,boxes,detected_texts,translated), translated
                check_stopped(stop)
                return result

            def done(result):
                if stop.is_set():
                    ui.msg.set("已停止翻译，原文仍保留。")
                else:
                    completed(result)

            def unlock():
                area.configure(state="normal")
                submit_button.configure(text="发送文字并翻译",command=submit)

            area.configure(state="disabled")
            ui.run(work,done,locked=languages.winfo_children(),on_finish=unlock)
            submit_button.configure(text="停止翻译",command=cancel)
            submit_button.state(["!disabled"])
            ui.msg.set("正在翻译…")
        submit_button = ui.button(submit_row,"发送文字并翻译",submit,True)
        body.bind("<Configure>", lambda _: show(current[0]))
        show(image)
    ui.button(ui.row(),"返回截图",resume_capture)
    ui.run(lambda:recognize(data),lambda result:review(*result))
