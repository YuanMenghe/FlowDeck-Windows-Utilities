"""Use a fresh PowerPoint instance only when none was already running."""
from pathlib import Path
import sys,os,time,tkinter as tk
import win32process,win32gui,win32api,win32event
from win32com.client import DispatchEx
sys.path.insert(0,str(Path(__file__).resolve().parent/"src"))
import office_current as oc
from office_pdf import new_frame
from notes_ui import Window

def frames():
    found=[]
    def visit(h,_):
        if win32gui.GetClassName(h)=="PPTFrameClass":found.append(h)
    win32gui.EnumWindows(visit,None)
    return found

def rejected(fn):
    try:fn()
    except oc.Error:return
    raise AssertionError("unexpected acceptance")

def exercise(app,doc,pid):
    slide=doc.Slides.Add(1,12)
    w=app.ActiveWindow
    source=f"PowerPoint,{oc.frame(app,'PowerPoint')},{pid}"
    original="Before Hello 12.5% after"
    def add(page):
        shape=page.Shapes.AddTextbox(1,25,25,480,120)
        shape.TextFrame.AutoSize=0
        shape.TextFrame.TextRange.Text=original
        shape.TextFrame.TextRange.Font.Size=20
        return shape
    box=add(slide)
    def select(shape):shape.TextFrame.TextRange.Characters(8,11).Select()
    def geometry():return box.Left,box.Top,box.Width,box.Height,box.TextFrame.TextRange.Font.Size
    initial=geometry()
    select(box)
    target=oc.SlideSelection(source)
    assert target.original=="Hello 12.5%"
    box.TextFrame.TextRange.Characters(1,6).Select()
    rejected(lambda:target.replace("wrong"))
    select(box)
    target=oc.SlideSelection(source)
    other=add(doc.Slides.Add(2,12))
    w.View.GotoSlide(2)
    select(other)
    rejected(lambda:target.replace("wrong"))
    assert other.TextFrame.TextRange.Text==original
    w.View.GotoSlide(1)
    select(box)
    target=oc.SlideSelection(source)
    box.TextFrame.TextRange.Characters(8,5).Text="Other"
    select(box)
    rejected(lambda:target.replace("wrong"))
    assert box.TextFrame.TextRange.Text=="Before Other 12.5% after"
    box.TextFrame.TextRange.Text=original
    for action in ["取消","手动"]+(["译为中文"] if "--offline" in sys.argv else []):
        select(box)
        ui=Window()
        ui.root.withdraw()
        os.environ["FLOWDECK_SOURCE_VIEW"]=source
        ui.start("ppt_selection")
        fields=[c for c in ui.main.winfo_children() if isinstance(c,tk.Text)]
        assert fields[0].get("1.0","end-1c")=="Hello 12.5%"
        buttons={b.cget("text"):b for b in ui.buttons}
        if action=="译为中文":
            buttons[action].invoke()
            until=time.monotonic()+45
            while ui.busy:
                ui.root.update()
                assert time.monotonic()<until
                time.sleep(.02)
        else:fields[1].replace("1.0","end-1c","你好 12.5%")
        value=fields[1].get("1.0","end-1c")
        assert "12.5%" in value and value!="Hello 12.5%" and box.TextFrame.TextRange.Text==original
        if action=="取消":buttons[action].invoke()
        else:
            buttons["确认替换"].invoke()
            assert box.TextFrame.TextRange.Text=="Before "+value+" after",ui.msg.get()
            assert geometry()==initial
            app.CommandBars.ExecuteMso("Undo")
        assert box.TextFrame.TextRange.Text==original
    box.TextFrame.TextRange.Text="首行\v次行\r末段"
    box.Select()
    target=oc.SlideSelection(source)
    assert target.original=="首行\n次行\n末段"
    target.replace("第一行\n第二行\n最后")
    assert box.TextFrame.TextRange.Text=="第一行\v第二行\r最后"
    rejected(lambda:target.replace("again"))
    assert not doc.Path and geometry()==initial
    # A translation inside a styled phrase must leave surrounding runs intact.
    mixed=add(slide)
    frame=mixed.TextFrame
    frame.TextRange.Characters(1,6).Font.Size=28
    frame.TextRange.Characters(8,11).Font.Bold=-1
    frame.TextRange.Characters(20,5).Font.Size=14
    def styles():
        text=frame.TextRange
        return [(text.Characters(i,1).Font.Size,text.Characters(i,1).Font.Bold)
                for i in (1,8,text.Length)]
    expected=styles()
    assert expected==[(28,0),(20,-1),(14,0)],expected
    select(mixed)
    oc.SlideSelection(source).replace("你好 12.5%")
    assert frame.TextRange.Text=="Before 你好 12.5% after"
    assert styles()==expected,styles()
    app.CommandBars.ExecuteMso("Undo")
    assert frame.TextRange.Text==original and styles()==expected
    # A whole-box edit must leave different paragraph and numeric styles in place.
    styled=add(slide)
    def rich():return styled.TextFrame.TextRange
    old="Summary\rRate 12.5% today\vFollow up\rNext"
    new="摘要\r比例 12.5% 今日\v随访安排\r下一步"
    rich().Text=old
    rich().Paragraphs(1).Font.Size=30
    rich().Paragraphs(1).ParagraphFormat.Alignment=2
    rich().Paragraphs(2).ParagraphFormat.Bullet.Visible=-1
    rich().Paragraphs(3).Font.Size=16
    rich().Characters(old.index("12.5%")+1,5).Font.Bold=-1
    rich().Characters(old.index("Follow")+1,9).Font.Italic=-1
    def rich_state():
        t=rich()
        return (t.Paragraphs(1).Font.Size,t.Paragraphs(1).ParagraphFormat.Alignment,
                t.Paragraphs(2).ParagraphFormat.Bullet.Visible,t.Paragraphs(3).Font.Size,
                t.Characters(t.Text.index("12.5%")+1,5).Font.Bold,
                t.Characters(t.Text.index("\v")+2,1).Font.Italic)
    expected_rich=rich_state()
    assert expected_rich==(30,2,-1,16,-1,-1),expected_rich
    styled.Select()
    oc.SlideSelection(source).replace(new.replace("\r","\n").replace("\v","\n"))
    assert rich().Text==new,repr(rich().Text)
    assert rich_state()==expected_rich,rich_state()
    app.CommandBars.ExecuteMso("Undo")
    assert rich().Text==old and rich_state()==expected_rich
    print("PASS paragraph sizes, alignment, bullet, bold percentage, italic soft line and single undo")
    styled.Select()
    target=oc.SlideSelection(source)
    rejected(lambda:target.replace(target.original))
    target.replace("合为一段")
    assert "整体替换" in target.layout_notice
    app.CommandBars.ExecuteMso("Undo")
    assert rich().Text==old and rich_state()==expected_rich
    emoji=add(slide)
    emoji.TextFrame.TextRange.Text="📊 Rate 12.5% today"
    emoji.Select()
    oc.SlideSelection(source).replace("📊 比例 12.5% 今日")
    assert emoji.TextFrame.TextRange.Text=="📊 比例 12.5% 今日"
    app.CommandBars.ExecuteMso("Undo")
    assert emoji.TextFrame.TextRange.Text=="📊 Rate 12.5% today"
    print("PASS unchanged text, changed line count notice, emoji offsets and undo")
    auto=add(slide)
    auto.TextFrame.WordWrap=-1
    auto.TextFrame.AutoSize=1
    auto.Width=180
    auto.Select()
    before=(auto.Width,auto.Height)
    longer="这是长译文，用来验证文本框高度的自动调整。"*6
    auto_target=oc.SlideSelection(source)
    auto_target.replace(longer)
    after=(auto.Width,auto.Height)
    assert "尺寸" in getattr(auto_target,"layout_notice","")
    assert auto.TextFrame.TextRange.Text==longer and auto.TextFrame.AutoSize==1
    assert after[0]==before[0] and after[1]>before[1],(before,after)
    app.CommandBars.ExecuteMso("Undo")
    assert auto.TextFrame.TextRange.Text==original
    assert (auto.Width,auto.Height)==before
    print("PASS mixed sizes, bold phrase, auto-grow and undo",before,after)
    for replacement,warning in [("中文测试"*3,"按原框大小"),("中文测试"*5,"按原框大小"),(longer,"仍可能溢出")]:
        auto.Select()
        ui=Window()
        ui.root.withdraw()
        os.environ["FLOWDECK_SOURCE_VIEW"]=source
        ui.start("ppt_selection")
        fields=[c for c in ui.main.winfo_children() if isinstance(c,tk.Text)]
        fields[1].replace("1.0","end-1c",replacement)
        buttons={b.cget("text"):b for b in ui.buttons}
        buttons["确认替换"].invoke()
        assert auto.TextFrame.TextRange.Text==replacement
        assert (auto.Width,auto.Height)==before and auto.TextFrame.AutoSize==0
        size=auto.TextFrame.TextRange.Font.Size
        labels=[c.cget("text") for c in ui.main.winfo_children() if "text" in c.keys()]
        print(size,labels,flush=True)
        assert any(warning in t for t in labels)
        if replacement!=longer:
            assert 10<=size<20 and oc.SlideSelection._fits(auto)
            if len(replacement)==12:assert size>10
        else:assert size==10 and not oc.SlideSelection._fits(auto)
        ui.close()
        app.CommandBars.ExecuteMso("Undo")
        assert auto.TextFrame.TextRange.Text==original and auto.TextFrame.AutoSize==1
        assert (auto.Width,auto.Height)==before and auto.TextFrame.TextRange.Font.Size==20
    print("PASS constrained layout, overflow warning and undo")

def main():
    if frames():raise RuntimeError("PowerPoint already open")
    before=set(win32process.EnumProcesses())
    app=DispatchEx("PowerPoint.Application")
    h=new_frame(frames)
    pid=win32process.GetWindowThreadProcessId(h)[1]
    if not pid or pid in before or app.Visible or app.Presentations.Count:raise RuntimeError("Not isolated")
    handle=win32api.OpenProcess(0x100000,False,pid)
    try:
        app.WindowState=2
        doc=app.Presentations.Add(-1)
        try:
            app.WindowState=2
            exercise(app,doc,pid)
        finally:
            doc.Saved=-1
            doc.Close()
        del doc
    finally:
        if not app.Presentations.Count:app.Quit()
        del app
        try:assert win32event.WaitForSingleObject(handle,30000)==0
        finally:handle.Close()
    print("PASS PowerPoint text selection, shape, stale selection, cancel, replace, undo, layout and exit")

if __name__=="__main__":main()
