"""Use a fresh hidden Excel process and an unsaved synthetic workbook."""
from pathlib import Path
import os,sys,time,tkinter as tk
import win32api,win32event,win32process
from win32com.client import DispatchEx
sys.path.insert(0,str(Path(__file__).resolve().parent/"src"))
from office_current import ExcelSelection,Error
from notes_ui import Window

def rejected(fn):
    try:fn()
    except Error:return
    raise AssertionError("unexpected acceptance")

def exercise(book,source):
    sheet=book.ActiveSheet
    cell=sheet.Range("A1")
    original="Hello 12.5%"
    cell.Value2=original
    sheet.Range("B1").Value2=original
    sheet.Range("C1").Formula="=1+1"
    sheet.Range("D1").Value2=123
    sheet.Range("E1").NumberFormat="yyyy-mm-dd"
    sheet.Range("E1").Value2=45200
    sheet.Range("A2:B2").Merge()
    sheet.Range("A2").Value2=original
    for area in ("A1:B1","C1","D1","E1","A2","A3"):
        sheet.Range(area).Select()
        rejected(lambda:ExcelSelection(source))
    sheet.Range("A1").Select()
    sheet.Protect()
    rejected(lambda:ExcelSelection(source))
    sheet.Unprotect()
    cell.Select()
    def select():return ExcelSelection(source)
    target=select()
    sheet.Range("B1").Select()
    rejected(lambda:target.replace("X"))
    cell.Select()
    cell.Value2="manually changed"
    rejected(lambda:target.replace("X"))
    assert cell.Value2=="manually changed"
    cell.Value2=original
    target=select()
    other=book.Sheets.Add()
    other.Range("A1").Value2=original
    rejected(lambda:target.replace("X"))
    assert other.Range("A1").Value2==original
    sheet.Activate()
    cell.Select()
    fmt=cell.NumberFormat
    for value in ("=1+1","0012","12.5%","'单引号","跨行\n中文"):
        target=select()
        target.replace(value)
        assert cell.Value2==value and not cell.HasFormula and cell.NumberFormat==fmt
        target.restore()
        assert cell.Value2==original
        rejected(target.restore)
    target=select()
    target.replace("draft")
    cell.Value2="another change"
    rejected(target.restore)
    assert cell.Value2=="another change"
    cell.Value2=original
    for action in ["取消","手动"]+(["译为中文"] if "--offline" in sys.argv else []):
        ui=Window()
        ui.root.withdraw()
        os.environ["FLOWDECK_SOURCE_VIEW"]=source
        ui.start("excel_selection")
        boxes=[w for w in ui.main.winfo_children() if isinstance(w,tk.Text)]
        assert boxes[0].get("1.0","end-1c")==original
        def click(label):
            next(b for b in ui.buttons if b.cget("text")==label).invoke()
        if action=="译为中文":
            click(action)
            until=time.monotonic()+45
            while ui.busy:
                ui.root.update()
                assert time.monotonic()<until
                time.sleep(.02)
        else:boxes[1].replace("1.0","end-1c","译文 12.5%")
        value=boxes[1].get("1.0","end-1c")
        assert "12.5%" in value and value!=original and cell.Value2==original
        if action=="取消":click(action)
        else:
            click("确认替换")
            assert cell.Value2==value and not cell.HasFormula
            click("恢复原文")
        assert cell.Value2==original
    assert sheet.Range("B1").Value2==original and sheet.Range("C1").Formula=="=1+1"
    assert sheet.Range("D1").Value2==123 and sheet.Range("E1").Value2==45200
    assert not book.Path
    rich=sheet.Range("F1")
    rich.Select()
    old="Rate 12.5% today\nNext"
    new="比例 12.5% 今日\n下一步"
    rich.Value2=old
    rich.WrapText=True
    rich.GetCharacters(6,5).Font.Bold=True
    rich.GetCharacters(6,5).Font.Color=255
    rich.GetCharacters(18,4).Font.Italic=True
    rich.GetCharacters(18,4).Font.Size=15
    def styles(text):
        assert rich.Value2==text and not rich.HasFormula and rich.WrapText
        digit=rich.GetCharacters(text.index("12.5%")+1,5).Font
        last=rich.GetCharacters(text.index("\n")+2,2).Font
        return digit.Bold,digit.Color,last.Italic,last.Size,rich.GetCharacters(1,1).Font.Bold
    expected=styles(old)
    assert expected==(True,255,True,15,False),expected
    target=select()
    target.replace(new)
    assert styles(new)==expected,styles(new)
    target.restore()
    assert styles(old)==expected,styles(old)
    target=select()
    target.replace(new)
    rich.GetCharacters(4,5).Font.Color=65280
    rejected(target.restore)
    assert styles(new)[1]==65280
    print("PASS Excel rich text translation and restore")

def main():
    before=set(win32process.EnumProcesses())
    app=DispatchEx("Excel.Application")
    h=app.Hwnd
    pid=win32process.GetWindowThreadProcessId(h)[1]
    if not pid or pid in before or app.Visible or app.Workbooks.Count:
        raise RuntimeError("Not isolated")
    handle=win32api.OpenProcess(0x100000,False,pid)
    try:
        book=app.Workbooks.Add()
        try:exercise(book,f"Excel,{app.ActiveWindow.Hwnd},{pid}")
        finally:book.Close(False)
        del book
    finally:
        if not app.Visible and not app.Workbooks.Count:app.Quit()
        del app
        import gc
        gc.collect()
        try:assert win32event.WaitForSingleObject(handle,30000)==0
        finally:handle.Close()
    print("PASS isolated Excel selection, validation, literal text, preview, restore and exit")

if __name__=="__main__":main()
