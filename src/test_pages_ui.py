"""Only synthetic layouts in temporary directories. No profile access."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest
import layout_ui as l

def existing_two_page_layout(test):
    """Supply the historical defaults to tests written for an existing layout."""
    decode = l.decode_layout
    rows = [[(name,name,name) for name in group] for group in l.DEFAULT]
    legacy = l.encode_layout(l.Pages(l.DEFAULT_PAGES),rows)
    patcher = patch.object(l,"decode_layout",side_effect=lambda data:decode(legacy if data is None else data))
    patcher.start()
    test.addCleanup(patcher.stop)


class StarterLayout(unittest.TestCase):
    def test_one_page_preserves_all_five_office_actions(self):
        pages, rows = l.decode_layout(None)
        self.assertEqual(pages, l.DEFAULT_PAGES[:1])
        self.assertEqual([entry[0] for entry in rows[1]],list(l.DEFAULT[1]+l.DEFAULT[2]))
        self.assertEqual(l.decode_layout(l.serialize(rows)), (pages, rows))


class Pages(unittest.TestCase):
    def setUp(self):
        existing_two_page_layout(self)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)/"layout.tsv"
        self.pages,self.groups = l.decode_layout(None)

    def test_gallery_cancel_empty_and_reopen(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.close=Mock()
        editor=l.Editor(ui,12,self.path,expected="PDF 工具")
        picker=editor.pick_icon()
        self.assertEqual([b.cget("text") for b in picker.buttons],list(l.BUILTIN))
        if Path(l.__file__).with_name("grid.png").exists():
            self.assertEqual(len(editor.grid.images),len(l.BUILTIN))
            for name,b in zip(l.BUILTIN,picker.buttons):
                self.assertEqual(str(b.cget("image")),str(editor.grid.images[name]))
        picker.destroy()
        self.assertEqual(editor.icon.get(),"PDF 工具")
        editor.grid.point(15)
        self.assertTrue(editor.gallery.instate(["disabled"]))
        self.assertIsNone(editor.pick_icon())
        editor.grid.point(0)
        self.assertFalse(editor.gallery.instate(["disabled"]))
        picker=editor.pick_icon()
        picker.buttons[-1].invoke()
        self.assertFalse(picker.winfo_exists())
        self.assertFalse(self.path.exists())
        self.assertEqual(editor.icon.get(),l.BUILTIN[-1])
        editor.commit()
        reopened=l.Editor(ui,12,self.path,expected="PDF 工具")
        self.assertEqual(reopened.items[0],("PDF 工具","PDF 工具",l.BUILTIN[-1]))

    def test_hover_drag_cross_page(self):
        import notes_ui
        self.groups[2].extend((f'local-{i:032x}',f'快捷项{i}','计算器') for i in range(13))
        raw=l.encode_layout(self.pages,self.groups)
        self.path.write_bytes(raw)
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.close=Mock()
        e=l.Editor(ui,12,self.path,expected="PDF 工具")
        ui.root.geometry("1100x700+30000+30000")
        ui.root.deiconify()
        ui.root.update()
        e.alias.delete(0,"end")
        e.alias.insert(0,"文档工具")
        e.icon.set("文档转换")
        def hover(page):
            e.grid.event_generate("<ButtonPress-1>",x=20,y=20)
            x,y,w,h=e.tabs.bbox(page)
            e.grid.event_generate("<B1-Motion>",x=e.tabs.winfo_rootx()-e.grid.winfo_rootx()+10,
                                  y=e.tabs.winfo_rooty()-e.grid.winfo_rooty()+y+h//2)
        def wait():
            done=l.tk.BooleanVar(master=ui.root)
            ui.root.after(500,lambda:done.set(True))
            ui.root.wait_variable(done)
        hover(2)
        self.assertIn("已满",ui.msg.get())
        e.cancel_drag(None)
        wait()
        self.assertEqual(e.grid.page,1)
        hover(0)
        wait()
        self.assertEqual(e.grid.rows,3)
        self.assertEqual(e.group,1)
        e.remove()
        e.grid.point(2)
        self.assertEqual(e.index,0)
        self.assertEqual(e.groups,self.groups)
        e.cancel_drag(None)
        self.assertEqual(e.grid.rows,4)
        self.assertEqual(e.tabs.curselection(),(1,))
        self.assertEqual(e.groups,self.groups)
        hover(0)
        wait()
        e.grid.event_generate("<ButtonRelease-1>",x=e.grid.winfo_width()-10,y=e.grid.winfo_height()-10)
        self.assertEqual((e.group,e.index),(0,11))
        self.assertEqual(e.items[11],("PDF 工具","文档工具","文档转换"))
        self.assertIsNone(e.groups[1][0])
        e.travel(-1)
        self.assertEqual((e.group,e.index),(1,0))
        self.assertEqual(e.groups,self.groups)
        e.alias.delete(0,"end")
        e.alias.insert(0,"文档工具")
        e.icon.set("文档转换")
        hover(2)
        wait()
        self.assertEqual(e.grid.page,2)
        x,y=e.grid.winfo_width()-15,e.grid.winfo_height()-15
        e.grid.event_generate("<B1-Motion>",x=x,y=y)
        self.assertIn("快捷项12",ui.msg.get())
        self.assertIn("交换",ui.msg.get())
        e.grid.event_generate("<ButtonRelease-1>",x=x,y=y)
        self.assertEqual((e.group,e.index),(2,15))
        self.assertEqual(e.items[15],("PDF 工具","文档工具","文档转换"))
        self.assertEqual(e.groups[1][0],self.groups[2][15])
        self.assertIsNone(e.grid.preview_page)
        self.assertEqual(self.path.read_bytes(),raw)
        e.travel(-1)
        self.assertEqual(e.groups,self.groups)
        e.travel(1)
        e.commit()
        self.assertEqual(l.decode_layout(self.path.read_bytes())[1],e.groups)

    def test_choose_slot_and_swap_full_page(self):
        import notes_ui
        self.pages.bindings.update({'explorer.exe':'files','winword.exe':'office'})
        self.groups[2].extend((f'local-{i:032x}',f'快捷项{i}','计算器') for i in range(13))
        raw=l.encode_layout(self.pages,self.groups)
        self.path.write_bytes(raw)
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.close=Mock()
        e=l.Editor(ui,12,self.path,expected='PDF 工具')
        e.alias.delete(0,'end')
        e.alias.insert(0,'文档工具')
        e.pick_icon().buttons[l.BUILTIN.index('文档转换')].invoke()
        e.dest.current(2)
        e.dest.event_generate('<<ComboboxSelected>>')
        self.assertEqual(len(e.spot['values']),17)
        self.assertFalse(e.apply())
        self.assertIn('已满',ui.msg.get())
        e.spot.current(16)
        e.spot.event_generate('<<ComboboxSelected>>')
        self.assertIn('快捷项12',ui.msg.get())
        self.assertIn('交换',ui.msg.get())
        self.assertTrue(e.apply())
        self.assertEqual((e.group,e.index),(2,15))
        self.assertEqual(e.groups[1][0],self.groups[2][15])
        self.assertEqual(e.items[15],('PDF 工具','文档工具','文档转换'))
        e.travel(-1)
        self.assertEqual(e.groups,self.groups)
        e.travel(1)
        self.assertEqual(e.items[15][0],'PDF 工具')
        self.assertEqual(self.path.read_bytes(),raw)
        e.commit()
        ui.close.assert_called_once()
        reopened=l.Editor(ui,12,self.path,expected='PDF 工具')
        self.assertEqual((reopened.group,reopened.index),(2,15))
        self.assertEqual(reopened.alias.get(),'文档工具')
        self.assertEqual(reopened.icon.get(),'文档转换')
        self.assertEqual(reopened.pages.bindings,self.pages.bindings)
        self.assertEqual(reopened.groups[0],self.groups[0])
        self.assertEqual(reopened.groups[1][0],self.groups[2][15])

    def test_choose_empty_slot(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.close=Mock()
        e=l.Editor(ui,12,self.path)
        e.dest.current(0)
        e.dest.event_generate('<<ComboboxSelected>>')
        self.assertEqual(len(e.spot['values']),13)
        e.spot.current(12)
        self.assertTrue(e.apply())
        self.assertEqual((e.group,e.index),(0,11))
        self.assertIsNone(e.groups[1][0])
        e.spot.current(8)
        self.assertFalse(e.keep_fields())
        self.assertTrue(e.apply())
        self.assertEqual(e.items[6][0],'防休眠')
        self.assertEqual(e.items[7][0],'PDF 工具')
        self.assertIsNone(l.at(e.items,11))
        e.commit()
        ui.close.assert_called_once()
        self.assertEqual(l.decode_layout(self.path.read_bytes())[1],e.groups)

    def test_batch_keeps_unsaved_fields_across_pages(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.close=Mock()
        editor=l.Editor(ui,12,self.path)
        def buttons(widget):
            for child in widget.winfo_children():
                if hasattr(child,"invoke") and "text" in child.keys():
                    yield child
                yield from buttons(child)
        button=next(b for b in buttons(ui.root) if b.cget("text")=="批量整理…")
        editor.alias.delete(0,"end")
        with patch.object(l,"Batch") as blocked:
            button.invoke()
            blocked.assert_not_called()
        editor.alias.insert(0,"我的文档")
        editor.icon.set("批量重命名")
        dialogs=[]
        batch=l.Batch
        with patch.object(l,"Batch",side_effect=lambda e: dialogs.append(batch(e))):
            button.invoke()
        dlg,=dialogs
        dlg.list.selection_set(dlg.keys.index((1,0)))
        dlg.commit(2)
        self.assertFalse(self.path.exists())
        editor.commit()
        ui.close.assert_called_once()
        reopened=l.Editor(ui,12,self.path,expected="PDF 工具")
        self.assertEqual(reopened.group,2)
        self.assertEqual(reopened.alias.get(),"我的文档")
        self.assertEqual(reopened.icon.get(),"批量重命名")
        self.assertEqual(reopened.groups[0],self.groups[0])
        self.assertIsNone(l.at(reopened.groups[1],0))
        self.assertEqual(reopened.groups[2][:-1],self.groups[2])

    def test_sparse_page_delete_reports_occupied_count(self):
        editor=object.__new__(l.Editor)
        editor.ui=Mock()
        editor.group=1
        editor.pages,editor.groups=self.pages,self.groups
        editor.groups[1]=[None]*15+[self.groups[1][0]]
        with patch.object(l.messagebox,"askyesno",return_value=False) as ask:
            editor.delete_page()
        self.assertIn("其中 1 个入口",ask.call_args.args[1])
        self.assertEqual(len(editor.items),16)

    def test_new_page_and_concurrent_action_edit(self):
        import notes_ui
        def editor():
            ui=notes_ui.Window()
            ui.root.withdraw()
            self.addCleanup(ui.root.destroy)
            ui.close=Mock()
            return l.Editor(ui,12,self.path,expected="PDF 工具")
        mover,artist=editor(),editor()
        with patch.object(l.simpledialog,"askstring",return_value="阅读"):
            mover.create_page()
        key=mover.pages[-1][0]
        mover.pages.bindings["reader.exe"]=key
        mover.switch(1)
        mover.dest.current(3)
        mover.positions()
        mover.spot.current(16)
        mover.commit()
        mover.ui.close.assert_called_once()
        artist.alias.delete(0,"end")
        artist.alias.insert(0,"阅读 PDF")
        artist.icon.set("批量重命名")
        artist.commit()
        artist.ui.close.assert_called_once()
        reopened=editor()
        self.assertEqual((reopened.group,reopened.index),(3,15))
        self.assertEqual(reopened.pages[-1],(key,"阅读"))
        self.assertEqual(reopened.pages.bindings,{"reader.exe":key})
        self.assertEqual(reopened.items[15],("PDF 工具","阅读 PDF","批量重命名"))
        self.assertEqual(reopened.groups[0],self.groups[0])

    def test_parallel_append_and_capacity(self):
        def add(prefix,n):
            extra=[(prefix+str(i),prefix+str(i)) for i in range(n)]
            pages=l.Pages(self.pages+extra,{prefix+".exe":extra[-1][0]})
            return l.encode_layout(pages,self.groups+[[] for _ in extra])
        a,b=add("a",5),add("b",5)
        pages,rows=l.decode_layout(l.merge_edits(None,a,b))
        self.assertEqual(len(pages),12)
        self.assertEqual([pages[2][0],pages[7][0]],["b0","a0"])
        self.assertEqual(pages.bindings,{"a.exe":"a4","b.exe":"b4"})
        self.assertEqual(rows[:3],self.groups)
        with self.assertRaisesRegex(ValueError,"超过 12"):
            l.merge_edits(None,add("a",6),b)
        self.path.write_bytes(b)
        extra,groups=l.decode_layout(add("a",6))
        with self.assertRaisesRegex(ValueError,"超过 12"):
            l.save(self.path,None,groups,extra,merge=True)
        self.assertEqual(self.path.read_bytes(),b)

    def test_same_new_ids_cannot_hide_reorder(self):
        added=[("read","阅读"),("write","撰写")]
        rows=self.groups+[[],[]]
        draft=l.encode_layout(self.pages+added,rows)
        reverse=l.encode_layout(self.pages+added[::-1],rows)
        with self.assertRaisesRegex(ValueError,"页面顺序"):
            l.merge_edits(None,draft,reverse)
        self.assertEqual(l.merge_edits(None,draft,draft),draft)
        changed=l.encode_layout(self.pages+[("read","修改"),added[1]],rows)
        with self.assertRaisesRegex(ValueError,"编号冲突"):
            l.merge_edits(None,draft,changed)

    def test_delete_page_conflict_and_unrelated_edits(self):
        deleted=l.encode_layout(self.pages[:1],self.groups[:2])
        for group in (0,1,2):
            pages,rows=l.decode_layout(None)
            action,_,icon=rows[group][0]
            rows[group][0]=(action,"新名字",icon)
            other=l.encode_layout(pages,rows)
            for a,b in ((deleted,other),(other,deleted)):
                if group==2:
                    with self.assertRaisesRegex(ValueError,"删除和修改"):
                        l.merge_edits(None,a,b)
                else:
                    p,g=l.decode_layout(l.merge_edits(None,a,b))
                    self.assertEqual(p,self.pages[:1])
                    self.assertEqual(g,rows[:2])
        self.pages.bindings["reader.exe"]="files"
        with self.assertRaisesRegex(ValueError,"删除和修改"):
            l.merge_edits(None,deleted,l.encode_layout(self.pages,self.groups))

    def test_two_editors_reordered_pages_and_bindings(self):
        import notes_ui
        editors=[]
        for slot in (12,28):
            ui=notes_ui.Window()
            ui.root.withdraw()
            self.addCleanup(ui.root.destroy)
            ui.close=Mock()
            editors.append(l.Editor(ui,slot,self.path))
        a,b=editors
        a.alias.delete(0,"end")
        a.alias.insert(0,"阅读 PDF")
        a.pages.bindings["winword.exe"]="office"
        a.shift_page(1)
        a.commit()
        b.pages.bindings["explorer.exe|*.txt"]="files"
        b.alias.delete(0,"end")
        b.alias.insert(0,"改文件名")
        b.commit()
        a.ui.close.assert_called_once()
        b.ui.close.assert_called_once()
        pages,groups=l.decode_layout(self.path.read_bytes())
        self.assertEqual([k for k,_ in pages],["files","office"])
        self.assertEqual(pages.bindings,{"winword.exe":"office","explorer.exe|*.txt":"files"})
        self.assertEqual(groups[1][0][1],"改文件名")
        self.assertEqual(groups[2][0][1],"阅读 PDF")
        self.assertEqual(groups[0],self.groups[0])

    def test_move_and_edit_same_action_across_reorder(self):
        import notes_ui
        def open_editor():
            ui=notes_ui.Window()
            ui.root.withdraw()
            self.addCleanup(ui.root.destroy)
            ui.close=Mock()
            return l.Editor(ui,12,self.path,expected="PDF 工具")
        mover,artist=open_editor(),open_editor()
        mover.dest.current(2)
        self.assertTrue(mover.apply())
        mover.shift_page(-1)
        mover.commit()
        mover.ui.close.assert_called_once()
        artist.alias.delete(0,"end")
        artist.alias.insert(0,"阅读 PDF")
        artist.icon.set("批量重命名")
        artist.commit()
        artist.ui.close.assert_called_once()
        reopened=open_editor()
        self.assertEqual(reopened.pages[reopened.group-1][0],"files")
        self.assertEqual(reopened.alias.get(),"阅读 PDF")
        self.assertEqual(reopened.icon.get(),"批量重命名")
        self.assertEqual(reopened.groups[0],self.groups[0])
        reopened.remove()
        reopened.commit()
        reopened.ui.close.assert_called_once()
        pages,rows=l.decode_layout(self.path.read_bytes())
        self.assertFalse(any(t and t[0]=="PDF 工具" for row in rows for t in row))
        self.assertEqual(rows[0],self.groups[0])

    def test_independent_fields_and_collisions(self):
        def change(fn):
            pages,g=l.decode_layout(None)
            fn(g)
            return l.encode_layout(pages,g)
        alias=change(lambda g:l.put(g[1],0,("PDF 工具","阅读","PDF 工具")))
        icon=change(lambda g:l.put(g[1],0,("PDF 工具","PDF 工具","批量重命名")))
        removed=change(lambda g:l.put(g[1],0,None))
        moved=change(lambda g:l.move_item(g,1,0,2,15))
        collision=change(lambda g:l.move_item(g,2,0,2,15))
        swap=change(lambda g:l.move_item(g,1,0,2,0))
        for a,b in ((alias,icon),(icon,alias)):
            _,g=l.decode_layout(l.merge_edits(None,a,b))
            self.assertEqual(g[1][0],("PDF 工具","阅读","批量重命名"))
        for a,b in ((swap,alias),(alias,swap)):
            _,g=l.decode_layout(l.merge_edits(None,a,b))
            self.assertEqual(g[2][0][1],"阅读")
            self.assertEqual(g[1][0],self.groups[2][0])
        for a,b in ((removed,alias),(icon,removed),(moved,collision),(collision,moved)):
            with self.assertRaises(ValueError):l.merge_edits(None,a,b)

    def test_two_editors_conflict_keeps_draft(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.close=Mock()
        editor=l.Editor(ui,12,self.path)
        editor.alias.delete(0,"end")
        editor.alias.insert(0,"我的草稿")
        self.groups[1][0]=("PDF 工具","已保存","PDF 工具")
        l.save(self.path,None,self.groups)
        before=self.path.read_bytes()
        editor.commit()
        ui.close.assert_not_called()
        self.assertIn("文件与办公",ui.msg.get())
        self.assertIn("第 1 格",ui.msg.get())
        self.assertEqual(editor.alias.get(),"我的草稿")
        self.assertEqual(self.path.read_bytes(),before)

    def test_concurrent_remove_move_and_rules(self):
        pages,g=l.decode_layout(None)
        l.move_item(g,1,0,2,10)
        moved=l.encode_layout(pages,g)
        l.put(self.groups[1],0,None)
        removed=l.encode_layout(self.pages,self.groups)
        for mine,theirs in ((moved,removed),(removed,moved)):
            with self.assertRaisesRegex(ValueError,"PDF 工具"):
                l.merge_edits(None,mine,theirs)
        a=l.Pages(pages,{"winword.exe":"files"})
        b=l.Pages(pages,{"winword.exe":"office"})
        with self.assertRaisesRegex(ValueError,"winword.exe"):
            l.merge_edits(None,l.encode_layout(a,g),l.encode_layout(b,g))

    @unittest.skipUnless(l.os.name=="nt","Windows writer lock")
    def test_other_process_waits_then_merges(self):
        import subprocess,sys,time
        child="""
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import layout_ui as l
path=Path(sys.argv[2])
pages,g=l.decode_layout(None)
g[1][2]=('批量重命名','文件改名','批量重命名')
path.with_suffix('.ready').touch()
l.save(path,None,g,pages=pages,merge=True)
"""
        ready=self.path.with_suffix(".ready")
        with l.layout_lock(self.path.parent):
            p=subprocess.Popen([sys.executable,"-B","-X","utf8","-c",child,str(Path(__file__).parent),str(self.path)],
                               creationflags=subprocess.CREATE_NO_WINDOW)
            self.addCleanup(p.wait,10)
            until=time.monotonic()+10
            while not ready.exists() and p.poll() is None and time.monotonic()<until:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            time.sleep(.15)
            self.assertFalse(self.path.exists())
            pages=l.Pages(l.DEFAULT_PAGES[:1])
            rows=[self.groups[0],self.groups[1]+self.groups[2]]
            rows[1][0]=("PDF 工具","PDF 助手","PDF 工具")
            l.save(self.path,None,rows,pages=pages)
        self.assertEqual(p.wait(10),0)
        pages,groups=l.decode_layout(self.path.read_bytes())
        self.assertEqual(groups[1][0][1],"PDF 助手")
        self.assertEqual(groups[1][2][1],"文件改名")

    def test_local_shortcuts(self):
        import notes_ui,portable_ui,os
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        home=self.path.parent
        doc=home/"中文 空格.txt"
        doc.write_text("unchanged")
        url="https://example.org/hidden?test=42"
        path=home/"FlowDeck"/"layout.tsv"
        with patch.dict(os.environ,LOCALAPPDATA=str(home),FLOWDECK_SOURCE_VIEW=""),patch.object(ui,"close"):
            editor=ui.start("layout=10:")
            editor.new.set(l.LOCAL[0])
            with patch("tkinter.filedialog.askopenfilename",return_value=doc.as_posix()):
                editor.add()
            key=editor.items[10][0]
            self.assertFalse(path.parent.exists())
            editor.new.set(l.LOCAL[2])
            with patch.object(l.simpledialog,"askstring",return_value=url):
                editor.add()
            web=editor.items[editor.index][0]
            editor.commit()
            self.assertEqual((path.parent/"shortcuts"/key).read_text(encoding="utf8"),str(doc))
            self.assertEqual((path.parent/"shortcuts"/web).read_text(encoding="utf8"),url)
            _,groups=portable_ui.current(path)
            package=home/"portable.json"
            portable_ui.export_package(package,groups,[])
            self.assertNotIn(str(home.name),package.read_text(encoding="utf8"))
            self.assertNotIn("hidden",package.read_text(encoding="utf8"))
            self.assertEqual(portable_ui.load_package(package)[0],groups)
            (path.parent/"shortcuts"/key).unlink()
            editor=ui.start("layout=10:"+key)
            with patch.object(l.simpledialog,"askstring",return_value=str(home)):
                editor.change.invoke()
            editor.index=next(i for i,item in enumerate(editor.items) if item and item[0]==web)
            editor.remove()
            editor.commit()
            self.assertFalse((path.parent/"shortcuts"/web).exists())
            changed=l.parse(path.read_bytes())[0][10]
            self.assertNotEqual(changed[0],key)
            self.assertEqual(changed[1],"中文 空格")
            self.assertEqual((path.parent/"shortcuts"/changed[0]).read_text(encoding="utf8"),str(home))
            self.assertEqual(doc.read_text(),"unchanged")
        for bad in ["https://user:pass@site","http://example.org","cmd.exe","https://x\\test","https://bad host"]:
            with self.assertRaises(ValueError):l.link_target(bad)

    def test_shortcut_cleanup_cannot_remove_restored_binding(self):
        import subprocess
        import sys
        import time

        key = "local-" + "1"*32
        l.put(self.groups[0], 10, (key,"本机入口","资源管理器"))
        l.save(self.path,None,self.groups,pages=self.pages)
        shortcut = self.path.parent/"shortcuts"/key
        shortcut.parent.mkdir()
        shortcut.write_text("https://example.invalid/old",encoding="utf8")

        editor = object.__new__(l.Editor)
        editor.path,editor.raw = self.path,self.path.read_bytes()
        editor.pages,editor.groups = self.pages,self.groups
        l.put(editor.groups[0],10,None)
        editor.old_links,editor.pending = {key},{}
        editor.apply,editor.ui = Mock(return_value=True),Mock()

        marker = self.path.with_suffix(".ready")
        child = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import layout_ui as l
path,shortcut,marker=map(Path,sys.argv[2:])
marker.touch()
with l.layout_lock(path.parent):
    raw=l.read(path)
    pages,groups=l.decode_layout(raw)
    l.put(groups[0],10,(shortcut.name,'重接入口','资源管理器'))
    shortcut.write_text('https://example.invalid/restored',encoding='utf8')
    l.save(path,raw,groups,pages=pages)
"""
        unlink = Path.unlink
        processes = []
        def pause_cleanup(path, *, missing_ok=False):
            if path == shortcut:
                process = subprocess.Popen([sys.executable,"-B","-c",child,
                    str(Path(l.__file__).parent),str(self.path),str(shortcut),str(marker)],
                    creationflags=subprocess.CREATE_NO_WINDOW)
                processes.append(process)
                self.addCleanup(process.wait,10)
                deadline = time.monotonic()+10
                while not marker.exists() and process.poll() is None and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertTrue(marker.exists())
                try:
                    process.wait(.5)
                except subprocess.TimeoutExpired:
                    pass
            return unlink(path,missing_ok=missing_ok)
        with patch.object(Path,"unlink",pause_cleanup):
            editor.commit()
        self.assertEqual(len(processes),1)
        self.assertEqual(processes[0].wait(10),0)
        self.assertEqual(l.parse(self.path.read_bytes())[0][10][1],"重接入口")
        self.assertEqual(shortcut.read_text(encoding="utf8"),"https://example.invalid/restored")

    def test_right_click_after_layout_changed(self):
        import notes_ui,os
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        self.groups[2].append(self.groups[1].pop(0))
        path=self.path.parent/"FlowDeck"/"layout.tsv"
        l.save(path,None,self.groups)
        with patch.dict(os.environ,LOCALAPPDATA=str(self.path.parent),FLOWDECK_SOURCE_VIEW=""),patch.object(ui,"close"):
            editor=ui.start("layout=12:PDF 工具")
            self.assertEqual((editor.group,editor.index),(2,3))
            editor.alias.delete(0,"end")
            editor.alias.insert(0,"我的 PDF")
            editor.icon.set("思源笔记")
            editor.commit()
            self.groups[2][-1]=("PDF 工具","我的 PDF","思源笔记")
            self.assertEqual(l.parse(path.read_bytes()),self.groups)
            editor=ui.start("layout=31:PDF 工具")
            self.assertEqual(editor.alias.get(),"我的 PDF")
            self.assertEqual(editor.icon.get(),"思源笔记")
            editor.remove()
            editor.commit()
            self.groups[2].pop()
            raw=path.read_bytes()
            self.assertEqual(l.parse(raw),self.groups)
            self.assertIsNone(ui.start("layout=12:PDF 工具"))
            self.assertIsNone(ui.start("layout=12:"))
            self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(ui.start("layout=-2").group,1)

    def test_right_click_exact_empty_slot_and_restart(self):
        import notes_ui,os
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        path=self.path.parent/"FlowDeck"/"layout.tsv"
        with patch.dict(os.environ,LOCALAPPDATA=str(self.path.parent),FLOWDECK_SOURCE_VIEW=""),patch.object(ui,"close"):
            editor=ui.start("layout=27:")
            self.assertEqual((editor.group,editor.index,editor.list.size()),(1,15,16))
            editor.new.set("计算器")
            editor.add()
            editor.alias.delete(0,"end")
            editor.alias.insert(0,"算一下")
            editor.icon.set("设置")
            editor.commit()
            self.assertIsNone(ui.start("layout=27:"))
            editor=ui.start("layout=27:计算器")
            self.assertEqual((editor.index,editor.alias.get(),editor.icon.get()),(15,"算一下","设置"))
            editor.index=1
            editor.remove()
            editor.commit()
            editor=ui.start("layout=13:")
            self.assertEqual(editor.index,1)
            self.assertIsNone(editor.items[2])
            self.assertEqual(editor.items[15],("计算器","算一下","设置"))
            editor.new.set("文档转换")
            editor.add()
            editor.commit()
            self.assertEqual(l.parse(path.read_bytes())[1][:2],self.groups[1])

    def test_sparse_move_and_migrate(self):
        import portable_ui as p
        original=self.groups[0][0]
        l.move_item(self.groups,0,0,0,11)
        self.assertIsNone(self.groups[0][0])
        self.assertEqual(self.groups[0][11],original)
        l.move_item(self.groups,0,11,2,15)
        self.assertEqual(self.groups[2][15],original)
        self.assertEqual(self.groups[0][1][0],"Everything")
        saved=l.serialize(self.groups)
        with self.assertRaises(ValueError):
            l.move_item(self.groups,2,15,0,12)
        self.assertEqual(l.serialize(self.groups),saved)
        package=self.path.with_suffix(".json")
        p.export_package(package,self.groups,[])
        incoming,_=p.load_package(package)
        self.assertEqual(l.serialize(incoming),saved)
        local=[[],[],[]]
        l.put(local[2],15,("计算器","保留","计算器"))
        merged=p.combine(local,incoming)
        self.assertEqual(merged[2][15],local[2][15])
        self.assertEqual(merged[2][3],original)
        self.assertEqual(merged[0],self.groups[0])
        self.assertEqual(l.parse(l.serialize(merged)),merged)
        p.changes(local,merged)

    def test_legacy_roundtrip(self):
        raw = l.serialize(self.groups)
        self.assertFalse(raw.startswith(b"@page"))
        self.assertEqual(l.parse(raw),self.groups)
        self.assertEqual(l.decode_layout(raw),(l.DEFAULT_PAGES,self.groups))
        self.assertEqual(l.parse(b""),[[],[],[]])
        self.assertEqual(l.locate(-13),(12,0))
        self.assertEqual(l.locate(203),(12,15))
        for value in (-14,204):
            with self.assertRaises(ValueError):
                l.locate(value)

    def test_busy_layout_rechecks_before_retry(self):
        busy=PermissionError()
        busy.winerror=32
        real=l.os.replace
        calls=[]
        def blocked(src,dest):
            calls.append(1)
            if len(calls)==1:raise busy
            real(src,dest)
        with patch.object(l.os,"replace",side_effect=blocked):
            l.save(self.path,None,self.groups)
        self.assertEqual(len(calls),2)
        raw=self.path.read_bytes()
        with patch.object(l.os,"replace",side_effect=busy),patch.object(l.time,"sleep",side_effect=lambda _:self.path.write_bytes(b"changed")):
            with self.assertRaises(ValueError):l.save(self.path,raw,self.groups)
        self.assertEqual(self.path.read_bytes(),b"changed")

    def test_page_shapes(self):
        for n in (1,3,12):
            pages = [(f"p{i}",f"页{i}") for i in range(n)]
            groups = [self.groups[0]] + [[] for _ in range(n-1)] + [self.groups[1]]
            raw = l.encode_layout(pages,groups)
            self.assertEqual(l.decode_layout(raw),(pages,groups))
            self.assertIn(f"\n{12+(n-1)*16}\t".encode(),raw)
        self.assertEqual(l.validate_pages([["a","  标题  "]]),[("a","标题")])

    def test_invalid_inputs(self):
        for pages in ([], [("Upper","标题")], [("x","空\t")], [("a","    ")],
                      [("x","z"*11)], [("0"*17,"页")], [("x","A"),("x","B")],
                      [(str(i),"页") for i in range(13)]):
            with self.assertRaises(ValueError):
                l.validate_pages(pages)
        for item in ("@page\ta\t页\n28\t设置\t设置\t设置",
                     "12\t设置\t设置\t设置\n@page\tp\t页",
                     "44\t设置\t设置\t设置",
                     "13\t设置\t设置\t设置\n13\t计算器\t算\t设置",
                     "0\t设置\t设置\t设置\n12\t设置\t设置\t设置",
                     "0\t设置\t1234567890123\t设置"):
            with self.assertRaises(ValueError):
                l.decode_layout(item.encode())

    def test_drag_without_gui(self):
        old = self.groups[0][0]
        l.move_item(self.groups,0,0,0,2)
        self.assertEqual(self.groups[0][2],old)
        l.move_item(self.groups,0,2,1)
        self.assertEqual(self.groups[1][-1],old)
        full = [self.groups[0],[old]*16]
        with self.assertRaises(ValueError):
            l.move_item(full,0,0,1)
        self.assertEqual(l.occupied(full[0]),len(l.DEFAULT[0])-1)
        self.assertIsNone(full[0][2])

    def test_crud_and_cancel(self):
        win = object.__new__(l.Editor)
        win.pages,win.groups = self.pages,self.groups
        win.group,win.index = 0,0
        win.ui,win.refresh = Mock(),Mock()
        win.keep_fields=Mock(return_value=True)
        with patch.object(l.simpledialog,"askstring",side_effect=["新建","改名"]):
            win.create_page()
            key = win.pages[-1][0]
            win.rename_page()
        self.assertEqual(win.pages[2],(key,"改名"))
        action = self.groups[0][0]
        l.move_item(win.groups,0,0,3)
        win.shift_page(-1)
        self.assertEqual(win.pages[1][0],key)
        self.assertEqual(win.groups[2][0],action)
        with patch.object(l.messagebox,"askyesno",side_effect=[False, True, True]):
            win.delete_page()
            self.assertEqual(len(win.pages),3)
            win.switch(1)
            win.delete_page()
            win.switch(2)
            win.delete_page()
            win.delete_page()
        self.assertEqual(win.pages,[(key,"改名")])
        self.assertFalse(self.path.exists())
        l.save(self.path,None,win.groups,pages=win.pages)
        self.assertEqual(l.decode_layout(self.path.read_bytes()),(win.pages,win.groups))
        with self.assertRaises(ValueError):
            l.save(self.path,None,win.groups,pages=win.pages)

    def test_batch_order_and_capacity(self):
        original = l.serialize(self.groups)
        chosen = [(2,0),(1,1),(0,1)]
        ordered = [self.groups[g][i] for g,i in sorted(chosen)]
        moved = l.batch_plan(self.groups,chosen,1)
        self.assertEqual(moved[1][-3:],ordered)
        removed = l.batch_plan(self.groups,chosen,None)
        self.assertFalse(set(ordered).intersection(sum(removed,[])))
        self.assertEqual(l.serialize(self.groups),original)
        crowded = [[(x,x,x) for x in l.BUILTIN[:11]],[(x,x,x) for x in l.BUILTIN[11:13]],[]]
        before = l.serialize(crowded)
        with self.assertRaises(ValueError):
            l.batch_plan(crowded,[(1,0),(1,1)],0)
        self.assertEqual(l.serialize(crowded),before)

    def test_batch_tk_and_reopen(self):
        import notes_ui
        try:
            ui = notes_ui.Window()
        except l.tk.TclError:
            self.skipTest("Tk display unavailable")
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e = l.Editor(ui,-1,self.path)
        with patch.object(l.simpledialog,"askstring",side_effect=["保留一","保留二"]):
            e.create_page()
            e.create_page()
        e.shift_page(-1)
        batch = l.Batch(e)
        batch.list.selection_set(0,1)
        batch.win.destroy()
        self.assertEqual(e.groups[0],self.groups[0])
        batch = l.Batch(e)
        batch.list.selection_set(0,1)
        batch.list.selection_set(len(e.groups[0]))
        batch.commit(3)
        self.assertEqual(e.groups[3],self.groups[0][:2]+self.groups[1][:1])
        batch = l.Batch(e)
        batch.list.selection_set(0,1)
        with patch.object(l.messagebox,"askyesno",side_effect=[False,True,True,True]):
            batch.commit(None)
            self.assertEqual(l.occupied(e.groups[0]),len(self.groups[0])-2)
            batch.commit(None)
            self.assertEqual(l.occupied(e.groups[0]),len(self.groups[0])-4)
            e.switch(1)
            e.delete_page()
            e.delete_page()
        self.assertFalse(self.path.exists())
        with patch.object(ui,"close"):
            e.commit()
        second = l.Editor(ui,-3,self.path)
        self.assertEqual([p[1] for p in second.pages],["保留二","保留一"])
        self.assertEqual(second.groups,e.groups)

    def test_application_dialog(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=l.Editor(ui,-2,self.path)
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        def edit(text,button):
            e.bind_apps()
            dlg=next(c for c in ui.root.winfo_children() if isinstance(c,l.tk.Toplevel))
            entry=next(c for c in descendants(dlg) if isinstance(c,l.tk.Text))
            entry.delete("1.0","end")
            entry.insert("1.0",text)
            next(c for c in descendants(dlg) if isinstance(c,l.ttk.Button) and c.cget("text")==button).invoke()
        edit("Feishu.exe\n文档.exe\nMSedge.exe | 思源笔记\nMSedge.exe | .PDF\nExplorer.exe | *.PDF\nChrome.exe | host:Docs.Example.com","应用")
        expected={"feishu.exe":"office","文档.exe":"office","msedge.exe|思源笔记":"office","msedge.exe|.pdf":"office"}
        expected["explorer.exe|*.pdf"]="office"
        expected["chrome.exe|host:docs.example.com"]="office"
        for pattern in ("*.example.com","a/b","-a","a..b","example:44","a?b"):
            with self.assertRaises(ValueError):
                l.Pages(e.pages,{"chrome.exe|host:"+pattern:"office"})
        for pattern in ("*.","*.*","*.a.b","*.bad name"):
            with self.assertRaises(ValueError):
                l.Pages(e.pages,{"explorer.exe|"+pattern:"office"})
        edit("ignored.exe","取消")
        self.assertEqual(e.pages.bindings,expected)
        e.shift_page(1)
        with patch.object(l.simpledialog,"askstring",return_value="办公区"):
            e.rename_page()
        self.assertFalse(self.path.exists())
        with patch.object(ui,"close"):e.commit()
        e=l.Editor(ui,-3,self.path)
        self.assertEqual(e.pages[1],("office","办公区"))
        self.assertEqual(e.pages.bindings,expected)
        with patch.object(l.messagebox,"askyesno",return_value=True):e.delete_page()
        self.assertEqual(e.pages.bindings,{})

    def test_bound_mouse_events_across_pages(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.root.overrideredirect(True)
        ui.root.attributes("-alpha",0)
        editor=l.Editor(ui,-1,self.path)
        ui.root.deiconify()
        ui.root.update()
        src,dest=editor.list,editor.tabs
        item=editor.items[0]
        box=src.bbox(0)
        target=dest.bbox(2)
        x=dest.winfo_rootx()-src.winfo_rootx()+12
        y=dest.winfo_rooty()-src.winfo_rooty()+target[1]+target[3]//2
        src.event_generate("<ButtonPress-1>",x=12,y=box[1]+box[3]//2)
        src.event_generate("<B1-Motion>",x=x,y=y)
        src.event_generate("<ButtonRelease-1>",x=x,y=y)
        ui.root.update()
        self.assertEqual(editor.group,2)
        self.assertEqual(editor.items[-1],item)
        with patch.object(ui,"close"):
            editor.commit()
        pages,groups=l.decode_layout(self.path.read_bytes())
        self.assertEqual(groups[2][-1],item)
        self.assertEqual(sum(group.count(item) for group in groups),1)

    def test_synthetic_mouse_drag(self):
        editor = object.__new__(l.Editor)
        editor.pages,editor.groups = self.pages,self.groups
        editor.group,editor.index = 0,0
        editor.ui,editor.refresh = Mock(),Mock()
        editor.keep_fields=Mock(return_value=True)
        editor.grid=Mock()
        editor.grid.winfo_manager.return_value=""
        editor.tabs,editor.list = Mock(),Mock()
        for i, widget in enumerate((editor.tabs,editor.list)):
            widget.winfo_rootx.return_value = 100*i
            widget.winfo_rooty.return_value = 0
            widget.winfo_width.return_value = 100
            widget.winfo_height.return_value = 150
            widget.nearest.side_effect = lambda y: y//20
            widget.bbox.side_effect = lambda i:(0,i*20,90,20)
        editor.drag = (0,0)
        item = editor.items[0]
        editor.drop(SimpleNamespace(x_root=145,y_root=45))
        self.assertEqual(editor.items[2],item)
        editor.drag = (0,2)
        editor.drop(SimpleNamespace(x_root=45,y_root=45))
        self.assertEqual(editor.group,2)
        self.assertEqual(editor.items[-1],item)

    def test_list_drop_uses_visible_row_and_cancels_below_last_row(self):
        editor = object.__new__(l.Editor)
        editor.pages, editor.groups = self.pages, self.groups
        editor.group, editor.index = 0, 0
        editor.ui, editor.refresh = Mock(), Mock()
        editor.keep_fields = Mock(return_value=True)
        editor.grid = Mock()
        editor.grid.winfo_manager.return_value = ""
        editor.list, editor.tabs = Mock(), Mock()
        editor.list.winfo_rootx.return_value = editor.list.winfo_rooty.return_value = 0
        editor.list.winfo_width.return_value = 100
        editor.list.winfo_height.return_value = 150
        editor.tabs.winfo_rootx.return_value = 120
        editor.tabs.winfo_rooty.return_value = 0
        first = 3
        def scroll(step, unit):
            nonlocal first
            first += step
        editor.list.yview_scroll.side_effect = scroll
        editor.list.nearest.side_effect = lambda y: first + min(5, y//20)
        editor.list.bbox.side_effect = lambda n: (0, (n-first)*20, 95, 20)
        item = editor.items[0]
        editor.drag = (0,0)
        editor.drop(SimpleNamespace(x_root=40,y_root=5))
        self.assertEqual(editor.items[3], item)
        editor.list.yview_scroll.assert_not_called()
        before = editor.items.copy()
        editor.drag = (0,3)
        editor.drop(SimpleNamespace(x_root=40,y_root=140))
        self.assertEqual(editor.items, before)
        self.assertEqual(editor.target(SimpleNamespace(x_root=40,y_root=5),scroll=True),(0,2))
        editor.list.yview_scroll.assert_called_once_with(-1,"units")


def tearDownModule():
    import gc
    gc.collect()

if __name__ == "__main__":
    unittest.main()
