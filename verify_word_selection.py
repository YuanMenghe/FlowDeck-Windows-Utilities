"""Check the real helper against a disposable hidden Word instance only."""
from pathlib import Path
import os,sys,tkinter as tk,time
import win32api,win32event,win32process
from win32com.client import DispatchEx
sys.path.insert(0,str(Path(__file__).resolve().parent/"src"))
from office_current import WordSelection,Error
from notes_ui import Window

def rejected(fn):
    try:fn()
    except Error:return
    raise AssertionError("unexpected edit")

def exercise(doc,source):
    original="前缀 Hello 12.5%\r第二行 原文\r末段\r"
    doc.Content.Text=original[:-1]
    assert doc.Content.Text==original,repr(doc.Content.Text)
    def select():
        doc.Range(3,original.index("\r")+1).Select()
    doc.Range(0,0).Select()
    rejected(lambda:WordSelection(source))
    select()
    selected=WordSelection(source)
    assert selected.original=="Hello 12.5%"
    doc.Range(0,2).Select()
    rejected(lambda:selected.replace("wrong"))
    assert doc.Content.Text==original
    select()
    selected=WordSelection(source)
    doc.Range(3,8).Text="Other"
    select()
    rejected(lambda:selected.replace("stale"))
    assert doc.Content.Text==original.replace("Hello","Other")
    doc.Content.Text=original[:-1]
    select()
    doc.Bookmarks.Add("sample",doc.Range(5,7))
    rejected(lambda:WordSelection(source))
    doc.Bookmarks("sample").Delete()
    for cancel in (True,False):
        select()
        ui=Window()
        ui.root.withdraw()
        os.environ["FLOWDECK_SOURCE_VIEW"]=source
        ui.start("word_selection")
        boxes=[w for w in ui.main.winfo_children() if isinstance(w,tk.Text)]
        assert len(boxes)==2
        assert boxes[0].get("1.0","end-1c")=="Hello 12.5%"
        boxes[1].replace("1.0","end-1c","你好 12.5%")
        assert doc.Content.Text==original
        controls={b.cget("text"):b for b in ui.buttons}
        controls["取消" if cancel else "确认替换"].invoke()
        assert doc.Content.Text==(original if cancel else original.replace("Hello","你好"))
    doc.Undo()
    assert doc.Content.Text==original
    doc.Range(3,original.index(" 原文")).Select()
    selected=WordSelection(source)
    assert selected.original=="Hello 12.5%\n第二行"
    selected.replace("新的首行\n新的次行")
    assert doc.Content.Text=="前缀 新的首行\r新的次行 原文\r末段\r"
    rejected(lambda:selected.replace("duplicate"))
    doc.Undo()
    assert doc.Content.Text==original and not doc.Saved
    if "--offline" in sys.argv:
        select()
        ui=Window()
        ui.root.withdraw()
        os.environ["FLOWDECK_SOURCE_VIEW"]=source
        ui.start("word_selection")
        controls={b.cget("text"):b for b in ui.buttons}
        controls["译为中文"].invoke()
        until=time.monotonic()+45
        while ui.busy:
            ui.root.update()
            if time.monotonic()>until:raise RuntimeError("Translation timed out")
            time.sleep(.02)
        draft=[w for w in ui.main.winfo_children() if isinstance(w,tk.Text)][1]
        translated=draft.get("1.0","end-1c")
        assert "12.5" in translated and "Hello" not in translated and doc.Content.Text==original
        controls["确认替换"].invoke()
        assert doc.Content.Text==original.replace("Hello 12.5%",translated)
        doc.Undo()
        assert doc.Content.Text==original
        print("PASS offline preview and undo",translated)

def formatted(doc,source):
    old="Before Summary\rRate 12.5% today\rNext after\r"
    new="Before 摘要\r比例 12.5% 今日\r下一步 after\r"
    doc.Content.Text=old[:-1]
    doc.Paragraphs(1).Range.Font.Size=24
    doc.Paragraphs(1).Alignment=1
    doc.Paragraphs(2).Range.Font.Size=13
    doc.Paragraphs(3).Range.Font.Size=16
    doc.Paragraphs(3).Range.Font.Italic=-1
    k=old.index("12.5%")
    doc.Range(k,k+5).Font.Bold=-1
    def styling():
        k=doc.Content.Text.index("12.5%")
        return (doc.Paragraphs(1).Range.Font.Size,doc.Paragraphs(1).Alignment,
                doc.Paragraphs(2).Range.Font.Size,doc.Range(k,k+5).Font.Bold,
                doc.Paragraphs(3).Range.Font.Size,doc.Paragraphs(3).Range.Font.Italic)
    expected=styling()
    assert expected==(24,1,13,-1,16,-1),expected
    doc.Range(7,old.index(" after")).Select()
    target=WordSelection(source)
    target.replace("摘要\n比例 12.5% 今日\n下一步")
    assert doc.Content.Text==new,repr(doc.Content.Text)
    assert styling()==expected,styling()
    doc.Undo()
    assert doc.Content.Text==old and styling()==expected
    print("PASS Word partial paragraphs, fonts, alignment, percentage, italics and undo")
    text="📊 Results\vRate 12.5% today\r"
    doc.Content.Text=text[:-1]
    doc.Content.Select()
    target=WordSelection(source)
    assert target.original=="📊 Results\nRate 12.5% today"
    rejected(lambda:target.replace(target.original))
    target.replace("📊 结果\n比例 12.5% 今日")
    assert doc.Content.Text=="📊 结果\v比例 12.5% 今日\r",repr(doc.Content.Text)
    doc.Undo()
    assert doc.Content.Text==text
    print("PASS Word emoji, soft line break, final paragraph mark, unchanged input and undo")
    doc.Content.Text="Title\rRate 12.5% today"
    doc.TrackRevisions=True
    doc.Content.Select()
    target=WordSelection(source)
    target.replace("标题\n比例 12.5% 今日")
    assert doc.TrackRevisions and doc.Revisions.Count>0
    doc.Undo()
    assert doc.Content.Text=="Title\rRate 12.5% today\r" and doc.Revisions.Count==0
    doc.Content.Select()
    WordSelection(source).replace("标题\n比例 12.5% 今日")
    assert doc.TrackRevisions and doc.Revisions.Count>0
    doc.TrackRevisions=False
    # Only in this disposable fixture, inspect the final view independently.
    doc.AcceptAllRevisions()
    assert doc.Content.Text=="标题\r比例 12.5% 今日\r",repr(doc.Content.Text)
    print("PASS Word track changes and undo")

def main():
    before=set(win32process.EnumProcesses())
    app=DispatchEx("Word.Application")
    if app.Visible or app.Documents.Count:raise RuntimeError("Not isolated")
    doc=app.Documents.Add(Visible=False)
    h=doc.Windows(1).Hwnd
    pid=win32process.GetWindowThreadProcessId(h)[1]
    if not pid or pid in before:
        doc.Close(0)
        raise RuntimeError("Unverified Word process")
    handle=win32api.OpenProcess(0x100000,False,pid)
    try:
        exercise(doc,f"Word,{h},{pid}")
        formatted(doc,f"Word,{h},{pid}")
    finally:
        doc.Close(0)
        if not app.Documents.Count and not app.Visible:app.Quit(0)
        del doc,app
        try:assert win32event.WaitForSingleObject(handle,30000)==0
        finally:handle.Close()
    print("PASS isolated Word selection, preview, stale text, bookmark, replace, undo, exit")

if __name__=="__main__":main()
