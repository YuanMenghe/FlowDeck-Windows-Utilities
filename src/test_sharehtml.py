import io
import unittest
from pathlib import Path

from PIL import Image
from sharehtml import render

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = """# 带上地图，去河边走走

从北岸的旧码头出发，沿芦苇荡走到水杉林。回程换到河的另一边，能看到夕阳照亮整座石桥。

> 如果只留出一个小时，走到观鸟台再折返。桥边有台阶，推车可以从东侧绕行。

# 选一条合适的路线

| 路段 | 单程距离 | 预计步行 | 沿途 |
|---|---:|---:|---|
| 旧码头 → 观鸟台 | 1.2 km | 20 分钟 | 芦苇、白鹭 |
| 观鸟台 → 水杉林 | 0.9 km | 15 分钟 | 林荫小径 |
| 水杉林 → 石桥 | 1.5 km | 25 分钟 | 河湾、落日 |

# 出发前

- 备好饮水和防晒用品，林间小路雨后容易积水。
- 喜欢拍鸟的话，记得带望远镜，留在木栈道上观察。

---

![标志](assets/icon.png)　**离线阅读示例**　这份虚构的散步笔记仅用于演示导出效果。
"""


def sample():
    return render("河岸散步指南",SAMPLE,lambda path:(ROOT/"icons/petal32.png").read_bytes())


