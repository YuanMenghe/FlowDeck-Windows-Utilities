"""Second reading of a single user-selected cell. No automatic spreadsheet edits."""
import base64
import hashlib
import io
import os
import queue
import re
import threading
import tkinter as tk
from ui_theme import tone
from tkinter import ttk,messagebox,simpledialog
import harness

_pipe=threading.Lock()
LOCAL=object()


def cache_exchange(stop, *frame):
    """Cancel while queued, but always finish an in-flight pipe frame."""
    from translate_ui import _exchange
    while not stop.is_set():
        if not _pipe.acquire(timeout=.05):
            continue
        try:
            if stop.is_set():
                break
            result=_exchange(*frame)
            if not stop.is_set():
                return result
        finally:
            _pipe.release()
        break
    raise harness.Failure("已取消")


def provider(key):
    return "loopback" if key is LOCAL else "opencode-console"


def vision_call(model,raw,key,stop,**task):
    payload=base64.b64encode(raw)
    if key is LOCAL:
        return harness.local_call(model,payload,90,stop,**task)
    return harness.console_call(model,payload,key,90,stop,**task)


def route(row,review=None):
    enabled=tk.BooleanVar(row,getattr(review,"vision_local",False))
    button=ttk.Checkbutton(row,text="本机服务（端口:模型名）",variable=enabled)
    button.pack(side="left",padx=4)
    return enabled,button


def consent(parent,title,scope,model,on_device):
    if on_device:
        port,name=harness.local_model(model)
        destination=f"本机模型 {name}\nhttp://127.0.0.1:{port}{harness.OPENAI_PATH}\n仅连接此地址，请确认该服务可信且不会转发图片。"
    else:
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}",model)
                or re.match(r"\d+:",model) or model.lower().startswith("sk-")):
            raise harness.Failure("请填写视觉模型 ID。本机端口请勾选「本机服务」。")
        destination=f"云端模型 {model}\nhttps://{harness.CONSOLE_HOST}{harness.CONSOLE_PATH}，可能计费。"
    if not messagebox.askyesno(title,f"{scope}\n{destination}\n\n图片可能含私人信息。缓存命中时不发送。已发图片无法撤回，确认有权发送并继续吗？",
                              parent=parent,default="no"):
        return None
    if on_device:return LOCAL
    return os.environ.get("OPENCODE_API_KEY") or simpledialog.askstring("OpenCode Console",
        "仅本次使用的 API Key，不保存。",show="*",parent=parent) or None


def validate(answer):
    if type(answer) is not dict or set(answer)!={"text","clear"} or answer["clear"] is not True:
        raise harness.Failure("无法确认这一格，请对照原图手动核对。")
    text=answer["text"]
    if (type(text) is not str or not text.strip() or len(text)>1024 or
            any(not c.isprintable() and c!="\n" for c in text)):
        raise harness.Failure("没有可用的单元格文字，已保留原值。")
    return text


def external(image,model,key,stop,*,agreed=False):
    if not agreed or stop.is_set():
        raise harness.Failure("已取消")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}",model):
        raise harness.Failure("请填写视觉模型 ID。")
    clean=image.convert("RGB")
    clean.info.clear()
    buf=io.BytesIO()
    clean.save(buf,format="PNG")
    raw=buf.getvalue()
    if len(raw)>360*1024:
        raise harness.Failure("单格图片超过 360 KiB，未发送。请使用本机复核。")
    request={"provider":provider(key),"model":model,"task":"cell-v1",
             "digest":hashlib.sha256(raw).hexdigest()}
    result=cache_exchange(stop,b"GET",request)
    if result is not None:
        return validate(result),"内存缓存"
    answer=vision_call(model,raw,key,stop,cell=True)
    if stop.is_set():
        raise harness.Failure("已取消")
    text=validate(answer)
    cache_exchange(stop,b"PUT",request,answer)
    return text,"视觉模型"


