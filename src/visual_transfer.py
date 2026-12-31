"""Only user-selected files or a single live pin enter this archive."""
import io,math,os,struct,tempfile
from pathlib import Path
from ui_theme import tone
from tkinter import filedialog,messagebox
from private_history import cipher,Error

LIMIT=(64<<20)+30
PIN=b"FDPIN001"
SHOTS=b"FDSHOT01"
HEADER=struct.Struct("<4sIIiidBB")

def pin_info(raw):
    if len(raw)<HEADER.size:raise Error("贴图数据不完整。")
    tag,w,h,x,y,z,a,lock=HEADER.unpack_from(raw)
    if (tag!=b"FDP1" or not 1<=w<=32767 or not 1<=h<=32767 or not 0<z<=16
            or not math.isfinite(z) or a<32 or lock>1 or len(raw)!=HEADER.size+w*h*4 or len(raw)>LIMIT):
        raise Error("无效贴图。")
    return f"{w} × {h}  ·  位置 ({x}, {y})  ·  缩放 {z:.0%}  ·  不透明度 {a/255:.0%}"+("  ·  已锁定" if lock else "")

def write_package(target,password,kind,data):
    if len(password.strip())<12:raise Error("请使用至少 12 个字符的独立口令。")
    if os.path.lexists(target):raise FileExistsError
    if not 0<len(data)<=LIMIT:raise Error("请分批导出，每包最多 64 MiB。")
    salt,nonce=os.urandom(16),os.urandom(12)
    key=cipher(password,salt)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        path=Path(tmp)/"encrypted"
        with path.open("xb") as f:
            f.write(kind+salt+nonce)
            f.write(key.encrypt(nonce,data,kind))
        path.rename(target)

def read_package(source,password,kind):
    with source.open("rb") as f:
        if f.read(8)!=kind:raise Error("迁移包类型不匹配。")
        salt,nonce=f.read(16),f.read(12)
        encrypted=f.read(LIMIT+17)
    if not 16<len(encrypted)<=LIMIT+16:raise Error("迁移包不完整或过大。")
    key=cipher(password,salt)
    from cryptography.exceptions import InvalidTag
    try:return key.decrypt(nonce,encrypted,kind)
    except InvalidTag:raise Error("口令不正确或迁移包已损坏。") from None

def image_info(data):
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data),formats=("PNG","BMP","JPEG")) as im:
            ext={"PNG":"png","BMP":"bmp","JPEG":"jpg"}.get(im.format)
            if not ext or im.width*im.height>32_000_000 or getattr(im,"n_frames",1)!=1:
                raise Error("仅支持单帧 PNG、BMP 和 JPEG，单图上限 3200 万像素。")
            size=im.size
            im.verify()
        # verify() alone accepts truncated JPEG and BMP pixel streams.
        with Image.open(io.BytesIO(data),formats=("PNG","BMP","JPEG")) as im:
            im.load()
        return ext,size
    except ImportError:raise Error("截图迁移需要 Pillow。") from None
    except (OSError,ValueError,SyntaxError):raise Error("图片无法读取。") from None

def export_files(files,target,password):
    if not 1<=len(files)<=200:raise Error("请选 1 至 200 张截图。")
    buf=io.BytesIO()
    for path in files:
        if not path.is_file() or path.is_symlink():raise Error("请只选择普通图片文件。")
        with path.open("rb") as f:data=f.read(LIMIT-buf.tell()+1)
        if buf.tell()+len(data)+4>LIMIT:raise Error("请分批导出，每包最多 64 MiB。")
        image_info(data)
        buf.write(struct.pack("<I",len(data)))
        buf.write(data)
    write_package(target,password,SHOTS,buf.getvalue())
    return len(files)

def _publish_images(folder,target):
    import time
    # A scanner may briefly hold a handle to a newly written file.
    for delay in (0,.05,.15,.35,.65):
        if delay:time.sleep(delay)
        if os.path.lexists(target):raise FileExistsError(target)
        try:
            folder.rename(target)
            return
        except PermissionError as exc:
            if getattr(exc,"winerror",None) not in (5,32,33) or delay==.65:
                raise

