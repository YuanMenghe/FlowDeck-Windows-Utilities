"""Offline UI smoke test. Run from the extracted package with its own runtime."""
import sys, os, time, tempfile, json
from threading import Event
from pathlib import Path
from io import BytesIO
sys.path.insert(0,str(Path("src").resolve()))
from PIL import Image, ImageFont, ImageDraw
import capture_translate as ct
import notes_ui
import ui_theme
from unittest.mock import patch

def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)

def wait():
    limit=time.monotonic()+15
    while ui.busy and time.monotonic()<limit:
        ui.root.update()
        time.sleep(.02)
    ui.root.update()
    assert not ui.busy, "timeout"
    print(ascii(ui.msg.get()))

def button(name):
    return next(w for w in ui.buttons if w.cget("text")==name)

with tempfile.TemporaryDirectory() as folder:
    os.environ["LOCALAPPDATA"]=folder
    ct.store_key("fake-test-credential-1234567")
    image=Image.new("RGB",(620,155),"white")
    ImageDraw.Draw(image).multiline_text((24,14),"Save the image\nOpen the file",font=ImageFont.truetype("arial.ttf",40),fill="black",spacing=20)
    buf=BytesIO()
    image.save(buf,"PNG")
    data=notes_ui.read_input("capture_translate","",BytesIO(buf.getvalue()))
    replies = [
        ("1. Save", "1. 保存图片\n2. 打", "length"),
        ("Save the image", "保存图片", "stop"),
        ("Open the file", "打开文件", "stop"),
    ]
    requests_sent = []
    class Fake:
        def open(self,req,timeout):
            assert req.full_url==ct.ENDPOINT
            body=json.loads(req.data)
            requests_sent.append(body)
            assert list(body)==["model","stream","max_tokens","messages"]
            source, translation, finish = replies.pop(0)
            instruction, payload = body["messages"][0]["content"].split("\n\n",1)
            assert "ambiguity in the source" in instruction and "AM or PM" in instruction
            assert ("Preserve the line numbers" in instruction)==payload.startswith("1. ")
            assert payload.startswith(source)
            if callable(translation):
                translation=translation(instruction,payload)
            if translation is None:
                raise ct.error.URLError("synthetic timeout")
            return BytesIO(json.dumps({"choices":[{"message":{"content":translation},
                                                  "finish_reason":finish}]}).encode())
    ct.request.build_opener=lambda *_:Fake()
    ui=notes_ui.Window()
    ui.root.withdraw()
    ui.root.geometry("+30000+30000")
    short="--short" in sys.argv
    compact=short or "--compact" in sys.argv
    if compact:
        ui.root.tk.call("tk","scaling",2.66)
        work_area=(610,418) if short else (650,470)
        with patch.object(ui_theme,"window_work_size",return_value=work_area):
            ui.start("capture_translate",data)
    else:
        ui.start("capture_translate",data)
    wait()
    assert ui.root.state() == "normal" and ui.root.winfo_viewable(), "translation review must open visibly"
    button("发送文字并翻译").invoke()
    wait()
    assert not replies
    part=button("保存选中")
    assert part.instate(["disabled"])
    area=next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text))
    preview=next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Canvas))
    assert preview.winfo_viewable() and area.winfo_viewable(), "result should be visible without reopening"
    _,boxes,_=ct.recognize(data)
    size="500x350" if short else "520x395" if compact else "480x460"
    ui.root.geometry(size+"+30000+30000")
    ui.root.update()
    if compact:
        assert ui.root.winfo_width() <= ui.root.maxsize()[0]
        assert ui.root.winfo_height() <= ui.root.maxsize()[1]
    for label in ("保存译图","保存全部译文","保存选中","返回原文","返回截图"):
        action=button(label)
        assert action.winfo_ismapped() and action.winfo_width()>=action.winfo_reqwidth(), label
        assert action.winfo_rooty()+action.winfo_height()<=ui.root.winfo_rooty()+ui.root.winfo_height(), label
    l,t,r,b=boxes[1]
    x=round((l+r)/2*preview.image.width()/image.width)
    y=round((t+b)/2*preview.image.height()/image.height)
    preview.event_generate("<Motion>",x=x,y=y)
    assert preview.find_withtag("row")
    preview.event_generate("<Button-1>",x=x,y=y)
    ui.root.update()
    assert ct.selection(area)=="打开文件"
    area.tag_remove("sel","1.0","end")
    area.tag_add("sel","1.2","2.2")
    ui.root.update()
    assert not part.instate(["disabled"])
    check=next(w for w in descendants(ui.main) if isinstance(w,ct.ttk.Checkbutton))
    check.invoke()
    for label,name in [("保存译图","image.png"),("保存全部译文","full.txt"),("保存选中","part.txt")]:
        path=Path(folder)/name
        ct.filedialog.asksaveasfilename=lambda **_:str(path)
        button(label).invoke()
        assert path.exists(),ascii(ui.msg.get())
    assert path.read_text("utf8")=="图片\n打开"
    assert (Path(folder)/"full.txt").read_text("utf8")=="保存图片\n打开文件"
    with Image.open(Path(folder)/"image.png") as out:
        assert out.size==image.size and out.tobytes()!=image.tobytes()
    button("保存全部译文").invoke()
    assert path.read_text("utf8")=="图片\n打开"
    area.insert("1.end","副本")
    changed=Path(folder)/"edited.png"
    ct.filedialog.asksaveasfilename=lambda **_:str(changed)
    button("保存译图").invoke()
    assert changed.read_bytes()!=(Path(folder)/"image.png").read_bytes()
    changed=Path(folder)/"edited.txt"
    button("保存全部译文").invoke()
    assert changed.read_text("utf8")=="保存图片副本\n打开文件"
    from visual_transfer import HEADER
    pin=ct.pin_bytes(image,-250,50,(1920,1080))
    assert HEADER.unpack_from(pin)==(b"FDP1",620,155,-250,50,1.,255,0)
    assert pin[HEADER.size:]==image.convert("RGBA").tobytes("raw","BGRA")
    button("返回原文").invoke()
    original_editor = next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text))
    original_text = original_editor.get("1.0","end-1c")
    original_editor.insert("1.end"," now")
    modified_text = original_editor.get("1.0","end-1c")
    entered,release=Event(),Event()
    def delayed_misalignment(_,payload):
        assert " now" in payload
        entered.set()
        assert release.wait(4)
        return "1. 只返回了一行"
    replies.append(("1. Save",delayed_misalignment,"stop"))
    count_before = len(requests_sent)
    button("发送文字并翻译").invoke()
    try:
        assert entered.wait(3)
        button("停止翻译").invoke()
    finally:
        release.set()
    wait()
    assert not replies and "已停止翻译" in ui.msg.get()
    assert len(requests_sent) == count_before + 1
    assert original_editor.cget("state")=="normal"
    assert original_editor.get("1.0","end-1c")==modified_text
    for reply, message in (
        (("1. Save", "1. 保存图片\n2. 打开文件", "content_filter"), "不完整"),
        (("1. Save", None, None), "连接超时"),
    ):
        replies.append(reply)
        button("发送文字并翻译").invoke()
        wait()
        assert not replies and message in ui.msg.get(), ui.msg.get()
        assert original_editor.get("1.0","end-1c")==modified_text
        assert original_editor.cget("state")=="normal"
    def english(instruction,payload):
        assert "into English" in instruction
        assert payload=="1. 保存图片\n2. 打开文件"
        return "1. Save the image\n2. Open the file"
    original_editor.replace("1.0","end-1c","保存图片\n打开文件")
    next(w for w in descendants(ui.main) if isinstance(w,ct.ttk.Radiobutton)
         and w.cget("text")=="译成英文").invoke()
    replies.append(("1. 保存图片",english,"stop"))
    button("发送文字并翻译").invoke()
    wait()
    assert not replies
    assert next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text)).get("1.0","end-1c")=="Save the image\nOpen the file"
    button("返回原文").invoke()
    next(w for w in descendants(ui.main) if isinstance(w,ct.ttk.Radiobutton)
         and w.cget("text")=="译成中文").invoke()
    original_editor = next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text))
    original_editor.replace("1.0","end-1c",original_text)
    button("发送文字并翻译").invoke()
    wait()
    assert next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text)).get("1.0","end-1c")=="保存图片副本\n打开文件"
    apply=next(w for w in descendants(ui.main)
               if isinstance(w,ct.ttk.Button) and w.cget("text")=="应用到选区")
    assert apply.winfo_ismapped() and apply.winfo_width()>=apply.winfo_reqwidth()
    # Both actions must render the edited translation even while the
    # original-image comparison is visible.
    next(w for w in descendants(ui.main) if isinstance(w,ct.ttk.Checkbutton)).invoke()
    pin_button=next(w for w in descendants(ui.main)
                    if isinstance(w,ct.ttk.Button) and w.cget("text")=="贴到桌面")
    assert pin_button.winfo_ismapped() and pin_button.winfo_width()>=pin_button.winfo_reqwidth()
    with patch.object(ui,"close"):
        pin_button.invoke()
        apply.invoke()
    with Image.open(Path(folder)/"edited.png") as expected:
        assert ui.translated_capture==ct.capture_bytes(expected)
        assert ui.restored_pin[HEADER.size:]==expected.convert("RGBA").tobytes("raw","BGRA")
        assert HEADER.unpack_from(ui.restored_pin)[1:3]==expected.size

    button("返回原文").invoke()
    original_editor = next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text))
    corrected = "Save the image\nOpen the renamed file"
    original_editor.replace("1.0","end-1c",corrected)
    next(w for w in descendants(ui.main) if isinstance(w,ct.ttk.Radiobutton)
         and w.cget("text")=="译成英文").invoke()
    replies.append(("1. Save", "1. Save the image\n2. Open the renamed file", "stop"))
    button("发送文字并翻译").invoke()
    wait()
    assert not replies
    for filename, rewrite in (("ocr-corrected.png", None), ("ocr-edited.png", "Open the file")):
        if rewrite:
            translated_editor = next(w for w in descendants(ui.main) if isinstance(w,ct.tk.Text))
            translated_editor.replace("2.0","2.end",rewrite)
        path = Path(folder)/filename
        ct.filedialog.asksaveasfilename=lambda **_:str(path)
        button("保存译图").invoke()
        with Image.open(path) as exported:
            equal = exported.crop(boxes[1]).tobytes() == image.crop(boxes[1]).tobytes()
            assert equal == bool(rewrite), filename
    ui.close()

    path = Path(folder)/"failed.png"
    write_bytes = Path.write_bytes
    def interrupted_write(stage, data):
        write_bytes(stage, data[:8])
        raise OSError("simulated write interruption")
    before = set(Path(folder).iterdir())
    with patch.object(Path, "write_bytes", interrupted_write):
        try:
            ct.save_file(path, "image", image, "", "")
        except OSError:
            pass
        else:
            raise AssertionError("interrupted write unexpectedly succeeded")
    assert set(Path(folder).iterdir()) == before
    def concurrent_write(stage, data):
        write_bytes(stage, data)
        write_bytes(path, b"existing file")
    with patch.object(Path, "write_bytes", concurrent_write):
        try:
            ct.save_file(path, "image", image, "", "")
        except FileExistsError:
            pass
        else:
            raise AssertionError("the destination appeared during rendering")
    assert path.read_bytes() == b"existing file"
    assert set(Path(folder).iterdir()) == before | {path}
    print("PASS local OCR, truncated batch recovery, cancellation before retry, timeout, both translation directions, corrected OCR overlay, draft recovery, PNG and TXT exports, atomic write, pin and capture byte match")
