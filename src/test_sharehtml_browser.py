"""Read synthetic exports from temporary files in isolated, offline Chromium."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

from sharehtml import render, THEMES

EXAMPLE = """
# 组间数据与核对

> 长表格可以在窄屏单独滚动。页面正文不应跟随横向滚动。

| 名称 | 第一组的测量数值 | 第二组的测量数值 | 第三组的测量数值 | 记录状态 | 备注 |
|---|---|---|---|---|---|
| 甲 | 12.5% | 13.7% | 16.9% | 待核对 | 单位与原图一致 |

![文档](assets/diagram.png)
![跟踪器](https://tracker.invalid/collect)
[站外链接](https://bad.invalid/)

<script>window.leaked = true</script>
<img src="https://tracker.invalid/extra" onerror="window.leaked=true">
<iframe src="https://bad.invalid/"></iframe>

# 结论

未发布，仅作本地测试。
"""


@unittest.skipUnless(sync_playwright, "Optional browser regression requires playwright")
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw=sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        if not Path(cls.pw.chromium.executable_path).is_file():
            raise unittest.SkipTest("Chromium unavailable")
        cls.browser=cls.pw.chromium.launch(executable_path=cls.pw.chromium.executable_path,
            headless=True,args=["--disable-background-networking","--disable-component-update"])
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source=Path(tmp.name)/"share.html"
        self.context=self.browser.new_context(offline=True,service_workers="block")
        self.addCleanup(self.context.close)
        self.requests=[]
        def guard(route):
            if route.request.url.split("#")[0]==self.source.as_uri():
                return route.continue_()
            self.requests.append(route.request.url)
            route.abort()
        self.context.route("**/*",guard)
        self.page=self.context.new_page()

    def test_task_snapshot_offline(self):
        import shutil
        from unittest.mock import patch
        md="- [x] 已发\n- [ ] 待办\n  - [X] 核对\n- 普通"
        self.page.set_viewport_size({"width":360,"height":680})
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            for theme in THEMES:
                with self.subTest(exe=exe,theme=theme),patch("sharehtml.shutil.which",return_value=exe):
                    html,_=render("清单",md,theme=theme)
                    self.source.write_text(html,encoding="utf8")
                    self.page.goto(self.source.as_uri())
                    for media in ("screen","print"):
                        self.page.emulate_media(media=media)
                        self.assertEqual(self.page.locator(".task-state:visible").all_text_contents(),["☑","☐","☑"])
                        self.assertEqual(self.page.get_by_role("img",name="已完成",exact=True).count(),2)
                        self.assertEqual(self.page.get_by_role("img",name="未完成",exact=True).count(),1)
                        self.assertEqual(self.page.locator("input,button").count(),0)
                        self.assertFalse(self.page.evaluate("document.documentElement.scrollWidth>innerWidth"))
                    self.assertEqual(self.requests,[])

    def test_private_table_fragments_offline(self):
        from unittest.mock import patch
        import shutil
        body="""<table><tr><td>192.<mark>168</mark>.2.3/privateA</td>
<td>/vol<kbd>ume1</kbd>/privateB</td><td>api<small>_key</small>=privateC</td>
<td>12.50%</td></tr></table>"""
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            with self.subTest(exe=exe),patch("sharehtml.shutil.which",return_value=exe):
                html,_=render("分享",body)
                self.assertNotIn("private",html)
                self.source.write_text(html,encoding="utf8")
                self.page.goto(self.source.as_uri())
                self.assertEqual(self.page.locator("td").all_inner_texts(),["〔已隐藏〕"]*3+["12.50%"])
                self.assertEqual(self.requests,[])

    def test_table_credentials_offline(self):
        from unittest.mock import patch
        import shutil
        body="""|项目|API **Key**|比例|
|---|---|---|
|甲|privateA|12.50%|
|乙|![值](assets/privateB.png)|0.03%|

<table><tr><td rowspan="2">密<strong>码</strong>：</td>
<td><code>privateC</code></td><td>21</td></tr>
<tr><td><table><tr><td>privateD</td></tr></table></td><td>22</td></tr>
<tr><th>访问令牌</th><td>privateF</td><td>23</td></tr>
<tr><td>人数</td><td>35</td><td>24</td></tr></table>

<table><tr><th rowspan="2">编号</th><th colspan="2">API Token</th><th>合计</th></tr>
<tr><th>一</th><th>二</th><th>数值</th></tr>
<tr><td>33</td><td colspan="2">privateE</td><td>44</td></tr></table>

|名称|单位|
|---|---|
|随访|月|"""
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            with self.subTest(exe=exe),patch("sharehtml.shutil.which",return_value=exe):
                reads=[]
                html,warnings=render("分享",body,reads.append)
                self.assertEqual(reads,[])
                self.assertNotIn("private",html+str(warnings))
                self.assertIn("疑似凭据单元格",str(warnings))
                self.source.write_text(html,encoding="utf8")
                self.page.goto(self.source.as_uri())
                hidden="〔已隐藏〕"
                self.assertEqual(self.page.locator("td").all_inner_texts(),
                    ["甲",hidden,"12.50%","乙",hidden,"0.03%","密码：",hidden,"21",hidden,"22",
                     hidden,"23","人数","35","24","33",hidden,"44","随访","月"])
                self.assertEqual(self.requests,[])

    def test_merged_table_offline(self):
        from unittest.mock import patch
        import shutil
        table = """<table class="PRIVATE_C" onclick="PRIVATE_JS()">
<thead><tr><th rowspan="2">组别</th><th colspan="2">随访</th></tr>
<tr><th>首月</th><th>次月</th></tr></thead>
<tbody><tr><td><strong>甲组</strong></td><td>0.50%</td><td></td></tr>
<tr><td colspan="2">合计<br>例数</td><td>12</td></tr></tbody>
</table>"""
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            with self.subTest(exe=exe),patch("sharehtml.shutil.which",return_value=exe):
                html,_=render("表格","正文前\n\n"+table+"\n\n正文后")
                self.source.write_text(html,encoding="utf8")
                self.page.goto(self.source.as_uri())
                self.assertNotIn("PRIVATE_",html)
                self.assertEqual(self.page.locator("article table").count(),1)
                self.assertEqual(self.page.locator("tr").evaluate_all(
                    "rs=>rs.map(r=>Array.from(r.cells,c=>[c.innerText,c.rowSpan,c.colSpan]))"),
                    [[["组别",2,1],["随访",1,2]],[["首月",1,1],["次月",1,1]],
                     [["甲组",1,1],["0.50%",1,1],["",1,1]],[["合计\n例数",1,2],["12",1,1]]])
                self.assertIn("正文后",self.page.locator("article").inner_text())
                self.assertEqual(self.requests,[])

    def test_spaced_table_with_image_and_following_text(self):
        from unittest.mock import patch
        import shutil
        data=(Path(__file__).resolve().parents[1]/"icons/petal32.png").read_bytes()
        table="""<TABLE class="PRIVATE_CLASS">
<tr><td rowspan="2">分类</td><td>首行</td></tr>

<tr><td><img src="assets/icon.png" onerror="PRIVATE_JS()"></td></tr>
</TABLE>"""
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            with self.subTest(exe=exe),patch("sharehtml.shutil.which",return_value=exe):
                calls=[]
                def asset(key):
                    calls.append(key)
                    return data
                body="前文\n\n"+table+"\n紧随其后的说明\n\n~~~html\n"+table.replace("icon.png","example.png")+"\n~~~"
                html,_=render("带图表格",body,asset)
                self.assertEqual(calls,["assets/icon.png"])
                self.source.write_text(html,encoding="utf8")
                self.page.goto(self.source.as_uri())
                self.assertEqual(self.page.locator("article table").count(),1)
                self.assertEqual(self.page.locator("td[rowspan='2']").inner_text(),"分类")
                self.assertEqual(self.page.locator("tr:nth-child(2) td img").evaluate("i=>i.naturalWidth"),32)
                self.assertIn("紧随其后的说明",self.page.locator("article").inner_text())
                self.assertIn("<TABLE",self.page.locator("pre").inner_text())
                self.assertEqual(self.page.locator("[onerror],.PRIVATE_CLASS").count(),0)
                self.assertEqual(self.requests,[])

    def test_inline_image_metadata_offline(self):
        data=(Path(__file__).resolve().parents[1]/"icons/petal32.png").read_bytes()
        html,_=render("离线阅读",
            '前文 ![图](assets/icon.png){: custom-note="PRIVATE_A" style="width: 30%;"} 后文\n\n'
            '![图](https://remote.invalid/a.png){: custom-note="PRIVATE_B"}',
            lambda _:data)
        self.source.write_text(html,encoding="utf8")
        self.page.goto(self.source.as_uri())
        self.assertNotIn("PRIVATE_",self.page.content())
        self.assertEqual(self.page.locator("article img").evaluate("img => img.naturalWidth"),32)
        self.assertIn("后文",self.page.locator("article").inner_text())
        self.page.locator('a[href="#missing-2"]').click()
        self.assertEqual(self.page.locator(":target").get_attribute("id"),"missing-2")
        self.assertEqual(self.requests,[])

    def test_offline_attachment(self):
        import note_export,zipfile
        from types import SimpleNamespace
        client=SimpleNamespace(export=lambda _:dict(title="手册",markdown="[下载](assets/demo.txt)\n\n[跳过](assets/private.pdf)"),
                               asset=lambda p:b"offline sample")
        path=self.source.with_suffix(".zip")
        note_export.export(client,"test",path,attachments=["assets/demo.txt"])
        with zipfile.ZipFile(path) as z:
            z.extractall(self.source.parent)
        self.source=self.source.with_name("index.html")
        self.page.goto(self.source.as_uri())
        self.assertEqual(self.requests,[])
        self.assertEqual(self.page.locator('a[target="_blank"]').count(),1)
        self.assertNotIn("private.pdf",self.page.content())
        expected=(self.source.parent/"attachments/file-001.txt").as_uri()
        self.context.route(expected,lambda route:route.continue_())
        with self.context.expect_page(timeout=4000) as event:
            self.page.locator('a[target="_blank"]').click()
        child=event.value
        child.wait_for_url(expected,timeout=4000)
        self.assertEqual(child.inner_text("body").strip(),"offline sample")
        self.assertTrue(child.evaluate("window.opener===null"))
        self.assertEqual(self.page.url,self.source.as_uri())
        self.assertEqual(self.requests,[])

    def test_scan_compare(self):
        import scan_reader
        image=Path(__file__).resolve().parents[1]/"icons"/"petal32.png"
        rows=[[("原文",False)],[("0.034",True)]]
        scan_reader.html(self.source,[("OCR",image,rows)],[[]],
                         [((32,32),{(0,0):(2,1,30,7),(1,0):(16,17,28,25)})])
        page=self.page
        for width in (1250,375):
            page.set_viewport_size({"width":width,"height":740})
            page.goto(self.source.as_uri())
            page.locator(".mark").check()
            self.assertIn("1 处待核对",page.locator("nav").inner_text())
            spot=page.locator(".spot.flag")
            self.assertEqual(spot.count(),1)
            for zoom in (False,True):
                page.locator(".zoom").set_checked(zoom)
                page.locator(".line").last.click()
                self.assertTrue(page.url.endswith("#s1-1-0"))
                self.assertEqual(spot.evaluate("e=>getComputedStyle(e).outlineColor"),"rgb(0, 117, 102)")
                origin=page.locator("img").bounding_box()
                box=spot.bounding_box()
                self.assertAlmostEqual((box["x"]-origin["x"])/origin["width"],.5,places=3)
                self.assertAlmostEqual((box["y"]-origin["y"])/origin["height"],17/32,places=3)
                spot.click()
                self.assertTrue(page.url.endswith("#t1-1-0"))
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
        self.assertEqual(self.requests,[])

    def test_cross_page_review(self):
        import scan_reader
        from scan_table import Table
        image=Path(__file__).resolve().parents[1]/"icons"/"petal32.png"
        rows=[[("合并",True),("",True)],[("A",False),("0.034",True)]]
        table=Table(rows,[(0,0,0,1)],[],[])
        pages=[("一",image,rows),("二",image,[[("无标记",False)]]),("三",image,[[("",True)]])]
        geo=[((32,32),{(0,0):(0,0,31,10),(1,1):(17,17,30,30)}),((32,32),{}),((32,32),{})]
        scan_reader.html(self.source,pages,[[(table,0)],[],[]],geo)
        page=self.page
        for width in (320,1250):
            page.set_viewport_size({"width":width,"height":700})
            page.goto(self.source.as_uri())
            self.assertIn("共 3 处",page.locator("nav .start").inner_text())
            page.locator("nav .start").click()
            self.assertTrue(page.url.endswith("#t1-0-0"))
            page.locator('.steps:visible [aria-label="下一处"]').click(timeout=3000)
            self.assertTrue(page.url.endswith("#t1-1-1"))
            page.locator(".line:target").click()
            self.assertTrue(page.url.endswith("#s1-1-1"))
            page.locator(".spot:target").click()
            page.locator('.steps:visible [aria-label="下一处"]').click(timeout=3000)
            self.assertTrue(page.url.endswith("#t3-0-0"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            page.emulate_media(media="print")
            self.assertEqual(page.locator(".steps:visible").count(),0)
            page.emulate_media(media="screen")
            page.locator('.steps:visible [aria-label="上一处"]').click(timeout=3000)
            self.assertTrue(page.url.endswith("#t1-1-1"))
            page.locator("#p3 .start").click()
            page.locator('.steps:visible [aria-label="返回目录"]').click(timeout=3000)
            self.assertTrue(page.url.endswith("#toc"))
            self.assertEqual(self.requests,[])

    def test_scan_reader_mobile(self):
        import scan_reader
        from scan_table import Table
        image=Path(__file__).resolve().parents[1]/"icons"/"petal32.png"
        rows=[[("合并标题",False),("",False)],[("12.5%",True),("<script>window.leaked=true</script>",False)]]
        table=Table(rows,[(0,0,0,1)],[],[])
        scan_reader.html(self.source,[("文本层",image,rows),("OCR",image,rows)],[[(table,0)]]*2)
        self.page.set_viewport_size({"width":375,"height":670})
        self.page.goto(self.source.as_uri())
        self.page.locator('a[href="#p2"]').click()
        self.assertTrue(self.page.url.endswith("#p2"))
        self.assertEqual(self.page.locator("img").count(),2)
        self.assertTrue(self.page.locator("img").evaluate_all("images=>images.every(i=>i.naturalWidth>0)"))
        self.assertEqual(self.page.locator("script").count(),0)
        self.assertFalse(self.page.evaluate("Boolean(window.leaked)"))
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
        self.assertEqual(self.requests,[])

    def open(self,theme,width):
        def asset(key):
            if key!="assets/diagram.png":
                raise AssertionError(key)
            return (Path(__file__).resolve().parents[1]/"icons"/"petal32.png").read_bytes()
        html,warnings=render("中文笔记 · 离线验收",EXAMPLE,asset,theme=theme)
        self.assertTrue(warnings)
        self.source.write_text(html,encoding="utf8")
        self.page.set_viewport_size({"width":width,"height":740})
        self.page.goto(self.source.as_uri())
        self.assertEqual(self.page.locator("h1").text_content(),"中文笔记 · 离线验收")
        self.assertEqual(self.page.locator("tbody td").nth(1).inner_text(),"12.5%")
        self.assertEqual(self.page.locator("img").count(),1)
        self.assertGreater(self.page.locator("img").evaluate("i=>i.naturalWidth"),0)
        self.assertEqual(self.page.locator("script,iframe,object,[onerror],a:not([href^='#'])").count(),0)
        self.assertFalse(self.page.evaluate("Boolean(window.leaked)"))
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertEqual(self.requests,[])

    def test_fullwidth_offline(self):
        md=("# 章节 １９２．**１６８**．１．１/privateA，保留 １２．５％\n\n"
            "| 样本 | 数值 |\n| --- | --- |\n| nas。lan/privateB | 3.20 |\n\n"
            "Ｃ：＼Users＼demo＼privateC")
        html,issues=render("报告 ｈｔｔｐ：／／ｎａｓ／privateTitle",md)
        self.source.write_text(html,encoding="utf8")
        self.page.goto(self.source.as_uri())
        self.assertNotIn("private",self.page.content()+str(issues))
        self.assertIn("保留 １２．５％",self.page.locator("aside").inner_text())
        self.assertIn("3.20",self.page.locator("table").inner_text())
        self.assertFalse(self.requests)

    def test_invisible_breaks_offline(self):
        md=("# 记录 192.\u200b168.2.3/privateA，保留 👩‍💻\n\n"
            "| 样本 | 数值 |\n| --- | --- |\n| nas.lo\u00adcal/privateB | 3.20 |\n\n"
            "[private\u2060File.pdf](assets/privateFile.pdf)")
        html,issues=render("报告 10.2.\u200e3.4/privateTitle",md)
        self.source.write_text(html,encoding="utf8")
        self.page.goto(self.source.as_uri())
        self.assertNotIn("private",self.page.content()+str(issues))
        self.assertIn("保留 👩‍💻",self.page.locator("aside").inner_text())
        self.assertIn("3.20",self.page.locator("table").inner_text())
        self.assertFalse(self.requests)

    def test_offline_paths_and_figure(self):
        import io
        from PIL import Image
        data=io.BytesIO()
        Image.new("RGB",(411,67),"green").save(data,"PNG")
        md=("# 版本 10.2.3\n\n# 目录 C:/Us**ers**/demo/privateA\n\n"
            "来源//nas/share/privateB\n\n路径 /volume1/demo/privateC\n\n"
            "file:///D:/Shared Folder/privateD\n\n127.0.1:6806/privateE\n\n"
            "![截图](assets/privateF.png)\n\n表格结果 12.5%")
        html,issues=render("/home/demo/privateTitle",md,lambda _:data.getvalue())
        self.source.write_text(html,encoding="utf8")
        self.page.goto(self.source.as_uri())
        self.assertNotIn("private",self.page.content()+str(issues))
        body=self.page.locator("body").inner_text()
        self.assertIn("10.2.3",body)
        self.assertIn("12.5%",body)
        self.assertEqual(self.page.locator("img").evaluate("i=>i.naturalWidth"),411)
        self.assertFalse(self.requests)

    def test_repeated_offline_picture(self):
        import io
        from PIL import Image
        data=io.BytesIO()
        Image.new("RGB",(930,56),"#17a480").save(data,"PNG")
        html,issues=render("复用","![第一](assets/chart.png)\n\n![第二](assets/chart.png)",lambda _:data.getvalue())
        self.source.write_text(html,encoding="utf8")
        self.page.set_viewport_size({"width":480,"height":800})
        self.page.goto(self.source.as_uri())
        figures=self.page.locator("svg.shared")
        self.assertEqual(figures.count(),2)
        for index in range(2):
            shot=figures.nth(index).screenshot()
            with Image.open(io.BytesIO(shot)) as img:
                self.assertEqual(img.getpixel((img.width//2,img.height//2))[:3],(23,164,128))
        self.page.locator('label[for="zoom-2"]').click()
        self.assertEqual(figures.nth(1).bounding_box()["width"],930)
        self.assertLess(figures.nth(0).bounding_box()["width"],480)
        self.assertFalse(self.requests)

    def test_repaired_first_picture_shared_across_paths(self):
        import io,sharehtml
        from PIL import Image
        data=io.BytesIO()
        Image.new("RGB",(840,80),"#17a480").save(data,"PNG")
        draft=sharehtml.prepare("补图","\n\n".join(["![图](missing)",
            "![图](assets/a.png)","![图](assets/b.png)"]),lambda _:data.getvalue())
        draft.replace(1,data.getvalue())
        self.page.set_viewport_size({"width":420,"height":720})
        for count in (3,2):
            html=draft.output()[0]
            self.assertEqual(html.count("data:image/png;base64,"),1)
            self.source.write_text(html,encoding="utf8")
            self.page.goto(self.source.as_uri())
            self.page.reload()
            figures=self.page.locator("svg.shared")
            self.assertEqual(figures.count(),count)
            for i in range(count):
                with Image.open(io.BytesIO(figures.nth(i).screenshot())) as img:
                    self.assertEqual(img.getpixel((img.width//2,img.height//2))[:3],(23,164,128))
            self.page.locator('label[for="zoom-3"]').click()
            self.assertEqual(figures.last.bounding_box()["width"],840)
            self.assertLess(figures.first.bounding_box()["width"],420)
            draft.undo(1)
        self.assertFalse(self.requests)

    def test_many_missing_and_group_repair(self):
        import sharehtml,io
        from PIL import Image
        draft=sharehtml.prepare("长笔记","\n\n".join(["![a](assets/absent.png)"]*18),
                                lambda path:None)
        self.source.write_text(draft.output()[0],encoding="utf8")
        self.page.set_viewport_size({"width":360,"height":600})
        self.page.goto(self.source.as_uri())
        self.page.locator(".gaps a").last.click()
        self.assertEqual(self.page.locator(":target").get_attribute("id"),"missing-18")
        data=io.BytesIO()
        Image.new("RGB",(60,40),(13,84,132)).save(data,"PNG")
        draft.replace(18,data.getvalue(),related=True)
        draft.undo(1)
        self.source.write_text(draft.output()[0],encoding="utf8")
        self.page.goto(self.source.as_uri())
        self.page.reload()
        self.assertEqual(self.page.locator(".gaps a").count(),1)
        self.assertEqual(self.page.locator("svg.shared").count(),17)
        img=Image.open(io.BytesIO(self.page.locator("svg.shared").last.screenshot()))
        self.assertEqual(img.getpixel((20,20))[:3],(13,84,132))
        self.assertFalse(self.requests)

    def test_repaired_offline(self):
        import sharehtml,io
        from PIL import Image
        draft=sharehtml.prepare("补图","![a](https://tracker.invalid/a) ![b](assets/missing.png)")
        data=io.BytesIO()
        Image.new("RGB",(930,56),"green").save(data,"PNG")
        draft.replace(2,data.getvalue())
        self.source.write_text(draft.output()[0],encoding="utf8")
        self.page.goto(self.source.as_uri())
        self.assertEqual(self.page.locator("img").evaluate("i=>i.naturalWidth"),930)
        self.assertEqual(self.page.locator(".gaps a").count(),1)
        self.page.locator(".gaps a").click()
        self.assertEqual(self.page.locator(":target").get_attribute("id"),"missing-1")
        self.assertFalse(self.requests)

    def test_zoom_and_missing(self):
        from PIL import Image
        from io import BytesIO
        data=BytesIO()
        Image.new("RGB",(1600,2400),"teal").save(data,format="PNG")
        page=self.page
        for theme,width in zip(THEMES,(320,390,1300)):
            html,_=render("示例","![长图](assets/chart.png)\n\n![缺图](https://tracker.invalid/x)",lambda _:data.getvalue(),theme=theme)
            self.assertEqual(html.count("data:image/png;base64,"),1)
            self.source.write_text(html,encoding="utf8")
            page.set_viewport_size({"width":width,"height":720})
            page.goto(self.source.as_uri())
            view=page.locator(".viewport")
            self.assertTrue(view.evaluate("e=>e.scrollWidth<=e.clientWidth"))
            page.locator(".photo label").click()
            self.assertTrue(view.evaluate("e=>e.scrollWidth===1600 && e.scrollHeight>=2400"))
            view.focus()
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowDown")
            page.wait_for_function("()=>{let e=document.querySelector('.viewport');return e.scrollLeft>0 && e.scrollTop>0}",timeout=3000)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            page.emulate_media(media="print")
            self.assertFalse(page.locator(".photo label").is_visible())
            self.assertTrue(view.evaluate("e=>e.scrollWidth<=e.clientWidth && e.scrollHeight<=e.clientHeight"))
            page.emulate_media(media="screen")
            page.locator(".photo input").uncheck()
            self.assertTrue(view.evaluate("e=>e.scrollWidth<=e.clientWidth"))
            page.locator(".gaps a").click()
            self.assertEqual(page.locator(":target").get_attribute("id"),"missing-2")
            self.assertEqual(self.requests,[])

    def test_themes_and_print(self):
        colors=["rgb(255, 255, 255)","rgb(255, 251, 241)","rgb(25, 35, 49)"]
        for theme,color in zip(THEMES,colors):
            with self.subTest(theme=theme):
                self.open(theme,1300)
                self.assertEqual(self.page.locator("article").evaluate("el=>getComputedStyle(el).backgroundColor"),color)
                self.page.emulate_media(media="print")
                self.assertEqual(self.page.locator("article").evaluate("el=>getComputedStyle(el).backgroundColor"),colors[0])
                self.page.emulate_media(media="screen")
        with self.assertRaises(ValueError):
            render("test","example",theme="</style><script>")

    def test_mobile_index_without_chapters(self):
        page=self.page
        page.set_viewport_size(dict(width=360,height=640))
        page.set_default_timeout(4000)
        for gaps in (False,True):
            with self.subTest(gaps=gaps):
                md="普通段落。"*100
                if gaps:
                    md+="\n\n![图](assets/absent.png)"
                html,_=render("无标题章节",md)
                self.source.write_text(html,encoding="utf8")
                page.goto(self.source.as_uri())
                nav=page.locator(".reader-nav")
                self.assertEqual(nav.is_visible(),gaps)
                self.assertEqual(page.locator("aside").is_visible(),gaps)
                if gaps:
                    self.assertIn("缺图位置",nav.inner_text())
                    page.locator(".gaps a").click()
                    self.assertTrue(page.url.endswith("#missing-1"))
                    nav.locator("a").first.click()
                    self.assertTrue(page.url.endswith("#reader-index"))
                    self.assertEqual(page.evaluate("scrollY"),0)
                self.assertEqual(self.requests,[])

    def test_long_mobile_contents(self):
        md="\n\n".join(f"## 第 {n} 节 说明\n\n"+"正文示例。"*32 for n in range(1,41))
        page=self.page
        page.set_default_timeout(4000)
        for theme in THEMES:
            with self.subTest(theme=theme):
                page.set_viewport_size(dict(width=320,height=568))
                html,_=render("阅读测试",md,theme=theme)
                self.source.write_text(html,encoding="utf8")
                page.goto(self.source.as_uri())
                nav=page.locator(".reader-nav")
                index=page.locator("#reader-index")
                self.assertTrue(index.evaluate("e=>e.scrollHeight>e.clientHeight && e.clientHeight<=innerHeight*.35"))
                self.assertTrue(page.locator("header h1").evaluate("e=>e.getBoundingClientRect().bottom<innerHeight"))
                self.assertEqual(index.locator("a").count(),40)
                self.assertFalse(index.locator(":scope > b").is_visible())
                nav.locator("a").last.click()
                self.assertTrue(page.url.endswith("#reader-start"))
                self.assertGreaterEqual(page.locator("header h1").bounding_box()["y"],nav.bounding_box()["height"])
                nav.locator("a").first.click()
                index.locator("a").nth(31).click()
                self.assertTrue(page.url.endswith("#chapter-32"))
                self.assertEqual(nav.bounding_box()["y"],0)
                self.assertGreaterEqual(page.locator(":target").bounding_box()["y"],nav.bounding_box()["height"])
                nav.locator("a").first.click()
                self.assertTrue(page.url.endswith("#reader-index"))
                self.assertEqual(page.evaluate("scrollY"),0)
                self.assertTrue(index.evaluate("e=>e.scrollTop>0"))
                self.assertFalse(page.evaluate("document.documentElement.scrollWidth>innerWidth"))
                page.emulate_media(media="print")
                self.assertFalse(nav.is_visible())
                self.assertFalse(index.is_visible())
                page.emulate_media(media="screen")
                page.set_viewport_size(dict(width=1100,height=720))
                self.assertFalse(nav.is_visible())
                self.assertTrue(index.is_visible())
                self.assertTrue(index.locator(":scope > b").is_visible())
                self.assertEqual(self.requests,[])

    def test_table_and_contents(self):
        for width in (320,390,811):
            with self.subTest(width=width):
                self.open("深色",width)
                section=self.page.locator("section")
                self.assertTrue(section.evaluate("el=>el.scrollWidth>el.clientWidth"))
                self.assertGreater(section.evaluate("el=>{el.scrollLeft=130;return el.scrollLeft}"),0)
                self.assertEqual(self.page.evaluate("scrollX"),0)
                self.page.locator("aside a").last.click()
                self.assertTrue(self.page.url.endswith("#chapter-2"))
                self.assertEqual(self.requests,[])

    def test_csp_blocks_injected_code(self):
        self.open("暖纸",390)
        self.page.evaluate("""()=>{
            const script=document.createElement('script');
            script.textContent='window.leaked = true';
            document.body.appendChild(script);
            const image=new Image();
            image.src='https://blocked.invalid/pixel';
            document.body.appendChild(image);
        }""")
        self.page.wait_for_function("document.images[1].complete")
        self.assertFalse(self.page.evaluate("Boolean(window.leaked)"))
        self.assertEqual(self.page.evaluate("document.images[1].naturalWidth"),0)
        self.assertEqual(self.requests,[])


if __name__=="__main__":
    unittest.main()