def inspect_shots(source,password):
    raw=read_package(source,password,SHOTS)
    view=memoryview(raw)
    images=[]
    pos=0
    while pos<len(raw):
        if pos+4>len(raw) or len(images)>=200:raise Error("截图包结构异常。")
        n=struct.unpack_from("<I",raw,pos)[0]
        pos+=4
        if not n or n>len(raw)-pos:raise Error("截图不完整。")
        data=view[pos:pos+n]
        ext,(width,height)=image_info(data)
        images.append((ext,width,height,data))
        pos+=n
    if not images:raise Error("没有可恢复的截图。")
    return tuple(images)


def restore_selected(images,target,selected):
    if os.path.lexists(target):raise FileExistsError
    if not selected or any(type(i)!=int or not 0<=i<len(images) for i in selected):
        raise Error("请先选择需要恢复的截图。")
    indices=sorted(set(selected))
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder=Path(tmp)/"images"
        folder.mkdir()
        for i in indices:
            ext,_,_,data=images[i]
            if ext not in ("png","bmp","jpg"):raise Error("截图格式无效。")
            (folder/f"截图-{i+1:03}.{ext}").write_bytes(data)
        _publish_images(folder,target)
    return len(indices)


def restore_files(source,target,password):
    if os.path.lexists(target):raise FileExistsError
    images=inspect_shots(source,password)
    return restore_selected(images,target,range(len(images)))


def restore_to_folder(images,folder,stem,chosen):
    for number in range(1,1001):
        suffix="" if number==1 else f" ({number})"
        target=folder/(stem+"-截图"+suffix)
        if not os.path.lexists(target):
            return restore_selected(images,target,chosen),target
    raise Error("同名文件夹过多，请选择其他恢复位置。")


def choose_shots(ui,source,images):
    import tkinter as tk
    from tkinter import ttk
    ui.page("选择要恢复的截图")
    ui.label("单击选择或取消。只恢复选中项，保留原编号和图片元数据。预览不会写入文件。")
    row=ui.row()
    listing=tk.Listbox(row,selectmode="multiple",exportselection=False,height=10,width=32,
                       bg=tone("#f4f8fc"),relief="flat",selectbackground=tone("#cdeae4"),selectforeground=tone("#183f45"))
    scroll=ttk.Scrollbar(row,command=listing.yview)
    listing.configure(yscrollcommand=scroll.set)
    listing.pack(side="left",fill="both",expand=True)
    scroll.pack(side="left",fill="y")
    for i,(ext,w,h,data) in enumerate(images,1):
        listing.insert("end",f"  {i:03}   {ext.upper()}   {w} × {h}   {max(1,len(data)//1024)} KB")
    pane=ttk.Label(row,text="预览已隐藏",anchor="center",width=24)
    pane.pack(side="left",padx=8)
    visible=tk.BooleanVar(ui.root,False)
    def update(event=None):
        if not listing.winfo_exists() or ui.busy:return
        chosen=listing.curselection()
        ui.msg.set(f"已选 {len(chosen)} / {len(images)} 张")
        pane.configure(image="",text="预览已隐藏" if not visible.get() else "请选择一张截图")
        pane.photo=None
        if not visible.get() or not chosen:return
        from PIL import Image,ImageOps
        i=listing.index("active")
        if i not in chosen:i=chosen[-1]
        with Image.open(io.BytesIO(images[i][3])) as im:
            im.thumbnail((172,142))
            buf=io.BytesIO()
            ImageOps.exif_transpose(im).convert("RGBA").save(buf,"PNG")
        pane.photo=tk.PhotoImage(master=ui.root,data=buf.getvalue())
        pane.configure(image=pane.photo,text=f"第 {i+1} 张",compound="top")
    def select(all_items):
        (listing.selection_set if all_items else listing.selection_clear)(0,"end")
        update()
    def finish(count,target):
        present(ui,None)
        ui.msg.set(f"已恢复 {count} 张至 {target}")
    def save():
        chosen=listing.curselection()
        if not chosen:ui.msg.set("请先选择需要恢复的截图。");return
        folder=filedialog.askdirectory(parent=ui.root,title="选择位置，将新建截图子目录",mustexist=True)
        if not folder:return
        ui.run(lambda:restore_to_folder(images,Path(folder),source.stem,chosen),
               lambda result:finish(*result),locked=(listing,))
    listing.bind("<<ListboxSelect>>",lambda _:listing.after_idle(update))
    listing.bind("<ButtonPress-1>",lambda e:listing.activate(listing.nearest(e.y)))
    bar=ui.row()
    ui.button(bar,"全选",lambda:select(True))
    ui.button(bar,"清空选择",lambda:select(False))
    box=ttk.Checkbutton(bar,text="显示缩略图",variable=visible,command=update)
    box.pack(side="left")
    ui.buttons.append(box)
    row=ui.row()
    ui.button(row,"恢复所选截图…",save,True)
    ui.button(row,"取消",lambda:present(ui,None))
    update()

