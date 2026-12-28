import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rename_ui as r


class BatchTests(unittest.TestCase):
    def test_bad_pattern_limits_leave_draft_unchanged(self):
        lines=['a.txt','b.txt','c.txt']
        for pattern in ('a{999999999999}', '(' * 600 + 'a' + ')' * 600):
            with self.subTest(pattern=pattern[:20]), self.assertRaises(r.Error):
                r.transform(lines,'查找替换',pattern,'x',regex=True)
        self.assertEqual(lines,['a.txt','b.txt','c.txt'])
        self.original()

    def setUp(self):
        local=self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=local))
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir=Path(folder.name)
        self.paths=[self.dir/n for n in ('a.txt','b.txt','c.txt')]
        for i,p in enumerate(self.paths):
            p.write_bytes(bytes([i]))
        self.files=[r.File.read(p) for p in self.paths]

    def original(self):
        self.assertEqual(sorted(self.dir.iterdir()),self.paths)
        for i,p in enumerate(self.paths):
            self.assertEqual(p.read_bytes(),bytes([i]))

    def interrupt(self,step):
        import subprocess,sys
        child="""
import os,sys
sys.path.insert(0,sys.argv[1])
import rename_ui as r
move=r._move
count=0
def abrupt(src,dst):
    global count
    move(src,dst)
    count+=1
    if count==int(sys.argv[2]):os._exit(73)
r._move=abrupt
r.commit([r.File.read(p) for p in sys.argv[3:]],['b.txt','a.txt','C.txt'])
"""
        proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',child,Path(__file__).parent,
                             str(step),*self.paths],timeout=20,capture_output=True,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(proc.returncode,73,proc.stderr)
        record,=r._records()
        self.assertNotIn(self.dir.name.encode(),record.read_bytes())
        self.assertNotIn(b'a.txt',record.read_bytes())
        return record

    @unittest.skipUnless(os.name=='nt','Windows recovery')
    def test_restart_all_moves(self):
        for step in range(1,7):
            with self.subTest(step=step):
                path=self.interrupt(step)
                record=r.Record(path,'r+b')
                try:
                    with self.assertRaises(r.Error):r.Record(path,'r+b')
                    recovery=record.reconstruct(*record.read())
                    self.assertTrue(recovery.retry())
                    self.original()
                    self.assertFalse(path.exists())
                finally:record.file.close()

    @unittest.skipUnless(os.name=='nt','Windows recovery')
    def test_restart_ui_decline_and_confirm(self):
        import notes_ui
        path=self.interrupt(4)
        before={p.name:p.read_bytes() for p in self.dir.iterdir()}
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        self.assertEqual(e.resume_button.winfo_manager(),'pack')
        with patch.object(r.messagebox,'askyesno',return_value=True),patch.object(r.messagebox,'askokcancel',side_effect=[False,True]),patch.object(r.messagebox,'showerror') as error:
            e.resume_button.invoke()
            self.assertTrue(path.exists())
            self.assertEqual(before,{p.name:p.read_bytes() for p in self.dir.iterdir()})
            e.resume_button.invoke()
            error.assert_not_called()
        self.original()
        self.assertFalse(path.exists())
        self.assertFalse(e.resume_button.winfo_manager())

    @unittest.skipUnless(os.name=='nt','Windows recovery')
    def test_restart_identity_and_corruption(self):
        path=self.interrupt(2)
        temp=next(self.dir.glob('.flowdeck-*.tmp'))
        temp.write_bytes(b'replaced')
        record=r.Record(path,'r+b')
        try:
            with self.assertRaises(r.Error):record.reconstruct(*record.read())
        finally:record.file.close()
        path.write_bytes(b'bad')
        record=r.Record(path,'r+b')
        try:
            with self.assertRaises(r.Error):record.read()
        finally:record.file.close()
        self.assertEqual(temp.read_bytes(),b'replaced')

    @unittest.skipUnless(os.name=='nt','Windows recovery')
    def test_restart_occupied(self):
        path=self.interrupt(4)
        self.paths[0].write_bytes(b'foreign')
        before={p.name:p.read_bytes() for p in self.dir.iterdir()}
        record=r.Record(path,'r+b')
        try:
            with self.assertRaisesRegex(r.Error,'占用'):record.reconstruct(*record.read())
            self.assertEqual(before,{p.name:p.read_bytes() for p in self.dir.iterdir()})
        finally:record.file.close()

    def test_cycle_case_and_undo(self):
        changes=['c.txt','A.txt','b.txt']
        undo=r.commit(self.files,changes)
        self.assertEqual({p.name:p.read_bytes()[0] for p in self.dir.iterdir()},
                         {'c.txt':0,'A.txt':1,'b.txt':2})
        r.commit(*undo)
        self.original()
        undo=r.commit(self.files,['A.txt','b.txt','c.txt'])
        self.assertIn('A.txt',os.listdir(self.dir))
        r.commit(*undo)
        self.original()

    def test_undo_occupied(self):
        undo=r.commit(self.files,['x.txt','y.txt','z.txt'])
        self.paths[1].write_bytes(b'new')
        with self.assertRaises(r.Error):
            r.commit(*undo)
        self.assertEqual(self.paths[1].read_bytes(),b'new')
        self.assertEqual(len(os.listdir(self.dir)),4)
        self.assertFalse(self.paths[0].exists())

    def test_bad_names(self):
        for bad in ('..','a?b','aux.txt','NUL','CON .xml','p.','x\\y','hi:stream','b.TXT','B.txt',''):
            with self.subTest(bad=bad), self.assertRaises(r.Error):
                r.commit(self.files,[bad,'b.txt','c.txt'])
        self.original()

    def test_row_count(self):
        self.assertEqual(r.column('a\r\nb\r\n'),['a','b'])
        with self.assertRaises(r.Error):
            r.column('a\tb\nc\td')
        for n in (2,4):
            with self.assertRaises(r.Error):
                r.commit(self.files,[str(k) for k in range(n)])
        self.original()

    def test_race(self):
        move=r._move
        def occupy(src,dst):
            if dst.name=='y.txt':
                dst.write_bytes(b'new')
            move(src,dst)
        with patch.object(r,'_move',occupy), self.assertRaises(r.Error):
            r.commit(self.files,['x.txt','y.txt','z.txt'])
        self.assertEqual((self.dir/'y.txt').read_bytes(),b'new')
        (self.dir/'y.txt').unlink()
        self.original()

    def test_rollback_each_step(self):
        move=r._move
        for failure in range(1,7):
            count=0
            def failing(src,dst):
                nonlocal count
                count+=1
                if count==failure:
                    raise PermissionError()
                move(src,dst)
            with patch.object(r,'_move',failing), self.assertRaises(r.Error):
                r.commit(self.files,['b.txt','c.txt','a.txt'])
            self.original()

    def test_retry_mixed_locations(self):
        move=r._move
        def blocked(src,dst):
            if dst.name in ('z.txt','b.txt') or src.name=='x.txt':
                raise PermissionError()
            move(src,dst)
        with patch.object(r,'_move',blocked),self.assertRaises(r.Recovery) as failure:
            r.commit(self.files,['x.txt','y.txt','z.txt'])
        recovery=failure.exception
        self.assertIn('x.txt → a.txt',str(recovery))
        self.assertIn('.tmp → b.txt',str(recovery))
        self.assertNotIn('→ c.txt',str(recovery))
        self.paths[0].write_bytes(b'foreign')
        self.assertFalse(recovery.retry())
        self.assertEqual(self.paths[0].read_bytes(),b'foreign')
        self.assertNotIn('→ b.txt',str(recovery))
        self.paths[0].unlink()
        self.assertTrue(recovery.retry())
        self.original()

    def test_retry_changed_source(self):
        move=r._move
        def blocked(src,dst):
            if dst.name in ('z.txt','b.txt'):raise PermissionError()
            move(src,dst)
        with patch.object(r,'_move',blocked),self.assertRaises(r.Recovery) as failure:
            r.commit(self.files,['x.txt','y.txt','z.txt'])
        recovery=failure.exception
        temp=recovery.locations[1]
        if recovery.record:self.addCleanup(recovery.record.file.close)
        temp.write_bytes(b'changed')
        self.assertFalse(recovery.retry())
        self.assertFalse(self.paths[1].exists())
        self.assertEqual(temp.read_bytes(),b'changed')

    @unittest.skipUnless(os.name=='nt','Windows sharing flags')
    def test_windows_lock_and_editor_retry(self):
        import ctypes,notes_ui
        from ctypes import wintypes
        create=ctypes.WinDLL('kernel32',use_last_error=True).CreateFileW
        create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,
                         wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        create.restype=wintypes.HANDLE
        close=ctypes.windll.kernel32.CloseHandle
        close.argtypes=[wintypes.HANDLE]
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['x','y','z'])
        self.original()
        move=r._move
        locks=[]
        def lock_after_first(src,dst):
            if dst.name=='y.txt':
                for path in (self.dir/'x.txt',src):
                    handle=create(str(path),0x80000000,1,None,3,0,None)
                    if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
                    locks.append(handle)
            move(src,dst)
        with patch.object(r.messagebox,'askokcancel',return_value=True) as agree,patch.object(r.messagebox,'showerror') as error:
            try:
                with patch.object(r,'_move',lock_after_first):e.confirm(False)
                self.assertEqual(len(locks),2)
                self.assertIn('x.txt → a.txt',error.call_args.args[1])
                self.assertIn('.tmp → b.txt',error.call_args.args[1])
                self.assertTrue(e.commit_button.instate(['disabled']))
                self.assertTrue(e.undo_button.instate(['disabled']))
                self.assertEqual(e.recover_button.winfo_manager(),'pack')
                e.recover_button.invoke()
                self.assertIsNotNone(e.recovery)
            finally:
                for handle in locks:close(handle)
            agree.return_value=False
            e.recover_button.invoke()
            self.assertIsNotNone(e.recovery)
            with patch.object(r.messagebox,'askyesno',return_value=False) as warn,patch.object(ui,'close') as close_ui:
                e.close()
                close_ui.assert_not_called()
                self.assertEqual(warn.call_args.kwargs['default'],'no')
            agree.return_value=True
            e.recover_button.invoke()
            self.assertIsNone(e.recovery)
            self.original()
            self.assertEqual(e.lines(),['x','y','z'])
            e.confirm(False)
            e.confirm(True)
            self.original()

    def test_recovery_during_undo(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        editor=r.present(ui)
        editor.load(self.paths)
        editor.replace(['x','y','z'])
        move=r._move
        def blocked(src,dst):
            if dst.name in ('c.txt','y.txt'):raise PermissionError()
            move(src,dst)
        with patch.object(r.messagebox,'askokcancel',return_value=True),patch.object(r.messagebox,'showerror'):
            editor.confirm(False)
            with patch.object(r,'_move',blocked):editor.confirm(True)
            self.assertIsNotNone(editor.recovery)
            editor.recover_button.invoke()
            self.assertEqual(sorted(os.listdir(self.dir)),['x.txt','y.txt','z.txt'])
            self.assertTrue(editor.undo_button.instate(['!disabled']))
            editor.confirm(True)
            self.original()

    def test_source_changed(self):
        self.paths[-1].write_bytes(b'new')
        with self.assertRaises(r.Error):
            r.commit(self.files,['b.txt','c.txt','a.txt'])
        self.assertEqual(set(self.dir.iterdir()),set(self.paths))

    def test_rules(self):
        base=['ABCD']
        for pos in (0,1):
            self.assertEqual(r.transform(base,'增加字符','x',position=pos),['xABCD'])
        self.assertEqual(r.transform(base,'增加字符','x',position=-1),['ABCDx'])
        self.assertEqual(r.transform(base,'删除字符',position=-1),['ABC'])
        self.assertEqual(r.transform(base,'删除字符',position=2,count=2),['AD'])
        self.assertEqual(r.transform(base,'自动编号','_',digits=3,start=7),['007_ABCD'])
        self.assertEqual(r.transform(['Cat cat Catty'],'查找替换','Cat','dog',word=True,case=True),
                         ['dog cat Catty'])
        self.assertEqual(r.transform(['V23'],'查找替换',r'v(\d+)',r'No\1',regex=True),['No23'])

    def test_zoom_preserves_draft_and_selection(self):
        import notes_ui
        from types import SimpleNamespace
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        editor=r.Editor(ui)
        editor.load(self.paths)
        editor.replace(["示例","平面图","12月"])
        editor.focus_line(1)
        before=editor.snapshot()
        history=list(editor.history)
        for delta,expected in [(60,"100%"),(60,"110%"),(240,"130%"),(-120,"120%")]:
            self.assertEqual(editor.wheel_zoom(SimpleNamespace(delta=delta)),"break")
            self.assertEqual(editor.scale_label.get(),expected)
        for step,expected in [(1,20),(-1,8),(0,10)]:
            for _ in range(15):editor.zoom(step)
            self.assertEqual(editor.face['size'],expected)
            self.assertEqual(editor.snapshot(),before)
            self.assertEqual(editor.history,history)
            self.assertEqual(editor.edit.get("sel.first","sel.last"),"平面图")
        editor.edit.mark_set('insert','3.1')
        editor.follow_edit()
        self.assertEqual(editor.tree.selection(),('2',))
        editor.travel(False)
        self.assertEqual(editor.full(),['a.txt','b.txt','c.txt'])
        editor.travel(True)
        self.assertEqual(editor.snapshot(),before)
        long_name="项目资料"*20
        editor.replace([long_name,"图","计划"])
        editor.fit_column('dst')
        self.assertGreaterEqual(editor.tree.column('dst','width'),editor.face.measure(long_name+'.txt'))
        self.assertGreaterEqual(editor.tree.column('dst','minwidth'),editor.face.measure(long_name+'.txt'))
        editor.fit_column('dst')
        self.assertLess(editor.tree.column('dst','minwidth'),editor.face.measure(long_name+'.txt'))
        self.original()

    @unittest.skipUnless(os.name=='nt','Windows account encryption')
    def test_saved_rules(self):
        import notes_ui
        def editor():
            ui=notes_ui.Window()
            ui.root.withdraw()
            self.addCleanup(ui.root.destroy)
            edit=r.present(ui)
            edit.load(self.paths)
            return edit
        first=editor()
        first.mode.set('增加字符')
        first.rule_fields()
        first.opts['position'].set('-1')
        first.opts['value'].set('_Private_V4.1')
        first.list_rules()
        path=r.rule_path('增加字符')
        with patch.object(r.messagebox,'askokcancel',return_value=False):
            first.rules_menu.invoke(0)
        self.assertFalse(path.exists())
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            first.rules_menu.invoke(0)
        data=path.read_bytes()
        self.assertNotIn(b'Private',data)
        self.assertEqual(r.read_rule('增加字符'),{'position':'-1','value':'_Private_V4.1'})
        first.opts['value'].set('_another')
        with patch.object(r.messagebox,'askokcancel',return_value=False):
            first.rules_menu.invoke(0)
        self.assertEqual(path.read_bytes(),data)
        second=editor()
        self.assertEqual(second.opts['value'].get(),'')
        before=second.snapshot()
        second.list_rules()
        second.rules_menu.invoke(2)
        self.assertEqual(second.snapshot(),before)
        self.assertFalse(second.history)
        self.assertEqual(second.mode.get(),'增加字符')
        second.apply_button.invoke()
        self.assertEqual(second.full(),[p.stem+'_Private_V4.1.txt' for p in self.paths])
        second.travel(False)
        self.assertEqual(second.snapshot(),before)
        second.opts['value'].set('_draft')
        preview=second.snapshot()
        second.rule_action('load','增加字符')
        self.assertEqual(second.snapshot(),preview)
        self.assertEqual(second.opts['value'].get(),'_draft')
        second.cancel_preview()
        path.write_bytes(b'broken')
        second.rule_action('load','增加字符')
        self.assertEqual(second.opts['value'].get(),'_draft')
        self.assertEqual(second.snapshot(),before)
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            second.list_rules()
            second.remove_rules.invoke(0)
        self.assertFalse(path.exists())
        self.original()

    @unittest.skipUnless(os.name=='nt','Windows account encryption')
    def test_saved_rule_options(self):
        examples={'查找替换':dict(value='a',replacement='',case=True,word=True,regex=False),
                  '逐个替换':dict(value='(a)',replacement=r'\1x',case=False,word=False,regex=True),
                  '增加字符':dict(position='0',value='前缀'),
                  '删除字符':dict(position='-1',count='1'),
                  '全文替换':dict(value='草稿'),
                  '自动编号':dict(position='0',digits='3',start='7',separator='_')}
        for mode,values in examples.items():r.write_rule(mode,values)
        for mode,values in examples.items():self.assertEqual(r.read_rule(mode),values)
        self.assertFalse(r._records())
        for extra in (dict(digits='13'),dict(position='x'),dict(value='private')):
            with self.assertRaises(r.Error):r.write_rule('自动编号',{**examples['自动编号'],**extra})
        self.assertEqual(r.read_rule('自动编号'),examples['自动编号'])
        with patch.object(r.os,'replace',side_effect=OSError):
            with self.assertRaises(OSError):r.write_rule('全文替换',dict(value='新版'))
        self.assertEqual(r.read_rule('全文替换'),examples['全文替换'])
        self.assertFalse(list(r.rule_path('全文替换').parent.glob('*.tmp')))
        self.original()

    @unittest.skipUnless(os.name=='nt','Windows account encryption')
    def test_private_rule_transfer(self):
        import private_history as ph
        secret='test-only-password'
        out=self.dir/'example.fdrules'
        values=dict(position='-1',value='_private_0123')
        r.write_rule('增加字符',values)
        r.write_rule('全文替换',dict(value='not chosen'))
        r.write_rule('删除字符',dict(position='1',count='2'))
        modes=('增加字符','删除字符')
        with self.assertRaises(ph.Error):ph.export_rules(out,secret,())
        self.assertFalse(out.exists())
        self.assertEqual(ph.export_rules(out,secret,modes),2)
        data=out.read_bytes()
        self.assertNotIn(b'private',data)
        with self.assertRaises(ph.Error):ph.export_rules(out,secret,modes)
        with self.assertRaises(ph.Error):ph.preview_rules(out,'different secret')
        out.write_bytes(data[:-1])
        with self.assertRaises(ph.Error):ph.preview_rules(out,secret)
        out.write_bytes(data)
        rules=ph.preview_rules(out,secret)
        self.assertEqual(tuple(rules),modes)
        with tempfile.TemporaryDirectory() as local,patch.dict(os.environ,LOCALAPPDATA=local):
            self.assertFalse(r.rule_path('增加字符').exists())
            r.write_rule('删除字符',dict(position='0',count='3'))
            self.assertEqual(ph.import_rules(rules,modes),(['增加字符'],['删除字符'],[]))
            self.assertEqual(r.read_rule('增加字符'),values)
            self.assertEqual(r.read_rule('删除字符')['count'],'3')
            self.assertFalse(r.rule_path('全文替换').exists())
            self.assertFalse(r._records())
        out.unlink()
        self.original()

    @unittest.skipUnless(os.name=='nt','Windows account encryption')
    def test_rule_transfer_window(self):
        import notes_ui,private_history as ph,portable_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done,**kwargs:done(task())
        def press(text):
            next(b for b in ui.buttons if b.cget('text')==text).invoke()
        def fields():
            return [e for e in ui.main.winfo_children() if e.winfo_class()=='TEntry']
        r.write_rule('全文替换',dict(value='draft'))
        portable_ui.present(ui)
        press('改名规则…')
        path=self.dir/'chosen.fdrules'
        with patch.object(ph.filedialog,'asksaveasfilename',return_value=str(path)) as save:
            press('加密导出所选规则')
            save.assert_not_called()
            press('全文替换')
            for e in fields():e.insert(0,'test-only-secret')
            press('加密导出所选规则')
        self.assertTrue(path.exists())
        self.assertEqual([e.get() for e in fields()],['',''])
        with tempfile.TemporaryDirectory() as local,patch.dict(os.environ,LOCALAPPDATA=local),patch.object(
                ph.filedialog,'askopenfilename',return_value=str(path)):
            for action in ('取消','导入所选规则'):
                fields()[0].insert(0,'test-only-secret')
                press('打开规则包…')
                press('导入所选规则')
                self.assertFalse(r.rule_path('全文替换').exists())
                press('全文替换')
                press(action)
                self.assertEqual(r.rule_path('全文替换').exists(),action!='取消')
            self.assertEqual(r.read_rule('全文替换'),dict(value='draft'))
        path.unlink()
        self.original()

    def test_find_one(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        draft=['📄Cat Cat','cat Catty','尾部']
        e.replace(draft)
        e.opts['value'].set('Cat')
        self.assertNotEqual(e.lines(),draft)
        e.open_find()
        self.assertEqual(e.lines(),draft)
        e.flags['word'].set(True)
        e.find_one()
        self.assertEqual(e.edit.get(*e.edit.tag_ranges('found')),'Cat')
        self.assertEqual(e.counter['text'],'1 / 3')
        e.find_one(-1)
        self.assertEqual(e.tree.selection(),('1',))
        self.assertEqual(e.counter['text'],'3 / 3')
        e.find_one()
        e.opts['replacement'].set('犬')
        e.apply_button.invoke()
        self.assertEqual(e.full(),['📄犬 Cat.txt','cat Catty.txt','尾部.txt'])
        self.assertEqual(e.edit.get(*e.edit.tag_ranges('found')),'Cat')
        e.travel(False)
        self.assertEqual(e.lines(),draft)
        e.travel(True)
        self.assertEqual(e.lines()[0],'📄犬 Cat')
        e.flags['regex'].set(True)
        e.opts['value'].set(r'(C)at')
        e.opts['replacement'].set(r'\1ar')
        e.find_one()
        e.apply_rule()
        self.assertEqual(e.lines()[0],'📄犬 Car')
        e.opts['value'].set('[')
        e.find_one()
        self.assertIsNone(e.hit)
        e.opts['value'].set('(?=C)')
        e.find_one()
        self.assertIsNone(e.hit)
        self.original()

    def test_link_and_sort(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        for p,t in zip(self.paths,(102,101,103)):
            os.utime(p,(t,t))
        e.load(self.paths)
        e.replace(['rev A','rev B','rev C'])
        e.sort('date')
        self.assertEqual(e.lines(),['rev B','rev A','rev C'])
        e.edit.tag_add('sel','1.0','1.3')
        e.linked()
        e.opts['replacement'].set('new')
        e.apply_rule()
        self.assertEqual(e.full(),['new B.txt','new A.txt','new C.txt'])
        self.original()

    def test_number_preserves_owner_and_explicit_drafts(self):
        def number(*names):
            return r.number_conflicts(self.files,list(names),[p.name for p in self.paths])
        self.assertEqual(number('B.txt','b.txt','b (2).txt'),['B (3).txt','b.txt','b (2).txt'])
        self.assertEqual(number('b.txt','c.txt','a.txt'),['b.txt','c.txt','a.txt'])
        self.assertEqual(number('同名.txt','同名.pdf','同名.txt'),['同名.txt','同名.pdf','同名 (2).txt'])
        self.assertEqual(number('x.zip','x.zip','x.zip'),['x.zip','x (2).zip','x (3).zip'])
        with self.assertRaisesRegex(r.Error,'过长'):
            number('文'*250+'.txt','文'*250+'.txt','c.txt')
        self.original()

    def test_new_occupant_number_and_undo(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['报告.v1','草稿','报告.v1 (2)'])
        foreign=self.dir/'报告.v1.txt'
        foreign.write_bytes(b'keep')
        with patch.object(r.messagebox,'askokcancel') as ask:
            e.confirm(False)
            ask.assert_not_called()
        self.assertIn('已存在',ui.msg.get())
        self.assertTrue(e.commit_button.instate(['disabled']))
        e.number_button.invoke()
        self.assertEqual(e.lines(),['报告.v1 (3)','草稿','报告.v1 (2)'])
        self.assertEqual(e.tree.selection(),('0',))
        self.assertEqual(e.edit.get('sel.first','sel.last'),'报告.v1 (3)')
        e.travel(False)
        self.assertEqual(e.lines()[0],'报告.v1')
        e.travel(True)
        self.assertTrue(all(p.exists() for p in self.paths))
        with patch.object(r.messagebox,'askokcancel',side_effect=[False,True,True]):
            e.confirm(False)
            self.assertTrue(all(p.exists() for p in self.paths))
            e.confirm(False)
            self.assertEqual((self.dir/'报告.v1 (3).txt').read_bytes(),bytes([0]))
            e.confirm(True)
        self.assertEqual(foreign.read_bytes(),b'keep')
        self.assertTrue(all(p.read_bytes()==bytes([i]) for i,p in enumerate(self.paths)))

    def test_skip_changed_files_retains_draft(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['b','改稿','末行😀'])
        draft=e.snapshot()
        self.paths[1].write_bytes(b'other version')
        e.recheck()
        self.assertEqual(e.skip_button.winfo_manager(),'pack')
        e.skip_button.invoke()
        self.assertEqual(e.full(),['b.txt','末行😀.txt'])
        self.assertEqual(e.issues,{0:'已存在'})
        self.assertTrue(e.commit_button.instate(['disabled']))
        e.travel(False)
        self.assertEqual(e.snapshot(),draft)
        self.assertEqual(e.issues,{1:'原件已变化'})
        e.travel(True)
        self.assertEqual(e.issues,{0:'已存在'})
        e.replace(['首行','末行😀'])
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            self.assertTrue(e.confirm(False))
            self.assertEqual((self.dir/'首行.txt').read_bytes(),bytes([0]))
            self.assertEqual((self.dir/'末行😀.txt').read_bytes(),bytes([2]))
            self.assertTrue(e.confirm(True))
        self.assertEqual([p.read_bytes() for p in self.paths],[bytes([0]),b'other version',bytes([2])])

    def test_skip_requires_current_errors(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.toggle_ext()
        e.replace(['一.txt','二.txt','三.txt'])
        draft=e.snapshot()
        def change(*args,**kwargs):
            self.paths[1].unlink()
            return True
        with patch.object(r.messagebox,'askokcancel',side_effect=change),patch.object(r.messagebox,'showerror'):
            e.confirm(False)
        self.assertEqual(e.issues,{1:'原件不可用'})
        self.assertTrue(e.commit_button.instate(['disabled']))
        self.paths[0].unlink()
        e.skip_button.invoke()
        self.assertEqual(e.snapshot(),draft)
        self.assertEqual(len(e.issues),2)
        e.skip_button.invoke()
        self.assertEqual(e.full(),['三.txt'])
        self.assertEqual(e.skip_button.winfo_manager(),'')
        self.assertEqual(self.paths[2].read_bytes(),bytes([2]))

    def test_recheck_and_jump_without_mutating_draft(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['一','二','三'])
        draft=e.snapshot()
        occupied=[self.dir/'一.txt',self.dir/'三.txt']
        for path in occupied:path.write_text('其他文件',encoding='utf8')
        e.recheck_button.invoke()
        self.assertEqual(e.tree.selection(),('0',))
        self.assertEqual(e.edit.get('sel.first','sel.last'),'一')
        self.assertTrue(e.commit_button.instate(['disabled']))
        e.next_issue.invoke()
        self.assertEqual(e.tree.selection(),('2',))
        e.next_issue.invoke()
        self.assertEqual(e.tree.selection(),('0',))
        e.jump_issue(-1)
        self.assertEqual(e.tree.selection(),('2',))
        for path in occupied:path.unlink()
        e.recheck_button.invoke()
        self.assertEqual(e.snapshot(),draft)
        self.assertTrue(e.commit_button.instate(['!disabled']))
        with patch.object(r.messagebox,'askokcancel',return_value=False):
            e.commit_button.invoke()
        self.assertEqual(e.snapshot(),draft)
        self.original()
        self.paths[1].write_bytes(b'new version')
        with patch.object(r.messagebox,'askokcancel',side_effect=AssertionError):
            e.commit_button.invoke()
        self.assertEqual(e.issues,{1:'原件已变化'})
        self.assertTrue(e.number_button.instate(['disabled']))
        e.replace(['新一','新二','新三'])
        self.assertTrue(e.commit_button.instate(['disabled']))
        self.assertEqual(self.paths[1].read_bytes(),b'new version')
        e.load(self.paths)
        self.assertFalse(e.issues)

    def test_preview_hides_targets_when_draft_rows_do_not_align(self):
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.withdraw()
        editor=r.present(ui)
        editor.load(self.paths)
        editor.replace(['一个','二个','三个'])
        editor.edit.delete('2.0','3.0')
        editor.modified()
        self.assertEqual(editor.hint.get(),'共 3 项   ·   草稿 2 行')
        self.assertTrue(editor.commit_button.instate(['disabled']))
        self.assertEqual([editor.tree.set(row,'dst') for row in editor.tree.get_children()],
                         ['', '', ''])
        editor.travel(False)
        self.assertEqual(editor.tree.item('1','values')[2],'二个.txt')
        self.original()

    def test_preview_updates_changed_rows_and_both_sides_of_conflict(self):
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.withdraw()
        editor=r.present(ui)
        editor.load(self.paths)
        with patch.object(editor.tree,'item',wraps=editor.tree.item) as render:
            editor.edit.replace('2.0','2.end','新稿')
            editor.modified()
            self.assertEqual([call.args[0] for call in render.call_args_list],['1'])
            render.reset_mock()
            editor.edit.replace('2.0','2.end','a')
            editor.modified()
            self.assertEqual([call.args[0] for call in render.call_args_list],['0','1'])
            self.assertEqual(editor.issues,{0:'目标重复',1:'目标重复'})
            self.assertTrue(editor.commit_button.instate(['disabled']))
            render.reset_mock()
            editor.travel(False)
            self.assertEqual([call.args[0] for call in render.call_args_list],['0','1'])
        self.assertEqual(editor.tree.set('1','dst'),'新稿.txt')
        self.assertFalse(editor.issues)
        editor.load(self.paths[1:])
        self.assertEqual(editor.tree.get_children(),('0','1'))
        self.assertEqual(editor.tree.set('0','src'),'b.txt')
        editor.load(self.paths)
        self.assertEqual(editor.tree.get_children(),('0','1','2'))
        self.original()

    def test_long_batch_confirmation_lists_all_names_before_commit(self):
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.geometry('+30000+30000')
        editor=r.present(ui)
        paths=self.paths + [self.dir/f'原件 {i}.txt' for i in range(3, 9)]
        for i,path in enumerate(paths[3:],3):
            path.write_bytes(bytes([i]))
        drafts=[f'新文件 {i}.txt' for i in range(len(paths))]
        drafts[-1]='示例长文件名' * 8 + '.md'
        editor.load(paths)
        editor.toggle_ext()
        editor.replace(drafts)
        self.assertEqual(editor.tree.set('8','check'),'扩展名变化')
        ui.root.update()

        def widgets(widget):
            for child in widget.winfo_children():
                yield child
                yield from widgets(child)

        observations=[]
        def choose(label, *, undo=False, occupy=False):
            modal=next((w for w in ui.root.winfo_children() if isinstance(w,r.tk.Toplevel)),None)
            if modal is None or not modal.winfo_viewable():
                ui.root.after(20,lambda:choose(label,undo=undo,occupy=occupy))
                return
            try:
                modal.update_idletasks()
                tree=next(w for w in widgets(modal) if w.winfo_class()=='Treeview')
                ids=tree.get_children()
                rows=[tree.item(row,'values') for row in ids]
                source_name=drafts[-1] if undo else paths[-1].name
                selected_row=next(row for row in ids if tree.set(row,'original')==source_name)
                tree.selection_set(selected_row)
                tree.event_generate('<<TreeviewSelect>>')
                detail=next(w for w in widgets(modal) if isinstance(w,r.tk.Text))
                buttons=[w for w in widgets(modal) if w.winfo_class()=='TButton']
                available_bottom = modal.winfo_rooty()+modal.winfo_height()
                clipped = [
                    (w.cget('text'),bool(w.winfo_ismapped()),w.winfo_rooty()+w.winfo_height(),available_bottom)
                    for w in buttons
                    if not w.winfo_ismapped() or w.winfo_rooty()+w.winfo_height()>available_bottom
                ]
                originals=[self.dir/n for n in drafts] if undo else paths
                notes=[w.cget('text') for w in widgets(modal) if w.winfo_class()=='TLabel']
                observations.append((undo,rows,[p.read_bytes() for p in originals],
                                     detail.get('1.0','end-1c'),clipped,notes,modal.title()))
                if occupy:
                    (self.dir/drafts[-1]).write_bytes(b'new file')
                next(w for w in widgets(modal)
                     if w.winfo_class()=='TButton' and w.cget('text')==label).invoke()
            finally:
                if modal.winfo_exists():
                    modal.destroy()

        original_scaling = ui.root.tk.call('tk','scaling')
        self.addCleanup(ui.root.tk.call,'tk','scaling',original_scaling)
        ui.root.tk.call('tk','scaling',2.66)
        with patch.object(r,'window_work_size',return_value=(650,384)):
            ui.root.after(100,lambda:choose('返回编辑'))
            self.assertIsNone(editor.confirm(False))
            self.assertEqual(editor.full(),drafts)
            with patch.object(r.messagebox,'showerror') as failure:
                ui.root.after(100,lambda:choose('确认改名',occupy=True))
                self.assertIsNone(editor.confirm(False))
                failure.assert_called_once()
                self.assertEqual(editor.full(),drafts)
                self.assertEqual(editor.tree.set('8','check'),'已存在')
                self.assertEqual([p.read_bytes() for p in paths],[bytes([i]) for i in range(9)])
                intruder=self.dir/drafts[-1]
                self.assertEqual(intruder.read_bytes(),b'new file')
                intruder.unlink()
            ui.root.after(100,lambda:choose('确认改名'))
            self.assertTrue(editor.confirm(False))
            self.assertEqual([(self.dir/n).read_bytes() for n in drafts],[bytes([i]) for i in range(9)])
            editor.replace(['未提交',*editor.lines()[1:]])
            pending=editor.full()
            with patch.object(r.messagebox,'askokcancel',side_effect=AssertionError('应显示完整撤销列表')):
                ui.root.after(100,lambda:choose('返回编辑',undo=True))
                self.assertIsNone(editor.confirm(True))
                self.assertEqual(editor.full(),pending)
                ui.root.after(100,lambda:choose('确认撤销',undo=True))
                self.assertTrue(editor.confirm(True))
        for undo,rows,originals,detail,clipped,notes,title in observations:
            self.assertEqual(len(rows),9)
            pair=(drafts[-1],paths[-1].name) if undo else (paths[-1].name,drafts[-1])
            self.assertIn((*pair,'扩展名变化'),rows)
            self.assertEqual(originals,[bytes([i]) for i in range(9)])
            self.assertIn(drafts[-1],detail)
            self.assertEqual(clipped,[])
            self.assertEqual(title,'撤销上一批' if undo else '确认重命名')
            if undo:
                self.assertTrue(any('会丢弃当前草稿' in note for note in notes))
        self.assertEqual(len(observations),5)
        self.assertEqual([p.read_bytes() for p in paths],[bytes([i]) for i in range(9)])
        self.assertTrue(all(not (self.dir/n).exists() for n in drafts))

    def test_tab_selects_name_without_changing_files(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['版本.4','资料😀','合同'])
        e.edit.mark_set('insert','1.1')
        def select(step,expected,row):
            self.assertEqual(e.select_name(step),'break')
            self.assertEqual(e.edit.get('sel.first','sel.last'),expected)
            self.assertEqual(e.tree.selection(),(str(row),))
        select(0,'版本.4',0)
        select(-1,'合同',2)
        select(1,'版本.4',0)
        e.toggle_ext()
        e.edit.mark_set('insert','1.1')
        select(1,'资料😀',1)
        select(-1,'版本.4',0)
        e.edit.delete('sel.first','sel.last')
        e.edit.insert('insert','新稿')
        self.assertEqual(e.full(),['新稿.txt','资料😀.txt','合同.txt'])
        e.edit.insert('end','\n额外行')
        before=e.lines()
        self.assertEqual(e.select_name(1),'break')
        self.assertEqual(e.lines(),before)
        self.original()

    def test_number_live_preview_and_jump(self):
        from types import SimpleNamespace
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.mode.set('全文替换')
        e.rule_fields()
        e.opts['value'].set('稿件')
        self.assertEqual(e.lines(),['稿件']*3)
        e.number_button.invoke()
        self.assertEqual(e.lines(),['稿件','稿件 (2)','稿件 (3)'])
        with patch.object(e.tree,'identify_row',return_value='2'):
            e.edit_row(SimpleNamespace(y=60))
        self.assertEqual(e.edit.get('sel.first','sel.last'),'稿件 (3)')
        e.travel(False)
        self.assertEqual(e.lines(),['稿件']*3)
        e.travel(False)
        self.assertEqual(e.lines(),['a','b','c'])
        self.original()

    def test_number_visible_and_invalid(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['重复','','重复'])
        e.number_button.invoke()
        self.assertEqual(e.tree.selection(),('1',))
        self.assertEqual(e.lines(),['重复','','重复'])
        e.reset()
        e.toggle_ext()
        e.replace(['版本.v2.pdf','版本.v2.pdf','其他.txt'])
        e.number_button.invoke()
        self.assertEqual(e.lines(),['版本.v2.pdf','版本.v2 (2).pdf','其他.txt'])
        self.original()

    def saved_editor(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        return r.present(ui)

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_saved_restart(self):
        import subprocess,sys
        code="""
import sys
sys.path.insert(0,sys.argv[1])
import rename_ui as r
plan=r.commit([r.File.read(p) for p in sys.argv[2:]],['b.txt','a.txt','secret-test.txt'])
assert not r._saved_path().exists()
r.save_undo(plan)
"""
        subprocess.run([sys.executable,'-B','-c',code,str(Path(r.__file__).parent),*self.paths],check=True,timeout=20)
        raw=r._saved_path().read_bytes()
        self.assertNotIn(b'secret-test',raw)
        self.assertNotIn(str(self.dir).encode(),raw)
        self.assertEqual(r._records(),[])
        e=self.saved_editor()
        with patch.object(r.messagebox,'askokcancel',return_value=False) as ask:
            e.saved_action('undo')
            self.assertIn('secret-test.txt → c.txt',ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs['default'],'cancel')
        self.assertEqual(r._saved_path().read_bytes(),raw)
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.saved_action('undo')
        self.original()
        self.assertFalse(r._saved_path().exists())
        self.assertEqual(e.full(),['a.txt','b.txt','c.txt'])

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_saved_guard(self):
        e=self.saved_editor()
        e.load(self.paths[:1])
        e.replace(['changed'])
        with patch.object(r.messagebox,'askokcancel',return_value=True),patch.object(r.messagebox,'showerror') as error:
            e.confirm(False)
            self.assertFalse(r._saved_path().exists())
            e.saved_action('save')
            raw=r._saved_path().read_bytes()
            e.saved_action('save')
            self.assertEqual(error.call_count,1)
            self.paths[0].write_bytes(b'occupied')
            e.saved_action('undo')
            self.assertEqual(error.call_count,2)
            self.assertEqual(self.paths[0].read_bytes(),b'occupied')
            self.paths[0].unlink()
            current=self.dir/'changed.txt'
            current.write_bytes(b'modified')
            e.saved_action('undo')
            self.assertEqual(error.call_count,3)
            self.assertEqual(r._saved_path().read_bytes(),raw)
            r._saved_path().write_bytes(b'broken')
            e.saved_action('undo')
            self.assertEqual(error.call_count,4)
            e.saved_action('clear')
            self.assertFalse(r._saved_path().exists())
            self.assertEqual(current.read_bytes(),b'modified')

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_saved_draft(self):
        e=self.saved_editor()
        e.load(self.paths[:1])
        e.replace(['first'])
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(False)
            e.saved_action('save')
            e.load(self.paths[1:2])
            e.replace(['second'])
            e.confirm(False)
            e.replace(['draft'])
            e.saved_action('undo')
            self.assertEqual(e.lines(),['draft'])
            self.assertTrue(self.paths[0].exists())
            self.assertIsNotNone(e.undo_plan)
            e.saved_action('save')
            e.confirm(True)
            self.assertFalse(r._saved_path().exists())
        self.original()

    def test_undo_previous_preserves_other_batch(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths[:2])
        e.replace(['b','a'])
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(False)
            self.assertEqual(self.paths[0].read_bytes(),b'\x01')
            e.load(self.paths[2:])
            e.replace(['审核稿'])
            before=e.snapshot()
            e.confirm(True)
        self.original()
        self.assertEqual(e.snapshot(),before)
        self.assertIsNone(e.undo_plan)
        self.assertTrue(e.undo_button.instate(['disabled']))
        e.travel(False)
        self.assertEqual(e.lines(),['c'])
        e.travel(True)
        self.assertEqual(e.full(),['审核稿.txt'])

    def test_decline_replacing_draft_and_overlapping_undo(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['x','b','c'])
        with patch.object(r.filedialog,'askopenfilenames',return_value=self.paths[1:]), \
             patch.object(r.messagebox,'askokcancel',return_value=False) as ask:
            e.choose()
            self.assertEqual(e.full(),['x.txt','b.txt','c.txt'])
            self.assertIn('草稿',ask.call_args.args[1])
            e.confirm(False)
            self.original()
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(False)
        e.replace(['第二轮','b','c'])
        with patch.object(r.messagebox,'askokcancel',return_value=False) as ask:
            e.confirm(True)
            self.assertIn('草稿',ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs['default'],'cancel')
        self.assertEqual(e.lines(),['第二轮','b','c'])
        self.assertEqual((self.dir/'x.txt').read_bytes(),b'\x00')
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(True)
        self.original()

    def test_close_cancel_and_extension_beyond_first_six(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        for i in range(4):
            (self.dir/f'item{i}.txt').write_text('sample',encoding='utf8')
        paths=sorted(self.dir.iterdir())
        before={p:p.read_bytes() for p in paths}
        e.load(paths)
        e.toggle_ext()
        e.replace([f'new{i}.txt' for i in range(6)]+['草稿.pdf'])
        with patch.object(r,'confirm_long_batch',return_value=False) as preview, \
             patch.object(r.messagebox,'askokcancel',return_value=False) as ask, \
             patch.object(ui,'close') as close:
            e.confirm(False)
            self.assertEqual(preview.call_args.args[2][0],('item3.txt','草稿.pdf'))
            self.assertEqual(preview.call_args.args[3],1)
            ask.assert_not_called()
            e.close()
            close.assert_not_called()
            self.assertIn('草稿',ask.call_args.args[1])
            self.assertEqual(e.lines()[-1],'草稿.pdf')
            self.assertEqual(before,{p:p.read_bytes() for p in self.dir.iterdir()})
            e.reset()
            ask.reset_mock()
            e.close()
            ask.assert_not_called()
            close.assert_called_once()

    def test_paste_selected_rows(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        def paste(data):
            with patch.object(e.edit,'clipboard_get',return_value=data) as read:
                self.assertEqual(e.smart_paste(None),'break')
                read.assert_called_once()
        e.edit.tag_add('sel','2.0','2.end')
        paste('x\ny\nz\n')
        self.assertEqual(e.lines(),['a','b','c'])
        paste('单行\r\n')
        self.assertEqual(e.lines(),['a','单行','c'])
        e.travel(False)
        e.edit.tag_add('sel','1.0','3.0')
        for data in ('x','x\ty','x\ny\nz\n'):
            paste(data)
            self.assertEqual(e.lines(),['a','b','c'])
            self.assertFalse(e.history)
        with patch.object(e.edit,'clipboard_get',return_value='甲\r\n乙\r\n') as read:
            e.edit.event_generate('<<Paste>>')
            read.assert_called_once()
        self.assertEqual(e.full(),['甲.txt','乙.txt','c.txt'])
        e.travel(False)
        self.assertEqual(e.lines(),['a','b','c'])
        e.travel(True)
        e.edit.tag_add('sel','2.0','end')
        paste('版本1\n版本2')
        self.assertEqual(e.full(),['甲.txt','版本1.txt','版本2.txt'])
        e.toggle_ext()
        e.edit.tag_add('sel','2.2','3.1')
        paste('B.md\nC.csv')
        self.assertEqual(e.full(),['甲.txt','B.md','C.csv'])
        self.original()
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(False)
            for i,name in enumerate(['甲.txt','B.md','C.csv']):
                self.assertEqual((self.dir/name).read_bytes(),bytes([i]))
            e.confirm(True)
        self.original()

    def test_live_rule_keeps_edit_location(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        paths=[self.dir/f"项目{i:03d}.txt" for i in range(90)]
        for path in paths:path.write_text("sample")
        e.load(paths)
        ui.root.geometry("1050x600+30000+30000")
        ui.root.deiconify()
        ui.root.update()
        e.edit.replace("57.0","57.end","手改🚀报告")
        e.edit.mark_set("insert","57.end")
        e.edit.yview("49.0")
        ui.root.update()
        first=e.edit.index("@0,0").split(".")[0]
        self.assertEqual(first,"49")
        def check(expected):
            ui.root.update()
            self.assertEqual(e.edit.index("@0,0").split(".")[0],first)
            self.assertEqual(e.edit.get("57.0","insert"),expected)
            self.assertEqual(e.full()[56],expected+".txt")
            self.assertEqual(e.tree.item("56","values")[2],expected+".txt")
            self.assertTrue(all(path.exists() for path in paths))
        e.mode.set("增加字符")
        e.rule_fields()
        for prefix in ["新","新稿_"]:
            e.opts["value"].set(prefix)
            check(prefix+"手改🚀报告")
        e.cancel_preview()
        check("手改🚀报告")
        e.edit.tag_add("sel","57.end-2c","57.end")
        for operation in [e.toggle_ext,e.toggle_ext,lambda:e.travel(False),lambda:e.travel(True)]:
            operation()
            check("手改🚀报告")
            self.assertEqual(e.edit.get("sel.first","sel.last"),"报告")

    def test_compact_editor_keeps_conflict_and_commit_visible(self):
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        original_scaling=ui.root.tk.call('tk','scaling')
        self.addCleanup(ui.root.tk.call,'tk','scaling',original_scaling)
        ui.root.tk.call('tk','scaling',2.66)
        e=r.present(ui)
        e.load(self.paths)
        e.replace(['重名']*len(self.paths))
        for width,height in ((650,430),(560,400),(500,360)):
            with self.subTest(width=width,height=height):
                ui.root.geometry(f"{width}x{height}+30000+30000")
                ui.root.update()
                options = (e.match_menu,) if e.match_menu.winfo_ismapped() else e.match_flags
                widgets = (e.query,e.replacement,e.apply_button,e.next_issue,
                           e.issue_label,e.commit_button,e.edit,e.preview_button,*options)
                self.assertFalse(e.tree.winfo_ismapped())
                for widget in widgets:
                    self.assertTrue(widget.winfo_ismapped(),str(widget))
                    right=widget.winfo_rootx()-ui.root.winfo_rootx()+widget.winfo_width()
                    bottom=widget.winfo_rooty()-ui.root.winfo_rooty()+widget.winfo_height()
                    self.assertLessEqual(right,width)
                    self.assertLessEqual(bottom,height)
                for option in options:
                    self.assertGreaterEqual(option.winfo_width(),option.winfo_reqwidth())
                self.assertGreaterEqual(e.edit.winfo_height(),2*e.face.metrics('linespace'))
                e.preview_button.invoke()
                ui.root.update()
                self.assertTrue(e.tree.winfo_ismapped())
                e.preview_button.invoke()
                ui.root.update()
        self.assertTrue(e.match_menu.winfo_ismapped())
        menu = ui.root.nametowidget(e.match_menu.cget('menu'))
        menu.invoke(2)
        self.assertTrue(e.flags['regex'].get())
        ui.root.geometry("1120x830+30000+30000")
        ui.root.update()
        self.assertTrue(e.edit_head.winfo_ismapped())
        self.assertTrue(all(w.winfo_ismapped() for w in e.match_flags))
        self.assertFalse(e.match_menu.winfo_ismapped())
        self.assertIn("异常",e.hint.get())
        self.assertTrue(e.commit_button.instate(['disabled']))
        self.original()

    def test_live_rule_and_partial_undo(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.mode.set('增加字符')
        e.rule_fields()
        for prefix in ('第','第一','第一版'):
            e.opts['value'].set(prefix)
            self.assertEqual(e.lines()[0],prefix+'a')
        e.opts['position'].set('-')
        self.assertEqual(e.lines()[0],'a')
        e.opts['position'].set('-1')
        self.assertEqual(e.lines()[0],'a第一版')
        e.cancel_preview()
        self.assertFalse(e.history)
        e.opts['value'].set('2')
        e.apply_rule()
        self.assertEqual(e.lines()[0],'a2')
        e.travel(False)
        self.assertEqual(e.lines()[0],'a')
        for data in ('one\ntwo','one\ntwo\nthree\nfour','one\ttwo'):
            with patch.object(e.edit,'clipboard_get',return_value=data):
                e.paste()
            self.assertEqual(e.lines(),['a','b','c'])
        with patch.object(e.edit,'clipboard_get',return_value='新名字\r\nb\r\nc\r\n'):
            e.paste()
        self.original()
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(False)
            self.assertTrue((self.dir/'新名字.txt').exists())
            e.confirm(True)
        self.assertEqual(e.lines(),['a','b','c'])
        self.original()

    def test_hidden_window(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        e=r.present(ui)
        e.load(self.paths)
        e.edit.delete('1.0','1.end')
        e.edit.insert('1.0','edited')
        ui.root.update()
        self.assertEqual(e.full(),['edited.txt','b.txt','c.txt'])
        self.original()
        e.reorder([2,0,1])
        self.assertEqual(e.full(),['c.txt','edited.txt','b.txt'])
        e.sort('name')
        e.toggle_ext()
        self.assertEqual(e.lines(),['edited.txt','b.txt','c.txt'])
        e.toggle_ext()
        e.mode.set('自动编号')
        e.rule_fields()
        e.apply_rule()
        self.assertEqual(e.full()[0],'01_edited.txt')
        e.travel(False)
        self.assertEqual(e.full()[0],'edited.txt')
        e.travel(True)
        self.original()
        with patch.object(r.messagebox,'askokcancel',return_value=False):
            e.confirm(False)
        self.original()
        with patch.object(r.messagebox,'askokcancel',return_value=True):
            e.confirm(False)
            self.assertTrue((self.dir/'01_edited.txt').exists())
            e.confirm(True)
        self.original()


if __name__=='__main__':
    unittest.main()
