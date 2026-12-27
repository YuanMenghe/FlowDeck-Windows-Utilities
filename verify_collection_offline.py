"""Read a packaged collection offline after disposing of a loopback SiYuan stand-in."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from test_siyuan import BOOK, DOC, Test

CLIENT = r"""
import io, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'src'))
import siyuan as sy
assert sy.config_path().is_relative_to(Path.cwd() / 'profile')
assert Path(sy.__file__).resolve() == Path.cwd() / 'src/siyuan.py'
url, book, doc, mode = sys.argv[1:]
if mode == 'setup':
    assert sy.load_config() == {}
    result = sy.setup_connection(url, 'dummy-key', book, False, {}, True)
    assert result['success'] and result['cleaned']
    assert b'dummy-key' not in sy.config_path().read_bytes()
    sys.exit()
client = sy.Client.from_config()
assert client.notebook == book and client.u.geturl() == url
if mode == 'export':
    import sharehtml
    import tkinter.filedialog
    from unittest.mock import patch
    import notes_ui
    note = client.export(doc)
    draft = sharehtml.prepare(note['title'], note['markdown'], client.asset)
    html, warnings = draft.output()
    assert 'data:image/png' in html and '<table' in html
    assert len(draft.gaps)==2 and all('附图位置' in draft.gap_location(i) for i in draft.gaps)
    assert any('图片未导出' in warning for warning in warnings)
    for private in (url, 'dummy-key', doc, 'assets/', 'nas.local', 'render.invalid',
                    'fixture-offline.png', '内网附件原名'):
        assert private not in html
    ui = notes_ui.Window()
    ui.root.withdraw()
    try:
        ui.review_html(('合成网页',html,warnings,draft))
        Path('preview-ready').touch()
        deadline=time.monotonic()+15
        while not Path('service-stopped').exists() and time.monotonic()<deadline:
            time.sleep(.02)
        assert Path('service-stopped').exists()
        old=Path.cwd()/'existing.html'
        old.write_bytes(b'previous file')
        output=Path.cwd()/'read.html'
        with patch.object(tkinter.filedialog,'asksaveasfilename',side_effect=[str(old),str(output)]) as dialog:
            for index in range(2):
                button=next(b for b in ui.buttons if b.cget('text')=='另存 HTML')
                button.invoke()
                expiry=time.monotonic()+10
                while ui.busy and time.monotonic()<expiry:
                    ui.root.update()
                    time.sleep(.01)
                assert not ui.busy
                assert old.read_bytes()==b'previous file'
                if not index:
                    assert '文件已存在' in ui.msg.get() and not output.exists()
            assert all(call.kwargs['confirmoverwrite'] is False for call in dialog.call_args_list)
        assert output.read_bytes()==html.encode('utf8')
    finally:
        ui.root.destroy()
    sys.exit()
import notes_ui
from PIL import Image
os.environ.update(FLOWDECK_COLLECTION_SOURCE=mode, FLOWDECK_SOURCE_VIEW='')
ui = notes_ui.Window()
ui.root.withdraw()
if mode == 'capture':
    buf = io.BytesIO()
    Image.new('RGB',(47,23),'teal').save(buf,format='PNG')
    ui.start('image',buf.getvalue())
else:
    ui.start('text',('剪贴样本' if mode == 'clipboard' else '历史样本').encode())
button = ui.buttons[0 if mode=='clipboard' else 3]
button.invoke()
button.invoke()
deadline = time.monotonic()+10
while ui.busy and time.monotonic()<deadline:
    ui.root.update()
    time.sleep(.01)
assert not ui.busy
if mode == 'clipboard':
    client.remember(client.resolve(doc))
    client = sy.Client.from_config()
    client.save(text='| 项目 | 比例 |\n|---|---|\n| 合成样本 | 12.5% |\n\n'
                '[内网原文](http://nas.local/fixture)\n\n## 附图位置\n\n'
                '![内网附件原名](assets/fixture-offline.png)\n\n'
                '![外部图](https://render.invalid/fixture.png)',
                parent_id=doc, markdown=True)
