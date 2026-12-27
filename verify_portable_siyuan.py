"""Exercise a portable ZIP against loopback, with isolated DPAPI state."""
import os,sys,subprocess,tempfile,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"src"))
from test_siyuan import Test,BOOK,DOC

def check_browser(browser, root):
    import shutil
    for theme in ("浅色","暖纸","深色"):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"离线 分享.html"
            shutil.copyfile(root/(theme+".html"),path)
            context=browser.new_context(offline=True,service_workers="block")
            try:
                requests=[]
                context.on("request",lambda r:requests.append(r.url))
                page=context.new_page()
                page.goto(path.as_uri())
                assert requests==[page.url],requests
                assert page.locator("body").inner_text().count("独立收藏样本")==1
                assert "〔已隐藏〕，公开摘要" in page.locator("body").inner_text()
                assert "internalSample" not in page.content()
                assert "PrivateMarker" not in page.content()
                assert "接口说明保留" in page.locator("body").inner_text()
                assert "12.50%" in page.locator("table").first.inner_text()
                assert "〔已隐藏〕" in page.locator("table").last.inner_text()
                assert page.locator("img").count()==1
                assert page.locator("img").evaluate("""async img=>{
                    await img.decode();
                    const c=document.createElement('canvas').getContext('2d');
                    c.drawImage(img,0,0);
                    return [img.naturalWidth,img.naturalHeight,...c.getImageData(2,2,1,1).data]
                }""")==[29,19,0,128,128,255]
                assert requests==[page.url],requests
            finally:
                context.close()
    print("PASS moved HTML in offline Chromium, all three themes")


def extensions(run,server,root,*,paged=False):
    """Use only generated input and the loopback notebook. No live clipboard."""
    server.index_created=True
    server.uploaded_files={}
    start=len(server.calls)
    run(r"""
import base64,webclip_ui as web,note_import as imp,pymupdf
from PIL import Image
client=sy.Client.from_config()
pic=Path("插图.png")
Image.new("RGB",(37,23),"teal").save(pic)
source="https://example.org/article"
raw=("SourceURL:"+source+"\r\n<!--StartFragment--><h1>网页样本</h1>"
     "<p>项目进度 37%</p><script>untrustedScript()</script>"
     "<img src='https://example.invalid/tracker.png'>"
     "<img src='data:image/png;base64,"+base64.b64encode(pic.read_bytes()).decode()+"'>"
     "<!--EndFragment-->").encode()
clip=web.parse_clip(raw)
assert clip.source==source and len(clip.images)==1 and clip.warnings
assert 'untrustedScript' not in clip.text and 'tracker.png' not in clip.text
pdf=Path("报告.pdf")
with pymupdf.open() as doc:
    doc.new_page().insert_text((42,50),"Attachment 12.50%")
    doc.save(pdf)
md=Path("导入.md")
md.write_text("# 测试项目\n\n二级资料 12.50%\n\n![选择](插图.png)\n\n![未选择](未授权.png)","utf8")
Path("未授权.png").write_bytes(b"not selected")
for action in (lambda:web.save_clip(client,clip,'测试',True),
               lambda:imp.import_files(client,imp.preview([md,pic,pdf]))):
    try: action()
    except sy.Error: pass
    else: raise AssertionError("missing consent accepted")
Path("fragment.bin").write_bytes(raw)
""")
    assert not server.calls[start:]
    run(r"""
import webclip_ui as web,note_export as ex
client=sy.Client.from_config()
clip=web.parse_clip(Path("fragment.bin").read_bytes())
web.save_clip(client,clip,"剪藏测试",True,confirmed=True)
doc=os.environ["SAMPLE_DOC"]
body=client.export(doc)["markdown"]
assert clip.source in body and "项目进度" in body and "untrustedScript" not in body
ex.export(client,doc,Path("web.zip"))
""")
    assert len(server.uploaded_files)==1
    server.uploaded_files.clear()
    run(r"""
import note_import as imp
client=sy.Client.from_config()
files=imp.preview([Path(n).resolve() for n in ("导入.md","插图.png","报告.pdf")])
r=imp.import_files(client,files,agreed=True)
assert (r["uploads"],r["missing"])==(2,1),r
""")
    assert len(server.uploaded_files)==2 and "未授权.png" not in server.content
    pdf,=[p for p in server.uploaded_files if p.endswith(".pdf")]
    original=server.uploaded_files[pdf]
    assert original==(root/"报告.pdf").read_bytes()
    if paged:
        server.content+=f"\n\n[报告.pdf]({pdf}#page=1)\n\n[报告.pdf]({pdf}#private-marker)"
    run(r"""
import note_export as ex,json
client=sy.Client.from_config()
doc=os.environ["SAMPLE_DOC"]
where=client.resolve(doc)
data=client.export_selected(where)
revision=ex._revision(data)
choices=ex.attachment_choices(data)
assert len(choices)==1 and choices[0].endswith(".pdf")
from unittest.mock import patch
with patch.object(sy.Client,"asset",autospec=True,side_effect=sy.Client.asset) as fetch:
    ex.export(client,doc,Path("default.zip"))
    ex.export(client,doc,Path("copy.docx"))
    assert fetch.call_count and all(call.args[1] not in choices for call in fetch.call_args_list)
versions=ex.original_versions(client,where,revision,choices,choices)
Path("review.json").write_text(json.dumps({k:[size,digest.hex()] for k,(size,digest) in versions.items()}))
ex.export(client,doc,Path("selected.zip"),location=where,expected=revision,
          attachments=choices,versions=versions)
""")
    server.uploaded_files[pdf]=original[:10]+bytes([original[10]^1])+original[11:]
    run(r"""
import note_export as ex,json
client=sy.Client.from_config()
doc=os.environ["SAMPLE_DOC"]
data=client.export(doc)
choices=ex.attachment_choices(data)
versions={k:(size,bytes.fromhex(digest)) for k,(size,digest) in json.loads(Path("review.json").read_text()).items()}
try:ex.export(client,doc,Path("changed.zip"),attachments=choices,versions=versions)
except ValueError as exc:assert "已变化" in str(exc),exc
else:raise AssertionError("changed attachment published")
assert not Path("changed.zip").exists() and not list(Path.cwd().glob(".fd-share-*"))
""")
    assert server.calls[start:].count("asset/upload")==3
    assert server.calls[start:].count("filetree/createDocWithMd")==2


