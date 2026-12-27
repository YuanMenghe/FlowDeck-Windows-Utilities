"""No real configuration or requests. Test the consent boundary for fast save."""
import tempfile,unittest
from pathlib import Path
from unittest.mock import patch,Mock
from notes_ui import Window,sy,publish

class SelectionEditor(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.ui=Window()
        self.ui.root.withdraw()
        self.addCleanup(lambda: self.ui.close() if not self.ui.root.tk.call("info","commands",".")=="" else None)
        self.ui.start("edit_selection","Hello 12.5%\r\n甲组 甲组".encode())
        self.source,self.draft=[b for b in self.ui.main.winfo_children() if isinstance(b,tk.Text)]
        self.buttons={b.cget("text"):b for b in self.ui.buttons}
        self.query=self.buttons["查找下一个"].master.winfo_children()[0]

    def test_search_cancel(self):
        self.query.insert(0,"甲组")
        for pos in ("2.0","2.3","2.0"):
            self.buttons["查找下一个"].invoke()
            self.assertEqual(self.draft.index("sel.first"),pos)
        self.draft.insert("end","changed")
        self.buttons["取消"].invoke()
        self.assertFalse(hasattr(self.ui,"replacement"))

    def test_ai_edit_validation(self):
        import translate_ui as tr,threading
        review=Mock(return_value=False)
        stop=threading.Event()
        def run(kind="校对"):
            return tr._edit_text("A 5% B 10%",kind,"api.openai.com","fixture","fake-key",stop,review)
        def answer(value):return dict(blocks=[dict(id="selection",text=value)])
        with patch.object(tr,"_exchange",return_value=None) as cache,patch.object(tr.harness,"console_call") as send:
            with self.assertRaises(tr.harness.Failure):run()
            send.assert_not_called()
            review.return_value=True
            for bad in ("A 10% B 5%","A 5% B 12%","A 5%\nB 10%"):
                send.return_value=answer(bad)
                with self.assertRaises(tr.harness.Failure):run()
            self.assertTrue(all(c.args[0]==b"GET" for c in cache.call_args_list))
            send.return_value=answer("A 5%, B 10%")
            self.assertEqual(run("改写"),("A 5%, B 10%",False))
            self.assertTrue(send.call_args.kwargs["openai"])
            self.assertEqual(send.call_args.kwargs["edit"],"改写")
            self.assertEqual(cache.call_args.args[0],b"PUT")
            self.assertNotIn("fake-key",repr(cache.call_args_list))
            self.assertNotEqual(cache.call_args_list[0].args[1],cache.call_args.args[1])
            cache.return_value=send.return_value
            send.reset_mock()
            review.reset_mock()
            self.assertEqual(run("改写"),("A 5%, B 10%",True))
            stop.set()
            with self.assertRaises(tr.harness.Failure):run()
            send.assert_not_called()
            review.assert_not_called()

    def test_ai_preview(self):
        import translate_ui as tr,time,tkinter as tk
        def visit():
            win=next(w for w in self.ui.root.winfo_children() if isinstance(w,tk.Toplevel))
            box=win.winfo_children()[0]
            fields=[w for w in box.winfo_children() if w.winfo_class()=="TEntry"]
            fields[0].insert(0,"fixture")
            fields[1].insert(0,"fake-key")
            box.winfo_children()[-1].winfo_children()[-1].invoke()
        with patch.object(tr,"_exchange",return_value=None),patch.object(tr,"_preview_window",return_value=True) as review,patch.object(tr.harness,"console_call") as send:
            for manual in (False,True):
                self.draft.replace("1.0","end-1c","draft 12%")
                send.return_value=dict(blocks=[dict(id="selection",text="Draft 12%")])
                self.ui.root.after(50,visit)
                self.buttons["AI 校对 / 改写"].invoke()
                if manual:self.draft.insert("end","!")
                until=time.monotonic()+5
                while self.ui.busy:
                    self.ui.root.update()
                    self.assertLess(time.monotonic(),until)
                    time.sleep(.01)
                self.assertEqual(self.draft.get("1.0","end-1c"),"draft 12%!" if manual else "Draft 12%",self.ui.msg.get())
                self.assertEqual(review.call_args.args[-1][0]["text"],"draft 12%")
                self.assertFalse(hasattr(self.ui,"replacement"))

    def test_confirm_only(self):
        self.buttons["确认替换"].invoke()
        self.assertFalse(hasattr(self.ui,"replacement"))
        self.draft.delete("1.0","end")
        self.buttons["确认替换"].invoke()
        self.assertFalse(hasattr(self.ui,"replacement"))
        self.buttons["恢复原文"].invoke()
        self.assertEqual(self.draft.get("1.0","end-1c"),self.source.get("1.0","end-1c"))
        self.draft.insert("end","😃")
        self.buttons["确认替换"].invoke()
        self.assertEqual(self.ui.replacement,"Hello 12.5%\n甲组 甲组😃")

    def test_translate_preview(self):
        import local_translate
        self.ui.run=lambda task,done:done(task())
        with patch.object(local_translate,"translate",return_value=[{"id":"selection","text":"译文 12.5%"}]) as model:
            self.buttons["译为中文"].invoke()
            blocks,target,_=model.call_args.args
            self.assertEqual(blocks,[dict(id="selection",text="Hello 12.5%\n甲组 甲组")])
            self.assertEqual(target,"zh")
        self.assertEqual(self.draft.get("1.0","end-1c"),"译文 12.5%")
        self.assertFalse(hasattr(self.ui,"replacement"))

class NoteActions(unittest.TestCase):
    def setUp(self):
        self.ui=Window()
        self.ui.root.withdraw()
        self.addCleanup(self.ui.close)
        self.ui.run=lambda task,done:done(task())
        self.client=sy.Client("http://localhost","placeholder","20261217123456-abcdefg",quick=True)
        self.client.save=Mock(return_value={"id":"test"})
        self.client.save_image_bytes=Mock(return_value={"id":"test"})
        self.enterContext(patch.object(sy.Client,"from_config",return_value=self.client))
    def test_consent(self):
        self.ui.start("text",b"source")
        self.client.save.assert_not_called()
        self.client.quick=False
        self.ui.start("quick_text",b"source")
        self.client.save.assert_not_called()
        self.client.quick=True
        self.ui.start("quick_text",b"source")
        self.client.save.assert_called_once_with(text="source")
    def test_image(self):
        from io import BytesIO
        from PIL import Image
        source=BytesIO()
        Image.new("RGB",(24,16),"teal").save(source,"PNG")
        data=source.getvalue()
        self.ui.start("quick_image",data)
        self.client.save_image_bytes.assert_called_once_with(data)

    def test_collection_auto_close_is_cancelled_on_page_change_and_close(self):
        root=self.ui.root
        pending=lambda:set(root.tk.call("after","info"))
        original=pending()
        self.ui.start("quick_text",b"source")
        self.assertEqual(len(pending()-original),1)
        self.ui.page("另一个页面")
        self.assertEqual(pending(),original)
        self.ui.start("text",b"source")
        self.ui.buttons[0].invoke()
        self.assertEqual(len(pending()-original),1)
        with patch.object(root,"destroy") as destroy:
            self.ui.buttons[0].invoke()
            destroy.assert_called_once()
            self.assertEqual(pending(),original)

    def test_auto_close_still_runs_on_success(self):
        root=self.ui.root
        with patch.object(root,"destroy") as destroy:
            self.ui._schedule_auto_close(0)
            root.update()
            destroy.assert_called_once()
            self.assertIsNone(self.ui._auto_close)
    def test_isolated_settings(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(sy,"config_path",return_value=Path(tmp)/"dummy"):
            sy.configure("http://localhost","dummy",self.client.notebook,quick=True)
            self.assertTrue(sy.load_config()["quick"])
            sy.execute(dict(action="set_notebook",notebook="20261217123456-1234567"))
            self.assertFalse(sy.load_config().get("quick",False))
    def test_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/"分享.html"
            publish(a,"first")
            with self.assertRaises(FileExistsError):publish(a,"second")
            self.assertEqual(a.read_text(),"first")
            with self.assertRaises(sy.Error):publish(a.with_suffix(".exe"),"anything")
    def test_identical_short_labels(self):
        from tkinter import ttk
        books=[dict(name="收集箱",id=key+"-abcdef1") for key in ("20261217123456","20261218123456")]
        self.ui.select("http://localhost","placeholder",books,books[1]["id"])
        box=next(w for w in self.ui.main.winfo_children() if isinstance(w,ttk.Combobox))
        self.assertEqual(box.current(),1)
        for index,b in enumerate(books):
            box.current(index)
            self.assertIn(b["id"],box.get())

    def test_change_destination_requires_new_consent(self):
        from tkinter import ttk
        books=[dict(name="First",id=self.client.notebook),dict(name="Second",id="20261217123456-fedcba9")]
        self.ui.select("http://localhost","placeholder",books,self.client.notebook,True)
        widgets=self.ui.main.winfo_children()
        box=next(w for w in widgets if isinstance(w,ttk.Combobox))
        quick=next(w for w in widgets if isinstance(w,ttk.Checkbutton))
        self.assertTrue(quick.instate(["selected"]))
        box.current(1)
        box.event_generate("<<ComboboxSelected>>")
        self.ui.root.update()
        self.assertFalse(quick.instate(["selected"]))
    def test_picker_stale_results(self):
        from tkinter import ttk,Listbox
        from notes_ui import messagebox
        chosen=Mock()
        pending=[]
        self.ui.run=lambda task,done:pending.append(done)
        self.ui.pick(self.client,chosen,"选择文档")
        widgets=self.ui.main.winfo_children()
        entry=next(w for w in widgets if isinstance(w,ttk.Entry))
        listing=next(w for w in widgets if isinstance(w,Listbox))
        docs=[dict(id="20261217123456-"+key,book=name,notebook=self.client.notebook,
                   path="/同名",title="同名") for key,name in [("abcdef1","工作"),("abcdef2","个人")]]
        self.ui.buttons[0].invoke()
        entry.insert(0,"同名")
        pending.pop()(docs)
        self.assertEqual(listing.size(),0)
        self.ui.buttons[0].invoke()
        pending.pop()(docs)
        self.assertIn("工作",listing.get(0))
        self.assertIn("abcdef2",listing.get(1))
        listing.selection_set(1)
        with patch.object(messagebox,"askokcancel",return_value=False) as confirm:
            self.ui.buttons[1].invoke()
            self.assertIn(docs[1]["id"],confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs["default"],"cancel")
            entry.delete(0,"end")
            self.assertEqual(listing.size(),0)
            self.ui.buttons[1].invoke()
            confirm.assert_called_once()
            chosen.assert_not_called()

    def test_export_theme_and_recent(self):
        from tkinter import ttk,Listbox
        from notes_ui import messagebox,filedialog
        key="20261217123456-test123"
        row=dict(id=key,path="/合成笔记",title="合成笔记",notebook=self.client.notebook)
        self.client.notebooks=Mock(return_value=[dict(id=self.client.notebook,name="Book")])
        self.client.search=Mock(return_value=[row])
        self.client.export_selected=Mock(return_value=dict(title=row["title"],markdown="## 测试"))
        self.ui.export(self.client)
        widgets=self.ui.main.winfo_children()
        theme=next(w for frame in widgets for w in frame.winfo_children() if isinstance(w,ttk.Combobox))
        theme.set("深色")
        self.ui.buttons[0].invoke()
        self.client.search.assert_called_once_with("")
        results=next(w for w in widgets if isinstance(w,Listbox))
        results.selection_set(0)
        with tempfile.TemporaryDirectory() as tmp,patch.object(messagebox,"askokcancel",return_value=True),patch.object(filedialog,"asksaveasfilename",return_value=str(Path(tmp)/"分享.html")):
            self.ui.buttons[1].invoke()
            self.client.export_selected.assert_called_once_with(dict(row,book="Book"))
            self.assertFalse((Path(tmp)/"分享.html").exists())
            next(b for b in self.ui.buttons if b.cget("text")=="另存 HTML").invoke()
            self.client.export_selected.assert_called_once_with(dict(row,book="Book"))
            self.assertIn("color-scheme:dark",(Path(tmp)/"分享.html").read_text(encoding="utf8"))
