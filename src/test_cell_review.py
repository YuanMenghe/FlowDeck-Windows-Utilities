"""Isolated screenshot proofing. Never sends images or reads account credentials."""
import base64
import io
import json
import os
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock
from PIL import Image
import cell_review as c
import table_review as table
import notes_ui,translate_ui


class ProofTests(unittest.TestCase):
    def vision_cases(self):
        yield "cell",lambda: c.external(self.im,"vision","dummy",self.stop,agreed=True),self.answer
        yield "table",lambda: table.external(["A2"],b"png","vision","dummy",self.stop,agreed=True),{"cells":{"A2":self.answer}}
        yield "layout",lambda: table.layout_call(b"png","vision","dummy",self.stop,agreed=True),{"issues":[]}

    def test_stop_during_cache_read(self):
        for name,call,answer in self.vision_cases():
            for hit in (True,False):
                self.stop.clear()
                def read(*args):
                    self.stop.set()
                    return answer if hit else None
                with self.subTest(task=name,hit=hit), patch.object(translate_ui,"_exchange",side_effect=read), \
                        patch.object(c,"vision_call",return_value=answer) as send:
                    with self.assertRaises(c.harness.Failure):call()
                    send.assert_not_called()

    def test_cancel_waiter_before_other_task_releases_pipe(self):
        started=threading.Event()
        errors=[]
        def wait():
            started.set()
            try:
                c.cache_exchange(self.stop,b"GET",{})
            except c.harness.Failure as exc:
                errors.append(str(exc))
        with patch.object(translate_ui,"_exchange") as cache:
            with c._pipe:
                thread=threading.Thread(target=wait)
                thread.start()
                self.assertTrue(started.wait(2))
                self.stop.set()
                thread.join(2)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors,["已取消"])
            cache.assert_not_called()
            cache.return_value=self.answer
            self.assertEqual(c.cache_exchange(threading.Event(),b"GET",{}),self.answer)

    def test_cell_model_and_provider_are_independent(self):
        values={}
        def cache(op,request,answer=None):
            ident=json.dumps(request,sort_keys=True)
            if op==b"GET":
                return values.get(ident)
            values[ident]=answer
        replies=[dict(clear=True,text=t) for t in ("one","two","three")]
        with patch.object(translate_ui,"_exchange",side_effect=cache), \
                patch.object(c,"vision_call",side_effect=replies) as send:
            for model,key,text in [("one","dummy","one"),("two","dummy","two"),("one",c.LOCAL,"three")]:
                for source in ("视觉模型","内存缓存"):
                    self.assertEqual(c.external(self.im,model,key,self.stop,agreed=True),(text,source))
            self.assertEqual(send.call_count,3)
        self.assertEqual(len(values),3)
        self.assertNotIn("dummy",str(values))

    def test_stop_before_queued_cache_write(self):
        for name,call,answer in self.vision_cases():
            self.stop.clear()
            held=threading.Lock()
            def receive(*args,**kwargs):
                held.acquire()
                return answer
            # The cache pipe is busy while a validated response is waiting.
            # Signal cancellation as soon as that response enters the queue.
            class Contended:
                def acquire(lock,*args,**kwargs):
                    if held.locked():
                        self.stop.set()
                        held.release()
                    return held.acquire(*args,**kwargs)
                def release(lock):held.release()
                def __enter__(lock):lock.acquire()
                def __exit__(lock,*args):lock.release()
            with self.subTest(task=name), patch.object(c,"_pipe",Contended()), \
                    patch.object(translate_ui,"_exchange",return_value=None) as cache, \
                    patch.object(c,"vision_call",side_effect=receive):
                with self.assertRaises(c.harness.Failure):call()
                self.assertEqual([x.args[0] for x in cache.call_args_list],[b"GET"])
                self.assertFalse(held.locked())

    def setUp(self):
        self.stop=threading.Event()
        self.im=Image.new("RGB",(150,60),"white")
        self.im.info["icc_profile"]=b"private-marker"
        self.answer={"clear":True,"text":"Name"}
        self.enterContext(patch.dict(os.environ,OPENCODE_API_KEY=""))

    def test_layout_protocol(self):
        data=table.layout_image(self.im,{"A2":(10,10,90,30)})
        self.assertNotIn(b"private-marker",data)
        with Image.open(io.BytesIO(data)) as png:
            self.assertEqual(png.convert("RGB").getpixel((10,10)),(0,183,225))
        item={"kind":"missing","box":[5,10,80,90]}
        answer={"issues":[item]}
        with patch("http.client.HTTPSConnection") as connection:
            reply=connection.return_value.getresponse.return_value
            reply.status=200
            reply.read.return_value=json.dumps({"choices":[{"finish_reason":"stop","message":{
                "role":"assistant","content":json.dumps(answer)}}]}).encode()
            got=c.harness.console_request("dummy","vision",base64.b64encode(data),layout=True)
            self.assertEqual(got,answer)
            messages=json.loads(connection.return_value.request.call_args.args[2])["messages"]
            self.assertEqual(messages[0]["content"],c.harness.LAYOUT_SYSTEM)
            self.assertEqual(messages[1]["content"],[{"type":"image_url","image_url":{
                "url":"data:image/png;base64,"+base64.b64encode(data).decode()}}])
        with patch.object(translate_ui,"_exchange",side_effect=[None,None,answer]) as cache,patch.object(
                c.harness,"console_call",return_value=answer) as api:
            with self.assertRaises(c.harness.Failure):
                table.layout_call(data,"vision","dummy",self.stop)
            cache.assert_not_called()
            for hit in (False,True):
                self.assertEqual(table.layout_call(data,"vision","dummy",self.stop,agreed=True),
                                 ([("疑似漏识",(5,10,80,90))],hit))
            api.assert_called_once()
            self.assertTrue(api.call_args.kwargs["layout"])
            self.assertEqual([call.args[0] for call in cache.call_args_list],[b"GET",b"PUT",b"GET"])
            self.assertEqual(set(cache.call_args.args[1]),{"provider","model","task","digest"})
        for invalid in ({"issues":[item]*25},{"issues":[dict(item,text="99")]},
                        {"issues":[dict(item,kind="execute")]},{"issues":[],"actions":[]}):
            with self.assertRaises(c.harness.Failure):table.layout_issues(invalid)
        for box in ([0,0,1001,1000],[0,True,50,90],[90,20,30,50],[0,-1,40,50],[1,2,3]):
            with self.assertRaises(c.harness.Failure):table.layout_issues({"issues":[dict(item,box=box)]})
        with patch.object(translate_ui,"_exchange",return_value=None) as cache,patch.object(
                c.harness,"console_call",return_value={"bad":0}):
            with self.assertRaises(c.harness.Failure):
                table.layout_call(data,"vision","dummy",self.stop,agreed=True)
            cache.assert_called_once()
        self.stop.set()
        with self.assertRaises(c.harness.Failure):
            table.layout_call(data,"vision","dummy",self.stop,agreed=True)

    def test_layout_dialog(self):
        import table_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        review=SimpleNamespace(ui=ui,source={"image":self.im},sheet=SimpleNamespace(title="第2页"),
            cells={},pending=[],commit=Mock(return_value=True))
        dlg=table_ui.page_map(review)
        def controls(parent):
            return [w for row in parent.winfo_children() for w in row.winfo_children()]
        def button(parent,label):
            return next(w for w in controls(parent) if isinstance(w,c.ttk.Button) and w.cget("text")==label)
        button(dlg,"整页 AI 校对…").invoke()
        preview=next(w for w in dlg.winfo_children() if isinstance(w,c.tk.Toplevel))
        frame=preview.winfo_children()[0]
        next(w for w in controls(frame) if isinstance(w,c.ttk.Entry)).insert(0,"fixture")
        send=button(frame,"确认范围…")
        with patch.object(table.messagebox,"askyesno",return_value=False) as confirm,patch.object(table,"layout_call") as api:
            send.invoke()
            self.assertIn("第2页 · 整页",confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs["default"],"no")
            api.assert_not_called()
        with patch.object(table.messagebox,"askyesno",return_value=True),patch.dict(os.environ,OPENCODE_API_KEY="fixture"),patch.object(
                table,"layout_call",return_value=([("列错位",(100,200,600,700))],False)) as api:
            send.invoke()
            end=time.monotonic()+4
            while preview.winfo_exists() and time.monotonic()<end:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(preview.winfo_exists())
            self.assertEqual(api.call_args.args[0],table.layout_image(self.im,{}))
        button(dlg,"下一处疑点").invoke()
        canvas=next(w for w in controls(dlg) if isinstance(w,c.tk.Canvas))
        self.assertEqual(canvas.coords("issue0"),[15,12,90,42])
        self.assertFalse(review.cells)
        button(dlg,"关闭").invoke()

    def test_framing_and_cache(self):
        raw=io.BytesIO(b"test\n\n"+translate_ui._encode(self.answer)+b"\n")
        self.assertEqual(notes_ui.read_input("scan_table","--image-bytes=4",raw),b"test")
        out=io.BytesIO()
        self.enterContext(patch.object(c.harness.sys,"stdin",SimpleNamespace(buffer=raw)))
        self.enterContext(patch.object(c.harness.sys,"stdout",SimpleNamespace(buffer=out)))
        with patch.object(c.harness,"console_call",return_value=self.answer) as api:
            for source in ("视觉模型","内存缓存"):
                self.assertEqual(c.external(self.im,"vision","secret-key",self.stop,agreed=True),("Name",source))
            api.assert_called_once()
            png=base64.b64decode(api.call_args.args[1])
            self.assertEqual(Image.open(io.BytesIO(png)).size,(150,60))
            self.assertNotIn(b"private-marker",png)
            lines=out.getvalue().splitlines()
            self.assertEqual(lines[::3],[b"GET",b"PUT",b"GET"])
            meta=json.loads(base64.b64decode(lines[1]))
            self.assertEqual(set(meta),{"task","model","provider","digest"})
            self.assertNotIn("secret-key",str(meta))
            self.assertEqual(len(meta["digest"]),64)
        with self.assertRaises(ValueError):
            notes_ui.read_input("scan_table","--image-bytes=4",io.BytesIO(b"x"))

    def test_cancel_and_ambiguous(self):
        with patch.object(translate_ui,"_exchange",return_value=None) as cache,patch.object(c.harness,"console_call") as api:
            with patch.object(c.messagebox,"askyesno",return_value=False),patch.object(c.simpledialog,"askstring") as key:
                self.assertIsNone(c.confirm_send(None,"C2","model"))
                key.assert_not_called()
            with self.assertRaises(c.harness.Failure):c.external(self.im,"vision","key",self.stop)
            api.assert_not_called()
            cache.assert_not_called()
            for answer in ({"clear":False,"text":"123"},{"clear":True,"text":"  "},{"text":"bad"},dict(self.answer,tool="run")):
                api.return_value=answer
                with self.assertRaises(c.harness.Failure):c.external(self.im,"vision","key",self.stop,agreed=True)
            self.assertEqual([call.args[0] for call in cache.call_args_list],[b"GET"]*4)
            self.stop.set()
            with self.assertRaises(c.harness.Failure):c.external(self.im,"vision","key",self.stop,agreed=True)
            self.assertEqual(api.call_count,4)

    def test_https_image_only(self):
        with patch("http.client.HTTPSConnection") as connection:
            reply=connection.return_value.getresponse.return_value
            reply.status=200
            reply.read.return_value=json.dumps({"choices":[{"finish_reason":"stop","message":{
                "role":"assistant","content":json.dumps(self.answer)}}]}).encode()
            self.assertEqual(c.harness.console_request("dummy","vision",b"YWJj",cell=True),self.answer)
            request=connection.return_value.request.call_args.args
            self.assertEqual(request[:2],("POST",c.harness.CONSOLE_PATH))
            messages=json.loads(request[2])["messages"]
            self.assertEqual(messages[1]["content"],[{"type":"image_url","image_url":{"url":"data:image/png;base64,YWJj"}}])
            self.assertEqual(messages[0]["content"],c.harness.CELL_SYSTEM)
            self.assertNotIn(b"dummy",request[2])

    def test_review_window(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        review=SimpleNamespace(ui=ui,active="B3",crop=self.im,editor=c.tk.Text(ui.root),commit=Mock())
        def read(before,after):
            review.editor.delete("1.0","end")
            review.editor.insert("1.0",before)
            dlg=c.present(review)
            row=dlg.winfo_children()[0].winfo_children()[-1]
            device,cloud,accept,close=row.winfo_children()
            with patch.object(c,"local",return_value=(after,"本机复读")):
                device.invoke()
                end=time.monotonic()+3
                while device.instate(["disabled"]) and time.monotonic()<end:
                    ui.root.update()
                    time.sleep(.01)
                self.assertFalse(device.instate(["disabled"]))
            self.assertEqual(review.editor.get("1.0","end-1c"),before)
            return accept,close
        accept,close=read("0.034","0.34")
        self.assertTrue(accept.instate(["disabled"]))
        close.invoke()
        review.commit.assert_not_called()
        accept,close=read("Narne","Name")
        accept.invoke()
        self.assertEqual(review.editor.get("1.0","end-1c"),"Name")
        review.commit.assert_called_once_with()

    def test_table_mapping_cache_and_privacy(self):
        self.im.paste("red",(75,0,150,60))
        self.im.info["private"]="secret-source"
        boxes={"A2":(0,0,75,60),"B2":(75,0,150,60)}
        keys,data=next(table.sheets(self.im,boxes))
        self.assertEqual(keys,["A2","B2"])
        self.assertNotIn(b"secret-source",data)
        im=Image.open(io.BytesIO(data))
        self.assertEqual(im.getpixel((611,95)),(255,0,0))
        self.assertEqual(im.getpixel((203,95)),(255,255,255))
        answer={"cells":{"B2":{"clear":False,"text":""},"A2":self.answer}}
        with patch.object(translate_ui,"_exchange",side_effect=[None,None,answer]) as cache, \
                patch.object(c.harness,"console_call",return_value=answer) as api:
            for hit in (False,True):
                values,cached=table.external(keys,data,"vision","private-key",self.stop,agreed=True)
                self.assertEqual(cached,hit)
                self.assertEqual(values,{"A2":"Name","B2":None})
            self.assertEqual([x.args[0] for x in cache.call_args_list],[b"GET",b"PUT",b"GET"])
            self.assertNotIn("private-key",str(cache.call_args_list))
            api.assert_called_once()
            self.assertEqual(base64.b64decode(api.call_args.args[1]),data)
            self.assertEqual(api.call_args.kwargs,{"table":True})
        with patch("http.client.HTTPSConnection") as con:
            response=con.return_value.getresponse.return_value
            response.status=200
            response.read.return_value=json.dumps({"choices":[{"finish_reason":"stop","message":{
                "role":"assistant","content":json.dumps(answer)}}]}).encode()
            c.harness.console_request("fake","vision",b"YWJj",table=True)
            msgs=json.loads(con.return_value.request.call_args.args[2])["messages"]
            self.assertEqual(msgs[0]["content"],c.harness.TABLE_SYSTEM)
            self.assertEqual(msgs[1]["content"][0]["image_url"]["url"],"data:image/png;base64,YWJj")

    def test_table_rejections_and_stop(self):
        with self.assertRaises(c.harness.Failure):
            c.harness._read('{"A2":"one","A2":"two"}')
        with patch.object(translate_ui,"_exchange",return_value=None) as cache,patch.object(c.harness,"console_call") as api:
            with self.assertRaises(c.harness.Failure):
                table.external(["A2"],b"abc","vision","key",self.stop)
            cache.assert_not_called()
            for wrong in ({},{"Z4":self.answer},{"A2":self.answer,"B2":self.answer},
                          {"A2":{"clear":False,"text":"42"}},{"A2":dict(self.answer,extra=True)}):
                api.return_value={"cells":wrong}
                with self.assertRaises(c.harness.Failure):
                    table.external(["A2"],b"abc","vision","key",self.stop,agreed=True)
            self.stop.set()
            with self.assertRaises(c.harness.Failure):
                table.external(["A2"],b"abc","vision","key",self.stop,agreed=True)
            self.assertEqual([x.args[0] for x in cache.call_args_list],[b"GET"]*5)
        self.assertEqual(table.assess("0.034","0.34"),"核对数字")
        self.assertEqual(table.assess("abc"," =SUM(A:A)"),"手动核对")
        boxes={f"A{i}":(0,0,150,60) for i in range(2,29)}
        self.assertEqual([len(k) for k,_ in table.sheets(self.im,boxes)],[12,12,3])

    def test_table_window(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        editor=c.tk.Text(ui.root)
        values={"A2":"Narne","B2":"0.034","C2":"?"}
        def select(k):
            review.active=k
            editor.delete("1.0","end")
            editor.insert("1.0",values[k])
        review=SimpleNamespace(ui=ui,editor=editor,source={"image":self.im},commit=Mock(return_value=True),
            cells={k:(SimpleNamespace(value=v),1) for k,v in values.items()},pending=["B2"],
            bounds=lambda *_:(0,0,150,60),select=select)
        dlg=table.present(review)
        def children(root):
            for w in root.winfo_children():
                yield w
                yield from children(w)
        all_widgets=list(children(dlg))
        buttons={w.cget("text"):w for w in all_widgets if isinstance(w,(c.ttk.Button,c.ttk.Checkbutton))}
        tree=next(w for w in all_widgets if isinstance(w,c.ttk.Treeview))
        model=next(w for w in all_widgets if isinstance(w,c.ttk.Entry))
        model.insert(0,"vision")
        with patch.object(table.messagebox,"askyesno",return_value=False),patch.object(table,"external") as api:
            buttons["AI 复核…"].invoke()
            api.assert_not_called()
        def wait():
            end=time.monotonic()+4
            while buttons["本机复读"].instate(["disabled"]) and time.monotonic()<end:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(buttons["本机复读"].instate(["disabled"]))
        with patch.object(c,"local",side_effect=[("Name",""),("0.34",""),c.harness.Failure("blank")]):
            buttons["本机复读"].invoke()
            wait()
        self.assertEqual(tree.get_children(),("A2","B2","C2"))
        tree.selection_set("B2")
        ui.root.update()
        self.assertTrue(buttons["采用此格文字"].instate(["disabled"]))
        manual=next(w for w in all_widgets if isinstance(w,c.tk.Text))
        self.assertEqual(manual.get("1.0","end-1c"),"0.034")
        buttons["写入此格"].invoke()
        self.assertIn("B2",tree.get_children())
        tree.selection_set("C2")
        ui.root.update()
        manual.delete("1.0","end")
        manual.insert("1.0","0012.50")
        buttons["写入此格"].invoke()
        self.assertEqual(editor.get("1.0","end-1c"),"0012.50")
        self.assertNotIn("C2",tree.get_children())
        tree.selection_set("A2")
        ui.root.update()
        buttons["采用此格文字"].invoke()
        self.assertEqual(editor.get("1.0","end-1c"),"Name")
        buttons["只核对标黄格"].invoke()
        self.assertFalse(tree.get_children())
        with patch.object(table,"confirm",return_value="dummy"),patch.object(table,"external",return_value=({"B2":"0.34"},True)) as api:
            buttons["AI 复核…"].invoke()
            wait()
            self.assertEqual(api.call_args.args[0],["B2"])
        tree.selection_set("B2")
        ui.root.update()
        buttons["回原表核对"].invoke()
        self.assertEqual(review.active,"B2")
        self.assertEqual(editor.get("1.0","end-1c"),"0.034")
