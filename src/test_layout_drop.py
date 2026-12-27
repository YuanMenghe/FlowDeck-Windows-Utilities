"""Exercise an actual Windows IDataObject and registered IDropTarget, without clipboard access."""
import ctypes as c
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID
import layout_drop as d
import layout_ui as layout
import notes_ui


class Drops(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        env=patch.dict(os.environ,LOCALAPPDATA=tmp.name,FLOWDECK_SOURCE_VIEW="")
        env.start()
        self.addCleanup(env.stop)
        self.ui=notes_ui.Window()
        self.ui.root.withdraw()
        self.addCleanup(self.ui.root.destroy)
        self.editor=self.ui.start(f"layout={len(layout.DEFAULT[0])}:")
        self.target=self.editor.external_drop
        self.assertIsNotNone(self.target)
        self.path=self.home/"FlowDeck/layout.tsv"

    def send(self, kind, raw, effects=7,pt=None):
        P=d.P
        create=d.api(d.shell,"SHCreateDataObject",d.H,P,d.U,P,P,P,P)
        iid=UUID("0000010e-0000-0000-c000-000000000046").bytes_le
        obj=P()
        self.assertEqual(create(None,0,None,None,iid,c.byref(obj)),0)
        alloc=d.api(d.kernel,"GlobalAlloc",P,d.U,c.c_size_t)
        mem=alloc(0x42,len(raw))
        self.assertTrue(mem)
        addr=d.lock(mem)
        self.assertTrue(addr)
        c.memmove(addr,raw,len(raw))
        d.unlock(mem)
        try:
            fmt=d.Format(kind,None,1,-1,1)
            medium=d.Medium(1,mem,None)
            hr=d.method(obj,7,d.H,P,P,d.H)(obj,c.byref(fmt),c.byref(medium),1)
            if hr:d.release_medium(c.byref(medium))
            self.assertEqual(hr,0)
            dest=c.byref(self.target.obj)
            mode=d.U(effects)
            enter=d.method(dest,3,d.H,P,d.U,d.Point,d.Effect)
            drop=d.method(dest,6,d.H,P,d.U,d.Point,d.Effect)
            if pt is None:pt=self.editor.list.winfo_rooty()<<32
            self.assertEqual(enter(dest,obj,0,pt,c.byref(mode)),0)
            self.assertEqual(mode.value,1 if effects&1 else effects&4)
            mode.value=effects
            self.assertEqual(drop(dest,obj,0,pt,c.byref(mode)),0)
            return mode.value
        finally:
            d.method(obj,2,d.U)(obj)

    def test_history_across_pages(self):
        e=self.editor
        e.grid.point(0)
        original=e.items[0]
        e.alias.delete(0,"end")
        e.alias.insert(0,"常用测试")
        e.dest.current(1)
        self.assertTrue(e.apply())
        moved=e.index
        self.assertEqual(e.items[moved][1],"常用测试")
        e.undo_button.invoke()
        self.assertEqual((e.group,e.index,e.items[0]),(0,0,original))
        e.toggle_view()
        e.switch(1)
        e.redo_button.invoke()
        self.assertEqual(e.items[moved][1],"常用测试")
        with patch.object(layout.simpledialog,"askstring",return_value="新页面"):
            e.create_page()
        key=e.pages[-1][0]
        e.pages.bindings["demo.exe"]=key
        e.checkpoint()
        with patch.object(layout.messagebox,"askyesno",return_value=True):
            e.delete_page()
        self.assertNotIn("demo.exe",e.pages.bindings)
        e.travel(-1)
        self.assertEqual(e.pages.bindings["demo.exe"],key)
        e.travel(-1)
        self.assertNotIn("demo.exe",e.pages.bindings)
        e.travel(1)
        self.assertFalse(self.path.exists())
        with patch.object(self.ui,"close"):e.commit()
        pages,rows=layout.decode_layout(self.path.read_bytes())
        self.assertEqual(pages.bindings["demo.exe"],key)
        self.assertEqual(rows[1][moved][1],"常用测试")

    def test_history_branch_and_shortcuts(self):
        e=self.editor
        link="https://example.org/old"
        slot=len(layout.DEFAULT[0])
        self.assertTrue(e.drop_links([link],slot))
        key=e.items[slot][0]
        e.remove()
        self.assertNotIn(key,e.pending)
        e.travel(-1)
        self.assertEqual(e.pending[key],link)
        e.travel(-1)
        self.assertFalse(e.pending)
        self.assertTrue(e.drop_links(["https://example.org/new"],slot))
        self.assertTrue(e.redo_button.instate(["disabled"]))
        e.travel(1)
        self.assertNotIn(key,e.pending)
        with patch.object(self.ui,"close"):e.commit()
        self.assertFalse((self.path.parent/"shortcuts"/key).exists())
        self.assertEqual(len(list((self.path.parent/"shortcuts").iterdir())),1)

    def test_history_limit_and_pending_edit(self):
        e=self.editor
        e.grid.point(0)
        for i in range(55):
            e.alias.delete(0,"end")
            e.alias.insert(0,str(i))
            self.assertTrue(e.apply())
        self.assertEqual(len(e.history),51)
        e.alias.insert("end","草稿")
        e.travel(-1)
        self.assertEqual(e.alias.get(),"54草稿")
        e.load()
        for _ in range(51):e.travel(-1)
        self.assertEqual(e.alias.get(),"4")
        self.assertTrue(e.undo_button.instate(["disabled"]))
        self.assertFalse(self.path.exists())

    def test_grid(self):
        from types import SimpleNamespace
        e=self.editor
        g=e.grid
        root=self.ui.root
        root.attributes("-alpha",0.0)
        root.deiconify()
        root.update()
        def point(i):
            x=(2*(i%4)+1)*g.winfo_width()//8
            y=(2*(i//4)+1)*g.winfo_height()//(2*g.rows)
            return SimpleNamespace(x=x,y=y,x_root=g.winfo_rootx()+x,y_root=g.winfo_rooty()+y)
        g.press(point(0))
        e.alias.delete(0,"end")
        e.alias.insert(0,"我的置顶")
        e.drag_over(point(11))
        self.assertEqual(g.over,11)
        e.drop(point(11))
        self.assertEqual(e.items[11][1],"我的置顶")
        self.assertIsNone(e.items[0])
        e.switch(1)
        root.update()
        self.target=e.grid_drop
        p=point(15)
        pt=(p.x_root&0xffffffff)|((p.y_root&0xffffffff)<<32)
        raw="https://example.org/grid\0".encode("utf-16le")
        self.assertEqual(self.send(d.url_format,raw,pt=pt),1,self.ui.msg.get())
        self.assertEqual(e.index,15)
        e.toggle_view()
        self.assertTrue(e.list.winfo_manager())
        e.toggle_view()
        self.assertTrue(g.winfo_manager())
        self.assertFalse(self.path.exists())

    def test_files_then_link(self):
        e=self.editor
        f=self.home/"中文 空格.txt"
        f.write_bytes(b"intact")
        paths=(str(f)+"\0"+str(self.home)+"\0\0").encode("utf-16le")
        raw=struct.pack("<IiiII",20,0,0,0,1)+paths
        before=e.items[:]
        self.assertEqual(self.send(15,raw,2),0)
        self.assertEqual(e.items,before)
        self.assertEqual(self.send(15,raw),1,self.ui.msg.get())
        base=len(before)
        self.assertEqual(e.items[:base],before)
        self.assertEqual(e.items[base][1],"中文 空格")
        self.assertEqual(e.pending[e.items[base+1][0]],str(self.home))
        link="https://example.org/中文?a=2&b=3"
        self.assertEqual(self.send(d.url_format,(link+"\0").encode("utf-16le"),4),4,self.ui.msg.get())
        self.assertEqual(e.pending[e.items[base+2][0]],link)
        self.assertFalse(self.path.exists())
        with patch.object(self.ui,"close"):
            e.commit()
        saved=layout.parse(self.path.read_bytes())[0]
        self.assertEqual(saved,e.items)
        self.assertEqual((self.path.parent/"shortcuts"/saved[base+2][0]).read_text("utf8"),link)
        self.assertEqual(f.read_bytes(),b"intact")

    def test_cancel_invalid_and_no_space(self):
        e=self.editor
        link="https://example.org"
        for invalid in ("cmd.exe","javascript:alert(0)","http://example.org",str(self.home),link+"\n"+link):
            self.assertEqual(self.send(13,(invalid+"\0").encode("utf-16le")),0)
        self.assertFalse(e.drop_links([link]*8,9))
        self.assertFalse(e.drop_links([link,"bad"],9))
        self.assertEqual(e.pending,{})
        self.assertEqual(self.send(13,(link+"\0").encode("utf-16le")),1)
        self.assertTrue(e.drop_links([link]*(11-len(layout.DEFAULT[0])),11))
        self.assertEqual(len(e.pending),12-len(layout.DEFAULT[0]))
        self.assertFalse(e.drop_links([link],0))
        self.assertFalse(self.path.parent.exists())
        self.assertGreaterEqual(self.target.refs,2)
        self.editor.list.destroy()
        self.assertEqual(self.target.refs,1)
        self.assertIsNone(self.target.window)
        self.assertFalse(self.path.parent.exists())
