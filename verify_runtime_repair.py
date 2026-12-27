"""Exercise native modules, OCR and model diagnostics in disposable package copies."""
import os,tempfile,subprocess,zipfile
from pathlib import Path
root=Path(__file__).resolve().parent
code="""
import sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
import doctor_ui as d
def rows():
 return {r['name']:r for r in d.report()['tasks']}
pdf='合并与拆分 PDF'
translate='离线截图英译中'
before=rows()
cases=[]
if sys.argv[1]!='OCR':
 assert before[pdf]['status']==d.READY,before[pdf]
 cases=[('msvcp140.dll',[pdf,'扫描 PDF 转 Word']),('pymupdf/_mupdf.pyd',[pdf])]
if sys.argv[1]=='Offline':
 assert before[translate]['status']==d.READY,before[translate]
 cases[0][1].append(translate)
 cases.append(('ctranslate2/ctranslate2.dll',[translate]))
for name,affected in cases:
 key='runtime/'+name
 p=Path(key)
 backup=p.with_suffix('.absent')
 p.rename(backup)
 try:
  for corrupt in (False,True):
   if corrupt:
    import shutil
    shutil.copyfile(backup,p)
    with p.open("r+b") as stream:
     stream.seek(p.stat().st_size//2)
     value=stream.read(1)[0]
     stream.seek(-1,1)
     stream.write(bytes([value^1]))
    assert p.stat().st_size==backup.stat().st_size
   after=rows()
   for task in affected:
    assert after[task]['missing']==[key], after[task]
    assert after[task]['guide']==d.REPAIR
   for task in (pdf,translate,'图片表格转 Excel','动作盘、历史、截图与贴图'):
    if task not in affected: assert before[task]==after[task],task
 finally:backup.replace(p)
 assert before==rows()
 print('PASS missing, bit flip, restore',sys.argv[1],name,flush=True)
import subprocess
image='图片表格转 Excel'
reverse='离线截图中译英'
assert before[image]['status']==d.READY,before[image]
assets=[('ocr/tessdata/chi_sim.traineddata',[image,reverse]),
        ('ocr/tessdata/eng.traineddata',[image,translate,reverse]),
        ('ocr/libtesseract-5.dll',[image,translate,reverse])]
if sys.argv[1]=='Offline':
 assert before[reverse]['status']==d.READY,before[reverse]
 assets.extend([('translation/model/model.bin',[translate]),
                ('translation/zh-en/model/model.bin',[reverse]),
                ('translation/sentencepiece.model',[translate])])
for key,affected in assets:
 with Path(key).open("r+b") as stream:
  pos=Path(key).stat().st_size//2
  stream.seek(pos)
  old=stream.read(1)
  try:
   stream.seek(pos)
   stream.write(bytes([old[0]^1]))
   stream.flush()
   after=rows()
   for task in (image,translate,reverse,pdf,'动作盘、历史、截图与贴图'):
    if task in affected:
     assert key in after[task]['missing'],after[task]
     assert after[task]['guide']==d.REPAIR
    else:assert after[task]==before[task],task
   if key.endswith('/model.bin'):
    subprocess.run([sys.executable,'-B','-X','utf8','-c',sys.argv[2],
                    'en' if translate in affected else 'zh'],check=True,timeout=45)
  finally:
   stream.seek(pos)
   stream.write(old)
 assert before==rows()
 print('PASS selective damage',sys.argv[1],key,flush=True)
"""
translate_code="""
import sys,threading
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
import local_translate,translation_draft
from docx import Document
target=sys.argv[1]
original,expected=('Open the file.','文件') if target=='zh' else ('请打开文件。','file')
stop=threading.Event()
src=Path.cwd()/(target+'.docx')
dst=src.with_suffix('.dual.docx')
doc=Document()
doc.add_paragraph(original)
doc.save(src)
translation_draft.translate(src,dst,lambda b:local_translate.translate(b,target,stop),stop,True)
text=' '.join(p.text for p in Document(dst).paragraphs)
assert original in text and expected in text.lower(),text
print('PASS independent translation',target)
"""
for edition in ('OCR','Documents','Offline'):
 with tempfile.TemporaryDirectory(dir=root.parent) as folder,zipfile.ZipFile(root.parent/('FlowDeck-'+edition+'.zip')) as z:
  assert z.read('src/doctor_ui.py')==(root/'src/doctor_ui.py').read_bytes()
  z.extractall(folder)
  env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP','COMSPEC')}
  env.update(PATH=str(Path(env['SystemRoot'])/'System32'),APPDATA=folder,LOCALAPPDATA=folder)
  subprocess.run([Path(folder)/'runtime/python.exe','-B','-X','utf8','-c',code,edition,translate_code],cwd=folder,env=env,check=True,timeout=180)