def disconnected(browser,root,*,paged=False):
    from docx import Document
    doc=Document(root/"copy.docx")
    assert len(doc.inline_shapes)==1 and any("12.50%" in p.text for p in doc.paragraphs)
    assert all("报告.pdf" not in p.text for p in doc.paragraphs)
    for name in ("web","default","selected"):
        with zipfile.ZipFile(root/(name+".zip")) as z,tempfile.TemporaryDirectory() as folder:
            expected={"index.html","images/image-001.png","阅读说明.txt"}
            if name=="selected":
                expected.add("attachments/file-001.pdf")
                assert z.read("attachments/file-001.pdf")== (root/"报告.pdf").read_bytes()
            assert set(z.namelist())==expected,z.namelist()
            html=z.read("index.html").decode()
            assert "报告.pdf" not in html and "报告.pdf" not in z.read("阅读说明.txt").decode("utf-8-sig")
            assert not any(s in html for s in ("untrustedScript","tracker.png","dummy-key","127.0.0.1",str(root)))
            z.extractall(folder)
            pagefile=Path(folder)/"index.html"
            context=browser.new_context(offline=True,service_workers="block")
            try:
                requests=[]
                context.on("request",lambda r:requests.append(r.url))
                page=context.new_page()
                page.goto(pagefile.as_uri())
                body=page.locator("body").inner_text()
                assert ("项目进度" if name=="web" else "12.50%") in body,body[:120]
                links=page.locator('a[href^="attachments/"]')
                if name=="selected":
                    import pymupdf
                    expected_links=["attachments/file-001.pdf"]
                    if paged:expected_links.append("attachments/file-001.pdf#page=1")
                    assert [link.get_attribute("href") for link in links.all()]==expected_links
                    assert "private-marker" not in html
                    with pymupdf.open(Path(folder)/expected_links[0]) as pdf:
                        assert len(pdf)==1 and "Attachment 12.50%" in pdf[0].get_text()
                else:
                    assert links.count()==0
                    if name=="default":assert "附件未导出" in body and "报告.pdf" not in body
                assert page.locator("img").count()==1
                assert page.locator("img").evaluate("async i=>{await i.decode();return [i.naturalWidth,i.naturalHeight]}")==[37,23]
                assert requests==[page.url],requests
            finally:context.close()
    print("PASS web, Markdown, selected PDF, changed asset rejection, DOCX and three offline ZIPs")


