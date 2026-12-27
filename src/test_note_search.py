"""UI simulation and route validation using an isolated mock client."""
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
import unittest

import note_search as ns
import notes_ui
import siyuan as sy


DOC='20240315094533-a9g0z7p'
BOOK='20240128164520-y6xv3lq'
BASE='https://example.invalid:6806'
WEB=BASE+'/stage/build/desktop/?id='+DOC


class Tests(unittest.TestCase):
    def setUp(self):
        self.client=Mock(spec=sy.Client)
        self.client.u=urlsplit(BASE)
        self.client.token='SECRET'
        self.row=dict(id=DOC,notebook=BOOK,title='题目',path='/上级/题目')
        self.client.search.return_value=[self.row]
        self.client.resolve.return_value=self.row
        self.client.notebooks.return_value=[dict(id=BOOK,name='测试笔记本')]

    def test_lookup(self):
        for key in ['','最近','题目']:
            rows=ns.find(self.client,key)
            self.assertEqual(rows[0]['book'],'测试笔记本')
            self.assertEqual(rows[0]['path'],'/上级/题目')
            self.client.search.assert_called_with(key)
        self.client.resolve.assert_not_called()
        self.client.search.return_value=[]
        self.assertEqual(ns.find(self.client,'没有此文'),[])

    def test_pages_sql(self):
        import sqlite3
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute('create table blocks(id, content, hpath, box, updated, type)')
        key="项目'%_"
        ids=[f'20240506111213-{i:07}' for i in range(82)]
        db.executemany('insert into blocks values (?,?,?,?,?,?)',
                       [(id,'标题','/'+key,BOOK,'20250101120000','d') for id in ids])
        client=self.client
        client.search.side_effect=lambda *a,**kw:sy.Client.search(client,*a,**kw)
        client._post.side_effect=lambda route,data:db.execute(data['stmt']).fetchall()
        first=ns.find(client,key)
        db.execute('insert into blocks values (?,?,?,?,?,?)',(DOC,'新文','/'+key,BOOK,'20260101000000','d'))
        second=ns.find(client,key,first.next_cursor)
        third=ns.find(client,key,second.next_cursor)
        self.assertEqual([r['id'] for r in first+second+third],ids[::-1])
        self.assertIsNone(third.next_cursor)
        db.execute('delete from blocks where id>=?',(ids[39],))
        exact=ns.find(client,'')
        self.assertEqual(len(exact),40)
        self.assertIsNone(exact.next_cursor)
        self.assertEqual(exact[0]['id'],DOC)

    def test_pages_windows(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        cursor=('20250101120000',DOC)
        second=dict(self.row,id='20240315094533-a9g0z7q',path='/较早文档')
        self.client.search.side_effect=lambda text,after=None:(
            [second] if after==cursor else sy.Documents([self.row],cursor))
        app=ns.present(ui,self.client)
        app.results.selection_set('0')
        app.pager.next.invoke()
        self.assertIsNone(app.selected())
        self.assertEqual(app.rows[0]['id'],second['id'])
        self.assertFalse(app.pager.next.winfo_manager())
        app.pager.prev.invoke()
        self.assertEqual(app.rows[0]['id'],DOC)
        chosen=[]
        ui.pick(self.client,chosen.append,'追加')
        ui.buttons[0].invoke()
        bar=ui.buttons[0].master
        next(b for b in bar.winfo_children() if b.cget('text')=='下一页').invoke()
        result=next(w for w in ui.main.winfo_children() if isinstance(w,ns.tk.Listbox))
        result.selection_set(0)
        with patch.object(notes_ui.messagebox,'askokcancel',return_value=True):
            ui.buttons[1].invoke()
        self.assertEqual(chosen[0]['id'],second['id'])

    def test_long_path_geometry(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.root.attributes('-alpha',0)
        ui.root.geometry('+0+0')
        ui.run=lambda task,done:done(task())
        self.row['path']='/'+'多层目录/'*150+'最终文档'
        app=ns.present(ui,self.client)
        ui.root.deiconify()
        ui.root.update()
        height=ui.root.winfo_reqheight()
        app.results.selection_set('0')
        app.details()
        ui.root.update()
        self.assertEqual(ui.root.winfo_reqheight(),height)
        self.assertTrue(app.detail.get().endswith('最终文档'))
        self.assertTrue(app.detail.instate(['readonly']))
        self.assertGreater(app.detail.xview()[0],0)
        self.assertEqual(app.detail.xview()[1],1)
        app.detail.xview_moveto(0)
        self.assertEqual(app.detail.xview()[0],0)
        app.query.insert(0,'新搜索')
        self.assertFalse(app.detail.get())

    def test_pages_stale(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        pending=[]
        ui.run=lambda task,done:pending.append((task,done))
        app=ns.present(ui,self.client)
        app.query.insert(0,'新')
        app.query.delete(0,'end')
        task,done=pending.pop()
        done(task())
        self.assertEqual(app.rows,[])

    def test_route(self):
        for link in (DOC,'siyuan://blocks/'+DOC+'?focus=1',WEB,WEB+'&private=SECRET'):
            item=ns.find(self.client,link)[0]
            self.client.resolve.assert_called_with(DOC)
            self.assertEqual(ns.browser_url(self.client,item['id']),WEB)
        self.client.search.assert_not_called()

    def test_untrusted(self):
        for bad in ('siyuan://blocks/no','https://evil.invalid/?id='+DOC,WEB+'&id='+DOC,
                    'javascript:location.href=1','file:///x','//example.invalid',
                    BASE+'/bad?id='+DOC,'https://token@example.invalid:6806/?id='+DOC):
            with self.subTest(link=bad),self.assertRaises(sy.Error):
                ns.find(self.client,bad)
        self.client.search.assert_not_called()
        self.client.resolve.assert_not_called()
        with self.assertRaises(sy.Error):
            ns.browser_url(self.client,DOC+'&token=SECRET')

    def test_window(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.run=lambda task,done:done(task())
        with patch.object(ns.webbrowser,'open_new_tab',return_value=True) as opener:
            app=ns.present(ui,self.client)
            self.client.search.assert_called_once_with('')
            app.open_browser()
            opener.assert_not_called()
            app.results.selection_set('0')
            app.details()
            self.assertIn('测试笔记本',app.path.get())
            opener.assert_not_called()
            app.open_browser()
            opener.assert_called_once_with(WEB)
            with patch.object(ui.root,'clipboard_clear'),patch.object(ui.root,'clipboard_append') as copied:
                app.copy_uri()
                copied.assert_called_once_with('siyuan://blocks/'+DOC)
            app.query.insert(0,'新关键词')
            app.open_browser()
            opener.assert_called_once()
            app.submit()
            self.client.search.assert_called_with('新关键词')
            app.recent()
            self.assertEqual(app.query.get(),'')


if __name__=='__main__':
    unittest.main()
