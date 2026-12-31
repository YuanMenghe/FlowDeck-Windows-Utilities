"""Export the rendered screenshot through the existing local scan pipeline."""
from io import BytesIO
from pathlib import Path
import threading
from tkinter import filedialog,ttk
import convert_local
import siyuan as sy

FORMATS={
    ".docx":"Word · 可编辑正文和表格",
    ".md":"Markdown · 正文和配图目录",
    ".html":"HTML · 单文件图文对照",
    ".pptx":"PowerPoint · 图片和文字",
    ".epub":"EPUB · 电子书",
    ".mobi":"MOBI · 电子书",
    ".pdf":"PDF · 只保留截图",
}

def preview(data):
    from PIL import Image
    if len(data)>80*1024*1024:
        raise ValueError
    with Image.open(BytesIO(data),formats=["PNG"]) as im:
        if im.width*im.height>16_000_000:
            raise ValueError
        size=im.size
        im.thumbnail((490,175))
        return im.copy(),size

def export(data,target,cancel):
    if target.suffix.lower() not in FORMATS:
        raise sy.Error("请选择列表中的文档格式。")
    try:
        return convert_local.convert(Path("截图.png"),target,cancel,capture_png=data)
    except InterruptedError:
        raise sy.Error("已取消，截图仍可重新导出。") from None
    except FileExistsError:
        raise sy.Error("文件或配图目录已存在，请换一个名称。") from None
    except (RuntimeError,ValueError,TimeoutError) as exc:
        raise sy.Error(str(exc)) from None

def present(ui,data):
    ui.root.title("FlowDeck   ·   截图转文档")
    ui.section.configure(text="FLOWDECK    /    截图")
    ui.page("截图转文档")
    try:
        from PIL import ImageTk
        image,(width,height)=preview(data)
    except (ImportError,OSError,ValueError):
        ui.msg.set("无法读取截图，请缩小选区或检查图像组件。")
        return
    photo=ImageTk.PhotoImage(image,master=ui.root)
    thumb=ttk.Label(ui.main,image=photo)
    thumb.image=photo
    thumb.pack()
    ui.label(f"{width} × {height} 像素  ·  本机识别，包含当前选区和已完成的批注")
    support=convert_local.requirements(".png")
    from ui_theme import offer_office, component_missing
    if component_missing("office"):
        offer_office(ui, ui.row(), lambda:present(ui,data))
    formats=[ext for ext in FORMATS if ext in support and not support[ext]]
    if not formats:
        ui.label("未检测到完整识别组件，请使用 OCR 版或离线整合版。")
        ui.button(ui.row(),"关闭",ui.close)
        return
    choice=ttk.Combobox(ui.main,state="readonly",values=[FORMATS[e] for e in formats])
    choice.current(0)
    choice.pack(fill="x",pady=6)
    if ".md" not in formats:
        ui.label("如需可编辑文字，请使用 OCR 版或离线整合版。")
    ui.label("成品含截图，请核对敏感信息及识别出的数字。Markdown 配图目录需一起保留。")
    bar=ui.row()
    cancel=threading.Event()
    def save():
        ext=formats[choice.current()]
        name=filedialog.asksaveasfilename(parent=ui.root,title="保存截图文档",initialfile="截图"+ext,
            defaultextension=ext,filetypes=[(FORMATS[ext],"*"+ext)],confirmoverwrite=False)
        if not name:return
        target=Path(name)
        if target.suffix.lower()!=ext:
            ui.msg.set("请使用 "+ext+" 扩展名。")
            return
        cancel.clear()
        def done(path):
            ui.msg.set("已保存到 "+str(path))
        ui.run(lambda:export(data,target,cancel),done)
        if ui.busy:
            choice.configure(state="disabled")
            stop_button.pack(side="left")
            def reset():
                if ui.busy:ui.root.after(100,reset)
                else:
                    choice.configure(state="readonly")
                    stop_button.pack_forget()
            reset()
    ui.button(bar,"另存为…",save,True)
    ui.button(bar,"关闭",ui.close)
    def stop():
        if ui.busy:
            cancel.set()
            ui.msg.set("正在取消…")
    stop_button=ttk.Button(bar,text="停止转换",command=stop)
