import tempfile,threading,unittest
from pathlib import Path
from tree_ui import tree,Error
import os,sys,time
from contextlib import nullcontext
from unittest.mock import patch,Mock
import tree_ui as t

class TreeTests(unittest.TestCase):
    def test_selected_branches(self):
        import selection
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"项目"
            a,b,other=[root/x for x in ("A 甲","B 乙","未选择")]
            for folder in (a,b,other):
                (folder/"子目录").mkdir(parents=True)
                (folder/"子目录"/"报告.txt").touch()
            self.assertTrue(selection.compatible("tree",[b,a]))
            self.assertFalse(selection.compatible("tree",[b,a/"子目录"]))
            self.assertFalse(selection.compatible("tree",[b,a/"子目录"/"报告.txt"]))
            files="\n".join(str(p.relative_to(root)/"子目录"/"报告.txt") for p in (a,b))
            dirs="项目\n├── A 甲\n│   └── 子目录\n└── B 乙\n    └── 子目录"
            full=dirs.replace("子目录\n","子目录\n│       └── 报告.txt\n")+"\n        └── 报告.txt"
            cancel=threading.Event()
            for mode,expected in [(False,dirs),(True,full),("paths",files)]:
                pair=(expected,[4,2 if mode else 0,0])
                with patch.object(os,"scandir",wraps=os.scandir) as scan:
                    self.assertEqual(tree((b,a),mode),pair)
                    self.assertEqual(scan.call_count,4)
                self.assertEqual(t.scan_isolated((b,a),mode,cancel),pair)
                dest=root/(str(mode)+".txt")
                self.assertEqual(t.export_tree((b,a),mode,dest,cancel),pair[1])
                self.assertEqual(dest.read_text("utf8"),expected)
            for invalid in [(a,b/"子目录"),(a,a),(a,root/"失效")]:
                with self.assertRaises(Error):tree(invalid)

    def test_multi_window(self):
        from notes_ui import Window
        ui=Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        with tempfile.TemporaryDirectory() as tmp:
            a,b=[Path(tmp)/s for s in ("甲","乙")]
            for folder in (a,b):
                folder.mkdir()
                (folder/"样本").touch()
            ui.selected=[a,b]
            with patch.object(ui.root,"clipboard_clear"),patch.object(ui.root,"clipboard_append") as copy:
                t.present(ui)
                path=next(w for w in ui.main.winfo_children() if isinstance(w,t.ttk.Entry))
                self.assertTrue(path.instate(["readonly","!disabled"]))
                ui.buttons[2].invoke()
                copy.assert_called_once_with(tree([a,b])[0])
                with patch.object(t.filedialog,"askdirectory",return_value=str(b)):
                    ui.buttons[0].invoke()
                self.assertTrue(path.instate(["!readonly","!disabled"]))
                ui.buttons[2].invoke()
                copy.assert_called_with(tree(b)[0])

    def test_direct_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"项目"
            (root/"一级"/"空").mkdir(parents=True)
            (root/"一级"/"报告.txt").touch()
            (root/"记录.md").touch()
            for scope in (True,False,"paths"):
                for ext in (".txt",".md"):
                    expected,counts=tree(root,scope)
                    dest=root/("结果"+ext)
                    self.assertEqual(t.export_tree(root,scope,dest,threading.Event()),counts)
                    backup=Path(tmp)/("普通"+ext)
                    t.save_tree(backup,expected)
                    self.assertEqual(dest.read_bytes(),backup.read_bytes())
                    with self.assertRaises(FileExistsError):
                        t.export_tree(root,scope,dest,threading.Event())
                    self.assertEqual(dest.read_bytes(),backup.read_bytes())
                    backup.unlink()
                    dest.unlink()
            self.assertFalse(list(root.glob(".flowdeck-tree-*")))

    @unittest.skipUnless(os.name=="nt","Windows extended paths")
    def test_over_preview_limit(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root=t._native(tmp)/"样本"
            root.mkdir()
            try:
                leaf=root
                for i in range(48):
                    leaf=leaf/(str(i)+"层"*80)
                    leaf.mkdir()
                for i in range(800):(leaf/f"{i:04}.txt").touch()
                dest=Path(tmp)/"清单.txt"
                stop=threading.Event()
                with self.assertRaisesRegex(Error,"预览上限"):
                    t.scan_isolated(root,"paths",stop)
                self.assertEqual(t.export_tree(root,"paths",dest,stop),[48,800,0])
                self.assertGreater(dest.stat().st_size,8<<20)
                with dest.open(encoding="utf8") as stream:
                    for i in range(800):
                        self.assertEqual(stream.readline().rstrip("\n"),str(leaf.relative_to(root)/f"{i:04}.txt"))
                    self.assertEqual(stream.read(),"")
            finally:
                shutil.rmtree(root)

    def test_direct_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            dest=root/"out.txt"
            stop=threading.Event()
            with self.assertRaisesRegex(Error,"没有可导出"):
                t.export_tree(root,"paths",dest,stop)
            with patch.object(t,"_command",return_value=[sys.executable,"-B","-c",
                    "import time;print('unfinished',flush=True);time.sleep(20)"]):
                with self.assertRaisesRegex(Error,"超时"):t.export_tree(root,True,dest,stop,.25)
                timer=threading.Timer(.25,stop.set)
                timer.start()
                try:
                    with self.assertRaisesRegex(Error,"停止"):t.export_tree(root,True,dest,stop,4)
                finally:timer.join()
            self.assertEqual(list(root.iterdir()),[])

    def test_depth_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"项目"
            (p/"A"/"B"/"空目录").mkdir(parents=True)
            (p/"A"/"B"/"报告.txt").touch()
            (p/"摘要.txt").touch()
            text,counts=tree(p)
            self.assertEqual(counts,[3,2,0])
            self.assertIn("│       ├── 空目录",text)
            self.assertIn("│       └── 报告.txt",text)
            self.assertEqual(tree(p,False),("项目\n└── A\n    └── B\n        └── 空目录",[3,0,0]))
            self.assertRaises(Error,tree,p,True,None,4)
            stop=threading.Event()
            stop.set()
            self.assertRaises(Error,tree,p,True,stop)

    def test_folder_only_excludes_unknown_entries_and_file_links(self):
        import io,stat
        with tempfile.TemporaryDirectory() as tmp:
            root=t._native(tmp)
            (root/"公开目录").mkdir()
            (root/"普通文件.txt").touch()
            def entry(name,mode):
                obj=Mock(path=str(root/name))
                obj.name=name
                if mode is None:obj.stat.side_effect=PermissionError
                else:obj.stat.return_value=Mock(st_mode=mode,st_file_attributes=0x400)
                return obj
            scan=os.scandir
            with scan(root) as it:
                entries=[*it,entry("内部报价.xlsx",stat.S_IFREG),entry("保密合同.docx",None),
                         entry("目录联接",stat.S_IFDIR)]
            def listing(path):
                if path==root:return nullcontext(entries)
                self.assertEqual(path,root/"公开目录")
                return scan(path)
            with patch.object(os,"scandir",side_effect=listing):
                details=[]
                text,counts=tree(root,False,details=details)
                for private in ("内部报价.xlsx","保密合同.docx","普通文件.txt"):
                    self.assertNotIn(private,text+" ".join(details))
                self.assertEqual(counts,[1,0,2])
                self.assertIn("公开目录",text)
                self.assertIn("目录联接  [跳过链接]",text)
                self.assertIn("无访问权限"," ".join(details))
                for md in (False,True):
                    out=io.BytesIO()
                    _,written=tree(root,False,output=out,markdown=md)
                    expected="".join("    "+line+"\n" for line in text.splitlines()) if md else text
                    self.assertEqual(out.getvalue().decode("utf8"),expected)
                    self.assertEqual(written,counts)
                full,counts=tree(root,True)
                self.assertEqual(counts,[1,1,3])
                self.assertIn("内部报价.xlsx  [跳过链接]",full)
                self.assertIn("保密合同.docx  [无法读取，已跳过]",full)

    def test_link_and_denied_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=t._native(tmp)
            (p/"ok").mkdir()
            (p/"ok"/"last.txt").touch()
            meta=p.lstat()
            with patch.object(Path,"lstat",return_value=Mock(st_mode=meta.st_mode,st_file_attributes=0x400)):
                self.assertRaisesRegex(Error,"链接",tree,p)
            original=os.scandir
            blocked=Mock(path=str(p/"restricted"))
            blocked.name="restricted"
            blocked.stat.side_effect=PermissionError
            junction=Mock(path=str(p/"loop"))
            junction.name="loop"
            junction.stat.return_value=Mock(st_mode=meta.st_mode,st_file_attributes=0x400)
            with original(p) as it:
                items=[blocked,*it,junction]
            def listing(path):
                if path==p:return nullcontext(items)
                self.assertEqual(path,p/"ok")
                return original(path)
            with patch.object(os,"scandir",side_effect=listing):
                text,counts=tree(p)
                self.assertIn("last.txt",text)
                self.assertIn("loop  [跳过链接]",text)
                self.assertIn("restricted  [无法读取，已跳过]",text)
                self.assertEqual(counts,[1,1,2])
                details=[]
                text,counts=tree(p,"paths",details=details)
                self.assertEqual(text,str(Path("ok")/"last.txt"))
                self.assertEqual(details,["无访问权限    restricted","链接或重解析点    loop"])
            with patch.object(os,"scandir",side_effect=PermissionError):
                self.assertRaisesRegex(Error,"根目录",tree,p)

    def test_junction_report_from_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"私有目录"
            folder=root/"内部"
            folder.mkdir(parents=True)
            (folder/"正常.txt").touch()
            target=Path(tmp)/"私有目标"
            target.mkdir()
            (target/"不可列出.txt").touch()
            junction=folder/"联接"
            if os.name=="nt":
                import _winapi
                _winapi.CreateJunction(str(target),str(junction))
            else:junction.symlink_to(target,target_is_directory=True)
            try:
                details=[]
                stop=threading.Event()
                text,counts=t.scan_isolated(root,"paths",stop,details=details)
                self.assertEqual(counts,[1,1,1])
                self.assertEqual(text,str(Path("内部")/"正常.txt"))
                self.assertEqual(details,["链接或重解析点    "+str(Path("内部")/"联接")])
                exported=[]
                out=Path(tmp)/"导出.txt"
                self.assertEqual(t.export_tree(root,"paths",out,stop,details=exported),counts)
                self.assertEqual(out.read_text("utf8"),text)
                self.assertEqual(exported,details)
                (folder/"正常.txt").unlink()
                empty=out.with_name("空.txt")
                exported.clear()
                with self.assertRaises(t.EmptyExport) as caught:
                    t.export_tree(root,"paths",empty,stop,details=exported)
                self.assertEqual(caught.exception.counts,[1,0,1])
                self.assertEqual(exported,details)
                self.assertFalse(empty.exists())
                self.assertFalse(list(empty.parent.glob(".flowdeck-tree-*.tmp")))
            finally:
                if os.name=="nt":junction.rmdir()
                else:junction.unlink()
            self.assertTrue((target/"不可列出.txt").is_file())

    def test_report_limit_and_copy(self):
        from notes_ui import Window
        from tkinter import ttk
        with tempfile.TemporaryDirectory() as tmp:
            root=t._native(tmp)
            denied=Mock(path=str(root/"restricted"))
            denied.name="restricted"
            denied.stat.side_effect=PermissionError
            lines=[]
            with patch.object(os,"scandir",return_value=nullcontext([denied]*1003)):
                text,counts=tree(root,"paths",details=lines)
            self.assertEqual((text,counts,len(lines)),("",[0,0,1003],1000))
            ui=Window()
            ui.root.withdraw()
            self.addCleanup(ui.root.destroy)
            dlg=t.report_window(ui,{"当前预览":(1003,lines),"最近一次大目录导出":(1,["链接或重解析点    子目录"])})
            with patch.object(dlg,"clipboard_clear"),patch.object(dlg,"clipboard_append") as copied:
                next(w for w in dlg.winfo_children()[0].winfo_children() if isinstance(w,ttk.Button) and w["text"]=="复制明细").invoke()
                data=copied.call_args.args[0]
                self.assertNotIn(str(root),data)
                self.assertIn("另有 3 项未列出",data)
                self.assertIn("最近一次大目录导出",data)
                self.assertIn("子目录",data)

    def test_cancel_timeout_and_restart(self):
        stop=threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"测试 路径"
            (p/"子文件夹").mkdir(parents=True)
            (p/"子文件夹"/"空.txt").touch()
            with patch.object(t,"_command",return_value=[sys.executable,"-B","-c","import time;time.sleep(15)"]):
                timer=threading.Timer(.25,stop.set)
                timer.start()
                start=time.monotonic()
                try:self.assertRaisesRegex(Error,"停止",t.scan_isolated,p,True,stop)
                finally:timer.join()
                self.assertLess(time.monotonic()-start,4)
                stop.clear()
                self.assertRaisesRegex(Error,"超时",t.scan_isolated,p,True,stop,.2)
            for mode in (False,True):
                self.assertEqual(t.scan_isolated(p,mode,stop),tree(p,mode))
            self.assertRaisesRegex(Error,"根目录",t.scan_isolated,p/"missing",True,stop)

    @unittest.skipUnless(os.name=="nt","Windows extended paths")
    def test_long_windows_tree(self):
        self.assertEqual(t._native(r"\\example\share\dir"),Path(r"\\?\UNC\example\share\dir"))
        with tempfile.TemporaryDirectory(dir=t._native(tempfile.gettempdir())) as tmp:
            root=Path(tmp)/"长路径"
            leaf=root
            for i in range(65):leaf=leaf/f"{i:03}"
            leaf.mkdir(parents=True)
            (leaf/"末尾.txt").touch()
            ordinary=str(root).removeprefix("\\\\?\\")
            self.assertGreater(len(str(leaf)),300)
            for mode in (True,False):
                text,counts=t.scan_isolated(ordinary,mode,threading.Event())
                self.assertEqual(counts,[65,int(mode),0])
                self.assertEqual(text.splitlines()[0],"长路径")
                self.assertTrue(text.endswith("末尾.txt" if mode else "064"))
            t.save_tree(str(leaf/"目录树.txt")[4:],text)
            self.assertEqual((leaf/"目录树.txt").read_text(encoding="utf8"),text)

    def test_export_preserves_tree_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"目录"
            deep=root
            for i in range(38):
                deep=deep/f"层{i}"
            deep.mkdir(parents=True)
            (deep/"报告📁.txt").touch()
            text,counts=tree(root)
            self.assertEqual(counts,[38,1,0])
            for ext in (".txt",".md"):
                dest=Path(tmp)/("样本"+ext)
                t.save_tree(dest,text)
                raw=dest.read_text(encoding="utf8")
                if ext==".md":
                    self.assertTrue(all(line.startswith("    ") for line in raw.splitlines()))
                    raw="\n".join(line[4:] for line in raw.splitlines())
                self.assertEqual(raw,text)
                previous=dest.read_bytes()
                self.assertRaises(FileExistsError,t.save_tree,dest,"other")
                self.assertEqual(dest.read_bytes(),previous)
            self.assertRaises(Error,t.save_tree,Path(tmp)/"test.html",text)
            self.assertEqual(list(Path(tmp).glob(".flowdeck-tree-*")),[])

    def test_find_wrap_and_save_snapshot(self):
        from notes_ui import Window
        from tkinter import ttk
        ui=Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"工作目录"
            (root/"空目录").mkdir(parents=True)
            (root/"A-report.txt").touch()
            (root/"B-REPORT.txt").touch()
            ui.selected=[root]
            t.present(ui)
            path=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry))
            query=next(w for w in ui.buttons[4].master.winfo_children() if isinstance(w,ttk.Entry))
            query.insert(0,"report")
            for line in (3,4,3):
                ui.buttons[5].invoke()
                self.assertIn(f"第 {line} 行",ui.msg.get())
            expected=tree(root)[0]
            (root/"新增文件.txt").touch()
            dest=Path(tmp)/"tree.txt"
            with patch.object(t.filedialog,"asksaveasfilename",side_effect=["",str(dest)]) as choose:
                ui.buttons[3].invoke()
                self.assertFalse(dest.exists())
                ui.buttons[3].invoke()
                self.assertEqual(dest.read_text(encoding="utf8"),expected)
                path.insert("end","changed")
                ui.buttons[3].invoke()
                self.assertEqual(choose.call_count,2)
                self.assertIn("刷新",ui.msg.get())

    def test_markdown_folder_only(self):
        from notes_ui import Window
        from tkinter import ttk
        ui=Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"项目"
            (root/"[链接](https.example)"/"空目录").mkdir(parents=True)
            (root/"private.txt").touch()
            ui.selected=[root]
            t.present(ui)
            mode=next(w for f in ui.main.winfo_children() for w in f.winfo_children() if isinstance(w,ttk.Combobox))
            mode.current(1)
            ui.buttons[1].invoke()
            dest=Path(tmp)/"tree.md"
            with patch.object(t.filedialog,"asksaveasfilename",return_value=str(dest)):
                ui.buttons[4].invoke()
            raw=dest.read_text(encoding="utf8")
            self.assertNotIn("private.txt",raw)
            self.assertEqual(raw,"".join("    "+line+"\n" for line in tree(root,False)[0].splitlines()))

    def test_relative_files(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"私有根目录"
            expected=[Path("A","二层","报告.txt"),Path("B","报告.txt"),Path("root.md")]
            for p in expected:
                (root/p).parent.mkdir(parents=True,exist_ok=True)
                (root/p).touch()
            (root/"empty").mkdir()
            text,counts=t.scan_isolated(root,"paths",threading.Event())
            self.assertEqual(text.splitlines(),list(map(str,expected)))
            self.assertEqual(counts,[4,3,0])
            self.assertNotIn(root.name,text)
            original=t.os.scandir
            def denied(path):
                if Path(path).name=="A":raise PermissionError
                return original(path)
            with patch.object(t.os,"scandir",side_effect=denied):
                details=[]
                data,counts=tree(root,"paths",details=details)
                self.assertEqual(details,["无访问权限    A"])
                self.assertEqual(data.splitlines(),list(map(str,expected[1:])))
                self.assertEqual(counts,[3,2,1])
                self.assertIn("无法读取",tree(root)[0])
            self.assertEqual(tree(root/"empty","paths"),("",[0,0,0]))

    def test_ui_copy_and_stale_input(self):
        from notes_ui import Window
        from tkinter import ttk
        ui=Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def run(task,done):
            self.assertTrue(path.instate(["disabled"]))
            self.assertTrue(mode.instate(["disabled"]))
            done(task())
        ui.run=run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"empty").mkdir()
            (root/"child.txt").touch()
            t.present(ui)
            path=next(w for w in ui.main.winfo_children() if isinstance(w,ttk.Entry))
            mode=next(w for f in ui.main.winfo_children() for w in f.winfo_children() if isinstance(w,ttk.Combobox))
            path.insert(0,str(root))
            with patch.object(ui.root,"clipboard_clear") as clear,patch.object(ui.root,"clipboard_append") as copy:
                for i,files in enumerate((True,False,"paths")):
                    mode.current(i)
                    ui.buttons[1].invoke()
                    ui.buttons[2].invoke()
                    copy.assert_called_with(tree(root,files=files)[0])
                self.assertEqual(ui.buttons[2]["text"],"复制相对路径")
                with patch.object(t,"scan_isolated",return_value=("child.txt",[1,1,1])):
                    ui.buttons[1].invoke()
                warning=next(w for w in mode.master.winfo_children() if isinstance(w,ttk.Label))
                self.assertEqual(warning.cget("text"),"跳过 1 项")
                ui.buttons[2].invoke()
                self.assertIn("跳过 1 项",ui.msg.get())
                report=next(w for w in mode.master.winfo_children() if isinstance(w,ttk.Button) and w["text"]=="跳过明细")
                self.assertEqual(report.winfo_manager(),"pack")
                self.assertEqual(warning.cget("text"),"跳过 1 项")
                (root/"child.txt").unlink()
                ui.buttons[1].invoke()
                self.assertEqual(warning.cget("text"),"")
                self.assertFalse(report.winfo_manager())
                ui.buttons[2].invoke()
                self.assertIn("没有可列出",ui.msg.get())
                path.insert("end","changed")
                ui.buttons[2].invoke()
                self.assertEqual(clear.call_count,4)
                self.assertEqual(copy.call_count,4)
                self.assertIn("刷新",ui.msg.get())
