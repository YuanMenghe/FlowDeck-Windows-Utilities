import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import doctor_ui as d


class DoctorTests(unittest.TestCase):
    def setUp(self):
        blank = tempfile.TemporaryDirectory()
        self.addCleanup(blank.cleanup)
        self.root = Path(blank.name)
        self.enterContext(patch.dict(os.environ, {"PATH": str(self.root), "APPDATA": str(self.root),
                                                 "ANTHROPIC_API_KEY": "NO_SECRET_IN_REPORT"}, clear=True))
        self.enterContext(patch.object(d, "_module", return_value=False))
        self.enterContext(patch.object(d, "_office", return_value=False))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("cannot start CLI")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("no network")))

    def make(self, name):
        file = self.root/name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"simulated")

    def status(self):
        return {row["name"]: row for row in d.describe(d.probe(self.root))}

    def test_compact_optional_models_and_damaged_full_package(self):
        for name in ("runtime/python.exe","runtime/python313._pth","runtime/pdf-runtime.txt","换机说明.txt"):
            self.make(name)
        checks=d.probe(self.root)
        rows={row["name"]:row for row in d.tasks(checks)+d.describe(checks)}
        for name in ("本地模型","翻译运行库","截图双语翻译"):
            self.assertEqual(rows[name]["status"],d.OPTIONAL)
            self.assertFalse(rows[name]["missing"])
            self.assertIn("Antigravity",rows[name]["guide"])
        self.assertTrue(rows["中英文 OCR"]["missing"])
        self.assertNotIn("离线截图英译中",rows)
        self.assertIn("translate_ui.py",rows["截图校对 · 英文原图"]["missing"])
        self.assertIn("agy.exe",rows["截图翻译 · Antigravity"]["missing"])
        self.assertNotIn("agy.exe",rows["截图校对 · 中文原图"]["missing"])
        for dep in ("FlowDeck.exe","便携 Tk","便携 Pillow","Tesseract","eng","scan_local.py",
                    "translate_ui.py","local_translate.py","harness.py","document_handoff.py"):
            checks[dep]=True
        checks["chi_sim"]=False
        checks["agy.exe"]=True
        rows={row["name"]:row for row in d.tasks(checks)}
        self.assertEqual(rows["截图校对 · 英文原图"]["status"],d.READY)
        self.assertEqual(rows["截图校对 · 中文原图"]["missing"],["chi_sim"])
        self.assertEqual(rows["截图翻译 · Antigravity"]["status"],d.MANUAL)
        self.make("runtime/translation-runtime.txt")
        full=self.status()
        self.assertEqual(full["本地模型"]["guide"],d.REPAIR)
        self.assertEqual(full["翻译运行库"]["status"],d.MISSING)

    def test_recording_portable(self):
        for name in ("runtime/python.exe","runtime/python313._pth","runtime/DLLs/_tkinter.pyd",
                     "runtime/PIL/Image.py","src/video_record.py"):
            self.make(name)
        def rows():
            rows = {row["name"]: row for row in d.recording_rows(d.probe(self.root))}
            return rows["MP4 录屏"], rows["录屏加系统声音或麦克风"]
        with patch.object(d,"_module",return_value=True):
            video, audio = rows()
            self.assertEqual(video["missing"],["FFmpeg"])
            self.assertEqual(audio["missing"],["FFmpeg","PyAudioWPatch"])
            self.make("tools/ffmpeg.exe")
            self.make("runtime/pyaudiowpatch/__init__.py")
            video, audio = rows()
            self.assertEqual(video["status"],d.READY)
            self.assertIn("无声",audio["guide"])
            self.make("runtime/_portaudiowpatch.cp313-win_amd64.pyd")
            self.assertEqual(rows()[1]["status"],d.READY)
            (self.root/"tools/ffmpeg.exe").write_bytes(b"")
            self.assertEqual(rows()[0]["missing"],["FFmpeg"])

    def test_capture_cloud_presence_only(self):
        os.environ["LOCALAPPDATA"]=str(self.root)
        for helper in ("notes_ui","capture_translate","scan_local","overlay","siyuan"):
            self.make(f"src/{helper}.py")
        def check(expected, missing):
            with patch.object(Path,"read_bytes",side_effect=AssertionError),patch.object(Path,"read_text",side_effect=AssertionError):
                checks = d.probe(self.root)
            checks.update({"便携 Tk":True,"便携 Pillow":True,"Tk":False,"Pillow":False,
                           "FlowDeck.exe":True,"使用便携助手":True,"Tesseract":True,"eng":True,
                           "chi_sim":not missing})
            for view in (d.tasks,d.describe):
                row=next(r for r in view(checks) if r["name"]==d.CAPTURE_CLOUD)
                self.assertEqual(row["status"],expected)
                self.assertEqual(row["missing"],missing)
                self.assertNotIn(str(self.root),str(row))
                self.assertNotIn("NO_SECRET_IN_REPORT",str(row))
        check(d.AUTH,[])
        self.make("FlowDeck/siliconflow.dpapi")
        check("待验证",[])
        check("需补齐",["chi_sim"])

    def test_encoder_local_paths_only(self):
        self.make("ffmpeg.exe")
        with patch.object(os,"get_exec_path",return_value=[".",r"\\server\share",str(self.root)]):
            self.assertEqual(d.recording_components(self.root,False),(self.root/"ffmpeg.exe",False))
            self.make("tools/ffmpeg.exe")
            self.assertEqual(d.recording_components(self.root,False)[0],self.root/"tools/ffmpeg.exe")

    def test_recording_modes_use_distinct_dependencies(self):
        for name in ("runtime/python.exe", "runtime/python313._pth", "runtime/DLLs/_tkinter.pyd",
                     "runtime/PIL/Image.py", "src/video_record.py", "src/app_audio.py",
                     "tools/ffmpeg.exe", "tools/flowdeck-audio.exe"):
            self.make(name)
        with patch.object(os, "get_exec_path", return_value=[]):
            for view in (d.tasks, d.describe):
                def rows():
                    return {row["name"]: row for row in view(d.probe(self.root))}
                self.assertEqual(rows()["录屏加指定软件声音"]["missing"], [])
                self.assertEqual(rows()["动作盘录音"]["missing"], [])
                helper = self.root / "tools/flowdeck-audio.exe"
                helper.write_bytes(b"")
                self.assertEqual(rows()["动作盘录音"]["missing"], ["flowdeck-audio.exe"])
                self.assertEqual(rows()["MP4 录屏"]["missing"], [])
                self.assertEqual(rows()["录屏加指定软件声音"]["missing"], ["flowdeck-audio.exe"])
                helper.write_bytes(b"fixture")

    def test_siyuan_presence_only(self):
        os.environ["LOCALAPPDATA"]=str(self.root)
        for module in ("siyuan","notes_ui","sharehtml"):
            self.make("src/"+module+".py")
        def validate(expected):
            with patch.object(Path,"read_bytes",side_effect=AssertionError),patch.object(Path,"read_text",side_effect=AssertionError):
                checks=dict(d.probe(self.root),Tk=True,Pillow=True,Mistune=True)
            rows=[r for r in d.tasks(checks)+d.describe(checks) if r["name"].startswith("思源")]
            self.assertEqual([r["status"] for r in rows],[expected]*3)
            self.assertNotIn(str(self.root),str(rows))
            checks["Pillow"]=False
            self.assertEqual(next(r for r in d.tasks(checks) if r["name"].startswith("思源"))["status"],"需补齐")
        validate(d.AUTH)
        self.make("FlowDeck/siyuan.dpapi")
        validate("待验证")
        (self.root/"FlowDeck/siyuan.dpapi").write_bytes(b"")
        validate(d.AUTH)

    def test_missing_partial_and_installed(self):
        self.assertEqual(self.status()["中英文 OCR"]["status"],d.MISSING)
        self.make("tesseract.exe")
        self.make("tessdata/eng.traineddata")
        self.assertEqual(self.status()["中英文 OCR"]["status"],d.PARTIAL)
        self.make("tessdata/chi_sim.traineddata")
        self.assertEqual(self.status()["中英文 OCR"]["status"],d.READY)
        os.environ["TESSDATA_PREFIX"] = str(self.root/"other")
        self.assertEqual(self.status()["中英文 OCR"]["missing"],["eng","chi_sim"])

    def test_pdf_module_and_portable_override(self):
        with patch.object(d,"_module",side_effect=lambda name:name=="pymupdf"):
            self.assertEqual(self.status()["PDF 工具"]["status"],d.READY)
        with patch.object(d,"_module",side_effect=lambda name:name=="fitz"):
            self.assertEqual(self.status()["PDF 工具"]["status"],d.MISSING)
        for name in ("runtime/python.exe","runtime/python313._pth","runtime/pymupdf/__init__.py"):
            self.make(name)
        self.assertEqual(self.status()["PDF 工具"]["status"],d.READY)

    def make_assets(self,folder,groups):
        files={}
        for names in groups.values():
            for name in names:
                self.make(folder+"/"+name)
                files[name]=d._fingerprint(self.root/folder,name)
        (self.root/folder/d.INVENTORY).write_text(json.dumps(files),encoding="utf8")

    def test_directional_damage(self):
        for name in ("python.exe","python313._pth","office-runtime.txt"):
            self.make("runtime/"+name)
        self.make_assets("translation",d.MODEL_GROUPS)
        self.make_assets("ocr",d.OCR_GROUPS)
        for path,direction in (("translation/model/model.bin","英译中"),
                               ("translation/zh-en/model/model.bin","中译英"),
                               ("ocr/tessdata/chi_sim.traineddata","中译英")):
            (self.root/path).write_bytes(b"simulAted")
            rows={row["name"]:row for row in d.tasks(d.probe(self.root))}
            for label in ("英译中","中译英"):
                self.assertEqual(path in rows["离线截图"+label]["missing"],direction==label)
            self.make(path)

    def test_partial_runtime_and_repair(self):
        self.make_assets("translation",d.MODEL_GROUPS)
        for name in ("python.exe","python313._pth","translation-runtime.txt",
                     *d.PDF_FILES,*d.TRANSLATE_FILES):
            self.make("runtime/"+name)
        runtime=self.root/"runtime"
        entries={name:d._fingerprint(runtime,name) for name in d.PDF_FILES+d.TRANSLATE_FILES}
        (runtime/d.INVENTORY).write_text(json.dumps(entries),encoding="utf8")
        self.make("src/pdf_local.py")
        with patch.object(d.sys,"executable",str(self.root/"runtime/python.exe")), \
             patch.object(d,"_module",return_value=True):
            for name,affected,unaffected in (
                ("msvcp140.dll",["合并与拆分 PDF","扫描 PDF 转 Word","离线截图英译中"],["图片表格转 Excel"]),
                ("pymupdf/_extra.pyd",["合并与拆分 PDF","扫描 PDF 表格转 Excel"],["离线截图中译英"]),
                ("ctranslate2/ctranslate2.dll",["离线截图中译英"],["合并与拆分 PDF"])):
                key="runtime/"+name
                (self.root/key).write_bytes(b"")
                rows={row["name"]:row for row in d.tasks(d.probe(self.root))}
                for task in affected:
                    self.assertIn(key,rows[task]["missing"])
                    self.assertEqual(d.REPAIR,rows[task]["guide"])
                for task in unaffected:self.assertNotIn(key,rows[task]["missing"])
                self.make(key)
            self.assertEqual(self.status()["PDF 工具"]["status"],d.READY)
            self.assertEqual(self.status()["翻译运行库"]["status"],d.READY)
            (runtime/"msvcp140.dll").write_bytes(b"simulAted")
            self.assertEqual(self.status()["PDF 工具"]["missing"],["runtime/msvcp140.dll"])
            self.make("runtime/msvcp140.dll")
            for bad in (b"{}",b"[",b" "*5000,b'{"../../secret":"x"}'):
                (runtime/d.INVENTORY).write_bytes(bad)
                self.assertEqual(self.status()["PDF 工具"]["missing"],["runtime/"+d.INVENTORY])

    def test_system_conversion_ignores_broken_documents_runtime(self):
        for name in ("python.exe","python313._pth","pdf-runtime.txt","pymupdf/__init__.py"):
            self.make("runtime/"+name)
        with patch.object(d,"_module",return_value=True):
            rows={row["name"]:row for row in d.tasks(d.probe(self.root))}
            self.assertIn("runtime/msvcp140.dll",rows["合并与拆分 PDF"]["missing"])
            for task in ("扫描 PDF 转 Word","离线截图英译中"):
                self.assertNotIn("runtime/msvcp140.dll",rows[task]["missing"])

    def test_auth_not_inspected(self):
        self.make("npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")
        self.make("src/siyuan.py")
        self.make("src/notes_ui.py")
        with patch.object(Path, "read_bytes", side_effect=AssertionError), \
             patch.object(Path, "read_text", side_effect=AssertionError):
            data = self.status()
        self.assertEqual(data["Claude Code 翻译"]["status"],d.AUTH)
        self.assertEqual(data["思源读写"]["status"],d.AUTH)
        out = json.dumps(data,ensure_ascii=False)
        self.assertNotIn("NO_SECRET_IN_REPORT",out)
        self.assertNotIn(self.root.name,out)

    def test_office_is_not_automation(self):
        with patch.object(d, "_office", side_effect=lambda name: name=="Word"):
            data = self.status()
        self.assertEqual(data["Word 注册"]["status"],d.READY)
        self.assertEqual(data["Word 与 PDF 互转"]["status"],d.PARTIAL)
        self.assertEqual(data["Excel 注册"]["status"],d.MISSING)

    def test_direction_models(self):
        for name in ("model/model.bin","model/config.json","model/shared_vocabulary.json","sentencepiece.model"):
            self.make("translation/"+name)
        self.assertEqual(self.status()["本地模型"]["missing"],["中译英"])
        self.assertEqual(self.status()["本地模型"]["status"],d.PARTIAL)

    def test_no_network_paths(self):
        self.assertFalse(d._local(Path(r"\\host\folder\tool")))
        self.assertFalse(d._local(Path("relative")))

    def test_task_split(self):
        checks=dict.fromkeys(("Pillow","Tesseract","eng","chi_sim","scan_local.py",
                              "scan_table.py","openpyxl","CTranslate2","SentencePiece",
                              "FlowDeck.exe","英译中","中译英"),True)
        def rows():
            return {item["name"]:item for item in d.tasks(checks)}
        self.assertEqual(rows()["图片表格转 Excel"]["status"],d.READY)
        self.assertEqual(rows()["扫描 PDF 表格转 Excel"]["missing"],["PyMuPDF"])
        checks["chi_sim"]=False
        self.assertEqual(rows()["离线截图英译中"]["status"],d.READY)
        self.assertEqual(rows()["离线截图中译英"]["missing"],["chi_sim"])

    def test_mixed_runtime(self):
        for name in ("runtime/python.exe","runtime/python313._pth","runtime/pymupdf/__init__.py",
                     "runtime/DLLs/_tkinter.pyd","runtime/PIL/Image.py","runtime/mistune/__init__.py",
                     "src/notes_ui.py","src/siyuan.py","src/sharehtml.py","src/pdf_local.py"):
            self.make(name)
        data={row["name"]:row for row in d.tasks(d.probe(self.root))}
        self.assertEqual(data["思源收藏与离线网页"]["status"],d.AUTH)
        self.assertEqual(data["合并与拆分 PDF"]["status"],d.READY)
        self.assertIn("PyMuPDF",data["扫描 PDF 转 Word"]["missing"])

    def test_document_handoff_discovery(self):
        os.environ["LOCALAPPDATA"]=str(self.root)
        for name in ("agy.exe","src/document_handoff.py","Programs/antigravity/Antigravity.exe"):
            self.make(name)
        self.assertEqual(self.status()[d.HANDOFF]["missing"],["agy.exe"])
        self.make("agy/bin/agy.exe")
        self.assertEqual(self.status()[d.HANDOFF]["status"],d.MANUAL)
        checks=d.probe(self.root)
        checks.update({"Tk":True,"使用便携助手":False})
        task=next(row for row in d.tasks(checks) if row["name"]==d.HANDOFF)
        self.assertEqual(task["status"],d.MANUAL)
        self.assertNotIn(str(self.root),str(task))
        (self.root/"agy/bin/agy.exe").write_bytes(b"")
        self.assertEqual(self.status()[d.HANDOFF]["missing"],["agy.exe"])

    def test_cli_layout(self):
        for name in ("src/harness.py","src/codex_translate.py","opencode.cmd","dsh.cmd","codex.exe"):
            self.make(name)
        before=self.status()
        for key in ("OpenCode Go 翻译","DSH 翻译","Codex CLI 翻译"):
            self.assertTrue(before[key]["missing"])
        for name in ("node_modules/@opencode/cli/bin/opencode.exe","DeepSeek Harness.exe",
                     "resources/app.asar","resources/runtime/cli/bin/dsh.cmd",
                     "npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"):
            self.make(name)
        os.environ["PATH"]+=os.pathsep+str(self.root/"resources/runtime/cli/bin")
        after=self.status()
        for key in ("OpenCode Go 翻译","DSH 翻译","Codex CLI 翻译"):
            self.assertEqual(after[key]["status"],d.AUTH,key)
        self.assertNotIn(str(self.root),str(after))


