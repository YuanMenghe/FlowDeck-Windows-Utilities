"""Export live Office documents or replace a confirmed Word text selection."""
from pathlib import Path
import queue
import re
import tempfile
import threading
from tkinter import filedialog, ttk, StringVar
from siyuan import Error

CLASSES={"Word":"OpusApp","Excel":"XLMAIN","PowerPoint":"PPTFrameClass"}
CHANGED="原窗口、文档或工作表已改变。请回到目标窗口重新打开 PDF 工具。"


def origin(value):
    match=re.fullmatch(r"(Word|Excel|PowerPoint),([1-9]\d{0,18}),([1-9]\d{0,9})",value)
    if not match:
        raise Error(CHANGED)
    app,h,pid=match.groups()
    return app,int(h),int(pid)


def check_window(source):
    import win32gui,win32process
    name,h,pid=source
    if not (win32gui.IsWindow(h) and win32gui.GetClassName(h)==CLASSES[name]
            and win32process.GetWindowThreadProcessId(h)[1]==pid):
        raise Error(CHANGED)


def frame(app,name):
    import win32gui,pythoncom
    window=app.ActiveWindow
    if window is None:
        raise Error(CHANGED)
    if name=="PowerPoint":
        obj=window._oleobj_
        try:
            hwnd=obj.Invoke(obj.GetIDsOfNames("HWND"),0,pythoncom.DISPATCH_PROPERTYGET,True)
        except pythoncom.com_error:
            # Some PowerPoint builds list HWND but return DISP_E_MEMBERNOTFOUND.
            caption=str(window.Caption).strip()
            if not caption:
                raise Error(CHANGED)
            matches=[]
            def match(candidate,_):
                if win32gui.GetClassName(candidate)==CLASSES[name] and win32gui.IsWindowVisible(candidate):
                    title=win32gui.GetWindowText(candidate)
                    if title in (caption,caption+" - PowerPoint",caption+" - Microsoft PowerPoint"):
                        matches.append(candidate)
            win32gui.EnumWindows(match,None)
            if len(matches)!=1:
                raise Error(CHANGED)
            return matches[0]
    else:
        hwnd=window.Hwnd
    hwnd=int(hwnd)&0xffffffff
    return win32gui.GetAncestor(hwnd,2) if hwnd else 0


def active(app,source):
    import win32gui
    check_window(source)
    name,h,_=source
    window=app.ActiveWindow
    if window is None:
        raise Error(CHANGED)
    if frame(app,name)!=h:
        raise Error(CHANGED)
    if name=="Word":
        return window.Document,None
    if name=="PowerPoint":
        return window.Presentation,None
    if window.SelectedSheets.Count!=1:
        raise Error("请先取消工作表组合，仅选择一张工作表，再打开此功能。")
    book=app.ActiveWorkbook
    sheet=window.ActiveSheet
    if sheet.Type!=-4167:
        raise Error("请切换到普通 Excel 工作表。")
    if not same(book,sheet.Parent):
        raise Error(CHANGED)
    return book,sheet


def same(left,right):
    import pythoncom
    return left._oleobj_.QueryInterface(pythoncom.IID_IUnknown)==right._oleobj_.QueryInterface(pythoncom.IID_IUnknown)


def office_changes(old,new):
    """Plan right-to-left edits for Office ranges using UTF-16 offsets."""
    def units(s):return len(s.encode("utf-16-le"))//2
    def split(s):return re.split(r"([\r\v\n])",s)
    lines,translated=split(old),split(new)
    if lines[1::2]!=translated[1::2]:return None
    edits=[]
    start=0
    for a,b in zip(lines,translated):
        if a!=b:
            if not a or not b:return None
            # Keep unchanged figures in place, including their original emphasis.
            pieces=r"([0-9]+(?:[.,][0-9]+)*[%％]?)"
            left,right=re.split(pieces,a),re.split(pieces,b)
            if left[1::2]!=right[1::2] or any(not x or not y for x,y in zip(left,right) if x!=y):
                left,right=[a],[b]
            pos=start
            for x,y in zip(left,right):
                if x!=y:
                    begin=0
                    while begin<min(len(x),len(y))-1 and x[begin]==y[begin]:begin+=1
                    end=0
                    while end<min(len(x),len(y))-begin-1 and x[-end-1]==y[-end-1]:end+=1
                    edits.append((pos+units(x[:begin]),units(x[begin:len(x)-end]),y[begin:len(y)-end]))
                pos+=units(x)
        start+=units(a)
    return edits[::-1]


