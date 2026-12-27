from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
import time
import unittest
import convert_ui
from notes_ui import Window


class Tests(unittest.TestCase):
    def setUp(self):
        import gc
        gc.collect()  # Dispose stale Tk callback cycles on the main thread.
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.enterContext(patch.dict(convert_ui.os.environ,LOCALAPPDATA=str(self.root)))
        self.ui=Window()
        self.ui.root.withdraw()
        self.addCleanup(self.cleanup_window)
        self.page=convert_ui.present(self.ui)

    def cleanup_window(self):
        import gc
        self.ui.root.destroy()
        self.page=self.ui=None
        gc.collect()

    def files(self):
        sources=[self.root/"甲.docx",self.root/"乙.docx"]
        with patch.object(convert_ui.filedialog,"askopenfilenames",return_value=sources):
            self.page.pick()
        self.page.plan(".md")
        self.assertEqual(len(self.page.paths),2)

    def wait(self):
        deadline=time.monotonic()+10
        while self.ui.busy and time.monotonic()<deadline:
            self.ui.root.update()
            time.sleep(.01)
        self.assertFalse(self.ui.busy)

    def test_unrecognized_pages_appear_as_completed_with_review(self):
        import convert_local
        source=self.root/"扫描件.pdf"
        source.write_bytes(b"synthetic source")
        self.page.files=[source]
        self.page.plan(".md")
        def worker(args,work,check,name,**kwargs):
            check()
            (work/"images").mkdir()
            Path(args[6]).write_text("## 第 2 页 · OCR 超时",encoding="utf8")
            (work/"ocr-review.json").write_text("[2, 7]",encoding="utf8")
        with patch.object(convert_local,"_run",worker),patch.object(convert_local,"_word_available",return_value=False):
            self.page.begin()
            self.wait()
        self.assertEqual(self.page.tree.set("0","status"),"需复核")
        self.assertEqual(self.page.review_notes[0],"第 2、7 页 OCR 未完成，已保留原图。")
        self.assertFalse(self.page.errors)
        self.assertIn(0,self.page.finished)
        self.assertIn("1 份需复核",self.ui.msg.get())
        self.page.tree.selection_set("0")
        self.page.detail()
        self.assertIn("第 2、7 页",self.ui.msg.get())
        self.assertTrue(self.page.to_notes.instate(["!disabled"]))
        self.assertEqual(source.read_bytes(),b"synthetic source")

    def test_table_rules_follow_sources(self):
        import tkinter as tk
        a,b=[self.root/folder/"同名.pdf" for folder in ("甲","乙")]
        for f in (a,b):
            f.parent.mkdir()
            f.touch()
        self.page.files=[a,b]
        self.page.plan(".xlsx")
        self.assertTrue(self.page.tables.winfo_manager())
        def edit(row,value,*,all_files=False,cancel=False):
            self.page.tree.selection_set(str(row))
            self.page.tables.invoke()
            dialog=next(w for w in self.ui.root.winfo_children() if isinstance(w,tk.Toplevel))
            body=dialog.winfo_children()[0]
            entry=next(w for w in body.winfo_children() if w.winfo_class()=="TEntry")
            boxes=[w for w in body.winfo_children() if w.winfo_class()=="TCheckbutton"]
            if boxes[0].instate(["selected"])!=(value is not None):boxes[0].invoke()
            if value is not None:
                entry.delete(0,"end")
                entry.insert(0,value)
            if all_files:boxes[1].invoke()
            buttons={w["text"]:w for w in body.winfo_children()[-1].winfo_children()}
            buttons["取消" if cancel else "应用"].invoke()
            if dialog.winfo_exists():
                self.assertEqual(value,"1")
                buttons["取消"].invoke()
        edit(0,"3，2、3",all_files=True)
        self.assertEqual(self.page.table_rules,{a:(2,3),b:(2,3)})
        edit(1,"1")
        edit(1,None,cancel=True)
        self.assertEqual(self.page.table_rules[b],(2,3))
        edit(1,None)
        self.page.plan(".docx")
        self.assertFalse(self.page.tables.winfo_manager())
        self.page.plan(".xlsx")
        calls=[]
        def worker(src,dst,cancel,new_tables=(),*,on_ready=None):
            calls.append((src,new_tables))
            if len(calls)==1:
                cancel.set()
                raise InterruptedError()
            if len(calls)==3:raise ValueError("页码超出范围")
            dst.touch()
        with patch.object(convert_ui,"convert",worker):
            for button in (self.page.start,self.page.start):
                button.invoke()
                self.wait()
            self.assertEqual(set(self.page.errors),{1})
            edit(1,"2")
            self.page.retry.invoke()
            self.wait()
        self.assertEqual(calls,[(a,(2,3)),(a,(2,3)),(b,None),(b,(2,))])
        self.assertEqual(set(self.page.finished),{0,1})
        with patch.object(convert_ui.filedialog,"askopenfilenames",return_value=[b]):
            self.page.pick()
        self.assertFalse(self.page.table_rules)

    def test_table_rules_open_review(self):
        from test_scan_table import GridTests
        fixture=GridTests()
        fixture.root=self.root
        source=fixture.grouped_sample(same=True)
        self.page.files=[source]
        self.page.plan(".xlsx")
        self.ui.run=lambda work,done:done(work())
        for rule in [(2,),None,(5,)]:
            self.page.table_rules[source]=rule
            self.page.review_table()
            self.addCleanup(self.ui.preview_dir.cleanup)
            labels=[w["text"] for row in self.ui.main.winfo_children() for w in row.winfo_children()
                    if w.winfo_class()=="TLabel"]
            if rule==(2,):
                self.assertTrue(any("2–3" in text and "手动断开" in text for text in labels))
            else:
                self.assertIn("仅保存各页原表",labels)
                if rule:self.assertIn("超出文档范围",self.ui.msg.get())

    def test_word_copy_dialog(self):
        self.page.files=[self.root/"样本.docx"]
        self.page.plan()
        target=str(self.root/"副本.docx")
        controls=[*self.ui.buttons,*self.page.formats.winfo_children(),self.page.to_notes]
        states=[b.instate(["disabled"]) for b in controls]
        with patch("tkinter.simpledialog.askstring",side_effect=[None,"temporary","temporary"]) as prompt, \
             patch.object(convert_ui.filedialog,"asksaveasfilename",side_effect=["",target]) as save, \
             patch("convert_local.word_copy",return_value=target) as copy:
            self.page.word_copy()
            save.assert_not_called()
            self.page.word_copy()
            copy.assert_not_called()
            self.page.word_copy()
            self.wait()
            self.assertTrue(prompt.call_args.kwargs["show"])
            copy.assert_called_once_with(self.page.files[0],target,"temporary",self.page.cancel)
        self.assertEqual(states,[b.instate(["disabled"]) for b in controls])
        self.assertIn(target,self.ui.msg.get())
        self.assertNotIn("temporary",self.ui.msg.get())

    def test_missing_components(self):
        with (
            patch("convert_local._builtin_mobi",return_value=False),
            patch("convert_local._calibre",return_value=None),
            patch("convert_local.shutil.which",return_value=None),
            patch("convert_local._word_available",return_value=True),
            patch("scan_local.ocr_command",return_value=([],None)),
        ):
            self.page.files=[self.root/"稿.docx"]
            self.page.plan(".mobi")
            self.assertFalse(self.page.paths)
            self.assertTrue(self.page.start.instate(["disabled"]))
            with patch.object(convert_ui.messagebox,"showinfo") as popup:
                self.page.check.invoke()
                msg=popup.call_args.args[1]
                self.assertIn("MOBI    未检测到 calibre",msg)
                self.assertIn("EPUB    可用",msg)
                self.assertIn("PDF    可用",msg)
            ready,report=convert_ui.preflight([self.root/"图.png"])
            self.assertEqual(ready,[".pdf"])
            self.assertIn("Tesseract",report)
            ready,report=convert_ui.preflight([self.root/"稿.docx",self.root/"书.epub"])
            self.assertFalse(ready)
            self.assertIn("不适用 EPUB",report)

    def test_pdf_alternative_route(self):
        from importlib.util import find_spec
        with patch("convert_local._word_available",return_value=False),patch("convert_local.shutil.which",return_value=None),patch("importlib.util.find_spec",side_effect=lambda name:True if name=="pymupdf" else find_spec(name)):
            ready,report=convert_ui.preflight([self.root/"稿.pdf"])
            self.assertIn(".md",ready)
            self.assertIn(".docx",ready)
            self.assertIn(".html",ready)
            self.assertIn(".epub",ready)
            self.assertIn("扫描页",report)
        with patch("convert_local.shutil.which",return_value=None),patch("importlib.util.find_spec",side_effect=lambda name:None if name=="pymupdf" else find_spec(name)):
            for word in (True,False):
                with patch("convert_local._word_available",return_value=word):
                    ready,report=convert_ui.preflight([self.root/"稿.pdf"])
                    for ext in (".docx",".md",".html",".epub"):
                        self.assertEqual(ext in ready,word)

    def naming_dialog(self):
        self.page.naming.invoke()
        dialog=next(w for w in self.ui.root.winfo_children() if isinstance(w,convert_ui.tk.Toplevel))
        def children(w):
            for widget in w.winfo_children():
                yield widget
                yield from children(widget)
        widgets=list(children(dialog))
        combo=next(w for w in widgets if isinstance(w,convert_ui.ttk.Combobox))
        buttons={w.cget("text"):w for w in widgets if isinstance(w,convert_ui.ttk.Button)}
        return combo,buttons

    def test_template_preview_and_validation(self):
        self.files()
        entry,buttons=self.naming_dialog()
        for bad in ("","../{原名}","CON","Lpt1.abc","a:b","{未定义}",r"C:\test","🗂"*128):
            entry.set(bad)
            self.assertTrue(buttons["应用"].instate(["disabled"]),bad)
        entry.set("{序号}-{目录}-{原名}-{格式}")
        self.assertTrue(buttons["应用"].instate(["!disabled"]))
        buttons["取消"].invoke()
        self.assertEqual(self.page.paths[0].name,"甲.md")
        entry,buttons=self.naming_dialog()
        entry.set("{序号}-{目录}-{原名}-{格式}")
        buttons["应用"].invoke()
        self.assertEqual(self.page.paths[0].name,f"01-{self.root.name}-甲-MD.md")
        self.assertFalse(any(p.exists() for p in self.page.paths))
        entry,buttons=self.naming_dialog()
        buttons["恢复原名"].invoke()
        buttons["应用"].invoke()
        self.assertEqual(self.page.paths[0].name,"甲.md")

    def test_numbered_retry_and_assets(self):
        from docx import Document
        from urllib.parse import unquote
        self.files()
        originals=[]
        from PIL import Image
        fixture=self.root/"synthetic.png"
        Image.new("RGB",(32,32),"teal").save(fixture)
        for path in self.page.files:
            doc=Document()
            doc.add_paragraph("数据 12.5%")
            doc.add_picture(str(fixture))
            doc.save(path)
            originals.append(path.read_bytes())
        entry,buttons=self.naming_dialog()
        entry.set("{序号} 报告-{原名}")
        buttons["应用"].invoke()
        conflict=self.page.paths[1]
        conflict.write_text("已有内容",encoding="utf8")
        self.page.start.invoke()
        self.wait()
        self.assertEqual(set(self.page.errors),{1})
        first=self.page.paths[0].stat().st_mtime_ns
        (self.root/"02 报告-乙 (2)_assets").mkdir()
        self.page.retry.invoke()
        self.wait()
        self.assertFalse(self.page.errors)
        self.assertEqual(self.page.paths[1].name,"02 报告-乙 (3).md")
        self.assertEqual(self.page.paths[0].stat().st_mtime_ns,first)
        self.assertEqual(conflict.read_text(encoding="utf8"),"已有内容")
        for output in self.page.paths:
            text=output.read_text(encoding="utf8")
            self.assertIn("12.5%",text)
            image,=(self.root/(output.stem+"_assets")).rglob("*.png")
            self.assertIn(image.relative_to(self.root).as_posix(),unquote(text))
        self.assertEqual([f.read_bytes() for f in self.page.files],originals)
        entry,buttons=self.naming_dialog()
        entry.set("重新编号-{序号}")
        with patch.object(convert_ui.messagebox,"askyesno",return_value=False):
            buttons["应用"].invoke()
        buttons["取消"].invoke()
        self.assertEqual(self.page.tree.set("1","status"),"完成")

    def test_names(self):
        (self.root/"甲_assets").mkdir()
        (self.root/"甲 (2).md").touch()
        self.files()
        self.assertEqual(self.page.paths[0].name,"甲 (3).md")
        self.assertEqual(self.page.paths[1].name,"乙.md")

    def test_pandoc(self):
        from docx import Document
        self.files()
        for source in self.page.files:
            doc=Document()
            doc.add_paragraph("离线转换 12.5%")
            doc.save(source)
        self.page.start.invoke()
        self.wait()
        self.assertIn("完成 2 份",self.ui.msg.get())
        with patch.object(convert_ui.result_note,"present") as present:
            self.page.to_notes.invoke()
            present.assert_not_called()
            self.page.tree.selection_set("1")
            self.page.detail()
            self.page.to_notes.invoke()
            self.assertEqual(present.call_args.args[1].output.path,self.page.paths[1])
            self.assertEqual(present.call_args.args[1].source.path,self.page.files[1])
        for path in self.page.paths:
            self.assertIn("12.5%",path.read_text(encoding="utf-8"))

    def test_replaced_at_publish_keeps_original_and_retries(self):
        import convert_local
        from docx import Document
        self.files()
        for path in self.page.files:
            doc=Document()
            doc.add_paragraph("本机转换 12.50%")
            doc.save(path)
        originals=[p.read_bytes() for p in self.page.files]
        first,second=self.page.paths
        publish=convert_local._publish
        def replace(src,dst):
            publish(src,dst)
            if dst==first:
                other=self.root/"unrelated.md"
                other.write_bytes(b"x"*dst.stat().st_size)
                convert_ui.os.utime(other,ns=(dst.stat().st_atime_ns,dst.stat().st_mtime_ns))
                other.replace(dst)
        with patch.object(convert_local,"_publish",replace):
            self.page.begin()
            self.wait()
        self.assertIn("已被替换",self.page.errors[0])
        self.assertNotIn(0,self.page.finished)
        saved=first.read_bytes()
        self.assertEqual(saved,b"x"*len(saved))
        completed=self.page.finished[1]
        self.assertEqual(convert_ui.result_note.checked(completed.output),second.read_bytes())
        self.page.retry_failed()
        self.wait()
        self.assertFalse(self.page.errors)
        self.assertIs(self.page.finished[1],completed)
        self.assertEqual(first.read_bytes(),saved)
        self.assertEqual(self.page.paths[0].name,"甲 (2).md")
        self.assertIn("12.50%",convert_ui.result_note.checked(self.page.finished[0].output).decode())
        self.assertEqual([p.read_bytes() for p in self.page.files],originals)

    def test_replaced_output_before_poll_is_not_archived(self):
        import threading
        self.files()
        for source in self.page.files:source.write_bytes(b"original")
        second=threading.Event()
        first=self.page.paths[0]
        def worker(src,dst,cancel,*,on_ready=None):
            dst.write_bytes(b"converted")
            on_ready(convert_ui.source_version(dst))
            if dst!=first:second.set()
        # Simulate the output being replaced before Tk consumes its queue.
        with patch.object(convert_ui,"convert",worker),patch.object(self.page,"poll"):
            self.page.begin()
            self.assertTrue(second.wait(5))
            other=self.root/"different.md"
            other.write_bytes(b"unrelated")
            other.replace(first)
        self.page.poll()
        self.wait()
        notes=convert_ui.result_note
        with self.assertRaisesRegex(notes.sy.Error,"变化"):
            notes.checked(self.page.finished[0].output)
        self.assertEqual(notes.checked(self.page.finished[1].output),b"converted")
        self.assertEqual(first.read_bytes(),b"unrelated")

    def test_batch_source_replaced_while_waiting(self):
        self.files()
        a,b=self.page.files
        a.write_bytes(b"one")
        b.write_bytes(b"two")
        def worker(src,dst,cancel,*,on_ready=None):
            dst.write_bytes(src.read_bytes())
            on_ready(convert_ui.source_version(dst))
            if src==a:
                alternate=self.root/"replacement.docx"
                alternate.write_bytes(b"new")
                convert_ui.os.utime(alternate,ns=(b.stat().st_atime_ns,b.stat().st_mtime_ns))
                alternate.replace(b)
        with patch.object(convert_ui,"convert",worker):
            self.page.start.invoke()
            self.wait()
            self.assertEqual(self.page.paths[0].read_bytes(),b"one")
            self.assertFalse(self.page.paths[1].exists())
            self.assertIn("源文件已变化",self.page.errors[1])
            self.page.retry.invoke()
            self.wait()
            self.assertEqual(self.page.paths[1].read_bytes(),b"new")
            self.assertFalse(self.page.errors)

    def test_mixed(self):
        self.files()
        def worker(src,dst,cancel,*,on_ready=None):
            if src.stem=="甲":
                raise ValueError("模拟失败")
            dst.touch()
        with patch.object(convert_ui,"convert",worker):
            self.page.start.invoke()
            self.wait()
        self.assertIn("完成 1 份",self.ui.msg.get())
        self.assertIn("失败 1 份",self.ui.msg.get())
        self.assertTrue(self.page.paths[1].exists())
        self.page.tree.selection_set("0")
        self.page.detail()
        self.assertEqual(self.ui.msg.get(),"模拟失败")
        self.page.paths[0].write_bytes(b"occupied")
        calls=[]
        def retry(src,dst,cancel,*,on_ready=None):
            calls.append(src)
            dst.touch(exist_ok=False)
        with patch.object(convert_ui,"convert",retry):
            self.page.retry.invoke()
            self.wait()
        self.assertEqual(calls,[self.page.files[0]])
        self.assertEqual(self.page.paths[0].name,"甲 (2).md")
        self.assertEqual((self.root/"甲.md").read_bytes(),b"occupied")
        self.assertEqual(self.page.errors,{})
        self.assertTrue(self.page.retry.instate(["disabled"]))
        self.assertEqual(self.page.tree.set("1","status"),"完成")

    def test_locations(self):
        self.files()
        self.page.where.set("子目录")
        self.page.change_output()
        self.assertEqual(convert_ui.load_output(),("子目录",""))
        sub=self.root/convert_ui.SUBFOLDER
        self.assertFalse(sub.exists())
        with patch.object(convert_ui,"convert",lambda src,dst,cancel,on_ready:dst.touch()):
            self.page.start.invoke()
            self.wait()
        self.assertTrue((sub/"甲.md").exists())
        folder=self.root/"custom"
        folder.mkdir()
        with patch.object(convert_ui.filedialog,"askdirectory",return_value=str(folder)):
            self.page.choose_folder()
        self.assertEqual(convert_ui.load_output(),("自定义",str(folder)))
        self.assertEqual(self.page.paths[0],folder/"甲.md")
        with patch.object(convert_ui.filedialog,"askdirectory",return_value=""):
            self.page.choose_folder()
        self.assertEqual(self.page.paths[0],folder/"甲.md")
        folder.rmdir()
        self.page.plan(".md")
        self.assertFalse(self.page.paths)
        self.assertTrue(self.page.start.instate(["disabled"]))
        self.page.where.set("原目录")
        self.page.change_output()
        self.assertEqual(convert_ui.load_output(),("原目录",""))
        self.assertEqual(self.page.paths[0],self.root/"甲.md")

    def test_one_failure(self):
        self.files()
        with patch.object(convert_ui,"convert",side_effect=ValueError("busy")):
            self.page.start.invoke()
            self.wait()
        with patch.object(convert_ui,"convert") as redo,patch.object(self.page.tree,"identify_row",return_value="1"):
            self.page.retry_one(unittest.mock.Mock(y=50))
            self.wait()
            self.assertEqual(redo.call_count,1)
            self.assertEqual(redo.call_args.args[0],self.page.files[1])
        self.assertEqual(self.page.errors,{0:"busy"})
        self.assertTrue(self.page.retry.instate(["!disabled"]))

    def test_same_name_merged_folder(self):
        files=[self.root/n/"报告.docx" for n in ("a","b")]
        (self.root/"报告_assets").mkdir()
        paths=convert_ui.targets(files,".md","自定义",str(self.root))
        self.assertEqual([p.name for p in paths],["报告 (2).md","报告 (3).md"])

    def test_continue_only_cancelled(self):
        self.files()
        self.page.pattern="{序号} {原名}"
        self.page.plan(".md")
        def worker(src,dst,cancel,*,on_ready=None):
            dst.touch()
            cancel.set()
        with patch.object(convert_ui,"convert",worker):
            self.page.start.invoke()
            self.wait()
        self.assertTrue(self.page.start.instate(["!disabled"]))
        self.assertTrue(self.page.retry.instate(["disabled"]))
        with patch.object(convert_ui,"convert") as redo:
            self.page.start.invoke()
            self.wait()
            self.assertEqual(redo.call_count,1)
            self.assertEqual(redo.call_args.args[0],self.page.files[1])
            self.assertEqual(redo.call_args.args[1].name,"02 乙.md")
        self.assertIn("完成 2 份",self.ui.msg.get())

    def test_cancel(self):
        self.files()
        def worker(src,dst,cancel,*,on_ready=None):
            cancel.wait(4)
            raise InterruptedError()
        with patch.object(convert_ui,"convert",worker):
            self.page.start.invoke()
            self.page.stop.invoke()
            self.wait()
        self.assertIn("取消 2 份",self.ui.msg.get())
        self.assertTrue(all(not p.exists() for p in self.page.paths))


if __name__=="__main__":
    unittest.main()