ui.root.destroy()
"""


def run(edition, browser, packages=ROOT.parent):
    path = packages / f"FlowDeck-{edition}.zip"
    with tempfile.TemporaryDirectory(dir=packages) as tmp:
        root = Path(tmp).resolve()
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if edition in ("Personal","Compact"):
                assert digest==json.loads(path.with_suffix(".json").read_text("utf8"))["sha256"]
            stream.seek(0)
            with zipfile.ZipFile(stream) as z:
                z.extractall(root)
        env = {k: os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),
                   LOCALAPPDATA=str(root/"profile"), APPDATA=str(root/"profile"))
        case = Test()
        try:
            case.setUp()
            server = case.s
            server.uploaded_files = {'assets/fixture-offline.png': b'Corrupt image fixture'}
            def command(mode):
                return [root/"runtime/python.exe","-I","-B","-X","utf8","-c",CLIENT,
                        f"http://127.0.0.1:{server.server_port}",BOOK,DOC,mode]
            for mode in ("setup","clipboard","history","capture"):
                print(edition, mode, flush=True)
                subprocess.run(command(mode),env=env,cwd=root,check=True,timeout=40)
                if mode == "setup":
                    assert not server.exists
                    server.calls.clear()
            with subprocess.Popen(command("export"),env=env,cwd=root) as child:
                try:
                    deadline=time.monotonic()+30
                    while not (root/"preview-ready").is_file() and child.poll() is None and time.monotonic()<deadline:
                        time.sleep(.03)
                    assert (root/"preview-ready").is_file()
                    for key, count in {"filetree/createDocWithMd":1, "block/appendBlock":3,
                                       "asset/upload":1,"file/getFile":2}.items():
                        assert server.calls.count(key)==count, server.calls
                    case.doCleanups()
                    (root/"service-stopped").touch()
                    assert child.wait(30)==0
                finally:
                    if child.poll() is None:
                        child.kill()
        finally:
            case.doCleanups()
        source = (root/"read.html").as_uri()
        context = browser.new_context(offline=True,service_workers="block")
        try:
            requests = []
            page = context.new_page()
            page.on("request",lambda r: requests.append(r.url))
            page.goto(source)
            body = page.locator("article").inner_text()
            for key in ("剪贴样本","历史样本","12.5%"):
                assert body.count(key)==1, body
            assert "合成样本" in page.locator("table").inner_text()
            assert page.locator("img").evaluate("img=>[img.naturalWidth,img.naturalHeight]")==[47,23]
            assert "内网原文" in body and page.get_by_text("内网原文",exact=True).count()==1
            assert page.locator("a[href^='http']").count()==0
            assert page.locator("article .missing").count()==2
            for link in page.locator(".gaps a").all():
                target = link.get_attribute("href")
                assert target.startswith("#missing-") and page.locator(target).count()==1
                link.click()
                assert page.url.endswith(target)
            assert requests==[source], requests
        finally:
            context.close()
        print(edition, "offline OK", flush=True)
        return dict(sha256=digest, processes=5, append_count=3, external_requests=0,
                    save_after_disconnect=True, existing_target_preserved=True,
                    missing_image_links=2, private_link_stripped=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--packages",type=Path,default=ROOT.parent)
    parser.add_argument("editions",nargs="*",default=["Basic","OCR","Documents","Offline"])
    args=parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=pw.chromium.executable_path,headless=True,
                                    args=["--disable-background-networking","--disable-component-update"])
        try:
            report = {v: run(v,browser,args.packages) for v in args.editions}
        finally:
            browser.close()
    (args.packages/"FlowDeck-collection-offline.json").write_text(
        json.dumps(dict(loopback_mock=True, editions=report),indent=2),"utf8")
