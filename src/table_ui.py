"""Local screenshot to spreadsheet, with a review step before writing."""
from io import BytesIO
from pathlib import Path
from ui_theme import tone
from tkinter import filedialog,ttk
import tempfile
import tkinter as tk
import scan_local
import siyuan as sy

def recognize(data,review=None):
    missing=scan_local.requirements(".png")[".xlsx"]
    if missing:
        raise sy.Error("请使用 OCR 版或离线整合版。当前缺少 "+"、".join(missing))
    from PIL import Image
    try:
        with Image.open(BytesIO(data),formats=["PNG"]) as src:
            if src.width*src.height>16_000_000:
                raise sy.Error("选区过大，请缩小后再试。")
            return scan_local.extract(None,Path("capture.xlsx"),capture=src.convert("RGB"),review=review)
    except sy.Error:
        raise
    except ValueError as exc:
        raise sy.Error("未识别到可用内容，请重新框选清晰的表格。") from exc
    except Exception as exc:
        raise sy.Error("识别失败，请检查本机 OCR 组件与中英文语言包。") from exc

def save(book,target,grids=None,*,break_before=()):
    if target.suffix.lower()!=".xlsx":
        raise sy.Error("请选择 .xlsx 文件。")
    if target.exists() or target.is_symlink():
        raise FileExistsError
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage=Path(tmp)/"table.xlsx"
        count=len(book.worksheets)
        try:
            if grids:
                scan_local.scan_table.continuation_sheets(book,grids,break_before=break_before)
            book.save(stage)
        finally:
            # A failed save must leave only the editable page sheets for retry.
            for extra in book.worksheets[count:]:
                book.remove(extra)
        # Windows rename also refuses a destination created during serialization.
        stage.rename(target)
    return target

