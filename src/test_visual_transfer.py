import tempfile,unittest,os,sys,subprocess
from pathlib import Path
from PIL import Image
import visual_transfer as v

SECRET="unit-test-2026"

class Transfer(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.pin=v.HEADER.pack(b"FDP1",4,3,-1600,220,1.5,153,1)+bytes(range(48))
        self.archive=self.root/"选定.fdpin"

    def test_publish_busy_and_collision(self):
        from unittest.mock import patch
        source=self.root/"stage"
        target=self.root/"out"
        source.mkdir()
        busy=PermissionError()
        busy.winerror=5
        with patch("time.sleep") as sleep,patch.object(Path,"rename",side_effect=[busy,busy,True]) as rename:
            v._publish_images(source,target)
            self.assertEqual(rename.call_count,3)
        with patch("time.sleep",side_effect=lambda _:target.mkdir()),patch.object(Path,"rename",side_effect=busy) as rename:
            with self.assertRaises(FileExistsError):v._publish_images(source,target)
            self.assertEqual(rename.call_count,1)
        self.assertTrue(source.is_dir() and target.is_dir())
        with patch("time.sleep"),patch.object(Path,"rename",side_effect=busy) as rename:
            with self.assertRaises(PermissionError):v._publish_images(source,self.root/"blocked")
            self.assertEqual(rename.call_count,5)

    def test_shots(self):
        paths=[self.root/("原图"+suffix) for suffix in (".png",".jpg",".bmp")]
        for file in paths:Image.new("RGB",(21,13),"red").save(file)
        file=self.root/"images.fdshots"
        target=self.root/"out"
        self.assertEqual(v.export_files(paths[:2],file,SECRET),2)
        self.assertNotIn("原图".encode(),file.read_bytes())
        with self.assertRaises(v.Error):v.restore_files(file,target,"wrong")
        self.assertFalse(target.exists())
        self.assertEqual(v.restore_files(file,target,SECRET),2)
        self.assertEqual([p.read_bytes() for p in sorted(target.iterdir())],[p.read_bytes() for p in paths[:2]])
        with self.assertRaises(FileExistsError):v.restore_files(file,target,SECRET)
        with self.assertRaises(FileExistsError):v.export_files(paths,file,SECRET)
        with self.assertRaises(v.Error):v.read_package(file,SECRET,v.PIN)

    def test_partial_restore(self):
        paths=[self.root/("原图"+suffix) for suffix in (".png",".jpg",".bmp")]
        for i,path in enumerate(paths):Image.new("RGB",(21+i,13),"red").save(path)
        archive=self.root/"example.fdshots"
        v.export_files(paths,archive,SECRET)
        images=v.inspect_shots(archive,SECRET)
        self.assertEqual([row[:3] for row in images],[('png',21,13),('jpg',22,13),('bmp',23,13)])
        target=self.root/"restored"
        for selected in ((),(-1,),(3,),(True,)):
            with self.assertRaises(v.Error):v.restore_selected(images,target,selected)
            self.assertFalse(target.exists())
        archive.unlink()
        self.assertEqual(v.restore_selected(images,target,(2,0)),2)
        self.assertEqual(sorted(p.name for p in target.iterdir()),["截图-001.png","截图-003.bmp"])
        self.assertEqual((target/"截图-003.bmp").read_bytes(),paths[2].read_bytes())
        with self.assertRaises(FileExistsError):v.restore_selected(images,target,(1,))
        first=self.root/'example-截图'
        first.mkdir()
        original=first/'截图-002.jpg'
        original.write_bytes(b'keep')
        count,second=v.restore_to_folder(images,self.root,'example',(1,))
        self.assertEqual((count,second),(1,self.root/'example-截图 (2)'))
        self.assertEqual((second/'截图-002.jpg').read_bytes(),paths[1].read_bytes())
        self.assertEqual(original.read_bytes(),b'keep')
        with self.assertRaises(v.Error):v.image_info(paths[2].read_bytes()[:-60])

    def test_select_window(self):
        import notes_ui,time
        from unittest.mock import patch
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        a,b=self.root/'a.png',self.root/'b.jpg'
        for p in (a,b):Image.new("RGB",(300,120),"green").save(p)
        archive=self.root/'two.fdshots'
        v.export_files([a,b],archive,SECRET)
        def press(name):
            next(button for button in ui.buttons if button['text']==name).invoke()
            until=time.monotonic()+10
            while ui.busy and time.monotonic()<until:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(ui.busy)
        v.present(ui,None)
        target=self.root/'two-截图'
        for save in (False,True):
            next(w for w in ui.main.winfo_children() if w.winfo_class()=='TEntry').insert(0,SECRET)
            with patch.object(v.filedialog,'askopenfilename',return_value=str(archive)):
                press('恢复截图')
            listing=next(c for row in ui.main.winfo_children() for c in row.winfo_children() if c.winfo_class()=='Listbox')
            self.assertEqual(listing.curselection(),())
            with patch.object(v.filedialog,'askdirectory',return_value=str(self.root)) as chooser:
                press('恢复所选截图…')
                chooser.assert_not_called()
                press('全选')
                self.assertEqual(listing.curselection(),(0,1))
                press('清空选择')
                listing.selection_set(1)
                press('显示缩略图')
                self.assertTrue(any(getattr(w,'photo',None) for w in listing.master.winfo_children()))
                self.assertFalse(target.exists())
                press('恢复所选截图…' if save else '取消')
            self.assertEqual(target.exists(),save)
        self.assertEqual(list(target.iterdir()),[target/'截图-002.jpg'])
        self.assertEqual((target/'截图-002.jpg').read_bytes(),b.read_bytes())

    def test_corrupt(self):
        with self.assertRaises(v.Error):v.pin_info(self.pin[:-1])
        v.write_package(self.archive,SECRET,v.PIN,self.pin)
        data=bytearray(self.archive.read_bytes())
        data[-1]^=1
        self.archive.write_bytes(data)
        with self.assertRaises(v.Error):v.read_package(self.archive,SECRET,v.PIN)

    def test_hidden_helper_pipe(self):
        # Drive actual entry points and dialogs with synthetic choices only.
        script=Path(__file__).resolve().with_name("notes_ui.py")
        code="""
import sys,runpy,tkinter as t
from tkinter import filedialog,messagebox,ttk
from pathlib import Path
sys.argv.pop(0)
sys.path.insert(0,str(Path(sys.argv[0]).parent))
import visual_transfer as v
filedialog.asksaveasfilename=filedialog.askopenfilename=lambda **k:sys.argv[2]
messagebox.askokcancel=lambda *a,**k:True
real=v.present
def drive(ui,data):
    ui.root.withdraw()
    real(ui,data)
    for e in ui.main.winfo_children():
        if isinstance(e,ttk.Entry):e.insert(0,"unit-test-2026")
    ui.buttons[0 if data else 2].invoke()
    if data:
        def check():
            if ui.busy:ui.root.after(50,check)
            else:ui.close()
        ui.root.after(50,check)
v.present=drive
runpy.run_path(sys.argv[0],run_name="__main__")
"""
        for mode,payload in (("save_pin",self.pin),("visuals",b"")):
            res=subprocess.run([sys.executable,"-E","-P","-B","-X","utf8","-c",code,str(script),mode,str(self.archive)],
                input=payload,cwd=self.root,env=dict(os.environ,LOCALAPPDATA=str(self.root),FLOWDECK_SOURCE_VIEW=""),
                stdout=subprocess.PIPE,timeout=30,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if payload:self.assertTrue(self.archive.exists())
            else:self.assertEqual(res.stdout,self.pin)
