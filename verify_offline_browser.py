"""Build synthetic pages with the portable package and read them offline in Edge."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from PIL import Image
from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent.parent
BUILD = r'''
import sys, io
sys.path.insert(0,'src')
from PIL import Image
from pathlib import Path
from notes_ui import publish
from sharehtml import prepare, image_key, THEMES

def png(color):
    buf=io.BytesIO()
    Image.new('RGB',(120,60),color).save(buf,'PNG')
    return buf.getvalue()

md="""## 季度汇总

| 部门 | 比例 |
| --- | --- |
| 甲组 | 12.30% |

![示意](assets/private-marker.png)

![补图](https://private-marker.invalid/missing.png)

[内部资料](http://192.168.0.1/private-marker)

**API 令牌**：private-marker

访问授权码：“离线 private-marker”，保留这一句。

密码：sample@private-marker!

令牌过期后重试

<script>document.title='private-marker'</script>
"""
for i,theme in enumerate(THEMES):
    draft=prepare('离线分享验收',md,lambda _:png('#00aa44'),theme=theme)
    assert list(draft.gaps)==[2]
    img=draft.image_groups()[0][0]
    draft.covers[image_key(img)]=[(0,0,60,60)]
    for state in ('gap','repaired'):
        if state=='repaired':draft.replace(2,png('#3481cc'))
        html,_=draft.output()
        assert img[0] not in html and 'private-marker' not in html
        publish(Path(sys.argv[1])/f'{i}-{state}.html',html)
'''

def check(page, path, width):
    page.set_viewport_size({'width':width,'height':860})
    page.goto(path.as_uri(),wait_until='load')
    assert page.title()=='离线分享验收',page.title()
    visible=page.locator('body').inner_text()
    assert 'private-marker' not in visible and '保留这一句' in visible and '令牌过期后重试' in visible
    assert page.locator('script,iframe,object,embed').count()==0
    assert page.locator('td').all_text_contents()==['甲组','12.30%']
    assert page.locator('a').evaluate_all("a=>a.every(x=>x.getAttribute('href').startsWith('#'))")
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    missing=path.stem.endswith('gap')
    assert page.locator('.missing').count()==int(missing)
    imgs=page.locator('article img')
    assert imgs.count()==(1 if missing else 2)
    for i in range(imgs.count()):
        img=imgs.nth(i)
        assert img.evaluate("x=>x.complete && x.naturalWidth===120 && x.naturalHeight===60")
        with Image.open(io.BytesIO(img.screenshot())) as shot:
            left,right=[shot.convert('RGB').getpixel((shot.width*k//4,shot.height//2)) for k in (1,3)]
            expected=((32,40,54),(0,170,68)) if not i else ((52,129,204),)*2
            assert (left,right)==expected,(left,right)
    return dict(file=path.name,width=width,images=imgs.count(),missing=missing)

def main():
    package=BASE/'FlowDeck-Basic.zip'
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        app=root/'portable'
        pages=root/'离线 页面'
        pages.mkdir()
        with zipfile.ZipFile(package) as archive:archive.extractall(app)
        env=dict(os.environ,LOCALAPPDATA=str(root/'profile'),APPDATA=str(root/'profile'),
                 PATH=str(Path(os.environ['WINDIR'])/'System32'))
        subprocess.run([app/'runtime/python.exe','-B','-X','utf8','-c',BUILD,pages],
                       cwd=app,env=env,check=True,timeout=90)
        files=sorted(pages.glob('*.html'))
        assert len(files)==6
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True,args=['--disable-background-networking'])
            context=browser.new_context(offline=True,service_workers='block',device_scale_factor=1)
            attempts=[]
            def inspect(request):
                if not request.url.startswith('data:') and request.url not in allowed:
                    attempts.append(request.resource_type)
            context.on('request',inspect)
            rows=[]
            for path in files:
                allowed={path.as_uri()}
                for width in (390,1366):
                    page=context.new_page()
                    rows.append(check(page,path,width))
                    page.close()
            assert not attempts,attempts
            report=dict(edge=browser.version,unexpected_requests=attempts,checks=rows)
            browser.close()
        with package.open('rb') as source:
            report['basic_sha256']=hashlib.file_digest(source,'sha256').hexdigest()
        (BASE/'FlowDeck-offline-browser.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        print(report['edge'],len(rows),'checks passed')

if __name__=='__main__':
    main()