def main(edition="Basic", *, browser=None, directory=None):
    if edition not in ("Basic","Basic-MSVC","OCR","Documents","Offline","Personal","Compact"):
        raise ValueError(edition)
    case=Test()
    try:
        case.setUp()
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as t:
            root=Path(t).resolve()
            import hashlib
            with ((directory or ROOT.parent)/f'FlowDeck-{edition}.zip').open('rb') as archive:
                digest=hashlib.file_digest(archive,'sha256').hexdigest()
                if edition=="Compact" and directory:
                    import json
                    expected=json.loads((directory/"packages.json").read_text("utf8"))
                    if expected["FlowDeck-Compact.zip"]["sha256"]!=digest:
                        raise ValueError("Compact checksum mismatch")
                archive.seek(0)
                with zipfile.ZipFile(archive) as z:z.extractall(root)
            env=dict(os.environ,LOCALAPPDATA=str(root/'isolated'),PATH=os.environ['SystemRoot']+'\\System32',SAMPLE_DOC=DOC)
            def run(code):
                subprocess.run([root/'runtime/python.exe','-B','-X','utf8','-c',"""
import sys,os
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
import siyuan as sy
assert sy.config_path().is_relative_to(Path.cwd()/'isolated')
assert Path(sy.__file__).is_relative_to(Path.cwd()/'src')
url,book=sys.argv[1:]
"""+code,'http://127.0.0.1:%d'%case.s.server_port,BOOK],env=env,cwd=root,check=True,timeout=25)
            run("""
assert sy.load_config()=={}
r=sy.setup_connection(url,'dummy-key',book,True,{},True,expected_name='本机样本')
assert r['success'] and r['cleaned']
assert b'dummy-key' not in sy.config_path().read_bytes()
print('isolated write and cleanup OK')
""")
            run("""
cfg=sy.load_config()
assert cfg['url']==url and cfg['notebook']==book and cfg['quick']
assert sy.Client.from_config().notebooks()[0]['id']==book
print('isolated restart OK')
""")
            case.s.books=[dict(id=BOOK,name="已改名")]
            before=len(case.s.calls)
            run("""
original=sy.config_path().read_bytes()
try:
    sy.setup_connection(url,'dummy-key',book,False,sy.load_config(),False,expected_name='本机样本')
except sy.Error as exc:
    assert '名称已变化' in str(exc)
else:
    raise AssertionError('renamed notebook accepted')
assert sy.config_path().read_bytes()==original
print('renamed destination refused OK')
""")
            assert case.s.calls[before:]==['notebook/lsNotebooks']
            del case.s.books
            case.s.count_reply=[{'remaining':1}]
            run("""
original=sy.config_path().read_bytes()
r=sy.setup_connection(url,'dummy-key',book,False,sy.load_config(),True)
assert not r['success'] and r['steps'][-1]['step']=='\u590d\u6838\u6e05\u7406'
assert sy.config_path().read_bytes()==original
print('isolated failure retained original OK')
""")
            assert case.s.calls.count('filetree/removeDoc')==2
            before=list(case.s.calls)
            run("""
import subprocess
old=sy.Client.from_config()
assert old.quick
subprocess.run([sys.executable,'-B','-c',
    "import sys;sys.path.insert(0,'src');import siyuan as sy;"
    "cfg=sy.load_config();assert cfg.pop('quick');sy.configure(**cfg)"],
    check=True,timeout=10)
assert not sy.Client.from_config().quick
try:
    old.save(text='synthetic')
except sy.StaleConnection:
    print('cross-process quick consent change blocked')
else:
    raise AssertionError('stale client sent a request')
""")
            assert case.s.calls==before
            from PIL import Image
            sample=root/'sample.png'
            Image.new("RGB",(29,19),"teal").save(sample)
            s=case.s
            s.uploaded_files={}
            s.exists=True
            s.title="/a/sample"
            s.content="synthetic"
            run(r"""
client=sy.Client.from_config()
doc=os.environ['SAMPLE_DOC']
client.save(text="独立收藏样本",parent_id=doc)
client.save(text="|项目|比例|\n|---|---|\n|甲|12.50%|",markdown=True,parent_id=doc)
""")
            assert s.content.count('独立收藏样本')==1 and '12.50%' in s.content
            before=list(s.calls)
            s.ambiguous_json="block/appendBlock"
            s.short_read="file/getFile"
            s.short_asset_once=True
            run("""
import sharehtml
client=sy.Client.from_config()
doc=os.environ['SAMPLE_DOC']
png=Path('sample.png').read_bytes()
try:
    client.save_image_bytes(png,parent_id=doc)
except sy.Unconfirmed as exc:
    receipt=exc
else:
    raise AssertionError('conflicting receipt accepted')
try:
    client.check_collection(receipt,png,image=True)
except sy.Error as exc:
    assert '不完整' in str(exc)
else:
    raise AssertionError('short asset accepted')
checked=client.check_collection(receipt,png,image=True)
assert checked['id']==doc and checked['append_match']=='tail'
print('image readback recovered')
""")
            assert s.calls[len(before):].count("block/appendBlock")==1
            assert s.calls[len(before):].count("asset/upload")==1
            assert s.calls[len(before):].count("file/getFile")==2
            uploaded,=s.uploaded_files
            assert s.uploaded_files[uploaded]==sample.read_bytes()
            assert s.content.count(uploaded)==1
            env["ASSET_PATH"]=uploaded
            sample.unlink()
            s.short_read="file/getFile"
            start=len(s.calls)
            run("""
import sharehtml
client=sy.Client.from_config()
data=client.export(os.environ['SAMPLE_DOC'])
table='|项目|API Key|比例|\\n|---|---|---|\\n|甲|hidden-example|12.50%|'
masked,issues=sharehtml.render("sample",table)
assert "hidden-example" not in masked and "〔已隐藏〕" in masked and "12.50%" in masked and issues
print("table credential masked")
def render():
    return sharehtml.render(data['title'],data['markdown'],client.asset)
page,warnings=render()
assert warnings and 'missing-1' in page and 'data:image/' not in page
page,warnings=render()
assert not warnings and 'data:image/' in page and 'synthetic' in page
assert os.environ['ASSET_PATH'] not in page and 'dummy-key' not in page
Path('share.html').write_text(page,'utf8')
print('share recovered')
""")
            assert s.calls[start:]==['export/exportMdContent','file/getFile','file/getFile']
            if browser is not None:
                run("""
import sharehtml,notes_ui
client=sy.Client.from_config()
data=client.export(os.environ['SAMPLE_DOC'])
for theme in sharehtml.THEMES:
    extra="\\n\\n## %One**Drive**%/internalSample.xlsx，公开摘要\\n\\n位置 ~/internalSample.pdf，保留"
    extra+="\\n\\n**API**：PrivateMarker123，接口说明保留\\n\\n`nas&#46;local/PrivateMarker`"
    extra+="\\n\\n|配置|值|\\n|---|---|\\n|API|PrivateMarker987|"
    page,issues=sharehtml.render(data['title'],data['markdown']+extra,client.asset,theme=theme)
    assert "PrivateMarker" not in page+str(issues)
    assert issues and "internalSample" not in page+str(issues)
    assert "，保留" in page and "missing-1" not in page
    assert all(key not in page for key in ['dummy-key','127.0.0.1',os.environ['ASSET_PATH'],str(Path.cwd())])
    notes_ui.publish(Path(theme+'.html'),page)
""")
            extended=edition in ("Personal","Compact") and browser is not None
            if extended:
                extensions(run,s,root,paged=edition=="Compact")
            case.s.shutdown()
            case.s.server_close()
            run("""
from html.parser import HTMLParser
from PIL import Image
import io,base64
class Images(HTMLParser):
    sizes=[]
    def handle_starttag(self,tag,attrs):
        if tag!='img':return
        src=dict(attrs)['src']
        assert src.startswith('data:image/')
        with Image.open(io.BytesIO(base64.b64decode(src.split(',',1)[1],validate=True))) as image:
            image.load()
            self.sizes.append(image.size)
reader=Images()
reader.feed(Path('share.html').read_text('utf8'))
reader.close()
assert reader.sizes==[(29,19)]
print('offline image decoded')
""")
            if browser is not None:check_browser(browser,root)
            if extended:disconnected(browser,root,paged=edition=="Compact")
            return digest
    finally:case.doCleanups()

