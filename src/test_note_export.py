import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from docx import Document
import note_export


class Sample:
    def __init__(self):
        self.calls=[]

    def export(self,doc_id):
        return dict(title="示例手册",markdown="""# 示例

| 名称 | 值 |
|---|---|
| Alpha | 12.5% |

![图](assets/sample.png)
![重复](assets/sample.png)
![外部](https://cdn.invalid/track.png)
![缺失](assets/missing.png)
[文件](assets/notes.zip)
[内链](siyuan://blocks/20230101000000-abcdefg)
""")

    def asset(self,name):
        self.calls.append(name)
        if name=="assets/sample.png":
            return (Path(__file__).resolve().parents[1]/"icons/petal32.png").read_bytes()
        raise OSError("PRIVATE")


class Tests(unittest.TestCase):
    def _merged_note(self):
        self.client.export=lambda _:dict(title="合并表格",markdown="""<table>
<thead><tr><th rowspan="2">组别</th><th colspan="2">随访</th><th rowspan="2">图标</th></tr>
<tr><th>首月</th><th>次月</th></tr></thead>

<tbody><tr><td rowspan="2">甲组</td><td>0.50%</td><td>12.30%</td><td rowspan="2"><img src="assets/sample.png"></td></tr>
<tr><td colspan="2">备注</td></tr>
<tr><td>乙组</td><td></td><td>9.00%</td><td></td></tr></tbody>
</table>

表后说明""")
        return self.client

    def test_merged_word(self):
        for i,exe in enumerate(dict.fromkeys([None,note_export.shutil.which("pandoc")])):
            with self.subTest(exe=exe),patch("note_export.shutil.which",return_value=exe):
                path=self.base/f"merged-{i}.docx"
                note_export.export(self._merged_note(),"sample",path)
                doc=Document(path)
                grid=doc.tables[0]
                self.assertEqual([[c.text.strip() for c in row.cells] for row in grid.rows],
                    [["组别","随访","随访","图标"],["组别","首月","次月","图标"],
                     ["甲组","0.50%","12.30%",""],["甲组","备注","备注",""],
                     ["乙组","","9.00%",""]])
                for a,b in [((0,0),(1,0)),((0,1),(0,2)),((2,3),(3,3)),((3,1),(3,2))]:
                    self.assertIs(grid.cell(*a)._tc,grid.cell(*b)._tc)
                self.assertEqual(len(doc.inline_shapes),1)
                self.assertEqual(len(grid.cell(2,3)._tc.xpath(".//w:drawing")),1)
                self.assertIn("表后说明",[p.text.strip() for p in doc.paragraphs])

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "separate Word process")
    def test_task_pdf(self):
        import pymupdf,sharehtml
        md="- [x] **已发**\n- [ ] 待办\n  - [X] 确认\n- 普通"
        for i,exe in enumerate(dict.fromkeys([None,note_export.shutil.which("pandoc")])):
            with self.subTest(exe=exe),patch("note_export.shutil.which",return_value=exe):
                dest=self.base/f"tasks-{i}.pdf"
                note_export.export_reviewed(sharehtml.prepare("清单",md),dest)
                with pymupdf.open(dest) as pdf:
                    self.assertEqual(len(pdf),1)
                    text=pdf[0].get_text().replace(" ","")
                    for item in ("☑已发","☐待办","☑确认","普通"):
                        self.assertEqual(text.count(item),1)

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "separate Word process")
    def test_merged_pdf(self):
        import pymupdf
        for i,exe in enumerate(dict.fromkeys([None,note_export.shutil.which("pandoc")])):
            with self.subTest(exe=exe),patch("note_export.shutil.which",return_value=exe):
                path=self.base/f"merged-{i}.pdf"
                note_export.export(self._merged_note(),"sample",path)
                with pymupdf.open(path) as pdf:
                    self.assertEqual(len(pdf),1)
                    page=pdf[0]
                    for token in ("组别","随访","甲组","乙组","备注","表后说明"):
                        self.assertEqual(page.get_text().replace(" ","").count(token),1)
                    first,second,last=[page.search_for(n)[0] for n in ("0.50%","12.30%","9.00%")]
                    self.assertLess(first.x1,second.x0)
                    self.assertLess(abs(second.x0-last.x0),8)
                    self.assertGreater(last.y0,second.y1)
                    images=page.get_image_info()
                    self.assertEqual(len(images),1)
                    self.assertGreater(images[0]["bbox"][0],second.x1)

    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.client=Sample()

    def test_invalid_merges_do_not_publish(self):
        for fragment in (
            '<tr><td colspan="64">A</td></tr>',
            '<tr><td rowspan="2">A</td></tr>',
            '<tr><td>A</td><td rowspan="2">B</td></tr><tr><td colspan="2">C</td></tr>',
            '<thead><tr><th rowspan="2">A</th></tr></thead><tbody><tr><td>B</td></tr></tbody>',
        ):
            with self.subTest(fragment=fragment),patch("note_export.shutil.which",return_value=None):
                self.client.export=lambda _:dict(title="测试",markdown="<table>"+fragment+"</table>")
                dest=self.base/"invalid.docx"
                with self.assertRaisesRegex(ValueError,"网页 ZIP"):
                    note_export.export(self.client,"sample",dest)
                self.assertFalse(dest.exists())
                self.assertFalse(list(self.base.glob(".fd-share-*")))

    def test_combined_span_and_nested_table(self):
        self.client.export=lambda _:dict(title="嵌套",markdown="""<table>
<tr><td colspan="2" rowspan="2">前<table><tr><td>内部</td><td>2.50%</td></tr></table>后</td><td>A</td></tr>
<tr><td>B</td></tr></table>""")
        dest=self.base/"nested.docx"
        with patch("note_export.shutil.which",return_value=None):
            note_export.export(self.client,"sample",dest)
        doc=Document(dest)
        outer=doc.tables[0]
        self.assertEqual((len(outer.rows),len(outer.columns)),(2,3))
        self.assertEqual(outer.cell(1,2).text,"B")
        merged=outer.cell(0,0)
        self.assertIs(merged._tc,outer.cell(1,1)._tc)
        self.assertEqual([p.text for p in merged.paragraphs],["前","后"])
        self.assertEqual([c.text for c in merged.tables[0].rows[0].cells],["内部","2.50%"])

    def _proof(self):
        import io,sharehtml
        from PIL import Image
        from unittest.mock import Mock
        from PIL.PngImagePlugin import PngInfo
        client=Mock()
        client.export.return_value=dict(title="审阅稿",markdown=(
            "本次结果 12.5%\n\n![图](assets/lost.png)\n\n[原件](assets/private.pdf)"))
        client.asset.side_effect=OSError("offline")
        path=self.base/"private.png"
        metadata=PngInfo()
        metadata.add_text("Comment","PRIVATE_MARKER")
        Image.new("RGB",(360,96),"teal").save(path,pnginfo=metadata)
        return client,path

    def test_cover_pixels(self):
        import base64,io,notes_ui,sharehtml,tkinter as tk
        from tkinter import ttk
        from PIL import Image
        buf=io.BytesIO()
        # A portrait page scrolls in the editor and remains one image in Word.
        Image.new("RGBA",(800,1200),(254,22,83,90)).save(buf,"PNG")
        draft=sharehtml.prepare("样本","![A](assets/a.png) ![B](assets/b.png) ![C](assets/c.png)",
                                lambda p:buf.getvalue() if "c.png" not in p else b"bad")
        draft.replace(3,buf.getvalue())
        original=draft.output()
        img,ids=draft.image_groups()[0]
        self.assertEqual(ids,[1,2,3])
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        outputs=[]
        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)
        def click(parent,label):
            next(b for b in children(parent) if isinstance(b,ttk.Button) and b["text"]==label).invoke()
        for action in ("取消","应用到副本"):
            dlg=notes_ui.choose_share_images(ui.root,draft,outputs.append)
            dlg.transient("")
            dlg.attributes("-alpha",0)
            dlg.deiconify()
            dlg.update()
            click(dlg,"框选遮挡…")
            top=dlg.grab_current()
            top.attributes("-alpha",0)
            top.update()
            canvas=next(c for c in children(top) if isinstance(c,tk.Canvas))
            canvas.yview_moveto(.25)
            top.update()
            y=int(canvas.canvasy(0))
            self.assertGreater(y,0)
            for x in (80,140):
                canvas.event_generate("<ButtonPress-1>",x=x,y=60)
                canvas.event_generate("<B1-Motion>",x=x-35,y=40)
                canvas.event_generate("<ButtonRelease-1>",x=x-35,y=40)
            click(top,"撤销一处")
            click(top,"完成")
            click(dlg,action)
            if action=="取消":
                self.assertFalse(outputs)
                self.assertEqual(draft.output(),original)
        key=sharehtml.image_key(img)
        self.assertEqual(draft.covers[key],((45,y+40,81,y+61),))
        self.assertEqual(outputs,[draft.output()])
        for expand in (True,False):
            html=draft.output(expand=expand)[0]
            self.assertNotIn(img[0],html)
            new=sharehtml.covered_image(img,draft.covers[key])[0]
            self.assertEqual(html.count(new),3 if expand else 1)
        def check(data):
            with Image.open(io.BytesIO(data)) as pic:
                self.assertEqual(pic.getpixel((45,y+40)),(32,40,54,255))
                self.assertEqual(pic.getpixel((80,y+60)),(32,40,54,255))
                for x in (44,81,130):
                    self.assertEqual(pic.getpixel((x,y+50)),(254,22,83,90))
        check(base64.b64decode(new))
        for suffix,prefix in (("zip","images/"),("docx","word/media/")):
            target=self.base/("covered."+suffix)
            note_export.export_reviewed(draft,target)
            with zipfile.ZipFile(target) as z:
                files=[n for n in z.namelist() if n.startswith(prefix)]
                self.assertTrue(files)
                for name in files:check(z.read(name))

    def test_image_selection(self):
        import notes_ui,sharehtml,io
        from PIL import Image
        from tkinter import ttk
        from unittest.mock import Mock
        _,path=self._proof()
        secret=path.read_bytes()
        buf=io.BytesIO()
        Image.new("RGB",(29,19),"green").save(buf,"PNG")
        read=Mock(side_effect=[secret,buf.getvalue(),secret,OSError()])
        draft=sharehtml.prepare("预览","正文 12.5%  "+" ".join(
            f"![图](assets/{key}.png)" for key in ("a","b","a","c","missing")),read)
        draft.replace(5,secret)
        original=draft.output()
        self.assertEqual([ids for img,ids in draft.image_groups()],[[1,3,4,5],[2]])
        excluded=draft.image_groups()[0][0][0]
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.run=lambda task,done:done(task())
        ui.review_html(("演示",*original,draft))
        def press(text):
            next(b for b in ui.buttons if b.cget("text")==text).invoke()
        def choose(button,bulk=None):
            press("选择插图…")
            dlg=ui.root.grab_current()
            dlg.transient("")
            dlg.attributes("-alpha",0)
            dlg.deiconify()
            dlg.update()
            children=[w for group in dlg.winfo_children()[0].winfo_children() for w in group.winfo_children()]
            tree=next(w for w in children if isinstance(w,ttk.Treeview))
            ui.root.update_idletasks()
            self.assertEqual(len(tree.get_children()),2)
            if bulk:
                next(w for w in children if isinstance(w,ttk.Button) and w.cget("text")==bulk).invoke()
            else:
                x,y,w,h=tree.bbox("0","keep")
                tree.event_generate("<Button-1>",x=x+w//2,y=y+h//2)
            next(w for w in children if isinstance(w,ttk.Button) and w.cget("text")==button).invoke()
        choose("取消")
        self.assertEqual(draft.output(),original)
        choose("应用到副本")
        html=draft.output()[0]
        self.assertEqual(html.count("〔插图已省略〕"),4)
        self.assertNotIn(excluded,html)
        self.assertNotIn("#picture-",html)
        self.assertNotIn("missing-5",html)
        dest=self.base/"share.html"
        with patch.object(notes_ui.filedialog,"asksaveasfilename",return_value=str(dest)):
            press("另存 HTML")
        self.assertEqual(dest.read_bytes(),html.encode())
        press("继续导出")
        archive=self.base/"share.zip"
        note_export.export_reviewed(draft,archive)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.read("index.html"),html.encode())
            self.assertEqual([n for n in z.namelist() if n.startswith("images/")],["images/image-001.png"])
            self.assertEqual(Image.open(io.BytesIO(z.read("images/image-001.png"))).size,(29,19))
        doc=self.base/"share.docx"
        note_export.export_reviewed(draft,doc)
        with zipfile.ZipFile(doc) as z:
            media=[z.read(n) for n in z.namelist() if n.startswith("word/media/")]
            self.assertEqual([Image.open(io.BytesIO(data)).size for data in media],[(29,19)])
        choose("应用到副本")
        self.assertEqual(draft.output(),original)
        choose("应用到副本","全不选")
        self.assertNotIn("data:image/",draft.output()[0])
        self.assertEqual(draft.output(expand=True)[0].count("〔插图已省略〕"),5)
        choose("应用到副本","全选")
        self.assertEqual(draft.output(),original)
        self.assertEqual(read.call_count,4)

    def test_reviewed_formats(self):
        import notes_ui,io
        from PIL import Image
        client,path=self._proof()
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.run=lambda task,done:done(task())
        ui.pick=lambda c,cb,label:cb(dict(id="sample",title="审阅稿",path="/sample"))
        client.export_selected=lambda doc:client.export(doc["id"])
        def press(label):
            next(b for b in ui.buttons if b.cget("text")==label).invoke()
        note_export.present(ui,client)
        press("先预览或补图…")
        client.export.side_effect=OSError("offline")
        with patch.object(notes_ui.filedialog,"askopenfilename",return_value=str(path)):
            press("本机补图…")
        path.unlink()
        def save(label,name):
            dest=self.base/name
            with patch.object(notes_ui.filedialog,"asksaveasfilename",return_value=str(dest)):
                press(label)
            self.assertTrue(dest.is_file())
            press("继续导出")
            return dest
        html=save("另存 HTML","note.html").read_bytes()
        with zipfile.ZipFile(save("网页和图片 ZIP","note.zip")) as z:
            self.assertEqual(z.read("index.html"),html)
            self.assertFalse(any(p.startswith("attachments/") for p in z.namelist()))
            png=z.read("images/image-001.png")
            self.assertNotIn(b"PRIVATE_MARKER",png)
            self.assertEqual(Image.open(io.BytesIO(png)).size,(360,96))
            self.assertNotIn("图片未导出",z.read("阅读说明.txt").decode("utf-8-sig"))
        doc=Document(save("Word","note.docx"))
        self.assertEqual(len(doc.inline_shapes),1)
        self.assertIn("12.5%","".join(p.text for p in doc.paragraphs))
        press("撤销补图")
        with zipfile.ZipFile(save("网页和图片 ZIP","without.zip")) as z:
            self.assertNotIn("images/image-001.png",z.namelist())
            self.assertIn("图片未导出",z.read("index.html").decode())
        client.export.assert_called_once_with("sample")
        client.asset.assert_called_once_with("assets/lost.png")

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "separate Word process")
    def test_reviewed_pdf(self):
        import pymupdf,sharehtml
        client,path=self._proof()
        draft=sharehtml.prepare(**client.export("sample"),read_asset=client.asset)
        draft.replace(1,path.read_bytes())
        path.unlink()
        dest=self.base/"checked.pdf"
        note_export.export_reviewed(draft,dest)
        with pymupdf.open(dest) as pdf:
            text="".join(page.get_text() for page in pdf)
            self.assertIn("12.5%",text)
            self.assertNotIn("图片未导出",text)
            self.assertNotIn("private",text)
            self.assertTrue(any(page.get_images() for page in pdf))
        with self.assertRaises(FileExistsError):note_export.export_reviewed(draft,dest)
        draft.excluded=set(dict(draft.image_groups()))
        removed=self.base/"removed.pdf"
        note_export.export_reviewed(draft,removed)
        with pymupdf.open(removed) as pdf:
            self.assertFalse(any(page.get_images() for page in pdf))
            self.assertIn("12.5%","".join(page.get_text() for page in pdf))

    def test_zip(self):
        dest=self.base/"文档.zip"
        issues=note_export.export(self.client,"sample",dest)
        self.assertIn("图片",str(issues))
        self.assertIn("附件",str(issues))
        self.assertEqual(self.client.calls,["assets/sample.png","assets/missing.png"])
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(set(z.namelist()),{"index.html","images/image-001.png","阅读说明.txt"})
            self.assertIsNone(z.testzip())
            html=z.read("index.html").decode()
            self.assertEqual(html.count("base64,"),1)
            self.assertIn('<use href="#picture-1"',html)
            for val in ["cdn.invalid","siyuan://","PRIVATE"]:
                self.assertNotIn(val,html+str(issues))

    def test_selected_assets(self):
        import io
        buffer=io.BytesIO()
        Document().save(buffer)
        files={"assets/内部样例.txt":"表格说明 12.5%".encode(),"assets/data.docx":buffer.getvalue()}
        body="""[内部样例.txt](assets/%E5%86%85%E9%83%A8%E6%A0%B7%E4%BE%8B.txt)
[再次引用](./assets/内部样例.txt)
[附表](assets/data.docx)
[其他](assets/private.pdf)
[外部](https://bad.invalid/abc.pdf)
[越界](assets/%2e%2e/private.pdf)
[脚本](assets/x.exe)
"""
        client=self.client
        client.export=lambda _:dict(title="样例",markdown=body)
        def asset(path):
            client.calls.append(path)
            return files[path]
        client.asset=asset
        from contextlib import nullcontext
        from importlib.util import find_spec
        for mode in ([True,False] if find_spec("mistune") else [False]):
            with patch("sharehtml.shutil.which",return_value=None) if mode else nullcontext():
                choices=note_export.attachment_choices(client.export("x"))
                self.assertEqual(choices,(*files,"assets/private.pdf"))
                self.assertEqual(client.calls,[])
                target=self.base/f"{mode}.zip"
                issues=note_export.export(client,"x",target,attachments=(*files,choices[0]))
                self.assertEqual(client.calls,list(files))
                client.calls.clear()
                with zipfile.ZipFile(target) as z:
                    self.assertEqual(set(z.namelist()),{"index.html","阅读说明.txt","attachments/file-001.txt","attachments/file-002.docx"})
                    self.assertEqual(z.read("attachments/file-001.txt"),files[choices[0]])
                    self.assertEqual(z.read("attachments/file-002.docx"),buffer.getvalue())
                    text=z.read("index.html").decode()
                    self.assertEqual(text.count('href="attachments/file-001.txt"'),2)
                    self.assertIn('href="attachments/file-002.docx"',text)
                    for name in ("内部样例.txt","data.docx","private.pdf","bad.invalid","x.exe"):
                        self.assertNotIn(name,text+str(issues))

    def test_reviewed_attachment_snapshot(self):
        import sharehtml,notes_ui,io,pymupdf
        from unittest.mock import Mock,call
        from PIL import Image
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((20,40),"Sample")
            raw=pdf.tobytes()
        _,private=self._proof()
        buf=io.BytesIO()
        Image.new("RGB",(29,19),"teal").save(buf,"PNG")
        client=Mock()
        client.export_selected.return_value=dict(title="检查",markdown=(
            "说明 12.5% ![图](assets/a.png) ![图](assets/missing.png) "
            "[原件](assets/file.pdf) [不附带](assets/internal.txt) [重复](assets/file.pdf)"))
        client.asset.side_effect=[private.read_bytes(),OSError(),raw]
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.close)
        ui.run=lambda task,done:done(task())
        doc=dict(id="x",path="/检查",title="检查")
        with patch.object(ui,"review_html") as page:
            ui.prepare_review(client,doc,"暖纸")
        result=page.call_args.args[0]
        draft,files=result[-2:]
        draft.excluded.add(draft.figures[0][0])
        ui.review_html((result[0],*draft.output(),draft,files))
        def press(label):next(b for b in ui.buttons if b["text"]==label).invoke()
        patch_image=self.base/"patch.png"
        patch_image.write_bytes(buf.getvalue())
        with patch.object(notes_ui.filedialog,"askopenfilename",return_value=str(patch_image)):
            press("本机补图…")
        original=draft.output()
        press("附原件 ZIP…")
        press("返回")
        press("附原件 ZIP…")
        listing=next(w for row in ui.main.winfo_children() for w in row.winfo_children() if w.winfo_class()=="Listbox")
        self.assertFalse(listing.curselection())
        self.assertEqual(listing.size(),2)
        listing.selection_set(0)
        dest=self.base/"chosen.zip"
        with patch("tkinter.messagebox.askokcancel",side_effect=[False,True,True]),patch.object(
                notes_ui.filedialog,"asksaveasfilename",side_effect=["",str(dest)]):
            press("另存含附件的 ZIP")
            press("另存含附件的 ZIP")
            self.assertEqual(client.asset.call_count,2)
            self.assertFalse(dest.exists())
            press("另存含附件的 ZIP")
        self.assertEqual(client.asset.call_args_list,[call("assets/a.png"),call("assets/missing.png"),call("assets/file.pdf")])
        self.assertEqual(client.export_selected.call_args_list,[call(doc)]*3)
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(set(z.namelist()),{"index.html","阅读说明.txt","images/image-001.png","attachments/file-001.pdf"})
            self.assertEqual(z.read("attachments/file-001.pdf"),raw)
            self.assertEqual(Image.open(io.BytesIO(z.read("images/image-001.png"))).size,(29,19))
            html=z.read("index.html").decode()
            self.assertEqual(html.count('href="attachments/file-001.pdf"'),2)
            self.assertEqual(html.count("〔附件未导出〕"),1)
            self.assertIn("〔插图已省略〕",html)
            self.assertNotIn(draft.figures[0][0][0],html)
            self.assertNotIn("internal.txt",html)
            self.assertIn("12.5%",html)
        press("继续导出")
        self.assertEqual(draft.output(),original)
        self.assertNotIn("attachments/",draft.output()[0])
        client.export_selected.side_effect=OSError()
        plain=self.base/"plain.zip"
        with patch.object(notes_ui.filedialog,"asksaveasfilename",return_value=str(plain)):
            press("网页和图片 ZIP")
        with zipfile.ZipFile(plain) as z:
            self.assertEqual(z.read("index.html").decode(),original[0])
            self.assertFalse(any(n.startswith("attachments/") for n in z.namelist()))

    def test_reviewed_attachment_changed(self):
        import sharehtml
        from unittest.mock import Mock
        client=Mock()
        payload=dict(title="复核",markdown="[说明](assets/notes.txt)")
        changed=dict(payload,markdown=payload["markdown"]+" 更新")
        paths={}
        draft=sharehtml.prepare(**payload,candidates=paths)
        files=note_export.ReviewedAttachments(client,dict(id="x"),payload,paths,draft)
        dest=self.base/"review.zip"
        client.asset.return_value=b"test"
        for responses,reads in [([changed],0),([payload,changed],1),([payload,OSError()],1)]:
            client.export_selected.side_effect=responses
            client.asset.reset_mock()
            with self.assertRaises((ValueError,OSError)):files.save(dest,tuple(paths))
            self.assertEqual(client.asset.call_count,reads)
            self.assertFalse(list(self.base.iterdir()))
        client.export_selected.side_effect=[payload,payload]
        with self.assertRaises(ValueError):files.save(dest,["assets/unknown.txt"])
        files.save(dest,tuple(paths))
        with zipfile.ZipFile(dest) as z:
            self.assertNotIn("部分附件未导出",z.read("阅读说明.txt").decode("utf-8-sig"))
        with self.assertRaises(FileExistsError):files.save(dest,tuple(paths))

    def test_attachments_fail_closed(self):
        client=self.client
        client.export=lambda _:dict(title="样例",markdown="[附件](assets/one.pdf)")
        dest=self.base/"copy.zip"
        for name in ("assets/unlinked.pdf","assets/../one.pdf","assets/one.exe","https://bad.invalid/a.pdf"):
            with self.assertRaises(ValueError):
                note_export.export(client,"x",dest,attachments=[name])
        self.assertEqual(client.calls,[])
        for data in (b"broken",b"X"*(16*1024*1024+1)):
            client.asset=lambda _:data
            with self.assertRaises(ValueError):
                note_export.export(client,"x",dest,attachments=["assets/one.pdf"])
            self.assertEqual(list(self.base.iterdir()),[])

    def test_direct_chooser_revision(self):
        import notes_ui, siyuan
        from unittest.mock import Mock
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        doc=dict(id="x",title="合成",path="/合成")
        ui.pick=lambda client,fn,heading:fn(doc)
        errors=[]
        def run(task,done):
            try:
                result=task()
            except siyuan.Error as exc:
                errors.append(str(exc))
            else:
                done(result)
        ui.run=run
        payload=dict(title="合成",markdown="初稿 [一](assets/one.txt) [二](assets/two.txt)")
        changed=dict(payload,markdown=payload["markdown"]+" 新内容")
        dest=self.base/"direct.zip"
        for responses,reads in [
            ([payload,changed],0),
            ([payload,dict(payload,title="已改名")],0),
            ([payload,payload,changed],1),
            ([payload,payload,payload],1),
        ]:
            errors.clear()
            client=Mock()
            client.export_selected.side_effect=responses
            client.asset.return_value=b"second only"
            note_export.present(ui,client)
            next(b for b in ui.buttons if b["text"]=="选择附件…").invoke()
            listing=next(w for row in ui.main.winfo_children() for w in row.winfo_children() if w.winfo_class()=="Listbox")
            listing.selection_set(1)
            with patch("tkinter.messagebox.askokcancel",return_value=True),patch.object(
                    note_export.filedialog,"asksaveasfilename",return_value=str(dest)):
                ui.buttons[0].invoke()
            self.assertEqual(client.export_selected.call_count,len(responses))
            if reads:
                client.asset.assert_called_once_with("assets/two.txt")
            else:
                client.asset.assert_not_called()
            if responses[-1]!=payload:
                self.assertEqual(len(errors),1)
                self.assertIn("文档已变化",errors[0])
                self.assertEqual(list(self.base.iterdir()),[])
            else:
                self.assertFalse(errors)
                with zipfile.ZipFile(dest) as z:
                    self.assertEqual(set(z.namelist()),{"index.html","阅读说明.txt","attachments/file-001.txt"})
                    self.assertEqual(z.read("attachments/file-001.txt"),b"second only")
                    self.assertIn("〔附件未导出〕",z.read("index.html").decode())

    def test_check_versions_ui(self):
        import notes_ui, siyuan
        from unittest.mock import Mock,call
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.pick=lambda client,fn,heading:fn(dict(id="x",title="合成",path="/合成"))
        errors=[]
        def run(task,done):
            try:done(task())
            except siyuan.Error as exc:errors.append(str(exc))
        ui.run=run
        client=Mock()
        client.export_selected.return_value=dict(title="合成",markdown="[甲](assets/a.txt) [乙](assets/b.txt)")
        client.asset.side_effect=[OSError(),b"old",b"new",b"new",b"new"]
        note_export.present(ui,client)
        def press(text):next(b for b in ui.buttons if b["text"]==text).invoke()
        press("选择附件…")
        listing=next(w for row in ui.main.winfo_children() for w in row.winfo_children() if w.winfo_class()=="Listbox")
        listing.selection_set(1)
        dest=self.base/"checked.zip"
        with patch("tkinter.messagebox.askokcancel",return_value=True) as ask,patch.object(
                note_export.filedialog,"asksaveasfilename",return_value=str(dest)):
            press("核对版本")
            self.assertIn("读取失败",errors.pop())
            press("另存含附件的 ZIP")
            ask.assert_not_called()
            press("核对版本")
            listing.selection_set(0)
            press("另存含附件的 ZIP")
            ask.assert_not_called()
            listing.selection_clear(0)
            press("另存含附件的 ZIP")
            self.assertIn("附件 01 已变化",errors.pop())
            self.assertEqual(list(self.base.iterdir()),[])
            press("核对版本")
            press("另存含附件的 ZIP")
        self.assertFalse(errors)
        self.assertEqual(client.asset.call_args_list,[call("assets/b.txt")]*5)
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(z.read("attachments/file-001.txt"),b"new")
            self.assertEqual(len(z.namelist()),3)

    def test_reviewed_same_length_swap(self):
        import sharehtml
        from unittest.mock import Mock
        client=Mock()
        data=dict(title="检查",markdown="[甲](assets/a.txt) [乙](assets/b.txt)")
        client.export_selected.return_value=data
        client.asset.side_effect=[b"one",b"two",b"one",b"new"]
        paths={}
        draft=sharehtml.prepare(**data,candidates=paths)
        files=note_export.ReviewedAttachments(client,dict(id="x"),data,paths,draft)
        versions=files.versions(tuple(paths))
        self.assertEqual(list(self.base.iterdir()),[])
        with self.assertRaisesRegex(ValueError,"附件 02 已变化"):
            files.save(self.base/"checked.zip",tuple(paths),versions)
        self.assertEqual(list(self.base.iterdir()),[])

    def test_chooser_default_cancel_save(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        ui.pick=lambda client,fn,heading:fn(dict(id="x",title="合成",path="/合成"))
        client=self.client
        client.export=lambda _:dict(title="样例",markdown="[材料](assets/demo.txt)")
        client.export_selected=lambda doc:client.export(doc["id"])
        def asset(path):
            client.calls.append(path)
            return b"attachment"
        client.asset=asset
        note_export.present(ui,client)
        next(b for b in ui.buttons if b["text"]=="选择附件…").invoke()
        listing=next(w for row in ui.main.winfo_children() for w in row.winfo_children() if w.winfo_class()=="Listbox")
        self.assertFalse(listing.curselection())
        ui.buttons[0].invoke()
        listing.selection_set(0)
        dest=self.base/"chosen.zip"
        with patch("tkinter.messagebox.askokcancel",side_effect=[False,True]),patch.object(note_export.filedialog,"asksaveasfilename",return_value=str(dest)):
            ui.buttons[0].invoke()
            self.assertFalse(dest.exists())
            self.assertEqual(client.calls,[])
            ui.buttons[0].invoke()
        self.assertEqual(client.calls,["assets/demo.txt"])
        self.assertTrue(dest.exists())

    def test_reader_controls_stay_out_of_docx(self):
        import io,sharehtml
        from PIL import Image
        data=io.BytesIO()
        Image.new("RGB",(800,900),"teal").save(data,format="PNG")
        html,_=sharehtml.render("示例","## 插图说明\n\n![图](assets/demo.png)",lambda _:data.getvalue())
        self.assertIn("原尺寸",html)
        self.assertIn("跳到正文",html)
        for i,exe in enumerate((note_export.shutil.which("pandoc"),None)):
            with patch("note_export.shutil.which",return_value=exe):
                dest=self.base/f"reader-{i}.docx"
                note_export._word(html,dest)
                doc=Document(dest)
                self.assertEqual(len(doc.inline_shapes),1)
                text="".join(p.text for p in doc.paragraphs)
                self.assertNotIn("原尺寸",text)
                self.assertNotIn("跳到正文",text)
                self.assertNotIn("目录 ·",text)
                self.assertEqual(text.count("插图说明"),1)

    def _long_note(self):
        from PIL import Image
        import io
        from types import SimpleNamespace
        image=Image.new("RGB",(480,2401))
        for y in range(image.height):
            image.paste((y%256,y//256,110),(0,y,image.width,y+1))
        buf=io.BytesIO()
        image.save(buf,format="PNG")
        return SimpleNamespace(export=lambda _:dict(title="长图",markdown="![图](assets/test.png)\n\n结束标记"),
                               asset=lambda _:buf.getvalue())

    def test_long_picture_gaps(self):
        from PIL import Image, ImageDraw
        import io, sharehtml
        for i,(paper,ink) in enumerate((("white","black"),("#182335","white"),((0,0,0,0),"black"))):
            pic=Image.new("RGBA",(480,2400),paper)
            draw=ImageDraw.Draw(pic)
            for y in range(0,2400,40):
                draw.text((14,y-4),"Reading  12.5%  |  36.8%  |  Q1 - Q4",fill=ink)
            if i==1:
                for x in (6,105,300,472):
                    draw.line((x,0,x,2399),fill=ink)
                draw.line((6,1200,472,1200),fill=ink,width=2)
            buf=io.BytesIO()
            pic.save(buf,format="PNG")
            html,_=sharehtml.render("间隙","![图](assets/a.png)",lambda _:buf.getvalue())
            dest=self.base/f"gap-{i}.docx"
            note_export._word(html,dest)
            doc=Document(dest)
            self.assertEqual(len(doc.inline_shapes),4)
            offset=0
            for shape in doc.inline_shapes:
                rid=shape._inline.graphic.graphicData.pic.blipFill.blip.embed
                with Image.open(io.BytesIO(doc.part.related_parts[rid].blob)) as strip:
                    end=offset+strip.height
                    self.assertEqual(strip.convert("RGBA").tobytes(),pic.crop((0,offset,480,end)).tobytes())
                    if end<2400:
                        self.assertTrue(8<=end%40<=35,(i,end))
                    offset=end
            self.assertEqual(offset,2400)

    def test_long_picture_limits(self):
        from PIL import Image
        for h in (1392,1391,1393,7000):
            picture=Image.new("RGB",(480,h),"white")
            cuts=note_export._page_cuts(picture,696,(h+695)//696)
            self.assertEqual((cuts[0],cuts[-1]),(0,h))
            self.assertTrue(all(0<b-a<=696 for a,b in zip(cuts,cuts[1:])))

    def test_long_picture_rows(self):
        import io,sharehtml
        from PIL import Image
        client=self._long_note()
        html,_=sharehtml.render(**client.export("sample"),read_asset=client.asset)
        for i,exe in enumerate((note_export.shutil.which("pandoc"),None)):
            dest=self.base/f"long-{i}.docx"
            with patch("note_export.shutil.which",return_value=exe):
                note_export._word(html,dest)
            doc=Document(dest)
            self.assertEqual(len(doc.inline_shapes),4)
            rows=[]
            for shape in doc.inline_shapes:
                self.assertLessEqual(shape.height.inches,7.3)
                rid=shape._inline.graphic.graphicData.pic.blipFill.blip.embed
                with Image.open(io.BytesIO(doc.part.related_parts[rid].blob)) as strip:
                    self.assertEqual(strip.width,480)
                    rows.extend(strip.getpixel((0,y))[:2] for y in range(strip.height))
            self.assertEqual(rows,[(y%256,y//256) for y in range(2401)])

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "separate Word process")
    def test_long_picture_pdf(self):
        import pymupdf
        dest=self.base/"长图.pdf"
        note_export.export(self._long_note(),"sample",dest)
        with pymupdf.open(dest) as doc:
            self.assertIn("结束标记","".join(page.get_text() for page in doc).replace(" ",""))
            pages=[]
            for page in doc:
                for info in page.get_image_info():
                    rect=pymupdf.Rect(info["bbox"])
                    self.assertTrue(page.rect.contains(rect),rect)
                    self.assertGreater(rect.height,400)
                    pages.append(page.number)
            self.assertEqual(len(pages),4)
            self.assertEqual(len(set(pages)),4)
            self.assertEqual(pages[0],0)

    def _numbered_note(self):
        self.client.export=lambda _:dict(title="分段编号",markdown=
            "7. Seven\n8. Eight\n\n第二段\n\n0. Zero\n1. One")
        return self.client

    def test_numbered_exports(self):
        import sharehtml
        client=self._numbered_note()
        draft=sharehtml.prepare(**client.export("sample"))
        html,_=draft.output()
        self.assertIn('<ol start="7">',html)
        self.assertIn('<ol start="0">',html)
        dest=self.base/"portable.docx"
        with patch("note_export.shutil.which",return_value=None):
            note_export.export_reviewed(draft,dest)
        self.assertEqual([p.text.strip() for p in Document(dest).paragraphs if p.text.strip()],
                         ["分段编号","7. Seven","8. Eight","第二段","0. Zero","1. One"])

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "separate Word process")
    def test_numbered_pdf(self):
        import pymupdf
        dest=self.base/"numbered.pdf"
        note_export.export(self._numbered_note(),"sample",dest)
        with pymupdf.open(dest) as pdf:
            text="".join("".join(page.get_text().split()) for page in pdf)
            for step in ("7.Seven","8.Eight","0.Zero","1.One"):
                self.assertIn(step,text)

    def test_docx(self):
        dest=self.base/"文档.docx"
        note_export.export(self.client,"sample",dest)
        doc=Document(dest)
        self.assertEqual(len(doc.inline_shapes),2)
        self.assertEqual(doc.tables[0].cell(1,1).text,"12.5%")
        self.assertIn("示例手册",[p.text for p in doc.paragraphs])
        with zipfile.ZipFile(dest) as z:
            self.assertNotIn(b'TargetMode="External"',z.read("word/_rels/document.xml.rels"))

    @patch("note_export.shutil")
    def test_portable_word(self, _):
        _.which.return_value=None
        self.test_docx()
        self.client.export=lambda _:dict(title="离线",markdown="**加粗**与*斜体*\n\n1. 首项\n2. 次项\n\n末段")
        dest=self.base/"离线.docx"
        note_export.export(self.client,"sample",dest)
        doc=Document(dest)
        self.assertTrue(any(r.bold and r.text=="加粗" for p in doc.paragraphs for r in p.runs))
        self.assertEqual([p.text.strip() for p in doc.paragraphs][-3:],["1. 首项","2. 次项","末段"])

    def test_fail_closed(self):
        dest=self.base/"document.docx"
        with patch.object(note_export.subprocess,"run") as render:
            with self.assertRaises(ValueError):
                note_export._word('<article><img src="https://bad.invalid/"><footer>',dest)
            render.assert_not_called()
        dest.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            note_export.export(self.client,"sample",dest)
        self.assertEqual(dest.read_bytes(),b"existing")
        self.assertFalse(self.client.calls)

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_WORD"), "separate Word process")
    def test_pdf(self):
        dest=self.base/"文档.pdf"
        note_export.export(self.client,"sample",dest)
        import pymupdf
        with pymupdf.open(dest) as doc:
            self.assertIn("12.5%","".join(page.get_text() for page in doc))
            self.assertTrue(any(page.get_images() for page in doc))


if __name__=="__main__":
    unittest.main()