class ExportTests(unittest.TestCase):
    def test_encoded_note_image_with_punctuation_is_embedded(self):
        from unittest.mock import patch
        from urllib.parse import quote
        import shutil

        path = "assets/对照图 [A+B],v2@2x.png"
        asset = io.BytesIO()
        Image.new("RGB", (16, 10), "blue").save(asset, "PNG")
        for exe in dict.fromkeys((None, shutil.which("pandoc"))):
            with self.subTest(parser=exe), patch("sharehtml.shutil.which", return_value=exe):
                reads = []
                def read(name):
                    reads.append(name)
                    return asset.getvalue()
                doc, _ = render("离线阅读",
                                f"![插图]({quote(path)})\n\n![外链](https://example.invalid/other.png)",
                                read)
                self.assertEqual(reads, [path])
                self.assertIn("data:image/png;base64,", doc)
                self.assertNotIn("对照图", doc)
                self.assertNotIn("example.invalid", doc)
                self.assertIn('id="missing-2"', doc)
                self.assertNotIn('id="missing-1"', doc)

    def test_secret_labels_and_spoken_assignments(self):
        from sharehtml import suggested_name
        marker="Demo78!Sample"
        for label in ("访问密码为", "下载口令是 ", "网盘提取码：", "API token is ",
                      "App Secret: ", "client_secret=", "应用密钥（App Secret）：",
                      "思源访问授权码是：", "API 密钥为 ", "API Secret = "):
            with self.subTest(label=label):
                value=label+marker
                html,warnings=render(value,"## "+value+"，继续阅读")
                self.assertNotIn("Sample",html+str(warnings))
                self.assertEqual(suggested_name(value),"思源笔记")
                self.assertIn("继续阅读",html)
        for label in ("App Secret","client_secret","提取码","访问密码","应用密钥"):
            with self.subTest(header=label):
                html,_=render("说明",f"|{label}|结果|\n|---|---|\n|{marker}|12.30%|")
                self.assertNotIn(marker,html)
                self.assertIn("12.30%",html)
        for public in ("密码为什么需要定期更新", "应用密钥管理", "提取码使用说明"):
            self.assertEqual(suggested_name(public),public)
            self.assertIn(public,render("说明",public)[0])

    def test_short_api_labels_and_tables(self):
        from unittest.mock import patch
        from sharehtml import suggested_name
        import shutil
        marker="SampleDemo012345"
        for exe in dict.fromkeys((None,shutil.which("pandoc"))):
            with patch("sharehtml.shutil.which",return_value=exe), self.subTest(exe=exe):
                for template in ["API：{}", "API = \"{}\"", "思源 API：`{}`","**API**：{}",
                                 "ＡＰＩ：{}", "A&#80;I&#58;{}", "API: {}"]:
                    title=template.format(marker)
                    self.assertEqual(suggested_name(title),"思源笔记")
                    html,issues=render(title,"## "+title+"，继续阅读")
                    self.assertNotIn(marker,html+str(issues))
                    self.assertIn("继续阅读",html)
                for body in ["|配置|值|\n|---|---|\n|API|**{}**|\n|比例|12.30%|",
                             "|API|结果|\n|---|---|\n|`{}`|12.30%|\n|查询接口|保留|"]:
                    html,warnings=render("配置",body.format(marker))
                    self.assertNotIn(marker,html+str(warnings))
                    self.assertIn("12.30%",html)
                public="API：查询文档，API: application/json，API: documentation"
                self.assertEqual(suggested_name("API：查询文档"),"API：查询文档")
                self.assertIn(public,render("示例",public)[0])

    def test_entity_addresses_in_code_title_and_text(self):
        from unittest.mock import patch
        from sharehtml import suggested_name,private_spans
        import shutil
        for address in ["nas&#46;local/ExampleMarker","192&#46;168&#46;1&#46;5/ExampleMarker",
                        "192&#x2e;168%2E1.5/ExampleMarker",r"C&colon;&bsol;Users&bsol;ExampleMarker"]:
            self.assertEqual(suggested_name(address),"思源笔记")
            self.assertEqual(list(private_spans("图 "+address+"，乙")),[(2,len(address)+2)])
            for exe in dict.fromkeys((None,shutil.which("pandoc"))):
                with patch("sharehtml.shutil.which",return_value=exe), self.subTest(address=address,exe=exe):
                    html,issues=render(address,"# "+address+"，位置\n\n`"+address+"`，结束")
                    self.assertNotIn("ExampleMarker",html+str(issues))
                    self.assertIn("结束",html)

    def test_task_snapshot(self):
        from unittest.mock import patch
        import shutil,zipfile,tempfile
        from note_export import _word,_archive
        from xml.etree import ElementTree as ET
        md="- [x] **已发**\n- [ ] 待办\n  - [X] 确认\n- 普通\n\n~~~\n- [ ] 示例\n~~~\n"
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            with self.subTest(exe=exe),patch("sharehtml.shutil.which",return_value=exe),tempfile.TemporaryDirectory() as folder:
                html,warnings=render("任务",md)
                self.assertFalse(warnings)
                self.assertNotIn("<input",html)
                self.assertEqual(html.count("☑"),2)
                self.assertEqual(html.count("☐"),1)
                self.assertIn("- [ ] 示例",html)
                path=Path(folder)
                _archive(path/"task.zip",html,warnings)
                with zipfile.ZipFile(path/"task.zip") as z:
                    self.assertEqual(z.read("index.html").decode("utf8"),html)
                _word(html,path/"task.docx")
                with zipfile.ZipFile(path/"task.docx") as z:
                    root=ET.fromstring(z.read("word/document.xml"))
                    text="".join(t.text or "" for t in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"))
                    for piece in ("☑ 已发","☐ 待办","☑ 确认","普通","- [ ] 示例"):
                        self.assertIn(piece,text)

    def test_task_attributes_are_not_copied(self):
        from sharehtml import Reader
        reader=Reader(None,None,())
        reader.feed('<li><label for="private"><input type="checkbox" onclick="private()" checked name="private">事项</label></li>')
        reader.close()
        reader.flush_text()
        fragment="".join(reader.parts)
        self.assertNotIn("private",fragment)
        self.assertNotIn("<input",fragment)
        self.assertIn("☑",fragment)

    def test_table_block_boundaries(self):
        from sharehtml import markdown_html
        inner="<table><tr><td>内层</td></tr></table>"
        outer="<table><tr><td>外层\n\n"+inner+"\n</td></tr></table>"
        text=markdown_html(outer+"\n后文\n\n"+inner+"同行说明",None)
        self.assertEqual(text.count("<table>"),3)
        self.assertIn("<p>后文</p>",text)
        self.assertIn("<p>同行说明</p>",text)
        self.assertNotIn("<p></p>",text)
        broken=markdown_html("<table>\n\n~~~html\n</table>\n~~~\n\n"+inner,None)
        self.assertIn("&lt;/table&gt;",broken)
        self.assertEqual(broken.count("<table>"),1)

    def test_raw_table_boundaries(self):
        from unittest.mock import patch
        import shutil
        body="""<table style="PRIVATE_STYLE"><tr>
<td rowspan="0" colspan="1000">数据<script>PRIVATE_JS</script><style>PRIVATE_CSS</style></td>
<td colspan="-2"><b>https://</b>private.invalid/path</td>
<td onclick="PRIVATE_EVENT"><img src="https://private.invalid/test.png"></td>
</tr></table>

保留正文"""
        for exe in dict.fromkeys([None,shutil.which("pandoc")]):
            with self.subTest(exe=exe),patch("sharehtml.shutil.which",return_value=exe):
                requests=[]
                html,warnings=render("测试",body,requests.append)
                self.assertEqual(requests,[])
                self.assertIn("数据",html)
                self.assertIn("保留正文",html)
                self.assertIn("图片未导出",html)
                for text in ("PRIVATE_","private.invalid","rowspan=","colspan=","<script"):
                    self.assertNotIn(text,html)
                self.assertTrue(any("合并单元格" in w for w in warnings))
                example,_=render("示例","~~~html\n<table><tr><td>代码</td></tr></table>\n~~~")
                self.assertNotIn("<table>",example)
                self.assertIn("&lt;table",example)

    def test_code_examples_and_real_attributes(self):
        from html import unescape
        source = """# 例子

示例 `{: style="inline-demo"}`，以及 ``示例 ` {: custom-name="double-demo"}``。

```text
{: style="fenced-demo"}
{: token="FakeSecret12345"}
{: custom-url="https://hidden.invalid"}
```

~~~~
{: style="tilde-demo"}
~~~~

![实际图片](assets/map.png){: custom-name="PRIVATE_IMAGE"}
{: custom-name="PRIVATE_BLOCK"}

**实际内容**{: custom-name="PRIVATE_TEXT"} 末尾

{: custom-name="PRIVATE_LEFT"} **保留中间正文** {: custom-name="PRIVATE_RIGHT"}
"""
        calls=[]
        def read(path):
            calls.append(path)
            return (ROOT/"icons/petal32.png").read_bytes()
        html,warnings=render("混排",source,read)
        self.assertEqual(calls,["assets/map.png"])
        self.assertIn("保留中间正文",html)
        for text in ('{: style="inline-demo"}','double-demo','fenced-demo','tilde-demo','末尾'):
            self.assertIn(text,unescape(html))
        for text in ("PRIVATE_","FakeSecret12345","hidden.invalid"):
            self.assertNotIn(text,html+str(warnings))

    def test_attributes_only_in_code(self):
        html,warnings=render("说明",'示例 `{: style="demo"}`')
        self.assertIn("demo",html)
        self.assertFalse(any("属性" in w for w in warnings))

    def test_inline_attributes(self):
        source=('# 标题 **加粗**{: custom-name="PRIVATE_A"}\n\n'
                '前文 ![图](assets/map.png){: style="width: 30%;" custom-note="PRIVATE_B } { 说明"} 后文\n\n'
                '[附件](assets/file.pdf){: custom-tag=\'PRIVATE_C\'} 保留 12.5%\n\n'
                '![缺图](assets/gap.png){: custom-note="PRIVATE_D"}\n\n'
                '普通花括号 {: 这段是正文} 结束')
        calls=[]
        def asset(path):
            calls.append(path)
            if path=="assets/gap.png":raise OSError()
            return (ROOT/"icons/petal32.png").read_bytes()
        html,warnings=render("测试",source,asset)
        self.assertEqual(calls,["assets/map.png","assets/gap.png"])
        for value in ("PRIVATE_","custom-note","width: 30%;","custom-tag"):
            self.assertNotIn(value,html+str(warnings))
        for value in ("加粗","前文","后文","12.5%","{: 这段是正文}",'id="missing-2"',"data:image/png;base64,"):
            self.assertIn(value,html)
        self.assertTrue(any("行内属性" in w for w in warnings))

    def test_pdf_page_links_keep_only_page_numbers(self):
        import sharehtml as sh
        path="assets/内部成本-20261111121212-ab123cd.pdf"
        source=(f"[**内部**成本.pdf]({path}#page=3)\n\n[查看第二处]({path}#page=21)\n\n"
                "[查看附录](assets/附件%5B终稿%5D+修订.pdf)")
        candidates={}
        draft=sh.prepare("示例",source,candidates=candidates)
        self.assertEqual(list(candidates),[path,"assets/附件[终稿]+修订.pdf"])
        self.assertEqual(len(candidates[path]),2)
        preview,_=draft.output()
        self.assertNotIn("内部",preview)
        self.assertNotIn("attachments/",preview)
        for html,warnings in (draft.output(attachment_slots=candidates.items()),
                              render("示例",source,selected=tuple(candidates))):
            for value in ("内部","成本","ab123cd","终稿","assets/"):
                self.assertNotIn(value,html+str(warnings))
            for url in ("file-001.pdf#page=3","file-001.pdf#page=21","file-002.pdf"):
                self.assertIn("attachments/"+url+'"',html)
        for suffix in ("#page=0","#page=34&private=payload","?opaque=payload","#payload","#page=9999999"):
            choices={}
            html,warnings=render("示例",f"[内部成本.pdf]({path}{suffix})",candidates=choices)
            self.assertFalse(choices)
            self.assertNotIn("内部成本",html)
            self.assertNotIn("payload",html+str(warnings))

    def test_private_attachment_formatted_label(self):
        source=("# [**客户**名单.PDF](assets/客户名单.pdf)\n\n"
                "[查看说明](assets/客户名单.pdf) 结果 12.5%")
        for selected in ((),("assets/客户名单.pdf",)):
            html,warnings=render("报告",source,selected=selected)
            for fragment in ("客户","名单","assets/"):
                self.assertNotIn(fragment,html)
            self.assertIn("查看说明",html)
            self.assertIn("12.5%",html)
            self.assertEqual("attachments/file-001.pdf" in html,bool(selected))
            self.assertTrue(any("原文件名" in w for w in warnings))

    def test_randomized_upload_filename(self):
        for suffix in ("","-20260101123000-a1b2c3d"):
            path=f"assets/flowdeck-1234abcdef567890{suffix}.pdf"
            source=(f"[**内部**合同.PDF]({path})\n\n[报价%2Epdf]({path})\n\n"
                    f"[查看说明]({path}) 结果 12.5%")
            for selected in ((),(path,)):
                html,warnings=render("样本",source,selected=selected)
                for fragment in ("内部","合同","报价","1234abcdef567890"):
                    self.assertNotIn(fragment,html+str(warnings))
                self.assertIn("查看说明",html)
                self.assertIn("12.5%",html)
                self.assertEqual("attachments/file-001.pdf" in html,bool(selected))
                self.assertTrue(any("原文件名" in w for w in warnings))

    def test_siyuan_asset_id_and_original_label(self):
        from unittest.mock import patch
        from importlib.util import find_spec
        import shutil
        path="assets/内部报价-20260101123000-a1b2c3d.pdf"
        source=(f"# [**内部**报价.PDF]({path})\n\n"
                f"[查看说明]({path}) 结果 12.5%\n\n"
                "[Cafe\u0301%20Test.xlsx](assets/Café%20Test-20260615111111-1234567.xlsx)\n\n"
                "[合同.pdf](assets/合同-2026.pdf)")
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):
            engines.append(None)
        for engine in engines:
            for selected in ((), (path,)):
                with self.subTest(engine=engine,attached=bool(selected)),patch("sharehtml.shutil.which",return_value=engine):
                    html,warnings=render("报告",source,selected=selected)
                    for fragment in ("内部","报价","a1b2c3d","Caf","Test.xlsx"):
                        self.assertNotIn(fragment,html+str(warnings))
                    for text in ("查看说明","12.5%","合同.pdf"):
                        self.assertIn(text,html)
                    self.assertEqual("attachments/file-001.pdf" in html,bool(selected))
                    self.assertTrue(any("原文件名" in w for w in warnings))

    def test_fullwidth_addresses(self):
        import shutil
        from importlib.util import find_spec
        from unittest.mock import patch
        from sharehtml import private_spans, suggested_name
        addresses = ["192。168。1。5/privateA", "ｈｔｔｐ：／／ｎａｓ／privateB",
                     "Ｃ：＼Users＼demo＼privateC", "nas．lan/privateD", "[ｆｄ００：：１]/privateE",
                     "１０．０．０．１：６８０６/privateF", "nas。local/privateG",
                     "ｎａｓ％２Ｅｌａｎ％２ＦprivateH", "ｎａ\u200bｓ｡ｌａｎ/privateI"]
        for address in addresses:
            with self.subTest(address=address):
                self.assertEqual(suggested_name(address),"思源笔记")
                self.assertEqual(list(private_spans("甲 "+address+"，乙")),[(2,2+len(address))])
        engines = [shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):
            engines.append(None)
        for exe in engines:
            with self.subTest(engine=exe),patch("sharehtml.shutil.which",return_value=exe):
                body = "# 目录 １９２．**１６８**．１．１/privateJ。PMID:12345\n\n"
                body += "\n\n".join(addresses)
                body += "\n\n| ＡＰＩ Ｋｅｙ | 浓度 |\n|---|---|\n| privateK | １２．５％ |\n"
                page,issues=render(addresses[1],body)
                self.assertNotIn("private",page+str(issues))
                for value in ("。PMID:12345","１２．５％","目录"):
                    self.assertIn(value,page)

    def test_spaced_network_paths(self):
        import shutil
        from importlib.util import find_spec
        from unittest.mock import patch
        from sharehtml import private_spans, suggested_name
        paths = [
            r"\\server name\Team Files\privateA.pdf",
            "smb://nas/Team Files/privateB.docx",
            "webdavs://box.lan/Team Files/privateC.png",
            "/share/Team Files/privateD.xlsx",
            "http://nas:6806/assets/Team Files/privateE.jpg",
            "nasbox:6806/assets/Team Files/privateF.jpg",
            "192.168.1.33:6806/assets/Team Files/privateG.jpg",
            "assets/Team Files/privateH.jpg",
            "smb%3A%2F%2Fbox%2FTeam Files/privateI.docx",
            "https://demo.invalid/sub/assets/Team Files/privateJ.docx",
            "ｓｍｂ：／／ｂｏｘ／Team Files/privateK.docx",
            "smb://nas/Team.v2 Files/privateL.docx",
            "http://nas:6806/ass\u200bets/Team.v2 Files/privateM.jpg",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(suggested_name(path), "思源笔记")
                self.assertEqual(list(private_spans("甲 "+path+"，结果")), [(2,2+len(path))])
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):
            engines.append(None)
        for exe in engines:
            with self.subTest(engine=exe),patch("sharehtml.shutil.which",return_value=exe):
                body = "# "+paths[4]+"，章节\n\n"
                body += "\n\n".join("位置 "+p+"，保留" for p in paths)
                body += "\n\n| 位置 | 比例 |\n|---|---|\n| smb://nas/Team **Files**/privateTable.pdf | 12.5% |\n"
                body += "\n普通地址 https://demo.invalid/reference 仍保留说明"
                page,warnings=render(paths[1],body)
                self.assertNotIn("private",page+str(warnings))
                self.assertNotIn("Team",page)
                self.assertEqual(page.count("，保留"),len(paths))
                for text in ("12.5%","，章节","仍保留说明"):
                    self.assertIn(text,page)

    def test_home_and_cloud_paths(self):
        from sharehtml import private_spans, suggested_name
        import shutil
        from importlib.util import find_spec
        from unittest.mock import patch
        paths=[r"%APPDATA%\privateA.txt",r"%USERPROFILE%/Documents/privateB.docx",
               r"%OneDriveCommercial%/Team files/privateC.xlsx",
               r"$env:USERPROFILE\privateD.txt", "$HOME/privateE", "＄ＨＯＭＥ／privateF",
               "~%2FprivateG",r"~\privateH","~/Documents/privateI",
               r"${env:LOCALAPPDATA}\privateJ",r"${HOME}/privateK",
               "%25OneDrive%25%2FprivateL","%APP\u200bDATA%/privateM",
               "%OneDriveConsumer%/privateN",r"%TEMP%\privateO"]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(suggested_name(path),"思源笔记")
                self.assertEqual(list(private_spans("位置 "+path+"，结果")) ,[(3,3+len(path))])
        normal="增长 12.5%/年，约 10~20 mg/L，浓度 5 mg/mL，HOME/END，费用 $20"
        self.assertEqual(list(private_spans(normal)),[])
        body="# %One**Drive**%/privateHeading，标题\n\n"
        body+="\n\n".join("路径 "+p+"，保留" for p in paths)
        body+="\n\n| 位置 | 比例 |\n|---|---|\n| "+chr(96)+"~/privateTable"+chr(96)+" | 12.5% |\n"
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):engines.append(None)
        for exe in engines:
            with self.subTest(engine=exe),patch("sharehtml.shutil.which",return_value=exe):
                page,warnings=render(paths[0],body)
                self.assertFalse("private" in page+str(warnings))
                self.assertEqual(page.count("，保留"),len(paths))
                self.assertIn("12.5%",page)
                self.assertIn("，标题",page)

    def test_invisible_breaks(self):
        from sharehtml import suggested_name, private_spans
        import shutil
        from unittest.mock import patch
        from importlib.util import find_spec
        title="笔记 nas.lo\u200bcal:6806/privateTitle"
        self.assertEqual(suggested_name(title),"思源笔记")
        self.assertEqual(suggested_name("记录 👩‍💻"),"记录 👩‍💻")
        source=("# 章节 192.**16\u00ad8**.2.1/privateA，保留 👩‍💻\n\n"
                "地址 10.&#8203;2.3.4/privateB 和 172.16.4.\u20605/privateC\n\n"
                "提示 to\u200dken: privateDemo 和 12.5%\n\n"
                "[private\u200bFile.pdf](assets/privateFile.pdf)\n\n"
                "[private%20Report.pdf](assets/private%20Report.pdf)")
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):
            engines.append(None)
        for exe in engines:
            with self.subTest(engine=exe),patch("sharehtml.shutil.which",return_value=exe):
                html,warnings=render(title,source)
                self.assertNotIn("private",html+str(warnings))
                self.assertIn("保留 👩‍💻",html)
                self.assertIn("12.5%",html)
                self.assertTrue(any("原文件名" in w for w in warnings))
        self.assertEqual(list(private_spans("A\u200b10.2.3.4 B")),[(2,10)])

    def test_encoded_addresses_and_nas_ports(self):
        import shutil
        from unittest.mock import patch
        from importlib.util import find_spec
        from sharehtml import suggested_name, private_spans
        addresses = [
            "nasbox:6806/privateA", "local-nas:8080?privateB", "notes.example.org:443/privateC",
            "https%3A%2F%2Fbox%2Elan%2Fmy%20privateD", "192%2E168%2e0%2E1%2FprivateE",
            "https%253A%252F%252Fbox%252FprivateF", "siyuan%3a%2f%2fblocks%2fprivateG",
            "1\u200b92%2E168%2E0%2E1%2FprivateH", "%6Eas%2Elan%2FprivateI%41",
            "192%2\u200bE168.3.4/privateK", "nasbox:6806",
        ]
        for address in addresses:
            self.assertEqual(suggested_name(address),"思源笔记")
            self.assertEqual(list(private_spans("甲 "+address+"，乙")),[(2,2+len(address))])
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):
            engines.append(None)
        for exe in engines:
            with self.subTest(engine=exe),patch("sharehtml.shutil.which",return_value=exe):
                body="# 章节 "+addresses[3]+"\n\n| 位置 | 结果 |\n|---|---|\n"
                body+="".join("| "+addr+" | 12.5% |\n" for addr in addresses)
                body+="\n保留 **中文** 192%2E**168**%2E1%2E5/privateJ，PMID:12345 09:30 50%25\n\n"
                body+="![示例](assets/ok.png)"
                page,issues=render(addresses[5],body,lambda path:(ROOT/"icons/petal32.png").read_bytes())
                self.assertNotIn("private",page+str(issues))
                self.assertNotIn("nasbox",page)
                for item in ("<table", "data:image/png;base64,", "PMID:12345", "09:30", "50%25","<strong>中文</strong>"):
                    self.assertIn(item,page)
                self.assertEqual(page.count("12.5%"),len(addresses))

    def test_private_host_chinese_boundaries(self):
        from sharehtml import suggested_name
        for host in ("nas.local","box.lan","files.internal","box.demo.ts.net"):
            title="连接"+host+"后查看"
            self.assertEqual(suggested_name(title),"思源笔记")
            self.assertEqual(suggested_name(host+"."),"思源笔记")
            html,_=render(title,"# "+title+"\n\n详情见 "+host+"，数值 12.5%")
            self.assertNotIn(host,html)
            self.assertIn("12.5%",html)
        self.assertEqual(suggested_name("demo.language"),"demo.language")

    def test_visible_addresses_across_inline_styles(self):
        from unittest.mock import patch
        from sharehtml import suggested_name
        import shutil
        body="""# 标题 192.**168**.1.5:6806/privateA

设备 100.79.2.12:8080/privateB 和 [fd00::1234]:6806/privateC

表格前 **保留** 100.63.0.1 100.128.0.1

| 位置 | 标记 |
| --- | --- |
| nas.**home**.ts.net:6806/privateD | fe80::12%4/privateE |

10.`2`.3.4/privateF 和 172.16.2.3/privateG 结束
"""
        from importlib.util import find_spec
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):
            engines.append(None)
        for exe in engines:
            with self.subTest(engine=exe),patch("sharehtml.shutil.which",return_value=exe):
                html,warnings=render("笔记 [fd12:3456::1]:6806/privateTitle",body)
                self.assertTrue(warnings)
                self.assertNotIn("private",html+str(warnings))
                self.assertIn("标题 〔已隐藏〕",html)
                self.assertIn("<strong>保留</strong>",html)
                self.assertIn("100.63.0.1 100.128.0.1",html)
                self.assertIn("结束",html)
        self.assertEqual(suggested_name("笔记 100.127.255.254"),"思源笔记")

    def test_private_text_across_discarded_table_markup(self):
        body="""<table><tr><td>设备 192.<mark>168</mark>.1.5/privateA</td>
<td>来源 /vol<kbd>ume1</kbd>/privateB</td>
<td>api<small>_key</small>=privateC</td>
<td>路径 10.<custom-tag>0.1</custom-tag>.3/privateD</td>
<td>保留 <strong>12.50%</strong></td></tr></table>"""
        html,warnings=render("样本",body)
        self.assertNotIn("private",html+str(warnings))
        self.assertEqual(html.count("〔已隐藏〕"),4)
        self.assertIn("<strong>12.50%</strong>",html)
        self.assertEqual(html.count("<td>"),5)
        for tag in ("mark","kbd","small","custom-tag"):
            self.assertNotIn(f"<{tag}>",html.split("<table>",1)[1].split("</table>",1)[0])

    def test_missing_image_positions_without_paths(self):
        seen=[]
        def read(path):
            seen.append(path)
            return (ROOT/"icons/petal32.png").read_bytes() if path.endswith("ok.png") else b"bad"
        html,issues=render("图例","![A](assets/ok.png) ![B](assets/private.png) ![C](https://example.org/private.png)",read)
        self.assertEqual(seen,["assets/ok.png","assets/private.png"])
        self.assertIn("第 2、3 张图片未导出","".join(issues))
        self.assertNotIn("private",html+str(issues))
        self.assertIn("第 3 张",html)

    def test_chinese_credentials_in_share(self):
        from sharehtml import suggested_name
        for title in ("思源 API 令牌：DemoSecret987","访问授权码：DemoSecret987",
                      "密码：demo@DemoSecret987!","授权码 = \"demo DemoSecret987\"",
                      "API 令牌：中文DemoSecret987","Token: demo@DemoSecret987!"):
            with self.subTest(title=title):
                self.assertEqual(suggested_name(title),"思源笔记")
                html,warnings=render(title,"## "+title+"，核对 12.30%\n\n令牌过期后重试")
                self.assertNotIn("DemoSecret987",html+str(warnings))
                self.assertIn("核对 12.30%",html)
                self.assertIn("令牌过期后重试",html)
        html,_=render("示例","**访问令牌**：DemoSecret987\n\n| 项目 | 结果 |\n|---|---|\n|密码：test@DemoSecret987!|12.30%|")
        self.assertNotIn("DemoSecret987",html)
        self.assertIn("12.30%",html)

    def test_private_title_and_local_paths(self):
        from sharehtml import suggested_name
        from unittest.mock import patch
        title="**API key**: TESTSECRET"
        for item in [title, "nas.home.ts.net:6806", r"D:\Private Folder\record", "CON"]:
            self.assertEqual(suggested_name(item),"思源笔记")
        self.assertEqual(suggested_name("项目 / 结果"),"项目 _ 结果")
        body="地址 nas.home.ts.net:6806/path\n\n" + r"共享 \\server\Private Folder\record" + "\n\n" + r"D:\Private Folder\record"
        from contextlib import nullcontext
        from importlib.util import find_spec
        engines=[nullcontext()]
        if find_spec("mistune"):
            engines.append(patch("sharehtml.shutil.which",return_value=None))
        for engine in engines:
            with engine:
                html,warnings=render(title,body)
                self.assertTrue(warnings)
                for word in ["TESTSECRET","nas.home","Private","server","record"]:
                    self.assertNotIn(word,html)

    def test_visible_portable_paths_and_version_numbers(self):
        from sharehtml import suggested_name
        from unittest.mock import patch
        import shutil
        from importlib.util import find_spec
        paths=["C:/Users/demo/privateA","//files/share/privateB","/volume1/home/privateC",
               "/home/demo/privateD","file:///D:/Private Folder/privateE",
               "/Users/demo/privateF","/mnt/d/privateG","/data/assets/privateH",
               "192.168.1.22:6806/privateI","10.0.0.1/privateJ"]
        for path in paths:
            self.assertEqual(suggested_name(path),"思源笔记",path)
        keep="版本 10.2.3 和编号 110.2.3.4 及 DOI 10.1000/example"
        self.assertEqual(suggested_name("版本 10.2.3"),"版本 10.2.3")
        engines=[shutil.which("pandoc")]
        if engines[0] and find_spec("mistune"):engines.append(None)
        for exe in engines:
            with patch("sharehtml.shutil.which",return_value=exe):
                body="# C:/Us**ers**/demo/privateTitle\n\n"+ "\n\n".join(paths+[keep])
                html,issues=render(paths[0],body)
                self.assertTrue(issues)
                self.assertNotIn("private",html+str(issues))
                self.assertIn(keep,html)

    def test_repeat_asset_snapshot(self):
        from PIL import Image
        import sharehtml,io
        reads=[]
        def read(path):
            reads.append(path)
            if "miss" in path:raise OSError("offline")
            out=io.BytesIO()
            Image.new("RGB",(320,48),"blue").save(out,"PNG")
            return out.getvalue()
        md="![图](assets/demo.png) ![复用](./assets/demo.png) ![再次](assets/d%65mo.png)\n\n"
        md+="![缺](assets/miss.png) ![缺](assets/miss.png)"
        draft=sharehtml.prepare("样本",md,read)
        self.assertEqual(reads,["assets/demo.png","assets/miss.png"])
        self.assertEqual(list(draft.gaps),[4,5])
        html,issues=draft.output()
        self.assertEqual(html.count("data:image/png;base64,"),1)
        self.assertEqual(html.count('<use href="#picture-1"'),2)
        self.assertNotIn("demo.png",html+str(issues))
        self.assertNotIn("miss.png",html+str(issues))
        self.assertEqual(draft.output(expand=True)[0].count("<img "),3)
        self.assertEqual(draft.output(),(html,issues))
        self.assertEqual(len(reads),2)
        draft.used=24_000_000
        with self.assertRaisesRegex(ValueError,"展开"):
            draft.output(expand=True)
        self.assertEqual(draft.output(),(html,issues))

    def test_hidden_channels_removed_from_original_and_repaired_png(self):
        import base64, re, sharehtml
        def sample(hidden):
            img=Image.new("RGBA",(4,1))
            img.putdata([(*hidden,0),(10,20,30,1),(33,44,55,128),(200,100,80,255)])
            buf=io.BytesIO()
            img.save(buf,"PNG")
            return buf.getvalue()
        data=sample((200,33,88))
        draft=sharehtml.prepare("透明图片","![图](assets/one.png) ![缺](broken)",lambda _:data)
        draft.replace(2,sample((80,75,90)))
        for expanded in (False,True):
            html,issues=draft.output(expand=expanded)
            self.assertFalse(issues)
            images=re.findall(r"data:image/png;base64,([a-zA-Z0-9+/=]+)",html)
            self.assertEqual(len(images),2 if expanded else 1)
            for encoded in images:
                with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
                    self.assertEqual([image.getpixel((x,0)) for x in range(4)],
                        [(0,0,0,0),(10,20,30,1),(33,44,55,128),(200,100,80,255)])
        with Image.open(io.BytesIO(data)) as original:
            self.assertEqual(original.getpixel((0,0)),(200,33,88,0))

    def test_shared_png_across_assets_and_repairs(self):
        import sharehtml
        from PIL.PngImagePlugin import PngInfo
        def png(tag):
            info=PngInfo()
            info.add_text("Comment",tag)
            data=io.BytesIO()
            Image.new("RGB",(320,50),"red").save(data,"PNG",pnginfo=info)
            return data.getvalue()
        md=" ".join(f"![图]({key})" for key in
            ("missing","assets/a.png","assets/b.png","assets/a.png","gap"))
        draft=sharehtml.prepare("去重",md,png)
        self.assertIs(draft.figures[0][0],draft.figures[1][0])
        before=draft.output()
        draft.replace(5,png("last"))
        draft.replace(1,png("first"))
        self.assertIs(draft.patches[1][0],draft.figures[0][0])
        html,issues=draft.output()
        self.assertFalse(issues)
        self.assertEqual(html.count("data:image/png;base64,"),1)
        self.assertEqual(html.count('<use href="#picture-1"'),4)
        self.assertEqual(html.count('id="zoom-'),5)
        self.assertEqual(draft.output(expand=True)[0].count("<img "),5)
        draft.excluded.add(draft.figures[0][0])
        hidden=draft.output()[0]
        self.assertNotIn("data:image/png;base64,",hidden)
        self.assertEqual(hidden.count("〔插图已省略〕"),5)
        draft.excluded.clear()
        draft.undo(1)
        self.assertEqual(draft.output()[0].count('<use href="#picture-2"'),3)
        draft.undo(5)
        self.assertEqual(draft.output(),before)

    def test_offline_repairs(self):
        import base64,sharehtml
        from PIL.PngImagePlugin import PngInfo
        from unittest.mock import Mock
        callback=Mock(side_effect=OSError("private host"))
        draft=sharehtml.prepare("演示","![a](assets/private.png) ![b](https://private.invalid/b.png)",callback)
        before=draft.output()
        self.assertEqual(list(draft.gaps),[1,2])
        metadata=PngInfo()
        metadata.add_text("Comment","private marker")
        buf=io.BytesIO()
        Image.new("RGB",(600,20),"red").save(buf,"PNG",pnginfo=metadata)
        draft.replace(2,buf.getvalue())
        html,issues=draft.output()
        self.assertIn('id="zoom-2"',html)
        self.assertNotIn('id="missing-2"',html)
        self.assertIn("第 1 张图片未导出","".join(issues))
        self.assertNotIn("private",html+str(issues)+str(draft.gaps))
        self.assertNotIn(b"private marker",base64.b64decode(html.split("base64,")[1].split('"')[0]))
        with self.assertRaises(ValueError):draft.replace(3,buf.getvalue())
        with self.assertRaises(OSError):draft.replace(2,b"not an image")
        self.assertEqual(draft.output(),(html,issues))
        draft.used=23_999_999
        with self.assertRaises(ValueError):draft.replace(1,buf.getvalue())
        draft.used=0
        draft.replace(1,buf.getvalue())
        self.assertNotIn('class="gaps"',draft.output()[0])
        self.assertFalse(draft.output()[1])
        draft.undo(2)
        draft.undo(1)
        self.assertEqual(draft.output(),before)
        callback.assert_called_once_with("assets/private.png")

    def test_same_asset_batch_repair(self):
        import sharehtml
        from unittest.mock import Mock
        read=Mock(side_effect=OSError())
        body=" ".join(f"![a]({p})" for p in [
            "assets/secret.png","assets/secret.png","assets/other.png","./assets/secret.png",
            "https://example.invalid/a.png","https://example.invalid/a.png"])
        draft=sharehtml.prepare("演示",body,read)
        self.assertEqual(read.call_count,2)
        self.assertEqual(draft.repair_slots(2),(1,2,4))
        self.assertEqual(draft.repair_slots(5),(5,))
        self.assertNotIn("secret",str(vars(draft)))
        buf=io.BytesIO()
        Image.new("RGB",(100,40),"green").save(buf,"PNG")
        draft.replace(1,buf.getvalue())
        self.assertEqual(draft.repair_slots(4),(2,4))
        first=draft.patches[1]
        draft.replace(4,buf.getvalue(),related=True)
        self.assertIs(draft.patches[1],first)
        html=draft.output()[0]
        self.assertEqual(html.count("data:image/png;base64,"),1)
        self.assertEqual(draft.output(expand=True)[0].count("<img "),3)
        self.assertEqual(html.count('href="#picture-1"'),2)
        self.assertIn('id="missing-3"',html)
        draft.undo(2)
        self.assertEqual(draft.output()[0].count('href="#picture-1"'),1)
        self.assertIn('id="missing-2"',draft.output()[0])
        self.assertEqual(draft.repair_slots(2),(2,))
        self.assertEqual(read.call_count,2)

    def test_repair_uses_sanitized_chapter(self):
        import sharehtml
        md=("![a](assets/private.png)\n\n## 收入 & **成本**\n\n![b](assets/private.png)"
            "\n\n### 明细 https://private.invalid/a\n\n![c](assets/private.png)")
        draft=sharehtml.prepare("测试",md)
        self.assertEqual(draft.gap_location(1),"正文开头")
        self.assertEqual(draft.gap_location(2),"目录 01 · 收入 & 成本")
        self.assertTrue(draft.gap_location(3).startswith("目录 02 · 明细"))
        self.assertNotIn("private",draft.gap_location(3))

    def test_repair_chapter_follows_selection(self):
        import notes_ui,sharehtml
        from tkinter import ttk
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        draft=sharehtml.prepare("演示","## 甲\n\n![a](assets/a.png)\n\n## 乙\n\n![b](assets/b.png)")
        ui.review_html(("演示",*draft.output(),draft))
        picker=next(w for row in ui.main.winfo_children() for w in row.winfo_children()
                    if isinstance(w,ttk.Combobox))
        location=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Label)
                      and w.cget("text")=="目录 01 · 甲")
        picker.current(1)
        picker.event_generate("<<ComboboxSelected>>")
        self.assertEqual(location.cget("text"),"目录 02 · 乙")

    def test_repair_budget_counts_unique_png_only(self):
        import sharehtml,io
        def png(color):
            buf=io.BytesIO()
            Image.new("RGB",(50,31),color).save(buf,"PNG")
            return buf.getvalue()
        green,red=png("green"),png("red")
        draft=sharehtml.prepare("测试","![a](assets/a.png) ![b](https://example.org/b) ![c](https://example.org/c)",lambda _:green)
        draft.used=24_000_000
        draft.replace(2,green)
        with self.assertRaisesRegex(ValueError,"总量"):draft.replace(3,red)
        self.assertNotIn(3,draft.patches)
        draft.used=0
        draft.replace(2,red)
        draft.used=24_000_000-draft.patches[2][1]
        draft.replace(3,red)
        self.assertEqual(draft.output()[0].count("data:image/png;base64,"),2)
        with self.assertRaisesRegex(ValueError,"展开"):draft.output(expand=True)

    def test_repair_window(self):
        import notes_ui,sharehtml,tempfile
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.run=lambda task,done:done(task())
        draft=sharehtml.prepare("演示","![a](https://private.invalid/a.png)")
        ui.review_html(("演示",*draft.output(),draft))
        def press(text):
            next(b for b in ui.buttons if b.cget("text")==text).invoke()
        with tempfile.TemporaryDirectory() as folder,patch.object(notes_ui.filedialog,"askopenfilename") as pick,patch.object(
                notes_ui.filedialog,"asksaveasfilename") as save,patch.object(notes_ui.os,"startfile",create=True) as launch:
            file=Path(folder)/"private.png"
            Image.new("RGB",(50,31),"green").save(file)
            pick.return_value=""
            press("本机补图…")
            self.assertFalse(draft.patches)
            pick.return_value=str(file)
            press("本机补图…")
            self.assertIn(1,draft.patches)
            press("预览网页")
            old=Path(launch.call_args.args[0])
            self.assertIn(b"data:image/png;base64,",old.read_bytes())
            press("撤销补图")
            self.assertFalse(draft.patches)
            self.assertFalse(old.exists())
            press("预览网页")
            missing=Path(launch.call_args.args[0])
            self.assertNotEqual(missing,old)
            self.assertNotIn(b"data:image/png;base64,",missing.read_bytes())
            press("本机补图…")
            self.assertFalse(missing.exists())
            file.unlink()
            press("预览网页")
            preview=Path(launch.call_args.args[0])
            dest=Path(folder)/"share.html"
            save.return_value=str(dest)
            press("另存 HTML")
            self.assertEqual(preview.read_bytes(),dest.read_bytes())
            html=dest.read_text(encoding="utf8")
            self.assertIn("data:image/png;base64,",html)
            self.assertNotIn("private",html)
            self.assertNotIn('class="missing"',html)
            saved=dest.read_bytes()
            dest.write_bytes(b"external replacement")
            press("预览网页")
            saved_preview=Path(launch.call_args.args[0])
            self.assertNotEqual(dest,saved_preview)
            self.assertEqual(saved_preview.read_bytes(),saved)
            self.assertEqual(dest.read_bytes(),b"external replacement")

    def test_review_cleanup_retry(self):
        import notes_ui
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.review_html(("演示",*render("演示","仅本机预览")))
        button=next(b for b in ui.buttons if b.cget("text")=="预览网页")
        with patch.object(notes_ui.os,"startfile",create=True) as launch:
            button.invoke()
            old=Path(launch.call_args.args[0])
            self.assertTrue(old.exists())
            with patch.object(ui.share_preview_dir,"cleanup",side_effect=PermissionError):
                button.invoke()
                launch.assert_called_once()
                self.assertIn("占用",ui.msg.get())
                self.assertTrue(old.exists())
            launch.side_effect=OSError
            button.invoke()
            self.assertFalse(old.exists())
            self.assertFalse(Path(launch.call_args.args[0]).parent.exists())
            self.assertIn("无法打开",ui.msg.get())
            self.assertIsNone(ui.share_preview_dir)

    def test_review_before_saving(self):
        import notes_ui, tempfile
        from unittest.mock import Mock, patch
        ui=Mock(preview_dir=None,collection_baseline=None)
        ui.draft_value.side_effect=lambda:notes_ui.Window.draft_value(ui)
        actions={}
        ui.button.side_effect=lambda row,text,fn,*args:actions.update({text:fn})
        ui.run.side_effect=lambda task,done:done(task())
        ui.close.side_effect=lambda:notes_ui.Window.close(ui)
        ui.busy=False
        html,issues=render("标题","测试内容")
        with tempfile.TemporaryDirectory() as folder, patch("notes_ui.os.startfile",create=True) as launch, patch("notes_ui.filedialog.asksaveasfilename") as dialog:
            target=Path(folder)/"测试.html"
            notes_ui.Window.review_html(ui,("标题",html,issues))
            self.assertIn("没有图片",str(ui.label.call_args_list))
            dialog.assert_not_called()
            actions["预览网页"]()
            temp=Path(launch.call_args.args[0])
            self.assertEqual(temp.read_bytes(),html.encode("utf-8"))
            dialog.return_value=""
            actions["另存 HTML"]()
            self.assertFalse(target.exists())
            dialog.return_value=str(target)
            actions["另存 HTML"]()
            self.assertEqual(temp.read_bytes(),target.read_bytes())
            with self.assertRaises(FileExistsError):
                notes_ui.publish(target,"覆盖")
            self.assertEqual(temp.read_bytes(),target.read_bytes())
            with patch("notes_ui.messagebox.askyesnocancel") as prompt:
                actions["完成"]()
                prompt.assert_not_called()
            self.assertFalse(temp.exists())
            self.assertTrue(target.exists())

    def test_sample(self):
        html, warnings=sample()
        self.assertEqual([],warnings)
        self.assertIn("<table>",html)
        self.assertIn('href="#chapter-3"',html)
        self.assertIn("src=\"data:image/png;base64,",html)

    def test_no_requests_or_unsafe_content(self):
        requested=[]
        body = """((20231212121212-abcdefg "name"))
{{SELECT * FROM blocks}}

![远程](https://tracker.invalid/pixel.png)
![越界](assets/%2E%2E/test.png)
[附件](assets/file.pdf)
[链接](siyuan://blocks/20231212121212-abcdefg)
<script>evil()</script>
<img src="http://tracker.invalid/x" onerror="alert(1)">

Authorization: Token FAKEPRIVATE
**API key**: FAKEPRIVATE
API Token：`FAKEPRIVATE`
"""
        html,warnings=render("示例 <bad>",body,requested.append)
        self.assertEqual(requested,[])
        for text in ["<script", "<bad>", "tracker.invalid", "20231212121212", "FAKEPRIVATE", "SELECT", "file.pdf"]:
            self.assertNotIn(text,html)
        self.assertTrue(any("附件" in w for w in warnings))
        self.assertIn("default-src 'none'",html)

    def test_errors_do_not_leak(self):
        def fail(path):
            raise OSError("DoNotInclude")
        html,warnings=render("标题","![正文](assets/image.png)",fail)
        self.assertNotIn("DoNotInclude",html+str(warnings))
        self.assertIn("图片未导出",html)
        self.assertTrue(warnings)

    def test_strip_metadata(self):
        from base64 import b64decode
        import re
        from PIL.PngImagePlugin import PngInfo
        info=PngInfo()
        info.add_text("Author","Private")
        data=io.BytesIO()
        with Image.open(ROOT/"icons/petal32.png") as im:
            im.save(data,format="PNG",pnginfo=info)
        html,warnings=render("示例","![正文](assets/icon.png)",lambda _:data.getvalue())
        self.assertNotIn(b"Private",b64decode(re.search(r'base64,([^"]+)',html)[1]))
        self.assertEqual([],warnings)


if __name__=="__main__":
    import sys
    if "--sample" in sys.argv:
        (ROOT.parent/"思源分享示例.html").write_text(sample()[0],encoding="utf-8")
        sys.argv.remove("--sample")
    unittest.main()