def present(ui,payload):
    ui.root.title("FlowDeck · 私人图片迁移")
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    私人图片")
    ui.page("加密迁移这张贴图" if payload else "迁移截图与贴图")
    if payload:
        ui.label(pin_info(payload))
        ui.label("只导出当前贴图，恢复时关闭鼠标穿透。")
    else:
        ui.label("手选 PNG、BMP 或 JPEG，每包最多 200 张、64 MiB。保留原图字节及元数据，恢复时按序命名。")
        ui.label("导出贴图请右键目标贴图。恢复后位置会调整到可用屏幕内。")
    ui.label("独立口令（导出至少 12 个字符，遗失无法恢复）")
    password=ui.entry(hide=True)
    ui.label("重复口令（仅导出需要）")
    repeat=ui.entry(hide=True)
    def run(kind,export):
        from ui_theme import ensure_component
        if not ensure_component(ui, "private"):return
        if kind==SHOTS and not ensure_component(ui, "image"):return
        secret=password.get()
        if not secret or (export and (secret!=repeat.get() or len(secret.strip())<12)):
            ui.msg.set("请检查口令。导出需两次相同，至少 12 个字符。");return
        ext=".fdpin" if kind==PIN else ".fdshots"
        opts=dict(parent=ui.root,filetypes=[("加密图片迁移包","*"+ext)])
        if export:
            if not payload:
                files=filedialog.askopenfilenames(parent=ui.root,filetypes=[("截图","*.png *.jpg *.jpeg *.bmp")])
                if not files:return
            path=filedialog.asksaveasfilename(**opts,defaultextension=ext,initialfile="FlowDeck"+ext)
            if not path:return
            def task():
                if payload:
                    write_package(Path(path),secret,PIN,payload)
                    return 1
                return export_files(list(map(Path,files)),Path(path),secret)
        else:
            path=filedialog.askopenfilename(**opts)
            if not path:return
            if kind==PIN:
                def task():
                    data=read_package(Path(path),secret,PIN)
                    return data,pin_info(data)
            else:
                task=lambda:inspect_shots(Path(path),secret)
        for e in (password,repeat):e.delete(0,"end")
        def done(result):
            if export:ui.msg.set(f"已加密保存 {result} 张。")
            elif kind==SHOTS:choose_shots(ui,Path(path),result)
            elif messagebox.askokcancel("显示贴图",result[1]+"\n要在当前屏幕上显示吗？",parent=ui.root):
                ui.restored_pin=result[0]
                ui.close()
        ui.run(task,done)
    row=ui.row()
    ui.button(row,"加密导出贴图" if payload else "选择截图并导出",lambda:run(PIN if payload else SHOTS,True),True)
    if not payload:
        ui.button(row,"恢复截图",lambda:run(SHOTS,False))
        ui.button(row,"恢复贴图",lambda:run(PIN,False))
    ui.button(row,"关闭",ui.close)
