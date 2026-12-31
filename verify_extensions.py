"""Smoke-test Standard and exported extensions without system Python packages."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

BOOT = """
import sys
sys.path.insert(0, 'src')
import ui_theme, portable_ui, notes_ui, visual_transfer, convert_ui, capture_doc, rename_ui
from ui_theme import component_missing
"""
BASE = """
assert component_missing("private") and component_missing("office")
assert component_missing("image") and component_missing("siyuan")
import importlib.util
assert all(importlib.util.find_spec(name) is None for name in ("PIL","mistune","docx","cryptography"))
import win32api, pyaudiowpatch
import tkinter, subprocess
from types import SimpleNamespace
root = tkinter.Tk()
root.withdraw()
draft = tkinter.StringVar(root, "draft")
ui = SimpleNamespace(root=root, msg=tkinter.StringVar(root))
subprocess.Popen = lambda *args, **kwargs: SimpleNamespace(poll=lambda:0, returncode=0)
assert not ui_theme.ensure_component(ui, "private")
assert not ui_theme.ensure_component(ui, "image")
assert not notes_ui.share_components(ui)
assert not root.attributes("-disabled") and draft.get()=="draft" and ui.msg.get()
root.destroy()
print("PASS isolated base, cancellation and retained draft")
"""
PRIVATE = """
assert not component_missing("private") and component_missing("office")
from private_history import cipher
import os
key = cipher("synthetic-only", os.urandom(16))
nonce = os.urandom(12)
assert key.decrypt(nonce, key.encrypt(nonce, b"test", None), None)==b"test"
print("PASS private transfer")
"""
SIYUAN = """
assert not component_missing("siyuan") and component_missing("image")
import sharehtml
html = sharehtml.prepare("Test","# Heading",lambda _:None).output()[0]
assert "Heading" in str(html)
print("PASS offline SiYuan HTML without images")
"""
IMAGE = """
assert not component_missing("image") and component_missing("office")
import io
from PIL import Image
stream=io.BytesIO()
Image.new("RGB",(8,8),"red").save(stream,format="PNG")
assert notes_ui.collection_input_error("image",stream.getvalue()) is None
assert capture_doc.preview(stream.getvalue())[1]==(8,8)
print("PASS image collection and document preview")
"""
OFFICE = """
assert not component_missing("private") and not component_missing("office")
import docx, openpyxl, pptx, xlsxwriter
doc = docx.Document()
doc.add_paragraph("test")
doc.save("t.docx")
assert docx.Document("t.docx").paragraphs[0].text=="test"
book = openpyxl.Workbook()
book.active["A1"]="test"
book.save("t.xlsx")
assert openpyxl.load_workbook("t.xlsx").active["A1"].value=="test"
deck = pptx.Presentation()
deck.slides.add_slide(deck.slide_layouts[0])
deck.save("t.pptx")
assert len(pptx.Presentation("t.pptx").slides)==1
print("PASS Word Excel PowerPoint roundtrip")
"""


def verify(standard, extensions):
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        env = {k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC")}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),LOCALAPPDATA=t,
                   APPDATA=t,USERPROFILE=t,TEMP=t,TMP=t)
        for archive, test in [(standard, BASE), (extensions/"FlowDeck-private-x64.zip", PRIVATE),
                              (extensions/"FlowDeck-siyuan-x64.zip", SIYUAN),
                              (extensions/"FlowDeck-image-x64.zip", IMAGE),
                              (extensions/"FlowDeck-office-x64.zip", OFFICE)]:
            with ZipFile(archive) as z:
                assert not z.testzip()
                z.extractall(root)
            subprocess.run([root/"runtime/python.exe","-B","-X","utf8","-c",BOOT+test],
                           env=env, cwd=root, check=True, timeout=60)


if __name__=="__main__":
    verify(*map(Path, sys.argv[1:]))
