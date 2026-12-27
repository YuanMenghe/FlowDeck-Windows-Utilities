"""Check translated text bounds with a fresh PowerPoint instance."""
from pathlib import Path
import tempfile
from pptx import Presentation
from pptx.util import Pt
from pptx.enum.text import MSO_AUTO_SIZE
from verify_slide_selection import frames,new_frame,DispatchEx,win32process,win32api,win32event
import doc_translate

def main(root):
    deck=Presentation()
    words="International multicenter randomized controlled clinical trial"
    cases=[(180,64,1.0),(210,60,1.4),(165,76,1.2),(250,65,1.0),(70,20,1.0)]
    for w,h,spacing in cases:
        page=deck.slides.add_slide(deck.slide_layouts[6])
        frame=page.shapes.add_textbox(Pt(40),Pt(60),Pt(w),Pt(h)).text_frame
        frame.auto_size=MSO_AUTO_SIZE.NONE
        frame.word_wrap=True
        para=frame.paragraphs[0]
        para.line_spacing=spacing
        run=para.add_run()
        run.text="试验"
        run.font.size=Pt(22)
        run.font.name="Calibri"
    src,dst=root/"source.pptx",root/"result.pptx"
    deck.save(src)
    original=src.read_bytes()
    out=doc_translate.translate_file(src,dst,lambda blocks:[dict(id=b["id"],text=words) for b in blocks])
    assert original==src.read_bytes()
    print(out["warnings"])
    if frames():raise RuntimeError("PowerPoint already open")
    before=set(win32process.EnumProcesses())
    app=DispatchEx("PowerPoint.Application")
    pid=win32process.GetWindowThreadProcessId(new_frame(frames))[1]
    if not pid or pid in before or app.Visible or app.Presentations.Count:raise RuntimeError("Not isolated")
    handle=win32api.OpenProcess(0x100000,False,pid)
    failures=[]
    try:
        doc=app.Presentations.Open(str(dst),-1,0,0)
        try:
            for n,(width,height,_) in enumerate(cases,1):
                s=doc.Slides(n).Shapes(1)
                assert abs(s.Width-width)<.1 and abs(s.Height-height)<.1
                f=s.TextFrame2
                t=f.TextRange
                assert t.Text==words and 10<=t.Font.Size<=22
                w=width-f.MarginLeft-f.MarginRight
                h=height-f.MarginTop-f.MarginBottom
                overflow=t.BoundHeight>h+1 or t.BoundWidth>w+1
                flagged=any(f"第 {n} 页" in note and "仍可能溢出" in note for note in out["warnings"])
                print(n,t.Font.Size,round(t.BoundWidth,1),round(t.BoundHeight,1),round(w,1),round(h,1),overflow,flagged)
                if (overflow,flagged)!=(n==5,n==5):failures.append(n)
                del t,f,s
        finally:doc.Close()
        del doc
    finally:
        if not app.Presentations.Count:app.Quit()
        del app
        try:assert win32event.WaitForSingleObject(handle,30000)==0
        finally:handle.Close()
    assert not failures,failures

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:main(Path(folder))
