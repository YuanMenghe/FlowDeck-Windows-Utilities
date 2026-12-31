"""FlowDeck on-demand SiYuan helper. Input travels through a private pipe."""
import os, sys, tempfile, threading, queue, re
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import siyuan as sy
from ui_theme import install, tone

def share_components(ui, images=True):
    import shutil
    from ui_theme import ensure_component
    if not shutil.which("pandoc") and not ensure_component(ui, "siyuan"):
        return False
    return not images or ensure_component(ui, "image")


def component_before_use(ui, key, resume):
    """Keep the selection and the UI loop alive while the user chooses a component."""
    import subprocess
    base = Path(__file__).resolve().parent.parent
    setup = base / "tools" / "FlowDeckSetup.exe"
    if not setup.is_file() or Path(sys.executable) != base / "runtime" / "python.exe":
        return resume()
    try:
        child = subprocess.Popen([str(setup), "--need-" + key], cwd=base)
    except OSError:
        return resume()
    ui.root.withdraw()
    def ready():
        if child.poll() is None:
            ui.root.after(250, ready)
            return
        if child.returncode == 20:
            import importlib
            importlib.invalidate_caches()
            ui.root.deiconify()
            resume()
        else:
            ui.root.destroy()
    ui.root.after(250, ready)

def inspect_image(parent,data,*,covers=(),commit=None):
    """Keep just the visible crop in Tk, even for a tall stitched image."""
    import io
    from PIL import Image,ImageTk
    image=Image.open(io.BytesIO(data),formats=["PNG"])
    w,h=image.size
    top=tk.Toplevel(parent)
    top.title(f"原图核对   ·   {w} × {h}   ·   Esc 返回")
    top.transient(parent)
    if parent.attributes("-topmost"):top.attributes("-topmost",True)
    top.rowconfigure(0,weight=1)
    top.columnconfigure(0,weight=1)
    canvas=tk.Canvas(top,width=min(w,960,int(parent.winfo_screenwidth()*.8)),
                     height=min(h,720,int(parent.winfo_screenheight()*.75)),
                     background=tone("#e9eff4"),highlightthickness=0,scrollregion=(0,0,w,h))
    canvas.grid(row=0,column=0,sticky="nsew")
    x=ttk.Scrollbar(top,orient="horizontal",command=canvas.xview)
    y=ttk.Scrollbar(top,command=canvas.yview)
    x.grid(row=1,column=0,sticky="ew")
    y.grid(row=0,column=1,sticky="ns")
    item=canvas.create_image(0,0,anchor="nw")
    if commit is not None:
        top.title(f"框选遮挡   ·   {w} × {h}   ·   Esc 取消")
        boxes=list(covers)
        drag=[]
        def paint():
            canvas.delete("cover")
            for box in boxes:
                canvas.create_rectangle(*box,fill="#202836",outline="",tags="cover")
        def point(e):
            return max(0,min(w-1,int(canvas.canvasx(e.x)))),max(0,min(h-1,int(canvas.canvasy(e.y))))
        def begin(e):
            drag[:]=[point(e)]
        def motion(e):
            if not drag:return
            x,y=drag[0]
            a,b=point(e)
            box=(min(x,a),min(y,b),max(x,a)+1,max(y,b)+1)
            canvas.delete("pending")
            canvas.create_rectangle(*box,fill="#202836",outline="",tags="pending")
            return box
        def release(e):
            box=motion(e)
            if box:
                boxes.append(box)
                drag.clear()
                canvas.delete("pending")
                paint()
        def undo():
            if boxes:boxes.pop()
            paint()
        def done():
            commit(tuple(boxes))
            top.destroy()
        canvas.configure(cursor="crosshair")
        canvas.bind("<ButtonPress-1>",begin)
        canvas.bind("<B1-Motion>",motion)
        canvas.bind("<ButtonRelease-1>",release)
        paint()
        tools=ttk.Frame(top,padding=8)
        tools.grid(row=2,column=0,columnspan=2,sticky="ew")
        ttk.Label(tools,text="拖动框选，可多次遮挡").pack(side="left",padx=6)
        for title,cmd in (("完成",done),("取消",top.destroy),("撤销一处",undo)):
            ttk.Button(tools,text=title,command=cmd).pack(side="right",padx=3)
    last=None
    def render():
        nonlocal last
        left=max(0,int(canvas.canvasx(0)))
        upper=max(0,int(canvas.canvasy(0)))
        box=left,upper,min(w,left+canvas.winfo_width()),min(h,upper+canvas.winfo_height())
        if box==last or box[2]<=left or box[3]<=upper:return
        last=box
        canvas.photo=ImageTk.PhotoImage(image.crop(box),master=top)
        canvas.coords(item,left,upper)
        canvas.itemconfigure(item,image=canvas.photo)
    def scroll(bar,a,b):
        bar.set(a,b)
        render()
    canvas.configure(xscrollcommand=lambda a,b:scroll(x,a,b),yscrollcommand=lambda a,b:scroll(y,a,b))
    canvas.bind("<Configure>",lambda _:render())
    canvas.bind("<MouseWheel>",lambda e:canvas.yview_scroll(-1 if e.delta>0 else 1,"units"))
    canvas.bind("<Shift-MouseWheel>",lambda e:canvas.xview_scroll(-1 if e.delta>0 else 1,"units"))
    top.bind("<Escape>",lambda _:top.destroy())
    canvas.bind("<Destroy>",lambda _:image.close())
    top.grab_set()
    canvas.focus_set()
    return canvas

