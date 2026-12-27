"""Synthetic documents only. Never submit a real translation prompt."""
import os, subprocess, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
import document_handoff as c


class Handoff(unittest.TestCase):
    def test_review_office_results(self):
        from zipfile import ZipFile
        for ext,part in c.OFFICE_ROOTS.items():
            with self.subTest(ext=ext):
                original=self.root/("example"+ext)
                copy=self.root/("source"+ext)
                target=self.root/("translated"+ext)
                def sample(path,text,media=b"image",link="a",formula="B1+1"):
                    with ZipFile(path,"w") as z:
                        tag="si" if ext==".xlsx" else "p"
                        sheet={".xlsx":"xl/worksheets/sheet1.xml",".pptx":"ppt/slides/slide1.xml"}.get(ext,part)
                        if sheet!=part:z.writestr(part,"<root/>")
                        if ext==".pptx":z.writestr("ppt/slideMasters/slideMaster1.xml","<p><t>Placeholder</t></p>")
                        z.writestr(sheet,f'<root><{tag}><t>{text}</t></{tag}><c r="A1"><f>{formula}</f></c></root>')
                        z.writestr("word/media/picture.png",media)
                        z.writestr("_rels/x.rels",f'<Relationships><Relationship TargetMode="External" Target="{link}"/></Relationships>')
                sample(original,"Dose 12 mg")
                copy.write_bytes(original.read_bytes())
                check=lambda:c.review_document(self.root,original)
                self.assertIn("暂未找到",check())
                target.write_bytes(copy.read_bytes())
                self.assertIn("完全相同",check())
                sample(target,"剂量 12 mg")
                self.assertIn("未发现",check())
                self.assertIn("双语模式",c.review_document(self.root,original,True))
                sample(target,"剂量 12 g",b"changed","b","B2+1")
                issues=check()
                for key in ("图片或媒体","外部链接","数字或单位"):
                    self.assertIn(key,issues)
                if ext==".xlsx":self.assertIn("公式",issues)
                sample(target,"Dose 12 mg",b"other")
                self.assertIn("文字未变",check())
                target.write_bytes(b"incomplete")
                self.assertIn("格式异常",check())
                self.assertEqual(copy.read_bytes(),original.read_bytes())
                original.write_bytes(b"edited")
                self.assertIn("不一致",check())

    def test_background_pipe(self):
        import json,harness
        def run(args,data,tmp,env,timeout,cancel):
            self.assertIn("--sandbox",args)
            self.assertIn("--disable-slash-commands",args)
            self.assertNotIn("Response"," ".join(args))
            self.assertNotIn("OPENAI_API_KEY",env)
            self.assertFalse(list(Path(tmp).iterdir()))
            self.assertEqual(json.loads(data),{"blocks":[{"id":"1","text":"Response 12.5%"}]})
            return '{"blocks":[{"id":"1","text":"响应 12.5%"}]}'.encode()
        with patch.object(c,"_exe",return_value=self.exe),patch.object(harness,"_run",side_effect=run),patch.dict(os.environ,OPENAI_API_KEY="dummy"):
            self.assertEqual(c.background_ocr(self.exe,["Response 12.5%"],"zh",None),["响应 12.5%"])

    def test_background_rejects_corruption_and_cancellation(self):
        import harness,threading
        with patch.object(c,"_exe",return_value=self.exe):
            for bad in [b'{}',b'{"blocks":[{"id":"1","text":"x 13"}]}',b'{"blocks":[{"id":"2","text":"x 12"}]}']:
                with patch.object(harness,"_run",return_value=bad) as run,self.assertRaises(harness.Failure):
                    c.background_ocr(self.exe,["x 12"],"en",None)
                run.assert_called_once()
            stop=threading.Event()
            stop.set()
            with patch.object(subprocess,"Popen") as launch,self.assertRaises(harness.Failure):
                c.background_ocr(self.exe,["x"],"en",stop)
            launch.assert_not_called()

    def test_completed_ocr_cleanup_is_scoped(self):
        sources=["测试 12.5%"]
        with patch.object(subprocess,"Popen"):
            folder=c.handoff("source.json",c.DIRECTIONS[1],self.exe,self.root,ocr=sources)
            doc=c.handoff(self.src,c.DIRECTIONS[1],self.exe,self.root)
        extra=folder/"personal.txt"
        extra.write_bytes(b"untouched")
        result=folder/"translated.json"
        result.write_bytes(b'[{"id":1,"text":"Test 12.5%"}]')
        labels,data=c.read_labels(folder,1,snapshot=True)
        self.assertEqual(labels,["Test 12.5%"])
        result.write_bytes(data+b" ")
        self.assertFalse(c.clear_ocr_exchange(folder,sources,data))
        self.assertTrue((folder/"source.json").exists())
        self.assertEqual(result.read_bytes(),data+b" ")
        result.write_bytes(data)
        self.assertFalse(c.clear_ocr_exchange(folder,["different"],data))
        self.assertTrue(c.clear_ocr_exchange(folder,sources,data))
        self.assertEqual(list(folder.iterdir()),[extra])
        self.assertEqual(extra.read_bytes(),b"untouched")
        self.assertFalse(c.clear_ocr_exchange(doc,sources,data))
        self.assertEqual((doc/"source.pptx").read_bytes(),b"fixture")

    def test_account_status_only(self):
        with patch.object(c,"_exe",return_value=self.exe),patch.object(subprocess,"run") as run:
            for code,expected in [(0,"a***@example.org"),(1,"尚未登录"),(2,"无法确认")]:
                run.return_value=subprocess.CompletedProcess([],code,b"",b"Signed in as alice@example.org (Google OAuth).\nprivate")
                msg=c.account_status()
                self.assertIn(expected,msg)
                self.assertNotIn("alice",msg)
                self.assertNotIn("private",msg)
                self.assertEqual(run.call_args.args[0],[self.exe,"login","--status"])
            run.side_effect=subprocess.TimeoutExpired("agy",5)
            self.assertIn("无法确认",c.account_status())

    def test_ocr_labels(self):
        import json
        with patch.object(subprocess,"Popen") as launch:
            folder=c.handoff("source.json",c.DIRECTIONS[0],self.exe,self.root,ocr=["Synthetic text"])
        self.assertNotIn("Synthetic text",str(launch.call_args.args))
        self.assertEqual([p.name for p in folder.iterdir()],["source.json"])
        path=folder/"translated.json"
        with self.assertRaises(FileNotFoundError):c.read_labels(folder,1)
        for row in [dict(id=True,text="a"),dict(id=2,text="a"),dict(id=1,text="a",extra=True),dict(id=1,text=4),dict(id=1,text="a"*1048576)]:
            path.write_text(json.dumps([row]),encoding="utf8")
            with self.assertRaises(ValueError):c.read_labels(folder,1)
        path.write_text(json.dumps([dict(id=1,text="测试")]),encoding="utf8")
        self.assertEqual(c.read_labels(folder,1),["测试"])

    def test_explorer_and_picker_formats(self):
        import selection
        for ext in (".txt",".rtf",".epub",".markdown",".bmp",".tif",".tiff",".webp"):
            self.assertIn(ext,c.DOCUMENTS)
        for ext in c.DOCUMENTS:
            doc=self.root/("中文文档"+ext.upper())
            doc.touch()
            self.assertTrue(selection.compatible("translate",[doc]),ext)
            self.assertIn("source"+ext,c.instruction(doc.suffix.lower(),c.DIRECTIONS[0]))
            self.assertFalse(selection.compatible("translate",[doc,self.src]))
        self.assertFalse(selection.compatible("translate",[Path(self.exe)]))

    def test_action_routes_to_antigravity_only(self):
        import notes_ui, selection
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        with patch.object(selection,"from_origin",return_value=[self.src]) as read, \
                patch.object(subprocess,"Popen",side_effect=AssertionError("must not launch")):
            os.environ["FLOWDECK_SOURCE_VIEW"]="1,2,3"
            ui.start("translate")
            read.assert_called_once_with("1,2,3","translate")
            self.assertEqual(ui.selected,[self.src])
            action=next(b for b in ui.buttons if b["text"]=="交给 Antigravity")
            action.invoke()
            self.assertIn("未找到",ui.msg.get())
            self.assertFalse((self.root/"FlowDeck"/"Translations").exists())

    def test_check_only_uses_version_and_help(self):
        def fake(cmd,**kwargs):
            self.assertEqual(cmd[0],self.exe)
            self.assertEqual(kwargs["stdin"],subprocess.DEVNULL)
            return subprocess.CompletedProcess(cmd,0,b"1.6.4" if cmd[1]=="--version" else b"",b"" if cmd[1]=="--version" else b"--prompt-interactive")
        with patch.object(c,"_exe",return_value=self.exe),patch.object(subprocess,"run",side_effect=fake) as probe:
            self.assertIn("1.6.4",c.inspect_cli())
            self.assertEqual([x.args[0][1:] for x in probe.call_args_list],[["--version"],["--help"]])
        with patch.object(c,"_exe",return_value=self.exe),patch.object(subprocess,"run",side_effect=subprocess.TimeoutExpired("agy",5)):
            self.assertIn("无法检查",c.inspect_cli())

    def setUp(self):
        tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.root=Path(tmp)
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=tmp,OPENAI_API_KEY="not-a-key"))
        self.src=self.root/"中文 & (draft) %PATH%.PPTX"
        self.src.write_bytes(b"fixture")
        self.exe=str(self.root/"fake.exe")
        Path(self.exe).touch()

    def test_isolated_copy(self):
        with patch.object(subprocess,"Popen") as launch:
            first=c.handoff(self.src,c.DIRECTIONS[0],self.exe,self.root)
            second=c.handoff(self.src,c.DIRECTIONS[-1],self.exe,self.root)
        self.assertNotEqual(first,second)
        self.assertEqual((first/"source.pptx").read_bytes(),b"fixture")
        args,kw=launch.call_args
        self.assertEqual(kw["cwd"],second)
        self.assertNotIn("OPENAI_API_KEY",kw["env"])
        self.assertNotIn(self.src.name,str(args))
        self.assertIn(c.DIRECTIONS[-1],args[0][-1])
        self.assertEqual(args[0][:2],[self.exe,"-i"])
        self.assertNotIn("GEMINI_API_KEY",kw["env"])
        self.assertEqual(kw["creationflags"],subprocess.CREATE_NEW_CONSOLE)
        (first/"source.pptx").write_bytes(b"changed")
        self.assertEqual(self.src.read_bytes(),b"fixture")

    def test_failure_cleanup(self):
        with patch.object(subprocess,"Popen",side_effect=OSError),self.assertRaises(OSError):
            c.handoff(self.src,c.DIRECTIONS[0],self.exe,self.root)
        self.assertEqual(list(self.root.glob("FlowDeck-*")),[])
        with self.assertRaises(ValueError):
            c.handoff(Path(self.exe),c.DIRECTIONS[0],self.exe,self.root)

    def test_tray_entry(self):
        import notes_ui
        from tkinter import ttk,messagebox
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[self.src]
        c.handoff_ui(ui)
        go=next(b for b in ui.buttons if b["text"]=="交给 Antigravity")
        with patch.object(c,"_exe",return_value=self.exe),patch.object(messagebox,"askyesno",side_effect=[False,True]),patch.object(c,"handoff",return_value=self.root) as hand:
            go.invoke()
            hand.assert_not_called()
            go.invoke()
            deadline=time.monotonic()+4
            while ui.busy and time.monotonic()<deadline:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(ui.busy)
            hand.assert_called_once()
            self.assertEqual(hand.call_args.args[0],self.src)
            self.assertIn("启动 Antigravity",ui.msg.get())