def local(image):
    from PIL import ImageOps
    import scan_local,scan_table
    margin=min(5,min(image.size)//5)
    area=ImageOps.expand(ImageOps.autocontrast(ImageOps.crop(image.convert("L"),margin)),12,fill=255)
    if area.height<90:
        area=area.resize((area.width*2,area.height*2))
    words=scan_local._ocr(area)
    if not words:
        raise harness.Failure("本机未读到文字，请手动核对。")
    return validate({"text":scan_table._text(words),"clear":True}),"本机复读"


def confirm_send(parent,cell,model,on_device=False):
    return consent(parent,"确认发送当前单元格",f"{cell} · 仅发送当前预览的单格图片。",model,on_device)


def present(review):
    if review.ui.busy or review.crop is None:return
    from PIL import ImageTk
    cell=review.active
    original=review.editor.get("1.0","end-1c")
    crop=review.crop.copy()
    dlg=tk.Toplevel(review.ui.root)
    page=getattr(review,"source",{}).get("page_label","")
    location=f"{page} · {cell}" if page else cell
    dlg.title(f"核对 {location}")
    dlg.transient(review.ui.root)
    frame=ttk.Frame(dlg,padding=16)
    frame.pack(fill="both",expand=True)
    preview=crop.copy()
    preview.thumbnail((490,175))
    dlg.photo=ImageTk.PhotoImage(preview,master=dlg)
    ttk.Label(frame,image=dlg.photo).pack(pady=(0,8))
    row=ttk.Frame(frame)
    row.pack(fill="x")
    ttk.Label(row,text="视觉模型 ID").pack(side="left")
    model=ttk.Entry(row,width=24)
    model.insert(0,getattr(review,"vision_model",""))
    model.pack(side="left",padx=6)
    on_device,route_button=route(row,review)
    ttk.Label(frame,text="本机复读无需模型。AI 复核可用本机服务或 OpenCode Console。").pack(anchor="w",pady=6)
    def field(label,value):
        ttk.Label(frame,text=label).pack(anchor="w")
        entry=tk.Text(frame,width=54,height=3,wrap="word",relief="solid",borderwidth=1)
        entry.insert("1.0",value)
        entry.configure(state="disabled")
        entry.pack(fill="x",pady=4)
        return entry
    field("当前文字",original)
    suggestion=field("复核建议","")
    msg=tk.StringVar(dlg,"选择复核方式。建议不会自动写入表格。")
    ttk.Label(frame,textvariable=msg,wraplength=480,foreground=tone("#875421")).pack(anchor="w",pady=6)
    buttons=ttk.Frame(frame)
    buttons.pack(fill="x")
    stop=threading.Event()
    results=queue.Queue()
    def close():
        stop.set()
        dlg.destroy()
    def apply():
        if review.active!=cell or review.editor.get("1.0","end-1c")!=original:
            msg.set("原值已改变，请关闭后重新核对。")
            return
        review.editor.delete("1.0","end")
        review.editor.insert("1.0",suggestion.get("1.0","end-1c"))
        review.commit()
        close()
    def poll():
        if stop.is_set():return
        try:value,source=results.get_nowait()
        except queue.Empty:
            dlg.after(80,poll)
            return
        for b in (device,cloud,model,route_button):b.state(["!disabled"])
        if value is None:
            msg.set(source)
            return
        suggestion.configure(state="normal")
        suggestion.insert("1.0",value)
        suggestion.configure(state="disabled")
        if value==original:
            msg.set(source+"与当前值一致，仍请核对原图。")
        else:
            numbers=any(c.isnumeric() for c in value+original)
            msg.set(source+("存在含数字的差异，请逐位核对。仅可手动修改。" if numbers else "与原值不同，采用后仍会标黄。"))
            if not numbers:accept.state(["!disabled"])
    def start(remote):
        name=model.get().strip()
        key=None
        if remote:
            try:key=confirm_send(dlg,location,name,on_device.get())
            except harness.Failure as exc:
                msg.set(str(exc))
                return
            if not key:
                msg.set("已取消，未发送图片。")
                return
            review.vision_model=name
            review.vision_local=key is LOCAL
        for b in (accept,device,cloud,model,route_button):b.state(["disabled"])
        suggestion.configure(state="normal")
        suggestion.delete("1.0","end")
        suggestion.configure(state="disabled")
        msg.set("正在核对…")
        def work():
            try:results.put(external(crop,name,key,stop,agreed=True) if remote else local(crop))
            except harness.Failure as exc:results.put((None,str(exc)))
            except Exception:results.put((None,"复核失败，请检查识别组件或模型设置。"))
        threading.Thread(target=work,daemon=True).start()
        poll()
    device=ttk.Button(buttons,text="本机复读",command=lambda:start(False))
    cloud=ttk.Button(buttons,text="AI 复核…",command=lambda:start(True))
    accept=ttk.Button(buttons,text="采用建议",command=apply,style="Go.TButton")
    accept.state(["disabled"])
    for b in (device,cloud,accept,ttk.Button(buttons,text="关闭",command=close)):
        b.pack(side="left",padx=3)
    dlg.protocol("WM_DELETE_WINDOW",close)
    dlg.bind("<Escape>",lambda _:close())
    dlg.grab_set()
    return dlg
