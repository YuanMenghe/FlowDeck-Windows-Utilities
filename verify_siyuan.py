"""Offline export checks or opt-in kernel verification on local Docker Desktop."""
import io,os,sys,tarfile,subprocess,secrets,json,time,tempfile,re,socketserver,threading
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"src"))
import siyuan as sy
import sharehtml,note_search,note_export,notes_ui

DOCKER=["docker","--host","npipe:////./pipe/dockerDesktopLinuxEngine"]
IMAGE="b3log/siyuan:latest"

def docker(*args,required=True):
    p=subprocess.run(DOCKER+list(args),capture_output=True,timeout=45)
    if p.returncode and required:
        raise RuntimeError("Docker "+args[0]+" failed. Check Docker Desktop and the local SiYuan image.")
    return p.stdout if not p.returncode else b""

def token_for_disposable_kernel(cid):
    data=docker("exec",cid,"tar","cf","-","/siyuan/workspace/conf/conf.json",required=False)
    if not data:return None
    with tarfile.open(fileobj=io.BytesIO(data),mode="r:*") as archive:
        cfg=json.load(archive.extractfile(archive.next()))
    return (cfg.get("api") or {}).get("token")

class Bridge(socketserver.StreamRequestHandler):
    # One HTTP request per connection, only to loopback inside our networkless container.
    def handle(self):
        self.connection.settimeout(12)
        header=[]
        size=0
        while True:
            line=self.rfile.readline(8192)
            if not line or len(header)>50:return
            if line==b"\r\n":break
            if line.lower().startswith(b"content-length:"):size=int(line.split(b":")[1])
            if not line.lower().startswith(b"connection:"):header.append(line)
        if not 0<=size<=20*1024**2 or not header or not header[0].startswith(b"POST /api/"):return
        data=b"".join(header)+b"Connection: close\r\n\r\n"+self.rfile.read(size)
        p=subprocess.run(DOCKER+["exec","-i",self.server.cid,"nc","127.0.0.1","6806"],
                         input=data,capture_output=True,timeout=11)
        self.wfile.write(p.stdout)

@contextmanager
def disposable():
    tag="flowdeck-test-"+secrets.token_hex(8)
    image=docker("image","inspect",IMAGE,"--format","{{.Id}}").strip().decode()
    print("Image",image,flush=True)
    bridge=socketserver.ThreadingTCPServer(("127.0.0.1",0),Bridge)
    thread=None
    cid=None
    try:
        cid=docker("run","-d","--rm","--name",tag,"--network","none",
                   "--tmpfs","/siyuan/workspace:rw,mode=1777,size=512m",
                   "--memory","768m",image,"serve","--workspace=/siyuan/workspace","--port=6806",
                   "--accessAuthCode="+secrets.token_hex(24)).decode().strip()
        assert re.fullmatch("[0-9a-f]{64}",cid)
        bridge.cid=cid
        thread=threading.Thread(target=bridge.serve_forever,daemon=True)
        thread.start()
        url="http://127.0.0.1:"+str(bridge.server_address[1])
        problem="kernel config not ready"
        for _ in range(30):
            time.sleep(1 if not _ else .8)
            if docker("inspect","--format","{{.State.Running}}",cid,required=False).strip()!=b"true":
                raise RuntimeError("kernel exited")
            try:
                token=token_for_disposable_kernel(cid)
                if not token:continue
                test=sy.Client(url,token)
                version=test._post("system/version",{})
                if not isinstance(version,str):continue
            except sy.Error as e:
                problem=str(e)
                continue
            except (ValueError,tarfile.TarError):
                continue
            print("Kernel",version,flush=True)
            yield test
            return
        raise RuntimeError(problem)
    finally:
        if thread:bridge.shutdown()
        bridge.server_close()
        if cid:
            docker("rm","-f",cid,required=False)
            assert not docker("ps","-aq","--filter","id="+cid).strip()
        print("Disposed temporary kernel and loopback bridge",flush=True)

def retry_read(test):
    for _ in range(12):
        try:
            value=test()
            if value:return value
        except sy.Error:pass
        time.sleep(.35)
    raise AssertionError("Timed out waiting for committed test data")