if __name__ == "__main__":
    if not __debug__:sys.exit("Assertions required")
    compact=len(sys.argv)==3 and sys.argv[1]=="--browser-compact"
    if compact or sys.argv[1:] in (['--browser-all'],['--browser-personal']):
        directory=Path(sys.argv[2]).resolve() if compact else ROOT.parent
        personal=sys.argv[1]=='--browser-personal'
        import json
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=pw.chromium.executable_path,headless=True,
                args=['--disable-background-networking','--disable-component-update'])
            try:
                report=dict(chromium=browser.version,service="loopback",packages={},
                            themes=["浅色","暖纸","深色"],checks=["text","table","uploaded bytes","image size and pixel","only local HTML requested"])
                editions=("Compact",) if compact else ("Personal",) if personal else ("Basic","Basic-MSVC","OCR","Documents","Offline")
                for edition in editions:
                    print(edition,flush=True)
                    report['packages'][edition]=main(edition,browser=browser,directory=directory)
                if personal or compact:
                    report["extensions"]=["web","markdown","consent","zip-default","zip-pdf","changed-pdf","docx"]
                filename='FlowDeck-Personal-siyuan.json' if personal else 'FlowDeck-siyuan-browser.json'
                if compact:
                    report["extensions"].extend(["pdf-page-link","private-fragment-removed"])
                    filename="FlowDeck-Compact-siyuan.json"
                (directory/filename).write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
            finally:browser.close()
    else:main(*sys.argv[1:])
