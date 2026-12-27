"""Loopback SiYuan, temporary files and simulated UI consent."""
import io
import time
import unittest
from unittest.mock import patch,Mock
from zipfile import ZipFile
import notes_ui
import result_note as rn
import test_siyuan as server


class Results(unittest.TestCase):
    def setUp(self):
        server.Test.setUp(self)
        self.enterContext(patch.object(rn.sy.Client,"from_config",return_value=self.client))
        self.src=self.config.parent/"私人.pdf"
        self.src.write_bytes(b"%PDF-private")
        self.dest=self.config.parent/"result.md"
        self.dest.write_text("Heading\n<script>foo</script>\n((abc))",encoding="utf-8")
        self.item=rn.Result(self.dest,rn.snapshot(self.src),"译文")

    def test_opt_in(self):
        with self.assertRaises(rn.sy.Error):self.item.send(self.client)
        self.assertFalse(self.s.calls)
        self.assertEqual(self.item.send(self.client,agreed=True),server.DOC)
        self.assertNotIn(b"private",self.s.upload)
        self.assertNotIn("私人",self.s.content)
        self.assertNotIn("script",self.s.content)
        self.assertEqual(self.s.calls,["asset/upload","filetree/createDocWithMd"])
        with self.assertRaises(rn.sy.Error):self.item.send(self.client,agreed=True)
        self.assertEqual(len(self.s.calls),2)

    def test_both(self):
        client=Mock(notebook=server.BOOK)
        client.upload_attachment.side_effect=["assets/translated.txt","assets/original.pdf"]
        client.save.return_value={"id":server.DOC}
        self.item.send(client,agreed=True,include=True,body=rn.readable(self.item.output))
        self.assertEqual(client.upload_attachment.call_count,2)
        text=client.save.call_args.kwargs["text"]
        self.assertIn("原文件",text)
        self.assertNotIn("<script>",text)
        self.assertNotIn("((abc))",text)
        self.assertNotIn(str(self.dest.parent),text)

    def test_lost_reply(self):
        self.s.gateway_timeout=True
        with self.assertRaises(rn.sy.Error):self.item.send(self.client,agreed=True)
        self.assertIsNotNone(self.item.receipt)
        self.s.resolve_rows[0]["hpath"]=self.s.title
        with self.assertRaisesRegex(rn.sy.Error,"附件与提交内容不符"):
            self.item.verify(self.client)
        self.s.asset_bytes=self.dest.read_bytes()
        self.assertEqual(self.item.verify(self.client),server.DOC)
        with self.assertRaises(rn.sy.Error):self.item.send(self.client,agreed=True)
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_swapped_links_after_timeout(self):
        photos=self.illustrated_sample()
        self.item=rn.Result(self.dest,rn.snapshot(self.src),"译文")
        self.s.gateway_timeout=True
        with self.assertRaises(rn.sy.Error):
            self.item.send(self.client,agreed=True,include=True,body=self.body,pictures=photos)
        self.s.resolve_rows[0]["hpath"]=self.s.title
        self.assertIsNotNone(self.item.receipt)
        original=self.s.content
        output,source,first,second=self.item.assets
        def swap(a,b):
            return original.replace(a,"@temp@").replace(b,a).replace("@temp@",b)
        for changed,reason in [(swap(output,source),"附件"),(swap(first,second),"正文"),
                               (original.replace("原文件","译文"),"附件"),
                               (original.replace("译文  [","译文  !["),"附件")]:
            self.s.content=changed
            with self.assertRaisesRegex(rn.sy.Error,reason):
                self.item.verify(self.client)
            self.assertIsNotNone(self.item.receipt)
            self.assertFalse(self.item.doc_id)
        self.assertNotIn("file/getFile",self.s.calls)
        self.s.content="# "+self.s.title[1:]+"\n\n"+original
        self.assertEqual(self.item.verify(self.client),server.DOC)
        self.assertEqual(self.s.calls.count("file/getFile"),4)
        self.assertEqual(self.s.calls.count("asset/upload"),4)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_dropped_body_after_timeout(self):
        self.s.gateway_timeout=True
        with self.assertRaises(rn.sy.Error):
            self.item.send(self.client,agreed=True,body=rn.readable(self.item.output))
        self.s.resolve_rows[0]["hpath"]=self.s.title
        self.s.asset_bytes=self.dest.read_bytes()
        original=self.s.content
        for changed in (original.split("## 正文")[0],original.replace("Heading","Changed")):
            self.s.content=changed
            with self.assertRaisesRegex(rn.sy.Error,"正文"):
                self.item.verify(self.client)
            self.assertIsNotNone(self.item.receipt)
            self.assertFalse(self.item.doc_id)
        self.s.content=original.replace("\n","\r\n")+"\r\n"
        self.assertEqual(self.item.verify(self.client),server.DOC)
        self.assertIsNone(self.item.receipt)
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_no_partial_or_stale_write(self):
        self.src.write_bytes(b"not-a-pdf")
        with self.assertRaises(rn.sy.Error):self.item.send(self.client,agreed=True,include=True)
        self.assertFalse(self.s.calls)
        self.dest.write_bytes(b"new file")
        with self.assertRaises(rn.sy.Error):self.item.send(self.client,agreed=True)
        self.assertFalse(self.s.calls)

    def test_html_single_archive(self):
        html=self.dest.with_suffix(".html")
        html.write_bytes(b'<img src="private.pdf">')
        data,ext=rn.attachment(rn.snapshot(html))
        self.assertEqual(ext,"zip")
        with ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.namelist(),[html.name])
            self.assertEqual(z.read(html.name),html.read_bytes())

    def test_dialog(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        dlg=rn.present(ui,self.item)
        panel=dlg.winfo_children()[0]
        controls=[c for c in panel.winfo_children() if isinstance(c,rn.ttk.Checkbutton)]
        self.assertTrue(all(not c.instate(["selected"]) for c in controls))
        controls[1].invoke()
        send,verify,close=panel.winfo_children()[-1].winfo_children()
        with patch.object(rn.messagebox,"askyesno",side_effect=[False,True]) as consent:
            send.invoke()
            self.assertFalse(self.s.calls)
            self.assertIn(server.BOOK,consent.call_args.args[1])
            self.assertNotIn("dummy-key",consent.call_args.args[1])
            send.invoke()
        end=time.monotonic()+5
        while ui.busy and time.monotonic()<end:
            ui.root.update()
            time.sleep(.01)
        self.assertFalse(ui.busy)
        self.assertTrue(send.instate(["disabled"]))
        self.assertFalse(verify.instate(["disabled"]))
        self.assertIn("Heading",self.s.content)
        self.assertNotIn("私人",self.s.content)
        close.invoke()
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def illustrated_sample(self):
        from PIL import Image
        from urllib.parse import quote
        self.s.uploaded_files={}
        self.dest=self.config.parent/"中文 (2).md"
        folder=self.config.parent/"中文 (2)_assets"
        media=folder/"media"
        media.mkdir(parents=True)
        for path,color in ((media/"first.png","red"),(folder/"next.png","blue"),(folder/"unused.png","green")):
            Image.new("RGB",(55,32),color).save(path)
        prefix=quote(folder.name,safe="")
        self.body=(f'Before\n<img src="{prefix}/media/first.png" style="width:1in" />\n'
                   f'Middle\n![正文]({prefix}/next.png)\nAfter\n'
                   f'![重复]({prefix}/media/first.png)\n![外链](https://example.org/private.png)\n'
                   f'![越界]({prefix}/../private.png)\n![缺图]({prefix}/missing.jpg)\n')
        self.dest.write_text(self.body,encoding="utf8")
        self.item=rn.Result(self.dest,None,"转换结果")
        photos,missing=rn.candidates(self.item.output,self.body)
        self.assertEqual([p.path.name for p in photos],["first.png","next.png"])
        self.assertEqual(missing,3)
        return photos

    def test_roundtrip_offline(self):
        import sharehtml,base64,re
        from PIL import Image
        photos=self.illustrated_sample()
        self.item.send(self.client,agreed=True,body=self.body,pictures=photos)
        self.assertEqual(self.s.calls.count("asset/upload"),3)
        self.assertEqual(self.s.content.count("![配图]"),3)
        self.assertEqual(self.s.content.count("〔图片未导入〕"),3)
        self.assertNotIn("example.org",self.s.content)
        self.s.resolve_rows[0]["hpath"]=self.s.title
        for p in photos:p.path.unlink()
        self.assertEqual(self.item.verify(self.client),server.DOC)
        body=rn.sy.export_body(self.client._export(server.DOC))
        reads=self.s.calls.count("file/getFile")
        page,_=sharehtml.render("样本",body,self.client.asset)
        self.assertEqual(self.s.calls.count("file/getFile")-reads,2)
        raw=[]
        pictures={}
        for key,encoded,ref in re.findall(
                r'(?:<img alt="文中插图" src=|<image id="(picture-\d+)" [^>]*href=)"data:image/png;base64,([^"]+)"'
                r'|<use href="#(picture-\d+)"',page):
            if key:pictures[key]=encoded
            raw.append(pictures[ref] if ref else encoded)
        self.assertEqual(len(pictures),1)
        self.assertEqual(page.count("data:image/png;base64,"),2)
        self.assertEqual(len(raw),3)
        self.assertEqual(raw[0],raw[2])
        self.assertEqual([Image.open(io.BytesIO(base64.b64decode(x))).getpixel((1,1))[:3] for x in raw],
                         [(255,0,0),(0,0,255),(255,0,0)])
        self.assertNotIn("example.org",page)
        self.assertNotIn("_assets/",page)
        self.assertLess(page.index("Before"),page.index("data:image/"))
        self.assertLess(page.index("data:image/"),page.index("Middle"))

    def test_stale_picture_or_non_reference(self):
        photos=self.illustrated_sample()
        other=rn.snapshot(photos[1].path.with_name("unused.png"))
        with self.assertRaises(rn.sy.Error):
            self.item.send(self.client,agreed=True,body=self.body,pictures=[other])
        photos[1].path.write_bytes(b"changed")
        with self.assertRaises(rn.sy.Error):
            self.item.send(self.client,agreed=True,body=self.body,pictures=photos)
        self.assertFalse(self.s.calls)

    def test_picker_and_single_choice(self):
        photos=self.illustrated_sample()
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        dlg=rn.present(ui,self.item)
        panel=dlg.winfo_children()[0]
        picker_button=next(w for w in panel.winfo_children() if isinstance(w,rn.ttk.Button))
        picker_button.invoke()
        picker=next(w for w in dlg.winfo_children() if isinstance(w,rn.tk.Toplevel))
        controls=picker.winfo_children()[0].winfo_children()
        box=next(w for w in controls if isinstance(w,rn.tk.Listbox))
        self.assertEqual(box.curselection(),())
        box.selection_set(1)
        controls[-1].invoke()
        send,_,close=panel.winfo_children()[-1].winfo_children()
        with patch.object(rn.messagebox,"askyesno",side_effect=[False,True]) as ask:
            send.invoke()
            self.assertFalse(self.s.calls)
            self.assertIn("next.png",ask.call_args.args[1])
            self.assertNotIn("first.png",ask.call_args.args[1])
            with patch.object(rn.files,"_read",wraps=rn.files._read) as read:
                send.invoke()
                deadline=time.monotonic()+6
                while ui.busy and time.monotonic()<deadline:
                    ui.root.update()
                    time.sleep(.01)
                self.assertFalse(ui.busy)
                self.assertNotIn(photos[0],[call.args[0] for call in read.call_args_list])
        self.assertEqual(self.s.calls.count("asset/upload"),2)
        self.assertEqual(self.s.content.count("![配图]"),1)
        close.invoke()

    def test_docx_body(self):
        from docx import Document
        path=self.dest.with_suffix(".docx")
        doc=Document()
        doc.add_paragraph("Open the file.\n请打开文件。")
        doc.add_paragraph().add_run("PRIVATE").font.hidden=True
        doc.add_table(1,1).cell(0,0).text="12.5%"
        doc.save(path)
        body=rn.readable(rn.snapshot(path))
        self.assertIn("Open the file.\n请打开文件。",body)
        self.assertNotIn("PRIVATE",body)
        self.assertIn("12.5%",body)

    def test_translation_handoff(self):
        from docx import Document
        import translate_ui as t
        src=self.config.parent/"英文.docx"
        dst=self.config.parent/"双语.docx"
        doc=Document()
        doc.add_paragraph("Open the file.")
        doc.save(src)
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[src]
        ui.run=lambda task,done:done(task())
        t.present(ui)
        def walk(root):
            for w in root.winfo_children():
                yield w
                yield from walk(w)
        def button(text):
            return next(w for w in walk(ui.root) if isinstance(w,rn.ttk.Button) and w["text"]==text)
        lang=next(w for w in walk(ui.root) if isinstance(w,rn.ttk.Combobox) and "原文 + 中文" in w["values"])
        lang.current(2)
        with patch.object(t.local_translate,"missing_hint",return_value="测试环境缺少离线模型"), \
             patch.object(t.filedialog,"asksaveasfilename") as save, \
             patch.object(t.local_translate,"translate") as translate:
            button("选择保存位置并确认…").invoke()
            self.assertEqual(ui.msg.get(),"测试环境缺少离线模型")
            save.assert_not_called()
            translate.assert_not_called()
            self.assertFalse(dst.exists())
            self.assertFalse(self.s.calls)
        with patch.object(t.filedialog,"asksaveasfilename",return_value=str(dst)), \
             patch.object(t.local_translate,"missing_hint",return_value=""), \
             patch.object(t.local_translate,"model_id",return_value="fixture"), \
             patch.object(t.local_translate,"translate",side_effect=lambda blocks,*_: [dict(b,text="请打开文件。") for b in blocks]), \
             patch.object(t,"_exchange",return_value=None),patch.object(t.messagebox,"showwarning"):
            button("选择保存位置并确认…").invoke()
        self.assertTrue(dst.is_file(),ui.msg.get())
        self.assertFalse(self.s.calls)
        button("译文存到思源…").invoke()
        dlg=next(w for w in ui.root.winfo_children() if isinstance(w,rn.tk.Toplevel))
        controls=[w for w in walk(dlg) if isinstance(w,rn.ttk.Checkbutton)]
        self.assertFalse(controls[0].instate(["selected"]))
        controls[1].invoke()
        with patch.object(rn.messagebox,"askyesno",return_value=True):
            button("确认上传…").invoke()
        end=time.monotonic()+5
        while ui.busy and time.monotonic()<end:
            ui.root.update()
            time.sleep(.01)
        self.assertFalse(ui.busy)
        self.assertIn("请打开文件",self.s.content)
        self.assertIn("Open the file",self.s.content)
        self.assertNotIn("英文",self.s.content)
        self.assertEqual(self.s.calls,["asset/upload","filetree/createDocWithMd"])
        self.assertIn(dst.read_bytes(),self.s.upload)
        dlg.destroy()
