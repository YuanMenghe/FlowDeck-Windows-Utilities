"""Synthetic DOCX via loopback SiYuan to offline Chromium. Run after building Basic."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base/'src'))
sys.path.append(str(base.parent/'FlowDeck-Basic.zip'/'runtime'))
if __name__!='__main__' or not __debug__:raise SystemExit("Run python -B verify_result_share.py")
from PIL import Image
from docx import Document
from unittest.mock import patch
from playwright.sync_api import sync_playwright
import test_result_note as t,convert_local,sharehtml,result_note as rn,siyuan as sy
import note_export,zipfile
from verify_siyuan import result_recovery
case=t.Results()
case.setUp()
try:
 case.s.uploaded_files={}
 create=case.client._create
 def indexed(*args):
    key=create(*args)
    case.s.resolve_rows[0]["hpath"]=case.s.title
    title=case.s.title[1:]
    stamp="2026-01-01T00:00:00Z"
    header=f"---\ntitle: {title}\ndate: {stamp}\nlastmod: {stamp}\n---\n\n# {title}\n\n"
    case.s.content=(header+case.s.content+"\n").replace("\n","\r\n")
    return key
 with patch.object(case.client,"_create",side_effect=indexed):
    result_recovery(case.client,case.config.parent)
 assert case.s.calls.count("asset/upload")==3
 assert case.s.calls.count("filetree/createDocWithMd")==1
 assert case.s.calls.count("file/getFile")==6
finally:case.doCleanups()
with TemporaryDirectory() as out:
 import shutil
 for backend in (('pandoc','local') if shutil.which("pandoc") else ('local',)):
  case=t.Results()
  case.setUp()
  try:
   root=case.config.parent
   img=root/'image.png'
   Image.new('RGB',(120,48),'red').save(img)
   doc=Document()
   doc.add_paragraph('Before')
   doc.add_picture(str(img))
   doc.add_paragraph('After')
   doc.save(root/'demo.docx')
   which=shutil.which
   def find(name,*a,**kw):
    return None if backend=='local' and name=='pandoc' else which(name,*a,**kw)
   with patch.object(shutil,'which',side_effect=find):
    dest=convert_local.convert(root/'demo.docx',root/'中文 核对 (1).md')
    case.s.uploaded_files={}
    result=rn.Result(dest,None,'转换结果')
    body=rn.readable(result.output)
    photos,missing=rn.candidates(result.output,body)
    assert not missing and len(photos)==1,(backend,body)
    result.send(case.client,agreed=True,body=body,pictures=photos)
    case.s.resolve_rows[0]['hpath']=case.s.title
    result.verify(case.client)
    imported=sy.export_body(case.client._export(result.doc_id))
    for theme in sharehtml.THEMES:
     html,_=sharehtml.render('demo',imported,case.client.asset,theme)
     (Path(out)/(backend+theme+'.html')).write_text(html,encoding='utf8')
    attached=case.client.upload_attachment(b'approved sample','txt')
    private=case.client.upload_attachment(b'excluded sample','txt')
    case.s.content+=f'\n\n[材料]({attached})\n\n[未选择]({private})'
    choices=note_export.attachment_choices(case.client.export(result.doc_id))
    assert attached in choices and private in choices
    archive=Path(out)/(backend+'.zip')
    note_export.export(case.client,result.doc_id,archive,attachments=[attached])
    with zipfile.ZipFile(archive) as z:
     assert z.read("attachments/file-001.txt")==b"approved sample"
     assert all(b"excluded sample" not in z.read(k) and private.encode() not in z.read(k) for k in z.namelist())
     z.extractall(Path(out)/backend)
  finally:case.doCleanups()
 with sync_playwright() as p:
  browser=p.chromium.launch(executable_path=p.chromium.executable_path,headless=True,args=['--disable-background-networking','--disable-component-update'])
  page=browser.new_page(offline=True,service_workers='block')
  net=[]
  page.on('request',lambda req:net.append(req.url) if not req.url.startswith('file:') else None)
  for file in Path(out).glob('*.html'):
   page.goto(file.as_uri())
   assert page.locator('img').count()==1
   assert page.locator('img').evaluate('im=>im.naturalWidth')==120
   assert 'Before' in page.locator('article').inner_text() and 'After' in page.locator('article').inner_text()
   print('PASS',file.name)
  for file in Path(out).glob('*/index.html'):
   page.goto(file.as_uri())
   with page.context.expect_page(timeout=5000) as event:
    page.locator('a[target="_blank"]').click()
   child=event.value
   assert child.inner_text('body').strip()=='approved sample'
   child.close()
   assert page.url==file.as_uri()
   print('PASS selected attachment',file.parent.name)
  assert not net
  print('PASS offline after source and server removal')
  browser.close()
