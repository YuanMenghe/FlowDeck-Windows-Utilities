"""Synthetic DOCX and simulated Rust cache. No model access or account required."""
import io
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import translate_ui as t

RESULT = {"blocks": [{"id":"b1", "text":"值 12[[FD1]]说明"}]}


class TranslationTests(unittest.TestCase):
    def setUp(self):
        # Release destroyed Tk windows on the owner thread before a later
        # worker allocates enough objects to trigger cyclic collection.
        import gc
        gc.collect()
        self.addCleanup(gc.collect)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name) / "source.docx"
        self.dest = Path(temp.name) / "result.docx"
        with ZipFile(self.src, "w") as z:
            z.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Value 12</w:t></w:r><w:r><w:t>Title</w:t></w:r></w:p>'
                '</w:body></w:document>')
        self.event = threading.Event()
        self.out = io.BytesIO()
        self.service = self.enterContext(patch.object(t.harness, "translate", return_value=RESULT["blocks"]))
        self.enterContext(patch.object(t.sys, "stdout", SimpleNamespace(buffer=self.out)))

    def invoke(self, raw=b"", agreed=True):
        with patch.object(t.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(raw))):
            return t._process(self.src, self.dest, "claude-login", "sonnet", "zh", self.event, agreed=agreed)

    def test_get_miss_put(self):
        self.assertEqual(self.invoke(b"\n\r\n")["hits"], 0)
        self.service.assert_called_once()
        req = t._text_key([dict(id="b1", text="Value 12[[FD1]]Title")],
                   version=t.VERSION, model="sonnet", provider="claude-login", target="zh")
        self.assertEqual(self.out.getvalue().splitlines(),
                         [b"GET", t._encode(req), b"", b"PUT", t._encode(req), t._encode(RESULT)])
        self.assertNotIn("blocks",req)
        self.assertEqual(len(req["blocks_sha256"]),64)

    def test_compact_text_keys(self):
        options=dict(provider="loopback",model="fixture",target="zh",version=t.VERSION)
        blocks=[dict(id="b1",text="Private source "*1000),dict(id="b2",text="Title")]
        first=t._text_key(blocks,**options)
        self.assertLess(len(t._encode(first)),512)
        self.assertNotIn("Private source",repr(first))
        self.assertEqual(first,t._text_key([dict(reversed(list(b.items()))) for b in blocks],**options))
        for other in [blocks[::-1],[dict(blocks[0],text=blocks[0]["text"].rstrip()),blocks[1]],
                      [blocks[0],dict(blocks[1],id="b3")]]:
            self.assertNotEqual(first,t._text_key(other,**options))
        for field in options:
            self.assertNotEqual(first,t._text_key(blocks,**dict(options,**{field:"other"})))

    def test_rejected_document_does_not_poison_retry(self):
        src=self.src.with_suffix(".md")
        dst=self.dest.with_suffix(".md")
        src.write_text("Dose **12.5** mg/kg/day daily",encoding="utf8")
        store={}
        def exchange(op,req,response=None):
            key=t._encode(req)
            if op==b"GET":return store.get(key)
            self.assertTrue(dst.exists())
            store[key]=response
        def run():
            return t._process(src,dst,"claude-api","demo","zh",self.event,agreed=True)
        def answer(batch,*args,**kwargs):
            return [dict(b,text=b["text"].replace("day","week")) for b in batch]
        self.service.side_effect=answer
        with patch.object(t,"_exchange",side_effect=exchange):
            with self.assertRaisesRegex(t.sy.Error,"单位"):run()
            self.assertFalse(dst.exists())
            self.assertFalse(store)
            self.service.side_effect=lambda batch,*args,**kwargs:[dict(b,text=b["text"].replace("Dose","剂量")) for b in batch]
            self.assertEqual(run()["sent"],1)
            self.assertEqual(dst.read_text(encoding="utf8"),"剂量 **12.5** mg/kg/day daily")
            dst.unlink()
            self.assertEqual(run()["hits"],1)
            self.assertEqual(self.service.call_count,2)

    def test_pending_result_limits(self):
        results=t._PendingResults()
        for n in range(55):results.add(n,{"data":"x"*48000})
        self.assertEqual(len(results.rows),50)
        self.assertLessEqual(results.size,1024*1024)
        self.assertEqual(results.size,sum(len(t._encode(r)) for _,r,_ in results.rows if r))
        self.assertIsNone(results.rows[0][1])
        results.add(55,{"data":"x"*65536})
        with patch.object(t,"_exchange") as cache:results.publish()
        self.assertEqual([call.args[1] for call in cache.call_args_list],list(range(6,56)))
        self.assertEqual(cache.call_args.args,(b"PUT",55,None))

    def test_range_checks_on_overlay_cache_read_and_write(self):
        source="Dose 5 to 10 mg"
        bad="剂量 5 和 10 mg"
        good="剂量 5 至 10 mg"
        with patch.object(t.harness,"local_model"),patch.object(t,"_exchange") as exchange:
            with self.assertRaisesRegex(t.harness.Failure,"范围"):
                t.overlay_cache("fixture","zh",source,bad)
            exchange.assert_not_called()
            exchange.return_value={"text":bad}
            with self.assertRaisesRegex(t.harness.Failure,"范围"):
                t.overlay_cache("fixture","zh",source)
            self.assertEqual(exchange.call_args.args[0],b"GET")
            self.assertEqual(t.overlay_cache("fixture","zh",source,good),good)
            self.assertEqual(exchange.call_args.args[0],b"PUT")

    def test_rejected_selection_range_is_not_cached(self):
        args=("Dose 5 to 10 mg","校对",t.harness.OPENAI_HOST,"fixture","test-key",self.event)
        with patch.object(t,"_exchange",return_value=None) as exchange,patch.object(t.harness,"console_call") as service:
            service.return_value={"blocks":[{"id":"selection","text":"Dose 5 and 10 mg"}]}
            with self.assertRaisesRegex(t.harness.Failure,"范围"):
                t._edit_text(*args,lambda *_:True)
            self.assertEqual([call.args[0] for call in exchange.call_args_list],[b"GET"])
            service.return_value={"blocks":[{"id":"selection","text":"Dosage 5 to 10 mg"}]}
            self.assertEqual(t._edit_text(*args,lambda *_:True),("Dosage 5 to 10 mg",False))
            self.assertEqual([call.args[0] for call in exchange.call_args_list],[b"GET",b"GET",b"PUT"])

    def test_cache_failure_after_save(self):
        with patch.object(t,"_exchange",side_effect=[None,t.harness.Failure("offline")]):
            result=self.invoke()
        self.assertTrue(self.dest.exists())
        self.assertIn("已保存",result["warnings"][-1])
        self.service.assert_called_once()

    def test_checked_hit(self):
        self.assertEqual(self.invoke(t._encode(RESULT)+b"\n")["hits"], 1)
        self.service.assert_not_called()
        with ZipFile(self.dest) as z:
            self.assertIn("说明", z.read("word/document.xml").decode())

    def test_keep_term_matching(self):
        terms=t._terms("AI，AI Studio, AI; 思源；C++")
        self.assertEqual(terms,("AI","AI Studio","思源","C++"))
        text="AI Studio AICore 用思源 C++ [[FD1]] {AI} [[FD_KEEP_AA]]"
        masked,markers=t._mask_terms([dict(id="a",text=text)],t._term_pattern(terms))
        self.assertEqual(list(markers.values()),["AI Studio","思源","C++"])
        self.assertIn("AICore",masked[0]["text"])
        self.assertIn("{AI}",masked[0]["text"])
        self.assertNotIn("[[FD_KEEP_AA]]",markers)
        for bad in ("a"*81,"[[FD2]]",",".join(map(str,range(51)))):
            with self.assertRaises(t.sy.Error):t._terms(bad)

    def test_keep_formatted_name(self):
        pattern=t._term_pattern(("Everything","Every","Project Nova","FlowDeck","AI"))
        text="Open Eve[[FD1]]ry[[FD2]]thing and Project [[FD3]]Nova, Everything. A[[FD4]]ICore {FlowDeck}."
        masked,markers=t._mask_terms([dict(id="b",text=text)],pattern)
        self.assertEqual(list(markers.values()),["Eve[[FD1]]ry[[FD2]]thing","Project [[FD3]]Nova","Everything"])
        self.assertIn("A[[FD4]]ICore {FlowDeck}",masked[0]["text"])
        self.assertEqual(t.harness.SLOT.sub(lambda m:markers.get(m[0],m[0]),masked[0]["text"]),text)
        for other in ("Flow{ID}Deck","Flow\nDeck","Flow[[OTHER]]Deck","Flow<tag>Deck"):
            self.assertFalse(t._mask_terms([dict(id="a",text=other)],pattern)[1])

    def test_formatted_names_roundtrip(self):
        with ZipFile(self.src,"w") as z:
            z.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Open Eve</w:t></w:r><w:r><w:rPr><w:b/></w:rPr>'
                '<w:t>ry</w:t></w:r><w:r><w:t>thing 12</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>Open Everything 12</w:t></w:r></w:p></w:body></w:document>')
        original=self.src.read_bytes()
        previews=[]
        self.service.side_effect=lambda blocks,*a,**kw:[dict(id=b["id"],text=b["text"].replace("Open","打开")) for b in blocks]
        with patch.object(t,"_exchange",return_value=None):
            result=t._process(self.src,self.dest,"claude-login","sonnet","zh",self.event,agreed=True,
                              terms=("Everything",),review=lambda n,b:previews.append(b) is None)
        self.assertEqual(result["matched_terms"],1)
        self.assertNotIn("Eve",str(previews))
        self.assertEqual(original,self.src.read_bytes())
        with ZipFile(self.dest) as z:
            xml=z.read("word/document.xml").decode()
            self.assertIn("打开 Eve</w:t>",xml)
            self.assertIn("<w:b/></w:rPr><w:t>ry</w:t>",xml)
            self.assertIn("thing 12</w:t>",xml)
            self.assertNotIn("FD_KEEP",xml)

    def separate_title(self,extra=""):
        # A style change within 12Title is not a word boundary.
        blocks=[dict(id="b",text="12[[FD1]]Title")]
        self.assertFalse(t._mask_terms(blocks,t._term_pattern(("Title",)))[1])
        with ZipFile(self.src) as z:xml=z.read("word/document.xml")
        with ZipFile(self.src,"w") as z:
            z.writestr("word/document.xml",xml.replace(b">Title<",f"> Title{extra}<".encode()))

    def test_terms_before_preview_and_cache(self):
        self.separate_title()
        requests=[]
        cache={}
        previews=[]
        def exchange(op,req,response=None):
            key=t._encode(req)
            requests.append(req)
            if op==b"GET":return cache.get(key)
            cache[key]=response
        self.service.side_effect=lambda blocks,*a,**kw:[dict(id=b["id"],text=b["text"].replace("Title","标题")) for b in blocks]
        with patch.object(t,"_exchange",side_effect=exchange):
            for i,terms in enumerate([("Value",),("Value",),("Value","Title"),()]):
                dest=self.dest.with_name(str(i)+".docx")
                result=t._process(self.src,dest,"claude-login","sonnet","zh",self.event,agreed=True,
                                  terms=terms,review=lambda n,b:previews.append(b) is None)
                self.assertEqual(result.get("matched_terms",0),len(terms))
                self.assertEqual(result["hits"],int(i==1))
                with ZipFile(dest) as z:
                    text=z.read("word/document.xml").decode()
                    self.assertIn("Value 12",text)
                    self.assertNotIn("FD_KEEP",text)
                    self.assertIn("Title" if i==2 else "标题",text)
        self.assertEqual(len(cache),2)
        self.assertEqual(len(previews),2)
        self.assertNotIn("Value",str(previews[0]))
        self.assertEqual(previews[0],self.service.call_args_list[0].args[0])
        self.assertEqual(t._text_key(previews[0])["blocks_sha256"],requests[0]["blocks_sha256"])
        self.assertNotIn("Title",str(requests))
        self.assertIn("Value",str(previews[-1]))

    def test_term_loss_or_reorder_not_cached(self):
        self.separate_title(" data")
        for text in ["丢失 12[[FD1]][[FD_KEEP_AB]] 数据","[[FD_KEEP_AB]] 12[[FD1]][[FD_KEEP_AA]] 数据"]:
            self.service.return_value=[dict(id="b1",text=text)]
            with patch.object(t,"_exchange",return_value=None) as cache:
                with self.assertRaises(t.sy.Error):
                    t._process(self.src,self.dest,"claude-login","sonnet","zh",self.event,agreed=True,terms=("Value","Title"))
                self.assertEqual(cache.call_count,1)
                self.assertIn("[[FD_KEEP_AB]]",str(self.service.call_args))
                self.assertNotIn("[[FD_KEEP_AB]]",str(cache.call_args))
                self.assertFalse(self.dest.exists())

    def test_keep_term_window(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        t.present(ui)
        button=next(b for b in ui.buttons if b["text"]=="术语与保留原文…")
        with patch.object(t,"TermEditor",side_effect=[SimpleNamespace(result=value)
                for value in (("FlowDeck","Everything"),None,())]):
            for label in ("术语 · 2","术语 · 2","术语与保留原文…"):
                button.invoke()
                self.assertEqual(button["text"],label)

    def test_import_terms(self):
        text="研究报告\tStudy report\r\nFlowDeck\t\r\nA, B\t甲，乙\r\nA; B\t\r\n研究报告=>Study report"
        words=t._terms(text)
        self.assertEqual(len(words),4)
        self.assertEqual(t._terms(t._term_text(words)),words)
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"Excel 导出.tsv"
            src.write_text(text,encoding="utf-16",newline="")
            self.assertEqual(t._load_terms(src),words)
            out=Path(tmp)/"自定义词表.txt"
            t._save_terms(out,words)
            with self.assertRaises(FileExistsError):t._save_terms(out,("other",))
            self.assertEqual(t._load_terms(out),words)
            for bad in (b"\xff",b"x"*65537,b"",b"a\0b"):
                src.write_bytes(bad)
                with self.assertRaises(t.sy.Error):t._load_terms(src)
        for bad in ("a\tb\tc","\tword","12 mg\t14 mg","abc\tdef=>ghi"):
            with self.assertRaises(t.sy.Error):t._terms(bad)
        with self.assertRaisesRegex(t.sy.Error,"第 3 行与第 1 行"):
            t._terms("a\tb\n\na\tc")

    def test_term_dialog(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"术语.tsv"
            target=Path(tmp)/"输出.txt"
            source.write_text("研究报告\tStudy report",encoding="utf8")
            errors=[]
            def drive():
                dialog=next(w for w in ui.root.winfo_children() if isinstance(w,t.TermEditor))
                try:
                    with patch.object(t.filedialog,"askopenfilename",return_value=str(source)):
                        dialog.load()
                        before=dialog.editor.get("1.0","end-1c")
                        self.assertIn("Study report",before)
                        source.write_text("研究报告\tStudies",encoding="utf8")
                        dialog.load()
                        self.assertIn("冲突",dialog.status.cget("text"))
                        self.assertEqual(dialog.editor.get("1.0","end-1c"),before)
                    with patch.object(t.filedialog,"asksaveasfilename",return_value=str(target)):
                        dialog.save()
                    self.assertEqual(t._load_terms(target),("FlowDeck","研究报告 => Study report"))
                    dialog.ok()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.cancel()
            ui.root.after(150,drive)
            dialog=t.TermEditor(ui.root,("FlowDeck",))
            if errors:raise errors[0]
            self.assertEqual(dialog.result,t._load_terms(target))

    def test_glossary_roundtrip(self):
        self.separate_title(" data")
        for bad in ("A=>","=>B","A=>B=>C","A=>甲,A=>乙","A,A=>乙","12 mg=>13 mg"):
            with self.assertRaises(t.sy.Error):t._terms(bad)
        cache={}
        def exchange(op,req,response=None):
            key=t._encode(req)
            if op==b"GET":return cache.get(key)
            cache[key]=response
        self.service.side_effect=lambda blocks,*a,**kw:blocks
        original=self.src.read_bytes()
        with patch.object(t,"_exchange",side_effect=exchange):
            for i,word in enumerate(("数值","数值","指标")):
                path=self.dest.with_name(f"glossary{i}.docx")
                result=t._process(self.src,path,"claude-login","sonnet","zh",self.event,agreed=True,
                    terms=t._terms(f"Value => {word}, Title"))
                self.assertEqual(result["hits"],int(i==1))
                self.assertEqual(result["matched_terms"],2)
                with ZipFile(path) as z:
                    xml=z.read("word/document.xml").decode()
                    self.assertIn(word+" 12",xml)
                    self.assertIn("Title",xml)
                    self.assertNotIn("FD_KEEP",xml)
        self.assertEqual(self.src.read_bytes(),original)
        self.assertNotIn("Value",str(self.service.call_args_list))
        self.assertNotIn("数值",str(self.service.call_args_list))

    def test_glossary_only_bypasses_both_models_and_fifo(self):
        from docx import Document
        doc=Document()
        for i in range(51):
            paragraph=doc.add_paragraph("overall ")
            paragraph.add_run(f"survival {i}.5%").bold=True
        doc.save(self.src)
        before=self.src.read_bytes()
        with patch.object(t,"_exchange") as cache,patch.object(t.local_translate,"translate") as local:
            for provider in ("local","claude-login","codex-api","opencode-go-cli","dsh-api"):
                path=self.dest.with_name(provider+".docx")
                result=t._process(self.src,path,provider,"fixture","zh",self.event,agreed=True,
                    terms=("overall survival => 总生存期",),review=lambda *_:self.fail("不应要求发送"))
                self.assertEqual((result["sent"],result["hits"],result["resolved"]),(0,0,51))
                paragraphs=Document(path).paragraphs
                self.assertEqual([p.text for p in paragraphs],[f"总生存期 {i}.5%" for i in range(51)])
                self.assertTrue(all(p.runs[-1].bold for p in paragraphs))
        self.assertEqual(self.src.read_bytes(),before)
        cache.assert_not_called()
        local.assert_not_called()
        self.service.assert_not_called()

    def test_measured_glossary_blocks(self):
        for text in ("[[FD_KEEP_AA]] ≤ 12.5[[FD1]] mg/dL","[[FD_KEEP_AA]] 4.8 mmol/L",
                     "[[FD_KEEP_AA]] 1.0e-3 mg","[[FD_KEEP_AA]] 99%"):
            self.assertFalse(t._needs_translation(dict(text=text)),text)
        for text in ("[[FD_KEEP_AA]] 5 minutes","[[FD_KEEP_AA]] 4.8 mmol/L stable",
                     "[[FD_KEEP_AA]] 12.5 mg 每日","[[FD_KEEP_AA]] 3 patients"):
            self.assertTrue(t._needs_translation(dict(text=text)),text)

    @unittest.skipUnless(t.local_translate.available("zh"),"optional offline model")
    def test_offline_mixed_glossary(self):
        from docx import Document
        doc=Document()
        doc.add_paragraph("Dose 12.5 mg")
        doc.add_paragraph("Open the file.")
        doc.add_paragraph("Rate 76.5%")
        doc.save(self.src)
        with patch.object(t,"_exchange",return_value=None) as cache,patch.object(
                t.local_translate,"translate",wraps=t.local_translate.translate) as model:
            info=t._process(self.src,self.dest,"local",t.local_translate.model_id("zh"),"zh",self.event,
                terms=("Dose => 剂量","Rate => 比例"))
        self.assertEqual(info["resolved"],2)
        model.assert_called_once()
        self.assertEqual([b["text"] for b in model.call_args.args[0]],["Open the file."])
        self.assertNotIn("12.5",str(cache.call_args_list))
        self.assertNotIn("76.5",str(cache.call_args_list))
        lines=[p.text for p in Document(self.dest).paragraphs]
        self.assertEqual(lines[0],"剂量 12.5 mg")
        self.assertIn("文件",lines[1])
        self.assertEqual(lines[2],"比例 76.5%")
        self.service.assert_not_called()

    def test_mixed_glossary_preview_cache_and_reassembly(self):
        from docx import Document
        doc=Document()
        for line in ("Value 123.45%","Open Title","Title 76.5%","Close Title","Value"):
            doc.add_paragraph(line)
        doc.save(self.src)
        previews=[]
        cached={}
        def exchange(op,req,response=None):
            key=t._encode(req)
            if op==b"GET":return cached.get(key)
            cached[key]=response
        self.service.side_effect=lambda blocks,*a,**kw:[
            dict(id=b["id"],text=b["text"].replace("Open","打开").replace("Close","关闭")) for b in blocks]
        with patch.object(t,"_exchange",side_effect=exchange):
            for i in range(2):
                dest=self.dest.with_name(f"mixed-{i}.docx")
                result=t._process(self.src,dest,"claude-login","fixture","zh",self.event,agreed=True,
                    terms=("Value => 数值","Title => 标题"),review=lambda n,b:previews.append((n,b)) is None)
                self.assertEqual((result["sent"],result["hits"],result["resolved"]),(1-i,i,3))
                self.assertEqual([p.text for p in Document(dest).paragraphs],
                    ["数值 123.45%","打开 标题","标题 76.5%","关闭 标题","数值"])
        self.service.assert_called_once()
        self.assertEqual(previews,[(1,self.service.call_args.args[0])])
        self.assertEqual(len(previews[0][1]),2)
        self.assertEqual(len(cached),1)
        for number in ("123.45","76.5"):
            self.assertNotIn(number,str(previews))
            self.assertNotIn(number,str(cached))
        with patch.object(t,"_exchange",return_value={"blocks":[dict(id="b1",text="wrong")]}) as bad:
            with self.assertRaises(t.sy.Error):
                t._process(self.src,self.dest,"claude-login","fixture","zh",self.event,agreed=True,
                    terms=("Value => 数值","Title => 标题"))
            bad.assert_called_once()
        self.assertFalse(self.dest.exists())
        self.service.assert_called_once()

    def test_glossary_offline_formatted(self):
        with ZipFile(self.src,"w") as z:
            z.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>overall </w:t></w:r><w:r><w:rPr><w:b/></w:rPr>'
                '<w:t>survival 12.5%</w:t></w:r></w:p></w:body></w:document>')
        with patch.object(t,"_exchange",return_value=None),patch.object(t.local_translate,"translate",side_effect=lambda blocks,*a:blocks):
            t._process(self.src,self.dest,"local","offline","zh",self.event,
                terms=t._terms("overall survival => 总生存期, survival => 生存"))
        with ZipFile(self.dest) as z:
            xml=z.read("word/document.xml").decode()
            self.assertIn("总生</w:t>",xml)
            self.assertIn("<w:b/></w:rPr><w:t>存期 12.5%</w:t>",xml)
        self.service.assert_not_called()

    def test_glossary_does_not_send_bare_identifiers_to_local_model(self):
        blocks=[dict(id="b1",text="[[FD_KEEP_AA]] 12.5%"),dict(id="b2",text="Hello")]
        with patch.object(t.local_translate,"translate",side_effect=lambda blocks,*a:blocks) as model:
            self.assertEqual(t._local_terms(blocks,{"[[FD_KEEP_AA]]":"PFS"},"zh",self.event),blocks)
            self.assertEqual(model.call_args.args[0],blocks[1:])

    def test_short_glossary_only_permits_expected_empty_runs(self):
        src="Pro[[FD1]]gression [[FD2]]free [[FD3]]survival[[FD4]] data"
        target=t._restore_term(src.split("[[FD4]]")[0],{"Progression free survival":"PFS"})
        self.assertEqual(t.doc_translate.MARK.sub("",target),"PFS")
        self.assertEqual(len(t.doc_translate.MARK.findall(target)),3)
        before=[dict(id="b1",text=src)]
        valid=target+"[[FD4]] 数据"
        layout={"b1":(set(t.doc_translate.MARK.findall(target)),
                       {i for i,s in enumerate(t.doc_translate.MARK.split(target)) if not s})}
        self.assertTrue(layout["b1"][1])
        t._validated(before,dict(blocks=[dict(id="b1",text=valid)]),layout)
        for text in (valid.replace(" 数据",""),valid.replace("P",""),valid.replace("[[FD1]]","")):
            with self.assertRaises(t.harness.Failure):
                t._validated(before,dict(blocks=[dict(id="b1",text=text)]),layout)

    def test_excel_overflow_filter(self):
        import tkinter as tk
        from tkinter import ttk
        from openpyxl import Workbook
        import notes_ui
        book=Workbook()
        for addr in ("A1","A10","AA1"):
            book.active[addr]="Example"
        for row in (1,10):
            book.active.row_dimensions[row].height=16
        book.active["A2"]="Example"
        book.active["B1"]="=SUM(1,2)"
        src=self.src.with_suffix(".xlsx")
        dst=self.dest.with_suffix(".xlsx")
        book.save(src)
        warnings=t.doc_translate.translate_file(src,dst,lambda blocks:[
            dict(id=b["id"],text="一段超过默认列宽的文字") for b in blocks])["warnings"]
        self.assertTrue(any("公式" in w for w in warnings))
        self.assertTrue(any("A2 已自动换行" in w for w in warnings))
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        top=t._review_list(ui.root,dst,warnings+["工作表 1 的 C1 可能超出列宽，请复核"])
        def children(widget):
            for w in widget.winfo_children():
                yield w
                yield from children(w)
        widgets=list(children(top))
        entry=next(w for w in widgets if isinstance(w,ttk.Entry))
        body=next(w for w in widgets if isinstance(w,tk.Text))
        next(w for w in widgets if isinstance(w,ttk.Checkbutton)).invoke()
        self.assertEqual(len(body.get("1.0","end-1c").splitlines()),4)
        for query in ("a1","$A$1"):
            entry.delete(0,"end")
            entry.insert(0,query)
            self.assertEqual(body.get("1.0","end-1c").splitlines(),[s for s in warnings if " 的 A1 " in s])

    def test_late_overflow_review(self):
        import tkinter as tk
        from tkinter import ttk
        import notes_ui
        from pptx import Presentation
        from pptx.util import Pt
        from pptx.enum.text import MSO_AUTO_SIZE
        deck=Presentation()
        for i in range(105):
            slide=deck.slides.add_slide(deck.slide_layouts[6])
            frame=slide.shapes.add_textbox(Pt(0),Pt(0),Pt(70 if i==104 else 200),Pt(20 if i==104 else 70)).text_frame
            slide.shapes[0].name="结局指标\n标题" if i==104 else "可能溢出示例"
            frame.auto_size=MSO_AUTO_SIZE.NONE
            frame.word_wrap=True
            run=frame.paragraphs[0].add_run()
            run.font.size=Pt(22)
            run.text="样例"
        src=self.src.with_suffix(".pptx")
        dst=self.dest.with_suffix(".pptx")
        deck.save(src)
        warnings=t.doc_translate.translate_file(src,dst,lambda blocks:[
            dict(id=b["id"],text="International multicenter randomized controlled clinical trial") for b in blocks])["warnings"]
        self.assertEqual(len(warnings),105)
        self.assertIn("选择窗格「结局指标 标题」",warnings[-1])
        self.assertIn("仍可能溢出",warnings[-1])
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        top=t._review_list(ui.root,dst,warnings)
        def children(widget):
            for w in widget.winfo_children():
                yield w
                yield from children(w)
        widgets=list(children(top))
        buttons={b["text"]:b for b in widgets if isinstance(b,(ttk.Button,ttk.Checkbutton))}
        entry=next(w for w in widgets if isinstance(w,ttk.Entry))
        body=next(w for w in widgets if isinstance(w,tk.Text))
        def lines():return body.get("1.0","end-1c").splitlines()
        self.assertEqual(lines()[0],warnings[-1])
        for term in ["1","第1页","01页"]:
            entry.insert(0,term)
            self.assertEqual(lines(),[warnings[0]])
            entry.delete(0,"end")
        entry.insert(0,"结局指标")
        self.assertEqual(lines(),[warnings[-1]])
        entry.delete(0,"end")
        entry.insert(0,"示例")
        subset=dst.with_suffix(".filtered.txt")
        with patch.object(t.filedialog,"asksaveasfilename",return_value=str(subset)):
            buttons["另存筛选结果…"].invoke()
        self.assertEqual(subset.read_text("utf8").splitlines(),warnings[:-1])
        entry.delete(0,"end")
        for _ in range(2):buttons["下一页"].invoke()
        self.assertEqual(len(lines()),5)
        self.assertTrue(buttons["下一页"].instate(["disabled"]))
        entry.insert(0,"第 98 页")
        self.assertEqual(lines(),[warnings[97]])
        buttons["仅看可能溢出"].invoke()
        self.assertEqual(lines(),["没有匹配的提示"])
        self.assertTrue(buttons["另存筛选结果…"].instate(["disabled"]))
        entry.delete(0,"end")
        self.assertEqual(lines(),[warnings[-1]])
        dest=dst.with_suffix(".txt")
        with patch.object(t.filedialog,"asksaveasfilename",return_value=str(dest)):
            buttons["另存全部…"].invoke()
            self.assertCountEqual(dest.read_text("utf8").splitlines(),warnings)
            dest.write_bytes(b"keep")
            with patch.object(t.messagebox,"showerror") as error:
                buttons["另存全部…"].invoke()
                error.assert_called_once()
            self.assertEqual(dest.read_bytes(),b"keep")
        buttons["关闭"].invoke()
        self.assertFalse(top.winfo_exists())

    def test_offline_hint_tracks_direction_without_switching_provider(self):
        import notes_ui,doctor_ui
        root=self.src.parent
        self.enterContext(patch.object(t.local_translate,"ROOT",root/"translation"))
        (root/"runtime").mkdir()
        (root/"runtime/pdf-runtime.txt").write_bytes(b"pdf")
        (root/"换机说明.txt").write_bytes(b"guide")
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[self.src]
        t.present(ui)
        def children(parent):
            for child in parent.winfo_children():
                yield child
                yield from children(child)
        widgets=list(children(ui.root))
        def combo(value):
            return next(w for w in widgets if isinstance(w,t.ttk.Combobox) and value in w["values"])
        lang=combo("译为英文")
        auth=combo("本机离线模型")
        label=next(w for w in widgets if isinstance(w,t.ttk.Label) and "Antigravity" in w["text"])
        start=next(w for w in widgets if isinstance(w,t.ttk.Button) and "保存位置" in w["text"])
        with patch.object(t.filedialog,"asksaveasfilename") as save,patch.object(ui,"run") as run:
            start.invoke()
            self.assertIn("精简版",ui.msg.get())
            save.assert_not_called()
            run.assert_not_called()
        for name in doctor_ui.MODEL_FILES:
            path=root/"translation"/name
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(b"fixture")
        for index,expected in [(1,"中译英"),(2,"不联网"),(3,"中译英")]:
            lang.current(index)
            lang.event_generate("<<ComboboxSelected>>")
            self.assertIn(expected,label["text"])
            self.assertEqual(auth.current(),0)
        (root/"translation/model/config.json").write_bytes(b"")
        self.assertIn("英译中",t.local_translate.missing_hint("zh"))
        auth.current(3)
        auth.event_generate("<<ComboboxSelected>>")
        lang.current(0)
        lang.event_generate("<<ComboboxSelected>>")
        self.assertIn("opencode.ai",label["text"])
        self.service.assert_not_called()

    def test_console_window_cancel(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[self.src]
        t.present(ui)
        def children(parent):
            for child in parent.winfo_children():
                yield child
                yield from children(child)
        widgets=list(children(ui.root))
        auth=next(w for w in widgets if isinstance(w,t.ttk.Combobox)
                  and "OpenCode Console" in w["values"])
        model=next(w for w in widgets if type(w) is t.ttk.Entry and w.get()=="")
        start=next(w for w in widgets if isinstance(w,t.ttk.Button) and "保存位置" in w["text"])
        self.assertEqual(auth.current(),0)
        auth.current(3)
        auth.event_generate("<<ComboboxSelected>>")
        self.assertEqual(model.get(),"")
        model.insert(0,"sample-model")
        self.enterContext(patch.dict(t.os.environ,OPENCODE_API_KEY=""))
        self.enterContext(patch.object(t.filedialog,"asksaveasfilename",return_value=str(self.dest)))
        consent=self.enterContext(patch.object(t.messagebox,"askyesno",side_effect=[False,True]))
        prompt=self.enterContext(patch.object(t.simpledialog,"askstring",return_value=None))
        run=self.enterContext(patch.object(ui,"run"))
        start.invoke()
        self.assertIn("https://opencode.ai/",consent.call_args.args[1])
        prompt.assert_not_called()
        start.invoke()
        self.assertEqual(prompt.call_args.kwargs["show"],"*")
        run.assert_not_called()
        self.service.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_console_cache_and_consent(self):
        def process(agreed,raw):
            with patch.object(t.sys,"stdin",SimpleNamespace(buffer=io.BytesIO(raw))):
                return t._process(self.src,self.dest,"opencode-console","model","zh",self.event,
                                  agreed=agreed,console_key="fixture-key")
        with self.assertRaises(t.sy.Error):process(False,b"")
        self.assertFalse(self.out.getvalue())
        self.assertEqual(process(True,b"\n\n")["hits"],0)
        self.service.assert_called_once()
        self.dest.unlink()
        self.assertEqual(process(True,t._encode(RESULT)+b"\n")["hits"],1)
        self.service.assert_called_once()
        import base64,json
        request=json.loads(base64.b64decode(self.out.getvalue().splitlines()[1]))
        self.assertEqual(request["provider"],"opencode-console")
        self.assertNotIn("fixture-key",str(request))
        self.assertNotIn(str(self.src),str(request))

    def test_review_only_on_external_miss(self):
        from unittest.mock import Mock
        review=Mock(return_value=False)
        def run(raw):
            with patch.object(t.sys,"stdin",SimpleNamespace(buffer=io.BytesIO(raw))):
                return t._process(self.src,self.dest,"claude-login","sonnet","zh",self.event,agreed=True,review=review)
        with self.assertRaisesRegex(t.sy.Error,"当前批次未发送"):
            run(b"\n")
        review.assert_called_once_with(1,[dict(id="b1",text="Value 12[[FD1]]Title")])
        self.assertFalse(self.dest.exists())
        self.assertNotIn(b"PUT",self.out.getvalue())
        review.reset_mock()
        result=run(t._encode(RESULT)+b"\n")
        review.assert_not_called()
        self.service.assert_not_called()
        self.assertEqual((result["hits"],result["sent"]),(1,0))

    def test_review_cancel_second_batch(self):
        from unittest.mock import Mock
        review=Mock(side_effect=[True,False])
        def translate(src,dest,batch,*args,**kwargs):
            for _ in range(2):
                batch([dict(id="b1",text="Value 12[[FD1]]Title")])
        with patch.object(t.draft,"translate",translate), patch.object(t.sys,"stdin",SimpleNamespace(buffer=io.BytesIO(b"\n\n\n"))):
            with self.assertRaisesRegex(t.harness.Failure,"此前已发送 1 批"):
                t._process(self.src,self.dest,"claude-login","sonnet","zh",self.event,agreed=True,review=review)
        self.assertEqual([c.args[0] for c in review.call_args_list],[1,2])
        self.assertNotIn(b"PUT",self.out.getvalue())
        self.service.assert_called_once()
        self.assertFalse(self.dest.exists())

    def test_review_tk_worker(self):
        import notes_ui,tkinter as tk
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        seen=[]
        def inspect():
            def children(parent):
                for child in parent.winfo_children():
                    yield child
                    yield from children(child)
            widgets=list(children(ui.root))
            buttons=[w for w in widgets if isinstance(w,t.ttk.Button) and w["text"]=="仅发送这批"]
            if buttons:
                seen.append(next(w.get("1.0","end") for w in widgets if isinstance(w,tk.Text)))
                buttons[0].invoke()
            elif ui.busy:
                ui.root.after(20,inspect)
        review=t._reviewer(ui,"测试服务",self.event)
        answers=[]
        ui.run(lambda:review(1,RESULT["blocks"]),lambda ok:(answers.append(ok),ui.root.quit()))
        ui.root.after(20,inspect)
        timer=ui.root.after(5000,ui.root.quit)
        ui.root.mainloop()
        ui.root.after_cancel(timer)
        self.assertEqual(answers,[True])
        self.assertIn("值 12[[FD1]]说明",seen[0])
        self.assertNotIn(str(self.src),seen[0])

    def test_excel_risk_choices(self):
        import notes_ui,time
        src=self.src.with_suffix(".xlsx")
        def book(formula,locked=False,external=False):
            ns='xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
            extra='<workbookProtection lockStructure="1"/>' if locked else ''
            if external:extra+='<externalReferences><externalReference/></externalReferences>'
            with ZipFile(src,"w") as z:
                z.writestr("xl/workbook.xml",f'<workbook {ns}>{extra}</workbook>')
                z.writestr("xl/worksheets/sheet1.xml",f'<worksheet {ns}><sheetData><row><c r="C2"><f>{formula}</f></c></row></sheetData></worksheet>')
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[src]
        t.present(ui)
        widgets=[w for row in ui.main.winfo_children() for w in row.winfo_children()]
        lang=next(w for w in widgets if isinstance(w,t.ttk.Combobox) and "译为英文" in w["values"])
        start=next(w for w in widgets if isinstance(w,t.ttk.Button) and "保存位置" in w["text"])
        save=self.enterContext(patch.object(t.filedialog,"asksaveasfilename",return_value=""))
        choose=self.enterContext(patch.object(t.messagebox,"askyesnocancel"))
        locked=self.enterContext(patch.object(t.messagebox,"askyesno",return_value=False))
        self.enterContext(patch.object(t.local_translate,"model_id",return_value="fixture"))
        self.enterContext(patch.object(t.local_translate,"missing_hint",return_value=""))
        def run(direction):
            lang.current(direction)
            choose.reset_mock()
            save.reset_mock()
            start.invoke()
            deadline=time.monotonic()+5
            while ui.busy:
                ui.root.update()
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.01)
        book('COUNTIF(A:A,INDIRECT("B1"))')
        choose.return_value=None
        run(0)
        self.assertIn("C2",choose.call_args.args[1])
        self.assertNotIn("INDIRECT",choose.call_args.args[1])
        save.assert_not_called()
        choose.return_value=True
        run(1)
        self.assertEqual(lang.current(),3)
        save.assert_called_once()
        choose.return_value=False
        run(0)
        self.assertEqual(lang.current(),0)
        save.assert_called_once()
        run(2)
        choose.assert_not_called()
        book("SUM(A1:A3)")
        run(0)
        choose.assert_not_called()
        save.assert_called_once()
        book("SUM(A1:A3)",external=True)
        run(0)
        self.assertIn("外部工作簿",choose.call_args.args[1])
        book("MATCH(A1,B:B,0)",locked=True)
        run(0)
        choose.assert_not_called()
        locked.assert_called_once()
        save.assert_not_called()
        self.service.assert_not_called()

    def test_dsh_window_decline(self):
        import notes_ui
        ui=notes_ui.Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        ui.selected=[self.src]
        t.present(ui)
        def children(parent):
            for child in parent.winfo_children():
                yield child
                yield from children(child)
        widgets=list(children(ui.root))
        auth=next(w for w in widgets if isinstance(w,t.ttk.Combobox) and "DSH · DeepSeek API" in w["values"])
        auth.current(4)
        auth.event_generate("<<ComboboxSelected>>")
        model=next(w for w in widgets if type(w) is t.ttk.Entry and w.get()=="")
        model.insert(0,"fixture")
        start=next(w for w in widgets if isinstance(w,t.ttk.Button) and "保存位置" in w["text"])
        self.enterContext(patch.object(t.filedialog,"asksaveasfilename",return_value=str(self.dest)))
        consent=self.enterContext(patch.object(t.messagebox,"askyesno",return_value=False))
        prompt=self.enterContext(patch.object(t.simpledialog,"askstring"))
        start.invoke()
        self.assertIn("https://api.deepseek.com",consent.call_args.args[1])
        prompt.assert_not_called()
        self.service.assert_not_called()

    def test_invalid_cache_no_external_fallback(self):
        for reply in (b"", b"?\n", t._encode({"blocks":[{"id":"b1","text":"值[[FD1]]12说明"}]})+b"\n"):
            with self.assertRaises(t.sy.Error):
                self.invoke(reply)
        self.service.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_no_consent_or_cancelled(self):
        with self.assertRaises(t.sy.Error):
            self.invoke(agreed=False)
        self.event.set()
        with self.assertRaises(t.sy.Error):
            self.invoke()
        self.service.assert_not_called()
        self.assertEqual(self.out.getvalue(), b"")

    def test_invalid_model_output_not_cached(self):
        self.service.return_value = [{"id":"b1","text":"值 13[[FD1]]说明"}]
        with self.assertRaises(t.sy.Error):
            self.invoke(b"\n")
        self.assertEqual(len(self.out.getvalue().splitlines()), 3)
        self.assertFalse(self.dest.exists())


class OpenCodeGo(unittest.TestCase):
    def test_step_events(self):
        import json
        def event(kind,**fields):
            return dict(type=kind,sessionID="test",part=dict(type=kind.replace("_","-"),
                        sessionID="test",messageID="one",**fields))
        start=event("step_start")
        text=event("text",text=json.dumps(RESULT))
        finish=event("step_finish",reason="stop")
        check=t.harness._oc_verified
        for valid in ([text],[start,text,finish]):
            self.assertTrue(check(valid,RESULT))
            self.assertFalse(check(valid,None))
            self.assertFalse(check(valid,{"blocks":[]}))
        for bad in ([],[None],[text,text],[start,text],[text,finish],[finish,text,start],
                    [start,event("tool"),text,finish],[start,dict(text,error="failed"),finish],
                    [start,text,event("step_finish",reason="length")],
                    [dict(start,sessionID="other"),text,finish],
                    [start,text,dict(finish,part=dict(finish["part"],messageID="two"))],
                    [event("step_start",text="extra"),text,finish]):
            self.assertFalse(check(bad,RESULT))

    def test_go_route(self):
        import json
        with patch("http.client.HTTPSConnection") as connect:
            conn=connect.return_value
            response=conn.getresponse.return_value
            response.status=200
            response.read.return_value=json.dumps(dict(choices=[dict(finish_reason="stop",message=dict(
                role="assistant",content=json.dumps(RESULT)))]))
            sid="ses_"+"f"*32
            t.harness.console_request("fixture","demo",b"sample",go_session=sid)
            _,path,body,headers=conn.request.call_args.args
            self.assertEqual(path,"/inference/go/openai/v1/chat/completions")
            self.assertEqual(headers["x-opencode-session"],sid)
            self.assertEqual(json.loads(body)["messages"][1]["content"],"sample")
            response.status=429
            with self.assertRaises(t.harness.Failure):
                t.harness.console_request("fixture","demo",b"sample",go_session=sid)
            self.assertEqual(conn.request.call_count,2)
            self.assertEqual(conn.request.call_args.args[1],path)

    def test_unverified_version(self):
        with patch.object(t.harness,"_oc_exe",return_value="fixture"),patch.object(t.harness,"_run",return_value=b"unknown"),patch.object(t.harness,"console_call") as api:
            with self.assertRaisesRegex(t.harness.Failure,"版本"):
                t.harness._go_cli("demo",b"sample","fixture",10,None,"ses_"+"f"*32)
            api.assert_not_called()

    def test_mismatched_cli_request(self):
        import json,http.client
        from urllib.parse import urlsplit
        api=self.enterContext(patch.object(t.harness,"console_call"))
        self.enterContext(patch.object(t.harness,"_oc_exe",return_value="fake"))
        def run(args,payload,cwd,env,*rest):
            if "--version" in args:return b"opencode v2.0.26"
            cfg=json.loads((cwd.parent/"CONFIG/opencode/opencode.json").read_text(encoding="utf8"))
            opts=cfg["provider"]["flowdeck"]["options"]
            url=urlsplit(opts["baseURL"])
            conn=http.client.HTTPConnection(url.hostname,url.port,timeout=3)
            try:
                conn.request("POST","/v1/chat/completions",json.dumps(req),{"Authorization":"Bearer "+opts["apiKey"]})
                self.assertEqual(conn.getresponse().status,400)
            finally:
                conn.close()
            return b""
        self.enterContext(patch.object(t.harness,"_run",side_effect=run))
        for text,tools in [("altered",[]),("approved",[{"type":"function"}])]:
            req=dict(messages=[dict(role="system",content="extra"),dict(role="user",content=text)],
                     model="translation",tools=tools)
            with self.assertRaisesRegex(t.harness.Failure,"不符"):
                t.harness._go_cli("demo",b"approved","fixture",10,None,"ses_"+"f"*32)
        api.assert_not_called()

    @unittest.skipUnless(t.os.getenv("FLOWDECK_TEST_OC")=="1","requires OpenCode v2")
    def test_private_cli(self):
        import json
        from docx import Document
        real=t.harness._run
        dirs=[]
        def run(args,payload,cwd,env,*rest):
            self.assertNotIn("fixture-key",str((args,env)))
            (cwd/"AGENTS.md").write_text("PROJECT_SENTINEL")
            dirs.append(cwd.parent)
            return real(args,payload,cwd,env,*rest)
        self.enterContext(patch.object(t.harness,"_run",side_effect=run))
        cache=self.enterContext(patch.object(t,"_exchange",return_value=None))
        def mock(model,payload,key,timeout,cancel,go_session):
            self.assertEqual(json.loads(payload),dict(target="zh",blocks=[dict(id="b1",text="Value 12")]))
            self.assertEqual(key,"fixture-key")
            self.assertRegex(go_session,r"^ses_[a-f0-9]{32}$")
            return {"blocks":[dict(id="b1",text="值 12")]}
        api=self.enterContext(patch.object(t.harness,"console_call",side_effect=mock))
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"private.docx"
            dst=Path(tmp)/"output.docx"
            doc=Document()
            doc.add_paragraph("Value 12")
            doc.save(src)
            ans=t._process(src,dst,"opencode-go-cli","demo","zh",threading.Event(),agreed=True,console_key="fixture-key")
            self.assertEqual(ans["sent"],1)
            self.assertEqual(Document(dst).paragraphs[0].text,"值 12")
        api.assert_called_once()
        self.assertFalse(any(path.exists() for path in dirs))
        self.assertNotIn("fixture-key",str(cache.call_args_list))
        self.assertNotIn("ses_",str(cache.call_args_list))


class RunningCancellation(unittest.TestCase):
    @unittest.skipUnless(t.os.getenv("FLOWDECK_TEST_CODEX")=="1","requires Codex CLI")
    def test_running_codex(self):
        self.exercise("codex-api")

    @unittest.skipUnless(t.os.getenv("FLOWDECK_TEST_OC")=="1","requires OpenCode v2")
    def test_running_opencode(self):
        self.exercise("opencode-go-cli")

    @unittest.skipUnless(t.os.getenv("FLOWDECK_TEST_DSH")=="1","requires DSH desktop")
    def test_running_dsh(self):
        self.exercise("dsh-api")

    def exercise(self,provider):
        from docx import Document
        from http.server import BaseHTTPRequestHandler,HTTPServer
        import time
        stop=threading.Event()
        received=[]
        procs=[]
        paths=[]
        real=t.harness.subprocess.Popen
        def launch(*args,**kw):
            proc=real(*args,**kw)
            procs.append(proc)
            paths.append(Path(kw["cwd"]))
            return proc
        def cancel(payload):
            received.append((payload,time.monotonic(),procs[-1].poll()))
            stop.set()
        def reply(model,payload,key,timeout,cancel_event,**kw):
            cancel(payload)
            raise t.harness.Failure("已取消")
        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                cancel(self.rfile.read(int(self.headers["Content-Length"])))
                self.connection.settimeout(5)
                try:self.connection.recv(1)
                except OSError:pass
        server=HTTPServer(("127.0.0.1",0),Endpoint)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,args=(.05,),daemon=True).start()
        self.addCleanup(server.shutdown)
        self.enterContext(patch.object(t.harness,"DSH_ENDPOINT",f"http://127.0.0.1:{server.server_port}"))
        self.enterContext(patch.object(t.harness,"console_call",side_effect=reply))
        cache=self.enterContext(patch.object(t,"_exchange",return_value=None))
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/"fixture.docx"
            dest=Path(folder)/"result.docx"
            doc=Document()
            doc.add_paragraph("Cancel sample 12")
            doc.save(source)
            raw=source.read_bytes()
            with patch.object(t.harness.subprocess,"Popen",side_effect=launch):
                with self.assertRaisesRegex(t.sy.Error,"取消"):
                    t._process(source,dest,provider,"demo","zh",stop,agreed=True,console_key="fixture-key")
            self.assertEqual(len(received),1)
            payload,started,status=received[0]
            self.assertIn(b"Cancel sample 12",payload)
            self.assertIsNone(status)
            self.assertLess(time.monotonic()-started,8)
            self.assertTrue(all(p.poll() is not None for p in procs))
            self.assertFalse(any(p.exists() for p in paths))
            self.assertEqual([call.args[0] for call in cache.call_args_list],[b"GET"])
            self.assertEqual(source.read_bytes(),raw)
            self.assertEqual(list(Path(folder).iterdir()),[source])