def result_recovery(client,tmp):
    """Submit once, discard a committed response, then use only read-back APIs."""
    import result_note
    folder=tmp/"recovery"
    folder.mkdir()
    source=folder/"原件.txt"
    source.write_text("Original 12.5%",encoding="utf8")
    dest=folder/"sample.md"
    photos=folder/"sample_assets"
    photos.mkdir()
    (photos/"image.png").write_bytes((ROOT/"icons/petal32.png").read_bytes())
    dest.write_text("译文 12.5%\n![图](sample_assets/image.png)\n核对结束",encoding="utf8")
    result=result_note.Result(dest,result_note.snapshot(source),"译文")
    body=result_note.readable(result.output)
    pictures,missing=result_note.candidates(result.output,body)
    assert len(pictures)==1 and not missing
    committed=[]
    create=client._create
    def lost_reply(*args):
        committed.append(create(*args))
        raise sy.Unconfirmed("模拟写入成功后丢失回执")
    with patch.object(client,"_create",side_effect=lost_reply):
        try:result.send(client,agreed=True,include=True,body=body,pictures=pictures)
        except sy.Error:
            assert result.receipt and len(committed)==1 and not result.doc_id
        else:raise AssertionError("Lost reply was treated as a success")
    assert len(result.assets)==3
    request=client._post
    def only_reads(route,*args,**kwargs):
        assert route in {"filetree/getIDsByHPath","query/sql","export/exportMdContent","file/getFile"},route
        if route=="query/sql":
            assert args[0]=={"stmt":"SELECT id, type, content, hpath, box FROM blocks WHERE type='d' "
                             f"AND id='{committed[0]}' LIMIT 1"}
        elif route=="export/exportMdContent":
            assert args[0]=={"id":committed[0]}
        elif route=="file/getFile":
            assert args[0]["path"] in {"/data/"+path for path in result.assets}
        return request(route,*args,**kwargs)
    with patch.object(client,"_post",side_effect=only_reads):
        retry_read(lambda:client.check_creation(result.receipt))
        assert result.verify(client)==committed[0] and not result.receipt
        assert result.verify(client)==committed[0]
    print("PASS original, translation, image, lost receipt and read-only recheck",flush=True)


def check_exports(tmp,token,host):
    from zipfile import ZipFile
    from docx import Document
    from PIL import Image
    from xml.etree import ElementTree
    with ZipFile(tmp/"export.zip") as z:
        assert z.testzip() is None
        page=z.read("index.html").decode("utf8")
        assert all(s in page for s in ("合成样本","12.5%","data:image/","<table"))
        assert token not in page and host not in page
        images=[p for p in z.namelist() if p.startswith("images/")]
        assert len(images)==1
        with Image.open(io.BytesIO(z.read(images[0]))) as image:
            image.verify()
    doc=Document(tmp/"export.docx")
    assert any("合成内容" in p.text for p in doc.paragraphs)
    assert any([cell.text.strip() for cell in row.cells]==["合成样本","12.5%"]
               for table in doc.tables for row in table.rows)
    assert len(doc.inline_shapes)==1
    with ZipFile(tmp/"export.docx") as z:
        for name in z.namelist():
            if not name.endswith((".rels",".xml")):continue
            data=z.read(name)
            assert token.encode() not in data and host.encode() not in data
            if name.endswith(".rels"):
                assert not any(r.get("TargetMode")=="External" for r in ElementTree.fromstring(data))
    print("PASS ZIP and DOCX reopened with table, percentage and embedded image",flush=True)


def run(client,tmp):
    try:
        sy.Client(client.u.geturl(),"synthetic-wrong-token").notebooks()
    except sy.Error:pass
    else:raise AssertionError("Expected the kernel to reject invalid credentials")
    client._post("notebook/createNotebook",{"name":"FlowDeck Test"})
    book=retry_read(lambda:next((x["id"] for x in client.notebooks() if x["name"]=="FlowDeck Test"),None))
    result=sy.setup_connection(client.u.geturl(),client.token,book,True,{},True,
                               expected_name="FlowDeck Test")
    print("Probe",[(step["step"],step["ok"],step["detail"]) for step in result["steps"]],flush=True)
    assert result["success"] and result["cleaned"]
    assert client.token.encode() not in sy.config_path().read_bytes()
    reload=sy.Client.from_config()
    assert reload.quick and reload.notebook==book
    retry_read(lambda:not reload.search("FlowDeckTest"))
    marker="FlowDeck验收"+secrets.token_hex(4)
    key=reload.save(text="合成内容 12.5% & example",title=marker)["id"]
    doc=retry_read(lambda:next((r for r in reload.search(marker) if r["id"]==key),None))
    assert doc["notebook"]==book
    assert note_search.find(reload,note_search.browser_url(reload,key))[0]["id"]==key
    png=(ROOT/"icons/petal32.png").read_bytes()
    assert reload.save_image_bytes(png,parent_id=key)["id"]==key
    reload.save(text="|项目|百分比|\n|---|---|\n|合成样本|12.5%|",markdown=True,parent_id=key)
    def committed():
        d=reload.export(key)
        if "assets/" in d["markdown"] and "合成样本" in d["markdown"]:return d
    d=retry_read(committed)
    for theme in sharehtml.THEMES:
        html,issues=sharehtml.render(d["title"],d["markdown"],reload.asset,theme=theme)
        assert "data:image/" in html and "合成样本" in html and "<table" in html and not issues,issues
        assert client.token not in html and client.u.netloc not in html
        notes_ui.publish(tmp/(theme+".html"),html)
    note_export.export(reload,key,tmp/"export.zip",theme="暖纸")
    note_export.export(reload,key,tmp/"export.docx")
    check_exports(tmp,client.token,client.u.netloc)
    import note_import,webclip_ui,pymupdf
    md=tmp/"sample.md"
    image=tmp/"sample.png"
    pdf=tmp/"sample.pdf"
    image.write_bytes(png)
    md.write_text("附件样本\n\n![图片](sample.png)",encoding="utf8")
    with pymupdf.open() as document:
        document.new_page().insert_text((30,30),"FlowDeck sample")
        document.save(pdf)
    result=note_import.import_files(reload,note_import.preview([md,image,pdf]),agreed=True)
    assert result["uploads"]==2 and not result["missing"]
    imported=retry_read(lambda:reload.export(result["id"])["markdown"])
    assert "附件样本" in imported and ".pdf" in imported and ".png" in imported
    clip=webclip_ui.Clip("样本","测试网页\n\nPLACEHOLDER",[],[("PLACEHOLDER",png)],"")
    key=webclip_ui.save_clip(reload,clip,"选区测试",True,confirmed=True)["id"]
    body=retry_read(lambda:reload.export(key)["markdown"])
    assert "测试网页" in body and "assets/" in body and "PLACEHOLDER" not in body
    result_recovery(reload,tmp)
    print("PASS encrypted settings, search, link, text, PNG, table, HTML, ZIP, Word, Markdown, PDF, web clip",flush=True)