class SlideSelection:
    """Ordinary text in a single top-level slide shape, never notes or masters."""
    changed="演示文稿、幻灯片、文本框或选区已变化，请重新选择。"
    hint="保持换行和数字有助于保留段落与数字格式。改动文字的样式和自动缩放仍需复核。"

    def __init__(self,value):
        source=origin(value)
        if source[0]!="PowerPoint":raise Error(self.changed)
        try:self.session=Session(source)
        except Exception:
            raise Error("未能核对当前演示文稿，请切回普通视图后重新选择。") from None
        self.submitted=False
        self.shape,_,self.snapshot=self._read()
        self.original=self.snapshot[-1].replace("\r","\n").replace("\v","\n")
        self.can_fit=self._eligible(self.shape,self.snapshot)
        self.fit=False
        self.layout_notice=""

    @staticmethod
    def _eligible(shape,snapshot):
        try:
            return (snapshot[2]==2 and shape.Type==17 and shape.Rotation==0
                    and shape.TextFrame.Orientation==1 and shape.TextFrame.TextRange.Font.Size>=10
                    and shape.TextFrame2.AutoSize in (0,1))
        except Exception:return False

    @staticmethod
    def _fits(shape):
        frame=shape.TextFrame
        text=frame.TextRange
        return (text.BoundHeight<=shape.Height-frame.MarginTop-frame.MarginBottom+.5
                and text.BoundWidth<=shape.Width-frame.MarginLeft-frame.MarginRight+.5)

    def _layout(self,shape,original_box):
        if not self.fit:
            if any(abs(a-b)>.5 for a,b in zip(original_box,(shape.Left,shape.Top,shape.Width,shape.Height))):
                return "文本框位置或尺寸已改变，请检查是否遮挡其他内容。"
            if not self._fits(shape):return "文字可能超出文本框，请检查排版。"
            return ""
        if self._fits(shape):return ""
        font=shape.TextFrame.TextRange.Font
        low,high=20,int(font.Size*2)
        font.Size=10
        if not self._fits(shape):return "已缩至 10 磅，文字仍可能溢出，请精简译文或扩大文本框。"
        while high-low>1:
            mid=(low+high)//2
            font.Size=mid/2
            if self._fits(shape):low=mid
            else:high=mid
        font.Size=low/2
        return f"已按原框大小将文字缩至 {font.Size:g} 磅，请检查排版。"

    def _read(self):
        session=self.session
        try:session.verify()
        except Exception:raise Error(self.changed) from None
        window=session.app.ActiveWindow
        if session.doc.ReadOnly or window.ViewType not in (1,9):
            raise Error("请切换到可编辑的普通幻灯片视图。")
        slide=window.View.Slide
        selected=window.Selection
        kind=selected.Type
        if kind not in (2,3) or selected.ShapeRange.Count!=1:
            raise Error("请选中文字，或单选一个含文字的文本框。")
        shape=selected.ShapeRange.Item(1)
        if (shape.Type not in (1,14,17) or not shape.HasTextFrame or not shape.Visible
                or not shape.TextFrame.HasText or not same(shape.Parent,slide)):
            raise Error("仅支持当前页的普通文本框、形状和文字占位符。")
        part=selected.TextRange if kind==3 else shape.TextFrame.TextRange
        if not same(part.Parent.Parent,shape) or not 0<part.Length<=65535:
            raise Error("请选择一段连续的文字。")
        text=part.Text or ""
        if not text.strip() or re.search(r"[\x00-\x08\x0a\x0c\x0e-\x1f]",text):
            raise Error("请选择普通文字。")
        if any(part.ActionSettings(i).Action!=0 for i in (1,2)):
            raise Error("选区包含链接或交互动作，请只选择普通文字。")
        return shape,part,(slide.SlideID,shape.Id,kind,part.Start,part.Length,text)

    def replace(self,value):
        if self.submitted:raise Error("已提交过一次，请检查幻灯片。")
        if not value.strip() or re.search(r"[\x00-\x08\x0b-\x1f]",value) or len(value.encode("utf-16-le"))>131070:
            raise Error("替换内容为空、过长或含特殊字符。")
        shape,part,snapshot=self._read()
        if snapshot!=self.snapshot or not same(shape,self.shape):raise Error(self.changed)
        if self.fit and not self._eligible(shape,snapshot):raise Error(self.changed)
        box=shape.Left,shape.Top,shape.Width,shape.Height
        # Preserve PowerPoint's soft line breaks where line counts match.
        breaks=iter(re.findall(r"[\r\v]",snapshot[-1]))
        value=re.sub("\n",lambda _:next(breaks,"\r"),value)
        changes=office_changes(snapshot[-1],value)
        if changes==[]:
            raise Error("内容没有变化，未替换。")
        self.submitted=True
        try:
            self.session.app.StartNewUndoEntry()
            if self.fit and shape.TextFrame.AutoSize==1:shape.TextFrame.AutoSize=0
            if changes is None:
                part.Text=value
            else:
                for offset,length,replacement in changes:
                    shape.TextFrame.TextRange.Characters(snapshot[3]+offset,length).Text=replacement
                if shape.TextFrame.TextRange.Characters(snapshot[3],len(value.encode("utf-16-le"))//2).Text!=value:
                    raise ValueError("PowerPoint changed text")
        except Exception:
            raise Error("PowerPoint 未确认完整替换，请检查幻灯片。如有部分改动请先撤销，不要重复提交。") from None
        try:self.layout_notice=self._layout(shape,box)
        except Exception:self.layout_notice="无法确认排版，请检查文字是否溢出。"
        if changes is None:
            self.layout_notice="换行或空行已改变，已整体替换选区，请复核段落和文字样式。"+self.layout_notice


def excel_fonts(cell,text):
    """Only inspect character ranges if the cell actually has mixed formatting."""
    font=cell.Font
    attrs=[key for key in ("Name","Size","Bold","Italic","Underline","Strikethrough",
                           "Superscript","Subscript","Color") if getattr(font,key) is None]
    if not attrs:return []
    spans=[]
    def read(start,end):
        part=cell.GetCharacters(start+1,end-start).Font
        values={key:getattr(part,key) for key in attrs}
        if None in values.values():
            if end-start<=1:raise Error("无法核对单元格中的混合字体，未替换。")
            middle=(start+end)//2
            read(start,middle)
            read(middle,end)
            return
        if "Color" in values and part.ColorIndex==-4105:
            del values["Color"]
            values["ColorIndex"]=-4105
        if spans and spans[-1][2]==values:
            spans[-1]=(spans[-1][0],end,values)
        else:spans.append((start,end,values))
    try:read(0,len(text.encode("utf-16-le"))//2)
    finally:del read  # Break the recursive closure's reference to the COM cell.
    return spans


def translated_fonts(spans,old,new):
    if not spans:return []
    # Index by UTF-16 unit. Each changed phrase inherits its first character.
    styles=[style for start,end,style in spans for _ in range(end-start)]
    changes=office_changes(old,new)
    if changes is None:changes=[(0,len(styles),new)]
    for start,length,value in changes:
        styles[start:start+length]=[styles[start]]*(len(value.encode("utf-16-le"))//2)
    result=[]
    for i,style in enumerate(styles):
        if not result or result[-1][2]!=style:result.append([i,i+1,style])
        else:result[-1][1]=i+1
    return result


class ExcelSelection:
    """Only a single, ordinary text constant in the originating worksheet."""
    changed="Excel 窗口、工作表、选区或内容已变化，请重新选择。"

    def __init__(self,value):
        source=origin(value)
        if source[0]!="Excel":raise Error(self.changed)
        try:self.session=Session(source)
        except Exception:raise Error("无法核对 Excel 实例。请结束单元格编辑，单选一个文本单元格。") from None
        self.state="preview"
        _,self.address,self.original=self._read()
        self.expected=self.original

    def _read(self):
        s=self.session
        try:s.verify()
        except Exception:raise Error(self.changed) from None
        if s.doc.ReadOnly or s.sheet.ProtectContents:
            raise Error("工作簿只读或工作表受保护，未修改。")
        cell=s.app.Selection
        if (cell.Areas.Count!=1 or cell.CountLarge!=1 or cell.MergeCells
                or not same(cell.Parent,s.sheet) or cell.EntireRow.Hidden or cell.EntireColumn.Hidden):
            raise Error("请单选一个可见、未合并的文本单元格。")
        if (cell.HasFormula or cell.HasArray or getattr(cell,"HasSpill",False)
                or cell.Hyperlinks.Count or cell.ListObject is not None):
            raise Error("请避开公式、溢出区域、超链接和结构化表格。")
        value=cell.Value2
        if not isinstance(value,str) or not value.strip() or not str(cell.Text or "").strip():
            raise Error("仅支持可见的文本常量，不能替换数字、日期或空白。")
        return cell,cell.Address,value

    def _write(self,text,expected_state,next_state):
        if self.state!=expected_state:raise Error("已提交，请先检查 Excel。")
        if not text.strip() or "\0" in text or len(text.encode("utf-16-le"))>65534:
            raise Error("替换文字为空或超过 Excel 单元格长度限制。")
        cell,address,value=self._read()
        if (address,value)!=(self.address,self.expected):raise Error(self.changed)
        if expected_state=="preview":
            self.original_fonts=excel_fonts(cell,value)
            spans=translated_fonts(self.original_fonts,value,text)
        else:
            if self.written_fonts is not None and excel_fonts(cell,value)!=self.written_fonts:
                raise Error("单元格字体格式已变化，为避免覆盖手动编辑，未恢复。")
            spans=self.original_fonts
        self.font_notice=""
        self.state="pending"
        try:
            # A literal apostrophe prefix prevents formula and date inference.
            cell.Value2="'"+text
            if cell.HasFormula or cell.Value2!=text:raise ValueError
            try:
                for start,end,style in spans:
                    font=cell.GetCharacters(start+1,end-start).Font
                    for attr,item in style.items():setattr(font,attr,item)
                if next_state=="written":self.written_fonts=excel_fonts(cell,text) if spans else []
            except Exception:
                self.written_fonts=None
                self.font_notice="文字已写入，但无法确认全部字体格式，请检查单元格。"
            if cell.HasFormula or cell.Value2!=text:raise ValueError
            self.session.info=self.session.details()
        except Exception:
            raise Error("Excel 未确认写入，请检查目标单元格，不要重复提交。") from None
        self.expected=text
        self.state=next_state

    def replace(self,text):
        self._write(text,"preview","written")

    def restore(self):
        self._write(self.original,"written","restored")


class WordSelection:
    """Bind to one running Word instance. Never save, close or activate it."""
    changed="Word 窗口、文档或原选区已变化，请重新选中文字。"
    hint="保留换行有助于保留段落格式。增删行或空行会整体替换选区。可在 Word 中撤销，不自动保存。"

    def __init__(self,value):
        source=origin(value)
        if source[0]!="Word":raise Error(self.changed)
        try:
            self.session=Session(source)
        except Exception:
            raise Error("无法核对当前 Word 实例。请切回目标文档，选中正文后重试。") from None
        self.submitted=False
        _,self.snapshot=self._read()
        self.original=self.snapshot[2].removesuffix("\r").replace("\r","\n").replace("\v","\n")

    def _read(self):
        session=self.session
        try:
            session.verify()
        except Exception:
            raise Error(self.changed) from None
        doc=session.doc
        if doc.ReadOnly or doc.ProtectionType!=-1:
            raise Error("Word 文档只读或受保护，未修改。")
        sel=session.app.ActiveWindow.Selection
        # wdSelectionNormal and wdMainTextStory. Preserve the full coordinates
        # for the final check even if the range ends in a paragraph mark.
        if sel.Type!=2 or sel.Range.StoryType!=1:
            raise Error("请先在 Word 正文中选中连续文字。")
        part=sel.Range.Duplicate
        if not same(doc,part.Document) or not 0<part.End-part.Start<=65535:
            raise Error("请选择不超过 65535 个字符的正文。")
        if any(group.Count for group in (part.Fields,part.InlineShapes,part.Hyperlinks,
                                         part.ContentControls,part.Bookmarks,part.Comments,
                                         part.Footnotes,part.Endnotes,part.Revisions)):
            raise Error("选区包含域、引用、批注、修订或嵌入对象，请只选择普通文字。")
        text=part.Text or ""
        if not text.strip() or re.search(r"[\x00-\x08\x0a\x0c\x0e-\x1f]",text):
            raise Error("请避开整格表格、分节符和特殊对象，只选普通正文。")
        return part,(part.Start,part.End,text)

    def replace(self,value):
        if self.submitted:raise Error("已提交过一次，请先检查 Word 原文。")
        if (not value.strip() or re.search(r"[\x00-\x08\x0b-\x1f]",value)
                or len(value.encode("utf-16-le"))>131070):
            raise Error("请检查替换文字长度和特殊字符。")
        part,snapshot=self._read()
        if snapshot!=self.snapshot:raise Error(self.changed)
        if snapshot[2].endswith("\r"):part.End-=1
        old=snapshot[2].removesuffix("\r")
        breaks=iter(re.findall(r"[\r\v]",old))
        value=re.sub("\n",lambda _:next(breaks,"\r"),value)
        changes=office_changes(old,value)
        if changes==[]:raise Error("内容没有变化，未替换。")
        doc=self.session.doc
        if changes is not None:
            # Word may count hidden objects differently from the visible text.
            raw=old.encode("utf-16-le")
            if part.End-part.Start!=len(raw)//2:raise Error(self.changed)
            parts=[]
            for offset,length,replacement in changes:
                start=snapshot[0]+offset
                piece=doc.Range(start,start+length)
                if piece.Text!=raw[2*offset:2*(offset+length)].decode("utf-16-le"):
                    raise Error(self.changed)
                parts.append((piece,replacement))
        else:
            parts=[(part,value)]
        record=None
        if len(parts)>1:
            record=self.session.app.UndoRecord
            if record.IsRecordingCustomRecord:
                raise Error("Word 正在处理其他操作，请稍后重试。")
            record.StartCustomRecord("FlowDeck 替换选区")
        self.submitted=True
        try:
            try:
                for piece,replacement in parts:
                    piece.Text=replacement
            finally:
                if record is not None:record.EndCustomRecord()
        except Exception:
            raise Error("Word 未确认完整写入，请检查原文。如有部分改动请先撤销，不要重复提交。") from None


class Session:
    def __init__(self,source):
        from win32com.client import GetActiveObject
        self.source=source
        check_window(source)
        try:
            self.app=GetActiveObject(source[0]+".Application")
        except Exception:
            raise Error("无法连接正在使用的 Office。请切回文档后重试，或用「转为 PDF」选择已保存文件。") from None
        self.doc,self.sheet=active(self.app,source)
        self.info=self.details()

    def details(self):
        return (str(self.doc.Name),str(self.sheet.Name) if self.sheet is not None else "",
                bool(self.doc.Saved))

    def verify(self,*,rendered=False):
        doc,sheet=active(self.app,self.source)
        if not same(doc,self.doc) or (self.sheet is not None and not same(sheet,self.sheet)):
            raise Error(CHANGED)
        now=self.details()
        # Word can clear Name on a never-saved document during fixed-format export.
        # Require identical COM identity above, the same window, and no saved path.
        if (rendered and self.source[0]=="Word" and not self.info[2]
                and now==("","",False) and not self.doc.Path):
            return
        if now!=self.info:
            raise Error(CHANGED)

    def render(self,path,scope):
        self.verify()
        if self.sheet is not None:
            if scope not in ("sheet","book"):
                raise Error("请选择工作表范围。")
            obj=self.sheet if scope=="sheet" else self.doc
            obj.ExportAsFixedFormat(0,str(path))
        elif scope!="document":
            raise Error("导出范围不匹配。")
        elif self.source[0]=="Word":
            self.doc.ExportAsFixedFormat(str(path),17,False)
        else:
            self.doc.SaveCopyAs(str(path),32)
        self.verify(rendered=True)


def export(session,target,scope,stop):
    if not target.is_absolute() or target.suffix.lower()!=".pdf":
        raise Error("请选择 PDF 输出文件。")
    if target.exists() or target.is_symlink():
        raise FileExistsError
    if stop.is_set():
        raise Error("已取消。")
    with tempfile.TemporaryDirectory(prefix=".flowdeck-current-",dir=target.parent) as folder:
        stage=Path(folder)/"export.pdf"
        session.render(stage,scope)
        from convert_local import check_generated_pdf
        def check():
            if stop.is_set():
                raise InterruptedError
        try:
            check_generated_pdf(stage,check)
        except InterruptedError:
            raise Error("已取消，未保留导出文件。") from None
        except RuntimeError as exc:
            raise Error(str(exc)) from None
        session.verify(rendered=True)
        if stop.is_set():
            raise Error("已取消，未保留导出文件。")
        # On Windows rename cannot replace an existing destination.
        stage.rename(target)
    return target


def worker(value,commands,events,stop):
    try:
        import pythoncom
        pythoncom.CoInitialize()
        try:
            session=Session(origin(value))
            events.put(("ready",session.info))
            request=commands.get()
            if request is not None:
                events.put(("done",export(session,*request,stop)))
        finally:
            session=None
            pythoncom.CoUninitialize()
    except FileExistsError:
        events.put(("error","已有同名文件，原文件保留。"))
    except Error as exc:
        events.put(("error",str(exc)))
    except Exception:
        events.put(("error","无法导出。请检查 Office 窗口、弹窗、打印设置和输出目录权限。"))


def present(ui,value):
    ui.root.title("FlowDeck · 当前文档导出 PDF")
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    本机工具")
    ui.page("正在核对 Office 窗口")
    commands,events=queue.Queue(),queue.Queue()
    stop=threading.Event()
    def close():
        stop.set()
        if ui.busy:
            ui.msg.set("已请求取消，等待 Office 完成当前操作。")
        else:
            commands.put(None)
            ui.close()
    ui.root.protocol("WM_DELETE_WINDOW",close)
    ui.button(ui.row(),"取消",close)
    def ready(info):
        name,sheet,saved=info
        ui.page("当前文档导出 PDF")
        ui.label(name,big=True)
        ui.label(("当前文档已保存。" if saved else "包含尚未保存的修改。")+"将按导出时的内容生成新 PDF，保留 Office 窗口和原文件。")
        scope=StringVar(ui.root,"sheet" if sheet else "document")
        if sheet:
            ui.label("按 Excel 打印区域和分页设置导出。隐藏工作表不会主动显示。")
            radio=ui.row()
            for text,key in (("当前工作表 · "+sheet,"sheet"),("整本工作簿","book")):
                ttk.Radiobutton(radio,text=text,variable=scope,value=key).pack(side="left",padx=(0,12))
        def choose():
            stem=Path(name).stem
            if scope.get()=="sheet":
                stem+=" - "+sheet
            initial=re.sub(r'[\\/:*?"<>|\x00-\x1f]',"_",stem)[:150]+".pdf"
            path=filedialog.asksaveasfilename(parent=ui.root,initialfile=initial,defaultextension=".pdf",
                          filetypes=[("PDF","*.pdf")],confirmoverwrite=False)
            if not path:return
            target=Path(path)
            if target.exists() or target.is_symlink():
                ui.msg.set("已有同名文件，请换一个名称。")
                return
            ui.page("正在导出 PDF")
            ui.busy=True
            ui.button(ui.row(),"取消导出",close)
            commands.put((target,scope.get()))
        bar=ui.row()
        ui.button(bar,"另存 PDF…",choose,True)
        ui.button(bar,"取消",close)
    def poll():
        try:kind,detail=events.get_nowait()
        except queue.Empty:
            ui.root.after(80,poll)
            return
        if kind=="ready":
            ready(detail)
            ui.root.after(80,poll)
            return
        ui.busy=False
        ui.page("已导出 PDF" if kind=="done" else "未导出")
        ui.label(str(detail))
        ui.button(ui.row(),"关闭",close)
    threading.Thread(target=worker,args=(value,commands,events,stop),daemon=True).start()
    poll()