class Dsh(unittest.TestCase):
    def test_changed_profile(self):
        with patch.object(t.harness,"_dsh_command",return_value=["fake"]),patch.object(t.harness,"_run",return_value=b"changed") as run:
            with self.assertRaisesRegex(t.harness.Failure,"未验证"):
                t.harness.translate(RESULT["blocks"],"en","demo",provider="dsh-api",console_key="fake-key")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[1],b"")
            self.assertNotIn("fake-key",str(run.call_args))

    @unittest.skipUnless(t.os.getenv("FLOWDECK_TEST_DSH")=="1","requires DSH desktop")
    def test_loopback(self):
        from http.server import BaseHTTPRequestHandler,HTTPServer
        import json
        from docx import Document
        requests=[]
        class Mock(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path,req))
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                reply=json.dumps({"blocks":[{"id":"b1","text":"值 12"}]})
                for delta,reason in [({"role":"assistant","content":reply},None),({},"stop")]:
                    event=dict(id="mock",model="demo",object="chat.completion.chunk",
                               choices=[dict(index=0,delta=delta,finish_reason=reason)])
                    self.wfile.write(b"data: "+json.dumps(event).encode()+b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
        server=HTTPServer(("127.0.0.1",0),Mock)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)
        self.enterContext(patch.object(t.harness,"DSH_ENDPOINT",f"http://127.0.0.1:{server.server_port}"))
        paths=[]
        real=t.harness._run
        def run(args,payload,tmp,env,*rest):
            paths.append(Path(tmp))
            (Path(tmp)/"AGENTS.md").write_text("PRIVATE_SENTINEL")
            self.assertNotIn("DEEPSEEK_API_KEY",env)
            self.assertNotIn("fixture-key",str(args))
            return real(args,payload,tmp,env,*rest)
        self.enterContext(patch.object(t.harness,"_run",side_effect=run))
        cache=self.enterContext(patch.object(t,"_exchange",return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"private-fixture.docx"
            dst=Path(tmp)/"dest.docx"
            doc=Document()
            doc.add_paragraph("Value 12")
            doc.save(src)
            result=t._process(src,dst,"dsh-api","demo","zh",threading.Event(),agreed=True,console_key="fixture-key")
            self.assertEqual(result["sent"],1)
            self.assertEqual(Document(dst).paragraphs[0].text,"值 12")
        self.assertEqual(len(requests),1)
        path,req=requests[0]
        self.assertEqual(path,"/chat/completions")
        self.assertFalse(req.get("tools"))
        self.assertEqual(req["model"],"demo")
        raw=json.dumps(req)
        self.assertIn("Value 12",raw)
        self.assertIn("read-only",raw)
        for value in ("PRIVATE_SENTINEL","private-fixture","fixture-key",paths[0].name):
            self.assertNotIn(value,raw)
        self.assertNotIn("fixture-key",str(cache.call_args_list))
        self.assertFalse(any(path.exists() for path in paths))


if __name__ == "__main__":
    unittest.main()
