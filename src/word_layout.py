"""Plain formatting values for OCR exports. Never copy template package parts."""
import math
from pathlib import Path
import re
from zipfile import ZipFile

DEFAULT=dict(font="宋体",latin="Calibri",size=11,spacing=1.25,width=210,height=297,
             top=25,bottom=25,left=25,right=25)
FIELDS=(("font","中文字体"),("latin","西文字体"),("size","字号（磅）"),("spacing","行距（倍）"),
        ("width","纸宽（毫米）"),("height","纸高（毫米）"),("top","上边距"),("bottom","下边距"),
        ("left","左边距"),("right","右边距"))


def validate(data):
    if not isinstance(data,dict) or data.keys()!=DEFAULT.keys():
        raise ValueError("模板字段不完整。")
    values={}
    for key,label in FIELDS:
        raw=data[key]
        if key in ("font","latin"):
            if not isinstance(raw,str) or not re.fullmatch(r"[\w .()+-]{1,64}",raw.strip()):
                raise ValueError(f"请检查{label}名称。")
            values[key]=raw.strip()
            continue
        lo,hi={"size":(8,36),"spacing":(1,3),"width":(100,420),"height":(100,420)}.get(key,(5,70))
        try:
            value=float(raw)
        except (TypeError,ValueError,OverflowError):
            value=math.nan
        if type(raw) is bool or not lo<=value<=hi:
            raise ValueError(f"{label}请填写 {lo} 至 {hi} 之间的数值。")
        if key=="size" and value*2!=int(value*2):
            raise ValueError("字号以半磅为单位。")
        values[key]=round(value,2)
    if values["width"]-values["left"]-values["right"]<70 or values["height"]-values["top"]-values["bottom"]<70:
        raise ValueError("页边距过大，请至少保留 70 × 70 毫米正文区域。")
    return values


def read_sample(path):
    from lxml import etree
    path=Path(path)
    w="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    if path.suffix.lower()!=".docx" or path.stat().st_size>64*1024**2:
        raise ValueError("请选用不超过 64 MB 的 DOCX。")
    values={}
    with ZipFile(path) as z:
        def xml(name):
            if z.namelist().count(name)!=1 or z.getinfo(name).file_size>12*1024**2:
                raise ValueError("范本文档结构异常或正文过大。")
            root=etree.fromstring(z.read(name),etree.XMLParser(resolve_entities=False,load_dtd=False,no_network=True))
            if root.getroottree().docinfo.doctype:
                raise ValueError("范本包含不支持的 XML 声明。")
            return root
        styles=xml("word/styles.xml")
        main=xml("word/document.xml")
    normal=next((s for s in styles.findall(w+"style") if s.get(w+"type")=="paragraph"
                 and s.get(w+"default") in ("1","true","on")),None)
    if normal is None:
        normal=styles.find(f"{w}style[@{w}styleId='Normal']")
    if normal is not None:
        fonts=normal.find(w+"rPr/"+w+"rFonts")
        if fonts is not None:
            for key,attr in (("font","eastAsia"),("latin","ascii")):
                if fonts.get(w+attr):
                    values[key]=fonts.get(w+attr)
        size=normal.find(w+"rPr/"+w+"sz")
        if size is not None:
            values["size"]=float(size.get(w+"val"))/2
        space=normal.find(w+"pPr/"+w+"spacing")
        if space is not None and space.get(w+"lineRule","auto")=="auto" and space.get(w+"line"):
            values["spacing"]=float(space.get(w+"line"))/240
    section=main.find(w+"body/"+w+"sectPr")
    if section is not None:
        for tag,keys in (("pgSz",{"width":"w","height":"h"}),("pgMar",{k:k for k in ("left","right","top","bottom")})):
            item=section.find(w+tag)
            if item is not None:
                for key,attr in keys.items():
                    if item.get(w+attr):
                        values[key]=round(float(item.get(w+attr))*25.4/1440,1)
    if not values:
        raise ValueError("没有找到可用的样式或页面设置。")
    return validate({**DEFAULT,**values}),[label for k,label in FIELDS if k not in values]


