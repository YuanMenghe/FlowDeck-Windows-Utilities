import unittest, threading, tempfile
from unittest.mock import patch
from pathlib import Path
import local_translate as local
import translate_ui as ui
import harness

class Offline(unittest.TestCase):
    def test_literal_dose_denominators(self):
        from doc_translate import check_measures,standard_units,Error
        for source,wrong in [
                ("5 U/L","5 U"),("5 mmol/l","5 mmol"),("5 μg/μl","5 μg/ml"),
                ("5 mg kg⁻¹ day⁻¹","5 mg kg⁻¹"),("5 mg per kg","5 mg per day"),
                ("5 mg\u202fkg⁻¹","5 mg"),("5 mg\u2009kg^-1","5 mg"),
                ("5 mg per kg per day","5 mg per kg per week")]:
            with self.subTest(source=source):
                self.assertIn((True,source),list(local.tokenize("Dose "+source+" daily")))
                check_measures("Dose "+source,"剂量 "+source)
                with self.assertRaises(Error):check_measures(source,wrong)
        for word in ("由5升至10","第5克隆","5升高","5 units","5 last visits"):
            self.assertEqual(standard_units(word),word)
        self.assertEqual(standard_units("5克/升，2升。"),"5 g/L，2 L。")
        check_measures("5克/升，2升。","5 g/L, 2 L.")
        check_measures("5 last visits","末次 5 次随访")

    def test_chinese_unit_guard(self):
        from doc_translate import check_measures,standard_units,Error
        for source,expected in [("12.5 毫克/升","12.5 mg/L"),("4毫米","4 mm"),
                                ("5毫克／千克/天","5 mg/kg/day"),("10毫米汞柱","10 mmHg"),
                                ("37 摄氏度","37 °C"),("面积 10平方厘米","面积 10 cm²")]:
            self.assertEqual(standard_units(source),expected)
            check_measures(source,expected)
            with self.assertRaises(Error):check_measures(source,expected.split()[0])
        self.assertEqual(standard_units("{4毫米} 和 [[5毫升]]"),"{4毫米} 和 [[5毫升]]")
        with self.assertRaises(Error):check_measures("长度4毫米","Length 4 cm")
        with self.assertRaises(Error):check_measures("浓度12.5毫克/升","Concentration 12.5 mg")

    def test_measurement_statement(self):
        self.assertEqual(local.measurement_statement("The concentration is 12.5 mg/L."),"浓度为 12.5 mg/L。")
        self.assertEqual(local.measurement_statement("The weight is 12.5 mg and the volume is 5 mL."),
                         "重量为 12.5 mg，体积为 5 mL。")
        for other in ("Volume is 5 GB.","Volume is 3%","The concentration is high.",
                      "The width is 5 mm or more.","The length is 12 mm and the width is unknown."):
            self.assertIsNone(local.measurement_statement(other))

    @unittest.skipUnless(local.available("en"),"offline model")
    def test_real_chinese_measurements(self):
        from doc_translate import check_measures
        for src,expected in [("重量为 12.5 毫克，体积为 5 毫升。",["12.5 mg","5 mL"]),
                             ("长度为 12 厘米，宽度为 4 毫米。",["12 cm","4 mm"]),
                             ("浓度为 12.5 毫克/升。",["12.5 mg/L"])]:
            out=local.translate([dict(id="b",text=src)],"en",threading.Event())[0]["text"]
            check_measures(src,out)
            for part in expected:self.assertIn(part,out)

    @unittest.skipUnless(local.available("zh") and local.available("en"),"both local models")
    def test_real_numeric_ranges(self):
        from doc_translate import check_measures
        for target, source in (
            ("zh","The dose ranges from 5 to 10 mg."),
            ("en","剂量为 5至10 mg。"),
        ):
            with self.subTest(target=target):
                out=local.translate([dict(id="range",text=source)],target,threading.Event())[0]["text"]
                check_measures(source,out)
                self.assertIn("10 mg",out)

    def test_calendar_and_clock_guard(self):
        cases=[
          ("请在2026年3月5日前确认。","Please confirm by 5 March 2026.","en","Please confirm by 2026-3-5."),
          ("会议将于上午 09:05 开始。","The meeting will begin at 9.05 a.m.","en","The meeting will begin at 09:05 AM."),
          ("The meeting starts at 9:30 AM.","会议于上午9时30分开始。","zh","会议于上午9:30开始。"),
          ("请于2026年12月15日上午9:30前到达。","Please arrive by 9.30 a.m. on 15 December 2026.","en",
           "Please arrive on 2026-12-15 by 9:30 AM."),
          ("The meeting begins at 3:30 PM on December 15, 2026.","会议于2026年12月15日下午3点30分开始。","zh",
           "会议于下午3:30（十二月15日，2026年）开始。"),
          ("上午9:30至下午2:30","From 9.30 a.m. to 2.30 p.m.","en","From 9:30 AM to 2:30 PM."),
        ]
        for src,proposal,target,expected in cases:
            with self.subTest(src=src):
                out=local.restore_temporal(src,proposal,target)
                self.assertEqual(out,expected)
                self.assertEqual(local.restore_literals(src,out),expected)
                ui._validated([dict(id="b1",text=src)],dict(blocks=[dict(id="b1",text=out)]))
        for src,proposal in [
            ("上午9:30","9.30 p.m."),("下午3:30","3.35 PM"),
            ("上午9:30","9.30"),("上午9:30","9.30 AM and 9.30 AM"),
            ("2024年2月29日","28 February 2024"),("2024年2月29日","29 February 2025"),
            ("2026年3月5日确认，上午9:30登记","Register at 9.30 a.m. on 5 March 2026"),
            ("上午9:30至下午2:30","From 2.30 p.m. to 9.30 a.m."),
        ]:
            with self.subTest(src=src,proposal=proposal),self.assertRaises(harness.Failure):
                local.restore_temporal(src,proposal,"en")
        for text in ("12.5 mg","1:30 ratio","2026年2月29日","09:30:15 AM","1.23 mmol/L"):
            self.assertEqual(local._temporal(text),[])

    @unittest.skipUnless(local.available("zh") and local.available("en"),"both local models")
    def test_meeting_documents(self):
        from docx import Document
        with tempfile.TemporaryDirectory() as tmp,patch.object(ui,"_exchange",return_value=None):
            for lang,lines,expected in [
                ("en",["会议将于上午 9:30 开始。","请于2026年12月15日上午9:30前到达。","备注"],
                       ["9:30 AM","2026-12-15 by 9:30 AM","Notes"]),
                ("zh",["The meeting starts at 9:30 AM.","Please confirm by December 15, 2026.","Notes"],
                       ["上午9:30","十二月15日（2026年）","备注"])]:
                src=Path(tmp)/(lang+".docx")
                dst=Path(tmp)/(lang+"-out.docx")
                doc=Document()
                for line in lines:doc.add_paragraph(line)
                doc.save(src)
                original=src.read_bytes()
                ui._process(src,dst,"local",local.model_id(lang),lang,threading.Event())
                self.assertEqual(src.read_bytes(),original)
                out=[p.text for p in Document(dst).paragraphs]
                self.assertEqual(len(out),len(lines))
                for s,t,phrase in zip(lines,out,expected):
                    self.assertIn(phrase,t)
                    self.assertEqual(harness.NUM.findall(s),harness.NUM.findall(t))
                    self.assertNotIn("Let's go",t)
                    self.assertNotIn("法语",t)

    def test_isolated_terms_and_subtitle_noise(self):
        from types import SimpleNamespace
        engine=SimpleNamespace(translate_batch=lambda *a,**kw:[
            SimpleNamespace(hypotheses=[[r"{\fn黑体}今天"]])])
        sp=SimpleNamespace(encode=lambda text,**kw:[text])
        with patch.object(local,"load",return_value=(sp,engine)),patch.object(local,"model_id",return_value="fixture"):
            def run(text,target):
                return local.translate([dict(id="b1",text=text)],target,threading.Event())[0]["text"]
            self.assertEqual(run("Hello[[FD1]] today","zh"),"你好[[FD1]] 今天")
            self.assertEqual(run("今天\n下周","en"),"Today\nNext week")
            with self.assertRaisesRegex(harness.Failure,"字幕"):
                run("Results today","zh")

    @unittest.skipUnless(local.available("zh"),"optional offline model")
    def test_context_and_units(self):
        items=[dict(id="a",text="The total cost is 12.5% lower. ⚑"),dict(id="b",text="Read 12.5 mg")]
        a,b=local.translate(items,"zh",threading.Event())
        self.assertIn("降低",a["text"])
        self.assertIn("12.5%",a["text"])
        self.assertTrue(a["text"].endswith("⚑"))
        self.assertIn("12.5 mg",b["text"])

    @unittest.skipUnless(local.available("zh"),"offline model")
    def test_keep_software_name(self):
        import docx
        with tempfile.TemporaryDirectory() as tmp,patch.object(ui,"_exchange",return_value=None):
            source=Path(tmp)/"input.docx"
            out=Path(tmp)/"output.docx"
            doc=docx.Document()
            doc.add_paragraph("Use FlowDeck to search in Everything.")
            doc.save(source)
            before=source.read_bytes()
            result=ui._process(source,out,"local",local.model_id("zh"),"zh",threading.Event(),
                               terms=("FlowDeck","Everything","Unused"))
            self.assertEqual(result["matched_terms"],2)
            self.assertIn("2/3",str(result["warnings"]))
            value=docx.Document(out).paragraphs[0].text
            self.assertIn("FlowDeck",value)
            self.assertIn("Everything",value)
            self.assertIn("搜索",value)
            self.assertNotIn("( U)",value)
            self.assertNotIn("FD101",value)
            self.assertRegex(value,r"[\u3400-\u9fff]")
            self.assertNotIn("FD_KEEP",value)
            self.assertEqual(source.read_bytes(),before)

    @unittest.skipUnless(local.available("zh"),"offline model")
    def test_office_styled_name(self):
        import docx,pptx
        from docx.shared import RGBColor as WordColor
        from pptx.dml.color import RGBColor as SlideColor
        with tempfile.TemporaryDirectory() as tmp,patch.object(ui,"_exchange",return_value=None):
            for ext in ("docx","pptx"):
                src=Path(tmp)/("source."+ext)
                dst=Path(tmp)/("copy."+ext)
                word=ext=="docx"
                if word:
                    doc=docx.Document()
                    p=doc.add_paragraph()
                else:
                    doc=pptx.Presentation()
                    p=doc.slides.add_slide(doc.slide_layouts[0]).shapes.title.text_frame.paragraphs[0]
                left,center,right=p.add_run(),p.add_run(),p.add_run()
                left.text="Open Eve"
                center.text="ry"
                right.text="thing."
                center.font.bold=True
                center.font.color.rgb=(WordColor if word else SlideColor)(12,65,200)
                if not word:center.hyperlink.address="https://example.invalid/keep"
                doc.save(src)
                original=src.read_bytes()
                result=ui._process(src,dst,"local",local.model_id("zh"),"zh",threading.Event(),terms=("Everything",))
                self.assertEqual(result["matched_terms"],1)
                if word:p=docx.Document(dst).paragraphs[0]
                else:p=pptx.Presentation(dst).slides[0].shapes.title.text_frame.paragraphs[0]
                self.assertIn("打开",p.text)
                self.assertIn("Everything",p.text)
                self.assertEqual(p.runs[1].text,"ry")
                self.assertTrue(p.runs[1].font.bold)
                self.assertEqual(str(p.runs[1].font.color.rgb),"0C41C8")
                if not word:self.assertEqual(p.runs[1].hyperlink.address,"https://example.invalid/keep")
                self.assertEqual(src.read_bytes(),original)

    def test_marks(self):
        parts=list(local.tokenize("X[[FD1]]12.5% / -7.3\t{value}"))
        self.assertEqual([x for fixed,x in parts if fixed],["[[FD1]]","12.5%","-7.3","\t","{value}"])

    def test_recover_changed_number_and_sign(self):
        from types import SimpleNamespace
        class Engine:
            def translate_batch(self,batch,**kwargs):
                text=batch[0][0].replace("Dose","剂量").replace("12.5","15.2").replace("≤","≥").replace("cm²","cm³")
                return [SimpleNamespace(hypotheses=[[text]])]
        sp=SimpleNamespace(encode=lambda text,**kw:[text])
        with patch.object(local,"load",return_value=(sp,Engine())),patch.object(local,"model_id",return_value="fixture"):
            for expr in ["12.5 mg/kg","≤ 12.5 mg/kg","(cm²)"]:
                batch=[dict(id="b1",text="Dose "+expr)]
                self.assertEqual(local.translate(batch,"zh",threading.Event())[0]["text"],"剂量 "+expr)

    def test_percentage_pairs_and_slots(self):
        text="从10%下降到5%，保留 %COUNT% 和 %变量% 以及 %2$d"
        self.assertEqual(harness.SLOT.findall(text),["%COUNT%","%变量%","%2$d"])
        self.assertEqual(harness.SLOT.findall("2%COUNT%"),["%COUNT%"])
        self.assertEqual([s for fixed,s in local.tokenize(text) if fixed],
                         ["10%","5%","%COUNT%","%变量%","%2$d"])
        src=[dict(id="b",text="From 10% to 5% %COUNT%")]
        harness.validate(src,{"blocks":[dict(id="b",text="从10%下降到5% %COUNT%")]})
        with self.assertRaises(harness.Failure):
            harness.validate(src,{"blocks":[dict(id="b",text="从10%下降到5% %OTHER%")]})

    def test_only_standalone_statistical_labels(self):
        for src,target,expected in [
            ("比值 1:5","en","Ratio 1:5"),
            ("样本量125","en","Sample size 125"),
            ("  Standard deviation: 0.65 mg/L","zh","  标准差: 0.65 mg/L"),
            ("Median ≤ −3.5","zh","中位数 ≤ −3.5"),
            ("比值 1:5 仅供参考","en",None),
            ("Rate .5%","zh",None),
            ("Mean change 2","zh",None)]:
            self.assertEqual(local.quantity_label(src,target),expected)

    def test_measure_typography_only(self):
        src="长度为 3.5 cm，面积为 12.5 cm²，温度为 −5 °C。"
        dst="Length 3.5 cm, area 12.5 cm2, temperature -5 °C."
        self.assertEqual(local.restore_literals(src,dst),
                         "Length 3.5 cm, area 12.5 cm², temperature −5 °C.")
        for wrong in ("12.5 cm3","12.5 mm2","12.6 cm2","12.5 cm","12.5 cm2 4"):
            self.assertIsNone(local.restore_literals(src,dst.replace("12.5 cm2",wrong)))
        self.assertIsNone(local.restore_literals(src,dst.replace("-5","+5")))
        self.assertIsNone(local.restore_literals("Version 2","Version 3"))
        self.assertEqual(local.restore_literals("12m²","12m2"),"12m²")
        self.assertIsNone(local.restore_literals("{cm²}","{cm2}"))
        self.assertEqual(local.restore_literals("10%到5%","10 per cent to 5 percent"),"10% to 5%")
        self.assertIsNone(local.restore_literals("10%到5%","10 per cent to 6 percent"))

    @unittest.skipUnless(local.available("zh") and local.available("en"),"offline model pair")
    def test_model_percentages_and_area(self):
        for target,src,expected in [
            ("zh","The value decreased from 10% to 5%.",["10%","5%","下降"]),
            ("en","比例从10%下降到5%。",["10%","5%"]),
            ("en","长度为 3.5 cm，面积为 12.5 cm²。",["3.5 cm","12.5 cm²","area"]),
            ("en","温度为 −5 °C。",["−5 °C"])]:
            out=local.translate([dict(id="b",text=src)],target,threading.Event())[0]["text"]
            for s in expected:self.assertIn(s,out)
            self.assertNotRegex(out,r"%[A-Za-z]")
            if target=="en":self.assertNotRegex(out,r"[\u3400-\u9fff]")

    def test_no_implicit_network(self):
        stop=threading.Event()
        stop.set()
        with self.assertRaises(harness.Failure):
            local.translate([dict(id="b1",text="sample")],"zh",stop)
        with tempfile.TemporaryDirectory() as tmp,patch.object(local,"ROOT",Path(tmp)):
            with self.assertRaises(harness.Failure):
                local.model_id("zh")

    @unittest.skipUnless(local.available("zh") and local.available("en"),"optional local models")
    def test_local_file_roundtrip(self):
        import docx, pptx, openpyxl
        with tempfile.TemporaryDirectory() as tmp,patch.object(harness,"translate",side_effect=AssertionError),patch.object(ui,"_exchange",return_value=None):
            root=Path(tmp)
            def run(suffix,target="zh"):
                src=root/("source."+suffix)
                dest=root/("translated."+suffix)
                original=src.read_bytes()
                result=ui._process(src,dest,"local",local.model_id(target),target,threading.Event(),bilingual=suffix in ("md","html"))
                self.assertGreater(result["blocks"],0)
                self.assertEqual(src.read_bytes(),original)
                return dest
            text="Please open the file."
            doc=docx.Document()
            doc.add_paragraph(text)
            doc.add_table(1,1).cell(0,0).text="12.5%"
            doc.save(root/"source.docx")
            out=docx.Document(run("docx"))
            self.assertIn("文件",out.paragraphs[0].text)
            self.assertEqual(out.tables[0].cell(0,0).text,"12.5%")
            deck=pptx.Presentation()
            deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text=text
            deck.save(root/"source.pptx")
            self.assertIn("文件",pptx.Presentation(run("pptx")).slides[0].shapes.title.text)
            book=openpyxl.Workbook()
            book.active["A1"]=text
            book.active["A2"]="=1+2"
            book.save(root/"source.xlsx")
            from io import BytesIO
            translated=openpyxl.load_workbook(BytesIO(run("xlsx").read_bytes()))
            self.assertIn("文件",translated.active["A1"].value)
            self.assertEqual(translated.active["A2"].value,"=1+2")
            translated.close()
            for suffix,value in (("md","# 请选择一个文件夹。"),("html","<p>请选择一个文件夹。</p>")):
                (root/("source."+suffix)).write_text(value,encoding="utf8")
                result=run(suffix,"en").read_text(encoding="utf8")
                self.assertIn("文件夹",result)
                self.assertIn("folder",result.lower())
