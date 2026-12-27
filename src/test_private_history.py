import io,os,struct,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import private_history as ph

SECRET="synthetic.passphrase"
def record(data,w=0,h=0,pinned=False):
    return struct.pack("<BIII",pinned,w,h,len(data))+data

class Transfer(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.root/"源"),APPDATA=str(self.root/"配置")))
        self.archive=self.root/"图文.fdhist"
        self.pic=record(bytes([0,22,44,255])*4,2,2)
        self.txt=record("固定测试样本".encode(),pinned=True)
        self.raw=struct.pack("<I",2)+self.pic+self.txt

    def test_archive(self):
        buf=io.BytesIO()
        with patch.object(ph,"CHUNK",16):
            self.assertEqual(ph.seal(io.BytesIO(self.raw),buf,SECRET),2)
            data=buf.getvalue()
            self.assertNotIn("固定测试样本".encode(),data)
            self.assertEqual(b"".join(ph.unseal(io.BytesIO(data),SECRET)),self.raw)
            for wrong in (data[:-1],data+b"x",data[:32]+b"x"+data[33:]):
                with self.assertRaises(ph.Error):list(ph.unseal(io.BytesIO(wrong),SECRET))
            with self.assertRaises(ph.Error):list(ph.unseal(io.BytesIO(data),"wrong"))

    def write_archive(self,raw):
        with self.archive.open("wb") as f:ph.seal(io.BytesIO(raw),f,SECRET)

    def test_preview(self):
        with patch.object(ph,"CHUNK",7):
            self.write_archive(struct.pack("<I",4)+self.pic+self.txt+record(b"private")+record(bytes(8),1,2,True))
            info=ph.preview(self.archive,SECRET)
            self.assertEqual(info,ph.Preview(1,1,1,1,info.digest))
            self.assertNotIn("private",info.question())
            self.assertNotIn("固定测试样本",info.question())
            self.write_archive(self.raw)
            with patch.object(ph,"worker") as worker:
                with self.assertRaisesRegex(ph.Error,"变化"):ph.restore(self.archive,SECRET,info)
                worker.assert_not_called()

    def test_invalid_preview(self):
        for raw in (self.raw[:-1],self.raw+b"x",struct.pack("<I",1)+record(b"x",1,1)):
            self.write_archive(raw)
            with self.assertRaises(ph.Error):ph.preview(self.archive,SECRET)

    def test_cancel(self):
        import notes_ui
        self.write_archive(self.raw)
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ph.present(ui,lambda:None)
        ui.run=lambda task,done,**kw:done(task())
        entry=next(w for w in ui.main.winfo_children() if isinstance(w,ph.ttk.Entry))
        entry.insert(0,SECRET)
        with patch.object(ph.filedialog,"askopenfilename",return_value=str(self.archive)), \
             patch.object(ph.messagebox,"askyesno",return_value=False) as ask,patch.object(ph,"worker") as worker:
            next(b for b in ui.buttons if b.cget("text")=="预览并恢复").invoke()
            self.assertIn("固定记录　文字 1 条",ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs["default"],"no")
            self.assertIn("已取消",ui.msg.get())
            self.assertFalse(entry.get())
            worker.assert_not_called()

    def test_default_off(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ph.present(ui,lambda:None)
        choices=[b for b in ui.buttons if isinstance(b,ph.ttk.Checkbutton)]
        self.assertEqual([b.cget("text") for b in choices[:4]],["最近文字","最近图片","固定文字","固定图片"])
        self.assertTrue(all(b.instate(["!selected"]) for b in choices))
        export=next(b for b in ui.buttons if b.cget("text")=="加密导出")
        export.invoke()
        self.assertIn("勾选",ui.msg.get())
        ui.run=lambda task,done,**kw:done(task())
        for w in ui.main.winfo_children():
            if isinstance(w,ph.ttk.Entry):w.insert(0,SECRET)
        choices[2].invoke()
        with patch.object(ph.filedialog,"asksaveasfilename",return_value=str(self.archive)),patch.object(ph,"backup",return_value=1) as save:
            export.invoke()
            save.assert_called_once_with(self.archive,SECRET,0x14)
            for w in ui.main.winfo_children():
                if isinstance(w,ph.ttk.Entry):w.insert(0,SECRET)
            choices[4].invoke()
            export.invoke()
            save.assert_called_with(self.archive,SECRET,0x34)

    @unittest.skipUnless(os.getenv("FLOWDECK_HISTORY_EXE"),"release binary")
    def test_plain_text(self):
        self.enterContext(patch.object(ph,"EXE",Path(os.environ["FLOWDECK_HISTORY_EXE"])))
        plain="保留正文 12.5%".encode()
        other=b"visible https://example.invalid/"
        def rich(text,tag,pin=False):
            rtf=b"{\\rtf1 private-"+tag+b"}"
            prefix=b"Version:1.0\r\nStartHTML:-1\r\nEndHTML:-1\r\nStartFragment:%010d\r\nEndFragment:%010d\r\n"
            offset=len(prefix%(0,0))
            fragment=b"<b>private-"+tag+b"</b>"
            html=prefix%(offset,offset+len(fragment))+fragment
            return record(b"\xffFDR1"+struct.pack("<III",len(text),len(html),len(rtf))+text+html+rtf,pinned=pin)
        records=[rich(plain,b"old"),self.pic,rich(other,b"url"),rich(plain,b"new"),rich(plain,b"pin",True)]
        raw=struct.pack("<I",len(records))+b"".join(records)
        self.write_archive(raw)
        self.assertEqual(ph.restore(self.archive,SECRET),5)
        def exported(mask):
            with ph.worker(True) as child:
                data,_=child.communicate(bytes([mask]),timeout=20)
                self.assertEqual(child.returncode,0)
                return data
        self.assertEqual(exported(0x31),struct.pack("<I",2)+record(other)+record(plain))
        self.assertEqual(exported(0x34),struct.pack("<I",1)+record(plain,pinned=True))
        target=self.root/"plain.fdhist"
        self.assertEqual(ph.backup(target,SECRET,0x37),3)
        info=ph.preview(target,SECRET)
        self.assertEqual(info,ph.Preview(1,1,1,0,info.digest))
        self.assertEqual(exported(3),raw)
        os.environ["LOCALAPPDATA"]=str(self.root/"新电脑")
        self.assertEqual(ph.restore(target,SECRET,info),3)
        self.assertEqual(exported(3),struct.pack("<I",3)+self.pic+record(other)+record(plain,pinned=True))

    @unittest.skipUnless(os.getenv("FLOWDECK_HISTORY_EXE"),"release binary")
    def test_categories(self):
        self.enterContext(patch.object(ph,"EXE",Path(os.environ["FLOWDECK_HISTORY_EXE"])))
        records=[record(b"recent"),self.pic,self.txt,record(bytes([12,23,45,255]),1,1,True)]
        self.write_archive(struct.pack("<I",4)+b"".join(records))
        self.assertEqual(ph.restore(self.archive,SECRET),4)
        for bits in range(1,16):
            with self.subTest(bits=bits),ph.worker(True) as child:
                data,_=child.communicate(bytes([0x10|bits]),timeout=20)
                self.assertEqual(child.returncode,0)
                selected=[r for i,r in enumerate(records) if bits & (1<<i)]
                self.assertEqual(data,struct.pack("<I",len(selected))+b"".join(selected))
        for invalid in (0,4,15,16,32,255):
            with ph.worker(True) as child:
                data,_=child.communicate(bytes([invalid]),timeout=20)
                self.assertNotEqual(child.returncode,0)
                self.assertEqual(data,b"")
        target=self.root/"fixed-text.fdhist"
        self.assertEqual(ph.backup(target,SECRET,0x14),1)
        info=ph.preview(target,SECRET)
        self.assertEqual(info,ph.Preview(0,0,1,0,info.digest))
        os.environ["LOCALAPPDATA"]=str(self.root/"新电脑")
        self.assertEqual(ph.restore(target,SECRET,info),1)
        with ph.worker(True) as child:
            data,_=child.communicate(bytes([3]),timeout=20)
            self.assertEqual(data,struct.pack("<I",1)+self.txt)

    @unittest.skipUnless(os.getenv("FLOWDECK_HISTORY_EXE"),"release binary")
    def test_pins_only(self):
        self.enterContext(patch.object(ph,"EXE",Path(os.environ["FLOWDECK_HISTORY_EXE"])))
        image=record(bytes([12,23,45,255]),1,1,True)
        raw=struct.pack("<I",3)+record(b"recent")+self.txt+image
        with self.archive.open("wb") as f:ph.seal(io.BytesIO(raw),f,SECRET)
        self.assertEqual(ph.restore(self.archive,SECRET),3)
        dest=self.root/"pins.fdhist"
        self.assertEqual(ph.backup(dest,SECRET,2),2)
        info=ph.preview(dest,SECRET)
        self.assertEqual(info,ph.Preview(0,0,1,1,info.digest))
        with dest.open("rb") as f:
            self.assertEqual(b"".join(ph.unseal(f,SECRET)),struct.pack("<I",2)+self.txt+image)

    @unittest.skipUnless(os.getenv("FLOWDECK_HISTORY_EXE"),"release binary")
    def test_exe(self):
        self.enterContext(patch.object(ph,"EXE",Path(os.environ["FLOWDECK_HISTORY_EXE"])))
        with self.archive.open("wb") as f:ph.seal(io.BytesIO(self.raw),f,SECRET)
        self.assertEqual(ph.restore(self.archive,SECRET),2)
        with self.assertRaisesRegex(ph.Error,"已有历史"):ph.restore(self.archive,SECRET)
        for mask,expected in ((1,self.pic),(2,self.txt),(3,self.pic+self.txt)):
            path=self.root/f"backup{mask}"
            count=ph.backup(path,SECRET,mask)
            with path.open("rb") as f:
                self.assertEqual(b"".join(ph.unseal(f,SECRET)),struct.pack("<I",count)+expected)
            with self.assertRaises(ph.Error):ph.backup(path,SECRET,mask)
        os.environ["LOCALAPPDATA"]=str(self.root/"目的地")
        self.assertEqual(ph.restore(path,SECRET,ph.preview(path,SECRET)),2)
        copy=self.root/"again"
        self.assertEqual(ph.backup(copy,SECRET,3),2)
        with copy.open("rb") as f:self.assertEqual(b"".join(ph.unseal(f,SECRET)),self.raw)
        for f in (self.root/"目的地").rglob("*.bin"):
            self.assertNotIn("固定测试样本".encode(),f.read_bytes())
