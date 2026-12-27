"""Run only with no other Office instances. Use synthetic unsaved documents."""
import sys,threading,tempfile,traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/"src"))
import pymupdf,win32gui,win32process
from win32com.client import DispatchEx
import office_current as live


def frames(name):
    found=[]
    def collect(h,_):
        if win32gui.GetClassName(h)==live.CLASSES[name]:
            found.append(h)
    win32gui.EnumWindows(collect,None)
    return found


def test(name,folder):
    if frames(name):
        raise RuntimeError("Close test environment first")
    before=set(win32process.EnumProcesses())
    app=DispatchEx(name+".Application")
    doc=None
    import time
    for _ in range(60):
        candidates=[h for h in frames(name) if win32process.GetWindowThreadProcessId(h)[1] not in before]
        if candidates:break
        time.sleep(.05)
    if not candidates:
        raise RuntimeError("No new Office frame")
    docs=getattr(app,{"Word":"Documents","Excel":"Workbooks","PowerPoint":"Presentations"}[name])
    if docs.Count:raise RuntimeError("Unexpected existing document")
    try:
        doc=docs.Add()
        if name=="Excel":
            sheet=doc.Worksheets(1)
            sheet.Range("A1").Value="FirstMarker"
            extra=doc.Worksheets.Add()
            extra.Range("A1").Value="SecondMarker"
            sheet.Activate()
        elif name=="Word":
            doc.Content.Text="FirstMarker"
        else:
            slide=doc.Slides.Add(1,12)
            slide.Shapes.AddTextbox(1,10,10,450,70).TextFrame.TextRange.Text="FirstMarker"
        h=live.frame(app,name)
        pid=win32process.GetWindowThreadProcessId(h)[1]
        assert pid not in before
        print(name,win32gui.GetClassName(h),flush=True)
        token=(name,h,pid)
        assert not doc.Saved
        import queue
        def launch():
            commands,events=queue.Queue(),queue.Queue()
            worker=threading.Thread(target=live.worker,args=(f"{name},{h},{pid}",commands,events,threading.Event()),daemon=True)
            worker.start()
            kind,info=events.get(timeout=30)
            assert kind=="ready" and info[2] is False,(kind,info)
            return commands,events
        def make(mode):
            path=folder/(name+mode+".pdf")
            commands,events=launch()
            commands.put((path,mode))
            kind,result=events.get(timeout=60)
            assert (kind,result)==("done",path),(kind,result)
            with pymupdf.open(path) as pdf:
                text="".join(page.get_text() for page in pdf)
                assert "FirstMarker" in text and ("SecondMarker" in text)==(mode=="book"),repr(text)
                print("PASS",name,mode,len(pdf),flush=True)
            assert not doc.Saved and docs.Count==1
        if name=="Excel":
            make("sheet")
            make("book")
            commands,events=launch()
            extra.Activate()
            bad=folder/"wrong.pdf"
            commands.put((bad,"sheet"))
            assert events.get(timeout=30)==("error",live.CHANGED)
            assert not bad.exists()
            print("PASS sheet switch refused")
        else:
            make("document")
        if name=="Excel": extra.Range("A2").Value="StillEditable"
        elif name=="Word": doc.Content.InsertAfter("StillEditable")
        else: slide.Shapes(1).TextFrame.TextRange.Text="StillEditable"
    finally:
        if doc is not None:
            if name=="PowerPoint":
                doc.Saved=True
                doc.Close()
            else:
                doc.Close(False)
        if not docs.Count:app.Quit()


if __name__=="__main__":
    failed=[]
    with tempfile.TemporaryDirectory() as folder:
        for name in sys.argv[1:] or list(live.CLASSES):
            try:test(name,Path(folder))
            except Exception:
                failed.append(name)
                traceback.print_exc()
    if failed:sys.exit(1)
