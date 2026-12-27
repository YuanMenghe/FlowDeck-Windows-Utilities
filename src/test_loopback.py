"""No production endpoint, keys or user documents are needed."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import harness
import translate_ui as ui


class Loopback(unittest.TestCase):
    def setUp(self):
        # Collect stale Tk callbacks on their owner thread before the HTTP
        # worker starts allocating objects for local inference.
        import gc
        gc.collect()
        self.addCleanup(gc.collect)
        self.requests = []
        self.status = 200
        self.compute = lambda blocks,target: [dict(b,text="有效率为 12.5%。") for b in blocks]
        test=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                raw=self.rfile.read(int(self.headers["Content-Length"]))
                req=json.loads(raw)
                test.requests.append((self.path,dict(self.headers),req))
                self.send_response(test.status)
                if test.status==302:
                    self.send_header("Location","/never")
                self.end_headers()
                if test.status!=200:return
                content=req["messages"][1]["content"]
                if isinstance(content,list):
                    answer=test.vision
                else:
                    payload=json.loads(content)
                    answer=dict(blocks=test.compute(payload["blocks"],payload["target"]))
                message=dict(role="assistant",content=json.dumps(answer))
                self.wfile.write(json.dumps(dict(choices=[dict(message=message,finish_reason="stop")])).encode())
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join,2)
        self.addCleanup(server.shutdown)
        self.model=f"{server.server_port}:sample:small"
        self.blocks=[dict(id="b1",text="The response rate was 12.5%.")]

    def call(self):
        return harness.translate(self.blocks,"zh",self.model,provider="loopback")

    def test_route(self):
        with patch.dict(os.environ,OPENAI_API_KEY="fixture-key",OPENCODE_API_KEY="fixture-key",
                        HTTP_PROXY="http://127.0.0.1:1"):
            self.assertEqual(self.call()[0]["text"],"有效率为 12.5%。")
        [(path,headers,body)]=self.requests
        self.assertEqual(path,"/v1/chat/completions")
        self.assertNotIn("authorization",str(headers).lower())
        self.assertNotIn("fixture-key",str(self.requests))
        self.assertEqual(set(body),{"model","messages","stream"})
        self.assertEqual(body["model"],"sample:small")
        self.assertEqual(json.loads(body["messages"][1]["content"])["blocks"],self.blocks)

    def test_reject(self):
        for value in ["80:name","65536:name","1234:sk-abc","1234:http://other","name","1234:"]:
            with self.assertRaises(harness.Failure):harness.local_model(value)
        self.status=302
        with self.assertRaisesRegex(harness.Failure,"302"):self.call()
        self.assertEqual(len(self.requests),1)
        self.status=200
        self.compute=lambda blocks,target:[dict(id="b1",text="13.5%")]
        with self.assertRaisesRegex(harness.Failure,"数字"):self.call()
        self.assertEqual(len(self.requests),2)

    def test_vision(self):
        import cell_review as c,table_review as t,base64,io
        from PIL import Image
        image=Image.new("RGB",(60,30),"white")
        buf=io.BytesIO()
        image.save(buf,format="PNG")
        data=buf.getvalue()
        stop=threading.Event()
        args=(self.model,c.LOCAL,stop)
        with patch.object(ui,"_exchange",return_value=None) as cache,patch.object(
                harness,"console_call",side_effect=AssertionError),patch.dict(os.environ,OPENCODE_API_KEY="fixture-key"):
            self.vision=dict(clear=True,text="12.5%")
            self.assertEqual(c.external(image,*args,agreed=True)[0],"12.5%")
            self.vision=dict(cells={"A1":self.vision})
            self.assertEqual(t.external(["A1"],data,*args,agreed=True)[0],{"A1":"12.5%"})
            self.vision=dict(issues=[])
            self.assertFalse(t.layout_call(data,*args,agreed=True)[0])
            for call in cache.call_args_list:
                meta=call.args[1]
                self.assertEqual((meta["provider"],meta["model"]),("loopback",self.model))
            cache.return_value=self.vision
            self.assertTrue(t.layout_call(data,*args,agreed=True)[1])
            stop.set()
            with self.assertRaises(harness.Failure):t.layout_call(data,*args,agreed=True)
        self.assertEqual(len(self.requests),3)
        for (_,headers,body),prompt in zip(self.requests,[harness.CELL_SYSTEM,harness.TABLE_SYSTEM,harness.LAYOUT_SYSTEM]):
            self.assertNotIn("authorization",str(headers).lower())
            self.assertEqual(body["messages"][0]["content"],prompt)
            [part]=body["messages"][1]["content"]
            self.assertEqual(part["image_url"]["url"],"data:image/png;base64,"+base64.b64encode(data).decode())

    def test_vision_consent(self):
        import cell_review as c, table_review as t
        with patch.object(c.simpledialog,"askstring",side_effect=AssertionError),patch.object(
                c.messagebox,"askyesno",return_value=False) as ask:
            self.assertIsNone(c.confirm_send(None,"A1",self.model,True))
            self.assertIn("127.0.0.1:",ask.call_args.args[1])
            ask.return_value=True
            self.assertIs(t.confirm(None,self.model,10,2,on_device=True),c.LOCAL)
            self.assertIn("10 格",ask.call_args.args[1])
            with self.assertRaises(harness.Failure):t.confirm(None,self.model,10,2)
            with self.assertRaises(harness.Failure):t.confirm(None,"vision",10,2,on_device=True)
        for options in [dict(key="secret"),dict(key="",table=True),dict(key="",openai=True)]:
            with self.assertRaises(harness.Failure):
                harness.console_request(model=self.model,payload=b"",loopback=True,cell=True,**options)
        self.assertFalse(self.requests)

    def test_overlay_review(self):
        import tkinter as tk
        from tkinter import ttk
        root=tk.Tk()
        root.withdraw()
        def widgets(w):
            for child in w.winfo_children():
                yield child
                yield from widgets(child)
        errors=[]
        def guard(fn):
            def run():
                try:fn()
                except Exception as exc:
                    errors.append(exc)
                    root.destroy()
            return run
        def click():
            controls=list(widgets(root))
            def button(title):
                return next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")==title)
            editor=next(w for w in controls if isinstance(w,ttk.Entry) and str(w.cget("textvariable")))
            model=next(w for w in controls if isinstance(w,ttk.Entry) and w!=editor)
            def edit(value):
                editor.delete(0,"end")
                editor.insert(0,value)
            edit("错 18.5%")
            button("应用译文").invoke()
            root.update_idletasks()
            self.assertTrue(root.winfo_exists())
            button("还原此行").invoke()
            model.insert(0,self.model)
            send=button("本机再译此行")
            send.invoke()
            self.assertFalse(self.requests)
            confirm.return_value=True
            send.invoke()
            def ready():
                if send.instate(["disabled"]):
                    root.after(40,guard(ready))
                    return
                self.assertEqual(editor.get(),"有效率为 12.5%。")
                edit("手改 12.5%")
                send.invoke()
                self.assertEqual(editor.get(),"有效率为 12.5%。")
                model.insert("end","2")
                send.invoke()
                edit("手动修订 12.5%")
                def finished():
                    if send.instate(["disabled"]):
                        root.after(40,guard(finished))
                        return
                    self.assertEqual(editor.get(),"手动修订 12.5%")
                    button("应用译文").invoke()
                root.after(40,guard(finished))
            root.after(40,guard(ready))
        root.after(80,guard(click))
        timeout=root.after(12000,root.destroy)
        root.bind("<Destroy>",lambda e:root.after_cancel(timeout) if e.widget is root else None,add="+")
        records={}
        def exchange(op,key,value=None):
            self.assertNotIn(self.blocks[0]["text"],str(key))
            token=json.dumps(key,sort_keys=True)
            if op==b"GET":return records.get(token)
            records[token]=value
        with patch.object(tk,"Tk",return_value=root),patch.object(ui.messagebox,"askyesno",return_value=False) as confirm,patch.object(ui,"_exchange",side_effect=exchange):
            out=ui.review_overlay([self.blocks[0]["text"],"keep"],["初稿 12.5%",None],"zh",shared=True)
        self.assertEqual(len(records),1)
        if errors:raise errors[0]
        self.assertEqual(out,["手动修订 12.5%",None])
        self.assertEqual(len(self.requests),2)
        self.assertEqual(json.loads(self.requests[0][2]["messages"][1]["content"])["blocks"],
                         [dict(id="line",text=self.blocks[0]["text"])])
        root=tk.Tk()
        root.withdraw()
        root.after(50,lambda:next(w for w in widgets(root) if isinstance(w,ttk.Button) and w.cget("text")=="取消").invoke())
        with patch.object(tk,"Tk",return_value=root):
            self.assertIsNone(ui.review_overlay(["测试"],["Test"],"en"))

    def test_document(self):
        self.document()

    def test_window(self):
        import notes_ui
        from docx import Document
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        window=notes_ui.Window()
        self.addCleanup(window.root.destroy)
        window.root.withdraw()
        src=tmp/"sample.docx"
        doc=Document()
        doc.add_paragraph("The response rate was 12.5%.")
        doc.save(src)
        window.selected=[src]
        ui.present(window)
        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)
        widgets=list(children(window.root))
        auth=next(w for w in widgets if isinstance(w,ui.ttk.Combobox) and "本机模型服务" in w["values"])
        self.assertEqual(auth.current(),0)
        auth.set("本机模型服务")
        auth.event_generate("<<ComboboxSelected>>")
        model=next(w for w in widgets if type(w) is ui.ttk.Entry and not w.get())
        model.insert(0,self.model)
        start=next(w for w in widgets if isinstance(w,ui.ttk.Button) and "保存位置" in w["text"])
        self.enterContext(patch.object(ui.filedialog,"asksaveasfilename",return_value=str(tmp/"out.docx")))
        consent=self.enterContext(patch.object(ui.messagebox,"askyesno",return_value=False))
        prompt=self.enterContext(patch.object(ui.simpledialog,"askstring"))
        start.invoke()
        self.assertIn("http://127.0.0.1:"+self.model.split(":")[0]+"/v1/chat/completions",consent.call_args.args[1])
        prompt.assert_not_called()
        self.assertFalse(self.requests)

    @unittest.skipUnless(os.environ.get("FLOWDECK_TEST_LOOPBACK_MODEL")=="1","needs the bundled translation models")
    def test_local_inference(self):
        import local_translate
        self.compute=lambda blocks,target:local_translate.translate(blocks,target,threading.Event())
        self.document()

    def document(self):
        from docx import Document
        with tempfile.TemporaryDirectory() as tmp,patch.object(ui,"_exchange",return_value=None) as cache:
            src=Path(tmp)/"private-fixture.docx"
            dst=Path(tmp)/"translated.docx"
            doc=Document()
            doc.add_paragraph().add_run(self.blocks[0]["text"]).bold=True
            doc.save(src)
            original=src.read_bytes()
            def run(agreed,review):
                return ui._process(src,dst,"loopback",self.model,"zh",threading.Event(),
                                   agreed=agreed,review=review)
            with self.assertRaises((ui.sy.Error,harness.Failure)):run(False,None)
            with self.assertRaises((ui.sy.Error,harness.Failure)):run(True,lambda *_:False)
            self.assertFalse(self.requests or dst.exists())
            self.assertEqual(run(True,lambda *_:True)["sent"],1)
            self.assertEqual(src.read_bytes(),original)
            self.assertNotIn("private-fixture",str(self.requests))
            result=Document(dst).paragraphs[0]
            self.assertTrue(result.runs[0].bold)
            self.assertIn("12.5%",result.text)
            self.assertRegex(result.text,"[一-鿿]")
            self.assertIn(self.model,str(cache.call_args_list))
            self.assertIn("loopback",str(cache.call_args_list))
            print("DOCX",result.text,flush=True)
