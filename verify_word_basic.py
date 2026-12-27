"""Opt-in integration test with installed Word and the standalone Basic package."""
import os,subprocess,zipfile,tempfile
from pathlib import Path
with tempfile.TemporaryDirectory() as t:
 root=Path(t)
 with zipfile.ZipFile(Path(__file__).resolve().parent.parent/"FlowDeck-Basic.zip") as z:z.extractall(t)
 env=dict(os.environ,LOCALAPPDATA=t,APPDATA=t,PATH=str(Path(os.environ['SystemRoot'])/'System32'))
 code="""
import sys
from pathlib import Path
sys.path.insert(0,str(Path("src").absolute()))
from docx import Document
from convert_local import convert,supported_targets
from importlib.util import find_spec
import shutil,zipfile
assert not find_spec("pymupdf") and not shutil.which("pandoc")
doc=Document()
doc.add_paragraph("中文 12.5%")
table=doc.add_table(rows=2,cols=2)
table.style="Table Grid"
for cell,text in zip(table._cells,["组别","结果","A","0.034"]):cell.text=text
source=Path("样本.docx").absolute()
doc.save(source)
pdf=convert(source,source.with_suffix(".pdf"))
before=pdf.read_bytes()
for fmt in [".md",".html",".epub"]:
 assert fmt in supported_targets(pdf)
 dest=convert(pdf,pdf.with_suffix(fmt))
 if fmt==".epub":
  with zipfile.ZipFile(dest) as z:
   assert z.testzip() is None
   text="".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
 else:text=dest.read_text(encoding="utf8")
 assert "0.034" in text and "12.5%" in text and "中文" in text
 assert ("<table" in text if fmt!=".md" else "|" in text)
 assert pdf.read_bytes()==before
 print("PASS Word only PDF",fmt,flush=True)
"""
 p=subprocess.run([root/'runtime/python.exe','-B','-X','utf8','-c',code],cwd=t,env=env,timeout=220)
 raise SystemExit(p.returncode)