def disconnected(tmp):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=p.chromium.executable_path,headless=True,
                args=["--disable-background-networking","--disable-component-update"])
        try:
            page=browser.new_page(offline=True,service_workers="block")
            requests=[]
            page.on("request",lambda r:requests.append(r.url) if not r.url.startswith("file:") else None)
            for theme in sharehtml.THEMES:
                page.goto((tmp/(theme+".html")).as_uri())
                assert "合成样本" in page.locator("table").inner_text()
                assert page.locator("img").first.evaluate("img=>img.naturalWidth")>0
            assert not requests
        finally:browser.close()
    print("PASS disconnected Chromium after kernel shutdown, 3 themes, no network requests")

def offline_exports(edition):
    """Run the shipping interpreter and modules without Office, Docker or a network."""
    import zipfile,hashlib
    if edition not in ("Documents","Offline"):raise ValueError("Expected Documents or Offline")
    package=ROOT.parent/f"FlowDeck-{edition}.zip"
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        with package.open("rb") as source:
            digest=hashlib.file_digest(source,"sha256").hexdigest()
            source.seek(0)
            with zipfile.ZipFile(source) as z:z.extractall(root)
        (root/"sample.png").write_bytes((ROOT/"icons/petal32.png").read_bytes())
        env={key:os.environ[key] for key in ("SystemRoot","WINDIR","TEMP","TMP")}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),APPDATA=str(root/"profile"),
                   LOCALAPPDATA=str(root/"profile"))
        code=r"""
from pathlib import Path
import sys,shutil
sys.path.insert(0,str(Path.cwd()/'src'))
import sharehtml,note_export
assert not shutil.which('pandoc')
assert Path(sharehtml.__file__).resolve().is_relative_to(Path.cwd())
md="合成内容 12.5% & example\n\n![示例](assets/pic.png)\n\n|项目|百分比|\n|---|---|\n|合成样本|12.5%|"
md+="\n\n[内部](http://127.0.0.1:6806/private)\n\nAPI 令牌：dummy-token"
draft=sharehtml.prepare("离线测试",md,lambda _:Path("sample.png").read_bytes())
for ext in ('zip','docx'):
    note_export.export_reviewed(draft,Path.cwd()/('export.'+ext))
"""
        subprocess.run([root/"runtime/python.exe","-B","-X","utf8","-c",code],
                       env=env,cwd=root,check=True,timeout=60)
        check_exports(root,"dummy-token","127.0.0.1:6806")
        print(edition,digest,flush=True)


if __name__=="__main__":
    if not __debug__:sys.exit("Do not disable assertions")
    if sys.argv[1:]==["--offline-exports"]:
        for edition in ("Documents","Offline"):offline_exports(edition)
        sys.exit(0)
    if sys.argv[1:]!=["--disposable-docker"]:sys.exit("Choose --offline-exports or --disposable-docker")
    with tempfile.TemporaryDirectory() as tmp:
        with patch.dict(os.environ,LOCALAPPDATA=tmp),disposable() as c:
            run(c,Path(tmp))
        disconnected(Path(tmp))