def choose_share_images(parent,draft,apply):
    """Review a single decoded image at a time. Cancel never changes the draft."""
    import base64,io
    from PIL import Image,ImageTk
    groups=draft.image_groups()
    from sharehtml import covered_image,image_key
    covers=draft.covers.copy()
    omitted=draft.excluded.copy()
    dlg=tk.Toplevel(parent)
    dlg.title("本次分享的插图")
    dlg.transient(parent)
    frame=ttk.Frame(dlg,padding=16)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="点击左侧勾选框或按空格切换。相同图片一起处理，原笔记保持不变。").pack(anchor="w")
    row=ttk.Frame(frame)
    row.pack(fill="both",expand=True,pady=12)
    tree=ttk.Treeview(row,columns=("keep","place"),show="headings",selectmode="browse",height=11)
    tree.heading("keep",text="分享")
    tree.heading("place",text="正文位置")
    tree.column("keep",width=56,anchor="center",stretch=False)
    tree.column("place",width=160)
    scroll=ttk.Scrollbar(row,command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left",fill="y")
    scroll.pack(side="left",fill="y")
    preview=tk.Canvas(row,width=320,height=245,bg=tone("#edf3fb"),highlightthickness=0,cursor="hand2")
    preview.pack(side="left",padx=(12,0))
    info=tk.StringVar(master=dlg)
    ttk.Label(frame,textvariable=info).pack(anchor="w")
    def show(event=None):
        if not tree.selection():return
        img,ids=groups[int(tree.selection()[0])]
        boxes=covers.get(image_key(img),())
        preview.data=base64.b64decode(covered_image(img,boxes)[0])
        with Image.open(io.BytesIO(preview.data)) as im:
            im.thumbnail((312,237))
            preview.photo=ImageTk.PhotoImage(im,master=dlg)
        preview.delete("all")
        preview.create_image(160,122,image=preview.photo)
        info.set(f"已选 {len(groups)-len(omitted)} / {len(groups)} 张    ·    {img[1]} × {img[2]}，引用 {len(ids)} 次，遮挡 {len(boxes)} 处    ·    点击放大")
    def mask():
        if not tree.selection():return
        img=groups[int(tree.selection()[0])][0]
        key=image_key(img)
        def commit(boxes):
            if boxes:covers[key]=boxes
            else:covers.pop(key,None)
            show()
        canvas=inspect_image(dlg,base64.b64decode(img[0]),covers=covers.get(key,()),commit=commit)
        canvas.master.bind("<Destroy>",lambda e:dlg.grab_set() if e.widget==canvas.master and dlg.winfo_exists() else None)
    def inspect(event):
        canvas=inspect_image(dlg,preview.data)
        canvas.master.bind("<Destroy>",lambda e:dlg.grab_set() if e.widget==canvas.master and dlg.winfo_exists() else None)
    preview.bind("<Button-1>",inspect)
    for i,(img,ids) in enumerate(groups):
        label="、".join(map(str,ids[:4]))+("…" if len(ids)>4 else "")
        tree.insert("","end",iid=str(i),values=("☐" if img in omitted else "☑",f"第 {label} 张"))
    def toggle(key):
        if not key:return
        img=groups[int(key)][0]
        omitted.symmetric_difference_update([img])
        tree.set(key,"keep","☐" if img in omitted else "☑")
        tree.selection_set(key)
        tree.focus(key)
        show()
        return "break"
    tree.bind("<Button-1>",lambda e:toggle(tree.identify_row(e.y)) if tree.identify_column(e.x)=="#1" else None)
    tree.bind("<space>",lambda e:toggle(tree.focus()))
    tree.bind("<<TreeviewSelect>>",show)
    tree.selection_set("0")
    tree.focus("0")
    tree.focus_set()
    def accept():
        previous=draft.excluded,draft.covers
        draft.excluded,draft.covers=omitted,covers
        try:output=draft.output()
        except (ValueError,OSError):
            draft.excluded,draft.covers=previous
            info.set("图片处理失败或超过大小上限，请减少分享的图片。")
            return
        dlg.destroy()
        apply(output)
    actions=ttk.Frame(frame)
    actions.pack(fill="x",pady=(12,0))
    def set_all(keep):
        omitted.clear()
        for i,(img,_) in enumerate(groups):
            if not keep:omitted.add(img)
            tree.set(str(i),"keep","☑" if keep else "☐")
        show()
    ttk.Button(actions,text="全选",command=lambda:set_all(True)).pack(side="left")
    ttk.Button(actions,text="全不选",command=lambda:set_all(False)).pack(side="left",padx=6)
    ttk.Button(actions,text="框选遮挡…",command=mask).pack(side="left")
    ttk.Button(actions,text="应用到副本",style="Go.TButton",command=accept).pack(side="right")
    ttk.Button(actions,text="取消",command=dlg.destroy).pack(side="right",padx=8)
    dlg.bind("<Escape>",lambda _:dlg.destroy())
    dlg.grab_set()
    show()
    return dlg


class Window:
    def __init__(self):
        self.root=r=tk.Tk()
        r.title("FlowDeck   ·   思源笔记")
        r.resizable(False,False)
        install(r)
        self.frame=ttk.Frame(r,padding=(26,20))
        self.frame.pack(fill="both",expand=True)
        self.msg=tk.StringVar()
        self.busy=False
        self.collection_baseline=None
        self.collection_snapshot=None
        self._auto_close=None
        self.buttons=[]
        self.section=self.label("FLOWDECK    /    思源笔记",color="#24776b")
        self.main=ttk.Frame(self.frame)
        self.main.pack(fill="x",pady=(12,0))
        self.status_label=ttk.Label(self.frame,textvariable=self.msg,wraplength=510,foreground=tone("#376a82"))
        self.status_label.pack(anchor="w",pady=(16,0))
        r.protocol("WM_DELETE_WINDOW",self.close)
        r.bind("<Destroy>",self._cancel_close_on_destroy,add="+")

    def _cancel_close_on_destroy(self,event):
        if event.widget is self.root:
            self._cancel_auto_close()

    def _cancel_auto_close(self):
        if self._auto_close is not None:
            self.root.after_cancel(self._auto_close)
            self._auto_close=None

    def _schedule_auto_close(self,delay):
        self._cancel_auto_close()
        def finish():
            self._auto_close=None
            self.close()
        self._auto_close=self.root.after(delay,finish)

    def draft_value(self):
        if self.collection_baseline is None:return None
        if self.collection_editor is not None:
            return self.collection_editor.get("1.0","end-1c")
        return self.collection_snapshot

    def save_collection_copy(self,data,image,*,close_after=False):
        suffix=".png" if image else ".txt"
        name=filedialog.asksaveasfilename(parent=self.root,title="另存本次收藏副本",
            initialfile="收藏副本"+suffix,defaultextension=suffix,
            filetypes=[("PNG 图片" if image else "UTF-8 文本","*"+suffix)])
        if not name:return
        def saved(_):
            if not image and self.collection_baseline is not None:
                self.collection_baseline=data.decode("utf8").replace("\r\n","\n").replace("\r","\n")
            self.msg.set("副本已保存。思源中的写入状态未改变。")
            if close_after:self.close()
        self.run(lambda:write_copy(Path(name),data,suffix),saved)

    def close(self):
        if self.busy:
            if getattr(self,"edit_stop",None) is not None:
                self.edit_stop.set()
                self.msg.set("已请求停止，已发出的请求无法撤回。")
                return
            self.msg.set("请求处理中，请等结果返回后再关闭。")
            return
        draft=self.draft_value()
        if draft is not None and draft!=self.collection_baseline and draft.strip():
            choice=messagebox.askyesnocancel("保留修改的收藏正文？",
                "这次修改还没有确认保存。是否另存一份本地文本再关闭？\n"
                "选择“否”会直接关闭。“取消”可留在当前窗口。不会向思源提交内容。",
                parent=self.root,default="cancel")
            if choice is None:return
            if choice:return self.save_collection_copy(draft.encode("utf8"),False,close_after=True)
        if not clear_share_preview(self):return
        preview=getattr(self,"preview_dir",None)
        if preview:
            try:preview.cleanup()
            except OSError:
                self.msg.set("请关闭浏览器预览页后重试，以清理临时网页。")
                return
        self._cancel_auto_close()
        self.root.destroy()

    def label(self,text,color="#44566b",big=False):
        label=ttk.Label(getattr(self,'main',self.frame),text=text,wraplength=510,foreground=tone(color),
                        font=("Microsoft YaHei UI",16,"bold") if big else ("Microsoft YaHei UI",10))
        label.pack(anchor="w",pady=4)
        return label

    def page(self,title):
        self._cancel_auto_close()
        if self.collection_baseline is not None:
            self.collection_snapshot=self.draft_value()
        self.collection_editor=None
        for v in self.main.winfo_children():v.destroy()
        self.buttons=[]
        self.msg.set("")
        self.label(title,"#172f48",True)

    def entry(self,value="",hide=False):
        e=ttk.Entry(self.main,width=56,show="•" if hide else "")
        e.insert(0,value)
        e.pack(fill="x",ipady=5,pady=(2,9))
        return e

    def row(self):
        bar=ttk.Frame(self.main)
        bar.pack(fill="x",pady=(10,0))
        return bar

    def button(self,row,label,cmd,go=False):
        b=ttk.Button(row,text=label,command=cmd,style="Go.TButton" if go else "TButton")
        b.pack(side="left",padx=(0,8))
        self.buttons.append(b)
        return b

    def recording_actions(self, actions):
        from ui_theme import follow_work_area

        root = self.root
        root.resizable(True, True)
        limits_id = follow_work_area(root,minimum=(300,230))
        self.frame.configure(padding=(14,10))
        self.main.pack_configure(fill="both",expand=True,pady=(4,0))
        self.status_label.pack_configure(side="bottom",before=self.main,pady=(6,0))

        row = ttk.Frame(self.main)
        row.pack(side="bottom",fill="x",pady=(8,0),before=self.main.winfo_children()[0])
        buttons = [self.button(row, label, command, primary) for label, command, primary in actions]
        for button in buttons:
            button.pack_forget()
        labels = [self.status_label, *(child for child in self.main.winfo_children()
                                     if isinstance(child,ttk.Label))]
        # Wrap to the available width without letting a wrapped line resize
        # the window that just supplied that width.
        for label in labels:
            label.configure(width=1)
            label.pack_configure(fill="x")
        placed = 0

        def fit(event=None):
            nonlocal placed
            width = event.width if event is not None else max(1,min(root.maxsize()[0],420)-28)
            widths = [button.winfo_reqwidth() for button in buttons]
            gap = 6
            def fits(columns):
                return sum(max(widths[col::columns]) for col in range(columns)) + gap*(columns-1) <= width
            columns = len(buttons) if fits(len(buttons)) else 2 if fits(2) else 1
            if columns != placed:
                for i in range(len(buttons)):
                    row.columnconfigure(i,weight=int(i<columns))
                for i, button in enumerate(buttons):
                    col = i % columns
                    button.grid(row=i//columns,column=col,sticky="ew",
                                padx=(0,gap if col+1<columns else 0),pady=(0,4))
                placed = columns
            for label in labels:
                if int(label.cget("wraplength")) != width:
                    label.configure(wraplength=width)

        row.bind("<Destroy>",lambda event:root.unbind("<Configure>",limits_id)
                 if event.widget is row else None)
        row.bind("<Configure>", fit)
        fit()

    def recording_exists(self, path, *, directory=False):
        try:
            exists = path.is_dir() if directory else path.is_file()
        except OSError:
            self.msg.set("无法访问录制位置，请检查文件权限。")
            return False
        if not exists:
            self.msg.set("找不到录制文件夹，可能已被移动或删除。" if directory else
                         "找不到录制文件，可能已被移动或删除。")
        return exists

    def open_recording(self, path, *, directory=False):
        if not self.recording_exists(path, directory=directory):
            return
        try:
            os.startfile(str(path))
        except OSError:
            self.msg.set("无法打开录制文件夹，请检查目录权限。" if directory else
                         "无法启动播放器，可从录制文件夹选择播放应用。")

    def edit_recording(self, target):
        if not self.recording_exists(target):
            return
        try:
            os.startfile(str(target), "openas")
            return
        except OSError:
            pass

        editor = filedialog.askopenfilename(
            parent=self.root, title="选择外部编辑器程序", filetypes=[("应用程序", "*.exe")],
        )
        if not editor or not self.recording_exists(target):
            return
        program = Path(editor)
        try:
            if not program.is_absolute() or program.suffix.lower() != ".exe" or not program.is_file():
                self.msg.set("请选择有效的外部编辑器程序（.exe）。")
                return
            import subprocess
            subprocess.Popen([editor, str(target)], executable=editor)
        except OSError:
            self.msg.set("无法启动所选编辑器，请检查程序权限。")

    def run(self,task,done,*,locked=(),on_finish=None):
        if self.busy:return
        self.busy=True
        self.msg.set("处理中…")
        editor=getattr(self,"collection_editor",None)
        if editor is not None:editor.configure(state="disabled")
        def set_busy(active):
            for b in (*self.buttons,*locked):
                if isinstance(b,tk.Listbox):
                    b.configure(state="disabled" if active else "normal")
                else:b.state(["disabled" if active else "!disabled"])
        set_busy(True)
        result=queue.Queue()
        def worker():
            try:result.put((True,task()))
            except sy.Error as err:result.put((False,str(err)))
            except FileExistsError:result.put((False,"文件已存在，请换一个文件名。"))
            except Exception:result.put((False,"操作未完成，请检查连接、文件权限和本机依赖。"))
        def poll():
            nonlocal poll
            if result.empty():
                self.root.after(80,poll)
                return
            # Break the callback's self-reference on the Tk thread. It can
            # retain widgets from the previous page through done and locked.
            poll=None
            ok,val=result.get()
            self.busy=False
            self.edit_stop=None
            if editor is not None and editor.winfo_exists():editor.configure(state="normal")
            set_busy(False)
            if on_finish is not None:on_finish()
            if ok:
                self.msg.set("")
                done(val)
            else:self.msg.set(val)
        threading.Thread(target=worker,daemon=True).start()
        poll()

    def offer_pending_copy(self,bar,resume):
        if resume and resume[0] in ("text","image"):
            self.button(bar,"另存副本",lambda:self.save_collection_copy(resume[1],resume[0]=="image"))

    def setup(self,initial="",resume=None):
        self.page("连接你的思源工作空间")
        def remove(**args):
            try:sy.forget_connection(**args)
            except sy.Error as exc:self.msg.set(str(exc))
            except (OSError,ValueError):self.msg.set("无法核对本机连接，未移除。请重新打开设置。")
            else:self.setup(resume=resume)
        try:cfg=sy.load_config()
        except Exception:
            self.label("当前 Windows 用户无法读取原有连接。可以先备份本机配置，再移除旧连接并重新设置。")
            try:broken=sy.config_path().read_bytes()
            except OSError:broken=None
            def reset():
                if messagebox.askyesno("移除无法读取的连接","删除本机思源连接配置？需要重新填写地址和令牌。思源笔记不受影响。",default="no"):
                    remove(broken=broken)
            bar=self.row()
            self.button(bar,"取消",self.close,True)
            if broken is not None:self.button(bar,"移除旧连接",reset)
            self.offer_pending_copy(bar,resume)
            return
        self.label("思源服务地址")
        url=self.entry(cfg.get("url",initial))
        self.label("API 令牌   ·   思源 → 设置 → 关于 → API token")
        token=self.entry(hide=True)
        # A cancelled HTTP confirmation must not leave a token attached to a different host.
        address=tk.StringVar(master=self.root,value=url.get())
        url.configure(textvariable=address)
        address.trace_add("write",lambda *_:token.delete(0,"end"))
        allow_saved=bool(cfg)
        if cfg:hint=self.label("已保存本机凭据。地址不变时可以留空。")
        self.label("凭据由当前 Windows 用户加密保存。HTTP 是明文连接，仅限可信内网或加密隧道。")
        def connect():
            nonlocal allow_saved
            try:
                submitted=address.get().strip()
                u=sy.endpoint(submitted)
                saved=sy.endpoint(cfg["url"]) if cfg else None
            except sy.Error as exc:
                self.msg.set(str(exc))
                return
            t=token.get().strip()
            if not t and cfg:
                if saved!=u:
                    self.msg.set("服务地址已改变，请为新地址重新输入 API 令牌。")
                    return
                if not allow_saved:
                    self.msg.set("请重新输入 API 令牌。要使用原连接，请重新打开设置。")
                    return
                t=cfg.get("token","")
            if not t:self.msg.set("请输入 API 令牌。");return
            if u.startswith("http://") and not messagebox.askokcancel("确认地址",f"只在可信网络继续，令牌将通过 HTTP 发送至\n{u}",default="cancel"):return
            if cfg and t!=cfg.get("token"):
                allow_saved=False
                hint.configure(text="正在更换令牌。重试时请重新输入，原连接仍保留。")
            token.delete(0,"end")
            def ensure_current():
                try:
                    if sy.load_config()==cfg:return
                except (OSError,ValueError,TypeError,sy.Error):
                    pass
                raise sy.Error("无法确认原连接仍有效，请重新打开设置。")
            def task():
                ensure_current()
                books=sy.Client(u,t).notebooks()
                ensure_current()
                if not books:raise sy.Error("没有可用的笔记本，请先在思源中打开一个笔记本。")
                return books
            same=saved==u and cfg.get("token")==t
            def connected(books):
                if address.get().strip() != submitted or token.get():
                    self.msg.set("连接信息已修改，请重新连接并读取笔记本。")
                    return
                self.select(u,t,books,cfg.get("notebook") if same else None,
                            same and cfg.get("quick") is True,cfg,resume=resume)
            self.run(task,connected)
        bar=self.row()
        self.button(bar,"连接并读取笔记本",connect,True)
        if cfg:
            def forget():
                if messagebox.askyesno("移除连接","只清除本机思源凭据和默认笔记本设置？"):
                    remove(expected=cfg)
            self.button(bar,"移除连接",forget)
        self.button(bar,"取消",self.close)
        self.offer_pending_copy(bar,resume)

    def select(self,url,token,books,old,was_quick=False,previous=None,*,resume=None):
        if previous is None:previous={}
        self.page("选择默认收集位置")
        self.label("请选择允许测试的笔记本。建议使用单独的收集箱。")
        labels=[b["name"]+"   ·   "+b["id"][-7:] for b in books]
        if len(set(labels))!=len(labels):
            labels=[b["id"]+"   ·   "+b["name"] for b in books]
        box=ttk.Combobox(self.main,state="readonly",width=54,values=labels)
        box.pack(fill="x",ipady=4,pady=8)
        for i,b in enumerate(books):
            if b["id"]==old:box.current(i)
        quick=tk.BooleanVar(value=was_quick and box.current()>=0)
        box.bind("<<ComboboxSelected>>",lambda _:quick.set(False))
        toggle=ttk.Checkbutton(self.main,text="Ctrl+Alt+N 直接保存图文，不再显示确认窗口",variable=quick)
        toggle.pack(anchor="w",pady=6)
        self.label("默认保留预览。启用后，仅快捷键会立即写入选中的笔记本，菜单仍可预览或追加。")
        self.label("测试会新建随机命名的临时笔记，追加并读回两段文字。确认内容与路径后，只移除这篇测试笔记。全部通过才保存新配置。")
        def save(test):
            if box.current()<0:self.msg.set("请先选择笔记本。");return
            chosen=books[box.current()]
            book=chosen["id"]
            direct=quick.get()
            pending=[]
            def task():
                return sy.setup_connection(url,token,book,direct,previous,test,on_pending=pending.append,
                                           expected_name=chosen["name"])
            def report(res):
                self.page("已保存连接" if res is None else ("读写测试通过，已保存连接" if res["success"] else "测试未通过，连接配置未更改"))
                if res is None or res["success"]:
                    self.label(f"{chosen['name']}   ·   {book[-7:]}   ·   Ctrl+Alt+N "+("直接保存" if direct else "先预览"))
                if res:
                    for step in res["steps"]:self.label(("✓  " if step["ok"] else "×  ")+step["step"]+"  "+step.get("detail",""))
                    if not res["cleaned"]:
                        if res.get("test_title"):
                            self.label("请在本次测试的笔记本中搜索下方标题，核对是否残留。")
                            title=self.entry()
                            title.insert(0,res["test_title"])
                            title.configure(state="readonly")
                            if res["id"]:self.label("文档 ID  "+res["id"])
                        else:self.label("本次尚未提交新建笔记请求。")
                        self.label("没有自动重试或切换快捷收藏目标。")
                bar=self.row()
                if pending:
                    client=pending[0]
                    last_check=None
                    def checked(found):
                        nonlocal last_check
                        if not found:
                            self.msg.set("当前测试路径下没有文档。可能存在索引延迟，不会重发写入或保存连接。")
                            return
                        summary=f"测试页 {found['id']}，已核对 {found['segments']} 段测试文字。"
                        if not found["can_remove"]:
                            self.msg.set(summary+"此前已提交清理，不会重复删除。请稍后复查。")
                            return
                        last_check=found
                        self.msg.set(summary+"未做修改。可选择清理。")
                        cleanup.pack(side="left",padx=6)
                    def cleanup_once():
                        found=last_check
                        if self.busy or not found:return
                        if not messagebox.askyesno("确认清理本次测试页",found["id"]+"\n"+res["test_title"]+
                                "\n是否重新核对后仅删除这篇测试页？连接配置保持不变。",parent=self.root,default="no"):
                            self.msg.set("未清理，连接配置未更改。")
                            return
                        cleanup.pack_forget()
                        self.run(lambda:client.clean_probe(found),
                                 lambda _:self.msg.set("已核对测试页 ID 和原路径，清理完成。测试未全部通过，连接配置未更改。"))
                    def recheck():
                        nonlocal last_check
                        if self.busy:return
                        last_check=None
                        cleanup.pack_forget()
                        self.run(client.inspect_probe,checked)
                    self.button(bar,"只读复查测试页",recheck)
                    cleanup=ttk.Button(bar,text="清理这篇测试页…",command=cleanup_once)
                if resume and (res is None or res["success"]):
                    mode,data=resume
                    def continue_task():
                        try:
                            client=sy.Client.from_config()
                            if (client.u.geturl(),client.token,client.notebook,client.quick)!=(
                                    sy.endpoint(url),token,book,direct):
                                raise sy.Error("连接已在其他窗口更改，请重新打开。")
                        except sy.Error as exc:
                            self.msg.set(str(exc))
                            return
                        except (OSError,ValueError,TypeError):
                            self.msg.set("无法重新读取连接配置，未继续。请重新打开思源设置。")
                            return
                        if mode=="export":
                            return self.export(client)
                        self.collect(client,mode,data,direct=False)
                    self.button(bar,"选择导出文档" if mode=="export" else "预览本次收藏",continue_task,True)
                    self.button(bar,"完成",self.close)
                else:
                    self.button(bar,"完成",self.close,True)
                self.offer_pending_copy(bar,resume)
            self.run(task,report,locked=(box,toggle))
        row=self.row()
        self.button(row,"测试通过后保存",lambda:save(True),True)
        self.button(row,"仅保存",lambda:save(False))
        self.button(row,"取消",self.close)
        self.offer_pending_copy(row,resume)

    def pick(self,client,callback,heading,back=None):
        self.page(heading)
        self.label("输入关键词、思源链接或文档 ID。留空搜索最近修改的文档。")
        query=self.entry()
        import note_search
        area=ttk.Frame(self.main)
        area.pack(fill="x")
        results=tk.Listbox(self.main,width=58,height=9,bg=tone("#f5f8fd"),relief="flat",borderwidth=0,
                           selectbackground=tone("#c4e8e1"),selectforeground=tone("#173957"),exportselection=False)
        vertical=ttk.Scrollbar(self.main,command=results.yview)
        vertical.pack(in_=area,side="right",fill="y")
        results.configure(yscrollcommand=vertical.set)
        results.pack(in_=area,side="left",fill="x",expand=True)
        scroll=ttk.Scrollbar(self.main,orient="horizontal",command=results.xview)
        scroll.pack(fill="x")
        results.configure(xscrollcommand=scroll.set)
        docs=[]
        def show(items):
            docs[:]=items
            results.delete(0,"end")
            results.yview_moveto(0)
            results.xview_moveto(0)
            for item in items:
                results.insert("end",f"  {item['book']}  ·  {item['path']}  ·  {item['id'][-7:]}")
            self.msg.set(f"{len(items)} 条结果，请核对路径" if items else "没有匹配的文档")
        def search(*_):
            pager.load()
        def choose(*_):
            if self.busy:return
            sel=results.curselection()
            if not sel:self.msg.set("请先选择文档。");return
            doc=docs[sel[0]]
            if messagebox.askokcancel(heading,
                    f"笔记本　{doc['book']}\n路径　{doc['path']}\n文档 ID　{doc['id']}\n笔记本 ID　{doc['notebook']}",
                    parent=self.root,default="cancel"):callback(doc)
        row=self.row()
        self.button(row,"搜索 / 最近",search,True)
        self.button(row,"选择",choose)
        self.button(row,"返回" if back else "取消",back or self.close)
        pager=note_search.Pager(self,client,query,row,show)
        query.bind("<Return>",search)
        results.bind("<Double-1>",choose)
        results.bind("<Return>",choose)
        query.focus_set()

    def export(self,client):
        def prepare(doc):
            self.prepare_review(client,doc,theme.get())
        self.pick(client,prepare,"导出离线 HTML")
        theme=reading_theme(self)

    def prepare_review(self,client,doc,style):
        if not share_components(self):return
        import sharehtml,note_export
        def task():
            data=client.export_selected(doc)
            paths={}
            draft=sharehtml.prepare(data["title"],data["markdown"],client.asset,theme=style,candidates=paths)
            files=note_export.ReviewedAttachments(client,doc,data,paths,draft) if paths else None
            return sharehtml.suggested_name(data["title"]),*draft.output(),draft,files
        self.run(task,self.review_html)

    def review_html(self,result):
        name,html,issues,*extra=result
        draft=extra[0] if extra else None
        files=extra[1] if len(extra)>1 else None
        n=html.count('src="data:image/png;base64,')+html.count('<svg class="shared"')
        self.page("检查离线网页")
        clear_share_preview(self)
        self.label(name)
        self.label((f"已嵌入 {n} 张图片" if n else "网页中没有图片")+"   ·   请复核正文、插图和个人信息。")
        if draft and (draft.excluded or draft.covers):
            from sharehtml import image_key
            covered=sum(image_key(img) in draft.covers and img not in draft.excluded for img,_ in draft.image_groups())
            self.label(f"已省略 {len(draft.excluded)} 张，局部遮挡 {covered} 张。请关闭浏览器旧标签页，重新预览。已保存副本和附件原件不变。")
        if issues:self.label("\n".join(issues))
        def refresh(output):
            self.review_html((name,*output,draft,files))
        if draft and draft.gaps:
            numbers=list(draft.gaps)
            self.label("按网页中的图片编号补图。仅用于本次分享，不会写回思源。")
            row=self.row()
            def gap_status(n):
                if n not in draft.patches:return draft.gaps[n][1]
                return "已补图，导出时省略" if draft.patches[n][0] in draft.excluded else "已补图"
            options=[f"第 {n} 张 · "+gap_status(n) for n in numbers]
            picker=ttk.Combobox(row,width=29,state="readonly",values=options)
            picker.pack(side="left",padx=(0,6))
            picker.current(next((i for i,n in enumerate(numbers) if n not in draft.patches),0))
            location=self.label(draft.gap_location(numbers[picker.current()]))
            picker.bind("<<ComboboxSelected>>",lambda _:location.configure(
                text=draft.gap_location(numbers[picker.current()])))
            def replace():
                n=numbers[picker.current()]
                path=filedialog.askopenfilename(parent=self.root,title=f"为第 {n} 张选择图片 · {draft.gap_location(n)}",
                    filetypes=[("图片","*.png *.jpg *.jpeg *.gif *.webp *.bmp")])
                if not path:return
                slots=draft.repair_slots(n)
                related=False
                if len(slots)>1:
                    ids="、".join(map(str,slots[:12]))+("…" if len(slots)>12 else "")
                    related=messagebox.askyesnocancel("同一附件被多次引用",
                        f"要一起补齐第 {ids} 张，共 {len(slots)} 处吗？\n"
                        f"选“否”只替换第 {n} 张。其他已补图的位置保持不变。",
                        default="no",parent=self.root)
                    if related is None:return
                def task():
                    try:
                        with open(path,"rb") as f:data=f.read(12_000_001)
                        draft.replace(n,data,related=related)
                    except Exception:
                        raise sy.Error("补图失败。请检查图片格式、单图 12 MB 和转码后合计 24 MB 上限。") from None
                    return draft.output()
                self.run(task,refresh)
            def undo():
                n=numbers[picker.current()]
                if n not in draft.patches:
                    self.msg.set("请先选择已补图的位置。")
                    return
                draft.undo(n)
                refresh(draft.output())
            self.button(row,"本机补图…",replace)
            if draft.patches:self.button(row,"撤销补图",undo)
        def preview():
            if not clear_share_preview(self):return
            try:
                self.share_preview_dir=tempfile.TemporaryDirectory(prefix="flowdeck-review-")
                path=Path(self.share_preview_dir.name)/"review.html"
                publish(path,html)
                os.startfile(str(path))
                self.msg.set("预览的是当前内容。修改后请关闭旧标签页，再次预览。")
            except OSError:
                if clear_share_preview(self):
                    self.msg.set("无法打开预览，请检查临时目录和默认浏览器。")
        def save(fmt=".html",label="分享网页",selected=(),versions=None):
            from ui_theme import ensure_component
            if fmt in (".docx",".pdf") and not ensure_component(self,"office"):return
            dest=filedialog.asksaveasfilename(parent=self.root,initialfile=name+fmt,
                defaultextension=fmt,filetypes=[(label,"*"+fmt)],confirmoverwrite=False)
            if not dest:return
            if Path(dest).suffix.lower()!=fmt:
                self.msg.set(f"请选择以 {fmt} 结尾的文件名。")
                return
            def task():
                if fmt==".html":return publish(Path(dest),html)
                import note_export
                try:
                    if selected:return files.save(dest,selected,versions)
                    return note_export.export_reviewed(draft,dest)
                except (RuntimeError,ValueError,TimeoutError) as exc:
                    raise sy.Error(str(exc)) from None
            def done(_):
                self.page(label+"已另存")
                self.label(dest)
                if selected:self.label(f"已附带 {len(selected)} 个原件。请核对附件内容和元数据后再分享。")
                row=self.row()
                if fmt==".html":self.button(row,"预览网页",preview,True)
                if draft:self.button(row,"继续导出",lambda:self.review_html(result))
                self.button(row,"完成",self.close)
            self.run(task,done)
        if draft:
            import note_export
            self.label("沿用当前预览、选图和补图。默认不带原件。Word 和 PDF 会重新分页。")
            formats=self.row()
            for fmt,label in note_export.CHOICES.items():
                b=self.button(formats,label,lambda f=fmt,text=label:save(f,text))
                if fmt==".pdf" and not note_export.convert_local._word_available():
                    b.state(["disabled"])
                    self.buttons.remove(b)
                    ttk.Label(formats,text="PDF 需要 Word 和 pywin32").pack(side="left")
        row=self.row()
        if files:
            def attach():
                note_export.choose_attachments(self,tuple(files.paths),
                    lambda fmt,items,v:save(fmt,"含附件的 ZIP",items,v),
                    lambda:self.review_html(result),reviewed=True,inspect=files.versions)
            self.button(row,"附原件 ZIP…",attach)
        if draft and (draft.figures or draft.patches):
            self.button(row,"选择插图…",lambda:choose_share_images(self.root,draft,refresh))
        self.button(row,"预览网页",preview)
        self.button(row,"另存 HTML",save,True)
        self.button(row,"取消",self.close)

    def collection_review(self,doc,data,image):
        """Create a local snapshot without pulling unrelated edits from the notebook."""
        import sharehtml
        self.page("已收藏到思源")
        self.label("文档 ID   "+doc["id"])
        self.label("仅导出本次提交的内容。网页标题不会修改思源文档。")
        self.label("网页标题")
        title=self.entry("图片收藏" if image else "文字收藏")
        theme=reading_theme(self)
        def prepare():
            name=title.get().strip()
            if not share_components(self, image):return
            if not name or len(name)>100 or any(ord(ch)<32 for ch in name):
                self.msg.set("请填写 1 至 100 个字符的单行标题。")
                return
            style=theme.get()
            def task():
                asset="assets/collection.png"
                def local(path):
                    if not image or path!=asset:raise sy.Error("没有对应的本地图片。")
                    return data
                body="![收藏图片]("+asset+")" if image else sy.plain(data.decode("utf-8"))
                draft=sharehtml.prepare(name,body,local,theme=style)
                return sharehtml.suggested_name(name),*draft.output(),draft
            self.run(task,self.review_html,locked=(title,theme))
        row=self.row()
        self.button(row,"检查网页",prepare,True)
        self.button(row,"完成",self.close)

    def collect(self,c,mode,data,direct=False):
        image=mode=="image"
        text="" if image else data.decode("utf-8")
        source=getattr(self,"collection_source","剪贴板")
        def keep_copy():
            self.save_collection_copy(data,image)
        def confirmed():
            self.collection_baseline=self.collection_snapshot=None
        def submit(parent,success,favorite=None,*,review=False,selected=None):
            def write():
                destination={"parent_id":parent} if parent else {}
                if favorite:destination["favorite"]=favorite
                if selected:destination["selected"]=selected
                try:return c.save_image_bytes(data,**destination) if image else c.save(text=text,**destination)
                except sy.BeforeSend as exc:
                    if not quick:raise
                    return sy.BeforeSend(str(exc))
                except sy.PendingImage as exc:
                    return sy.PendingImage(str(exc),exc.asset,exc.destination,book=exc.new_book,title=exc.title)
                except sy.Unconfirmed as exc:
                    return sy.Unconfirmed(str(exc),exc.book,exc.path,exc.parent,exc.asset)
                except sy.Error as exc:
                    if not quick:raise
                    return sy.Error(str(exc))
            def finish(result):
                if isinstance(result,sy.Error) and not isinstance(result,sy.Unconfirmed):
                    self.page("快捷收藏未完成")
                    if isinstance(result,sy.BeforeSend):
                        self.label(source+"   →   "+c.u.geturl()+"   ·   "+c.notebook)
                        self.label("重试会使用这次收藏的原始内容，不会重新读取剪贴板。")
                    self.msg.set(str(result))
                    row=self.row()
                    if isinstance(result,sy.BeforeSend):
                        self.button(row,"重试本次收藏",lambda:self.run(write,finish),True)
                    self.button(row,"另存副本",keep_copy)
                    self.button(row,"关闭",self.close)
                    return
                if not isinstance(result,sy.Unconfirmed):
                    confirmed()
                    return success(result)
                pending=isinstance(result,sy.PendingImage)
                creating=pending and result.destination is None
                self.page("图片已上传，尚未新建笔记" if creating else "图片已上传，正文尚未追加" if pending else "未收到收藏确认")
                self.label(str(result)+" 不会自动重发。")
                location=selected or favorite
                self.label(source+"   ·   "+(location["path"] if location else result.path or parent or c.notebook))
                row=self.row()
                if pending:
                    self.label("核对原笔记本和图片后新建笔记，不会重复上传图片。" if creating else
                               "仅当原文档位置和图片内容仍一致时才追加，不会重复上传图片。")
                    def resume():
                        if not messagebox.askokcancel("确认新建笔记" if creating else "确认继续追加",
                                f"核对原附件后，在原笔记本新建图片笔记？\n{result.new_book}" if creating else
                                f"核对原附件后，将这张图片追加到原文档？\n{result.destination['path']}",
                                parent=self.root,default="cancel"):return
                        def task():
                            try:return c.resume_image(result,data)
                            except sy.Unconfirmed as exc:
                                return sy.Unconfirmed(str(exc),exc.book,exc.path,exc.parent,exc.asset)
                        self.run(task,finish)
                    self.button(row,"核对并新建笔记" if creating else "核对并继续追加",resume,True)
                if result.path or result.parent:
                    self.label("核对只读取目标文档"+("及本次引用的图片" if image else "")+"，不会再次写入。")
                    def found(doc):
                        # An older identical block is not proof of this append.
                        if not result.parent:confirmed()
                        if review and not result.parent:
                            return self.collection_review(doc,data,image)
                        self.page("已找到相同图片" if image else "已找到相同文字")
                        self.label(doc["path"]+"   ·   "+doc["id"])
                        if result.parent:
                            self.label({"earlier":"仅在文档较早位置找到相同内容。",
                                        "tail":"文末有一处相同内容。",
                                        "multiple":"文档中有多处相同内容。"}[doc["append_match"]])
                            self.label("可能是之前的记录，无法确认本次追加。未再次提交。")
                        else:self.label("已核对笔记本、文档路径和内容。未再次提交。")
                        actions=self.row()
                        if result.parent:self.button(actions,"另存副本",keep_copy)
                        self.button(actions,"关闭",self.close,True)
                    self.button(row,"只读核对",lambda:self.run(lambda:c.check_collection(result,data,image,selected=location),found),True)
                self.button(row,"另存副本",keep_copy)
                self.button(row,"关闭",self.close)
            self.run(write,finish)
        quick=direct and c.quick and source!="贴图"
        if quick:
            self.page("正在收藏到思源")
            self.label(source+"   →   "+c.u.geturl()+"   ·   "+c.notebook)
            self.button(self.row(),"关闭",self.close)
            def saved(result):
                self.page("已保存到思源")
                self.label("文档 ID   "+result["id"])
                self._schedule_auto_close(1250)
            submit("",saved)
            return
        self.page("收藏到思源")
        self.label(f"{source}   →   {c.u.geturl()}   ·   目标笔记本 {c.notebook}")
        if image:self.label("图片  ·  "+str(len(data)//1024)+" KB")
        else:
            from tkinter.scrolledtext import ScrolledText
            self.label("收藏正文   ·   可直接删改，只保存框内文字")
            self.collection_editor=ScrolledText(self.main,width=56,height=9,wrap="word",
                font=("Microsoft YaHei UI",10),padx=10,pady=8,relief="flat",
                bg=tone("#f1f5fb"),fg=tone("#203552"),undo=True,exportselection=False)
            editor=self.collection_editor
            editor.pack(fill="both",expand=True)
            editor.insert("1.0",text.replace("\r\n","\n").replace("\r","\n"))
            editor.edit_reset()
            if self.collection_baseline is None:self.collection_baseline=editor.get("1.0","end-1c")
        def snapshot(*,required=True):
            nonlocal text,data
            if image or self.collection_editor is None:return True
            value=self.collection_editor.get("1.0","end-1c")
            if required and not value.strip():
                self.msg.set("请填写要收藏的正文。")
                return False
            if "\0" in value or len(value.encode("utf8"))>1024*1024:
                self.msg.set("正文含空字符或超过 1 MB，请精简后再试。")
                return False
            if value!=text.replace("\r\n","\n").replace("\r","\n"):
                text=value
                data=value.encode("utf8")
            return True
        if image:
            from PIL import Image,ImageTk
            import io
            with Image.open(io.BytesIO(data)) as img:
                width,height=img.size
                img.thumbnail((470,180))
                self.thumb=ImageTk.PhotoImage(img,master=self.root)
            preview=ttk.Label(self.main,image=self.thumb,cursor="hand2")
            preview.pack()
            preview.bind("<Button-1>",lambda _:inspect_image(self.root,data))
            ttk.Button(self.main,text=f"查看原图  ·  {width} × {height}",command=lambda:inspect_image(self.root,data)).pack()
        def save(parent="",favorite=None,*,review=False,selected=None):
            if not snapshot():return
            def done(result):
                if review:return self.collection_review(result,data,image)
                self.page("已保存到思源")
                self.label("文档 ID   "+result["id"])
                self.button(self.row(),"完成",self.close,True)
                self._schedule_auto_close(2300)
            submit(parent,done,favorite,review=review,selected=selected)
        row=self.row()
        self.button(row,"新建收藏",save,True)
        def back():self.collect(c,mode,data)
        self.button(row,"追加到文档…",lambda:snapshot() and self.pick(c,lambda d:save(d["id"],selected=d),"追加到已有文档",back))
        cancel_button=self.button(row,"取消",self.close)
        def remember(doc):
            if not snapshot(required=False):return
            def refreshed(_):
                self.collect(c,mode,data)
                self.msg.set("已更新常用文档，本次内容尚未提交。")
            self.run(lambda:c.remember(doc),refreshed)
        target=c.favorite
        if target:self.label("常用文档  ·  "+target["path"])
        row=self.row()
        if target:
            self.button(row,"追加到常用文档",lambda:save(target["id"],target))
            self.button(row,"忘记",lambda:remember(None))
        self.button(row,"更换常用文档…" if target else "设置常用文档…",
                    lambda:snapshot(required=False) and self.pick(c,remember,"设为常用文档（仅记住位置）",back))
        export_button=self.button(cancel_button.master,"新建并导出…",lambda:save(review=True))
        export_button.pack_configure(before=cancel_button)
        def local_copy():
            if image:return keep_copy()
            draft=self.draft_value()
            if not draft.strip():
                self.msg.set("请填写要另存的正文。")
                return
            self.save_collection_copy(draft.encode("utf8"),False)
        self.button(row,"另存副本",local_copy)

    def start(self,mode,data=b"",url=""):
        from ui_theme import component_missing, ensure_component
        if (mode in ("image","quick_image","capture_translate","capture_doc","browserclip","webclip")
                or mode.startswith("video=")) and component_missing("image"):
            self.page("需要图片处理组件")
            self.label("当前内容暂留在此窗口。安装后继续，关闭窗口即取消。")
            def resume():
                if ensure_component(self,"image"):
                    self.start(mode,data,url)
            row=self.row()
            self.button(row,"安装或导入…",resume,True)
            self.button(row,"关闭",self.close)
            return
        if mode=="edit_selection":
            return edit_selection(self,data.decode("utf8"))
        self.collection_source={"capture":"截图选区","history":"剪贴历史","clipboard":"剪贴板","selection":"选中文字","pin":"贴图"}.get(
            os.environ.pop("FLOWDECK_COLLECTION_SOURCE",""),"剪贴板")
        origin=os.environ.pop("FLOWDECK_SOURCE_VIEW","")
        if mode=="browser_selection":
            import webclip_ui
            self.page("读取网页选区")
            self.label("只读取选中的网页正文，不修改网页。")
            self.button(self.row(),"关闭",self.close)
            return self.run(lambda:webclip_ui.read_browser(origin,plain=True),
                            lambda body:edit_selection(self,body,browser=True))
        if mode in ("word_selection","excel_selection","ppt_selection"):
            import office_current
            name,reader={"word_selection":("Word",office_current.WordSelection),
                         "excel_selection":("Excel",office_current.ExcelSelection),
                         "ppt_selection":("PowerPoint",office_current.SlideSelection)}[mode]
            try:
                selection=reader(origin)
            except Exception as exc:
                self.root.title(f"FlowDeck   ·   {name} 选区")
                self.section.configure(text=f"FLOWDECK    /    {name}")
                self.page("未读取选区")
                self.label(str(exc) if isinstance(exc,sy.Error) else f"{name} 未响应，请检查选区状态。")
                self.button(self.row(),"关闭",self.close,True)
                return
            return edit_selection(self,selection.original,selection)
        if self.collection_source=="贴图":self.root.attributes("-topmost",True)
        self.selected=[]
        if mode.startswith("video="):
            import video_record
            if not video_record.components()[0]:
                return component_before_use(self,"video",lambda:video_record.present(self,mode[6:]))
            return video_record.present(self,mode[6:])
        if mode.startswith("recorded="):
            import video_record
            return video_record.receipt(self,Path(mode[9:]))
        if mode.startswith("recorded_audio="):
            import app_audio
            return app_audio.recording_receipt(self,mode[15:])
        if mode=="audio_directory":
            import app_audio
            return app_audio.directory_settings(self)
        if mode=="office_current":
            import office_current
            return office_current.present(self,origin)
        if mode=="scan_table":
            import table_ui
            return table_ui.present(self,data)
        if mode=="capture_translate":
            import capture_translate
            return capture_translate.present(self,data)
        if mode=="capture_doc":
            import capture_doc
            return capture_doc.present(self,data)
        if mode in ("save_pin","visuals"):
            import visual_transfer
            return visual_transfer.present(self,data)
        if mode=="doctor":
            import doctor_ui
            return doctor_ui.present(self)
        if mode in ("feishu","display"):
            import desktop_ui
            return desktop_ui.present(self,mode)
        if origin and mode!="browserclip":
            import selection
            self.selected=selection.from_origin(origin,mode)
        if mode=="tree":
            import tree_ui
            return tree_ui.present(self)
        if mode=="rename":
            import rename_ui
            return rename_ui.present(self)
        if mode=="portable":
            import portable_ui
            return portable_ui.present(self)
        if mode.startswith("pdf="):
            import pdf_local
            import importlib.util
            if importlib.util.find_spec("pymupdf") is None:
                return component_before_use(self,"pdf",lambda:pdf_local.present(self,int(mode.split("=")[1])))
            return pdf_local.present(self,int(mode.split("=")[1]))
        if mode=="convert":
            import convert_ui
            return convert_ui.present(self)
        if mode=="translate":
            import document_handoff
            return document_handoff.handoff_ui(self)
        if mode.startswith("layout="):
            import layout_ui
            slot,sep,expected=mode.removeprefix("layout=").partition(":")
            return layout_ui.present(self,int(slot),expected if sep else None)
        if mode=="setup":return self.setup(url)
        if mode in COLLECTION_LIMITS and data:
            error=collection_input_error(mode,data)
            if error:
                self.page("无法预览收藏")
                self.label(error)
                self.button(self.row(),"关闭",self.close,True)
                return
        try:c=sy.Client.from_config()
        except (sy.Error,OSError,ValueError,TypeError):
            kind=mode.removeprefix("quick_")
            if kind in ("text","image") and data:
                self.setup(resume=(kind,data))
                self.msg.set("本次内容暂留在当前窗口。连接后可预览，确认前不会上传。关闭窗口即放弃本次收藏。")
            elif mode=="export":
                self.setup(resume=("export",None))
                self.msg.set("保存连接后可继续选择要导出的文档。")
            else:
                self.setup()
                self.msg.set("请先设置思源连接，然后重新打开该功能。本次内容不会自动上传。")
            return
        if mode=="import":
            import note_import
            return note_import.present(self,c)
        if mode=="browserclip":
            import webclip_ui
            return webclip_ui.present(self,c,origin)
        if mode=="webclip":
            import webclip_ui
            return webclip_ui.present(self,c)
        if mode=="note_search":
            import note_search
            return note_search.present(self,c)
        if mode=="more_export":
            import note_export
            return note_export.present(self,c)
        if mode in ("quick_text","quick_image") and data:
            return self.collect(c,mode[6:],data,True)
        if mode=="export":self.export(c)
        elif mode in ("text","image") and data:self.collect(c,mode,data)
        else:self.setup()

def edit_selection(ui,original,office=None,*,browser=False):
    original=original.replace("\r\n","\n").replace("\r","\n")
    ui.root.title("FlowDeck   ·   选中文字")
    ui.section.configure(text="FLOWDECK    /    本机文字处理")
    address=getattr(office,"address",None)
    ui.page("翻译网页选中文字" if browser else
            "翻译或编辑选中文字" if not address else "编辑 Excel 文本   "+address)
    def editor(value):
        box=tk.Text(ui.main,width=58,height=6,wrap="word",font=("Microsoft YaHei UI",11),
                    padx=10,pady=8,relief="flat",bg=tone("#f1f5fb"),fg=tone("#203552"),undo=True,
                    exportselection=False,selectbackground=tone("#bee7dc"))
        box.pack(fill="x")
        box.insert("1.0",value)
        box.edit_reset()
        return box
    ui.label("原文   ·   仅处理本次选区")
    source=editor(original)
    source.configure(state="disabled")
    tools=ui.row()
    ui.label("结果   ·   可以修改和复制，不会写入网页" if browser else "替换预览   ·   可以直接修改，回填为纯文本")
    draft=editor(original)
    def current():return draft.get("1.0","end-1c")
    def translated(value):
        draft.replace("1.0","end-1c",value)
        draft.see("1.0")
    def translate(target):
        before=current()
        def task():
            import harness,local_translate
            try:
                return local_translate.translate([dict(id="selection",text=original)],target,threading.Event())[0]["text"]
            except harness.Failure as exc:raise sy.Error(str(exc)) from None
        def finish(value):
            if before!=current():
                ui.msg.set("预览已手动修改，保留你的版本。")
                return
            translated(value)
            ui.msg.set("已离线翻译，可修改后复制。" if browser else "已离线翻译，请核对后再替换。")
        ui.run(task,finish)
    ui.button(tools,"译为中文",lambda:translate("zh"))
    ui.button(tools,"译为英文",lambda:translate("en"))
    ui.button(tools,"恢复原文",lambda:translated(original))
    def improve():
        from ui_theme import ensure_component
        if not ensure_component(ui, "xml"):return
        import translate_ui
        translate_ui.edit_draft(ui,current,translated)
    ui.button(tools,"AI 校对 / 改写",improve)
    def arrange():
        from text_flow import Editor
        Editor(ui.root,current,translated)
    ui.button(tools,"文本流程",arrange)
    fit=None
    if getattr(office,"can_fit",False):
        fit=tk.BooleanVar(master=ui.root,value=True)
        ttk.Checkbutton(ui.main,text="固定原框大小，必要时缩小字号（最低 10 磅，关闭自动增高）",
                        variable=fit).pack(anchor="w")
    row=ui.row()
    query=ttk.Entry(row,width=18)
    query.pack(side="left",padx=(0,8))
    def find(event=None):
        key=query.get()
        if not key:return
        start=draft.index("sel.last") if draft.tag_ranges("sel") else "1.0"
        size=tk.IntVar(master=ui.root)
        pos=draft.search(key,start,exact=True,count=size)
        draft.tag_remove("sel","1.0","end")
        if not pos:
            ui.msg.set("预览里没有找到这段文字。")
            return
        draft.tag_add("sel",pos,f"{pos}+{size.get()}c")
        draft.see(pos)
        draft.focus_set()
        ui.msg.set("可直接输入以修改选中的文字。")
    ui.button(row,"查找下一个",find)
    query.bind("<Return>",find)
    if browser:
        def copy_result():
            value=current()
            if not value.strip() or "\0" in value:
                ui.msg.set("没有可复制的文字。")
                return
            try:
                ui.root.clipboard_clear()
                ui.root.clipboard_append(value)
            except tk.TclError:
                ui.msg.set("剪贴板正忙，请重试。")
                return
            ui.msg.set("已复制结果。")
        ui.button(row,"关闭",ui.close)
        ui.button(row,"复制结果",copy_result,True)
        ui.root.bind("<Escape>",lambda _:ui.close())
        ui.msg.set("离线翻译只处理选中文字，不附带网址。")
        return
    def apply():
        text=current()
        if text==original:
            ui.msg.set("文字没有变化。")
            return
        if not text.strip() or "\0" in text or len(text.encode("utf-16-le"))>131070:
            ui.msg.set("预览为空或过长，请调整后再替换。")
            return
        if office is not None:
            if fit is not None:office.fit=fit.get()
            try:office.replace(text)
            except sy.Error as exc:
                ui.msg.set(str(exc))
                return
            except Exception:
                ui.msg.set("无法核对原窗口状态，请重新选择原文。")
                return
            if getattr(office,"layout_notice",""):
                ui.page("已替换 PowerPoint 文字")
                ui.label(office.layout_notice)
                ui.label("可在 PowerPoint 中按 Ctrl+Z 撤销本次替换。")
                ui.button(ui.row(),"完成",ui.close,True)
                return
            if address:
                ui.page("已替换 "+address)
                if getattr(office,"font_notice",""):ui.label(office.font_notice)
                ui.label("工作簿未由 FlowDeck 保存。关闭此窗口后无法在这里恢复原文。")
                def restore():
                    try:office.restore()
                    except sy.Error as exc:ui.msg.set(str(exc))
                    except Exception:ui.msg.set("无法确认 Excel 状态，请检查原单元格。")
                    else:
                        if getattr(office,"font_notice",""):
                            ui.page("已恢复原文")
                            ui.label(office.font_notice)
                            ui.button(ui.row(),"完成",ui.close,True)
                        else:ui.close()
                bar=ui.row()
                ui.button(bar,"恢复原文",restore)
                ui.button(bar,"完成",ui.close,True)
                return
        else:
            ui.replacement=text
        ui.close()
    ui.button(row,"取消",ui.close)
    ui.button(row,"确认替换",apply,True)
    ui.root.bind("<Escape>",lambda _:ui.close())
    if address:
        ui.msg.set("改写片段沿用首字样式，增删行可能影响格式。Excel 撤销记录可能清空，请在此窗口恢复原文。")
    elif office:
        ui.msg.set(getattr(office,"hint","仅替换 Word 正文选区，混合格式可能改变。可在 Word 中撤销，不自动保存。"))
    else:ui.msg.set("翻译使用本地模型，不上传原文。取消会保留原选区内容。")


def reading_theme(ui):
    import sharehtml
    row=ui.row()
    ttk.Label(row,text="网页主题").pack(side="left",padx=(0,10))
    box=ttk.Combobox(row,state="readonly",values=sharehtml.THEMES,width=12)
    box.current(0)
    box.pack(side="left")
    return box

def clear_share_preview(ui):
    # A previous browser tab can keep its own rendered copy after the file is gone.
    folder=vars(ui).get("share_preview_dir")
    if folder is not None:
        try:folder.cleanup()
        except OSError:
            ui.msg.set("旧预览文件仍被占用。请关闭旧标签页，再次预览或关闭本窗口以重试清理。")
            return False
        ui.share_preview_dir=None
    return True

def publish(path,html):
    write_copy(path,html.encode("utf-8"),".html")

def write_copy(path,data,suffix):
    if path.suffix.lower()!=suffix or ":" in path.name:raise sy.Error(f"请选择 {suffix} 文件")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage=Path(tmp)/("copy"+suffix)
        stage.write_bytes(data)
        # Windows rename refuses to replace a destination created while rendering.
        if path.exists():raise FileExistsError
        stage.rename(path)

COLLECTION_LIMITS = {"text": 1024**2, "quick_text": 1024**2,
                     "image": 16 * 1024**2, "quick_image": 16 * 1024**2}


def collection_input_error(mode, data):
    if len(data) > COLLECTION_LIMITS[mode]:
        return "文字限 1 MiB，请缩短选区后再收藏。" if mode.endswith("text") else "图片限 16 MiB，请缩小选区后再收藏。"
    if mode.endswith("text"):
        try:
            text = data.decode("utf8")
        except UnicodeDecodeError:
            return "这段文字无法读取，请重新复制后再收藏。"
        if "\0" in text:
            return "文字包含空字符，请检查选区后再收藏。"
    else:
        import io
        try:
            from PIL import Image
        except ImportError:
            return "图片预览需要 Pillow，请恢复便携包组件后再试。"
        try:
            with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "GIF")) as image:
                image.verify()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            return "无法读取这张图片。请重新截图或复制 PNG、JPEG 或 GIF。"
    return None


def read_input(mode,arg,stream):
    if mode=="edit_selection":
        if arg.startswith("--selection-bytes="):
            size=int(arg.split("=",1)[1])
            if not 0<size<=262144:raise ValueError("无效选区")
            data=stream.read(size)
            if len(data)!=size:raise ValueError("选区接收不完整")
            return data
        data=stream.read(262145)
        if not 0<len(data)<=262144:raise ValueError("无效选区")
        return data
    if mode in ("capture_doc","capture_translate"):
        return stream.read(80*1024*1024+1)
    if mode=="scan_table" and arg.startswith("--image-bytes="):
        size=int(arg.split("=",1)[1])
        if not 0<size<=80*1024*1024:
            raise ValueError("图片长度无效")
        data=stream.read(size)
        if len(data)!=size:
            raise ValueError("图片接收不完整")
        return data
    if mode in COLLECTION_LIMITS:
        return stream.read(COLLECTION_LIMITS[mode]+1)
    return stream.read() if mode in ("save_pin","scan_table") else b""


if __name__=="__main__":
    ui=Window()
    mode=sys.argv[1] if len(sys.argv)>1 else "setup"
    arg=sys.argv[2] if len(sys.argv)>2 else ""
    data=read_input(mode,arg,sys.stdin.buffer)
    ui.start(mode,data,arg)
    del data
    ui.root.mainloop()
    if mode in ("feishu","display") and hasattr(ui,"desktop_exit"):
        sys.exit(ui.desktop_exit)
    if mode=="edit_selection" and arg.startswith("--selection-bytes="):
        sys.stdout.buffer.write(b"FD-END\n")
    if mode=="edit_selection" and getattr(ui,"replacement",None):
        payload=ui.replacement.encode("utf8")
        sys.stdout.buffer.write(b"FD-APPLY\n"+len(payload).to_bytes(4,"little")+payload)
    if mode in ("visuals","capture_translate") and getattr(ui,"restored_pin",None):
        sys.stdout.buffer.write(ui.restored_pin)
    elif mode=="capture_translate" and getattr(ui,"translated_capture",None):
        sys.stdout.buffer.write(ui.translated_capture)
