import json
import http.client
import os
from pathlib import Path
import re
import socket
import ssl
from http.server import BaseHTTPRequestHandler, HTTPServer
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
import siyuan as sy

def setUpModule():
    # The preceding Tk tests leave callback cycles. Release interpreter objects
    # on the main thread before the mock HTTP server starts allocating objects.
    import gc
    gc.collect()

BOOK = '20210101010101-1234567'
DOC = '20210101010101-abcdefg'


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = self.rfile.read(int(self.headers['Content-Length']))
        path = self.path[5:]
        s = self.server
        s.calls.append(path)
        assert self.headers['Authorization'] == 'Token dummy-key'
        if s.redirect:
            self.send_response(307)
            self.send_header('Location','/trap')
            self.end_headers()
            return
        if path == 'asset/upload':
            name = re.search(rb'filename="([^"]+)"',request)[1].decode()
            s.upload = request
            if getattr(s,"drop_upload",False):
                self.close_connection=True
                return
            target='assets/ok.png'
            if hasattr(s,'uploaded_files'):
                target='assets/'+name
                s.uploaded_files[target]=request.split(b'\r\n\r\n',2)[2].rsplit(b'\r\n--',1)[0]
            data = {'succMap': {name:target}}
        else:
            req = json.loads(request)
            if path == 'notebook/lsNotebooks':
                data = {'notebooks':getattr(s,"books",[{'id':BOOK,'name':'本机样本'}])}
            elif path == 'filetree/getIDsByHPath':
                data = [DOC] if s.exists else []
            elif path == 'filetree/createDocWithMd':
                s.exists = True
                s.title = req['path']
                s.content = req['markdown']
                if getattr(s,"index_created",False):
                    s.resolve_rows=[dict(id=DOC,content=s.title.rsplit("/",1)[-1],
                                         hpath=s.title,box=req['notebook'],type='d')]
                if getattr(s,"gateway_timeout",False):
                    self.send_response(504)
                    self.end_headers()
                    return
                if getattr(s,'drop_reply',False):
                    self.close_connection=True
                    return
                data = None if getattr(s,"missing_id",False) else DOC
            elif path == 'export/exportMdContent':
                data = {'hPath':s.title, 'content':s.content}
            elif path == 'block/appendBlock':
                s.content += '\n\n' + req['data']
                if getattr(s,'drop_reply',False):
                    self.close_connection=True
                    return
                if s.changed:
                    s.content += 'other'
                data = getattr(s,"append_reply",[{"doOperations":[
                    {"action":"appendInsert","parentID":req["parentID"],"id":"20260701090000-abc1234"}]}])
                if getattr(s,"short_reply",False):
                    raw=json.dumps({"code":0,"data":data}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length",str(len(raw)+20))
                    self.end_headers()
                    self.wfile.write(raw)
                    self.close_connection=True
                    return
            elif path == 'query/sql':
                if getattr(s,"drop_query",False):
                    self.close_connection=True
                    return
                if 'COUNT(*) AS remaining' in req['stmt']:
                    assert req["stmt"] == f"SELECT COUNT(*) AS remaining FROM blocks WHERE type='d' AND id='{DOC}'"
                    data = getattr(s,"count_reply",[{"remaining":int(s.exists)}])
                elif 'LIMIT 2' in req['stmt']:
                    data = [{'id':DOC}] * (2 if s.children else 1)
                elif 'LIMIT 1' in req['stmt']:
                    assert "WHERE type='d' AND id='" + DOC + "'" in req['stmt']
                    data = s.resolve_rows
                else:
                    assert 'DROP' not in req['stmt']
                    data = [{'id':DOC, 'content':'sample', 'hpath':'/sample', 'box':BOOK}]
                    if getattr(s,"index_created",False):
                        data=s.resolve_rows if s.exists else []
            elif path == 'filetree/removeDoc':
                assert req == {'notebook':BOOK, 'path':f'/{DOC}.sy'}
                s.exists = False
                if getattr(s,"drop_remove",False):
                    self.close_connection=True
                    return
                data = None
            elif path == 'file/getFile':
                if hasattr(s,'uploaded_files'):
                    asset=s.uploaded_files[req['path'].removeprefix('/data/')]
                else:
                    assert req['path']=='/data/assets/ok.png'
                    asset=getattr(s,'asset_bytes',b'PNG')
                self.send_response(200)
                if getattr(s,"short_read",None)==path:
                    self.send_header("Content-Length",str(len(asset)+10))
                    if getattr(s,"short_asset_once",False):
                        s.short_read=None
                self.end_headers()
                self.wfile.write(asset)
                return
            else:
                raise AssertionError(path)
        if path == getattr(s,"redirect_after",None):
            self.send_response(s.redirect_status)
            self.send_header("Location","/trap")
            self.end_headers()
            return
        response=json.dumps({'code':0,'data':data}).encode()
        if getattr(s,"ambiguous_json",None)==path:
            response=b'{"code":-1,'+response[1:]
        self.send_response(200)
        if getattr(s,"short_read",None)==path:
            self.send_header("Content-Length",str(len(response)+10))
        self.end_headers()
        self.wfile.write(response)


class Test(unittest.TestCase):
    def setUp(self):
        # Collect Tk reference cycles on the test thread before starting HTTP.
        import gc
        gc.collect()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name)/'test'
        p = patch.object(sy,'config_path',return_value=self.config)
        p.start()
        self.addCleanup(p.stop)
        s = self.s = HTTPServer(('127.0.0.1',0),API)
        s.calls = []
        s.resolve_rows = [{'id':DOC,'content':'sample','hpath':'/a/sample','box':BOOK,'type':'d'}]
        s.exists = s.changed = s.children = s.redirect = False
        Thread(target=s.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        self.client = sy.Client('http://127.0.0.1:%d'%s.server_port,'dummy-key',BOOK)

    def window(self,source,mode,payload,quick=False):
        import notes_ui,time,gc
        gc.collect()
        ui=notes_ui.Window()
        ui.root.withdraw()
        def cleanup():
            for job in ui.root.tk.call("after","info"):
                ui.root.after_cancel(job)
            ui.root.destroy()
        self.addCleanup(cleanup)
        self.client.quick=quick
        with patch.dict(os.environ,FLOWDECK_COLLECTION_SOURCE=source,FLOWDECK_SOURCE_VIEW=""), \
             patch.object(sy.Client,"from_config",return_value=self.client):
            ui.start(mode,payload)
        def wait():
            deadline=time.monotonic()+5
            while ui.busy and time.monotonic()<deadline:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(ui.busy)
        return ui,wait

    def favorite(self):
        sy.configure(self.client.u.geturl(),"dummy-key",BOOK,True)
        self.client.remember(self.client.resolve(DOC))
        self.client=sy.Client.from_config()
        self.assertTrue(self.client.quick)
        self.assertNotIn(b"/a/sample",self.config.read_bytes())
        self.assertNotIn("favorite",sy.execute({"action":"status"}))
        self.assertEqual(self.s.calls,["query/sql"]*2)

    def test_favorite_preview(self):
        self.favorite()
        self.s.content="existing"
        self.s.title="/a/sample"
        ui,wait=self.window("history","text",b"removed-private-tail")
        ui.collection_editor.replace("1.0","end-1c","once")
        ui.buttons[3].invoke()
        wait()
        self.assertEqual(self.s.calls[-1],"block/appendBlock")
        self.assertEqual(self.s.content.count("once"),1)
        self.assertNotIn("removed-private-tail",self.s.content)

    def test_favorite_image_moved_or_forgotten(self):
        from PIL import Image
        import io
        self.favorite()
        buf=io.BytesIO()
        Image.new("RGB",(2,2)).save(buf,"PNG")
        ui,wait=self.window("capture","image",buf.getvalue())
        self.s.resolve_rows[0]["hpath"]="/renamed"
        ui.buttons[3].invoke()
        wait()
        self.assertIn("改名",ui.msg.get())
        self.s.resolve_rows[0]["hpath"]="/a/sample"
        sy.Client.from_config().remember(None)
        ui.buttons[3].invoke()
        wait()
        self.assertIn("配置已更改",ui.msg.get())
        self.assertEqual(set(self.s.calls),{"query/sql"})

    def test_favorite_reset(self):
        self.favorite()
        other="20261217123456-zzz1111"
        with self.assertRaises(sy.Error):
            self.client.remember(dict(self.client.favorite,notebook=other))
        sy.execute({"action":"set_notebook","notebook":other})
        self.assertIsNone(sy.Client.from_config().favorite)

    def test_selection_requires_preview_even_with_quick_save(self):
        ui,wait=self.window("selection","text","选中内容".encode(),True)
        self.assertEqual(ui.collection_source,"选中文字")
        wait()
        self.assertFalse(self.s.calls)
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])
        self.assertIn("选中内容",self.s.content)

    def test_full_draft_after_picker_and_lost_reply(self):
        original="摘要"*120+"\r\n末尾不外发"
        ui,wait=self.window("history","text",original.encode())
        draft=ui.collection_editor
        self.assertEqual(draft.get("1.0","end-1c"),original.replace("\r\n","\n"))
        draft.replace("2.0","end-1c","更新内容")
        for name in ("追加到文档…","设置常用文档…"):
            next(b for b in ui.buttons if b.cget("text")==name).invoke()
            self.assertIsNone(ui.collection_editor)
            next(b for b in ui.buttons if b.cget("text")=="返回").invoke()
            self.assertEqual(ui.collection_editor.get("2.0","end-1c"),"更新内容")
        self.assertFalse(self.s.calls)
        self.s.drop_reply=True
        ui.buttons[0].invoke()
        self.assertEqual(str(ui.collection_editor.cget("state")),"disabled")
        wait()
        self.assertNotIn("末尾不外发",self.s.content)
        self.assertIn("更新内容",self.s.content)
        self.assertEqual(ui.buttons[0].cget("text"),"只读核对")
        with TemporaryDirectory() as folder:
            dest=Path(folder)/"收藏.txt"
            for index,choice in enumerate(("",str(dest.with_suffix(".exe")),str(dest),str(dest))):
                with patch("notes_ui.filedialog.asksaveasfilename",return_value=choice):
                    ui.buttons[1].invoke()
                    wait()
                if not choice:
                    self.assertFalse(list(Path(folder).iterdir()))
                elif choice.endswith(".exe"):
                    self.assertIn(".txt",ui.msg.get())
                    self.assertFalse(list(Path(folder).iterdir()))
                elif index==3:
                    self.assertIn("文件已存在",ui.msg.get())
                else:
                    self.assertEqual(dest.read_bytes(),("摘要"*120+"\n更新内容").encode())
                    dest.write_bytes(b"keep")
            self.assertEqual(dest.read_bytes(),b"keep")
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])
        ui.buttons[0].invoke()
        wait()
        self.assertIn("不一致",ui.msg.get())
        self.s.resolve_rows[0]["hpath"]=self.s.title
        ui.buttons[0].invoke()
        wait()
        self.assertEqual([b.cget("text") for b in ui.buttons],["关闭"],ui.msg.get())
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_draft_validation_and_cancel(self):
        ui,wait=self.window("selection","text",b"original")
        for value in ("   ","a"*1048577):
            ui.collection_editor.replace("1.0","end-1c",value)
            ui.buttons[0].invoke()
            self.assertFalse(ui.busy)
            self.assertTrue(ui.msg.get())
        ui.collection_editor.replace("1.0","end-1c","updated")
        with patch.object(ui.root,"destroy") as close,patch("notes_ui.messagebox.askyesnocancel",return_value=None) as ask:
            ui.buttons[2].invoke()
            close.assert_not_called()
            ask.return_value=False
            ui.buttons[2].invoke()
            close.assert_called_once()
        self.assertFalse(self.s.calls)

    def test_local_copy_while_picking_and_close(self):
        ui,wait=self.window("selection","text",b"original")
        ui.collection_editor.replace("1.0","end-1c","新正文\n跨行")
        next(b for b in ui.buttons if b["text"]=="追加到文档…").invoke()
        dest=self.config.parent/"草稿.txt"
        with patch.object(ui.root,"destroy") as close,patch("notes_ui.messagebox.askyesnocancel",return_value=True) as ask,\
                patch("notes_ui.filedialog.asksaveasfilename",return_value="") as choose:
            ui.close()
            close.assert_not_called()
            self.assertFalse(dest.exists())
            dest.write_bytes(b"keep")
            choose.return_value=str(dest)
            ui.close()
            wait()
            self.assertIn("已存在",ui.msg.get())
            self.assertEqual(dest.read_bytes(),b"keep")
            close.assert_not_called()
            new=dest.with_name("新稿.txt")
            choose.return_value=str(new)
            ui.close()
            wait()
            self.assertEqual(new.read_text("utf8"),"新正文\n跨行")
            close.assert_called_once()
            self.assertEqual(ask.call_count,3)
        self.assertEqual(self.s.calls,[])

    def test_local_copy_then_edit_and_confirm(self):
        ui,wait=self.window("history","text",b"original")
        ui.collection_editor.replace("1.0","end-1c","第一稿")
        dest=self.config.parent/"草稿.txt"
        with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
            next(b for b in ui.buttons if b["text"]=="另存副本").invoke()
            wait()
        self.assertEqual(dest.read_text("utf8"),"第一稿")
        self.assertEqual(self.s.calls,[])
        with patch.object(ui.root,"destroy") as close,patch("notes_ui.messagebox.askyesnocancel",return_value=None) as ask:
            ui.close()
            ask.assert_not_called()
            close.assert_called_once()
            ui.collection_editor.replace("1.0","end-1c","第二稿")
            ui.close()
            ask.assert_called_once()
            ui.buttons[0].invoke()
            wait()
            self.assertIn("第二稿",self.s.content)
            ui.close()
            ask.assert_called_once()
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])

    def test_collection_input_rejects_oversize_and_corruption_before_connecting(self):
        import io
        import notes_ui as notes
        ui=notes.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.withdraw()
        cases=(("text",b"x"*(1024**2+7),"1 MiB"),
               ("quick_text",b"\xff","无法读取"),
               ("text",b"ABC\0DEF","空字符"),
               ("image",b"x"*(16*1024**2+7),"16 MiB"),
               ("quick_image",b"\x89PNG\r\n\x1a\ncorrupt","无法读取"))
        with patch.object(sy.Client,"from_config") as load_config:
            for mode, payload, expected in cases:
                with self.subTest(mode=mode, expected=expected):
                    source=io.BytesIO(payload)
                    data=notes.read_input(mode,"",source)
                    self.assertEqual(source.tell(),min(len(payload),notes.COLLECTION_LIMITS[mode]+1))
                    ui.start(mode,data)
                    captions=[w.cget("text") for w in ui.main.winfo_children() if "text" in w.keys()]
                    self.assertTrue(any(expected in label for label in captions),captions)
            load_config.assert_not_called()
        text=b"x"*(1024**2)
        self.assertEqual(notes.read_input("quick_text","",io.BytesIO(text)),text)
        self.assertIsNone(notes.collection_input_error("quick_text",text))

    def test_local_copy_without_connection(self):
        import io
        from PIL import Image
        stream=io.BytesIO()
        Image.new("RGB",(21,14),"teal").save(stream,"PNG")
        ui,wait=self.window("selection","text",b"original")
        for kind,payload,suffix in (("quick_text",b"one\r\ntwo",".txt"),("quick_image",stream.getvalue(),".png")):
            ui.start(kind,payload)
            dest=self.config.parent/("offline"+suffix)
            with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
                next(b for b in ui.buttons if b["text"]=="另存副本").invoke()
                wait()
            self.assertEqual(dest.read_bytes(),payload)
            if suffix==".png":
                with Image.open(dest) as restored:self.assertEqual(restored.size,(21,14))
        self.assertFalse(self.config.exists())
        self.assertFalse(self.s.calls)

    def test_close_after_receipt_loss_never_resends(self):
        ui,wait=self.window("history","text",b"original")
        self.s.drop_reply=True
        ui.collection_editor.replace("1.0","end-1c","重要修改")
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(ui.buttons[0]["text"],"只读核对")
        dest=self.config.parent/"待核对.txt"
        with patch.object(ui.root,"destroy") as close,patch("notes_ui.messagebox.askyesnocancel",return_value=True),\
                patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
            ui.close()
            wait()
            close.assert_called_once()
        self.assertEqual(dest.read_text("utf8"),"重要修改")
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])

    def test_history_preview_double_click(self):
        ui,wait=self.window("history","quick_text","历史样本".encode())
        self.assertEqual(ui.collection_source,"剪贴历史")
        self.assertFalse(self.s.calls)
        button=ui.buttons[0]
        button.invoke()
        button.invoke()
        wait()
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])
        self.assertIn("历史样本",self.s.content)

    def test_old_preview_cannot_send_after_switch(self):
        sy.configure(self.client.u.geturl(),"dummy-key",BOOK)
        self.client=sy.Client.from_config()
        ui,wait=self.window("history","text",b"sample")
        sy.execute({"action":"set_notebook","notebook":"20261217123456-zzz1111"})
        ui.buttons[0].invoke()
        wait()
        self.assertIn("配置已更改",ui.msg.get())
        self.assertEqual(self.s.calls,[])

    def test_direct_consent_revoked_or_connection_removed(self):
        url=self.client.u.geturl()
        sy.configure(url,"dummy-key",BOOK,True)
        self.client=sy.Client.from_config()
        sy.configure(url,"dummy-key",BOOK,False)
        ui,wait=self.window("clipboard","quick_text",b"sample",True)
        wait()
        self.assertIn("配置已更改",ui.msg.get())
        self.assertEqual([b.cget("text") for b in ui.buttons],["另存副本","关闭"])
        with TemporaryDirectory() as folder:
            dest=Path(folder)/"backup.txt"
            with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
                ui.buttons[0].invoke()
                wait()
            self.assertEqual(dest.read_bytes(),b"sample")
            self.assertFalse(self.s.calls)
        sy.execute({"action":"forget"})
        with self.assertRaises(sy.StaleConnection):
            self.client.save(text="sample",parent_id=DOC)
        with self.assertRaises(sy.StaleConnection):
            self.client.check_collection(sy.Unconfirmed("test",parent=DOC),b"sample")
        self.assertEqual(self.s.calls,[])

    def test_bound_reads_stop_if_settings_unavailable(self):
        sy.configure(self.client.u.geturl(),"dummy-key",BOOK)
        c=sy.Client.from_config()
        with patch.object(sy,"load_config",side_effect=PermissionError("private-marker")):
            with self.assertRaisesRegex(sy.StaleConnection,"无法核对") as caught:
                c.notebooks()
            self.assertNotIn("private-marker",str(caught.exception))
        sy.execute({"action":"forget"})
        with self.assertRaises(sy.StaleConnection):c.resolve(DOC)
        self.assertEqual(self.s.calls,[])

    def test_switch_during_image_upload_stops_body(self):
        import io
        from PIL import Image
        buf=io.BytesIO()
        Image.new("RGB",(3,2),"red").save(buf,"PNG")
        url=self.client.u.geturl()
        sy.configure(url,"dummy-key",BOOK,True)
        c=sy.Client.from_config()
        upload=c._upload_bytes
        def change(data):
            asset=upload(data)
            sy.configure(url,"new-dummy-key",BOOK,True)
            return asset
        with patch.object(c,"_upload_bytes",side_effect=change):
            with self.assertRaisesRegex(sy.StaleConnection,"已上传到原工作空间"):
                c.save_image_bytes(buf.getvalue())
        self.assertEqual(self.s.calls,["asset/upload"])
        with self.assertRaises(sy.StaleConnection):
            c.save_image_bytes(buf.getvalue(),parent_id=DOC)
        self.assertEqual(self.s.calls,["asset/upload"])

    def test_append_invalid_receipts_are_read_only(self):
        self.s.title="/a/sample"
        op={"action":"appendInsert","parentID":DOC,"id":"20260701090000-abc1234"}
        for reply in (None,[],{},[{}],[{"doOperations":[]}],
                      [{"doOperations":[dict(op,parentID=BOOK)]}],
                      [{"doOperations":[dict(op,id="bad")]}],
                      [{"doOperations":[dict(op,action="delete")]}]):
            with self.subTest(reply=reply):
                self.s.calls.clear()
                self.s.content="existing"
                self.s.append_reply=reply
                with self.assertRaises(sy.Unconfirmed) as caught:
                    self.client.save("one",parent_id=DOC)
                self.assertEqual(caught.exception.parent,DOC)
                self.assertEqual(self.client.check_collection(caught.exception,b"one")["id"],DOC)
                self.assertEqual(self.s.calls,["block/appendBlock","query/sql","export/exportMdContent","query/sql"])
                self.assertEqual(self.s.content,"existing\n\none")

    def test_append_mixed_operations_never_replay(self):
        self.s.title="/a/sample"
        first={"action":"appendInsert","parentID":DOC,"id":"20260701090000-abc1234"}
        second=dict(first,action="insert",id="20260701090000-abc1235")
        for tail in (None,{},first,dict(second,parentID=BOOK),dict(second,id=DOC),
                     dict(second,id="bad"),dict(second,action="delete")):
            with self.subTest(tail=tail):
                self.s.calls.clear()
                self.s.content="existing"
                self.s.append_reply=[{"doOperations":[first,tail]}]
                with self.assertRaises(sy.Unconfirmed) as caught:
                    self.client.save("one\ntwo",parent_id=DOC)
                self.assertEqual(caught.exception.parent,DOC)
                self.assertEqual(self.client.check_collection(caught.exception,b"one\ntwo")["id"],DOC)
                self.assertEqual(self.s.calls,["block/appendBlock","query/sql","export/exportMdContent","query/sql"])
                self.assertEqual(self.s.content,"existing\n\none\n\ntwo")
        self.s.calls.clear()
        self.s.append_reply=[{"doOperations":[first,second]}]
        self.assertEqual(self.client.save("one\ntwo",parent_id=DOC),{"id":DOC})
        self.assertEqual(self.s.calls,["block/appendBlock"])

    def test_incomplete_read_after_lost_write(self):
        self.s.drop_reply=True
        with self.assertRaises(sy.Unconfirmed) as caught:
            self.client.save("only once")
        self.s.resolve_rows[0]["hpath"]=self.s.title
        for route in ("filetree/getIDsByHPath","query/sql","export/exportMdContent"):
            self.s.short_read=route
            with self.assertRaisesRegex(sy.Error,"不完整"):
                self.client.check_collection(caught.exception,b"only once")
        self.s.short_read=None
        self.assertEqual(self.client.check_collection(caught.exception,b"only once")["id"],DOC)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)
        self.assertEqual(self.s.content,sy.plain("only once"))

    def test_short_asset_cannot_confirm_image(self):
        self.s.short_read="file/getFile"
        with self.assertRaisesRegex(sy.Error,"不完整"):
            self.client.asset("assets/ok.png")
        self.assertEqual(self.s.calls,["file/getFile"])

    def test_conflicting_receipt_codes(self):
        self.s.ambiguous_json="filetree/createDocWithMd"
        with self.assertRaises(sy.Unconfirmed) as caught:
            self.client.save("only once")
        self.s.resolve_rows[0]["hpath"]=self.s.title
        self.s.ambiguous_json="export/exportMdContent"
        with self.assertRaises(sy.Error):
            self.client.check_collection(caught.exception,b"only once")
        self.s.ambiguous_json=None
        self.assertEqual(self.client.check_collection(caught.exception,b"only once")["id"],DOC)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_short_but_parseable_receipt(self):
        self.s.content="existing"
        self.s.short_reply=True
        with self.assertRaises(sy.Unconfirmed):
            self.client.save("one",parent_id=DOC)
        self.assertEqual(self.s.calls,["block/appendBlock"])

    def test_share_location_drift(self):
        import note_export
        choice=self.client.resolve(DOC)
        self.s.title="/a/sample"
        self.s.content="![figure](assets/ok.png)"
        self.s.resolve_rows[0]["hpath"]="/moved"
        with self.assertRaisesRegex(sy.Error,"已移动"):
            self.client.export_selected(choice)
        self.assertNotIn("export/exportMdContent",self.s.calls)
        self.s.resolve_rows[0]["hpath"]=choice["path"]
        self.s.title="/moved"
        with self.assertRaisesRegex(sy.Error,"路径已变化"):
            self.client.export_selected(choice)
        self.s.title=choice["path"]
        fetch=self.client._export
        def move(key):
            data=fetch(key)
            self.s.resolve_rows[0]["box"]="20260101000000-other01"
            return data
        with TemporaryDirectory() as folder,patch.object(self.client,"_export",side_effect=move):
            dest=Path(folder)/"sample.zip"
            with self.assertRaisesRegex(sy.Error,"已移动"):
                note_export.export(self.client,DOC,dest,location=choice)
            self.assertFalse(dest.exists())
            self.assertNotIn("file/getFile",self.s.calls)
        self.s.resolve_rows[0]["box"]=BOOK
        self.assertIn("assets/ok.png",self.client.export_selected(choice)["markdown"])

    def test_selected_location_changes_before_submit(self):
        choice=self.client.resolve(DOC)
        self.s.resolve_rows[0]["box"]="20260101000000-other01"
        with self.assertRaisesRegex(sy.Error,"已移动"):
            self.client.save("once",parent_id=DOC,selected=choice)
        with self.assertRaisesRegex(sy.Error,"已移动"):
            self.client.save_image_bytes(b"unused",parent_id=DOC,selected=choice)
        self.assertEqual(set(self.s.calls),{"query/sql"})

    def test_selected_location_changes_after_upload(self):
        import io
        from PIL import Image
        buf=io.BytesIO()
        Image.new("RGB",(2,3),"blue").save(buf,"PNG")
        choice=self.client.resolve(DOC)
        upload=self.client._upload_bytes
        def move(data):
            path=upload(data)
            self.s.resolve_rows[0]["hpath"]="/new/sample"
            return path
        with patch.object(self.client,"_upload_bytes",side_effect=move):
            with self.assertRaisesRegex(sy.Unconfirmed,"已上传，未追加正文") as caught:
                self.client.save_image_bytes(buf.getvalue(),parent_id=DOC,selected=choice)
        self.assertFalse(caught.exception.parent)
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertNotIn("block/appendBlock",self.s.calls)

    def test_resume_uploaded_image_window(self):
        from PIL import Image
        import io
        self.favorite()
        self.s.content="existing"
        self.s.title="/a/sample"
        self.s.uploaded_files={}
        buf=io.BytesIO()
        Image.new("RGB",(7,9),"green").save(buf,"PNG")
        payload=buf.getvalue()
        ui,wait=self.window("capture","image",payload)
        upload=self.client._upload_bytes
        def interrupt(data):
            path=upload(data)
            self.s.short_read="query/sql"
            return path
        with patch.object(self.client,"_upload_bytes",side_effect=interrupt):
            ui.buttons[3].invoke()
            wait()
        self.assertEqual([b["text"] for b in ui.buttons],["核对并继续追加","另存副本","关闭"])
        asset,=self.s.uploaded_files
        before=list(self.s.calls)
        with patch("notes_ui.messagebox.askokcancel",return_value=False) as confirm:
            ui.buttons[0].invoke()
            self.assertEqual(confirm.call_args.kwargs["default"],"cancel")
            self.assertEqual(before,self.s.calls)
            confirm.return_value=True
            self.s.short_read=None
            self.s.resolve_rows[0]["hpath"]="/moved"
            ui.buttons[0].invoke()
            wait()
            self.assertIn("已移动",ui.msg.get())
            self.assertNotIn("file/getFile",self.s.calls)
            self.s.resolve_rows[0]["hpath"]=self.s.title
            self.s.uploaded_files[asset]=b"wrong"
            ui.buttons[0].invoke()
            wait()
            self.assertIn("内容不同",ui.msg.get())
            self.assertNotIn("block/appendBlock",self.s.calls)
            self.s.uploaded_files[asset]=payload
            self.s.drop_reply=True
            ui.buttons[0].invoke()
            wait()
        self.assertEqual([b["text"] for b in ui.buttons],["只读核对","另存副本","关闭"])
        self.assertEqual(self.s.content,"existing\n\n![FlowDeck]("+asset+")")
        ui.buttons[0].invoke()
        wait()
        self.assertEqual([b["text"] for b in ui.buttons],["另存副本","关闭"])
        self.assertTrue(any("文末有一处" in str(c.cget("text")) for c in ui.main.winfo_children() if "text" in c.keys()))
        calls=list(self.s.calls)
        with TemporaryDirectory() as folder:
            copy=Path(folder)/"original.png"
            with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(copy)):
                ui.buttons[0].invoke()
                wait()
            self.assertEqual(copy.read_bytes(),payload)
        self.assertEqual(self.s.calls,calls)
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)

    def test_resume_image_guard(self):
        self.s.content="existing"
        self.s.title="/a/sample"
        destination=self.client.resolve(DOC)
        receipt=sy.PendingImage("fixture","assets/ok.png",destination)
        fetch=self.client.asset
        def move(path):
            data=fetch(path)
            self.s.resolve_rows[0]["box"]="20260101000000-other01"
            return data
        with patch.object(self.client,"asset",side_effect=move):
            with self.assertRaisesRegex(sy.Error,"已移动"):
                self.client.resume_image(receipt,b"PNG")
        self.assertNotIn("block/appendBlock",self.s.calls)
        self.s.resolve_rows[0]["box"]=BOOK
        self.assertEqual(self.client.resume_image(receipt,b"PNG"),{"id":DOC})
        for invalid in (receipt,sy.Unconfirmed("fixture",parent=DOC,asset="assets/ok.png")):
            with self.assertRaises(sy.Error):
                self.client.resume_image(invalid,b"PNG")
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertNotIn("asset/upload",self.s.calls)

    def test_concurrent_resume_only_once(self):
        from threading import Barrier
        from concurrent.futures import ThreadPoolExecutor
        self.s.content="existing"
        self.s.title="/a/sample"
        ticket=sy.PendingImage("fixture","assets/ok.png",self.client.resolve(DOC))
        barrier=Barrier(2,timeout=5)
        fetch=self.client.asset
        def simultaneous(path):
            data=fetch(path)
            barrier.wait()
            return data
        def run():
            try:return self.client.resume_image(ticket,b"PNG")["id"]
            except sy.Error as exc:return str(exc)
        with patch.object(self.client,"asset",side_effect=simultaneous),ThreadPoolExecutor(2) as workers:
            futures=[workers.submit(run) for _ in range(2)]
            results=[f.result(timeout=10) for f in futures]
        self.assertCountEqual(results,[DOC,"已提交过追加请求，请先核对。"])
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertEqual(self.s.content.count("assets/ok.png"),1)

    def test_readback_moves_after_body_or_image(self):
        self.s.title="/a/sample"
        destination=self.client.resolve(DOC)
        for image,method in [(False,"_export"),(True,"asset")]:
            self.s.resolve_rows[0]["box"]=BOOK
            self.s.content="![FlowDeck](assets/ok.png)" if image else "once"
            fetch=getattr(self.client,method)
            def move(key):
                data=fetch(key)
                self.s.resolve_rows[0]["box"]="20260101000000-other01"
                return data
            with patch.object(self.client,method,side_effect=move):
                with self.assertRaisesRegex(sy.Error,"已移动"):
                    self.client.check_collection(sy.Unconfirmed("test",parent=DOC,asset="assets/ok.png"),
                                                 b"PNG" if image else b"once",image,selected=destination)
        self.assertEqual(set(self.s.calls),{"query/sql","export/exportMdContent","file/getFile"})

    def test_append_readback_position(self):
        self.s.title="/a/sample"
        for body,position in [("start\n\nonce","tail"),("once\n\nend","earlier"),
                              ("once\n\nonce","multiple"),("once more\n\nonce","tail")]:
            with self.subTest(position=position,body=body):
                self.s.content=body
                self.s.calls.clear()
                doc=self.client.check_collection(sy.Unconfirmed("test",parent=DOC),b"once")
                self.assertEqual(doc["append_match"],position)
                self.assertEqual(self.s.calls,["query/sql","export/exportMdContent","query/sql"])

    def test_append_ambiguous_never_replays(self):
        import tkinter as tk
        self.s.content="existing"
        self.s.title="/sample"
        self.s.drop_reply=True
        ui,wait=self.window("history","text",b"before editing")
        ui.collection_editor.replace("1.0","end-1c","once")
        ui.buttons[1].invoke()
        ui.buttons[0].invoke()
        wait()
        box=next(w for w in ui.main.winfo_children() if isinstance(w,tk.Listbox))
        box.selection_set(0)
        with patch("notes_ui.messagebox.askokcancel",return_value=True):
            ui.buttons[1].invoke()
            wait()
            # Search returned /sample, but its ID now points to /a/sample.
            self.assertIn("已移动",ui.msg.get())
            self.assertNotIn("block/appendBlock",self.s.calls)
            self.s.resolve_rows[0]["hpath"]="/sample"
            ui.buttons[0].invoke()
            wait()
            box.selection_set(0)
            ui.buttons[1].invoke()
        wait()
        self.assertEqual(self.s.content.count("once"),1)
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertEqual([b.cget("text") for b in ui.buttons],["只读核对","另存副本","关闭"])
        initial=list(self.s.calls)
        self.s.resolve_rows[0]["hpath"]="/moved/sample"
        ui.buttons[0].invoke()
        wait()
        self.assertIn("已移动",ui.msg.get())
        self.assertEqual(self.s.calls[len(initial):],["query/sql"])
        self.s.resolve_rows[0]["hpath"]="/sample"
        self.s.short_read="export/exportMdContent"
        ui.buttons[0].invoke()
        wait()
        self.assertIn("不完整",ui.msg.get())
        self.assertEqual([b.cget("text") for b in ui.buttons],["只读核对","另存副本","关闭"])
        self.s.short_read=None
        self.s.content="existing\n\nonce again"
        ui.buttons[0].invoke()
        wait()
        self.assertIn("尚未匹配",ui.msg.get())
        self.s.content="existing\n\nonce\n\nother"
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.calls,initial+["query/sql"]+["query/sql","export/exportMdContent"]*3+["query/sql"])
        self.assertEqual([b.cget("text") for b in ui.buttons],["另存副本","关闭"])
        self.assertTrue(any("可能是之前" in str(c.cget("text")) for c in ui.main.winfo_children() if "text" in c.keys()))
        self.assertTrue(any("较早位置" in str(c.cget("text")) for c in ui.main.winfo_children() if "text" in c.keys()))
        with patch("notes_ui.messagebox.askyesnocancel",return_value=None) as prompt:
            ui.close()
            prompt.assert_called_once()
        calls=list(self.s.calls)
        with TemporaryDirectory() as folder:
            copy=Path(folder)/"edited.txt"
            with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(copy)):
                ui.buttons[0].invoke()
                wait()
            self.assertEqual(copy.read_bytes(),b"once")
        self.assertEqual(self.s.calls,calls)
        self.assertEqual(ui.draft_value(),ui.collection_baseline)

    def test_collection_to_offline_page(self):
        from tkinter import ttk
        import io,base64
        from PIL import Image
        out=io.BytesIO()
        Image.new("RGB",(13,7),"blue").save(out,"PNG")
        for mode in ("text","image","lost","delayed-image"):
            with self.subTest(mode=mode),TemporaryDirectory() as folder:
                image=mode in ("image","delayed-image")
                self.s.calls.clear()
                self.s.drop_reply=mode in ("lost","delayed-image")
                ui,wait=self.window("history","image" if image else "text",
                    out.getvalue() if image else b"private-tail")
                def click(name):
                    next(b for b in ui.buttons if b.cget("text")==name).invoke()
                    wait()
                if not image:
                    ui.collection_editor.replace("1.0","end-1c","编辑结果\n![x](assets/secret.png)")
                click("新建并导出…")
                if mode=="delayed-image":
                    rows=self.s.resolve_rows
                    self.s.resolve_rows=[]
                    click("只读核对")
                    self.assertIn("找不到文档",ui.msg.get())
                    self.assertNotIn("file/getFile",self.s.calls)
                    self.s.resolve_rows=rows
                    self.s.asset_bytes=out.getvalue()
                if self.s.drop_reply:
                    self.s.resolve_rows[0]["hpath"]=self.s.title
                    click("只读核对")
                self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)
                self.assertEqual(self.s.calls.count("asset/upload"),int(image))
                self.assertEqual(self.s.calls.count("file/getFile"),int(mode=="delayed-image"))
                calls=list(self.s.calls)
                self.s.content="unrelated-remote-edit"
                title=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry))
                title.delete(0,"end")
                click("检查网页")
                self.assertIn("单行标题",ui.msg.get())
                title.insert(0,"周报 <script>test</script>")
                click("检查网页")
                dest=Path(folder)/"分享.html"
                with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
                    click("另存 HTML")
                html=dest.read_text("utf8")
                self.assertIn("周报",html)
                for forbidden in ("<script>","private-tail","unrelated-remote-edit",DOC,BOOK):
                    self.assertNotIn(forbidden,html)
                if image:
                    blob=re.search('src="data:image/png;base64,([^"]+)',html)
                    self.assertIsNotNone(blob)
                    with Image.open(io.BytesIO(base64.b64decode(blob[1]))) as reopened:
                        self.assertEqual(reopened.size,(13,7))
                        self.assertEqual(reopened.convert("RGB").getpixel((2,3)),(0,0,255))
                else:
                    self.assertIn("编辑结果",html)
                    self.assertNotIn("<img ",html)
                self.assertEqual(self.s.calls,calls)

    def test_pin_preview_and_scroll(self):
        from PIL import Image
        import io,notes_ui
        img=Image.new("RGB",(400,3200),"red")
        img.paste("blue",(0,2300,400,3200))
        out=io.BytesIO()
        img.save(out,"PNG")
        data=out.getvalue()
        ui,wait=self.window("pin","quick_image",data,True)
        wait()
        self.assertEqual(ui.collection_source,"贴图")
        self.assertFalse(self.s.calls)
        canvas=notes_ui.inspect_image(ui.root,data)
        top=canvas.winfo_toplevel()
        top.geometry("320x480-30000-30000")
        top.transient("")
        top.deiconify()
        ui.root.update()
        def color():return canvas.tk.call(str(canvas.photo),"get",3,3)
        self.assertEqual(color(),(255,0,0))
        canvas.yview_moveto(1)
        ui.root.update()
        self.assertEqual(color(),(0,0,255))
        top.destroy()
        self.assertFalse(self.s.calls)
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.calls,["asset/upload","filetree/createDocWithMd"])
        self.assertIn(data,self.s.upload)

    def test_capture_quick_image(self):
        from PIL import Image
        import io
        out=io.BytesIO()
        Image.new("RGB",(5,3),"blue").save(out,format="PNG")
        data=out.getvalue()
        ui,wait=self.window("capture","quick_image",data,True)
        wait()
        self.assertEqual(ui.collection_source,"截图选区")
        self.assertEqual(self.s.calls,["asset/upload","filetree/createDocWithMd"])
        self.assertIn(data,self.s.upload)
        self.assertIn("assets/ok.png",self.s.content)

    def test_retry_before_send_only(self):
        with patch.object(http.client.HTTPConnection,"connect",side_effect=ConnectionRefusedError):
            ui,wait=self.window("clipboard","quick_text",b"original",True)
            wait()
            self.assertFalse(self.s.calls)
            self.assertEqual(ui.buttons[0].cget("text"),"重试本次收藏")
            ui.buttons[0].invoke()
            wait()
            self.assertFalse(self.s.calls)
        self.s.drop_reply=True
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])
        self.assertEqual(self.s.content,"original")
        self.assertEqual(ui.buttons[0].cget("text"),"只读核对")
        self.assertNotIn("重试本次收藏",[b.cget("text") for b in ui.buttons])

    def test_retry_after_consent_change(self):
        url=self.client.u.geturl()
        sy.configure(url,"dummy-key",BOOK,True)
        self.client=sy.Client.from_config()
        with patch.object(http.client.HTTPConnection,"connect",side_effect=TimeoutError):
            ui,wait=self.window("clipboard","quick_text",b"sample",True)
            wait()
        sy.configure(url,"dummy-key",BOOK,False)
        ui.buttons[0].invoke()
        wait()
        self.assertFalse(self.s.calls)
        self.assertIn("配置已更改",ui.msg.get())

    def test_retry_image_only_before_upload(self):
        from PIL import Image
        import io
        buf=io.BytesIO()
        Image.new("RGB",(6,4),"green").save(buf,"PNG")
        with patch.object(http.client.HTTPConnection,"connect",side_effect=TimeoutError):
            ui,wait=self.window("capture","quick_image",buf.getvalue(),True)
            wait()
            self.assertEqual(ui.buttons[0].cget("text"),"重试本次收藏")
        connect=http.client.HTTPConnection.connect
        def fail_after_upload(conn):
            if "asset/upload" in self.s.calls:raise TimeoutError
            connect(conn)
        with patch.object(http.client.HTTPConnection,"connect",fail_after_upload):
            ui.buttons[0].invoke()
            wait()
        self.assertEqual(self.s.calls,["asset/upload"])
        self.assertIn(buf.getvalue(),self.s.upload)
        self.assertEqual([b.cget("text") for b in ui.buttons],["核对并新建笔记","另存副本","关闭"])
        with patch("notes_ui.messagebox.askokcancel",return_value=False):
            ui.buttons[0].invoke()
        self.assertEqual(self.s.calls,["asset/upload"])
        with patch("notes_ui.messagebox.askokcancel",return_value=True):
            self.s.asset_bytes=b"other"
            ui.buttons[0].invoke()
            wait()
            self.assertIn("内容不同",ui.msg.get())
            self.assertNotIn("filetree/createDocWithMd",self.s.calls)
            self.s.asset_bytes=buf.getvalue()
            self.s.drop_reply=True
            ui.buttons[0].invoke()
            wait()
        self.assertEqual(ui.buttons[0].cget("text"),"只读核对")
        self.s.resolve_rows[0]["hpath"]=self.s.title
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(ui.buttons[0].cget("text"),"关闭")
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_lost_reply_checks_path_and_body(self):
        self.s.drop_reply=True
        ui,wait=self.window("clipboard","quick_text",b"synthetic",True)
        wait()
        self.assertEqual(ui.buttons[0].cget("text"),"只读核对")
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"])
        ui.buttons[0].invoke()
        wait()
        self.assertIn("不一致",ui.msg.get())
        self.s.resolve_rows[0]["hpath"]=self.s.title
        self.s.content="different"
        ui.buttons[0].invoke()
        wait()
        self.assertIn("尚未匹配",ui.msg.get())
        self.s.content="# "+self.s.title[1:]+"\r\n\r\nsynthetic\r\n"
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(ui.buttons[0].cget("text"),"关闭")
        self.assertEqual(self.s.calls,["filetree/createDocWithMd","filetree/getIDsByHPath","query/sql"]+
            ["filetree/getIDsByHPath","query/sql","export/exportMdContent"]*2+["query/sql"])

    def test_unconfirmed_image_reads_only_same_asset(self):
        from PIL import Image
        import io
        buf=io.BytesIO()
        Image.new("RGB",(4,5),"yellow").save(buf,"PNG")
        self.s.drop_reply=True
        ui,wait=self.window("capture","quick_image",buf.getvalue(),True)
        wait()
        self.s.resolve_rows[0]["hpath"]=self.s.title
        self.s.content="![FlowDeck](assets/other.png)"
        ui.buttons[0].invoke()
        wait()
        self.assertNotIn("file/getFile",self.s.calls)
        self.s.content="![FlowDeck](assets/ok.png)"
        ui.buttons[0].invoke()
        wait()
        self.assertIn("附件内容不同",ui.msg.get())
        self.s.asset_bytes=buf.getvalue()
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.calls.count("file/getFile"),2)
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)
        self.assertEqual(ui.buttons[0].cget("text"),"关闭")

    def test_upload_interruption_before_note(self):
        self.s.drop_upload=True
        from PIL import Image
        import io
        out=io.BytesIO()
        Image.new("RGB",(5,3),"blue").save(out,format="PNG")
        ui,wait=self.window("capture","quick_image",out.getvalue(),True)
        wait()
        self.assertEqual(self.s.calls,["asset/upload"])
        self.assertEqual([b.cget("text") for b in ui.buttons],["另存副本","关闭"])
        with TemporaryDirectory() as folder:
            dest=Path(folder)/"截图.PNG"
            with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
                ui.buttons[0].invoke()
                wait()
            self.assertEqual(dest.read_bytes(),out.getvalue())
            self.assertEqual(self.s.calls,["asset/upload"])
        self.assertTrue(any("尚未提交笔记正文" in str(c.cget("text")) for c in ui.main.winfo_children() if "text" in c.keys()))

    def test_append_image_readback(self):
        self.s.content="existing"
        self.s.title="/a/sample"
        self.s.drop_reply=True
        self.s.asset_bytes=b"\x89PNG\r\n\x1a\nfixture"
        with self.assertRaises(sy.Unconfirmed) as failure:
            self.client.save_image_bytes(self.s.asset_bytes,parent_id=DOC)
        self.assertEqual(self.client.check_collection(failure.exception,self.s.asset_bytes,True)["id"],DOC)
        self.assertEqual(self.s.calls,["query/sql","asset/upload","block/appendBlock","query/sql","export/exportMdContent","file/getFile","query/sql"])

    def test_append_image_conflicting_tail(self):
        self.s.content="existing"
        self.s.title="/a/sample"
        self.s.asset_bytes=b"\x89PNG\r\n\x1a\nfixture"
        op={"action":"appendInsert","parentID":DOC,"id":"20260701090000-abc1234"}
        self.s.append_reply=[{"doOperations":[op,dict(op,id="20260701090000-abc1235",parentID=BOOK)]}]
        with self.assertRaises(sy.Unconfirmed) as failure:
            self.client.save_image_bytes(self.s.asset_bytes,parent_id=DOC)
        receipt=failure.exception
        self.assertEqual(receipt.parent,DOC)
        self.assertEqual(receipt.asset,"assets/ok.png")
        with self.assertRaisesRegex(sy.Error,"附件内容不同"):
            self.client.check_collection(receipt,b"changed",True)
        self.assertEqual(self.client.check_collection(receipt,self.s.asset_bytes,True)["id"],DOC)
        self.assertEqual(self.s.calls.count("asset/upload"),1)
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertEqual(self.s.calls.count("file/getFile"),2)

    def test_gateway_timeout_and_missing_id(self):
        for flag in ("gateway_timeout","missing_id"):
            with patch.object(self.s,flag,True,create=True):
                with self.assertRaises(sy.Unconfirmed) as error:
                    self.client.save("中文\n小数 0.034%")
            receipt=error.exception
            self.s.resolve_rows[0]["hpath"]=self.s.title
            self.assertNotIn("0.034",str(receipt))
            self.assertEqual(self.client.check_collection(receipt,"中文\n小数 0.034%".encode())["id"],DOC)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),2)

    @unittest.skipUnless(os.name=="nt","Windows DPAPI and helper process")
    def test_private_pipe_reopen(self):
        import subprocess,sys,io
        from PIL import Image
        root=self.config.parent
        self.config=root/"FlowDeck"/"siyuan.dpapi"
        with patch.object(sy,"config_path",return_value=self.config):
            sy.configure(self.client.u.geturl(),"dummy-key",BOOK,quick=True)
        env=dict(os.environ,LOCALAPPDATA=str(root),FLOWDECK_SOURCE_VIEW="")
        script=Path(__file__).resolve().with_name("notes_ui.py")
        # Use the normal entry point and private stdin. Hide only the test window.
        main=("import runpy,sys,tkinter as t;init=t.Tk.__init__;"
              "t.Tk.__init__=lambda self:(init(self),self.withdraw())[0];"
              "sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')")
        png=io.BytesIO()
        Image.new("RGB",(12,8),"red").save(png,format="PNG")
        for origin,mode,data in (("clipboard","quick_text","临时文字".encode()),
                                 ("history","quick_text",b"history"),
                                 ("capture","quick_image",png.getvalue())):
            env["FLOWDECK_COLLECTION_SOURCE"]=origin
            subprocess.run([sys.executable,"-E","-P","-B","-X","utf8","-c",main,str(script),mode],
                           env=env,cwd=root,input=data,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
            if mode=="quick_text":self.assertIn(data.decode(),self.s.content)
            else:self.assertIn(data,self.s.upload)
        self.assertEqual(self.s.calls,["filetree/createDocWithMd"]*2+["asset/upload","filetree/createDocWithMd"])
        self.assertEqual(list(self.config.parent.iterdir()),[self.config])
        self.assertNotIn(b"dummy-key",self.config.read_bytes())

    def test_probe(self):
        result = self.client.probe()
        self.assertTrue(result['success'],result)
        self.assertTrue(result['cleaned'])
        self.assertFalse(self.s.exists)

    def test_moved_probe_does_not_replace_connection(self):
        self.favorite()
        original=self.config.read_bytes()
        self.s.count_reply=[{"remaining":1}]
        with patch.object(sy.time,"sleep"):
            url="http://127.0.0.1:%d"%self.s.server_port
            result=sy.setup_connection(url,"dummy-key",BOOK,False,sy.load_config(),True)
        self.assertFalse(result["success"])
        self.assertFalse(result["cleaned"])
        self.assertEqual(result["steps"][-1]["step"],"复核清理")
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)
        self.assertEqual(self.config.read_bytes(),original)

    def test_manual_cleanup_rechecks_id(self):
        self.s.drop_reply=True
        self.client.probe()
        checked=self.client.inspect_probe()
        self.s.count_reply=[{"remaining":1}]
        with patch.object(sy.time,"sleep"), self.assertRaisesRegex(sy.Error,"仍能查到"):
            self.client.clean_probe(checked)
        with self.assertRaisesRegex(sy.Error,"仍能查到"):
            self.client.inspect_probe()
        self.s.count_reply=[{"remaining":0}]
        self.assertIsNone(self.client.inspect_probe())
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)

    def test_probe_malformed_count(self):
        for bad in (None, [], [{}], [{"remaining":False}], [{"remaining":"0"}]):
            self.s.count_reply=bad
            with self.assertRaisesRegex(sy.Error,"无法核实"):
                self.client._check_probe_absent(BOOK,"sample",DOC)
        self.assertNotIn("filetree/removeDoc",self.s.calls)

    def test_probe_delete_index_lag(self):
        original=self.client._post
        counts=iter([1,1,0])
        def delayed(route,obj):
            if "COUNT(*)" in obj.get("stmt",""):
                self.s.count_reply=[{"remaining":next(counts)}]
            return original(route,obj)
        with patch.object(self.client,"_post",side_effect=delayed), patch.object(sy.time,"sleep"):
            result=self.client.probe()
        self.assertTrue(result["success"],result)
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)

    def test_setup_lost_reply_keeps_destination(self):
        import tkinter.ttk as ttk
        self.favorite()
        original=self.config.read_bytes()
        self.s.drop_reply=True
        ui,wait=self.window("history","text",b"sample")
        ui.setup()
        with patch("notes_ui.messagebox.askokcancel",return_value=True):
            ui.buttons[0].invoke()
            wait()
        self.assertEqual(ui.buttons[0].cget("text"),"测试通过后保存")
        ui.buttons[0].invoke()
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.config.read_bytes(),original)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)
        self.assertNotIn("block/appendBlock",self.s.calls)
        self.assertNotIn("filetree/removeDoc",self.s.calls)
        self.assertTrue(self.s.exists)
        self.assertEqual([w.get() for w in ui.main.winfo_children() if isinstance(w,ttk.Entry)],
                         [self.s.title.lstrip("/")])
        self.assertEqual(ui.buttons[0].cget("text"),"只读复查测试页")
        ui.buttons[0].invoke()
        wait()
        self.assertNotIn("filetree/removeDoc",self.s.calls)
        self.assertIn("1 段",ui.msg.get())
        cleanup=next(w for w in ui.buttons[0].master.winfo_children()
                     if isinstance(w,ttk.Button) and w.cget("text")=="清理这篇测试页…")
        with patch("notes_ui.messagebox.askyesno",side_effect=[False,True]):
            cleanup.invoke()
            self.assertTrue(self.s.exists)
            cleanup.invoke()
            wait()
        self.assertFalse(self.s.exists)
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)
        self.assertEqual(self.config.read_bytes(),original)

    def test_recheck_changed_or_children(self):
        self.s.drop_reply=True
        result=self.client.probe()
        self.assertFalse(result["success"])
        checked=self.client.inspect_probe()
        self.assertTrue(checked["can_remove"])
        self.s.children=True
        with self.assertRaises(sy.Error):self.client.clean_probe(checked)
        self.s.children=False
        self.s.content+="\nuser content"
        with self.assertRaises(sy.Error):self.client.clean_probe(checked)
        self.assertNotIn("filetree/removeDoc",self.s.calls)
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_truncated_cleanup_is_never_replayed(self):
        self.s.short_read="filetree/removeDoc"
        self.assertFalse(self.client.probe()["success"])
        self.assertIsNone(self.client.inspect_probe())
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)

    def test_no_delete_replay(self):
        self.s.drop_remove=True
        self.assertFalse(self.client.probe()["success"])
        self.assertIsNone(self.client.inspect_probe())
        self.s.exists=True
        checked=self.client.inspect_probe()
        self.assertFalse(checked["can_remove"])
        with self.assertRaises(sy.Error):self.client.clean_probe(checked)
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)

    def test_lost_append_recheck(self):
        append=self.client._append
        def drop(*args):
            self.s.drop_reply=True
            return append(*args)
        with patch.object(self.client,"_append",side_effect=drop):
            self.assertFalse(self.client.probe()["success"])
        checked=self.client.inspect_probe()
        self.assertEqual(checked["segments"],2)
        self.s.drop_remove=True
        with self.assertRaises(sy.Error):self.client.clean_probe(checked)
        self.assertIsNone(self.client.inspect_probe())
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)

    def test_setup_changed_notebook(self):
        url=self.client.u.geturl()
        sy.configure(url,"dummy-key",BOOK)
        previous=sy.load_config()
        before=self.config.read_bytes()
        book=dict(id=BOOK,name="本机样本")
        for rows in ([dict(book,name="改名")],[dict(book,closed=True)],[book,book],
                     [dict(book,closed="false")],[None],[dict(book,name=None)],[]):
            self.s.books=rows
            with self.assertRaises(sy.Error):
                sy.setup_connection(url,"dummy-key",BOOK,True,previous,False,expected_name="本机样本")
            result=sy.setup_connection(url,"dummy-key",BOOK,True,previous,True,expected_name="本机样本")
            self.assertFalse(result["success"])
            self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual(set(self.s.calls),{"notebook/lsNotebooks"})

    def test_setup_renamed_after_cleanup(self):
        url=self.client.u.geturl()
        original=sy.Client.probe
        def rename(client,**kwargs):
            result=original(client,**kwargs)
            self.assertTrue(result["success"] and result["cleaned"])
            self.s.books=[dict(id=BOOK,name="改名")]
            return result
        with patch.object(sy.Client,"probe",rename),self.assertRaisesRegex(sy.Error,"名称已变化"):
            sy.setup_connection(url,"dummy-key",BOOK,True,{},True,expected_name="本机样本")
        self.assertFalse(self.config.exists())
        self.assertFalse(self.s.exists)

    def test_setup_no_write_before_validation(self):
        url=self.client.u.geturl()
        self.s.exists=True
        res=sy.setup_connection(url,"dummy-key",BOOK,True,{},True)
        self.assertFalse(res["success"])
        self.assertEqual(res["test_title"],"")
        self.assertFalse(self.config.exists())
        self.assertNotIn("filetree/createDocWithMd",self.s.calls)
        self.s.exists=False
        res=sy.setup_connection(url,"dummy-key",BOOK,True,{},True)
        self.assertTrue(res["cleaned"] and res["success"])
        self.assertTrue(sy.Client.from_config().quick)
        self.assertFalse(self.s.exists)

    def test_setup_locks_choices_and_recovers(self):
        import threading,tkinter.ttk as ttk
        ui,wait=self.window("history","text",b"sample")
        self.s.books=[dict(id=BOOK,name="收集箱")]
        ui.select(self.client.u.geturl(),"dummy-key",[{"id":BOOK,"name":"收集箱"}],BOOK)
        box=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Combobox))
        direct=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Checkbutton))
        gate=threading.Event()
        def fail(*args,**kw):
            gate.wait(3)
            raise sy.Error("模拟无法保存")
        with patch.object(sy,"setup_connection",side_effect=fail):
            ui.buttons[0].invoke()
            try:
                self.assertTrue(box.instate(["disabled"]))
                self.assertTrue(direct.instate(["disabled"]))
            finally:
                gate.set()
                wait()
        self.assertTrue(box.instate(["!disabled","readonly"]))
        self.assertTrue(direct.instate(["!disabled"]))
        self.assertFalse(self.config.exists())
        direct.invoke()
        ui.buttons[1].invoke()
        wait()
        self.assertTrue(sy.Client.from_config().quick)
        labels=" ".join(w.cget("text") for w in ui.main.winfo_children() if isinstance(w,ttk.Label))
        self.assertIn("收集箱",labels)
        self.assertIn("直接保存",labels)
        self.assertNotIn("dummy-key",labels)

    def test_stale_forget_keeps_replacement(self):
        ui,wait=self.window("history","text",b"sample")
        url=self.client.u.geturl()
        for broken in (False,True):
            if broken:self.config.write_bytes(b"broken")
            else:sy.configure(url,"dummy-key",BOOK)
            ui.setup()
            sy.configure(url,"replacement",BOOK,True)
            before=self.config.read_bytes()
            with patch("notes_ui.messagebox.askyesno",return_value=True):
                ui.buttons[1].invoke()
            self.assertIn("更改",ui.msg.get())
            self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual(self.s.calls,[])

    def test_reset_unchanged_broken_connection(self):
        ui,wait=self.window("history","text",b"sample")
        self.config.parent.mkdir(parents=True,exist_ok=True)
        self.config.write_bytes(b"broken")
        ui.setup()
        with patch("notes_ui.messagebox.askyesno",return_value=False):
            ui.buttons[1].invoke()
        self.assertEqual(self.config.read_bytes(),b"broken")
        with patch("notes_ui.messagebox.askyesno",return_value=True):
            ui.buttons[1].invoke()
        self.assertFalse(self.config.exists())
        self.assertEqual(self.s.calls,[])

    def test_two_setup_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        barrier=threading.Barrier(2)
        original=sy.dpapi
        def seal(value,encrypt):
            if encrypt:barrier.wait(timeout=5)
            return original(value,encrypt)
        def attempt(token):
            try:sy.setup_connection(self.client.u.geturl(),token,BOOK,False,{},False)
            except sy.Error as exc:
                self.assertIn("其他窗口",str(exc))
                return None
            return token
        with patch.object(sy,"dpapi",side_effect=seal),ThreadPoolExecutor(2) as pool:
            results=list(pool.map(attempt,("one","two")))
        self.assertEqual(results.count(None),1)
        self.assertEqual(sy.load_config()["token"],next(v for v in results if v))
        self.assertEqual(list(self.config.parent.iterdir()),[self.config])

    def test_setup_changed_during_probe(self):
        url=self.client.u.geturl()
        def change(*,expected_name=None):
            sy.configure(url,"replacement",BOOK)
            return {"success":True}
        with patch.object(sy.Client,"probe",side_effect=change):
            with self.assertRaisesRegex(sy.Error,"其他窗口"):
                sy.setup_connection(url,"dummy-key",BOOK,True,{},True)
        self.assertEqual(sy.load_config()["token"],"replacement")

    def test_setup_corrupt_cancel_retains_file(self):
        ui,wait=self.window("history","text",b"sample")
        self.config.write_bytes(b"broken")
        ui.setup()
        with patch("notes_ui.messagebox.askyesno",return_value=False):
            ui.buttons[1].invoke()
        self.assertEqual(self.config.read_bytes(),b"broken")
        self.assertFalse(self.s.calls)

    def test_setup_preserves_favorite_and_rejects_stale_settings(self):
        self.favorite()
        url=self.client.u.geturl()
        old=sy.load_config()
        self.s.calls.clear()
        sy.setup_connection(url,"dummy-key",BOOK,False,old,False)
        self.assertEqual(sy.Client.from_config().favorite,self.client.favorite)
        self.assertFalse(sy.Client.from_config().quick)
        with self.assertRaisesRegex(sy.Error,"其他窗口"):
            sy.setup_connection(url,"dummy-key",BOOK,True,old,True)
        self.assertFalse(sy.Client.from_config().quick)
        sy.setup_connection(url,"changed",BOOK,False,sy.load_config(),False)
        self.assertIsNone(sy.Client.from_config().favorite)
        self.assertEqual(self.s.calls,[])

    def test_kernel_export_header(self):
        stamp="2026-12-19T14:27:38+08:00"
        head=f"---\ntitle: Name\ndate: {stamp}\nlastmod: {stamp}\n---\n\n# Name\n\n"
        doc=dict(hPath="/Name",content=head+"first\n\nsecond\n")
        self.assertEqual(sy.export_body(doc,probe=True),"first\n\nsecond\n")
        self.assertEqual(sy.export_body(doc),"first\n\nsecond\n")
        doc["content"]=head.replace("title: Name","title: Name\nprivate: modified")+"first\n"
        self.assertRaises(sy.Error,sy.export_body,doc,probe=True)
        doc["content"]="# Unrelated\n\nfirst\n"
        self.assertEqual(sy.export_body(doc,probe=True),doc["content"])

    def test_probe_replaced_before_append(self):
        original = self.client._post
        def replaced(route, obj):
            if route == "filetree/getIDsByHPath" and self.s.exists:
                return ["20260701090000-abc1234"]
            return original(route, obj)
        with patch.object(self.client, "_post", side_effect=replaced):
            self.assertFalse(self.client.probe()["success"])
        self.assertNotIn("block/appendBlock", self.s.calls)
        self.assertNotIn("filetree/removeDoc", self.s.calls)

    def test_probe_duplicate_after_append(self):
        original = self.client._post
        def duplicate(route, obj):
            if route == "filetree/getIDsByHPath" and "block/appendBlock" in self.s.calls:
                return [DOC, "20260701090000-abc1234"]
            return original(route, obj)
        with patch.object(self.client, "_post", side_effect=duplicate):
            self.assertFalse(self.client.probe()["success"])
        self.assertEqual(self.s.calls.count("block/appendBlock"), 1)
        self.assertNotIn("filetree/removeDoc", self.s.calls)

    def test_probe_child_during_final_export(self):
        original = self.client._export
        def changed(doc):
            result = original(doc)
            if self.s.calls.count("export/exportMdContent") >= 3:
                self.s.children = True
            return result
        with patch.object(self.client, "_export", side_effect=changed):
            self.assertFalse(self.client.probe()["success"])
        self.assertTrue(self.s.children)
        self.assertNotIn("filetree/removeDoc", self.s.calls)

    def test_manual_probe_child_during_export(self):
        self.s.drop_reply = True
        self.client.probe()
        checked = self.client.inspect_probe()
        original = self.client._export
        def changed(doc):
            result = original(doc)
            self.s.children = True
            return result
        with patch.object(self.client, "_export", side_effect=changed), self.assertRaisesRegex(sy.Error, "子页"):
            self.client.clean_probe(checked)
        self.assertNotIn("filetree/removeDoc", self.s.calls)

    def _edit_after_scope(self, after_append):
        scope = self.client._probe_scope
        def edit(*args, **kwargs):
            scope(*args, **kwargs)
            if ("block/appendBlock" in self.s.calls) == after_append:
                self.s.content += "\n\n来自另一台设备"
        return patch.object(self.client, "_probe_scope", side_effect=edit)

    def test_probe_edit_during_scope_before_append(self):
        with self._edit_after_scope(False):
            result = self.client.probe()
        self.assertIn("复查期间", result["steps"][-1]["detail"])
        self.assertNotIn("block/appendBlock", self.s.calls)
        self.assertNotIn("filetree/removeDoc", self.s.calls)

    def test_probe_edit_during_scope_before_cleanup(self):
        with self._edit_after_scope(True):
            result = self.client.probe()
        self.assertIn("复查期间", result["steps"][-1]["detail"])
        self.assertEqual(self.s.calls.count("block/appendBlock"), 1)
        self.assertNotIn("filetree/removeDoc", self.s.calls)

    def test_manual_probe_edit_during_scope(self):
        self.s.drop_reply = True
        self.client.probe()
        checked = self.client.inspect_probe()
        with self._edit_after_scope(False), self.assertRaisesRegex(sy.Error, "复查期间"):
            self.client.clean_probe(checked)
        self.assertNotIn("filetree/removeDoc", self.s.calls)
        self.assertFalse(self.client._pending_probe["remove_sent"])

    def test_probe_with_index_lag(self):
        original=self.client._post
        count=0
        def late(route,*args,**kwargs):
            nonlocal count
            if route=="query/sql" and count==0:
                count+=1
                return []
            return original(route,*args,**kwargs)
        with patch.object(self.client,"_post",side_effect=late):
            self.assertTrue(self.client.probe()["cleaned"])
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)

    def test_changed(self):
        self.s.changed = True
        self.assertFalse(self.client.probe()['success'])
        self.assertNotIn('filetree/removeDoc',self.s.calls)

    def test_children(self):
        self.s.children = True
        self.assertFalse(self.client.probe()['success'])
        self.assertNotIn('block/appendBlock',self.s.calls)
        self.assertNotIn('filetree/removeDoc',self.s.calls)

    def test_existing(self):
        self.s.exists = True
        self.assertFalse(self.client.probe()['success'])
        self.assertNotIn('filetree/createDocWithMd',self.s.calls)

    def test_redirect(self):
        self.s.redirect = True
        with self.assertRaises(sy.Error):
            self.client.notebooks()
        self.assertEqual(self.s.calls,['notebook/lsNotebooks'])

    def test_redirect_after_commit(self):
        for status in (301,302,303,307,308):
            for parent,route in (("", "filetree/createDocWithMd"),(DOC,"block/appendBlock")):
                with self.subTest(status=status,parent=parent):
                    self.s.redirect_after=route
                    self.s.redirect_status=status
                    self.s.content="original"
                    self.s.calls.clear()
                    with self.assertRaises(sy.Unconfirmed) as caught:
                        self.client.save("once",parent_id=parent)
                    self.assertEqual(self.s.calls,[route])
                    self.assertEqual(self.s.content.count("once"),1)
                    self.assertEqual(caught.exception.parent,parent)
                    if not parent:self.assertEqual(caught.exception.path,self.s.title)

    def test_redirect_preview_readback_no_replay(self):
        self.s.index_created=True
        self.s.redirect_after="filetree/createDocWithMd"
        self.s.redirect_status=303
        ui,wait=self.window("history","text",b"discarded")
        self.assertEqual(self.s.calls,[])
        ui.collection_editor.replace("1.0","end-1c","edited")
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.content,"edited")
        buttons={b.cget("text"):b for b in ui.buttons}
        self.assertNotIn("新建收藏",buttons)
        self.assertNotIn("重试本次收藏",buttons)
        buttons["只读核对"].invoke()
        wait()
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)
        self.assertIn("export/exportMdContent",self.s.calls)
        self.assertNotIn("block/appendBlock",self.s.calls)
        self.assertEqual(ui.msg.get(),"")

    def test_preflight_disconnect_preserves_editor(self):
        self.favorite()
        ui,wait=self.window("history","text",b"draft")
        self.s.calls.clear()
        self.s.drop_query=True
        ui.buttons[3].invoke()
        wait()
        self.assertEqual(self.s.calls,["query/sql"])
        self.assertIn("尚未",ui.msg.get())
        self.assertEqual(ui.collection_editor.get("1.0","end-1c"),"draft")
        self.s.content="original"
        self.s.drop_query=False
        ui.collection_editor.replace("1.0","end-1c","revised")
        ui.buttons[3].invoke()
        wait()
        self.assertEqual(self.s.calls.count("block/appendBlock"),1)
        self.assertEqual(self.s.content,"original\n\nrevised")

    def test_image_preflight_disconnect_no_upload(self):
        self.favorite()
        self.s.drop_query=True
        for destination in ({"favorite":self.client.favorite},{"selected":self.client.favorite}):
            self.s.calls.clear()
            with self.assertRaises(sy.BeforeSend):
                self.client.save_image_bytes(b"unused",parent_id=DOC,**destination)
            self.assertEqual(self.s.calls,["query/sql"])

    def test_save(self):
        file = self.config.with_suffix('.png')
        file.write_bytes(b'\x89PNG\r\n\x1a\n')
        self.assertEqual(self.client.save('##test',str(file)),{'id':DOC})
        self.assertIn(r'\#\#test',self.s.content)
        self.assertIn('(assets/ok.png)',self.s.content)
        self.client.save('附加',parent_id=DOC)
        self.assertIn('附加',self.client.export(DOC)['markdown'])
        self.assertEqual(self.client.asset('assets/ok.png'),b'PNG')
        self.assertEqual(self.client.search("' DROP TABLE")[0]['id'],DOC)

    def test_connection_diagnostics(self):
        for error,word in [(socket.gaierror,"域名"),(ssl.SSLCertVerificationError,"证书"),
                           (ssl.SSLError,"握手"),(ConnectionRefusedError,"拒绝"),
                           (TimeoutError,"超时"),(ConnectionResetError,"中断")]:
            with patch.object(http.client.HTTPConnection,"request",side_effect=error("private-marker")):
                with self.assertRaisesRegex(sy.Error,word) as caught:
                    self.client.notebooks()
                self.assertNotIn("private-marker",str(caught.exception))
                with self.assertRaises(sy.Unconfirmed):
                    self.client._post("block/appendBlock",{})
        for code,word in [(401,"令牌"),(403,"权限"),(404,"根地址"),(502,"反向代理")]:
            with patch.object(http.client,"HTTPConnection") as factory:
                factory.return_value.getresponse.return_value.status=code
                with self.assertRaisesRegex(sy.Error,word):self.client.notebooks()

    def first_use(self,mode,data=b"",test=False):
        import tkinter.ttk as ttk
        ui,wait=self.window("history","text",b"sample")
        with patch.dict(os.environ,FLOWDECK_COLLECTION_SOURCE="capture",FLOWDECK_SOURCE_VIEW=""):
            ui.start(mode,data)
        self.assertEqual(self.s.calls,[])
        url,token=[w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry)]
        url.insert(0,self.client.u.geturl())
        token.insert(0,"dummy-key")
        with patch("notes_ui.messagebox.askokcancel",return_value=True):
            ui.buttons[0].invoke()
            wait()
        self.assertEqual(self.s.calls,["notebook/lsNotebooks"])
        controls=ui.main.winfo_children()
        next(w for w in controls if isinstance(w,ttk.Combobox)).current(0)
        next(w for w in controls if isinstance(w,ttk.Checkbutton)).invoke()
        ui.buttons[0 if test else 1].invoke()
        wait()
        return ui,wait

    def test_first_use_direct_still_previews(self):
        ui,wait=self.first_use("quick_text","首次收藏".encode())
        self.assertTrue(sy.Client.from_config().quick)
        self.assertEqual(ui.buttons[0].cget("text"),"预览本次收藏")
        ui.buttons[0].invoke()
        self.assertEqual(self.s.calls,["notebook/lsNotebooks"]*2)
        self.assertEqual(ui.buttons[0].cget("text"),"新建收藏")
        ui.buttons[0].invoke()
        wait()
        self.assertEqual(self.s.content,"首次收藏")
        self.assertEqual(self.s.calls.count("filetree/createDocWithMd"),1)

    def test_first_use_capture_after_probe(self):
        from PIL import Image
        import io
        buf=io.BytesIO()
        Image.new("RGB",(17,12),"green").save(buf,"PNG")
        ui,wait=self.first_use("quick_image",buf.getvalue(),True)
        self.assertEqual(self.s.calls.count("filetree/removeDoc"),1)
        self.assertEqual(ui.buttons[0].cget("text"),"预览本次收藏")
        ui.buttons[0].invoke()
        self.assertEqual(ui.thumb.width(),17)
        self.assertNotIn("asset/upload",self.s.calls)
        ui.buttons[0].invoke()
        wait()
        self.assertIn(buf.getvalue(),self.s.upload)
        self.assertEqual(self.s.calls.count("asset/upload"),1)

    def test_first_use_export(self):
        ui,wait=self.first_use("export")
        self.assertEqual(ui.buttons[0].cget("text"),"选择导出文档")
        ui.buttons[0].invoke()
        self.assertEqual(ui.buttons[0].cget("text"),"搜索 / 最近")
        self.assertEqual(self.s.calls,["notebook/lsNotebooks"]*2)

    def test_first_use_changed_connection(self):
        ui,wait=self.first_use("text",b"sample")
        with patch.object(sy,"load_config",side_effect=OSError("private")):
            ui.buttons[0].invoke()
            self.assertIn("无法重新读取",ui.msg.get())
            self.assertNotIn("private",ui.msg.get())
        sy.configure(self.client.u.geturl(),"changed",BOOK,True)
        ui.buttons[0].invoke()
        self.assertIn("更改",ui.msg.get())
        self.assertEqual(self.s.calls,["notebook/lsNotebooks"]*2)

    def test_first_use_failed_probe(self):
        self.s.exists=True
        ui,wait=self.first_use("quick_text",b"sample",True)
        self.assertFalse(self.config.exists())
        self.assertNotIn("预览本次收藏",[b.cget("text") for b in ui.buttons])
        self.assertNotIn("filetree/createDocWithMd",self.s.calls)
        before=list(self.s.calls)
        dest=self.config.parent/"未连接.txt"
        with patch("notes_ui.filedialog.asksaveasfilename",return_value=str(dest)):
            next(b for b in ui.buttons if b["text"]=="另存副本").invoke()
            wait()
        self.assertEqual(dest.read_bytes(),b"sample")
        self.assertEqual(before,self.s.calls)
        self.assertFalse(self.config.exists())

    def test_setup_http_consent_and_new_address(self):
        import tkinter.ttk as ttk
        self.favorite()
        before=list(self.s.calls)
        original=self.config.read_bytes()
        ui,wait=self.window("history","text",b"sample")
        ui.setup()
        url,token=[w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry)]
        url.delete(0,"end")
        url.insert(0,"HtTp://127.0.0.1:%d/"%self.s.server_port)
        with patch("notes_ui.messagebox.askokcancel",return_value=False) as ask:
            ui.buttons[0].invoke()
            self.assertEqual(ask.call_count,1)
            self.assertEqual(ask.call_args.kwargs["default"],"cancel")
            self.assertNotIn("dummy-key",str(ask.call_args))
            token.insert(0,"dummy-key")
            ui.buttons[0].invoke()
            url.delete(0,"end")
            url.insert(0,"http://127.0.0.1:1")
            self.assertEqual(token.get(),"")
            ui.buttons[0].invoke()
            self.assertIn("新地址",ui.msg.get())
            self.assertEqual(ask.call_count,2)
        self.assertEqual(self.s.calls,before)
        self.assertEqual(self.config.read_bytes(),original)

    def test_setup_retry_never_switches_back_to_saved_token(self):
        from tkinter import ttk
        self.favorite()
        before=self.config.read_bytes()
        ui,wait=self.window("history","text",b"sample")
        ui.setup()
        _,token=[w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry)]
        token.insert(0,"replacement-token")
        seen=[]
        def notebooks(client):
            seen.append(client.token)
            if len(seen)==1:raise sy.Error("模拟断线")
            return [{"name":"测试","id":BOOK}]
        with patch("notes_ui.messagebox.askokcancel",return_value=True),patch.object(sy.Client,"notebooks",notebooks),patch.object(ui,"select") as select:
            ui.buttons[0].invoke()
            wait()
            self.assertEqual(token.get(),"")
            ui.buttons[0].invoke()
            wait()
            self.assertEqual(seen,["replacement-token"])
            self.assertIn("重新输入",ui.msg.get())
            select.assert_not_called()
            token.insert(0,"replacement-token")
            ui.buttons[0].invoke()
            wait()
            self.assertEqual(seen,["replacement-token"]*2)
            select.assert_called_once()
            self.assertIsNone(select.call_args.args[3])
            self.assertFalse(select.call_args.args[4])
        self.assertEqual(self.config.read_bytes(),before)

    def test_setup_changed_connection_before_or_during_read(self):
        for during in (False,True):
            sy.configure(self.client.u.geturl(),"dummy-key",BOOK)
            ui,wait=self.window("history","text",b"sample")
            ui.setup()
            def change():
                sy.configure(self.client.u.geturl(),"changed-key",BOOK,True)
            def read():
                if during:change()
                return [{"name":"测试","id":BOOK}]
            if not during:change()
            with patch("notes_ui.messagebox.askokcancel",return_value=True),patch.object(sy.Client,"notebooks",side_effect=read) as request,patch.object(ui,"select") as select:
                ui.buttons[0].invoke()
                wait()
                self.assertEqual(request.call_count,int(during))
                select.assert_not_called()
                self.assertIn("重新打开",ui.msg.get())
                self.assertEqual(sy.load_config()["token"],"changed-key")

    def test_setup_ignores_stale_notebooks(self):
        import tkinter.ttk as ttk
        self.favorite()
        ui,wait=self.window("history","text",b"sample")
        ui.setup()
        url=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry))
        with patch("notes_ui.messagebox.askokcancel",return_value=True),patch.object(ui,"select") as select:
            def changed(task,done):
                books=task()
                url.delete(0,"end")
                done(books)
            with patch.object(ui,"run",side_effect=changed):
                ui.buttons[0].invoke()
            select.assert_not_called()
            self.assertIn("重新连接",ui.msg.get())

    def test_endpoint_errors(self):
        self.assertEqual(sy.endpoint("HtTp://[::1]:6806/"),"http://[::1]:6806")
        for value in ("http://[::1","https://host:","https://host:65536","https://host:x",
                      "https://host:0","http://[::1]wrong:6806","https://host\0"):
            with self.assertRaises(sy.Error):sy.endpoint(value)

    def test_reject(self):
        for path in ('data/other','assets/../secret','assets/%2e%2e/etc','assets/..\\test'):
            with self.assertRaises(sy.Error):
                self.client.asset(path)
        for url in ('http://example.com','https://user:pass@host','http://1.1.1.1','file:///etc'):
            with self.assertRaises(sy.Error):
                sy.endpoint(url)
        self.assertEqual(self.s.calls,[])

    def test_resolve(self):
        for invalid in (DOC + "'", DOC + '\n', '123', None):
            with self.assertRaises(sy.Error):
                self.client.resolve(invalid)
        self.assertEqual(self.s.calls,[])
        self.assertEqual(self.client.resolve(DOC),dict(id=DOC,title='sample',path='/a/sample',notebook=BOOK))
        row = self.s.resolve_rows[0]
        for rows in ([], [dict(row,type="p")], [dict(row,id=BOOK)], [dict(row,hpath=None)]):
            self.s.resolve_rows = rows
            with self.assertRaises(sy.Error):
                self.client.resolve(DOC)

    def test_attachment(self):
        self.client.upload_attachment(b'%PDF-1.6\ntest', 'pdf')
        self.assertIn(b'Content-Type: application/pdf',self.s.upload)
        self.assertIn(b'.pdf"',self.s.upload)
        self.client.upload_attachment(b'hello', 'txt')
        self.assertIn(b'Content-Type: application/octet-stream',self.s.upload)
        for data, ext in [(b'fake','pdf'),(b'','txt'),(b'x','exe'),(b'x','gif'),
                          (b'y','bad\r\nname'),(b'0'*(16*1024*1024+1),'zip')]:
            with self.assertRaises(sy.Error):
                self.client.upload_attachment(data, ext)
        self.assertEqual(self.s.calls,['asset/upload','asset/upload'])

    def test_image_bytes(self):
        data = b'\x89PNG\r\n\x1a\n'
        with patch.object(Path, "write_bytes", side_effect=AssertionError), \
             patch.object(Path, "read_bytes", side_effect=AssertionError):
            self.assertEqual(self.client.save_image_bytes(data,title="画面"), {"id":DOC})
            self.assertTrue(self.s.title.startswith("/画面 "))
            self.assertEqual(self.client.save_image_bytes(data,parent_id=DOC), {"id":DOC})
            self.assertEqual(self.s.content.count("![FlowDeck](assets/ok.png)"),2)
            self.assertEqual(self.s.calls,["asset/upload","filetree/createDocWithMd",
                                           "query/sql","asset/upload","block/appendBlock"])
            self.s.resolve_rows = []
            with self.assertRaises(sy.Error):
                self.client.save_image_bytes(data,parent_id=DOC)
            self.assertEqual(self.s.calls[-1],"query/sql")
            with self.assertRaises(sy.Error):
                self.client.save_image_bytes(b"not an image")
            self.assertEqual(self.s.calls.count("asset/upload"),2)

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_config_replace_retry_preserves_old(self):
        url=self.client.u.geturl()
        sy.configure(url,"dummy-key")
        old=self.config.read_bytes()
        locked=PermissionError()
        locked.winerror=5
        with patch.object(sy.os,"replace",side_effect=locked) as replace:
            with self.assertRaisesRegex(sy.Error,"原配置未替换"):
                sy.configure(url,"dummy-key",BOOK)
            self.assertEqual(replace.call_count,5)
        self.assertEqual(old,self.config.read_bytes())
        self.assertEqual(list(self.config.parent.iterdir()),[self.config])
        real=sy.os.replace
        attempts=[]
        def transient(src,dst):
            attempts.append(1)
            if len(attempts)<3:
                raise locked
            real(src,dst)
        with patch.object(sy.os,"replace",side_effect=transient):
            sy.configure(url,"dummy-key",BOOK)
        self.assertEqual(sy.load_config()["notebook"],BOOK)
        self.assertEqual(self.s.calls,[])

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_dpapi(self):
        call = sy.execute
        result = call(dict(action='configure',url=self.client.u.geturl(),token='dummy-key'))
        self.assertNotIn('dummy-key',str(result))
        self.assertNotIn(b'dummy-key',self.config.read_bytes())
        call(dict(action='set_notebook',notebook=BOOK))
        self.assertEqual(call(dict(action='status'))['notebook'],BOOK)
        self.assertTrue(call(dict(action='probe'))['success'])
        self.assertFalse(call(dict(action='forget'))['configured'])


if __name__ == '__main__':
    unittest.main()
