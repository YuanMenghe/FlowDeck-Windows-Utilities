"""Private PDF workers. Operate only on staged inputs after preflight."""
import importlib.util
from pathlib import Path
import sys
import zipfile
import re
import time

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from file_formats import OFFICE

# Only fixed status codes cross the worker boundary. COM messages can include
# private paths and document contents.
FAILURES={
    41:"已有 PowerPoint 窗口，请保存并关闭后重试。未操作现有窗口。",
    42:"未能识别唯一的新 PowerPoint 窗口，请稍后重试。",
    43:"无法隔离 Office 进程，已停止。请检查是否有打开的文档。",
    44:"Office 正在使用，未打开待转换文件。",
    45:"Office 暂时忙碌，请关闭弹窗后重试。",
    46:"Office 自动化调用失败，请检查 Office 激活状态和文档兼容性。",
}

class IsolationError(RuntimeError):
    def __init__(self,code):
        self.code=code
        super().__init__(FAILURES[code])

def new_frame(frames):
    # DispatchEx can return before the hidden frame is registered.
    for _ in range(40):
        found=frames()
        if len(found)==1:return found[0]
        if found:break
        time.sleep(.05)
    raise IsolationError(42)


def available(ext):
    if ext not in OFFICE:
        return bool(importlib.util.find_spec("PIL"))
    if sys.platform!="win32" or not importlib.util.find_spec("win32com"):
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,OFFICE[ext]+r".Application\CLSID"):
            return True
    except OSError:
        return False


def check_office(source):
    import convert_local
    convert_local._check_docx(source)
    with zipfile.ZipFile(source) as archive:
        for name in archive.namelist():
            key=name.lower()
            if (key.startswith(("xl/externallinks/","xl/querytables/","xl/macrosheets/","xl/queries/"))
                    or key=="xl/connections.xml" or "vba" in key or "/oleobject" in key):
                raise ValueError("检测到外部数据、宏或嵌入对象，已停止转换")
            if key.startswith("xl/worksheets/") and key.endswith(".xml"):
                # Block network formulas even when there is no relationship.
                if re.search(rb"(?i)\b(?:WEBSERVICE|IMAGE|RTD|STOCKHISTORY)\s*\(",archive.read(name)):
                    raise ValueError("工作表含联网函数，请先另存为静态值")


def _office(source,target):
    from win32com.client import DispatchEx
    from win32process import EnumProcesses,GetWindowThreadProcessId
    import convert_local
    import win32job
    is_excel=source.suffix==".xlsx"
    def ppt_frames():
        import win32gui
        frames=[]
        def visit(h,_):
            if win32gui.GetClassName(h)=="PPTFrameClass":
                frames.append(h)
        win32gui.EnumWindows(visit,None)
        return frames
    if not is_excel and ppt_frames():
        raise IsolationError(41)
    before=set(EnumProcesses())
    if convert_local._office_cancelled():
        return
    app=DispatchEx(OFFICE[source.suffix]+".Application")
    if is_excel:
        handle=app.HWND
    else:
        handle=new_frame(ppt_frames)
    pid=GetWindowThreadProcessId(handle)[1]
    # PowerPoint can reuse an existing process even for DispatchEx.
    if not pid or pid in before:
        raise IsolationError(43)
    documents=app.Workbooks if is_excel else app.Presentations
    if app.Visible or documents.Count:
        raise IsolationError(44)
    job=None
    try:
        job=convert_local._job(pid)
        if convert_local._office_cancelled(isolated=True):
            return
        app.AutomationSecurity=3
        if is_excel:
            app.EnableEvents=False
            app.DisplayAlerts=False
            book=documents.Open(str(source),UpdateLinks=0,ReadOnly=True,IgnoreReadOnlyRecommended=True,
                                AddToMru=False,Notify=False)
            try:
                book.ExportAsFixedFormat(0,str(target))
            finally:
                book.Close(False)
        else:
            app.DisplayAlerts=1
            deck=documents.Open(str(source),ReadOnly=-1,Untitled=0,WithWindow=0)
            try:
                # ppSaveAsPDF, using PowerPoint's built-in layout engine.
                deck.SaveAs(str(target),32)
            finally:
                deck.Close()
    finally:
        if documents.Count or app.Visible:
            # A newly opened interactive presentation must outlive this worker.
            if job:
                kind=win32job.JobObjectExtendedLimitInformation
                settings=win32job.QueryInformationJobObject(job,kind)
                settings["BasicLimitInformation"]["LimitFlags"] &= ~win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                win32job.SetInformationJobObject(job,kind,settings)
        else:
            app.Quit()
        if job:
            job.Close()


def _images(source,target):
    from PIL import Image,ImageOps
    with Image.open(source) as im:
        count=im.n_frames if im.format=="TIFF" else 1
        if count>150:
            raise ValueError("TIFF 超过 150 页")
        for n in range(count):
            im.seek(n)
            if im.width*im.height>32_000_000:
                raise ValueError("图片超过 3200 万像素")
            page=ImageOps.exif_transpose(im).convert("RGBA")
            rgb=Image.new("RGB",page.size,"white")
            rgb.paste(page,mask=page.getchannel("A"))
            rgb.save(target,format="PDF",append=bool(n),resolution=150,quality=95,subsampling=0)


if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    src,dst=map(Path,sys.argv[1:])
    if src.suffix in OFFICE:
        import pywintypes
        try:_office(src,dst)
        except IsolationError as exc:sys.exit(exc.code)
        except pywintypes.com_error as exc:
            sys.exit(45 if exc.hresult in (-2147418111,-2147417846) else 46)
    else:
        _images(src,dst)