def apply(doc,layout):
    from docx.shared import Mm,Pt
    from docx.oxml.ns import qn
    data=validate(layout)
    section=doc.sections[0]
    if data["width"]>data["height"]:
        from docx.enum.section import WD_ORIENT
        section.orientation=WD_ORIENT.LANDSCAPE
    section.page_width=Mm(data["width"])
    section.page_height=Mm(data["height"])
    for side in ("top","bottom","left","right"):
        setattr(section,side+"_margin",Mm(data[side]))
    for name in ("Normal","Heading 2"):
        style=doc.styles[name]
        style.font.name=data["latin"]
        style.font.size=Pt(data["size"]+(2 if name=="Heading 2" else 0))
        fonts=style.element.rPr.rFonts
        for attr in ("asciiTheme","hAnsiTheme","eastAsiaTheme"):
            fonts.attrib.pop(qn("w:"+attr),None)
        fonts.set(qn("w:eastAsia"),data["font"])
        style.paragraph_format.line_spacing=data["spacing"]
    return min(88.9,data["width"]-data["left"]-data["right"])


def edit(parent,initial,done):
    import tkinter as tk
    from tkinter import ttk,filedialog
    from ui_theme import tone
    from tkinter.font import families
    dlg=tk.Toplevel(parent)
    dlg.title("扫描件转 Word · 排版模板")
    dlg.transient(parent)
    frame=ttk.Frame(dlg,padding=18)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="批量应用于本窗口的图片和 PDF。页边距单位为毫米。").grid(row=0,column=0,columnspan=4,sticky="w")
    fonts=sorted(f for f in families(parent) if not f.startswith("@"))
    entries={}
    for i,(key,label) in enumerate(FIELDS):
        r,c=1+i//2,2*(i%2)
        ttk.Label(frame,text=label).grid(row=r,column=c,sticky="w",pady=5,padx=5)
        var=entries[key]=tk.StringVar(dlg,str((initial or DEFAULT)[key]))
        box=(ttk.Combobox(frame,textvariable=var,values=fonts,width=18) if i<2
             else ttk.Entry(frame,textvariable=var,width=20))
        box.grid(row=r,column=c+1,sticky="ew",pady=5,padx=5)
    msg=tk.StringVar(dlg,"可从 DOCX 读取默认正文样式和最后一节的纸张、边距。不会复制正文。")
    ttk.Label(frame,textvariable=msg,wraplength=490,foreground=tone("#476785")).grid(row=6,column=0,columnspan=4,sticky="w",pady=8)
    def load():
        path=filedialog.askopenfilename(parent=dlg,filetypes=[("Word 范本","*.docx")])
        if not path:return
        try:
            data,missing=read_sample(path)
        except ValueError as exc:
            msg.set(str(exc) if str(exc).startswith(("请","范本","没有","字号","页边距")) else "范本中的样式超出支持范围，请手动设置。")
            return
        except Exception:
            msg.set("未能读取范本，请使用可直接打开的标准 DOCX。")
            return
        for key,var in entries.items():var.set(str(data[key]))
        msg.set("已读取范本。"+("以下项目采用默认值，请核对 "+ "、".join(missing) if missing else "请核对后应用。"))
    def finish(data):
        dlg.destroy()
        done(data)
    def save():
        try:data=validate({k:v.get() for k,v in entries.items()})
        except ValueError as exc:
            msg.set(str(exc))
            return
        finish(data)
    buttons=ttk.Frame(frame)
    buttons.grid(row=7,column=0,columnspan=4,sticky="ew")
    ttk.Button(buttons,text="读取 DOCX…",command=load).pack(side="left")
    ttk.Button(buttons,text="恢复自动",command=lambda:finish(None)).pack(side="left",padx=6)
    ttk.Button(buttons,text="应用",command=save,style="Go.TButton").pack(side="right")
    ttk.Button(buttons,text="取消",command=dlg.destroy).pack(side="right",padx=6)
    dlg.bind("<Escape>",lambda _:dlg.destroy())
    dlg.grab_set()
    return dlg
