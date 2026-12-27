"""Proofread only mapped screenshot cells. Keep values unchanged until individual review."""
import hashlib
import io
import queue
import threading
import tkinter as tk
from ui_theme import tone
from tkinter import ttk, messagebox

import cell_review
import harness

GROUP = 12

KINDS={"missing":"疑似漏识","column":"列错位","split":"疑似误拆","merge":"疑似误合并","clipped":"文字截断"}

def layout_image(image,areas):
    from PIL import Image,ImageDraw
    for bound in (1800,1400,1050,800):
        page=image.convert("L")
        page.thumbnail((bound,bound),Image.Resampling.LANCZOS)
        sx,sy=page.width/image.width,page.height/image.height
        # Reserve the final palette entry for the detected cell boundaries.
        page=page.quantize(colors=31,dither=Image.Dither.NONE)
        palette=page.getpalette()[:93]
        page.putpalette(palette+[0]*(93-len(palette))+[0,183,225])
        pen=ImageDraw.Draw(page)
        for l,t,r,b in areas.values():
            pen.rectangle((l*sx,t*sy,max(l*sx,r*sx-1),max(t*sy,b*sy-1)),outline=31)
        out=io.BytesIO()
        page.info.clear()
        page.save(out,format="PNG")
        if out.tell()<=360*1024:return out.getvalue()
    raise harness.Failure("本页图像过大，请使用本机原图核对。")


def layout_issues(answer):
    error=harness.Failure("版面结果格式或坐标无效，已丢弃。")
    if type(answer)!=dict or set(answer)!={"issues"}:raise error
    items=answer["issues"]
    if type(items)!=list or len(items)>24:raise error
    result=[]
    for item in items:
        if type(item)!=dict or set(item)!={"kind","box"}:raise error
        kind,box=item["kind"],item["box"]
        if type(kind)!=str or kind not in KINDS or type(box)!=list or len(box)!=4:raise error
        if not all(type(v)==int and 0<=v<=1000 for v in box):raise error
        if box[0]>=box[2] or box[1]>=box[3]:raise error
        issue=(KINDS[kind],tuple(box))
        if issue not in result:result.append(issue)
    return result


def layout_call(data,model,key,stop,*,agreed=False):
    if not agreed or stop.is_set():raise harness.Failure("已取消")
    request=dict(provider=cell_review.provider(key),task="page-layout-v1",model=model,
                 digest=hashlib.sha256(data).hexdigest())
    cached=cell_review.cache_exchange(stop,b"GET",request)
    if cached is not None:return layout_issues(cached),True
    answer=cell_review.vision_call(model,data,key,stop,layout=True)
    if stop.is_set():raise harness.Failure("已取消")
    checked=layout_issues(answer)
    cell_review.cache_exchange(stop,b"PUT",request,answer)
    return checked,False


def layout_preview(parent,image,areas,page,done):
    from PIL import Image,ImageTk
    try:data=layout_image(image,areas)
    except harness.Failure as exc:
        messagebox.showerror("整页校对",str(exc),parent=parent)
        return
    dlg=tk.Toplevel(parent)
    dlg.transient(parent)
    dlg.title(f"{page} · 整页 AI 校对发送预览")
    frame=ttk.Frame(dlg,padding=12)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="将发送本页完整图片，含页眉、页脚和未标黄区域。青框为本机定位范围。").pack()
    with Image.open(io.BytesIO(data)) as png:
        preview=png.convert("RGB")
    preview.thumbnail((min(890,dlg.winfo_screenwidth()-120),max(140,dlg.winfo_screenheight()-370)))
    dlg.photo=ImageTk.PhotoImage(preview,master=dlg)
    ttk.Label(frame,image=dlg.photo).pack(pady=6)
    row=ttk.Frame(frame)
    row.pack(fill="x")
    ttk.Label(row,text="视觉模型 ID").pack(side="left")
    model=ttk.Entry(row,width=23)
    model.pack(side="left",padx=6)
    on_device,route_button=cell_review.route(row)
    msg=tk.StringVar(dlg,"请使用支持图片输入的本机服务或 OpenCode Console 模型。")
    ttk.Label(frame,textvariable=msg,wraplength=520).pack(anchor="w",pady=6)
    stop=threading.Event()
    events=queue.Queue()
    def close():
        stop.set()
        dlg.destroy()
        if parent.winfo_exists():parent.grab_set()
    def poll():
        try:result=events.get_nowait()
        except queue.Empty:
            dlg.after(80,poll)
            return
        if isinstance(result,str):
            msg.set(result)
            send.state(["!disabled"])
            model.state(["!disabled"])
            route_button.state(["!disabled"])
            return
        close()
        done(*result)
    def start():
        name=model.get().strip()
        try:
            key=cell_review.consent(dlg,"确认发送整页图片",
                f"{page} · 整页，含未标黄区域，最多一次请求。",name,on_device.get())
        except harness.Failure as exc:
            msg.set(str(exc))
            return
        if not key:return
        route_button.state(["disabled"])
        send.state(["disabled"])
        model.state(["disabled"])
        msg.set("正在核对版面…关闭即可停止等待。")
        def worker():
            try:events.put(layout_call(data,name,key,stop,agreed=True))
            except harness.Failure as exc:events.put(str(exc))
            except Exception:events.put("复核中断，请检查模型或网络。")
        threading.Thread(target=worker,daemon=True).start()
        poll()
    send=ttk.Button(row,text="确认范围…",command=start)
    send.pack(side="left")
    ttk.Button(row,text="关闭",command=close).pack(side="right")
    dlg.protocol("WM_DELETE_WINDOW",close)
    dlg.bind("<Escape>",lambda _:close())
    dlg.grab_set()
    return dlg


