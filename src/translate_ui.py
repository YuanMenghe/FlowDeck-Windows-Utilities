"""DOCX translation in the dedicated Rust-owned bidirectional helper process."""
import base64
import binascii
import hashlib
import json
import os
import queue
import re
from pathlib import Path
import sys
import threading
from collections import deque
from types import SimpleNamespace
from ui_theme import tone
from tkinter import ttk, filedialog, messagebox, simpledialog
import doc_translate
import harness
import local_translate
import translation_draft as draft
import siyuan as sy
import result_note

VERSION = "docx-v2-" + hashlib.sha256(harness.SYSTEM.encode()).hexdigest()[:16]


def _check_reviewed_measures(source,value):
    try:
        doc_translate.check_measures(source,value)
    except doc_translate.Error:
        raise harness.Failure("数字、单位、范围或比较符发生变化，请核对原文。") from None


def overlay_line(source,value):
    if not value.strip():return None
    clean=local_translate.restore_literals(source,value.strip())
    if not clean or len(clean)>2048 or any(not c.isprintable() and not c.isspace() for c in clean) or re.search(r"[\r\n\t]",clean):
        raise harness.Failure("请核对数字、单位和符号。留空可保留该行原图。")
    _check_reviewed_measures(source,clean)
    return clean


def overlay_cache(spec,target,source,result=None):
    """Use the resident FIFO. Neither source pixels nor plaintext are in the key."""
    harness.local_model(spec)
    request=dict(task="overlay-line-v1",provider="loopback",model=spec,target=target,
                 prompt=VERSION,digest=hashlib.sha256(source.encode("utf8")).hexdigest())
    if result is None:
        response=_exchange(b"GET",request)
        if response is None:return None
        if set(response)!={"text"} or not isinstance(response["text"],str):
            raise harness.Failure("缓存内容异常，已保留当前译文。")
        result=response["text"]
        storing=False
    else:
        storing=True
    value=overlay_line(source,result)
    if not value:raise harness.Failure("未返回译文，已保留草稿。")
    if storing:_exchange(b"PUT",request,dict(text=value))
    return value


def _translation_opt_in():
    # A custom layout can retain the old action. Fresh profiles stay local.
    import layout_ui
    try:
        path=Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"layout.tsv"
        if not path.is_file() or path.stat().st_size>1024*1024:return False
        groups=layout_ui.parse(path.read_bytes())
        return any(item and item[0]=="AI 文档翻译" for group in groups for item in group)
    except (OSError,KeyError,ValueError):
        return False


