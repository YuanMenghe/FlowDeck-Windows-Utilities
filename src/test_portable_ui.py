import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import portable_ui as p


class Portfolio(unittest.TestCase):
    def test_tray_language_migration(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        file=self.path.with_name("language.txt")
        file.write_bytes(b"en")
        with patch.object(p,"sidecar",return_value=self.pkg),patch.dict(os.environ,LOCALAPPDATA=str(self.base)):
            p.present(ui)
            next(b for b in ui.buttons if b.cget("text")=="保存到程序旁").invoke()
        self.assertEqual(p.load_package(self.pkg,with_language=True)[-2:],(None,"en"))
        file.write_bytes(b"zh")
        ui,click,boxes,rows=self.preview_controls()
        self.assertEqual(rows(),["界面语言"])
        boxes()["界面语言"].invoke()
        self.assertEqual(rows(),[])
        boxes()["界面语言"].invoke()
        click("查看合并")
        self.assertTrue(boxes()["界面语言"].instate(["disabled"]))
        click("查看替换")
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        self.assertEqual(file.read_bytes(),b"en",ui.msg.get())
        backup,=(file.parent/"layout-backups").glob("*.json")
        self.assertEqual(p.load_package(backup,with_language=True)[-1],"zh")
        with self.assertRaisesRegex(ValueError,"界面语言已变化"):
            p.apply(self.path,self.raw,self.alt,None,self.rules,confirmed=True,planned_language="zh",expected_language=b"zh")
        for value in ["EN","invalid",None,[]]:
            with self.assertRaises(ValueError):p.checked_language(value)

    def test_theme_migration(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        file=self.path.with_name("theme.txt")
        file.write_bytes(b"dark")
        with patch.object(p,"sidecar",return_value=self.pkg),patch.dict(os.environ,LOCALAPPDATA=str(self.base)):
            p.present(ui)
            next(b for b in ui.buttons if b.cget("text")=="保存到程序旁").invoke()
        self.assertEqual(p.load_package(self.pkg,with_theme=True)[-2:],(None,"dark"))
        file.write_bytes(b"system")
        ui,click,boxes,rows=self.preview_controls()
        self.assertEqual(rows(),["外观"])
        boxes()["外观"].invoke()
        self.assertEqual(rows(),[])
        boxes()["外观"].invoke()
        click("查看合并")
        self.assertTrue(boxes()["外观"].instate(["disabled"]))
        click("查看替换")
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        self.assertEqual(file.read_bytes(),b"dark",ui.msg.get())
        backup,=(file.parent/"layout-backups").glob("*.json")
        self.assertEqual(p.load_package(backup,with_theme=True)[-1],"system")
        with self.assertRaisesRegex(ValueError,"外观已变化"):
            p.apply(self.path,self.raw,self.alt,None,self.rules,confirmed=True,planned_theme="light",expected_theme=b"system")
        with self.assertRaises(ValueError):p.checked_theme("invalid")

    def test_flow_migration(self):
        import notes_ui, text_flow
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        file=self.path.with_name("text-flow.json")
        steps=["strip","compact","unique"]
        text_flow.save(file,steps)
        for name in ["siyuan.dpapi","history.db","draft.txt"]:
            file.with_name(name).write_bytes(b"secret-fixture")
        with patch.object(p,"sidecar",return_value=self.pkg),patch.dict(os.environ,LOCALAPPDATA=str(self.base)):
            p.present(ui)
            next(b for b in ui.buttons if b.cget("text")=="保存到程序旁").invoke()
        self.assertNotIn(b"secret-fixture",self.pkg.read_bytes())
        self.assertEqual(p.load_package(self.pkg,with_flow=True)[3],steps)
        text_flow.save(file,["upper"])
        ui,click,boxes,rows=self.preview_controls()
        self.assertEqual(rows(),["文本流程 #1","文本流程 #2","文本流程 #3"])
        boxes()["文本流程"].invoke()
        self.assertEqual(rows(),[])
        boxes()["文本流程"].invoke()
        click("查看合并")
        self.assertTrue(boxes()["文本流程"].instate(["disabled"]))
        self.assertEqual(rows(),[])
        click("查看替换")
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        self.assertEqual(text_flow.load(file),steps,ui.msg.get())
        backup,=(file.parent/"layout-backups").glob("*.json")
        self.assertEqual(p.load_package(backup,with_flow=True)[3],["upper"])
        self.assertFalse(self.path.exists() or self.pin.exists())

    def test_flow_rollback(self):
        keys=list(p.DEFAULT_KEYS)
        keys[3]=(6,16384,113,1)
        file=self.path.with_name("text-flow.json")
        original=p._replace_checked
        def fail(dest,*args):
            if dest==file:raise OSError
            return original(dest,*args)
        with patch.object(p,"_replace_checked",side_effect=fail), self.assertRaisesRegex(ValueError,"撤销"):
            p.apply(self.path,self.raw,self.alt,None,self.rules,confirmed=True,planned_keys=keys,planned_flow=["strip"],planned_theme="dark")
        self.assertFalse(file.with_name("theme.txt").exists())
        self.assertFalse(any(f.exists() for f in (file,self.path,self.pin,file.with_name("hotkeys.tsv"))))
        backup,=(file.parent/"layout-backups").glob("*.json")
        self.assertEqual(p.load_package(backup,with_flow=True)[3],[])
        file.write_bytes(b'["url"]')
        with self.assertRaisesRegex(ValueError,"已变化"):
            p.apply(self.path,self.raw,self.alt,None,self.rules,confirmed=True,planned_flow=["upper"])
        self.assertFalse(self.path.exists())
        obj=json.loads(backup.read_bytes())
        for entry in (["shell"],["url"]*33,[{"private":"secret"}]):
            obj["text_flow"]=entry
            self.pkg.write_text(json.dumps(obj))
            with self.assertRaises(ValueError):p.load_package(self.pkg)
        obj.pop("theme")
        obj.update(version=6,text_flow=None)
        self.pkg.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):p.load_package(self.pkg)

    def test_neutral_export_preview_and_sidecar(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        pages=p.layout.Pages([("office","客户甲"),("files","项目乙")],
            {"winword.exe|内部讨论":"office","explorer.exe|*.pdf":"files","excel.exe":"office"})
        link="local-"+"a"*32
        self.alt[0].extend([None,(link,"保密草稿","设置")])
        original=p.layout.encode_layout(pages,self.alt)
        self.path.write_bytes(original)
        self.pin.write_bytes(p._pin_bytes(self.rules))
        private=["客户甲","项目乙","图钉","内部讨论","保密草稿"]
        target=self.base/"settings.json"
        def click(label):
            next(b for b in ui.buttons if b.cget("text")==label).invoke()
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(p,"sidecar",return_value=self.pkg),patch.object(
                p.filedialog,"asksaveasfilename",return_value=str(target)):
            p.present(ui)
            opt=next(w for w in ui.main.winfo_children() if isinstance(w,p.ttk.Checkbutton))
            table=next(w for row in ui.main.winfo_children() for w in row.winfo_children()
                       if isinstance(w,p.ttk.Treeview))
            def visible():
                return str([table.item(i,"values") for i in table.get_children()])
            self.assertFalse(opt.instate(["selected"]))
            self.assertTrue(all(term in visible() for term in private))
            opt.invoke()
            self.assertFalse(any(term in visible() for term in private))
            self.assertIn("快捷方式 01",visible())
            click("导出配置")
            click("保存到程序旁")
            self.assertEqual(self.pkg.read_bytes(),target.read_bytes())
            self.assertFalse(any(term in target.read_text("utf8") for term in private))
            rows,pins,keys=p.load_package(target,with_keys=True)
            self.assertEqual(rows[0][-1],(link,"快捷方式 01","设置"))
            self.assertIsNone(rows[0][-2])
            self.assertEqual(rows.pages.bindings,{"explorer.exe|*.pdf":"files","excel.exe":"office"})
            self.assertEqual(pins,self.rules)
            self.assertEqual(keys,p.DEFAULT_KEYS)
            opt.invoke()
            self.assertTrue(all(term in visible() for term in private))
            self.assertEqual(self.path.read_bytes(),original)

    def test_sidecar_conflicts(self):
        def save(rows,agree=lambda _:True):
            return p.save_sidecar(self.pkg,rows,self.rules,p.DEFAULT_KEYS,agree,lambda:None)
        with patch.object(p.tempfile,"NamedTemporaryFile",side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError,"只读"):save(self.orig)
        self.assertFalse(self.pkg.exists())
        self.assertEqual(save(self.orig),"已保存")
        old=self.pkg.read_bytes()
        self.assertEqual(save(self.orig,lambda _:self.fail()),"配置已是最新")
        self.assertEqual(save(self.alt,lambda _:False),"已取消更新")
        self.assertEqual(self.pkg.read_bytes(),old)
        self.assertEqual(save(self.alt),"已更新")
        self.assertEqual(p.load_package(self.pkg)[0][0][0],self.alt[0][0])
        def race(target):
            target.write_bytes(b"other")
            return True
        with self.assertRaisesRegex(ValueError,"变化"):save(self.orig,race)
        with self.assertRaises(ValueError):save(self.orig)
        self.assertEqual(self.pkg.read_bytes(),b"other")

    def test_sidecar_journey(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(label):
            next(b for b in ui.buttons if b.cget("text")==label).invoke()
        profile=self.base/"second"
        profile.mkdir()
        self.pin.write_bytes(p._pin_bytes(self.rules))
        self.pin.with_name("siyuan.dpapi").write_bytes(b"secret-fixture")
        self.pin.with_name("history.db").write_bytes(b"private-fixture")
        with patch.object(p,"sidecar",return_value=self.pkg),patch.dict(os.environ,LOCALAPPDATA=str(self.base)):
            p.present(ui)
            click("预览随包配置")
            self.assertIn("没有",ui.msg.get())
            click("保存到程序旁")
            data=self.pkg.read_bytes()
            self.assertNotIn(b"secret-fixture",data)
            self.assertNotIn(b"private-fixture",data)
            self.assertEqual(set(json.loads(data)),{"format","version","groups","pages","bindings","pins","hotkeys"})
        with patch.object(p,"sidecar",return_value=self.pkg),patch.dict(os.environ,LOCALAPPDATA=str(profile)),patch.object(p.messagebox,"askyesno",return_value=True):
            p.present(ui)
            click("预览随包配置")
            click("取消")
            self.assertFalse((profile/"FlowDeck/pins.tsv").exists())
            click("预览随包配置")
            click("备份并应用")
            self.assertEqual(p.current_pins(profile/"FlowDeck/pins.tsv")[1],self.rules,ui.msg.get())

    def test_recovery_sections(self):
        source=(p._validate(self.alt),self.rules,p.DEFAULT_KEYS)
        files={n:self.path.with_name(n) for n in p.SECTIONS}
        valid=p.repair_plan(files,source)
        for damaged in files:
            with self.subTest(damaged=damaged):
                for name,path in files.items():
                    path.write_bytes(valid[name] if name!=damaged else b"\xff\x00truncated")
                bad=p.damaged_sections(self.path.parent)
                self.assertEqual(bad,{damaged:b"\xff\x00truncated"})
                with self.assertRaises(ValueError):p.repair(self.path.parent,bad,source)
                self.assertEqual(files[damaged].read_bytes(),bad[damaged])
                backup=p.repair(self.path.parent,bad,(self.orig,[],p.DEFAULT_KEYS),confirmed=True)
                self.assertEqual([x.name for x in backup.iterdir()],[damaged])
                self.assertEqual((backup/damaged).read_bytes(),bad[damaged])
                self.assertFalse(p.damaged_sections(self.path.parent))
                for name,path in files.items():
                    if name!=damaged:self.assertEqual(path.read_bytes(),valid[name])

    def test_transient_repair_rollback_lock(self):
        folder=self.path.parent
        for name in p.SECTIONS:(folder/name).write_bytes(b"bad")
        bad=p.damaged_sections(folder)
        replace=p.os.replace
        attempts=[]
        def locked(src,dest):
            if dest.name=="hotkeys.tsv":raise PermissionError()
            if dest==self.pin and Path(src).read_bytes()==b"bad":
                attempts.append(dest)
                if len(attempts)==1:
                    err=PermissionError()
                    err.winerror=32
                    raise err
            replace(src,dest)
        with patch.object(p.os,"replace",side_effect=locked):
            with self.assertRaisesRegex(ValueError,"已撤销"):
                p.repair(folder,bad,(self.orig,self.rules,p.DEFAULT_KEYS),confirmed=True)
        self.assertEqual(len(attempts),2)
        self.assertEqual(p.damaged_sections(folder),bad)

    def test_retry_checks_for_external_edit(self):
        self.pin.write_bytes(b"before")
        def locked(src,dest):
            dest.write_bytes(b"other")
            err=PermissionError()
            err.winerror=32
            raise err
        with patch.object(p.os,"replace",side_effect=locked) as write:
            with self.assertRaisesRegex(ValueError,"已变化"):
                p._replace_checked(self.pin,p._snapshot,b"before",b"new")
            write.assert_called_once()
        self.assertEqual(self.pin.read_bytes(),b"other")

    def test_recovery_failure_and_stale_preview(self):
        folder=self.path.parent
        source=(self.orig,self.rules,p.DEFAULT_KEYS)
        for name in p.SECTIONS:(folder/name).write_bytes(b"bad")
        bad=p.damaged_sections(folder)
        self.assertEqual(len(bad),3)
        with self.assertRaises(ValueError):p.repair(folder,bad,(self.orig,[],None),confirmed=True)
        self.assertFalse((folder/"layout-backups").exists())
        replace=p._replace_checked
        def fail(path,*args):
            if path.name=="hotkeys.tsv":raise PermissionError()
            replace(path,*args)
        with patch.object(p,"_replace_checked",side_effect=fail):
            with self.assertRaisesRegex(ValueError,"已撤销"):
                p.repair(folder,bad,source,confirmed=True)
        self.assertEqual(p.damaged_sections(folder),bad)
        self.pin.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"已变化"):
            p.repair(folder,bad,source,confirmed=True)
        self.assertEqual(self.pin.read_bytes(),b"changed")

    def test_optional_repair_old_package_stale_and_rollback(self):
        folder=self.path.parent
        files={"theme.txt":b"bad","language.txt":b"broken","text-flow.json":b"["}
        for name,data in files.items():(folder/name).write_bytes(data)
        bad=p.damaged_sections(folder,optional=True)
        source=(self.orig,[],p.DEFAULT_KEYS,["upper"],"dark","en")
        with self.assertRaisesRegex(ValueError,"缺少界面语言"):
            p.repair(folder,bad,source[:-1],confirmed=True)
        self.assertFalse((folder/"layout-backups").exists())
        original=p._replace_checked
        def write(dest,*args):
            if dest.name=="language.txt":raise PermissionError()
            original(dest,*args)
        with patch.object(p,"_replace_checked",side_effect=write):
            with self.assertRaisesRegex(ValueError,"已撤销"):
                p.repair(folder,bad,source,confirmed=True)
        self.assertEqual(p.damaged_sections(folder,optional=True),files)
        (folder/"theme.txt").write_bytes(b"system")
        with self.assertRaisesRegex(ValueError,"已变化"):
            p.repair(folder,bad,source,confirmed=True)
        self.assertEqual((folder/"theme.txt").read_bytes(),b"system")

    def test_optional_repair_window(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(text):
            next(btn for btn in ui.buttons if btn.cget("text")==text).invoke()
        folder=self.path.parent
        damaged={"theme.txt":b"bad","text-flow.json":b"[","language.txt":b"\xff"}
        for name,data in damaged.items():(folder/name).write_bytes(data)
        self.pin.write_bytes(p._pin_bytes(self.rules))
        p.export_package(self.pkg,self.alt,[],keys=p.DEFAULT_KEYS,
                         flow=["strip","unique"],theme="dark",language="en")
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilename",return_value=str(self.pkg)),patch.object(
                p.messagebox,"askyesno",side_effect=[False,True]):
            p.present(ui)
            self.assertIn("导出配置",[b.cget("text") for b in ui.buttons])
            click("修复跳过的配置")
            click("预览默认值")
            click("取消")
            click("选择备份")
            click("留存并修复")
            self.assertFalse((folder/"layout-backups").exists())
            click("留存并修复")
            self.assertIn("已修复",ui.msg.get())
        backup,=(folder/"layout-backups").iterdir()
        self.assertEqual({f.name:f.read_bytes() for f in backup.iterdir()},damaged)
        self.assertEqual(p.current_theme(folder/"theme.txt")[1],"dark")
        self.assertEqual(p.current_language(folder/"language.txt")[1],"en")
        self.assertEqual(p.current_flow(folder/"text-flow.json")[1],["strip","unique"])
        self.assertEqual(p.current_pins(self.pin)[1],self.rules)
        self.assertFalse(self.path.exists())

    def test_repair_window(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(text):
            next(btn for btn in ui.buttons if btn.cget("text")==text).invoke()
        p.export_package(self.pkg,self.alt,self.rules,keys=p.DEFAULT_KEYS)
        self.path.write_bytes(b"broken")
        self.pin.write_bytes(b"invalid")
        self.path.with_name("hotkeys.tsv").write_bytes(b"\xff")
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilename",return_value=str(self.pkg)),patch.object(
                p.messagebox,"askyesno",side_effect=[False,True]) as confirm_repair:
            p.present(ui)
            click("预览默认值")
            click("取消")
            click("选择备份")
            grids=[child for frame in ui.main.winfo_children() for child in frame.winfo_children()
                   if isinstance(child,p.ttk.Treeview)]
            rows=[grids[0].item(i,"values") for i in grids[0].get_children()]
            self.assertIn(("置顶规则","pins.tsv","WORD.EXE / Office:Main"),rows)
            self.assertIn(("常用动作 #1","layout.tsv","置顶窗口 / 图钉"),rows)
            click("留存并修复")
            self.assertIn(self.pkg.name,confirm_repair.call_args.args[1])
            self.assertFalse((self.path.parent/"layout-backups").exists())
            self.assertEqual(self.path.read_bytes(),b"broken")
            click("留存并修复")
            self.assertIn("已修复",ui.msg.get())
            self.assertEqual(p.current(self.path)[1],self.alt)
            self.assertEqual(p.current_pins(self.pin)[1],self.rules)
            self.assertEqual(p.current_keys(self.path.with_name("hotkeys.tsv"))[1],p.DEFAULT_KEYS)
            self.assertIn("导出配置",[b.cget("text") for b in ui.buttons])

    def test_ui_conflict_merge_replace_and_restore(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(text):
            next(btn for btn in ui.buttons if btn.cget("text")==text).invoke()
        self.alt[0].append(("计算器","算一下","设置"))
        p.export_package(self.pkg,self.alt,self.rules,keys=p.DEFAULT_KEYS)
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilename",return_value=str(self.pkg)) as pick,patch.object(
                p.messagebox,"askyesno",return_value=True):
            p.present(ui)
            click("导入并预览")
            click("查看合并")
            click("取消")
            self.assertFalse(self.path.exists())
            click("导入并预览")
            click("查看合并")
            click("备份并应用")
            merged=p.current(self.path)[1]
            self.assertEqual(merged[0][0],self.orig[0][0])
            self.assertIn(self.alt[0][-1],merged[0])
            click("导入并预览")
            click("备份并应用")
            self.assertEqual(p.current(self.path)[1],self.alt)
            backups=(self.path.parent/"layout-backups").glob("*.json")
            pick.return_value=str(next(f for f in backups if p.load_package(f)[0]==merged))
            click("恢复备份")
            click("备份并应用")
            self.assertEqual(p.current(self.path)[1],merged)

    def preview_controls(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(label):
            next(b for b in ui.buttons if b.cget("text")==label).invoke()
        def boxes():
            return {w.cget("text"):w for row in ui.main.winfo_children() for w in row.winfo_children()
                    if isinstance(w,p.ttk.Checkbutton)}
        def rows():
            grid=next(w for row in ui.main.winfo_children() for w in row.winfo_children()
                      if isinstance(w,p.ttk.Treeview))
            return [grid.item(row,"values")[0] for row in grid.get_children()]
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilename",return_value=str(self.pkg)):
            p.present(ui)
            click("导入并预览")
        return ui,click,boxes,rows

    def test_merge_action_styles_without_moving(self):
        self.orig.pages.bindings={"reader.exe":"office"}
        p.layout.save(self.path,None,self.orig,self.orig.pages)
        before=self.path.read_bytes()
        private=self.path.parent/"HistoryLab"/"history-v1.bin"
        private.parent.mkdir()
        private.write_bytes(b"private fixture")
        incoming=p.current(self.path)[1]
        incoming.pages.bindings={"reader.exe":"files"}
        first,second=incoming[0][:2]
        changed=(first[0],"我的入口",second[2])
        incoming[0][0]=changed
        incoming[0][1]=(second[0],"另一个入口",first[2])
        p.layout.move_item(incoming,0,0,1,15)
        p.export_package(self.pkg,incoming,[])
        self.assertNotIn(b"private fixture",self.pkg.read_bytes())
        ui,click,boxes,rows=self.preview_controls()
        click("查看合并")
        self.assertEqual(rows(),[])
        click("选择名称和图标…")
        self.assertEqual(len(rows()),2)
        click("采用迁入")
        click("更新预览")
        self.assertEqual(rows(),[first[0]])
        click("选择关联…")
        click("采用迁入")
        click("更新预览")
        click("选择名称和图标…")
        click("全选")
        click("采用迁入")
        click("放弃本次选择")
        self.assertEqual(set(rows()),{"应用 · reader.exe",first[0]})
        boxes()["动作盘和应用关联"].invoke()
        self.assertEqual(rows(),[])
        boxes()["动作盘和应用关联"].invoke()
        self.assertEqual(self.path.read_bytes(),before)
        with patch.object(p.messagebox,"askyesno",return_value=True) as ask:
            click("备份并应用")
            self.assertIn("1 个采用迁入",ask.call_args.args[1])
            self.assertIn("1 条采用迁入",ask.call_args.args[1])
        reopened=p.current(self.path)[1]
        self.assertEqual(reopened[0][:2],[changed,second])
        self.assertEqual(reopened[1:],self.orig[1:])
        self.assertEqual(reopened.pages.bindings,incoming.pages.bindings)
        self.assertEqual(private.read_bytes(),b"private fixture")
        backup,=(self.path.parent/"layout-backups").glob("*.json")
        self.assertNotIn(b"private fixture",backup.read_bytes())
        self.assertEqual(p.load_package(backup)[0],self.orig)

    def test_binding_conflict_choices(self):
        local={"explorer.exe|*.pdf":"files","word.exe":"office"}
        remote={"explorer.exe|*.pdf":"office","word.exe":"files"}
        self.orig.pages.bindings=local.copy()
        p.layout.save(self.path,None,self.orig,self.orig.pages)
        before=self.path.read_bytes()
        incoming=p.current(self.path)[1]
        incoming.pages.bindings=remote.copy()
        p.export_package(self.pkg,incoming,[])
        ui,click,boxes,rows=self.preview_controls()
        click("查看合并")
        self.assertEqual(rows(),[])
        self.assertNotIn("备份并应用",[b.cget("text") for b in ui.buttons])
        click("选择关联…")
        self.assertEqual(rows(),sorted(local))
        click("采用迁入")
        click("更新预览")
        self.assertEqual(rows(),["应用 · explorer.exe|*.pdf"])
        click("选择关联…")
        click("全选")
        click("采用迁入")
        click("放弃本次选择")
        self.assertEqual(rows(),["应用 · explorer.exe|*.pdf"])
        boxes()["动作盘和应用关联"].invoke()
        self.assertEqual(rows(),[])
        boxes()["动作盘和应用关联"].invoke()
        click("查看替换")
        self.assertEqual(len(rows()),2)
        click("查看合并")
        self.assertEqual(rows(),["应用 · explorer.exe|*.pdf"])
        with patch.object(p.messagebox,"askyesno",side_effect=[False,True]) as confirm:
            click("备份并应用")
            self.assertEqual(self.path.read_bytes(),before)
            self.assertFalse((self.path.parent/"layout-backups").exists())
            click("备份并应用")
            self.assertIn("1 条采用迁入",confirm.call_args.args[1])
        reopened=p.current(self.path)[1]
        self.assertEqual(reopened,self.orig)
        self.assertEqual(reopened.pages.bindings,{**local,"explorer.exe|*.pdf":"office"})
        backup,=(self.path.parent/"layout-backups").glob("*.json")
        self.assertEqual(p.load_package(backup)[0].pages.bindings,local)

    def test_binding_conflict_target_on_added_page(self):
        self.orig.pages.bindings={"reader.exe":"office"}
        p.layout.save(self.path,None,self.orig,self.orig.pages)
        pages=p.layout.Pages(self.orig.pages+[("extra","阅读")],{"reader.exe":"extra"})
        p.export_package(self.pkg,self.orig+[[]],[],pages=pages)
        ui,click,boxes,rows=self.preview_controls()
        click("查看合并")
        click("选择关联…")
        click("采用迁入")
        click("保留本机")
        click("更新预览")
        self.assertNotIn("应用 · reader.exe",rows())
        click("选择关联…")
        click("采用迁入")
        click("更新预览")
        self.assertIn("应用 · reader.exe",rows())
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        result=p.current(self.path)[1]
        self.assertEqual(result.pages[-1],("extra","阅读"))
        self.assertEqual(result.pages.bindings,{"reader.exe":"extra"})

    def test_selective_restore(self):
        keys=list(p.DEFAULT_KEYS)
        keys[3]=(6,16384,113,1)
        p.export_package(self.pkg,self.alt,self.rules,keys=keys)
        exact=[("word.exe","@fd1:"+"b"*64+":Office:Main")]
        self.pin.write_bytes(p._pin_bytes(exact))
        hotkeys=self.path.with_name("hotkeys.tsv")
        hotkeys.write_bytes("".join("\t".join(map(str,k))+"\r\n" for k in p.DEFAULT_KEYS).encode())
        before=hotkeys.read_bytes()
        ui,click,boxes,rows=self.preview_controls()
        self.assertTrue(all(b.instate(["selected"]) for b in boxes().values()))
        self.assertIn("扩大范围 #1",rows())
        for name in ("置顶规则","快捷键","动作盘和应用关联"):boxes()[name].invoke()
        self.assertEqual(rows(),[])
        self.assertNotIn("备份并应用",[b.cget("text") for b in ui.buttons])
        boxes()["动作盘和应用关联"].invoke()
        click("查看合并")
        self.assertTrue(boxes()["快捷键"].instate(["disabled","!selected"]))
        click("查看替换")
        self.assertTrue(boxes()["快捷键"].instate(["!disabled","!selected"]))
        self.assertNotIn("扩大范围 #1",rows())
        self.assertNotIn("截图主键",rows())
        with patch.object(p.messagebox,"askyesno",return_value=True) as confirm:
            click("备份并应用")
        self.assertIn("仅更新动作盘和应用关联",confirm.call_args.args[1])
        self.assertNotIn("全部同类窗口",confirm.call_args.args[1])
        self.assertNotIn("重启",ui.msg.get())
        self.assertEqual(p.current(self.path)[1],self.alt)
        self.assertEqual(self.pin.read_bytes(),p._pin_bytes(exact))
        self.assertEqual(hotkeys.read_bytes(),before)
        backup,=list((self.path.parent/"layout-backups").glob("*.json"))
        self.assertEqual(p.load_package(backup,with_keys=True),(self.orig,exact,p.DEFAULT_KEYS))

    def test_selective_merge_with_full_layout(self):
        def group(items):return [[(a,a,a) for a in items],[],[]]
        pages=p.layout.DEFAULT_PAGES+[(f"p{i}",f"页{i}") for i in range(10)]
        p.layout.save(self.path,None,group(p.layout.BUILTIN[:12])+[[] for _ in range(10)],pages=pages)
        before=self.path.read_bytes()
        p.export_package(self.pkg,group(p.layout.BUILTIN[12:13]),self.rules)
        ui,click,boxes,rows=self.preview_controls()
        boxes()["动作盘和应用关联"].invoke()
        click("查看合并")
        self.assertEqual(rows(),["置顶规则 #1","置顶规则 #2"])
        boxes()["动作盘和应用关联"].invoke()
        self.assertIn("超过 12 页",ui.msg.get())
        self.assertTrue(boxes()["动作盘和应用关联"].instate(["!selected"]))
        with patch.object(p.messagebox,"askyesno",return_value=True) as confirm:
            click("备份并应用")
        self.assertIn("仅更新置顶规则",confirm.call_args.args[1])
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(p.current_pins(self.pin)[1],self.rules)
        self.assertFalse(self.path.with_name("hotkeys.tsv").exists())

    def test_selective_new_profile_processes(self):
        import subprocess,sys
        common="""
import sys,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import portable_ui as p
base=Path(os.environ['LOCALAPPDATA'])/'FlowDeck'
base.mkdir(exist_ok=True,parents=True)
path=base/'layout.tsv'
pin=base/'pins.tsv'
keys=base/'hotkeys.tsv'
pkg=Path(sys.argv[2])
custom=list(p.DEFAULT_KEYS)
custom[3]=(6,16384,113,1)
local=b''.join(('\\t'.join(map(str,k))+'\\r\\n').encode() for k in custom)
rules=[('word.exe','Office:Main')]
"""
        def run(profile,script):
            env=dict(os.environ,LOCALAPPDATA=str(self.base/profile),APPDATA=str(self.base/profile))
            result=subprocess.run([sys.executable,"-B","-X","utf8","-c",common+script,
                str(Path(p.__file__).parent),str(self.pkg)],env=env,capture_output=True,timeout=40,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            self.assertEqual(result.returncode,0,result.stderr.decode("utf-8","replace"))
        run("old","""
groups=p.current(path)[1]
action=groups[0][0][0]
groups[0][0]=(action,"原机入口","设置")
groups.pages.bindings["word.exe"]=groups.pages[0][0]
p.layout.save(path,None,groups,pages=groups.pages)
pin.write_bytes(p._pin_bytes(rules))
p.export_package(pkg,p.current(path)[1],p.current_pins(pin)[1],keys=p.current_keys(keys)[1])
""")
        run("new","""
import notes_ui
from unittest.mock import patch
keys.write_bytes(local)
ui=notes_ui.Window()
ui.root.withdraw()
def click(label):next(b for b in ui.buttons if b.cget("text")==label).invoke()
with patch.object(p.filedialog,'askopenfilename',return_value=str(pkg)),patch.object(p.messagebox,'askyesno',return_value=True):
    p.present(ui)
    click("导入并预览")
    next(b for row in ui.main.winfo_children() for b in row.winfo_children()
         if isinstance(b,p.ttk.Checkbutton) and b.cget("text")=="快捷键").invoke()
    click("备份并应用")
    assert path.exists() and pin.exists(),ui.msg.get()
ui.close()
""")
        run("new","""
groups=p.current(path)[1]
assert groups[0][0][1:] == ("原机入口","设置")
assert groups.pages.bindings["word.exe"]==groups.pages[0][0]
assert p.current_pins(pin)[1]==rules
assert keys.read_bytes()==local
backup,=(base/'layout-backups').glob('*.json')
before,pins,saved=p.load_package(backup,with_keys=True)
assert not pins and saved==tuple(custom) and before[0][0]!=groups[0][0]
""")

    def test_selective_legacy(self):
        self.pin.write_bytes(p._pin_bytes(self.rules))
        self.pkg.write_text(json.dumps(dict(format=p.FORMAT,version=1,groups=self.alt)))
        ui,click,boxes,rows=self.preview_controls()
        for name in ("置顶规则","快捷键"):
            self.assertTrue(boxes()[name].instate(["disabled","!selected"]))
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        self.assertEqual(p.current(self.path)[1],self.alt)
        self.assertEqual(self.pin.read_bytes(),p._pin_bytes(self.rules))
        self.assertFalse(self.path.with_name("hotkeys.tsv").exists())

    def test_selective_sidecar_stale(self):
        p.export_package(self.pkg,self.alt,self.rules,keys=p.DEFAULT_KEYS)
        ui,click,boxes,rows=self.preview_controls()
        click("取消")
        with patch.object(p,"sidecar",return_value=self.pkg):
            click("预览随包配置")
        boxes()["动作盘和应用关联"].invoke()
        self.assertEqual(rows(),["置顶规则 #1","置顶规则 #2"])
        p.layout.save(self.path,None,self.alt)
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        self.assertIn("预览后",ui.msg.get())
        self.assertFalse(self.pin.exists())
        self.assertFalse((self.path.parent/"layout-backups").exists())
        self.assertEqual(p.current(self.path)[1],self.alt)

    def test_selective_keys_only(self):
        keys=list(p.DEFAULT_KEYS)
        keys[3]=(6,16384,113,1)
        p.export_package(self.pkg,self.alt,self.rules,keys=keys)
        ui,click,boxes,rows=self.preview_controls()
        for name in ("动作盘和应用关联","置顶规则"):boxes()[name].invoke()
        self.assertEqual(rows(),["截图主键"])
        with patch.object(p.messagebox,"askyesno",return_value=True):
            click("备份并应用")
        self.assertIn("重启",ui.msg.get())
        self.assertEqual(p.current_keys(self.path.with_name("hotkeys.tsv"))[1],tuple(keys))
        self.assertFalse(self.path.exists() or self.pin.exists())

    def test_preview_pin_scope_expansion(self):
        import notes_ui
        exact=[("word.exe","@fd1:"+"b"*64+":Office:Main")]
        self.pin.write_bytes(p._pin_bytes(exact))
        p.export_package(self.pkg,self.orig,self.rules)
        self.assertEqual(p.expanded_pin_scopes(exact,list(reversed(self.rules))),self.rules[:1])
        self.assertFalse(p.expanded_pin_scopes(self.rules,exact))
        self.assertFalse(p.expanded_pin_scopes(exact,exact))
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(name):
            next(b for b in ui.buttons if b.cget("text")==name).invoke()
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilename",return_value=str(self.pkg)),patch.object(
                p.messagebox,"askyesno",side_effect=[False,True]) as confirm:
            p.present(ui)
            click("导入并预览")
            table=next(w for f in ui.main.winfo_children() for w in f.winfo_children() if isinstance(w,p.ttk.Treeview))
            first,second=table.get_children()
            self.assertEqual(table.item(first,"values"),("扩大范围 #1","word.exe  /  Office:Main · 精确标题 #bbbbbbbb",
                                                       "WORD.EXE  /  Office:Main · 全部标题"))
            self.assertEqual(table.item(second,"values"),("置顶规则 #2","—","app.exe  /  #32770 · 全部标题"))
            table.selection_set(first)
            ui.root.update()
            self.assertTrue(any("应用后 WORD.EXE" in w.cget("text") for w in ui.main.winfo_children()
                                if isinstance(w,p.ttk.Label)))
            click("备份并应用")
            self.assertIn("全部同类窗口",confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs["default"],"no")
            self.assertEqual(p.current_pins(self.pin)[1],exact)
            self.assertFalse(self.path.exists())
            click("备份并应用")
            self.assertEqual(p.current_pins(self.pin)[1],self.rules)
            backup=next((self.path.parent/"layout-backups").glob("*.json"))
            self.assertEqual(p.load_package(backup)[1],exact)

    def test_preview_and_confirm_keys(self):
        import notes_ui
        keys=list(p.DEFAULT_KEYS)
        keys[3]=(6,16384,113,0)
        p.export_package(self.pkg,self.orig,[],keys=keys)
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def widgets(parent):
            for w in parent.winfo_children():
                yield w
                yield from widgets(w)
        def click(label):
            next(w for w in widgets(ui.root) if isinstance(w,p.ttk.Button) and w.cget("text")==label).invoke()
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(p.filedialog,"askopenfilename",return_value=str(self.pkg)),patch.object(p.messagebox,"askyesno",side_effect=[False,True]):
            p.present(ui)
            click("导入并预览")
            grid=next(w for w in widgets(ui.root) if isinstance(w,p.ttk.Treeview))
            rows=[grid.item(i,"values") for i in grid.get_children()]
            self.assertEqual(rows,[("截图主键","F1  /  启用","F2  /  关闭")])
            dest=self.path.with_name("hotkeys.tsv")
            click("备份并应用")
            self.assertFalse(dest.exists())
            click("备份并应用")
            self.assertEqual(p.current_keys(dest)[1],tuple(keys))
            self.assertIn("重启",ui.msg.get())

    def link_fixture(self):
        keys=["local-"+str(i)*32 for i in range(1,4)]
        for i,key in enumerate(keys):
            self.orig[i].append((key,"入口"+str(i),"设置"))
        p.layout.save(self.path,None,self.orig,pages=self.orig.pages)
        return keys

    def test_broken_link_status(self):
        with patch.object(p,"_fixed_drive",return_value=False) as drive,patch.object(Path,"lstat") as read:
            for value in ("https://example.org","//server/share/file","C:/../file","bad"):
                self.assertIsNone(p._local_status(value))
            drive.assert_not_called()
            self.assertIsNone(p._local_status("Z:/file"))
            read.assert_not_called()
        from types import SimpleNamespace
        with patch.object(p,"_fixed_drive",return_value=True),patch.object(Path,"lstat",return_value=SimpleNamespace(st_file_attributes=1024)) as read:
            self.assertIsNone(p._local_status("C:/junction/file"))
            read.assert_called_once()

    def test_repair_links_rollback(self):
        a,b,c=self.link_fixture()
        raw=self.path.read_bytes()
        folder=self.path.parent/"shortcuts"
        folder.mkdir()
        old=self.base/"old"
        for key in (a,b):(folder/key).write_bytes(str(old/key).encode())
        broken,previous,_=p.broken_links(self.path,p.current(self.path)[1])
        self.assertEqual(set(broken),{a,b})
        targets={a:str(self.base),b:str(self.path)}
        replace=p._replace_checked
        def fail(dest,*args):
            if dest.name==b:raise PermissionError
            replace(dest,*args)
        with patch.object(p,"_replace_checked",side_effect=fail),self.assertRaises(PermissionError):
            p.repair_links(self.path,raw,previous,targets,confirmed=True)
        self.assertEqual((folder/a).read_bytes(),previous[a])
        (folder/b).write_bytes(str(old/"other").encode())
        with self.assertRaisesRegex(ValueError,"记录已变化"):
            p.repair_links(self.path,raw,previous,targets,confirmed=True)
        self.assertEqual((folder/a).read_bytes(),previous[a])
        self.assertEqual((folder/b).read_text("utf8"),str(old/"other"))

    def test_broken_link_window(self):
        import notes_ui
        a,b,c=self.link_fixture()
        raw=self.path.read_bytes()
        folder=self.path.parent/"shortcuts"
        folder.mkdir()
        old=self.base/"old"/"实际名称.txt"
        new=self.base/old.name
        new.write_bytes(b"untouched")
        (folder/a).write_bytes(str(old).encode())
        (folder/b).write_bytes(str(self.base).encode())
        (folder/c).write_bytes(b"https://example.org")
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(name):next(b for b in ui.buttons if b.cget("text")==name).invoke()
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilenames",side_effect=[[str(new.with_suffix(".docx"))],[str(new)],[str(new)]]),patch.object(
                p.messagebox,"askyesno",side_effect=[False,True,True]):
            with patch.object(p,"_local_status") as status:
                p.present(ui)
                status.assert_not_called()
            click("检查本机路径")
            self.assertIn("发现 1 个",ui.msg.get())
            click("批量匹配文件…")
            self.assertIn("新匹配 0",ui.msg.get())
            click("批量匹配文件…")
            click("确认保存")
            self.assertEqual((folder/a).read_bytes(),str(old).encode())
            old.parent.mkdir()
            old.write_bytes(b"restored")
            click("确认保存")
            self.assertIn("已恢复",ui.msg.get())
            self.assertEqual((folder/a).read_bytes(),str(old).encode())
            old.unlink()
            click("取消")
            click("检查本机路径")
            click("批量匹配文件…")
            click("确认保存")
            self.assertEqual((folder/a).read_bytes(),str(new).encode())
            self.assertEqual((folder/b).read_bytes(),str(self.base).encode())
            self.assertEqual((folder/c).read_bytes(),b"https://example.org")
            self.assertEqual(self.path.read_bytes(),raw)
            self.assertEqual(new.read_bytes(),b"untouched")

    def test_match_files_unique_only(self):
        def make(name):
            file=self.base/name
            file.write_bytes(b"sample")
            return file
        a,b,c,d=map(make,["Plan.txt","Plan.md","归档 01.xlsx","数据.csv"])
        missing=dict(a=("A","PLAN"),b=("B","归档 01"),c=("C","数据.csv"))
        self.assertEqual(p.match_files(missing,{},[a,b,c,d,c]),({"b":str(c),"c":str(d)},{"a"}))
        manual={"a":"https://example.org"}
        self.assertEqual(p.match_files(missing,manual,[a,c]),({"b":str(c)},set()))
        self.assertEqual(p.match_files(missing,{"a":str(c)},[c]),({},{"b"}))
        missing["d"]=("D","Plan.txt")
        self.assertEqual(p.match_files(missing,{},[a,b]),({},{"a","d"}))
        missing["e"]=("E","归档 01")
        self.assertEqual(p.match_files(missing,{},[c]),({},{"b","e"}))

    def test_match_files_review_and_commit(self):
        import notes_ui
        first,second,third=self.link_fixture()
        original=self.path.read_bytes()
        folder=self.path.parent/"shortcuts"
        files=[self.base/name for name in ("入口0.txt","入口1.xlsx","入口2.docx","入口2.pdf")]
        for file in files:file.write_bytes(b"unchanged")
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(name):next(b for b in ui.buttons if b.cget("text")==name).invoke()
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilenames",return_value=tuple(map(str,files))),patch.object(
                p.simpledialog,"askstring",return_value="https://example.org"),patch.object(
                p.messagebox,"askyesno",side_effect=[False,True,True,True]):
            p.present(ui)
            click("补齐目标 · 3")
            click("批量匹配文件…")
            self.assertIn("新匹配 2 项，冲突 1 项",ui.msg.get())
            click("HTTPS 网页…")
            click("撤回匹配")
            self.assertIn("保留 1 项",ui.msg.get())
            click("批量匹配文件…")
            self.assertIn("新匹配 1 项",ui.msg.get())
            click("确认保存")
            self.assertFalse(folder.exists())
            moved=files[1].rename(self.base/"moved.xlsx")
            click("确认保存")
            self.assertIn("已不可用",ui.msg.get())
            files[1].mkdir()
            click("确认保存")
            self.assertIn("已不可用",ui.msg.get())
            self.assertFalse(folder.exists())
            files[1].rmdir()
            moved.rename(files[1])
            click("确认保存")
            self.assertEqual((folder/first).read_text("utf8"),"https://example.org")
            self.assertEqual((folder/second).read_text("utf8"),str(files[1]))
            self.assertFalse((folder/third).exists())
        self.assertEqual(self.path.read_bytes(),original)
        self.assertTrue(all(file.read_bytes()==b"unchanged" for file in files))

    def test_relink_ui_private_roundtrip(self):
        import notes_ui
        first,second,third=self.link_fixture()
        folder=self.path.parent/"shortcuts"
        original=self.path.read_bytes()
        file=self.base/"个人 文件样本.txt"
        file.write_bytes(b"untouched")
        url="https://example.invalid/private-path"
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(name):
            next(b for b in ui.buttons if b.cget("text")==name).invoke()
        with patch.dict(os.environ,LOCALAPPDATA=str(self.base)),patch.object(
                p.filedialog,"askopenfilename",return_value=file.as_posix()),patch.object(
                p.filedialog,"askdirectory",return_value=self.base.as_posix()),patch.object(
                p.simpledialog,"askstring",return_value=url),patch.object(
                p.messagebox,"askyesno",side_effect=[False,True,True]):
            p.present(ui)
            click("补齐目标 · 3")
            click("程序或文件…")
            click("取消")
            self.assertFalse(folder.exists())
            click("补齐目标 · 3")
            click("程序或文件…")
            click("文件夹…")
            click("确认保存")
            self.assertFalse(folder.exists())
            click("确认保存")
            self.assertEqual((folder/first).read_text(encoding="utf8"),str(file))
            self.assertEqual((folder/second).read_text(encoding="utf8"),str(self.base))
            self.assertFalse((folder/third).exists())
            click("补齐目标 · 1")
            click("HTTPS 网页…")
            click("清除选择")
            click("确认保存")
            self.assertFalse((folder/third).exists())
            click("HTTPS 网页…")
            click("确认保存")
            self.assertEqual((folder/third).read_text(encoding="utf8"),url)
            self.assertFalse(any("补齐目标" in b.cget("text") for b in ui.buttons))
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(file.read_bytes(),b"untouched")
        p.export_package(self.pkg,p.current(self.path)[1],[])
        data=self.pkg.read_text(encoding="utf8")
        for private in (file.name,url,self.base.name):
            self.assertNotIn(private,data)
        incoming,_=p.load_package(self.pkg)
        self.assertEqual(list(p.missing_links(self.base/"new"/"layout.tsv",incoming)),[first,second,third])

    def test_relink_preview_to_new_profile(self):
        import notes_ui
        first,second,third=self.link_fixture()
        p.export_package(self.pkg,self.orig,[])
        target=self.base/"new computer"
        path=target/"FlowDeck"/"layout.tsv"
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def click(name):next(b for b in ui.buttons if b.cget("text")==name).invoke()
        def labels():return [w.cget("text") for w in ui.main.winfo_children() if isinstance(w,p.ttk.Label)]
        with patch.dict(os.environ,LOCALAPPDATA=str(target)),patch.object(p.filedialog,
                "askopenfilename",return_value=str(self.pkg)),patch.object(p.messagebox,"askyesno",return_value=True):
            p.present(ui)
            click("导入并预览")
            self.assertIn("缺少 3 个快捷方式目标",str(labels()))
            self.assertFalse(path.exists())
            click("备份并应用")
            self.assertEqual(p.current(path)[1],self.orig)
            click("补齐目标 · 3")
            ui.root.update_idletasks()
            self.assertTrue(all(b.winfo_reqwidth()>0 for b in ui.buttons))
            self.assertLessEqual(ui.root.winfo_reqwidth(),ui.root.winfo_screenwidth())
            url="https://example.invalid/"+"abcdef"*45
            with patch.object(p.simpledialog,"askstring",return_value=url):click("HTTPS 网页…")
            table=next(w for row in ui.main.winfo_children() for w in row.winfo_children() if isinstance(w,p.ttk.Treeview))
            table.selection_set(table.get_children()[0])
            ui.root.update()
            detail=next(w for w in ui.main.winfo_children() if isinstance(w,p.ttk.Entry))
            self.assertEqual(detail.get(),url)
            self.assertTrue(detail.instate(["readonly"]))
            click("确认保存")
            self.assertEqual(list(p.missing_links(path,p.current(path)[1])),[second,third])
            self.assertEqual((path.parent/"shortcuts"/first).read_text(encoding="utf8"),url)
            self.assertFalse((self.path.parent/"shortcuts").exists())

    def test_relink_rollback_keeps_concurrent_edit(self):
        first,second,third=self.link_fixture()
        raw=self.path.read_bytes()
        folder=self.path.parent/"shortcuts"
        changed=b"https://example.invalid/new"
        real=p._publish_new
        def blocked(path,*args,**kwargs):
            if path==folder/third:
                (folder/first).write_bytes(changed)
                raise PermissionError()
            return real(path,*args,**kwargs)
        targets=dict.fromkeys((first,second,third),"https://example.invalid/original")
        with patch.object(p,"_publish_new",blocked),self.assertRaisesRegex(ValueError,"未能撤回"):
            p.bind_missing(self.path,raw,targets,confirmed=True)
        self.assertEqual((folder/first).read_bytes(),changed)
        self.assertEqual(list(folder.iterdir()),[folder/first])

    def test_relink_rollback_keeps_replacement_and_collision(self):
        first,second,third=self.link_fixture()
        folder=self.path.parent/"shortcuts"
        raw=self.path.read_bytes()
        url="https://example.invalid/kept"
        real=p._publish_new
        def collision(path,data):
            if path==folder/third:
                replacement=folder/"replacement"
                replacement.write_bytes(data)
                replacement.replace(folder/first)
                path.write_bytes(b"another writer")
            return real(path,data)
        with patch.object(p,"_publish_new",collision),self.assertRaisesRegex(ValueError,"未能撤回"):
            p.bind_missing(self.path,raw,dict.fromkeys((first,second,third),url),confirmed=True)
        self.assertEqual((folder/first).read_bytes(),url.encode())
        self.assertEqual((folder/third).read_bytes(),b"another writer")
        self.assertEqual(set(folder.iterdir()),{folder/first,folder/third})

    def test_relink_disk_error_does_not_publish_partial_record(self):
        first,_,_=self.link_fixture()
        raw=self.path.read_bytes()
        with patch.object(p.os,"fsync",side_effect=OSError("disk full")),self.assertRaises(OSError):
            p.bind_missing(self.path,raw,{first:"https://example.invalid/"},confirmed=True)
        self.assertEqual(list((self.path.parent/"shortcuts").iterdir()),[])

    def test_relink_stale_or_invalid(self):
        first,second,third=self.link_fixture()
        raw=self.path.read_bytes()
        url="https://example.invalid/private"
        folder=self.path.parent/"shortcuts"
        with self.assertRaises(ValueError):p.bind_missing(self.path,raw,{first:url})
        for targets in ({first:url,second:"http://bad"},{first:url,"../other":url}):
            with self.assertRaises(ValueError):p.bind_missing(self.path,raw,targets,confirmed=True)
        self.assertFalse(folder.exists())
        folder.mkdir()
        (folder/second).write_bytes(b"existing")
        with self.assertRaises(ValueError):p.bind_missing(self.path,raw,{first:url,second:url},confirmed=True)
        real=p._publish_new
        def blocked(path,*args,**kwargs):
            if path==folder/third:raise PermissionError()
            return real(path,*args,**kwargs)
        with patch.object(p,"_publish_new",blocked),self.assertRaises(PermissionError):
            p.bind_missing(self.path,raw,{first:url,third:url},confirmed=True)
        self.assertFalse((folder/first).exists())
        self.assertEqual((folder/second).read_bytes(),b"existing")
        self.path.write_bytes(b"")
        with self.assertRaises(ValueError):p.bind_missing(self.path,raw,{first:url},confirmed=True)
        self.assertFalse((folder/first).exists())

    def test_shortcut_migration(self):
        keys=list(p.DEFAULT_KEYS)
        keys[3]=(6,16384,113,0)
        keys[4]=(7,16391,119,1)
        keys=tuple(keys)
        path=self.path.with_name("hotkeys.tsv")
        p.export_package(self.pkg,self.orig,[],keys=keys)
        groups,pins,planned=p.load_package(self.pkg,with_keys=True)
        self.assertEqual(planned,keys)
        self.assertEqual(p.plan_keys(None,p.DEFAULT_KEYS,keys,True),keys)
        backup=p.apply(self.path,None,groups,None,pins,planned_keys=planned,confirmed=True)
        raw,saved=p.current_keys(path)
        self.assertEqual(saved,keys)
        self.assertEqual(p.key_label(saved[4]),("Ctrl+Alt+Shift+F8","启用"))
        self.assertEqual(p.plan_keys(raw,saved,None,False),keys)
        self.assertEqual(p.plan_keys(raw,saved,p.DEFAULT_KEYS,True),keys)
        with self.assertRaises(ValueError):
            p.apply(self.path,None,groups,None,pins,planned_keys=p.DEFAULT_KEYS,confirmed=True)
        self.assertEqual(path.read_bytes(),raw)
        old,pins,prior=p.load_package(backup,with_keys=True)
        p.apply(self.path,None,old,None,pins,confirmed=True,expected_keys=raw,planned_keys=prior)
        self.assertEqual(p.current_keys(path)[1],p.DEFAULT_KEYS)

    def test_shortcut_invalid(self):
        for bad in ((6,16384,65,1),(6,16387,78,1),(6,16384,123,1),(6,16384,112,True),(7,16384,112,0)):
            keys=list(p.DEFAULT_KEYS)
            keys[3]=bad
            with self.assertRaises(ValueError):p.export_package(self.pkg,self.orig,[],keys=keys)
            self.assertFalse(self.pkg.exists())

    def test_key_failure_restores_rules_and_layout(self):
        keys=list(p.DEFAULT_KEYS)
        keys[3]=(6,16384,113,1)
        real=p.os.replace
        def fail(src,dst):
            if Path(dst).name=="hotkeys.tsv":raise PermissionError
            return real(src,dst)
        with patch.object(p.os,"replace",side_effect=fail),self.assertRaisesRegex(ValueError,"已撤销"):
            p.apply(self.path,None,self.alt,None,self.rules,planned_keys=keys,confirmed=True)
        for dest in (self.path,self.pin,self.path.with_name("hotkeys.tsv")):
            self.assertFalse(dest.exists())

    def setUp(self):
        from test_pages_ui import existing_two_page_layout
        existing_two_page_layout(self)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name)
        self.path = self.base / "FlowDeck" / "layout.tsv"
        self.path.parent.mkdir()
        self.pin = self.path.with_name("pins.tsv")
        self.rules = [("WORD.EXE","Office:Main"), ("app.exe", "#32770")]
        self.pkg = self.base / "package.json"
        self.raw, self.orig = p.current(self.path)
        self.alt = p.layout.parse(None)
        self.alt[0][0] = (self.alt[0][0][0], "图钉", "设置")
        self.alt[1].reverse()
        self.alt[2].pop()

    def test_exact_title_pins(self):
        import hashlib
        title="工作样本 甲 📎 — Word"
        digest=hashlib.sha256(title.encode()).hexdigest()
        cls="@fd1:"+digest+":Office:Main"
        pins=[("word.exe",cls)]
        p.export_package(self.pkg,self.orig,pins)
        planned, restored=p.load_package(self.pkg)
        self.assertEqual(restored,pins)
        self.assertNotIn(title,self.pkg.read_text(encoding="utf-8"))
        p.apply(self.path,None,planned,None,restored,confirmed=True)
        self.assertEqual(p.current_pins(self.pin)[1],pins)
        self.assertIn(digest[:8],p._pin_label(cls))
        with self.assertRaises(ValueError):
            p.plan_pins(self.rules,pins,True)
        with self.assertRaises(ValueError):
            p._pins([("word.exe","@fd1:broken:Office:Main")])

    def test_app_rules_roundtrip(self):
        original=p._validate(self.orig)
        original.pages.bindings={"feishu.exe":"files"}
        p.export_package(self.pkg,original,[])
        planned,pins=p.load_package(self.pkg)
        self.assertEqual(planned.pages.bindings,original.pages.bindings)
        self.assertEqual(len(p.changes(self.orig,planned)),1)
        backup=p.apply(self.path,None,planned,None,pins,confirmed=True)
        self.assertFalse(p.load_package(backup)[0].pages.bindings)
        raw,groups=p.current(self.path)
        self.assertEqual(groups.pages.bindings,original.pages.bindings)
        planned.pages.bindings={"feishu.exe":"office","word.exe":"office"}
        self.assertEqual(p.combine(groups,planned).pages.bindings,{"feishu.exe":"files","word.exe":"office"})
        backup=p.apply(self.path,raw,self.orig,None,[],confirmed=True)
        self.assertEqual(p.load_package(backup)[0].pages.bindings,original.pages.bindings)
        self.assertFalse(p.current(self.path)[1].pages.bindings)

    def test_caption_rule_transfer(self):
        original=p._validate(self.orig)
        rules={"viewer.exe":"office","viewer.exe|思源":"files","viewer.exe|.pdf":"office"}
        original.pages.bindings=rules
        p.export_package(self.pkg,original,[])
        planned,pins=p.load_package(self.pkg)
        self.assertEqual(planned.pages.bindings,rules)
        p.apply(self.path,None,planned,None,pins,confirmed=True)
        raw,groups=p.current(self.path)
        self.assertEqual(groups.pages.bindings,rules)
        planned.pages.bindings={"viewer.exe|思源":"office","viewer.exe|文档":"files"}
        self.assertEqual(p.combine(groups,planned).pages.bindings,{**rules,"viewer.exe|文档":"files"})
        for rule in ("viewer.exe|","a.exe|foo|bar","a.exe| title","a.exe|x\ty","x.exe|"+"a"*65):
            with self.assertRaises(ValueError):p.layout.Pages(self.orig.pages,{rule:"office"})

    def test_reject_bad_rules(self):
        for rules in ({"C:/test.exe":"files"},{"x.exe":"missing"},{"X.exe":"office","x.exe":"files"},{"notepad":"office"}):
            with self.assertRaises(ValueError):p.layout.Pages(self.orig.pages,rules)

    def test_whitelist(self):
        for name in ("credentials.dat","history.db","cache.bin","private.txt","auto-pin.local"):
            (self.path.parent / name).write_bytes(b"excluded marker")
        p.export_package(self.pkg,self.alt,self.rules)
        raw = self.pkg.read_bytes()
        self.assertNotIn(b"excluded marker",raw)
        self.assertEqual(set(json.loads(raw)),{"format","version","pages","groups","pins"})
        self.assertEqual(json.loads(raw)["version"],3)
        self.assertEqual(p.load_package(self.pkg),(self.alt,self.rules))
        with self.assertRaises(FileExistsError):
            p.export_package(self.pkg,self.orig,[])
        self.assertEqual(raw,self.pkg.read_bytes())

    def test_no_confirmation(self):
        with self.assertRaises(ValueError):
            p.apply(self.path,self.raw,self.alt,None,self.rules)
        self.assertFalse(self.path.exists())
        self.assertFalse((self.path.parent/"layout-backups").exists())

    def test_rollback(self):
        first = p.apply(self.path,None,self.alt,None,self.rules,confirmed=True)
        self.assertEqual(p.load_package(first),(self.orig,[]))
        self.assertEqual(self.pin.read_bytes(),b"WORD.EXE\tOffice:Main\napp.exe\t#32770\n")
        raw, new = p.current(self.path)
        self.assertEqual(new,self.alt)
        original, pins = p.load_package(first)
        second = p.apply(self.path,raw,original,self.pin.read_bytes(),pins,confirmed=True)
        self.assertEqual(p.load_package(second),(self.alt,self.rules))
        self.assertEqual(self.pin.read_bytes(),b"")
        self.assertEqual(p.current(self.path)[1],self.orig)

    def test_merge_and_diff(self):
        self.assertEqual(len(p.changes(self.orig,self.alt)),4)
        merged = p.combine(self.alt,self.orig)
        self.assertEqual(merged[0],self.alt[0])
        self.assertEqual(merged[1],self.alt[1])
        self.assertEqual(merged[2],self.orig[2])
        self.assertEqual(p.combine(self.orig,self.alt),self.orig)

    def test_stale_and_unwritable_backup(self):
        p.layout.save(self.path,None,self.orig)
        raw = self.path.read_bytes()
        with self.assertRaises(ValueError):
            p.apply(self.path,None,self.alt,None,self.rules,confirmed=True)
        with patch.object(p,"export_package",side_effect=PermissionError), self.assertRaises(PermissionError):
            p.apply(self.path,raw,self.alt,None,self.rules,confirmed=True)
        self.assertEqual(self.path.read_bytes(),raw)

    def test_reject_invalid(self):
        for groups in [None,[],[[("假动作","名称","设置")],[],[]],
                       [[("设置","a"*13,"设置")],[],[]],
                       [[("设置","A","未知图标")],[],[]],
                       [[("设置","\t","设置")],[],[]],
                       [self.orig[0],self.orig[0],[]]]:
            with self.assertRaises(ValueError):
                p.export_package(self.pkg,groups,[])
        p.export_package(self.pkg,self.orig,[])
        base = json.loads(self.pkg.read_bytes())
        for bad in [dict(base,version=True),dict(base,format="other"),dict(base,api_key="x")]:
            self.pkg.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                p.load_package(self.pkg)
        for raw in [b"x"*16384,b'{"a":1,"a":2}',b"\xff"]:
            self.pkg.write_bytes(raw)
            with self.assertRaises(ValueError):
                p.load_package(self.pkg)

    def test_pin_validation(self):
        for bad in [[("a.exe","w")]*2, [("A.exe","w"),("a.exe","w")],
                    [(f"a{n}.exe","w") for n in range(33)],
                    [("a.exe","a\tb")], [("a.exe","c:/file")], [("a.exe","a\\b")],
                    [("a.exe","")], [("bad","c")], [("C:dir.exe","w")],
                    [("C:\\app.exe","w")], [("bad\n.exe","w")], [("/app.exe","w")],
                    [("x.exe","a\x00")], [("a.exe","w","x")], None]:
            with self.assertRaises(ValueError):
                p.export_package(self.pkg,self.alt,bad)
        self.assertFalse(self.pkg.exists())
        self.assertEqual(p.plan_pins(self.rules,[("word.exe","Office:Main"),("a.exe","w")],True),
                         self.rules + [("a.exe","w")])

    def test_legacy_keeps_pins(self):
        self.pin.write_bytes(p._pin_bytes(self.rules))
        self.pkg.write_text(json.dumps(dict(format=p.FORMAT,version=1,groups=self.alt)))
        groups, incoming = p.load_package(self.pkg)
        self.assertIsNone(incoming)
        backup = p.apply(self.path,None,groups,self.pin.read_bytes(),incoming,confirmed=True)
        self.assertEqual(p.current_pins(self.pin)[1],self.rules)
        self.assertEqual(p.load_package(backup)[1],self.rules)

    def test_transient_rollback_lock(self):
        p.layout.save(self.path,None,self.orig)
        raw=self.path.read_bytes()
        replace=p.os.replace
        attempts=[]
        def locked(src,dst):
            if Path(src).read_bytes()==raw:
                attempts.append(1)
                if len(attempts)==1:
                    err=PermissionError()
                    err.winerror=5
                    raise err
            return replace(src,dst)
        with patch.object(p.os,"replace",side_effect=locked),patch.object(p,"_write_pins",side_effect=PermissionError),self.assertRaisesRegex(ValueError,"已撤销"):
            p.apply(self.path,raw,self.alt,None,self.rules,confirmed=True)
        self.assertEqual(len(attempts),2)
        self.assertEqual(self.path.read_bytes(),raw)

    def test_failed_pin_write_undo(self):
        with patch.object(p,"_write_pins",side_effect=PermissionError),self.assertRaises(ValueError):
            p.apply(self.path,None,self.alt,None,self.rules,confirmed=True)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.pin.exists())
        p.layout.save(self.path,None,self.orig)
        raw = self.path.read_bytes()
        with patch.object(p,"_write_pins",side_effect=PermissionError),self.assertRaises(ValueError):
            p.apply(self.path,raw,self.alt,None,self.rules,confirmed=True)
        self.assertEqual(self.path.read_bytes(),raw)
        self.pin.write_bytes(p._pin_bytes(self.rules))
        with self.assertRaises(ValueError):
            p.apply(self.path,raw,self.alt,None,[],confirmed=True)
        self.assertEqual(self.path.read_bytes(),raw)

    def test_oversized_merge(self):
        def group(items):
            return [[(a,a,a) for a in items],[],[]]
        with self.assertRaises(ValueError):
            p.combine(group(p.layout.BUILTIN[:12]),group(p.layout.BUILTIN[12:13]))

    def test_overflow_pages(self):
        def links(start,count):
            return [(f"local-{i:032x}",f"入口{i}","设置") for i in range(start,start+count)]
        old=p.Groups([links(0,12),links(12,16),[]],
            p.layout.Pages([("office","迁入动作 1"),("files","文件")],{"word.exe":"office"}))
        incoming=p.Groups([links(28,12),links(40,16),[old[0][1]],[]],
            p.layout.Pages([("office","工作"),("files","资料"),("empty","保留空页")],
                {"word.exe":"files","test.exe":"empty"}))
        merged=p.combine(old,incoming,extra_pages=True)
        self.assertEqual(merged[:3],old)
        self.assertEqual(merged[3],[])
        self.assertEqual(merged[4:], [links(28,16),links(44,12)])
        self.assertEqual([title for key,title in merged.pages[-2:]],["迁入动作 2","迁入动作 3"])
        self.assertEqual(merged.pages.bindings,{"word.exe":"office","test.exe":"empty"})
        self.assertEqual(old.pages.bindings,{"word.exe":"office"})
        again=p.combine(merged,incoming,extra_pages=True)
        self.assertEqual(again,merged)
        self.assertEqual(again.pages,merged.pages)
        p.export_package(self.pkg,merged,[],keys=p.DEFAULT_KEYS)
        saved=p.load_package(self.pkg)[0]
        self.assertEqual(saved,merged)
        self.assertEqual(saved.pages,merged.pages)
        self.assertEqual(saved.pages.bindings,merged.pages.bindings)

    def test_overflow_uses_holes_before_new_page(self):
        def entry(i):return (f"local-{i:032x}",f"动作{i}","设置")
        old=[[entry(i) if i!=5 else None for i in range(12)],[],[]]
        source=[[entry(12),entry(13),old[0][0]],[],[]]
        merged=p.combine(old,source,extra_pages=True)
        self.assertEqual(merged[0][5],entry(12))
        self.assertEqual(merged[3],[entry(13)])
        self.assertIsNone(old[0][5])
        source[0].pop(1)
        self.assertEqual(len(p.combine(old,source,extra_pages=True).pages),2)

    def test_overflow_relink_types(self):
        local=[[(a,a,a) for a in p.layout.BUILTIN[:12]],[],[]]
        p.layout.save(self.path,None,local)
        first,second="local-"+"c"*32,"local-"+"d"*32
        incoming=[[(first,"材料","设置"),(second,"目录","设置")],[],[]]
        p.export_package(self.pkg,incoming,[])
        ui,click,boxes,rows=self.preview_controls()
        file=self.base/"材料.txt"
        file.write_text("sample")
        folder=self.base/"目录"
        folder.mkdir()
        links=self.path.parent/"shortcuts"
        with patch.object(p.messagebox,"askyesno",return_value=True),patch.object(
                p.filedialog,"askopenfilename",return_value=str(file)),patch.object(
                p.filedialog,"askdirectory",return_value=str(folder)):
            click("查看合并")
            click("备份并应用")
            click("补齐目标 · 2")
            self.assertEqual(rows(),["3 · 迁入动作 1 #1","3 · 迁入动作 1 #2"])
            click("程序或文件…")
            click("文件夹…")
            moved=file.rename(self.base/"moved.txt")
            file.mkdir()
            click("确认保存")
            self.assertIn("文件已不可用",ui.msg.get())
            self.assertFalse(links.exists())
            file.rmdir()
            moved.rename(file)
            folder.rmdir()
            folder.write_bytes(b"sample")
            click("确认保存")
            self.assertIn("目录已不可用",ui.msg.get())
            self.assertFalse(links.exists())
            folder.unlink()
            folder.mkdir()
            click("确认保存")
        self.assertEqual((links/first).read_text("utf8"),str(file))
        self.assertEqual((links/second).read_text("utf8"),str(folder))
        self.assertFalse(p.missing_links(self.path,p.current(self.path)[1]))
        self.assertEqual(file.read_text(),"sample")

    def test_overflow_preview_and_cancel(self):
        def group(items):return [[(a,a,a) for a in items],[],[]]
        local=group(p.layout.BUILTIN[:12])
        p.layout.save(self.path,None,local)
        before=self.path.read_bytes()
        incoming=group(p.layout.BUILTIN[12:14])
        p.export_package(self.pkg,incoming,[])
        ui,click,boxes,rows=self.preview_controls()
        click("查看合并")
        self.assertIn("下屏第 3 页",rows())
        self.assertTrue(any("2 个新动作" in w.cget("text") for w in ui.main.winfo_children() if isinstance(w,p.ttk.Label)))
        with patch.object(p.messagebox,"askyesno",side_effect=[False,True]) as confirm:
            click("备份并应用")
            self.assertIn("手动翻页",confirm.call_args.args[1])
            self.assertEqual(before,self.path.read_bytes())
            self.assertFalse((self.path.parent/"layout-backups").exists())
            click("备份并应用")
        saved=p.current(self.path)[1]
        self.assertEqual(saved[:3],local)
        self.assertEqual(saved[3],incoming[0])
        backup,=(self.path.parent/"layout-backups").glob("*.json")
        self.assertEqual(p.load_package(backup)[0],local)

    def test_dynamic_replace_and_restore(self):
        pages=[("files","自选"),("empty","空页"),("office","工具")]
        groups=[self.alt[0],self.alt[2],[],self.alt[1]]
        pref=self.path.with_name("app-pages.tsv")
        pref.write_bytes(b"private.exe\tfiles")
        p.export_package(self.pkg,groups,self.rules,pages=pages)
        self.assertNotIn(b"private.exe",self.pkg.read_bytes())
        incoming,pins=p.load_package(self.pkg)
        self.assertEqual(incoming.pages,pages)
        backup=p.apply(self.path,None,incoming,None,pins,confirmed=True)
        raw,now=p.current(self.path)
        self.assertEqual(now.pages,pages)
        self.assertEqual(now,groups)
        self.assertIn(b"@page\tempty\t",raw)
        old,oldpins=p.load_package(backup)
        reverse=p.apply(self.path,raw,old,self.pin.read_bytes(),oldpins,confirmed=True)
        self.assertEqual(p.load_package(reverse)[0].pages,pages)
        self.assertEqual(p.current(self.path)[1].pages,p.layout.DEFAULT_PAGES)
        self.assertEqual(pref.read_bytes(),b"private.exe\tfiles")

    def test_merge_by_page_id(self):
        local=p.Groups([[],[],[self.orig[2][0]]],[("office","我的办公"),("files","本地")])
        incoming=p.Groups([[],self.orig[2],[],self.orig[1]],[("files","新标题"),("foo","空白"),("office","其他")])
        out=p.combine(local,incoming)
        self.assertEqual(out.pages,local.pages+[("foo","空白")])
        self.assertEqual(out,[[],self.orig[1],self.orig[2],[]])
        self.assertEqual(len(local.pages),2)
        self.assertTrue(any(k=="下屏第 3 页" for k,_,_ in p.changes(local,out)))

    def test_pages_only_changes(self):
        original=p.Groups([[],[],[]],p.layout.DEFAULT_PAGES)
        modified=p.Groups([[],[],[]],list(reversed(p.layout.DEFAULT_PAGES)))
        self.assertEqual(len(p.changes(original,modified)),2)
        self.path.write_bytes(b"")
        backup=p.apply(self.path,b"",modified,None,[],confirmed=True)
        self.assertIsNotNone(backup)
        self.assertEqual(p.current(self.path)[1].pages,modified.pages)
        before=self.path.read_bytes()
        with patch.object(p,"_write_pins",side_effect=PermissionError),self.assertRaises(ValueError):
            p.apply(self.path,before,original,None,self.rules,confirmed=True)
        self.assertEqual(self.path.read_bytes(),before)

    def test_v2(self):
        self.pkg.write_text(json.dumps(dict(format=p.FORMAT,version=2,groups=self.alt,pins=self.rules)))
        incoming,rules=p.load_package(self.pkg)
        self.assertEqual(incoming.pages,p.layout.DEFAULT_PAGES)
        self.assertEqual(incoming,self.alt)
        self.assertEqual(rules,self.rules)

    def test_bad_pages(self):
        base=dict(format=p.FORMAT,version=3,groups=self.alt,pins=[])
        for pages in [None,[],[["k","一"]],[["k","一"],["k","二"]],[["k",""],["b","二"]],
                      [["k","一"],["bad!","二"]],[["k","一"],["ok","a"*11]]]:
            self.pkg.write_text(json.dumps(dict(base,pages=pages)))
            with self.assertRaises(ValueError):
                p.load_package(self.pkg)
        local=p.Groups([[] for _ in range(13)],[(str(i),"空") for i in range(12)])
        incoming=p.Groups([[],[]],[("x","新增")])
        with self.assertRaises(ValueError):
            p.combine(local,incoming)


if __name__ == "__main__":
    unittest.main()