def validate(keys, answer):
    if (type(answer) is not dict or set(answer) != {"cells"}
            or type(answer["cells"]) is not dict or set(answer["cells"]) != set(keys)):
        raise harness.Failure("返回的单元格地址不完整或存在多余内容，已停止。")
    result = {}
    for key in keys:
        item = answer["cells"][key]
        if (type(item) is dict and set(item) == {"clear", "text"}
                and item["clear"] is False and item["text"] == ""):
            result[key] = None
        else:
            result[key] = cell_review.validate(item)
    return result


def sheets(image, boxes):
    """Keep image boundaries explicit. Recursively split large pages without recompressing text."""
    from PIL import Image, ImageDraw, ImageFont

    def build(keys):
        columns = min(3, len(keys))
        sheet = Image.new("RGB", (columns * 408, ((len(keys)+columns-1)//columns)*164), "#dfeaed")
        pen = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.truetype("arial.ttf", 18)
        except OSError:
            font = ImageFont.load_default()
        for index, key in enumerate(keys):
            x, y = index % columns * 408, index // columns * 164
            part = image.crop(boxes[key]).convert("RGB")
            part.thumbnail((400, 128))
            pen.rectangle((x, y, x+405, y+27), fill="#195682")
            pen.text((x+10, y+3), key, font=font, fill="white")
            pen.rectangle((x, y+28, x+405, y+161), fill="white")
            sheet.paste(part, (x+(406-part.width)//2, y+28+(134-part.height)//2))
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        data = buf.getvalue()
        if len(data) <= 360*1024:
            yield keys, data
        elif len(keys) > 1:
            mid = len(keys)//2
            yield from build(keys[:mid])
            yield from build(keys[mid:])
        else:
            raise harness.Failure("图片过大，请使用本机复读。")

    keys = list(boxes)
    for start in range(0, len(keys), GROUP):
        yield from build(keys[start:start+GROUP])


def external(keys, data, model, key, stop, *, agreed=False):
    if not agreed or stop.is_set():
        raise harness.Failure("已取消")
    request = dict(provider=cell_review.provider(key), model=model, task="table-cards-v1",
                   digest=hashlib.sha256(data).hexdigest())
    cached=cell_review.cache_exchange(stop,b"GET",request)
    if cached is not None:
        return validate(keys, cached), True
    answer = cell_review.vision_call(model,data,key,stop,table=True)
    if stop.is_set():
        raise harness.Failure("已取消")
    checked = validate(keys, answer)
    cell_review.cache_exchange(stop,b"PUT",request,answer)
    return checked, False


def assess(old, new):
    if new is None:
        return "未读清"
    if new == old:
        return "一致"
    if any(ch.isnumeric() for ch in old+new):
        return "核对数字"
    if new.lstrip().startswith(("=", "+", "-", "@")):
        return "手动核对"
    return "文字差异"


def confirm(parent, model, total, pages, scope="",on_device=False):
    return cell_review.consent(parent,"确认本页复核" if scope else "确认整表复核",
        scope+f"将按预览发送 {total} 格原图及格号，最多 {pages} 次请求。",model,on_device)


def present(review):
    from PIL import Image, ImageTk
    if not review.commit():
        return
    boxes = {}
    original = {}
    for name, (cell, right, *_) in review.cells.items():
        area = review.bounds(cell, right)
        if area:
            boxes[name] = area
            original[name] = str(cell.value or "")
    if not boxes:
        review.ui.msg.set("没有可定位的单元格，请手动核对。")
        return
    image = review.source["image"]
    dlg = tk.Toplevel(review.ui.root)
    page=review.source.get("page_label","")
    dlg.title(f"FlowDeck · {page}复核" if page else "FlowDeck · 整表复核")
    dlg.transient(review.ui.root)
    frame = ttk.Frame(dlg, padding=14)
    frame.pack(fill="both", expand=True)
    row = ttk.Frame(frame)
    row.pack(fill="x")
    title = tk.StringVar(dlg)
    ttk.Label(row, textvariable=title).pack(side="left")
    preview = ttk.Label(frame, anchor="center")
    preview.pack(fill="both", expand=True, pady=5)
    index = 0
    # Only keep current preview in memory. Page boundaries are reused during sending.
    pages = []
    current = list(boxes)
    def redraw(delta=0):
        nonlocal index
        index = max(0, min(index+delta, len(pages)-1))
        names = pages[index]
        split = list(sheets(image, {k:boxes[k] for k in names}))
        if len(split)>1:
            pages[index:index+1]=[group for group,_ in split]
        _, data = split[0]
        with Image.open(io.BytesIO(data)) as im:
            im.thumbnail((720, max(125, min(315, dlg.winfo_screenheight()-530))))
            preview.photo = ImageTk.PhotoImage(im, master=dlg)
        preview.configure(image=preview.photo)
        title.set(f"发送预览   {index+1} / {len(pages)}   ·   共 {len(current)} 格   ·   缺少定位 {len(review.cells)-len(boxes)} 格")
    def scope():
        nonlocal index, current, pages
        results.clear()
        tree.delete(*tree.get_children())
        for control in (accept,locate):
            control.state(["disabled"])
        msg.set("本机复读无需模型。AI 仅发送预览图片，发送前另行确认。")
        pending = set(review.pending)
        current = [k for k in boxes if k in pending] if marked.get() else list(boxes)
        pages = [current[i:i+GROUP] for i in range(0,len(current),GROUP)]
        index = 0
        if pages:
            redraw()
        else:
            title.set("没有已标黄且可定位的单元格")
            preview.configure(image="")
    ttk.Button(row, text="下一组", command=lambda:redraw(1) if pages else None).pack(side="right")
    ttk.Button(row, text="上一组", command=lambda:redraw(-1) if pages else None).pack(side="right")
    marked = tk.BooleanVar(dlg, bool(page))
    only = ttk.Checkbutton(row,text="只核对标黄格",variable=marked,command=scope)
    only.pack(side="right", padx=12)
    controls = ttk.Frame(frame)
    controls.pack(fill="x")
    model = ttk.Entry(controls, width=24)
    model.insert(0, getattr(review, "vision_model", ""))
    msg = tk.StringVar(dlg,"本机复读无需模型。AI 仅发送预览图片，发送前另行确认。")
    ttk.Label(frame, textvariable=msg, wraplength=710, foreground=tone("#725223")).pack(anchor="w",pady=6)
    body = ttk.Frame(frame)
    body.pack(fill="both",expand=True)
    tree = ttk.Treeview(body, columns=("cell","state","old","new"), show="headings",height=6,selectmode="browse")
    for field, heading, width in zip(tree["columns"],("格号","结果","当前文字","复读建议"),(65,105,255,255)):
        tree.heading(field,text=heading)
        tree.column(field,width=width,anchor="w")
    scroll = ttk.Scrollbar(body,command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y")
    tree.pack(fill="both",expand=True)
    correction=ttk.Frame(frame)
    correction.pack(fill="x",pady=(6,0))
    ttk.Label(correction,text="手动修正").pack(side="left",padx=(0,6))
    manual=tk.Text(correction,height=2,width=40,wrap="word",undo=True)
    manual.pack(side="left",fill="x",expand=True)
    save=ttk.Button(correction,text="写入此格",state="disabled",command=lambda:edit(True,True))
    save.pack(side="left",padx=(6,0))
    bottom = ttk.Frame(frame)
    bottom.pack(fill="x",pady=(10,0))
    results = {}
    events = queue.Queue()
    stop = threading.Event()
    running = False

    def close():
        stop.set()
        dlg.destroy()

    def choose(*_):
        selected = tree.selection()
        manual.delete("1.0","end")
        for control in (save,accept,locate):
            control.state(["disabled"])
        if not selected:
            return
        name = selected[0]
        manual.insert("1.0",original[name])
        manual.edit_reset()
        if not running:
            save.state(["!disabled"])
        for n, group in enumerate(pages):
            if name in group:
                redraw(n-index)
                break
        state = assess(original[name], results[name])
        accept.state(["!disabled"] if not running and state=="文字差异" else ["disabled"])
        locate.state(["!disabled"] if not running else ["disabled"])
        if not running:
            msg.set(f"{name} · {state}    "+("请核对图片后手动修正。数字不会自动写入。" if state!="文字差异" else "采用后仍会标黄，确认前请核对原图。"))

    def edit(adopt,typed=False):
        if running or not tree.selection():
            return
        name = tree.selection()[0]
        if adopt and not typed and assess(original[name], results[name])!="文字差异":
            return
        value=manual.get("1.0","end-1c") if typed else results[name]
        if typed and value==original[name]:
            msg.set("手动修正框仍是原值，未写入。")
            return
        review.select(name)
        if review.active!=name or review.editor.get("1.0","end-1c")!=original[name]:
            msg.set("原值已改变，请重新复核。")
            return
        if adopt:
            review.editor.delete("1.0","end")
            review.editor.insert("1.0", value)
            if not review.commit():
                review.editor.delete("1.0","end")
                review.editor.insert("1.0",original[name])
                msg.set("无法写入，请检查内容长度或控制字符。")
                return
            original[name]=value
            tree.delete(name)
            msg.set(f"{name} 已采用，仍需确认。")
        else:
            close()

    def poll():
        nonlocal running
        if not dlg.winfo_exists():
            return
        try:
            while True:
                kind, value = events.get_nowait()
                if kind=="done":
                    running=False
                    for control in (local, remote, model, only,route_button):
                        control.state(["!disabled"])
                    cancel.state(["disabled"])
                    choose()
                    msg.set(f"{value}   已复核 {len(results)} 格，差异或未读清 {len(tree.get_children())} 格。")
                    return
                results.update(value)
                for name, text in value.items():
                    state = assess(original[name],text)
                    if state!="一致":
                        tree.insert("", "end",iid=name,values=(name,state,original[name],text or ""))
                msg.set(f"已核对 {len(results)} / {len(current)} 格")
        except queue.Empty:
            dlg.after(80,poll)

    def start(ai):
        nonlocal running, pages
        if running or not current:
            return
        name=model.get().strip()
        key=None
        if ai:
            try:
                pages=[keys for keys,_ in sheets(image,{k:boxes[k] for k in current})]
                redraw()
                summary=""
                if page:
                    kind="标黄格" if marked.get() else "全部可定位格"
                    summary=f"仅 {page} · {kind}，不发送整份文档。\n"
                key=confirm(dlg,name,len(current),len(pages),summary,on_device.get())
            except harness.Failure as exc:
                msg.set(str(exc))
                return
            if not key:
                msg.set("已取消，未发送图片。")
                return
            review.vision_model=name
            review.vision_local=key is cell_review.LOCAL
        running=True
        stop.clear()
        results.clear()
        tree.delete(*tree.get_children())
        for control in (local,remote,model,only,accept,locate,save,route_button):
            control.state(["disabled"])
        cancel.state(["!disabled"])
        msg.set("正在复核…")
        def work():
            count=0
            note="本机复读完成"
            try:
                if ai:
                    for keys in pages.copy():
                        if stop.is_set():break
                        ids, data=next(sheets(image,{k:boxes[k] for k in keys}))
                        if ids!=keys:
                            raise harness.Failure("复核范围已变化，已停止。")
                        values,hit=external(keys,data,name,key,stop,agreed=True)
                        count+=int(hit)
                        events.put(("rows",values))
                    note=f"AI 复核完成，缓存命中 {count} 组"
                else:
                    for k in current:
                        if stop.is_set():break
                        try:
                            value=cell_review.local(image.crop(boxes[k]))[0]
                        except harness.Failure:
                            value=None
                        events.put(("rows",{k:value}))
            except harness.Failure as exc:
                note=str(exc)
            except Exception:
                note="复核中断，请检查识别组件或模型设置。"
            events.put(("done","已停止" if stop.is_set() else note))
        threading.Thread(target=work,daemon=True).start()
        poll()
    local=ttk.Button(controls,text="本机复读",command=lambda:start(False),style="Go.TButton")
    local.pack(side="left")
    ttk.Label(controls,text="视觉模型 ID").pack(side="left",padx=(16,4))
    model.pack(side="left")
    on_device,route_button=cell_review.route(controls,review)
    remote=ttk.Button(controls,text="AI 复核…",command=lambda:start(True))
    remote.pack(side="left",padx=6)
    cancel=ttk.Button(controls,text="停止",command=stop.set,state="disabled")
    cancel.pack(side="right")
    accept=ttk.Button(bottom,text="采用此格文字",command=lambda:edit(True),state="disabled")
    locate=ttk.Button(bottom,text="回原表核对",command=lambda:edit(False),state="disabled")
    accept.pack(side="left")
    locate.pack(side="left",padx=8)
    ttk.Button(bottom,text="关闭",command=close).pack(side="right")
    tree.bind("<<TreeviewSelect>>",choose)
    tree.bind("<Double-Button-1>",lambda _:edit(False))
    dlg.protocol("WM_DELETE_WINDOW",close)
    dlg.bind("<Escape>",lambda _:close())
    scope()
    dlg.grab_set()
    return dlg