def review_overlay(sources,drafts,target,*,shared=False):
    """Only the UI thread exchanges cache frames, before pixel output begins."""
    import tkinter as tk
    win=tk.Tk()
    from ui_theme import install
    install(win)
    advanced=any(drafts) or _translation_opt_in()
    win.title("FlowDeck   ·   截图译文校对" if advanced else "FlowDeck   ·   截图文字校对")
    win.attributes("-topmost",True)
    win.geometry(f"{min(810,win.winfo_screenwidth()-30)}x{min(540,win.winfo_screenheight()-65)}")
    box=ttk.Frame(win,padding=14)
    box.pack(fill="both",expand=True)
    ttk.Label(box,text="选择一行，在下方输入替换文字。留空保留原图，确认后按原位置排版。").pack(anchor="w")
    pane=ttk.Frame(box)
    tree=ttk.Treeview(pane,columns=("src","dst"),show="headings",selectmode="browse")
    for col,label in (("src","识别原文"),("dst","待应用译文" if advanced else "替换文字")):
        tree.heading(col,text=label)
        tree.column(col,width=320,minwidth=90)
    scroll=ttk.Scrollbar(pane,command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y")
    tree.pack(fill="both",expand=True)
    values=[s or "" for s in drafts]
    for i,(src,dst) in enumerate(zip(sources,values)):
        tree.insert("","end",iid=str(i),values=(src,dst))
    status=tk.StringVar(win,"仅在本机识字。可直接编辑，或确认后将列表中的原文交给 Antigravity。")
    current=tk.StringVar(win,values[0])
    if not advanced:status.set("仅在本机识别和编辑，不会发送截图或文字。")
    selected=0
    stop=threading.Event()
    output=[]
    events=queue.Queue()
    def close():
        stop.set()
        win.destroy()
    def choose(event=None):
        nonlocal selected
        if tree.selection():
            selected=int(tree.selection()[0])
            current.set(values[selected])
            editor.icursor("end")
    def changed(*_):
        values[selected]=current.get()
        tree.set(str(selected),"dst",current.get())
    def apply():
        if not any(v.strip() for v in values):
            status.set("请先填写替换文字，取消将保留原图。")
            return
        for i,(src,dst) in enumerate(zip(sources,values)):
            try:values[i]=overlay_line(src,dst) or ""
            except harness.Failure as exc:
                tree.selection_set(str(i))
                tree.see(str(i))
                status.set(f"第 {i+1} 行 · {exc}")
                return
        output.extend(v or None for v in values)
        close()
    def poll():
        try:idx,original,token,value,error=events.get_nowait()
        except queue.Empty:
            win.after(80,poll)
            return
        retry.state(["!disabled"])
        if not background.instate(["disabled"]):send.state(["!disabled"])
        if error:
            status.set(error)
            return
        if values[idx]!=original:
            status.set("等待时已编辑，已保留手动修改。")
            return
        if shared:
            try:overlay_cache(*token,result=value)
            except harness.Failure as exc:
                status.set(str(exc))
                return
        values[idx]=value
        tree.set(str(idx),"dst",value)
        if idx==selected:current.set(value)
        status.set(f"已更新第 {idx+1} 行，请核对后再应用。")
    def request():
        idx=selected
        src=sources[idx]
        original=values[idx]
        spec=model.get().strip()
        try:port,name=harness.local_model(spec)
        except harness.Failure as exc:
            status.set(str(exc))
            return
        token=(spec,target,src)
        try:cached=overlay_cache(*token) if shared else None
        except harness.Failure as exc:
            status.set(str(exc))
            return
        if cached is not None:
            current.set(cached)
            status.set("已复用内存缓存中的译文，未发送请求。")
            return
        if not messagebox.askyesno("确认本机再译",
                f"仅发送以下原文，不发送图片。请确认服务可信且不会转发。\n"
                f"http://127.0.0.1:{port}{harness.OPENAI_PATH} · {name}\n\n{src}\n\n用返回结果替换本行草稿吗？",
                parent=win,default="no"):return
        retry.state(["disabled"])
        send.state(["disabled"])
        status.set("正在再译，关闭窗口可停止等待。")
        def work():
            try:
                row=harness.translate([dict(id="line",text=src)],target,spec,provider="loopback",cancel=stop)[0]
                value=overlay_line(src,row["text"])
                if not value:raise harness.Failure("未返回译文，已保留草稿。")
                events.put((idx,original,token,value,None))
            except Exception as exc:
                events.put((idx,original,token,None,str(exc) if isinstance(exc,harness.Failure) else "再译失败，已保留草稿。"))
        threading.Thread(target=work,daemon=True).start()
        poll()
    def background_send(ag,exe,direction):
        if not messagebox.askyesno("Antigravity 后台翻译",
                f"{direction}，将列表中的 {len(sources)} 行原文发给当前账号，不含图片。"
                "\n请确认外发权限。可能消耗额度，CLI 可能保留记录。关闭窗口无法撤回已发内容。"
                "\n只回填空白行。失败后不会自动再次提交。",parent=win,default="no"):return
        before=list(values)
        done=queue.SimpleQueue()
        for button in (send,retry,background):button.state(["disabled"])
        status.set("Antigravity 正在后台翻译，可继续编辑。")
        def work():
            try:
                labels=ag.background_ocr(exe,sources,target,stop)
                done.put(([overlay_line(src,label) for src,label in zip(sources,labels)],None))
            except Exception as exc:
                done.put((None,str(exc) if isinstance(exc,harness.Failure) else "后台调用失败，请核对 CLI 或改用交互模式。"))
        def finish():
            try:labels,error=done.get_nowait()
            except queue.Empty:
                win.after(100,finish)
                return
            for button in (send,retry,background):button.state(["!disabled"])
            if error:
                status.set(error+" 已保留草稿，未重试。")
                return
            count=0
            for i,label in enumerate(labels):
                if not label or before[i] or values[i]:continue
                values[i]=label
                tree.set(str(i),"dst",label)
                if i==selected:current.set(label)
                count+=1
            status.set(f"已填入 {count} 行，保留其余内容。请核对后再应用。")
        threading.Thread(target=work,daemon=False).start()
        win.after(100,finish)
    def translate_all():
        import document_handoff as ag
        exe=ag._exe()
        if not exe:
            status.set("未找到 Antigravity CLI。可手动填写译文或使用本机服务。")
            return
        direction=ag.DIRECTIONS[0 if target=="zh" else 1]
        if quiet.get():
            background_send(ag,exe,direction)
            return
        if not messagebox.askyesno("交给 Antigravity？",
                f"{direction}，共 {len(sources)} 行。只提交列表中的原文，不含截图。请核对账号及外发权限。"
                "\n\n全部回填成功后会清理本次原文和译文 JSON。中途关闭或校验失败时文件可能保留在本机翻译目录。"
                "关闭窗口不会停止已提交的任务或清除 CLI 自身记录。可能消耗额度。",
                parent=win,default="no"):return
        try:
            folder=ag.handoff("source.json",direction,exe,Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"Translations",ocr=sources)
        except (OSError,ValueError):
            status.set("启动失败，请检查 Antigravity CLI。")
            return
        before=list(values)
        send.state(["disabled"])
        background.state(["disabled"])
        retry.state(["disabled"])
        status.set("等待 Antigravity 写入译文，期间可以手动编辑。")
        def collect(remaining):
            if stop.is_set():return
            try:
                labels,received=ag.read_labels(folder,len(sources),snapshot=True)
            except (OSError,ValueError,RecursionError):
                if remaining:
                    win.after(800,collect,remaining-1)
                    return
                status.set("未收到完整的译文，请检查 Antigravity 窗口。可点「重新读取」继续等待。")
                send.configure(text="重新读取",command=lambda:wait_again())
                send.state(["!disabled"])
                return
            skipped=0
            for i,label in enumerate(labels):
                if values[i]!=before[i] or values[i].strip():
                    skipped+=1
                    continue
                try:value=overlay_line(sources[i],label)
                except harness.Failure:
                    skipped+=1
                    continue
                values[i]=value
                tree.set(str(i),"dst",value)
                if i==selected:current.set(value)
            cleaned=not skipped and ag.clear_ocr_exchange(folder,sources,received)
            retry.state(["!disabled"])
            detail="已清理本次交接文件。" if cleaned else "交接文件可能仍在 %LOCALAPPDATA%\\FlowDeck\\Translations。"
            status.set(f"填入 {len(labels)-skipped} 行，保留 {skipped} 行已有内容或未通过数字校验的原文。请复核再应用。"+detail)
        def wait_again():
            send.state(["disabled"])
            status.set("正在重新读取本次任务，不会再次提交。")
            collect(300)
        win.after(800,collect,300)
    footer=ttk.Frame(box)
    footer.pack(side="bottom",fill="x")
    ttk.Button(footer,text="应用译文" if advanced else "应用修改",command=apply).pack(side="right")
    ttk.Button(footer,text="取消",command=close).pack(side="right",padx=6)
    if advanced:
        ttk.Label(footer,text="本机端口:模型名").pack(side="left")
        model=ttk.Entry(footer,width=22)
        model.pack(side="left",padx=6)
        retry=ttk.Button(footer,text="本机再译此行",command=request)
        retry.pack(side="left")
    ttk.Label(box,textvariable=status,wraplength=680).pack(side="bottom",anchor="w",pady=6)
    row=ttk.Frame(box)
    row.pack(side="bottom",fill="x")
    send=ttk.Button(row,text="交给 Antigravity",command=translate_all)
    quiet=tk.BooleanVar(win,False)
    background=ttk.Checkbutton(row,text="后台试用",variable=quiet)
    if advanced and not any(drafts):
        import document_handoff as ag
        send.pack(side="left",padx=(0,6))
        background.pack(side="left")
        ag.account_button(row,status.set)
    ttk.Button(row,text="还原此行" if any(drafts) else "清空此行",command=lambda:current.set(drafts[selected] or "")).pack(side="right")
    editor=ttk.Entry(row,textvariable=current)
    editor.pack(fill="x",expand=True)
    pane.pack(fill="both",expand=True,pady=10)
    current.trace_add("write",changed)
    tree.bind("<<TreeviewSelect>>",choose)
    tree.selection_set("0")
    win.protocol("WM_DELETE_WINDOW",close)
    win.bind("<Escape>",lambda _:close())
    win.mainloop()
    return output or None


def _encode(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return base64.b64encode(raw.encode("utf-8"))


def _text_key(blocks, **settings):
    # Digest before queuing: neither the deferred PUTs nor the Rust pipe
    # need a second copy of the ordered source blocks.
    raw=json.dumps(blocks,ensure_ascii=False,separators=(",",":"),sort_keys=True)
    return dict(settings,blocks_sha256=hashlib.sha256(raw.encode("utf8")).hexdigest())


def _exchange(operation, request, response=None):
    """Translation and table review share the Rust cache. Never log these lines."""
    info = b"" if response is None else _encode(response)
    frame = operation + b"\n" + _encode(request) + b"\n" + info + b"\n"
    try:
        sys.stdout.buffer.write(frame)
        sys.stdout.buffer.flush()
        line = sys.stdin.buffer.readline(128 * 1024)
        if not line.endswith(b"\n"):
            raise ValueError()
        raw = line.rstrip(b"\r\n")
        if not raw:
            return None
        if operation != b"GET":
            raise ValueError()
        value = json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
        if type(value) is not dict:
            raise ValueError()
        return value
    except (ValueError, binascii.Error, OSError, RecursionError, AttributeError):
        raise harness.Failure("缓存连接异常，已停止处理。请从 FlowDeck 重新打开工具。") from None


def _validated(blocks, response, term_layout=None):
    result = harness.validate(blocks, response)
    # Validate format markers and per-run numbers before accepting or storing a result.
    for before, after in zip(blocks, result):
        text = before["text"]
        runs = [SimpleNamespace(text=part) for part in doc_translate.MARK.split(text)]
        try:
            doc_translate._replace(runs, text, after["text"],*(term_layout or {}).get(before["id"],()))
        except doc_translate.Error as exc:
            raise harness.Failure(str(exc)) from None
    return result


def _preview_window(root, route, number, blocks):
    import tkinter as tk
    from tkinter.scrolledtext import ScrolledText
    win = tk.Toplevel(root)
    win.title("核对即将发送的文字")
    win.transient(root)
    win.geometry(f"{min(730, root.winfo_screenwidth()-48)}x{min(580, root.winfo_screenheight()-96)}")
    accepted = False
    def approve():
        nonlocal accepted
        accepted = True
        win.destroy()
    try:
        ttk.Label(win,text=route,wraplength=540).pack(anchor="w",padx=18,pady=(14,4))
        ttk.Label(win,text=f"第 {number} 批外发内容  ·  {len(blocks)} 段  ·  已发送的批次无法撤回").pack(anchor="w",padx=18)
        bar=ttk.Frame(win)
        bar.pack(side="bottom",fill="x",padx=18,pady=12)
        ttk.Button(bar,text="取消发送",command=win.destroy).pack(side="left")
        ttk.Button(bar,text="仅发送这批",command=approve).pack(side="right")
        view=ScrolledText(win,wrap="word",font=("Microsoft YaHei UI",10),padx=12,pady=10)
        view.pack(fill="both",expand=True,padx=18,pady=(10,0))
        for block in blocks:
            view.insert("end",block["id"]+"\n","id")
            view.insert("end",block["text"]+"\n\n")
        view.tag_configure("id",foreground=tone("#336e93"))
        view.configure(state="disabled")
        win.bind("<Escape>",lambda _:win.destroy())
        win.grab_set()
        win.wait_window()
    finally:
        if win.winfo_exists():
            win.destroy()
    return accepted


def _reviewer(ui, route, stop):
    """Only the Tk thread creates windows. Hold at most one in-flight batch."""
    pending=queue.Queue(maxsize=1)
    timer=None
    def shutdown(event):
        if event.widget is ui.root:
            stop.set()
            if timer is not None:ui.root.after_cancel(timer)
    binding=ui.root.bind("<Destroy>",shutdown,add="+")
    def poll():
        nonlocal timer
        timer=None
        if not ui.busy or stop.is_set():
            ui.root.unbind("<Destroy>",binding)
            return
        try:
            number,blocks,reply=pending.get_nowait()
        except queue.Empty:
            pass
        else:
            allowed=False
            try:
                allowed=_preview_window(ui.root,route,number,blocks)
            finally:
                reply.put(allowed)
        if not stop.is_set():
            timer=ui.root.after(80,poll)
        elif ui.root.winfo_exists():
            ui.root.unbind("<Destroy>",binding)
    timer=ui.root.after(80,poll)
    def review(number,blocks):
        reply=queue.Queue(maxsize=1)
        pending.put((number,blocks,reply))
        while not stop.is_set():
            try:
                return reply.get(timeout=.1)
            except queue.Empty:
                pass
        return False
    return review


def _edit_text(text,kind,host,model,key,stop,review):
    if kind not in harness.EDIT_PROMPTS or host not in (harness.CONSOLE_HOST,harness.OPENAI_HOST):
        raise harness.Failure("请选择服务和编辑方式。")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}",model):
        raise harness.Failure("请填写有效的模型 ID。")
    blocks=[dict(id="selection",text=text)]
    harness._check(blocks)
    payload=json.dumps({"blocks":blocks},ensure_ascii=False).encode()
    if len(payload)>harness.LIMIT:raise harness.Failure("文字过长，请分段处理。")
    version="edit-v2-"+hashlib.sha256((harness.EDIT_PROMPTS[kind]+harness.EDIT_RULES).encode()).hexdigest()
    req=_text_key(blocks,provider=host,model=model,operation=kind,version=version)
    response=_exchange(b"GET",req)
    hit=response is not None
    if not hit:
        if stop.is_set() or review(1,blocks) is not True or stop.is_set():
            raise harness.Failure("已取消，未发送文字。")
        response=harness.console_call(model,payload,key,90,stop,openai=host==harness.OPENAI_HOST,edit=kind)
    if stop.is_set():raise harness.Failure("已停止等待，已发出的请求无法撤回。")
    value=harness.validate(blocks,response)[0]["text"]
    if (len(value.encode("utf-16-le"))>131070 or re.search(r"[\x00-\x08\x0b-\x1f]",value)
            or text.count("\n")!=value.count("\n")
            or any(rule.findall(text)!=rule.findall(value) for rule in (harness.NUM,harness.SLOT))):
        raise harness.Failure("数字、标记、换行顺序或文字长度异常，已保留草稿。")
    _check_reviewed_measures(text,value)
    if not hit:_exchange(b"PUT",req,response)
    return value,hit


def edit_draft(ui,current,replace):
    import tkinter as tk
    before=current()
    if not before.strip():
        ui.msg.set("请先填写预览文字。")
        return
    win=tk.Toplevel(ui.root)
    win.title("AI 校对与改写")
    win.transient(ui.root)
    box=ttk.Frame(win,padding=18)
    box.pack()
    def field(label,values=None,secret=False):
        ttk.Label(box,text=label).pack(anchor="w")
        if values:
            control=ttk.Combobox(box,values=values,state="readonly",width=42)
            control.current(0)
        else:control=ttk.Entry(box,width=44,show="•" if secret else "")
        control.pack(fill="x",pady=(4,10))
        return control
    kind=field("处理当前草稿",list(harness.EDIT_PROMPTS))
    host=field("服务地址",[harness.CONSOLE_HOST,harness.OPENAI_HOST])
    model=field("模型 ID")
    key=field("API Key（仅本次使用，留空读取对应环境变量）",secret=True)
    host.bind("<<ComboboxSelected>>",lambda _:(key.delete(0,"end"),model.delete(0,"end")))
    ttk.Label(box,text="缓存命中不外发。未命中时先预览，发送可能计费。").pack()
    options=[]
    def accept():
        options.extend([kind.get(),host.get(),model.get().strip(),key.get().strip()])
        win.destroy()
    bar=ttk.Frame(box)
    bar.pack(fill="x",pady=(12,0))
    ttk.Button(bar,text="取消",command=win.destroy).pack(side="left")
    ttk.Button(bar,text="下一步",command=accept).pack(side="right")
    win.bind("<Escape>",lambda _:win.destroy())
    win.grab_set()
    win.wait_window()
    if not options:return
    action,endpoint,name,secret=options
    stop=threading.Event()
    review=_reviewer(ui,f"{action} · {endpoint} · {name} · 可能计费",stop)
    def task():
        try:return _edit_text(before,action,endpoint,name,secret,stop,review)
        except harness.Failure as exc:raise sy.Error(str(exc)) from None
    def done(result):
        value,hit=result
        if current()!=before or stop.is_set():
            ui.msg.set("已保留当前草稿。")
            return
        replace(value)
        ui.msg.set(("已使用缓存，未外发。" if hit else "已返回建议。")+"请核对事实和措辞。")
    ui.edit_stop=stop
    ui.run(task,done)
    ui.msg.set("正在处理，按 Esc 停止等待。已发出的请求无法撤回。")


def _terms(value):
    if len(value)>65536:
        raise sy.Error("词表过长，请精简至 50 条以内。")
    rules={}
    lines={}
    for number,line in enumerate(value.replace("\r\n","\n").replace("\r","\n").split("\n"),1):
        if not line.strip():continue
        if "\t" in line:
            cells=[s.strip() for s in line.split("\t")]
            if len(cells)!=2 or not cells[0] or "=>" in line:
                raise sy.Error(f"第 {number} 行请只粘贴两列，第一列为原词，第二列为译法。")
            entries=[cells[0]+" => "+cells[1] if cells[1] else cells[0]]
        else:
            entries=[s.strip() for s in re.split(r"[,，;；]",line) if s.strip()]
        for item in entries:
            try:
                source,target=next(iter(_glossary((item,)).items()))
            except sy.Error as exc:
                raise sy.Error(f"第 {number} 行 · {exc}") from None
            if source in rules and rules[source]!=target:
                raise sy.Error(f"第 {number} 行与第 {lines[source]} 行的同一原词译法冲突，请保留一种。")
            rules[source]=target
            lines.setdefault(source,number)
            if len(rules)>50:raise sy.Error(f"第 {number} 行超出 50 条上限。")
    return tuple(a if a==b else a+" => "+b for a,b in rules.items())


def _term_text(words):
    lines=[]
    for source,target in _glossary(words).items():
        if re.search(r"[,，;；]",source+target):
            lines.append(source+"\t"+(target if source!=target else ""))
        else:
            lines.append(source if source==target else source+" => "+target)
    return "\n".join(lines)


def _load_terms(path):
    if path.suffix.lower() not in (".txt",".tsv"):
        raise sy.Error("请选 TXT 或 TSV 纯文本词表。")
    with path.open("rb") as stream:
        data=stream.read(65537)
    if len(data)>65536:raise sy.Error("词表文件不能超过 64 KiB。")
    encoding="utf-16" if data.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig"
    try: text=data.decode(encoding)
    except UnicodeError:raise sy.Error("无法读取编码，请另存为 UTF-8 文本。") from None
    if "\0" in text:raise sy.Error("请使用纯文本词表。")
    words=_terms(text)
    if not words:raise sy.Error("词表为空，未更改当前内容。")
    return words


def _save_terms(path,words):
    import tempfile
    if not words:raise sy.Error("请先填写术语。")
    if path.suffix.lower()!=".txt":raise sy.Error("请使用 .txt 文件名。")
    data=(_term_text(words)+"\n").encode("utf-8-sig")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        staged=Path(folder)/"terms.txt"
        staged.write_bytes(data)
        if os.path.lexists(path):raise FileExistsError()
        staged.rename(path)  # Windows refuses replacement if the destination appeared.


class TermEditor(simpledialog.Dialog):
    def __init__(self,parent,words):
        self.initial=words
        super().__init__(parent,"术语与保留原文")

    def body(self,master):
        from tkinter.scrolledtext import ScrolledText
        ttk.Label(master,text="每行一条，或从 Excel 粘贴原词和译法两列（不含表头）。").pack(anchor="w")
        ttk.Label(master,text="研究报告 => Study report     ·     单写 FlowDeck 保留原文").pack(anchor="w",pady=(4,10))
        self.editor=ScrolledText(master,width=56,height=11,wrap="word",undo=True,
                                 bg=tone("#f5f8fc"),padx=8,pady=6,relief="flat")
        self.editor.pack(fill="both",expand=True)
        self.editor.insert("1.0",_term_text(self.initial))
        self.editor.edit_reset()
        self.status=ttk.Label(master,text="最多 50 条，区分大小写。切换方向请核对词条。",wraplength=500)
        self.status.pack(anchor="w",pady=(8,3))
        ttk.Label(master,text="仅本窗口有效。另存的 TXT 为明文，术语不能用于隐私脱敏。").pack(anchor="w")
        return self.editor

    def buttonbox(self):
        row=ttk.Frame(self,padding=6)
        row.pack(fill="x")
        for label,fn,side in (("导入并合并…",self.load,"left"),("另存词表…",self.save,"left"),
                              ("应用",self.ok,"right"),("取消",self.cancel,"right")):
            ttk.Button(row,text=label,command=fn).pack(side=side,padx=3)
        self.bind("<Escape>",self.cancel)
        self.bind("<Control-Return>",self.ok)

    def validate(self):
        try:self.words=_terms(self.editor.get("1.0","end-1c"))
        except sy.Error as exc:
            self.status.configure(text=str(exc))
            return False
        return True

    def apply(self):
        self.result=self.words

    def load(self):
        name=filedialog.askopenfilename(parent=self,filetypes=[("文本词表","*.txt *.tsv")])
        if not name:return
        try:
            incoming=_load_terms(Path(name))
            previous=self.editor.get("1.0","end-1c")
            merged=_terms(previous+"\n"+_term_text(incoming))
        except (OSError,sy.Error) as exc:
            self.status.configure(text=str(exc) if isinstance(exc,sy.Error) else "读取失败，请检查文件权限。")
            return
        self.editor.replace("1.0","end-1c",_term_text(merged))
        self.status.configure(text=f"合并后共 {len(merged)} 条，点击应用后生效。")

    def save(self):
        if not self.validate():return
        if not self.words:
            self.status.configure(text="请先填写术语。")
            return
        name=filedialog.asksaveasfilename(parent=self,filetypes=[("文本词表","*.txt")],
            defaultextension=".txt",confirmoverwrite=False,initialfile="翻译术语.txt")
        if not name:return
        try:_save_terms(Path(name),self.words)
        except FileExistsError:self.status.configure(text="文件已存在，请换一个新名称。")
        except sy.Error as exc:self.status.configure(text=str(exc))
        except OSError:self.status.configure(text="保存失败，请检查目标目录及磁盘空间。")
        else:self.status.configure(text=f"已另存 {len(self.words)} 条。点击应用后用于当前翻译。")


def _glossary(words):
    rules={}
    for item in words:
        parts=[s.strip() for s in item.split("=>")]
        if len(words)>50 or len(parts)>2 or any(not s or len(s)>80 or re.search(r"[\x00-\x1f\[\]{}<>]",s) for s in parts):
            raise sy.Error("最多 50 条，原词和译词各限 1 至 80 字，不能包含 [] {} <> 或控制字符。用 => 指定译法。")
        source,target=parts[0],parts[-1]
        if source in rules:raise sy.Error("同一原词只能设置一次，请删除重复条目。")
        if source!=target:
            try:_validated([dict(id="term",text=source)],{"blocks":[dict(id="term",text=target)]})
            except harness.Failure:
                raise sy.Error("指定译法不能改变数字、单位标记或占位符，请核对词条。") from None
        rules[source]=target
    return rules


def _restore_term(word,rules):
    plain=doc_translate.MARK.sub("",word)
    target=rules[plain]
    if plain==target:return word
    # Keep Office run boundaries, distributing the replacement by source length.
    pieces=[]
    offset=seen=last=0
    boundaries=list(doc_translate.MARK.finditer(word))
    for index,boundary in enumerate(boundaries):
        seen+=boundary.start()-offset
        end=round(seen*len(target)/len(plain))
        # Keep first/last styling where possible. An abbreviation may have
        # fewer characters than the long form has distinct Office runs.
        if len(target)>len(boundaries):
            end=max(last+1,min(end,len(target)-len(boundaries)+index))
        elif len(target)>1:
            end=max(1,min(end,len(target)-1))
        else:
            end=1
        pieces.extend((target[last:end],boundary[0]))
        last,offset=end,boundary.end()
    return "".join(pieces)+target[last:]


def _term_pattern(words):
    def literal(s):
        left=r"(?<![A-Za-z0-9_])" if s[0].isascii() and s[0].isalnum() else ""
        right=r"(?![A-Za-z0-9_])" if s[-1].isascii() and s[-1].isalnum() else ""
        return left+re.escape(s)+right
    return re.compile("|".join(map(literal,sorted(words,key=len,reverse=True)))) if words else None


def _mask_terms(blocks,pattern):
    if pattern is None:return blocks,{}
    mapping={}
    prefix="FD_KEEP_"
    while any("[["+prefix in b["text"] for b in blocks):prefix+="_"
    def mark(key):
        if key not in mapping:
            index=len(mapping)
            code=""
            while index or len(code)<2:
                index,letter=divmod(index,26)
                code=chr(65+letter)+code
            mapping[key]="[["+prefix+code+"]]"
        return mapping[key]
    def segment(text):
        # Match the displayed word, then capture its exact run markers as well.
        # Separators just before/after a match remain outside the placeholder.
        if not doc_translate.MARK.search(text):
            return pattern.sub(lambda m:mark(m[0]),text)
        offsets=[]
        start=0
        for boundary in doc_translate.MARK.finditer(text):
            offsets.extend(range(start,boundary.start()))
            start=boundary.end()
        offsets.extend(range(start,len(text)))
        pieces=[]
        start=0
        for match in pattern.finditer(doc_translate.MARK.sub("",text)):
            left,right=offsets[match.start()],offsets[match.end()-1]+1
            pieces.extend((text[start:left],mark(text[left:right])))
            start=right
        return "".join(pieces)+text[start:]
    def mask(text):
        start=0
        parts=[]
        for slot in harness.SLOT.finditer(text):
            if doc_translate.MARK.fullmatch(slot[0]):continue
            parts.extend((segment(text[start:slot.start()]),slot[0]))
            start=slot.end()
        parts.append(segment(text[start:]))
        masked="".join(parts)
        if len(masked)>doc_translate.MAX_CHARS:
            raise harness.Failure("保留词标记使段落过长，请减少词条或拆分段落。")
        return masked
    result=[dict(id=b["id"],text=mask(b["text"])) for b in blocks]
    return result,{marker:word for word,marker in mapping.items()}


def _needs_translation(block):
    text=harness.SLOT.sub(" ",doc_translate.MARK.sub("",block["text"]))
    # A unit is protected only in a measured value, not inside an ordinary word.
    start=0
    for number in harness.NUM.finditer(text):
        if number.start()<start:continue
        if any(c.isalpha() for c in text[start:number.start()]):return True
        unit=doc_translate._AFTER_NUMBER.match(text,number.end())
        start=unit.end() if unit else number.end()
    return any(c.isalpha() for c in text[start:])


def _local_terms(blocks,markers,target,stop):
    # A stand-alone glossary slot is already translated. Feeding its synthetic
    # identifier to the model can introduce unrelated words around it.
    if markers:
        pending=[b for b in blocks if _needs_translation(b)]
        if len(pending)!=len(blocks):
            if stop.is_set():raise harness.Failure("已取消")
            if not pending:return blocks
            translated=iter(_local_terms(pending,markers,target,stop))
            ids={b["id"] for b in pending}
            return [next(translated) if b["id"] in ids else b for b in blocks]
    # Short identifiers let the offline model see the sentence around a name.
    # Keep the slot-based translation as a fallback if it edits an identifier.
    if not markers or len(markers)>899 or any(re.search(r"FD[1-9]\d{2}",b["text"]) for b in blocks):
        return local_translate.translate(blocks,target,stop)
    aliases={key:f"FD{i}" for i,key in enumerate(markers,101)}
    reverse={v:k for k,v in aliases.items()}
    def encode(m):return aliases.get(m[0],m[0])
    encoded=[dict(id=b["id"],text=harness.SLOT.sub(encode,b["text"])) for b in blocks]
    try:
        translated=local_translate.translate(encoded,target,stop)
        restored=[]
        for a,b in zip(encoded,translated):
            ids=r"FD[1-9]\d{2}"
            if re.findall(ids,a["text"])!=re.findall(ids,b["text"]):
                raise harness.Failure("保留词位置变化")
            restored.append(dict(id=b["id"],text=re.sub(ids,lambda m:reverse[m[0]],b["text"])))
        return _validated(blocks,{"blocks":restored})
    except harness.Failure:
        if stop.is_set():raise
        return local_translate.translate(blocks,target,stop)


class _PendingResults:
    """Delay publication until checks spanning multiple blocks and runs pass."""
    def __init__(self):
        self.rows=deque()
        self.size=0

    def add(self,request,response):
        # Match Rust's encoded payload limits. Keep a count-only PUT for
        # oversized results so they still advance the successful-call FIFO.
        size=len(_encode(response))
        if size>64*1024:
            response,size=None,0
        if len(self.rows)==50:
            self.size-=self.rows.popleft()[2]
        self.rows.append([request,response,size])
        self.size+=size
        if self.size>1024*1024:
            for row in self.rows:
                if not row[2]:continue
                self.size-=row[2]
                row[1]=None
                row[2]=0
                if self.size<=1024*1024:break

    def publish(self):
        for request,response,_ in self.rows:
            _exchange(b"PUT",request,response)


def _process(source, destination, provider, model, target, stop, *, agreed=False,bilingual=False,console_key=None,layout=None,review=None,terms=()):
    if provider!="local" and agreed is not True:
        raise sy.Error("尚未确认外发，未开始翻译。")
    hits = 0
    sent = 0
    resolved = 0
    results=_PendingResults()
    rules=_glossary(terms)
    pattern=_term_pattern(rules)
    matched=set()
    extra={}
    if provider=="opencode-go-cli":
        import secrets
        extra["go_session"]="ses_"+secrets.token_hex(16)

    def batch(original):
        nonlocal hits, sent, resolved
        if stop.is_set():
            raise harness.Failure("已取消")
        blocks,markers=_mask_terms(original,pattern)
        batch.term_layout={}
        matched.update(doc_translate.MARK.sub("",word) for word in markers.values())
        version=VERSION
        if markers:
            if provider=="local":version+="-local-slots2"
            restored_terms={k:_restore_term(v,rules) for k,v in markers.items()}
            if restored_terms!=markers:
                for block in blocks:
                    boundaries={separator for key in harness.SLOT.findall(block["text"])
                                if key in markers and markers[key]!=restored_terms[key]
                                for separator in doc_translate.MARK.findall(markers[key])}
                    if boundaries:
                        # Only deterministic substitutions may empty a run.
                        # Compute this before inference, independently of model output.
                        expected=harness.SLOT.sub(lambda m:restored_terms.get(m[0],m[0]),block["text"])
                        empty={i for i,value in enumerate(doc_translate.MARK.split(expected)) if not value}
                        batch.term_layout[block["id"]]=(boundaries,empty)
                version+="-terms-"+hashlib.sha256(_encode([markers,restored_terms])).hexdigest()[:16]
            else:
                version+="-keep-"+hashlib.sha256(_encode(markers)).hexdigest()[:16]
            markers=restored_terms
        # Keep deterministic terms out of external requests and the 50-call FIFO.
        # Restore them by id only after validating the exact subset the model saw.
        pending=[b for b in blocks if _needs_translation(b)] if markers else blocks
        resolved+=len(blocks)-len(pending)
        def restore(checked):
            if not markers:return checked
            if len(pending)!=len(blocks):
                by_id={b["id"]:b for b in checked}
                checked=[by_id.get(b["id"],b) for b in blocks]
            for a,b in zip(blocks,checked):
                if harness.SLOT.findall(a["text"])!=harness.SLOT.findall(b["text"]):
                    raise harness.Failure("保留词或格式标记顺序已变化，未保存。")
            restored=[dict(id=b["id"],text=harness.SLOT.sub(lambda m:markers.get(m[0],m[0]),b["text"]))
                      for b in checked]
            return _validated(original,{"blocks":restored},batch.term_layout)
        if not pending:
            if stop.is_set():raise harness.Failure("已取消")
            return restore([])
        req = _text_key(pending,provider=provider,target=target,model=model,version=version)
        cached = _exchange(b"GET", req)
        if stop.is_set():
            raise harness.Failure("已取消")
        if cached is not None:
            result = _validated(pending, cached)
            hits += 1
            return restore(result)
        if provider=="local":
            answer=_local_terms(pending,markers,target,stop)
        else:
            if review is not None and review(sent+1,pending) is not True:
                raise harness.Failure(f"已取消，当前批次未发送。此前已发送 {sent} 批。")
            if stop.is_set():
                raise harness.Failure("已取消")
            answer = harness.translate(pending, target, model, provider=provider, cancel=stop,console_key=console_key,**extra)
            sent += 1
        if stop.is_set():
            raise harness.Failure("已取消")
        checked = _validated(pending, {"blocks": answer})
        restored=restore(checked)
        results.add(req,{"blocks":checked})
        return restored

    try:
        result = draft.translate(source, destination, batch,stop,bilingual,layout=layout)
    except doc_translate.Error as err:
        raise sy.Error(str(err)) from None
    # The output is already saved. A broken cache connection must never turn
    # a successful save into a failure that invites another paid translation.
    if not stop.is_set():
        try:results.publish()
        except harness.Failure:
            result.setdefault("warnings",[]).append("译文已保存，部分结果未写入内存缓存。")
    result["hits"] = hits
    result["sent"] = sent
    result["resolved"] = resolved
    if terms:
        result["matched_terms"]=len(matched)
        if len(matched)<len(terms):
            result.setdefault("warnings",[]).append(f"术语命中 {len(matched)}/{len(terms)}。请检查大小写、分段和跨格式文字。")
    return result


def _review_list(root,path,warnings):
    import tkinter as tk
    from tkinter.scrolledtext import ScrolledText
    from notes_ui import write_copy
    top=tk.Toplevel(root)
    top.title("译文复核 · "+Path(path).name)
    top.transient(root)
    panel=ttk.Frame(top,padding=16)
    panel.pack(fill="both",expand=True)
    excel=Path(path).suffix.lower()==".xlsx"
    slides=Path(path).suffix.lower()==".pptx"
    def overflow(s):
        if slides:s=s.partition(" · 选择窗格「")[0]
        return "可能溢出" in s or (excel and ("可能超出列宽" in s or "对照文字较长" in s))
    ordered=sorted(warnings,key=lambda s:not overflow(s))
    count=sum(map(overflow,ordered))
    ttk.Label(panel,text=f"共 {len(ordered)} 条提示，可能溢出 {count} 条。请对照译文检查。").pack(anchor="w")
    row=ttk.Frame(panel)
    row.pack(fill="x",pady=8)
    ttk.Label(row,text="输入页码、对象名或关键词" if slides else "搜索页码、单元格或关键词").pack(side="left")
    query=tk.StringVar(top)
    entry=ttk.Entry(row,textvariable=query)
    entry.pack(side="left",fill="x",expand=True,padx=8)
    only=tk.BooleanVar(top)
    ttk.Checkbutton(row,text="仅看可能溢出",variable=only).pack(side="left")
    body=ScrolledText(panel,width=64,height=15,wrap="word",font=("Microsoft YaHei UI",10),
                      padx=10,pady=8,spacing3=6,bg=tone("#f1f5fb"),fg=tone("#203552"),relief="flat")
    body.pack(fill="both",expand=True)
    footer=ttk.Frame(panel)
    footer.pack(fill="x",pady=(10,0))
    status=ttk.Label(footer)
    status.pack(side="left")
    matches=[]
    page=0
    def show(n):
        nonlocal page
        pages=max(1,(len(matches)+49)//50)
        page=max(0,min(n,pages-1))
        body.configure(state="normal")
        body.delete("1.0","end")
        body.insert("1.0","\n".join(matches[page*50:page*50+50]) or "没有匹配的提示")
        body.configure(state="disabled")
        body.yview_moveto(0)
        status.configure(text=f"{len(matches)} 条 · {page+1}/{pages} 页")
        prev.configure(state="normal" if page else "disabled")
        nxt.configure(state="normal" if page+1<pages else "disabled")
        filtered.configure(state="normal" if matches else "disabled")
    def refresh(*_):
        nonlocal matches
        term=query.get().strip().casefold()
        pool=ordered[:count] if only.get() else ordered
        slide=re.fullmatch(r"(?:第\s*)?0*([1-9][0-9]*)\s*页?",term) if slides else None
        if slide:
            matches=[s for s in pool if s.startswith(f"第 {slide[1]} 页")]
        elif excel and re.fullmatch(r"\$?[a-z]{1,3}\$?[1-9]\d*",term):
            address=re.compile(r"(?<![a-z0-9])"+term.replace("$","")+r"(?![a-z0-9])")
            matches=[s for s in pool if address.search(s.casefold())]
        else:
            matches=[s for s in pool if term in s.casefold()]
        show(0)
    def save(selected=False):
        lines=list(matches if selected else ordered)
        if not lines:return
        suffix="-复核筛选.txt" if selected else "-复核.txt"
        dest=filedialog.asksaveasfilename(parent=top,initialfile=Path(path).stem+suffix,
             defaultextension=".txt",filetypes=[("文本","*.txt")],confirmoverwrite=False)
        if not dest:return
        try:write_copy(Path(dest),("\n".join(lines)+"\n").encode("utf8"),".txt")
        except FileExistsError:messagebox.showerror("未保存","文件已存在，请换一个文件名。",parent=top)
        except (OSError,sy.Error):messagebox.showerror("未保存","请选择可写入的新 .txt 文件。",parent=top)
        else:status.configure(text=f"已另存 {len(lines)} 条")
    ttk.Button(footer,text="关闭",command=top.destroy).pack(side="right")
    ttk.Button(footer,text="另存全部…",command=save).pack(side="right",padx=6)
    filtered=ttk.Button(footer,text="另存筛选结果…",command=lambda:save(True))
    filtered.pack(side="right",padx=4)
    nxt=ttk.Button(footer,text="下一页",command=lambda:show(page+1))
    nxt.pack(side="right")
    prev=ttk.Button(footer,text="上一页",command=lambda:show(page-1))
    prev.pack(side="right",padx=6)
    query.trace_add("write",refresh)
    only.trace_add("write",refresh)
    top.bind("<Escape>",lambda _:top.destroy())
    refresh()
    entry.focus_set()
    return top


def present(ui):
    ui.root.title("FlowDeck   ·   AI 文档翻译")
    title = ui.frame.winfo_children()[0]
    if isinstance(title, ttk.Label):
        title.configure(text="FLOWDECK    /    文档工具")
    ui.page("翻译文档")
    ui.label("双语 PPT 在原文下加译文，Excel 新增对照表。PDF、图片可另存 Word 或 PDF。请仅处理可信文档并复核排版。")
    ui.label("源文档")
    source = ui.entry()
    if getattr(ui,"selected",None):source.insert(0,str(ui.selected[0]))
    row = ui.row()

    def choose():
        name = filedialog.askopenfilename(parent=ui.root, title="选择文档",
                                           filetypes=[("可翻译文档"," ".join("*"+s for s in draft.DOCUMENTS))])
        if name:
            source.delete(0, "end")
            source.insert(0, name)
            output_state()
    ui.button(row, "选择文档…", choose)
    lang = ttk.Combobox(row, state="readonly", width=14, values=["译为中文", "译为英文","原文 + 中文","原文 + 英文"])
    lang.current(0)
    lang.pack(side="left", padx=4)
    auth = ttk.Combobox(row, state="readonly", width=21, values=["本机离线模型","Claude 本机登录", "Claude API Key","OpenCode Console","DSH · DeepSeek API","OpenCode Go · CLI","Codex · OpenAI API","本机模型服务"])
    auth.current(0)
    auth.pack(side="left", padx=4)
    output_row=ui.row()
    ttk.Label(output_row,text="PDF 和图片的译文格式").pack(side="left",padx=(0,12))
    output=ttk.Combobox(output_row,state="readonly",width=24,values=["可编辑 Word（DOCX）","PDF（需要本机 Word）"])
    output.current(0)
    output.pack(side="left")
    layout=None
    def set_layout(data):
        nonlocal layout
        layout=data
        template.configure(text="已套用模板…" if data else "排版模板…")
    def edit_layout():
        if ui.busy:return
        import word_layout
        word_layout.edit(ui.root,layout,set_layout)
    template=ttk.Button(output_row,text="排版模板…",command=edit_layout)
    template.pack(side="left",padx=5)
    def output_state(*_):
        ext=Path(source.get().strip().strip('"')).suffix.lower()
        output.configure(state="readonly" if ext in draft.SCANS else "disabled")
        allowed=ext in draft.SCANS and ".docx" in draft.scan_local.available(ext)
        template.configure(state="normal" if allowed else "disabled")
    source.bind("<KeyRelease>",output_state)
    from ui_theme import offer_office
    offer_office(ui, row, output_state)
    source.bind("<FocusOut>",output_state)
    source.bind("<<Paste>>",lambda _:ui.root.after_idle(output_state))
    output_state()
    model_row=ui.row()
    model_label=ttk.Label(model_row,text="模型 ID（离线留空，请勿输入密钥）")
    model_label.pack(side="left")
    model = ui.entry()
    destination=ttk.Label(ui.main,wraplength=510,foreground=tone("#875421"))
    destination.pack(anchor="w",pady=(6,0))
    previous=[0]
    models={0:"",1:"sonnet",2:"sonnet",3:"",4:"",5:"",6:"",7:""}
    from tkinter import BooleanVar
    inspect=BooleanVar(ui.root,value=False)
    preview=ttk.Checkbutton(model_row,text="逐批预览外发文字",variable=inspect)
    preview.pack(side="right")
    def offline_hint(*_):
        if auth.current()==0:
            target=("zh","en")[lang.current()%2]
            destination.configure(text=local_translate.missing_hint(target) or "使用本机离线模型，不联网。")
    lang.bind("<<ComboboxSelected>>",offline_hint)
    def switch(*_):
        current=auth.current()
        model_label.configure(text="端口:模型名（例如 11434:my-model）" if current==7 else "模型 ID（离线留空，请勿输入密钥）")
        preview.configure(state="disabled" if current==0 else "normal")
        models[previous[0]]=model.get()
        model.configure(state="normal")
        model.delete(0,"end")
        model.insert(0,models[current])
        previous[0]=current
        if current==0:model.configure(state="disabled")
        destination.configure(text=(
            "使用本机离线模型，不联网。",
            "Claude Code 使用本机登录，向外部模型发送文字。",
            "Claude Code 使用 ANTHROPIC_API_KEY，向外部模型发送文字。",
            "发送至 opencode.ai 的 Console API，按账户计费。填写支持 Chat Completions 的模型 ID。使用 OPENCODE_API_KEY 或本次输入，不读取 CLI 登录。",
            "通过本机 DSH 桌面版向 api.deepseek.com 发送文字，按 API 计费。填写模型 ID。使用 DEEPSEEK_API_KEY 或本次输入。临时会话在结束时清理。",
            "OpenCode CLI 2.0.26 独立会话，使用 Go 订阅额度。填写 Go 模型 ID，使用 OPENCODE_API_KEY 或本次输入。不会自动改用按量计费。",
            "Codex CLI 0.179.0 临时会话，按 OpenAI API 计费。填写支持 Chat Completions 的模型 ID。使用 OPENAI_API_KEY 或本次输入，不复用 ChatGPT 登录。",
            "仅向 127.0.0.1 指定端口的 /v1/chat/completions 发送文字，不带密钥。请先启动可信的本机服务，确认它不会转发或记录敏感内容。"
        )[current])
        offline_hint()
    auth.bind("<<ComboboxSelected>>",switch)
    switch()
    ui.label("取消无法撤回已提交的内容。运行期间最多缓存最近 50 次成功调用。")
    bar = ui.row()
    stop = threading.Event()

    completed=None
    terms=()
    def edit_terms():
        nonlocal terms
        if ui.busy:return
        result=TermEditor(ui.root,terms).result
        if result is None:return
        terms=result
        keep.configure(text=f"术语 · {len(terms)}" if terms else "术语与保留原文…")
        ui.msg.set("")
    report=None
    warnings=[]
    def review_notes():
        nonlocal report
        if report is None or not report.winfo_exists():
            report=_review_list(ui.root,completed.output.path,warnings)
        else:
            report.deiconify()
            report.lift()
    def finish(result,original):
        nonlocal completed,warnings
        completed=result_note.Result(result["path"],original,"译文")
        archive.pack(side="left",padx=6)
        warnings=result.get("warnings") or []
        if warnings:
            details.configure(text=f"复核提示 · {len(warnings)}")
            details.pack(side="left")
            review_notes()
        kept=f"命中 {result['matched_terms']} 条术语。" if 'matched_terms' in result else ""
        if result.get("resolved"):kept+=f"其中 {result['resolved']} 段由本机直接处理，未调用模型。"
        ui.msg.set(f"已另存 {result['blocks']} 段，共 {result['batches']} 批，复用 {result['hits']} 批，外发 {result['sent']} 批。"+kept+
                   f"请核对数字、术语和分页。\n{result['path']}")

    def begin(checked=False):
        nonlocal report,warnings
        if ui.busy:
            return
        src = Path(source.get().strip().strip('"'))
        ext=src.suffix.lower()
        if not src.is_file() or ext not in draft.DOCUMENTS:
            ui.msg.set("请选择可读取的 Office、PDF、图片、Markdown 或 HTML 文档。")
            return
        bilingual=lang.current()>=2
        if auth.current()==0:
            hint=local_translate.missing_hint(("zh","en")[lang.current()%2])
            if hint:
                destination.configure(text=hint)
                ui.msg.set(hint)
                return
        if ext==".xlsx" and not bilingual and not checked:
            direction=lang.current()
            stop.clear()
            def inspect_book():
                try:
                    import office_parts
                    return office_parts.translation_risks(src,stop)
                except Exception:
                    raise sy.Error("已取消检查。" if stop.is_set() else
                                   "无法检查 Excel 公式，请确认工作簿可以打开且未加密。") from None
            def after_check(result):
                if stop.is_set():
                    ui.msg.set("已取消，未发送或保存。")
                    return
                if Path(source.get().strip().strip('"'))!=src or lang.current()!=direction:
                    ui.msg.set("文档或语言已变化，请重新确认。")
                    return
                risks,locked=result
                if risks:
                    message="检测到"+"、".join(risks)+"。\n单语替换可能改变统计或查找结果。"
                    if locked:
                        if not messagebox.askyesno("工作簿结构受保护",message+
                                "\n无法新增双语表。仍要继续单语翻译吗？",default="no",parent=ui.root):
                            ui.msg.set("已取消，未发送或保存。")
                            return
                    else:
                        decision=messagebox.askyesnocancel("是否改用双语对照？",message+
                            "\n\n是 · 保留原表，在新工作表中添加译文\n否 · 继续单语翻译，完成后请复核公式结果"
                            "\n取消 · 返回设置",default="yes",parent=ui.root)
                        if decision is None:
                            ui.msg.set("已取消，未发送或保存。")
                            return
                        if decision:lang.current(direction+2)
                begin(checked=True)
            ui.run(inspect_book,after_check)
            return
        if ext in draft.SCANS:
            ext=(".docx",".pdf")[output.current()]
        provider = ("local","claude-login", "claude-api","opencode-console","dsh-api","opencode-go-cli","codex-api","loopback")[auth.current()]
        target = ("zh", "en")[lang.current()%2]
        name = model.get().strip()
        if provider=="local":
            try:name=local_translate.model_id(target)
            except harness.Failure as err:ui.msg.set(str(err));return
        elif provider=="loopback":
            try:port,_=harness.local_model(name)
            except harness.Failure as err:ui.msg.set(str(err));return
        elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}",name):
            ui.msg.set("请填写有效的模型 ID，不要填写密钥、网址或文件路径。")
            return
        dest = filedialog.asksaveasfilename(parent=ui.root, title="另存译文到新文件",
                    defaultextension=ext, filetypes=[("译文文档", "*"+ext)],
                    initialdir=str(src.parent), initialfile=f"{src.stem}-{target}{ext}")
        if not dest:
            return
        if Path(dest).exists() or Path(dest).suffix.lower()!=ext:
            ui.msg.set("请使用新文件名，不会替换已有文档。")
            return
        console=provider in ("opencode-console","opencode-go-cli")
        address=("https://"+harness.CONSOLE_HOST+harness.CONSOLE_PATH if console else "Claude Code")
        if provider=="opencode-go-cli":
            address="OpenCode Go → https://"+harness.CONSOLE_HOST+harness.GO_PATH
        if provider=="dsh-api":
            address="DSH → "+harness.DSH_ENDPOINT
        if provider=="codex-api":
            address="Codex → https://"+harness.OPENAI_HOST+harness.OPENAI_PATH
        if provider=="loopback":
            address=f"http://127.0.0.1:{port}"+harness.OPENAI_PATH
        route=(f"未命中的批次发给 {address}。请确认本机服务可信，且不会将内容转发至其他服务。"
               if provider=="loopback" else f"未命中的批次发给 {address}，可能消耗额度或计费。")
        ok = provider=="local" or messagebox.askyesno("确认发送到 "+auth.get(),
             f"{src.name}\n{lang.get()}  ·  {auth.get()}  ·  {name}\n\n"
             "将发送可翻译文字、识别出的图片文字、编号及格式标记，可能含隐藏内容。"
             f"\n\n{route}\n"
             "请确认有权发送该文档内容。\n\n同意发送并翻译吗？", default="no", parent=ui.root)
        if not ok:
            ui.msg.set("已取消，未发送文档内容。")
            return
        key=None
        key_var={"dsh-api":"DEEPSEEK_API_KEY","codex-api":"OPENAI_API_KEY"}.get(provider)
        if console:key_var="OPENCODE_API_KEY"
        if key_var and not os.environ.get(key_var):
            key=simpledialog.askstring(auth.get(),"仅供本次任务使用的 API Key，不写入配置。",
                                       show="*",parent=ui.root)
            if not key:
                ui.msg.set("未输入密钥，未发送文档内容。")
                return
        stop.clear()
        if report is not None and report.winfo_exists():report.destroy()
        report=None
        warnings=[]
        archive.pack_forget()
        details.pack_forget()
        original=result_note.snapshot(src)
        chosen=layout if src.suffix.lower() in draft.SCANS and str(template["state"])=="normal" else None
        review=_reviewer(ui,f"{address}  ·  {name}  ·  {lang.get()}",stop) if provider!="local" and inspect.get() else None
        def work():
            try:
                return _process(src, dest, provider, name, target, stop, agreed=ok,bilingual=bilingual,console_key=key,layout=chosen,review=review,terms=terms)
            finally:
                stop.set()
        ui.run(work,lambda result:finish(result,original))
        ui.msg.set("正在分批翻译，校验通过后写入新文档…")

    def cancel():
        if ui.busy:
            stop.set()
            ui.msg.set("正在停止后续请求。若已开始保存，将完成写入。")
        else:
            ui.close()

    ui.button(bar, "选择保存位置并确认…", begin, True)
    keep=ui.button(bar,"术语与保留原文…",edit_terms)
    actions=ui.row()
    details=ttk.Button(actions,command=review_notes)
    archive=ttk.Button(actions,text="译文存到思源…",command=lambda:result_note.present(ui,completed))
    ttk.Button(bar, text="取消", command=cancel).pack(side="left")
    ui.root.protocol("WM_DELETE_WINDOW", cancel)