class Review:
    """Edit in memory. Keep original OCR values and flags for per-cell reset."""
    def __init__(self,ui,sheet,source,canvas):
        self.ui,self.sheet,self.source,self.canvas=ui,sheet,source,canvas
        self.cells={}
        self.visible=set()
        self.viewport=None
        self.original=source.get("original",{})
        self.active=None
        self.photo=None
        self.crop=None
        self.status=tk.StringVar()
        preview=ui.row()
        ttk.Label(preview,text="原图",foreground=tone("#547384")).pack(side="left",padx=(0,8))
        self.image=ttk.Label(preview,anchor="center")
        self.image.pack(side="left",fill="x",expand=True)
        bar=ui.row()
        ttk.Label(bar,textvariable=self.status,foreground=tone("#215a64")).pack(side="left")
        self.next_btn=ttk.Button(bar,text="下一处待核对",command=self.advance)
        self.next_btn.pack(side="right")
        self.reset_btn=ttk.Button(bar,text="恢复识别值",command=self.restore)
        self.reset_btn.pack(side="right",padx=6)
        self.check_btn=ttk.Button(bar,text="单格复核…",command=self.recheck,state="disabled")
        self.check_btn.pack(side="right")
        line=ui.row()
        self.editor=tk.Text(line,height=2,width=36,wrap="word",font=("Microsoft YaHei UI",10),
                            relief="solid",borderwidth=1,padx=6,pady=3,undo=True)
        self.editor.pack(side="left",fill="x",expand=True)
        self.editor.bind("<Control-Return>",self.confirm)
        self.confirm_btn=ttk.Button(line,text="确认此格",style="Go.TButton",command=self.confirm)
        self.confirm_btn.pack(side="left",padx=(8,0))
        canvas.bind("<Button-1>",self.clicked)
        canvas.bind("<MouseWheel>",lambda e:canvas.yview_scroll(-1 if e.delta>0 else 1,"units"))
        canvas.bind("<Shift-MouseWheel>",lambda e:canvas.xview_scroll(-1 if e.delta>0 else 1,"units"))

    def register(self,cell,right,box,label):
        self.cells[cell.coordinate]=(cell,right,box,label)
        self.original.setdefault(cell.coordinate,(cell.value,cell.fill.patternType is not None,
                                                   cell.comment.text if cell.comment else None))
        if box is not None:
            self.visible.add(cell.coordinate)
            self.canvas.itemconfigure(box,tags=(cell.coordinate,))
            self.canvas.itemconfigure(label,tags=(cell.coordinate,))

    def grid(self,rows,cols,xbar,ybar):
        from openpyxl.cell.cell import MergedCell
        self.rows,self.cols=rows,cols
        self.spans={(s.min_row,s.min_col):(s.max_row,s.max_col) for s in self.sheet.merged_cells.ranges}
        # iter_rows materializes the entire rectangle, even for sparse OCR output.
        for (row,col),cell in sorted(self.sheet._cells.items()):
            if row>1 and not isinstance(cell,MergedCell):
                self.register(cell,self.spans.get((row,col),(row,col))[1],None,None)
        def scroll(bar,start,end):
            bar.set(start,end)
            self.draw()
        self.canvas.configure(scrollregion=(0,0,cols*158,(rows+1)*34),
            xscrollcommand=lambda a,b:scroll(xbar,a,b),yscrollcommand=lambda a,b:scroll(ybar,a,b))
        self.draw()

    def draw(self):
        from openpyxl.utils import get_column_letter
        from openpyxl.cell.cell import MergedCell
        c=self.canvas
        top=max(1,int(c.canvasy(0)//34))
        left=max(1,int(c.canvasx(0)//158))
        bottom=min(self.rows+1,top+10)
        right=min(self.cols,left+6)
        if self.viewport==(top,left):return
        self.viewport=(top,left)
        c.delete("all")
        for key in self.visible:
            cell,end,*_=self.cells[key]
            self.cells[key]=(cell,end,None,None)
        self.visible.clear()
        anchors={(r,col) for r in range(top,bottom+1) for col in range(left,right+1)}
        # Include merged cells whose top-left corner is outside the viewport.
        anchors.update((r,col) for (r,col),(b,e) in self.spans.items()
                       if r<=bottom and col<=right and b>=top and e>=left)
        for r,col in sorted(anchors):
            cell=self.sheet.cell(r,col)
            if isinstance(cell,MergedCell):continue
            b,end=self.spans.get((r,col),(r,col))
            text=get_column_letter(col) if r==1 else str(cell.value or "")
            bg=tone("#edf5f7" if r==1 else "#ffd6cb" if cell.comment else "#fff0c4" if cell.fill.patternType else "white")
            x,y=(col-1)*158,(r-1)*34
            selected=cell.coordinate==self.active
            box=c.create_rectangle(x,y,end*158,b*34,fill=bg,outline=tone("#147669" if selected else "#dce6eb"),width=2 if selected else 1)
            label=c.create_text(x+9,(y+b*34)/2,text=text.replace("\n"," "),anchor="w",fill=tone("#213e52"))
            if c.bbox(label)[2]>end*158-5:
                c.itemconfigure(label,text=text[:8]+"…")
            if r>1:self.register(cell,end,box,label)

    def clicked(self,event):
        c=self.canvas
        x,y=c.canvasx(event.x),c.canvasy(event.y)
        for item in reversed(c.find_overlapping(x,y,x,y)):
            tags=c.gettags(item)
            if tags and tags[0] in self.cells:
                self.select(tags[0])
                return

    def update_status(self):
        self.pending=[k for k,(cell,*_) in self.cells.items() if cell.fill.patternType]
        self.pending.sort(key=lambda k:not self.cells[k][0].comment)
        note=self.cells[self.active][0].comment if self.active else None
        self.status.set(f"{self.active}    本页待核对 {len(self.pending)} 格"+("    "+note.text if note else ""))
        self.next_btn.configure(state="normal" if self.pending else "disabled")

    def recheck(self):
        import cell_review
        return cell_review.present(self)

    def bounds(self,cell,right):
        if "boxes" in self.source:
            area=self.source["boxes"].get((cell.row-2,cell.column-1))
            if not area:return None
            from math import floor,ceil
            width,height=self.source["image"].size
            left,top=max(0,floor(area[0])),max(0,floor(area[1]))
            x,y=min(width,ceil(area[2])),min(height,ceil(area[3]))
            return (left,top,x,y) if x>left and y>top else None
        row,grid=next(((cell.row-start,g) for start,g in self.source.get("locations",[])
                       if start<=cell.row<start+len(g.ys)-1),(-1,None))
        if grid and 0<=row<len(grid.ys)-1 and right<len(grid.xs):
            bottom=next((b for r,c,b,_ in grid.spans if (r,c)==(row,cell.column-1)),row)
            return grid.xs[cell.column-1],grid.ys[row],grid.xs[right],grid.ys[bottom+1]

    def show_source(self,cell,right):
        from PIL import ImageTk
        area=self.bounds(cell,right)
        if area:
            crop=self.source["image"].crop(area)
            self.crop=crop
            self.check_btn.state(["!disabled"])
            scale=min(2,450/crop.width,78/crop.height)
            crop=crop.resize((max(1,int(crop.width*scale)),max(1,int(crop.height*scale))))
            self.photo=ImageTk.PhotoImage(crop,master=self.ui.root)
            self.image.configure(image=self.photo,text="")
        else:
            self.image.configure(image="",text="此格没有可靠的原图定位，请对照原表核对。")
            self.photo=None
            self.crop=None
            self.check_btn.state(["disabled"])

    def select(self,key,force=False):
        if self.ui.busy or (not force and not self.commit()):
            return
        if self.active in self.visible:
            self.canvas.itemconfigure(self.cells[self.active][2],outline=tone("#dce6eb"),width=1)
        self.active=key
        cell,right,box,_=self.cells[key]
        c=self.canvas
        x,y=(cell.column-1)*158,(cell.row-1)*34
        r,b=right*158,self.spans.get((cell.row,cell.column),(cell.row,right))[0]*34
        width,height=map(float,c.cget("scrollregion").split()[2:])
        if x<c.canvasx(0) or r>c.canvasx(int(c.cget("width"))):
            c.xview_moveto(x/width)
        if y<c.canvasy(0) or b>c.canvasy(int(c.cget("height"))):
            c.yview_moveto(y/height)
        self.draw()
        c.itemconfigure(self.cells[key][2],outline=tone("#147669"),width=2)
        self.editor.delete("1.0","end")
        self.editor.insert("1.0",cell.value or "")
        self.editor.edit_reset()
        self.editor.focus_set()
        self.show_source(cell,right)
        self.update_status()

    def commit(self,confirm=False):
        if self.ui.busy:
            return False
        if not self.active:
            return True
        from openpyxl.styles import PatternFill
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
        value=self.editor.get("1.0","end-1c")
        if len(value.encode("utf-16-le"))>65534 or ILLEGAL_CHARACTERS_RE.search(value):
            self.ui.msg.set("单元格过长或含非法控制字符，请修正后继续。")
            return False
        cell,right,box,label=self.cells[self.active]
        if value!=(cell.value or ""):
            cell.value=value or None
            cell.data_type="s"
            cell.fill=PatternFill("solid",fgColor="FFD6CB" if cell.comment else "FFE7A3")
        if confirm:
            cell.fill=PatternFill()
            cell.comment=None
        if box is not None:
            c=self.canvas
            c.itemconfigure(box,fill=tone("#ffd6cb" if cell.comment else "#fff0c4" if cell.fill.patternType else "white"))
            c.itemconfigure(label,text=value.replace("\n"," "))
            if c.bbox(label)[2]>right*158-5:
                c.itemconfigure(label,text=value[:8]+"…")
        self.ui.msg.set("")
        self.update_status()
        return True

    def advance(self):
        if self.commit() and self.pending:
            pos=self.pending.index(self.active)+1 if self.active in self.pending else 0
            self.select(self.pending[pos%len(self.pending)],True)

    def confirm(self,event=None):
        if self.commit(True):
            self.advance()
        return "break"

    def restore(self):
        if self.ui.busy or not self.active:
            return
        from openpyxl.styles import PatternFill
        from openpyxl.comments import Comment
        value,marked,warning=self.original[self.active]
        cell=self.cells[self.active][0]
        cell.value=value
        cell.data_type="s"
        cell.comment=Comment(warning,"FlowDeck") if warning else None
        cell.fill=PatternFill("solid",fgColor="FFD6CB" if warning else "FFE7A3") if marked else PatternFill()
        self.select(self.active,True)
        self.commit()

def page_map(editor):
    """Keep page pixels local. Clicking a mapped region returns to its Excel cell."""
    if not editor.commit():return
    from PIL import Image,ImageTk
    image=editor.source["image"]
    root=editor.ui.root
    dlg=tk.Toplevel(root)
    dlg.title(f"FlowDeck · {editor.sheet.title}原图核对")
    dlg.transient(root)
    width=min(970,max(380,root.winfo_screenwidth()-130))
    height=min(770,max(220,root.winfo_screenheight()-265))
    bar=ttk.Frame(dlg,padding=8)
    bar.pack(fill="x")
    tools=ttk.Frame(dlg,padding=(8,0,8,6))
    tools.pack(fill="x")
    body=ttk.Frame(dlg)
    body.pack(fill="both",expand=True)
    body.columnconfigure(0,weight=1)
    body.rowconfigure(0,weight=1)
    canvas=tk.Canvas(body,width=width,height=height,bg=tone("#edf2f6"),highlightthickness=0)
    canvas.grid(row=0,column=0,sticky="nsew")
    for axis,orient,row,col,sticky in (("x","horizontal",1,0,"ew"),("y","vertical",0,1,"ns")):
        scroll=ttk.Scrollbar(body,orient=orient,command=getattr(canvas,axis+"view"))
        scroll.grid(row=row,column=col,sticky=sticky)
        canvas.configure(**{axis+"scrollcommand":scroll.set})
    canvas.bind("<MouseWheel>",lambda e:canvas.yview_scroll(-1 if e.delta>0 else 1,"units"))
    canvas.bind("<Shift-MouseWheel>",lambda e:canvas.xview_scroll(-1 if e.delta>0 else 1,"units"))
    areas={}
    for key,(cell,right,*_) in editor.cells.items():
        box=editor.bounds(cell,right)
        if box:areas[key]=box
    pending=set(editor.pending)
    marked=pending.intersection(areas)
    missing={k for k in marked if not editor.cells[k][0].value}
    status=tk.StringVar(dlg)
    only=tk.BooleanVar(dlg,False)
    ttk.Label(dlg,textvariable=status,padding=8,wraplength=width).pack(anchor="w")
    tip="点击方框返回对应单元格。橙色待核对，红色为空白待核对，蓝色为其他已定位内容。"
    if not areas:tip="本页没有可定位的识别结果，请直接检查原图。"
    status.set(tip)
    raster=canvas.create_image(0,0,anchor="nw")
    issues=editor.source.setdefault("layout_issues",[])
    active=-1
    note=tk.StringVar(dlg,"整页会包含未标黄的内容。AI 只标记位置，不修改表格。")
    def draw():
        canvas.delete("region")
        sx,sy=canvas.photo.width()/image.width,canvas.photo.height()/image.height
        for key,(l,t,r,b) in areas.items():
            if only.get() and key not in pending:continue
            color="#c93645" if key in missing else "#d97706" if key in pending else "#408db6"
            canvas.create_rectangle(l*sx,t*sy,r*sx,b*sy,outline=color,
                width=2 if key in pending else 1,tags=("region",key))
        canvas.delete("issue")
        for i,(_,box) in enumerate(issues):
            l,t,r,b=[v*(canvas.photo.height() if j%2 else canvas.photo.width())/1000
                     for j,v in enumerate(box)]
            canvas.create_rectangle(l,t,r,b,outline="#7a31cb",width=4 if i==active else 2,
                                    tags=("issue",f"issue{i}"))
            canvas.create_text(l,t,text=str(i+1),fill="#7024b2",font=("Segoe UI",11,"bold"),
                               anchor="nw",tags=("issue",))
    def zoom(native):
        ratio=1 if native else min(width/image.width,height/image.height,1)
        size=tuple(max(1,round(n*ratio)) for n in image.size)
        thumb=image if size==image.size else image.resize(size,Image.Resampling.LANCZOS)
        canvas.photo=ImageTk.PhotoImage(thumb,master=dlg)
        canvas.itemconfigure(raster,image=canvas.photo)
        canvas.configure(scrollregion=(0,0,*size))
        canvas.xview_moveto(0)
        canvas.yview_moveto(0)
        draw()
    def locate(x,y):
        x=canvas.canvasx(x)*image.width/canvas.photo.width()
        y=canvas.canvasy(y)*image.height/canvas.photo.height()
        # Outlined rectangles have transparent interiors.
        for key in reversed(areas):
            if only.get() and key not in pending:continue
            left,top,right,bottom=areas[key]
            if left<=x<right and top<=y<bottom:
                return key
    def move(event):
        key=locate(event.x,event.y)
        canvas.configure(cursor="hand2" if key else "")
        status.set(f"{key}   {str(editor.cells[key][0].value or '（空白）')[:75]}" if key else tip)
    def select(x,y):
        key=locate(x,y)
        if key:
            dlg.destroy()
            editor.select(key)
    canvas.bind("<Motion>",move)
    canvas.select_at=select
    canvas.bind("<Button-1>",lambda e:canvas.select_at(e.x,e.y))
    for text,native in (("适合窗口",False),("原始大小",True)):
        ttk.Button(bar,text=text,command=lambda n=native:zoom(n)).pack(side="left",padx=3)
    ttk.Checkbutton(bar,text="只看待核对",variable=only,command=draw).pack(side="left",padx=8)
    info=f"已定位 {len(areas)} 格 · 待核对 {len(marked)} 格 · 其中空白 {len(missing)} 格"
    ttk.Label(bar,text=info).pack(side="left")
    ttk.Button(bar,text="关闭",command=dlg.destroy).pack(side="right")
    def advance():
        nonlocal active
        if not issues:return
        active=(active+1)%len(issues)
        zoom(True)
        l,t,r,b=canvas.coords(f"issue{active}")
        canvas.xview_moveto(max(0,l-min(50,max(0,(canvas.winfo_width()-r+l)/2)))/image.width)
        canvas.yview_moveto(max(0,t-min(50,max(0,(canvas.winfo_height()-b+t)/2)))/image.height)
        note.set(f"紫框 {active+1}/{len(issues)} · {issues[active][0]}，请检查原图。")
    def finish(result,hit):
        nonlocal active
        active=-1
        issues[:]=result
        draw()
        next_issue.state(["!disabled"] if issues else ["disabled"])
        prefix="缓存结果" if hit else "AI 结果"
        note.set(f"{prefix} · 紫框标出 {len(issues)} 处疑点，未修改表格。" if issues else
                 f"{prefix} · 未发现明确异常，请继续人工核对。")
    def preview():
        import table_review
        table_review.layout_preview(dlg,image,areas,editor.sheet.title,finish)
    ttk.Button(tools,text="整页 AI 校对…",command=preview).pack(side="left")
    next_issue=ttk.Button(tools,text="下一处疑点",command=advance)
    next_issue.pack(side="left",padx=6)
    ttk.Label(tools,textvariable=note,wraplength=max(260,width-260)).pack(side="left")
    if issues:note.set(f"紫框标出 {len(issues)} 处疑点，未修改表格。")
    else:next_issue.state(["disabled"])
    dlg.bind("<Escape>",lambda _:dlg.destroy())
    def release(event):
        if event.widget is canvas:
            canvas.select_at=None
            canvas.photo=None
    canvas.bind("<Destroy>",release)
    zoom(False)
    dlg.grab_set()
    return dlg


def present(ui,data,*,document=None,new_tables=()):
    from ui_theme import component_missing, offer_office
    if component_missing("office"):
        ui.page("提取表格")
        ui.label("表格预览与 Excel 导出需要 Office 文档组件。")
        offer_office(ui, ui.row(), lambda:present(ui,data,document=document,new_tables=new_tables))
        ui.button(ui.row(),"关闭",ui.close)
        return
    ui.root.title("FlowDeck   ·   "+("文档提表" if document else "截图提表"))
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    本机识别")
    ui.page("正在识别表格")
    ui.label("本机逐页识别。单元格和整页 AI 复核分开确认，发送前请检查预览范围。" if document else
             "默认在本机识别。外部 AI 复核须先确认发送范围。确认另存后才会生成 Excel。")
    context={}
    combine=tk.BooleanVar(master=ui.root,value=new_tables is not None) if document else None
    breaks=set()
    def review(book,index=0):
        sheet=book.worksheets[index]
        source=context
        if document:
            from PIL import Image
            source=context["pages"][index].copy()
            source["layout_issues"]=context["pages"][index].setdefault("layout_issues",[])
            source["page_label"]=sheet.title
            with Image.open(source["path"]) as im:
                source["image"]=im.convert("RGB")
        rows,cols=sheet.max_row-1,sheet.max_column
        ui.page(f"表格预览    {rows} 行 × {cols} 列")
        if document:
            bar=ui.row()
            picker=ttk.Combobox(bar,values=book.sheetnames,state="readonly",width=12)
            picker.current(index)
            picker.pack(side="left",padx=(0,10))
            def switch(i):
                picker.current(index)
                if 0<=i<len(book.worksheets) and i!=index and editor.commit():
                    review(book,i)
            picker.bind("<<ComboboxSelected>>",lambda e:switch(picker.current()))
            for delta,title in [(-1,"上一页"),(1,"下一页")]:
                b=ttk.Button(bar,text=title,command=lambda d=delta:switch(index+d))
                b.pack(side="left")
                if not 0<=index+delta<len(book.worksheets):b.state(["disabled"])
            ttk.Label(bar,text=f"  共 {len(book.worksheets)} 页").pack(side="left")
        ui.label("点选单元格修改文字。Ctrl+Enter 确认并跳到下一处，浅红格请优先核对。" if "表格" in sheet["A1"].value
                 else "未检测到完整表格线，已按文字位置分列。点选单元格可修改，Ctrl+Enter 确认。")
        frame=ttk.Frame(ui.main)
        frame.pack(fill="x",pady=8)
        canvas=tk.Canvas(frame,width=500,height=min(210,(rows+1)*34),bg=tone("white"),highlightthickness=0)
        x=ttk.Scrollbar(frame,orient="horizontal",command=canvas.xview)
        y=ttk.Scrollbar(frame,orient="vertical",command=canvas.yview)
        canvas.configure(xscrollcommand=x.set,yscrollcommand=y.set)
        canvas.grid(row=0,column=0)
        y.grid(row=0,column=1,sticky="ns")
        x.grid(row=1,column=0,sticky="ew")
        editor=Review(ui,sheet,source,canvas)
        editor.grid(rows,cols,x,y)
        editor.update_status()
        if editor.cells:
            editor.select(editor.pending[0] if editor.pending else "A2")
        def current_grids():
            return scan_local.scan_table.reviewed_grids(book,context["grids"])
        if document and len(book.worksheets)>1:
            line=ui.row()
            separate=tk.BooleanVar(master=ui.root,value=index in breaks)
            hint=ttk.Label(line,wraplength=268)
            def refresh():
                if not combine.get():
                    hint.configure(text="仅保存各页原表",foreground="")
                    return
                if not editor.commit():
                    hint.configure(text="请完成编辑后重新匹配",foreground=tone("#994420"))
                    return
                grids=current_grids()
                groups=list(scan_local.scan_table.continuation_groups(grids,break_before=breaks))
                def boundary(page,last):
                    count=len(grids[page])
                    return str(page+1)+(f" 表{count if last else 1}" if count>1 else "")
                nearby=sorted(groups,key=lambda pair:max(pair[0]-index,index-pair[1]+1,0))
                ranges="、".join(f"{boundary(a,True)}–{boundary(b-1,False)}" for a,b in sorted(nearby[:3]))
                if len(groups)>3:
                    here=any(a<=index<b for a,b in nearby[:2])
                    ranges+=f" 等 {len(groups)} 组"+("" if here else " · 本页未匹配")
                from openpyxl.utils import get_column_letter
                issues=[]
                for a,b in nearby:
                    for col,pages in scan_local.scan_table.unit_conflicts(book,grids,a,b).items():
                        units=sorted(set().union(*pages.values()))
                        issues.append(f"第{a+1}–{b}页原表 {get_column_letter(col)} 列 "+"、".join(units[:4]))
                detail=" · 单位不同，需核对 "+"；".join(issues[:2]) if issues else ""
                if len(issues)>2:detail+=f" 等 {len(issues)} 处"
                split=f" · 手动断开 {len(breaks)} 处" if breaks else ""
                hint.configure(text=("页码 "+ranges if ranges else "未匹配到续表")+split+detail+" · 保存时重新匹配",
                               foreground=tone("#994420") if issues else "")
            def split_here():
                if separate.get():breaks.add(index)
                else:breaks.discard(index)
                refresh()
            split_button=ttk.Checkbutton(bar,text="本页不接上页",variable=separate,command=split_here)
            if index:split_button.pack(side="right")
            else:split_button.state(["disabled"])
            rematch=ttk.Button(line,text="重新匹配",command=refresh)
            def toggle():
                rematch.state(["!disabled" if combine.get() else "disabled"])
                if index:split_button.state(["!disabled" if combine.get() else "disabled"])
                refresh()
            ttk.Checkbutton(line,text="另附疑似续表",variable=combine,command=toggle).pack(side="left")
            rematch.pack(side="right")
            hint.pack(side="left",padx=8)
            toggle()
        def choose():
            if not editor.commit():return
            grids=current_grids() if document and combine.get() else None
            boundaries=frozenset(breaks)
            name=filedialog.asksaveasfilename(parent=ui.root,initialfile=document.stem+"-核对.xlsx" if document else "截图表格.xlsx",
                filetypes=[("Excel","*.xlsx")],defaultextension=".xlsx",confirmoverwrite=False)
            if name:
                def done(path):
                    ui.page("已另存 Excel")
                    ui.label(str(path))
                    ui.button(ui.row(),"完成",ui.close,True)
                    if document:ui.preview_dir.cleanup()
                editor.editor.configure(state="disabled")
                def write():
                    return save(book,Path(name),grids,break_before=boundaries) if grids else save(book,Path(name))
                def unlock():
                    if ui.busy:
                        ui.root.after(100,unlock)
                    elif editor.editor.winfo_exists():
                        editor.editor.configure(state="normal")
                ui.run(write,done)
                unlock()
        row=ui.row()
        ui.button(row,"另存 Excel",choose,True)
        if document or source.get("boxes"):
            ui.button(row,"整页原图…" if document else "截图原图…",lambda:page_map(editor))
        if source.get("locations") or source.get("boxes"):
            import table_review
            ui.button(row,"本页复核…" if document else "整表复核…",lambda:table_review.present(editor))
        ui.button(row,"取消",ui.close)
    if document:
        ui.root.protocol("WM_DELETE_WINDOW",ui.close)
        ui.preview_dir=tempfile.TemporaryDirectory(prefix="flowdeck-table-")
        def extract():
            book=scan_local.extract(document,Path(ui.preview_dir.name)/"review.xlsx",review=context)
            if not book:raise sy.Error("文档没有可识别页面。")
            return book
        def open_review(book):
            try:
                starts=scan_local.table_pages(new_tables,len(book.worksheets))
            except scan_local.TablePageError:
                combine.set(False)
                review(book)
                ui.msg.set("另起表页码超出文档范围，已改为仅保存原表。可重新勾选续表并逐页设置。")
                return
            breaks.update(page-1 for page in starts or ())
            review(book)
        ui.run(extract,open_review)
    else:
        ui.run(lambda:recognize(data,context),review)