class DoctorWindow(unittest.TestCase):
    def test_switch_view(self):
        import notes_ui
        from tkinter import ttk
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        sample=dict(tasks=d.tasks({"Windows x64":True,"FlowDeck.exe":True}),
                    checks=[dict(name="test",missing=[],status=d.READY,guide="details")])
        with patch.object(ui,"run",side_effect=lambda fn,show:show(sample)),patch.object(ui,"setup") as setup:
            d.present(ui)
            setup.assert_not_called()
            next(w for w in widgets(ui.root) if "text" in w.keys() and w.cget("text")=="思源连接设置").invoke()
            setup.assert_called_once_with()
        combo=next(w for w in widgets(ui.root) if isinstance(w,ttk.Combobox))
        table=next(w for w in widgets(ui.root) if isinstance(w,ttk.Treeview))
        self.assertEqual(len(table.get_children()),len(sample["tasks"]))
        for index in (1,2,0):
            combo.current(index)
            combo.event_generate("<<ComboboxSelected>>")
            ui.root.update()
            if index==1:
                self.assertTrue(table.get_children())
                self.assertTrue(all(table.set(k,"status")=="需补齐" for k in table.get_children()))
            elif index==2:
                table.selection_set("0")
                ui.root.update()
                self.assertEqual(ui.msg.get(),"details")
            else:
                self.assertEqual(table.set("0","status"),d.READY)


if __name__ == "__main__":
    unittest.main()
