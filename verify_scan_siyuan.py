import sys,os,subprocess,zipfile,tempfile,json,hashlib
from pathlib import Path
if __name__!="__main__":raise ImportError("Run as a script")
if not __debug__:sys.exit("Assertions required")
os.chdir(Path(__file__).resolve().parent)
sys.path.insert(0,str(Path.cwd()/'src'))
from test_siyuan import Test,BOOK
from PIL import Image,ImageDraw,ImageFont
results={}
for name in ('OCR','Documents','Offline'):
 case=Test()
 try:
  case.setUp()
  s=case.s
  s.exists=False
  s.uploaded_files={}
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder)
   pkg=Path('../FlowDeck-'+name+'.zip')
   with zipfile.ZipFile(pkg) as z:
    for path in ['src/convert_local.py','src/note_import.py','src/result_note.py']:
     assert z.read(path)==Path(path).read_bytes()
    z.extractall(root)
   im=Image.new('RGB',(1680,560),'white')
   font=ImageFont.truetype(str(Path(os.environ['SystemRoot'])/'Fonts/msyh.ttc'),76)
   draw=ImageDraw.Draw(im)
   draw.text((80,80),'研究报告 2026',font=font,fill='black')
   draw.text((80,230),'Sample 12.5 mg/L',font=font,fill='black')
   sample=root/'原图.png'
   im.save(sample)
   code=r"""
from pathlib import Path
import os,sys
sys.path.insert(0,str(Path.cwd()/'src'))
import convert_local as conv,note_import as ni,siyuan as sy,result_note,sharehtml
client=sy.Client(sys.argv[1],'dummy-key',sys.argv[2])
src=Path.cwd()/'原图.png'
before=src.read_bytes()
dst=src.with_name('扫描 (原图) #1.md')
conv.convert(src,dst)
assert src.read_bytes()==before
item=result_note.snapshot(dst)
raw=result_note.readable(item)
print(raw,flush=True)
compact=''.join(raw.split())
assert all(t in compact for t in ['研究报告','2026','12.5','mg/L'])
assets,missing=result_note.candidates(item,raw)
assert not missing and len(assets)==1
assert assets[0].path==dst.parent/'扫描 (原图) #1_assets/page-001.png'
r=ni.import_files(client,ni.preview([dst,assets[0].path]),agreed=True)
assert r['uploads']==1 and r['missing']==0
d=client.export(r['id'])
page,warnings=sharehtml.render(d['title'],d['markdown'],client.asset)
assert '研究报告' in page and 'dummy-key' not in page and '127.0.0.1' not in page
assert not warnings and page.count('data:image/')==1 and '2026' in page and '12.5 mg/L' in page
"""
   env={k:os.environ[k] for k in ['SystemRoot','TEMP','TMP','WINDIR','COMSPEC'] if k in os.environ}
   env.update(LOCALAPPDATA=str(root/'profile'),APPDATA=str(root/'profile'),PATH=env['SystemRoot']+'\\System32')
   subprocess.run([root/'runtime/python.exe','-B','-X','utf8','-c',code,'http://127.0.0.1:%d'%s.server_port,BOOK],cwd=root,env=env,check=True,timeout=180)
   assert s.calls.count('asset/upload')==s.calls.count('filetree/createDocWithMd')==1
   import io
   with Image.open(io.BytesIO(next(iter(s.uploaded_files.values())))) as got:assert got.convert('RGB').tobytes()==im.tobytes()
   with pkg.open('rb') as f:results[name]=hashlib.file_digest(f,'sha256').hexdigest()
   print('PASS',name,flush=True)
 finally:case.doCleanups()
Path('../FlowDeck-OCR-SiYuan.json').write_text(json.dumps(dict(packages=results,service='loopback',checks=['Chinese OCR','2026','12.5 mg/L','asset match','one upload','original pixels','one embedded image']),indent=2))
