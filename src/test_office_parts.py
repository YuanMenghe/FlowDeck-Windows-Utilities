"""Local synthetic translation and read-back. No model access."""
from io import BytesIO
import base64
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from pptx import Presentation
from pptx.util import Inches,Pt
from pptx.dml.color import RGBColor
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image
from openpyxl.styles import Font
import xlsxwriter

from doc_translate import Error, translate_file

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
LINK = 'https://example.org/test'
LONG = '一段显著超出原有区域宽度的示例译文'


class TestOffice(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.seen = []

    def translate(self,blocks):
        self.seen.extend(blocks)
        return [dict(id=b['id'],text=b['text'].replace('Label',LONG).replace('Value','数值'))
                for b in blocks]

    def process(self, source, allowed):
        dest = self.root/('translated'+source.suffix)
        before = source.read_bytes()
        result = translate_file(source,dest,self.translate)
        self.assertEqual(source.read_bytes(),before)
        self.assertTrue(result['warnings'])
        for private in ['HIDDEN','SECRET',LINK,'SUM(']:
            self.assertNotIn(private,str(self.seen))
        with ZipFile(source) as src, ZipFile(dest) as out:
            self.assertEqual(src.namelist(),out.namelist())
            self.assertEqual({n for n in src.namelist() if src.read(n)!=out.read(n)},allowed)
        return dest

    def test_pptx(self):
        s = self.root/'example.pptx'
        doc = Presentation()
        slide = doc.slides.add_slide(doc.slide_layouts[6])
        shape = slide.shapes.add_textbox(0,0,Inches(.5), Inches(.2))
        r = shape.text_frame.paragraphs[0].add_run()
        r.text='Label 12.5%'
        r.font.bold=True
        r.hyperlink.address=LINK
        slide.shapes.add_picture(BytesIO(PNG),0,0)
        t = slide.shapes.add_table(1,1,0,0, Inches(2), Inches(.2)).table
        t.cell(0,0).text='Value {{test}}'
        slide.notes_slide.notes_text_frame.text='SECRET'
        other=doc.slides.add_slide(doc.slide_layouts[6])
        other._element.set('show','0')
        other.shapes.add_textbox(0,0,Inches(1), Inches(1)).text='HIDDEN'
        doc.save(s)
        out=Presentation(self.process(s,{'ppt/slides/slide1.xml'}))
        shapes=out.slides[0].shapes
        r=shapes[0].text_frame.paragraphs[0].runs[0]
        self.assertEqual(r.text,LONG+' 12.5%')
        self.assertTrue(r.font.bold)
        self.assertEqual(r.hyperlink.address,LINK)
        self.assertEqual(shapes[1].image.blob, PNG)
        self.assertEqual(shapes[2].table.cell(0,0).text,'数值 {{test}}')
        with self.assertRaises(Error):
            translate_file(s,self.root/'bad.pptx',lambda blocks:[dict(b,text='bad') for b in blocks])

    def test_merged_slide_cells(self):
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        t=slide.shapes.add_table(5,4,0,0,Pt(400),Pt(200)).table
        for col,width in zip(t.columns,[60,80,100,160]):col.width=Pt(width)
        for row,height in zip(t.rows,[36,32,36,40,44]):row.height=Pt(height)
        for r,c,y,x in [(0,0,0,3),(1,1,2,2),(3,0,4,0)]:
            t.cell(r,c).merge(t.cell(y,x))
            cell=t.cell(r,c)
            cell.text_frame.word_wrap=False
            run=cell.text_frame.paragraphs[0].add_run()
            run.font.size=Pt(18)
            run.font.bold=True
            run.text="Label"
            run.hyperlink.address=LINK
        t.cell(2,2).text="SECRET"
        src=self.root/"merge.pptx"
        deck.save(src)
        before=src.read_bytes()
        for parallel in (False,True):
            self.seen.clear()
            dst=self.root/f"out-{parallel}.pptx"
            warnings=translate_file(src,dst,self.translate,bilingual=parallel)["warnings"]
            self.assertNotIn("SECRET",str(self.seen))
            self.assertNotIn(LINK,str(self.seen))
            self.assertTrue(any("隐藏文字" in msg for msg in warnings))
            self.assertTrue(any("第 1 页第 1 个表格第 2 行第 2 列已缩小字号" in msg for msg in warnings))
            self.assertTrue(any("第 4 行第 1 列" in msg and "仍可能溢出" in msg for msg in warnings))
            out=Presentation(dst).slides[0].shapes[0].table
            self.assertEqual(out.cell(2,2).text,"SECRET")
            self.assertEqual([col.width for col in out.columns],[col.width for col in t.columns])
            self.assertEqual([row.height for row in out.rows],[row.height for row in t.rows])
            self.assertEqual(out.cell(1,1).span_width,2)
            self.assertEqual(out.cell(1,1).span_height,2)
            self.assertTrue(out.cell(2,2).is_spanned)
            self.assertEqual(out.cell(1,1).text,"Label\v"+LONG if parallel else LONG)
            def size(r,c):
                run=out.cell(r,c).text_frame.paragraphs[0].runs[-1]
                self.assertTrue(run.font.bold)
                self.assertEqual(run.hyperlink.address,LINK)
                return run.font.size.pt
            if not parallel:self.assertEqual(size(0,0),18)
            self.assertTrue(10<=size(1,1)<18)
            self.assertEqual(size(3,0),10)
            self.assertEqual(src.read_bytes(),before)

    def test_inconsistent_slide_grid(self):
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0,0,Pt(250),Pt(60)).text="Value"
        t=slide.shapes.add_table(2,2,0,Pt(80),Pt(300),Pt(100)).table
        t.cell(0,0).text="SECRET"
        t.cell(0,0)._tc.set("gridSpan","2")
        second=slide.shapes.add_table(1,2,0,Pt(200),Pt(300),Pt(100)).table
        second.cell(0,0).text="SECRET"
        second.cell(0,0)._tc.set("rowSpan","invalid")
        src=self.root/"broken.pptx"
        dst=self.root/"out.pptx"
        deck.save(src)
        warnings=translate_file(src,dst,self.translate)["warnings"]
        self.assertEqual(sum("合并关系无法确认" in msg for msg in warnings),2)
        self.assertNotIn("SECRET",str(self.seen))
        out=Presentation(dst).slides[0]
        self.assertEqual(out.shapes[0].text,"数值")
        self.assertEqual(out.shapes[1].table.cell(0,0).text,"SECRET")

    def test_short_bilingual_labels(self):
        src=self.root/"labels.pptx"
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        for i,(width,height) in enumerate([(420,25),(44,25),(420,60),(420,25),(420,25),(420,25),(420,25)]):
            box=slide.shapes.add_textbox(Pt(0),Pt(65*i),Pt(width),Pt(height))
            box.text_frame.word_wrap=True
            p=box.text_frame.paragraphs[0]
            run=p.add_run()
            run.text="Value" if i!=6 else "Same"
            run.hyperlink.address=LINK
            run.font.bold=True
            run.font.size=Pt(12)
            run.font.color.rgb=RGBColor(20,80,130)
            if i==3:
                p.add_line_break()
                p.add_run().text="Value"
            if i==4:p.level=1
            if i==5:box.text_frame.add_paragraph().text="Value"
        deck.save(src)
        original=src.read_bytes()
        dest=self.root/"both.pptx"
        warnings=translate_file(src,dest,self.translate,bilingual=True)["warnings"]
        self.assertEqual(sum("同行对照" in s for s in warnings),1)
        self.assertTrue(any("第 2 个文本区域" in s and "仍可能溢出" in s for s in warnings))
        shapes=Presentation(dest).slides[0].shapes
        self.assertEqual(shapes[0].text,"Value  ·  数值")
        self.assertEqual(shapes[0].width,Pt(420))
        self.assertEqual(shapes[0].height,Pt(25))
        a,sep,b=shapes[0].text_frame.paragraphs[0].runs
        self.assertEqual([r.hyperlink.address for r in (a,sep,b)],[LINK,None,LINK])
        for run in (a,sep,b):
            self.assertEqual(run.font.size.pt,12)
            self.assertTrue(run.font.bold)
            self.assertEqual(run.font.color.rgb,RGBColor(20,80,130))
        for i in (1,2,4):self.assertEqual(shapes[i].text,"Value\v数值")
        self.assertEqual(shapes[3].text,"Value\vValue\v数值\v数值")
        self.assertEqual(shapes[5].text,"Value\v数值\nValue\v数值")
        self.assertEqual(shapes[6].text,"Same")
        single=self.root/"translated.pptx"
        translate_file(src,single,self.translate)
        self.assertEqual(Presentation(single).slides[0].shapes[0].text,"数值")
        self.assertEqual(src.read_bytes(),original)

    def test_short_bilingual_box_with_two_plain_paragraphs(self):
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        box=slide.shapes.add_textbox(Pt(10),Pt(10),Pt(420),Pt(40))
        box.text_frame.word_wrap=True
        for p in (box.text_frame.paragraphs[0],box.text_frame.add_paragraph()):
            run=p.add_run()
            run.text="Value"
            run.font.size=Pt(12)
            run.font.bold=True
            run.hyperlink.address=LINK
        source=self.root/"compact-paragraphs.pptx"
        dest=self.root/"compact-paragraphs-translated.pptx"
        deck.save(source)
        before=source.read_bytes()
        report=translate_file(source,dest,self.translate,bilingual=True)
        self.assertTrue(any("同行对照" in msg for msg in report["warnings"]))
        saved=Presentation(dest).slides[0].shapes[0]
        self.assertEqual(saved.text,"Value  ·  数值\nValue  ·  数值")
        self.assertEqual((saved.width,saved.height),(Pt(420),Pt(40)))
        for p in saved.text_frame.paragraphs:
            self.assertEqual([r.hyperlink.address for r in p.runs],[LINK,None,LINK])
            self.assertEqual([r.font.size.pt for r in p.runs],[12,12,12])
        self.assertEqual(source.read_bytes(),before)

    def test_parallel_slides(self):
        src=self.root/'source.pptx'
        dest=self.root/'result.pptx'
        deck=Presentation()
        slide=deck.slides.add_slide(deck.slide_layouts[6])
        box=slide.shapes.add_textbox(0,0,Inches(3),Inches(1))
        p=box.text_frame.paragraphs[0]
        p.level=1
        run=p.add_run()
        run.text='Value 12%'
        run.hyperlink.address=LINK
        run.font.bold=True
        box.text_frame.add_paragraph().text='Same'
        table=slide.shapes.add_table(1,1,0,0,Inches(1),Inches(.2)).table
        table.cell(0,0).text='Label'
        slide.notes_slide.notes_text_frame.text='SECRET'
        deck.save(src)
        result=translate_file(src,dest,self.translate,bilingual=True)
        self.assertTrue(result['warnings'])
        self.assertNotIn('SECRET',str(self.seen))
        shapes=Presentation(dest).slides[0].shapes
        first,second=shapes[0].text_frame.paragraphs
        self.assertEqual(first.text,'Value 12%\v数值 12%')
        self.assertEqual(first.level,1)
        self.assertEqual(second.text,'Same')
        for run in first.runs:
            self.assertTrue(run.font.bold)
            self.assertEqual(run.hyperlink.address,LINK)
        self.assertEqual(shapes[1].table.cell(0,0).text,'Label\v'+LONG)

    def test_slide_invisible_runs(self):
        from lxml import etree
        from office_parts import A,P
        src=self.root/'visibility.pptx'
        deck=Presentation()
        page=deck.slides.add_slide(deck.slide_layouts[6])
        frame=page.shapes.add_textbox(Inches(1),Inches(1),Inches(8),Inches(4)).text_frame
        first=frame.paragraphs[0]
        first.add_run().text="Value"
        first.add_run().text="HIDE_ONE"
        first.runs[-1].font.fill.background()
        r=first.add_run()
        r.text="HIDE_TWO"
        r.font.color.rgb=RGBColor(0,0,0)
        etree.SubElement(r._r.find('.//'+A+'srgbClr'),A+'alpha',val="0")
        second=frame.add_paragraph()
        second.font.fill.background()
        second.add_run().text="HIDE_THREE"
        visible=second.add_run()
        visible.font.color.rgb=RGBColor(0,0,0)
        visible.text="Value"
        third=frame.add_paragraph()
        third.level=1
        third.add_run().text="HIDE_FOUR"
        style=frame._txBody.find(A+'lstStyle')
        level=etree.SubElement(style,A+'lvl2pPr')
        etree.SubElement(etree.SubElement(level,A+'defRPr'),A+'noFill')
        box=page.shapes.add_textbox(Inches(1),Inches(5),Inches(3),Inches(1))
        box.text="HIDE_SHAPE"
        box._element.find('.//'+P+'cNvPr').set('hidden','1')
        other=deck.slides.add_slide(deck.slide_layouts[6])
        other._element.set('show','0')
        other.shapes.add_textbox(0,0,Inches(1),Inches(1)).text="HIDE_SLIDE"
        deck.save(src)
        before=src.read_bytes()
        for parallel in (False,True):
            self.seen.clear()
            dst=self.root/f'visible-{parallel}.pptx'
            report=translate_file(src,dst,self.translate,bilingual=parallel)
            self.assertEqual([b['text'] for b in self.seen],['Value','Value'])
            self.assertIn('透明',str(report['warnings']))
            self.assertEqual(src.read_bytes(),before)
            result=Presentation(dst)
            text=result.slides[0].shapes[0].text
            self.assertEqual(text.count("数值"),2)
            self.assertEqual(text.count("Value"),2 if parallel else 0)
            for label in ("ONE","TWO","THREE","FOUR"):
                self.assertEqual(text.count("HIDE_"+label),1)
            with ZipFile(src) as a,ZipFile(dst) as b:
                self.assertEqual(a.read('ppt/slides/slide2.xml'),b.read('ppt/slides/slide2.xml'))

    def test_parallel_workbook(self):
        for shared in (True,False):
            src=self.root/f'original{shared}.xlsx'
            dest=self.root/f'out{shared}.xlsx'
            if shared:
                book=xlsxwriter.Workbook(src)
                sheet=book.add_worksheet('双语对照')
                for pos in ('A1','B1','A10','A2'):sheet.write(pos,'Value')
                sheet.write('D1','SECRET')
                sheet.set_column('D:D',10,None,{'hidden':True})
                sheet.write_formula('C1','=A1=B1')
                book.close()
            else:
                book=Workbook()
                sheet=book.active
                sheet.title='双语对照'
                for pos in ('A1','B1','A10','A2'):sheet[pos]='Value'
                sheet['C1']='=A1=B1'
                sheet['D1']='SECRET'
                sheet.column_dimensions['D'].hidden=True
                book.save(src)
            translate_file(src,dest,self.translate,bilingual=True)
            with ZipFile(src) as before, ZipFile(dest) as after:
                for path in before.namelist():
                    if path.startswith('xl/worksheets/') or path=='xl/sharedStrings.xml':
                        self.assertEqual(before.read(path),after.read(path))
            result=load_workbook(BytesIO(dest.read_bytes()))
            self.assertEqual(result.active['C1'].value,'=A1=B1')
            compare=result['双语对照 2']
            self.assertEqual(list(compare.values)[1:],[('双语对照',a,'Value','数值') for a in ('A1','B1','A2','A10')])
            self.assertNotIn('SECRET',str(self.seen))
            self.assertEqual(compare.freeze_panes,'A2')
            self.assertTrue(compare['C2'].alignment.wrap_text)

    def test_range_results_and_merged_interiors(self):
        src=self.root/'ranges.xlsx'
        with xlsxwriter.Workbook(src) as book:
            sheet=book.add_worksheet()
            sheet.write_array_formula('A1:B2','=D1:E2')
            sheet.write('B2','ARRAY RESULT')
            sheet.merge_range('A4:B5','Label')
            sheet.write('B4','FIRST ROW HIDDEN')
            sheet.write('A5','SECOND ROW HIDDEN')
            sheet.write('B5','COVERED LABEL')
            sheet.write('C5','Value')
            sheet.write('A6','ARRAY RESULT')
            sheet.write('B6',12.5)
        before=src.read_bytes()
        for bilingual in (False,True):
            self.seen.clear()
            dest=self.root/f'range-{bilingual}.xlsx'
            report=translate_file(src,dest,self.translate,bilingual=bilingual)
            self.assertEqual([b['text'] for b in self.seen],['Label','Value'])
            self.assertIn('合并区域内部的 4 个文本格',str(report['warnings']))
            self.assertEqual(src.read_bytes(),before)
            with ZipFile(src) as original,ZipFile(dest) as output:
                sheet='xl/worksheets/sheet1.xml'
                self.assertEqual(original.read(sheet),output.read(sheet))
                if bilingual:
                    self.assertEqual(original.read('xl/sharedStrings.xml'),output.read('xl/sharedStrings.xml'))
            result=load_workbook(BytesIO(dest.read_bytes()))
            self.assertEqual(result.active['B2'].value,'ARRAY RESULT')
            self.assertEqual(result.active['B6'].value,12.5)
            if bilingual:
                self.assertEqual([row[1] for row in list(result.worksheets[-1].values)[1:]],['A4','C5'])
            else:
                self.assertEqual(result.active['A4'].value,LONG)
                self.assertEqual(result.active['C5'].value,'数值')

    def test_sparse_and_overlapping_ranges(self):
        from office_parts import _covered_cells,X
        from lxml import etree
        sheet=etree.Element(X+'worksheet')
        formula=etree.SubElement(sheet,X+'f',t='array',ref='$B$1:$C$1048576')
        etree.SubElement(sheet,X+'f',t='dataTable',ref='C2:D3')
        etree.SubElement(sheet,X+'f',t='shared',ref='XFD2:XFD4')
        etree.SubElement(sheet,X+'mergeCell',ref='E3:F6')
        covered=_covered_cells(sheet)
        for row,columns in [(1,{2,3}),(2,{2,3,4,16384}),(3,{2,3,4,6,16384}),
                            (4,{2,3,5,6,16384}),(6,{2,3,5,6}),(1048576,{2,3})]:
            for col in (1,2,3,4,5,6,7,16384):
                self.assertEqual(covered(row,col),col in columns,(row,col))
        for ref in ('','A1:','B3:A1','XFE1','A1:A1048577'):
            formula.set('ref',ref)
            with self.assertRaises(Error):_covered_cells(sheet)

    def test_formula_text_criteria(self):
        for shared in (True,False):
            self.seen.clear()
            src=self.root/f'criteria-{shared}.xlsx'
            values=['Open','OPEN','Say "hello"','Closed','Label','Value']
            formulas=['=COUNTIF(Data!A1:A6,"=open")','=IF(Data!A3="Say ""hello""",1,0)',
                      '=COUNTIF(Data!A1:A6,"<>Closed")']
            if shared:
                with xlsxwriter.Workbook(src) as book:
                    sheet=book.add_worksheet('Data')
                    sheet.write_column('A1',values)
                    sheet.write_rich_string('A2',book.add_format({'bold':True}),'OP','EN')
                    summary=book.add_worksheet('Summary')
                    summary.hide()
                    for row,formula in enumerate(formulas):
                        summary.write_formula(row,0,formula)
            else:
                book=Workbook()
                book.active.title='Data'
                for value in values:book.active.append([value])
                summary=book.create_sheet('Summary')
                summary.sheet_state='hidden'
                for formula in formulas:summary.append([formula])
                book.save(src)
            dest=self.root/f'translated-{shared}.xlsx'
            report=translate_file(src,dest,self.translate)
            self.assertEqual([b['text'] for b in self.seen],['Label','Value'])
            self.assertIn('文字条件匹配的 4 个单元格',str(report['warnings']))
            out=load_workbook(BytesIO(dest.read_bytes()))
            self.assertEqual([c.value for c in out.active['A']],values[:4]+[LONG,'数值'])
            self.assertEqual([c.value for c in out['Summary']['A']],formulas)

    def test_direct_criteria_arguments(self):
        from office_parts import _direct_criteria
        cases=[
            ("""IFERROR(MATCH('Team''s, data'!$C$2,A:A,0),0)""",[("team's, data","C2")]),
            ('COUNTIFS(Table1[[#Data],[Label]],D1,A:A,E2)',[('main','D1'),('main','E2')]),
            ('SUMIFS(C:C,B:B,$A2,D:D,Data!B$3)',[('main','A2'),('data','B3')]),
            ('_xlfn.XLOOKUP(A1,{1,2},B1:B2)',[('main','A1')]),
            ('SUMIF(A:A;B1;C:C)',[('main','B1')]),
            ('AVERAGEIF(A:A,LEFT(B1,2),C:C)',[]),
            ('COUNTIF(A:A,"COUNTIF(B:B,C1)")',[]),
            ('COUNTIF(A:A,\'[External.xlsx]Data\'!B1)',[]),
            ('(A1+B1)&C1',[])]
        for formula,expected in cases:
            self.assertEqual(list(_direct_criteria(formula,'Main')),[[x] for x in expected],formula)

    def test_direct_criteria_hidden_sheet(self):
        src=self.root/'direct.xlsx'
        dest=self.root/'direct-out.xlsx'
        book=Workbook()
        sheet=book.active
        sheet.append(['Northern branch','Label'])
        sheet.append(['South team','Value'])
        sheet['C1']="=COUNTIF(A1:A2,'Hidden, data'!$A$1)"
        sheet['C2']="=MATCH('Hidden, data'!A2,A1:A2,0)"
        other=book.create_sheet('Hidden, data')
        other['A1']='=North*'
        other['A1'].data_type='s'
        other['A2']='South team'
        other.sheet_state='hidden'
        book.save(src)
        translate_file(src,dest,self.translate)
        self.assertEqual([b['text'] for b in self.seen],['Label','Value'])
        result=load_workbook(BytesIO(dest.read_bytes()))
        self.assertEqual([c.value for c in result.active['A']],['Northern branch','South team'])
        self.assertEqual([c.value for c in result.active['B']],[LONG,'数值'])

    @unittest.skipUnless(os.environ.get("FLOWDECK_TEST_EXCEL")=="1","isolated Excel")
    def test_reapply_filters_in_excel(self):
        import win32com.client,win32process
        def translate(blocks):
            return [dict(id=b['id'],text={'Value':'数值','Label':'标签'}.get(b['text'],b['text'])) for b in blocks]
        before=set(win32process.EnumProcesses())
        app=win32com.client.DispatchEx('Excel.Application')
        pid=win32process.GetWindowThreadProcessId(app.Hwnd)[1]
        self.assertNotIn(pid,before)
        self.assertEqual(app.Workbooks.Count,0)
        try:
            app.Visible=False
            app.AutomationSecurity=3
            app.EnableEvents=False
            app.DisplayAlerts=False
            with TemporaryDirectory() as tmp:
                src=Path(tmp)/'source.xlsx'
                dst=Path(tmp)/'translated.xlsx'
                wb=app.Workbooks.Add()
                try:
                    for mode in ['sheet','table','wildcard']:
                        sheet=wb.Worksheets.Add()
                        sheet.Name=mode
                        r=sheet.Range("B1:D4")
                        r.Value=(('Group','Status','Note'),('Alpha','Value','Value'),('Beta','Label','Label'),('Gamma','Value','Label'))
                        if mode=='table':sheet.ListObjects.Add(1,r,None,1)
                        r.AutoFilter(2,'=Val*' if mode=='wildcard' else '=Value')
                        self.assertEqual([bool(sheet.Rows(i).Hidden) for i in [2,3,4]],[False,True,False])
                    wb.SaveAs(str(src),51)
                finally:wb.Close(False)
                data=src.read_bytes()
                translate_file(src,dst,translate)
                self.assertEqual(data,src.read_bytes())
                wb=app.Workbooks.Open(str(dst),UpdateLinks=0,ReadOnly=True)
                try:
                    for mode in ['sheet','table','wildcard']:
                        sheet=wb.Worksheets(mode)
                        af=sheet.ListObjects(1).AutoFilter if mode=='table' else sheet.AutoFilter
                        self.assertTrue(af.Filters(2).On)
                        af.ApplyFilter()
                        states=[bool(sheet.Rows(i).Hidden) for i in [2,3,4]]
                        self.assertEqual(states,[False,True,False],mode)
                        self.assertEqual(sheet.Range("C2").Value,"Value")
                        self.assertEqual(sheet.Range("D2").Value,"数值")
                finally:wb.Close(False)
        finally:app.Quit()

    @unittest.skipUnless(os.environ.get("FLOWDECK_TEST_EXCEL")=="1","isolated Excel")
    def test_pivot_refresh_excel(self):
        import win32com.client,win32process
        before=set(win32process.EnumProcesses())
        app=win32com.client.DispatchEx('Excel.Application')
        self.assertNotIn(win32process.GetWindowThreadProcessId(app.Hwnd)[1],before)
        self.assertEqual(app.Workbooks.Count,0)
        try:
            app.Visible=False
            app.AutomationSecurity=3
            app.EnableEvents=False
            app.DisplayAlerts=False
            for mode in ("range","table","named"):
                src=self.root/f"pivot-{mode}.xlsx"
                dest=self.root/f"result-{mode}.xlsx"
                wb=app.Workbooks.Add()
                try:
                    sheet=wb.Worksheets(1)
                    sheet.Name="Data"
                    sheet.Range("A1:B4").Value=(("Label","Amount"),("Value",10),("Other",20),("Value",5))
                    sheet.Range("D1").Value="Value"
                    summary=wb.Worksheets.Add()
                    summary.Name="Report"
                    if mode=="table":
                        sheet.ListObjects.Add(1,sheet.Range("A1:B4"),None,1).Name="SourceData"
                    elif mode=="named":
                        wb.Names.Add("SourceData","=Data!$A$1:$B$4")
                    cache=wb.PivotCaches().Create(1,"Data!R1C1:R4C2" if mode=="range" else "SourceData")
                    pt=cache.CreatePivotTable(summary.Range("A5"),"Totals")
                    pt.PivotFields("Label").Orientation=1
                    pt.AddDataField(pt.PivotFields("Amount"),"Total",-4157)
                    pt.PivotFields("Label").PivotItems("Other").Visible=False
                    expected=pt.TableRange1.Value
                    self.assertEqual(expected[-1][-1],15)
                    wb.SaveAs(str(src),51)
                finally:wb.Close(False)
                data=src.read_bytes()
                report=translate_file(src,dest,self.translate)
                self.assertEqual(data,src.read_bytes())
                self.assertIn("透视表",str(report["warnings"]))
                wb=app.Workbooks.Open(str(dest),UpdateLinks=0,ReadOnly=True)
                try:
                    sheet=wb.Worksheets("Data")
                    pt=wb.Worksheets("Report").PivotTables("Totals")
                    self.assertEqual(sheet.Range("A1").Value,"Label")
                    self.assertEqual(sheet.Range("D1").Value,"数值")
                    self.assertEqual(pt.TableRange1.Value,expected,mode)
                    self.assertTrue(pt.RefreshTable())
                    self.assertEqual(pt.TableRange1.Value,expected,mode)
                    self.assertFalse(pt.PivotFields("Label").PivotItems("Other").Visible)
                finally:wb.Close(False)
        finally:app.Quit()

    def test_pivot_scope_without_excel(self):
        from office_parts import _pivot_ranges,X
        for dynamic in (False,True):
            src=self.root/f"pivot-{dynamic}.xlsx"
            with xlsxwriter.Workbook(src) as book:
                sheet=book.add_worksheet("Team's data")
                sheet.write_row("B2",["Label","Amount"])
                sheet.write_row("B3",["Value",15])
                sheet.write("E3","Value")
                book.add_worksheet("Report")
                book.define_name("SourceData","=OFFSET('Team''s data'!$B$2,0,0,2,2)" if dynamic
                                 else "='Team''s data'!$B$2:$C$3")
            # Minimal synthetic parts exercise range resolution, not Excel refresh.
            with ZipFile(src,'a') as z:
                z.writestr("xl/pivotCache/pivotCacheDefinition1.xml",
                    f'<pivotCacheDefinition xmlns="{X[1:-1]}"><cacheSource><worksheetSource name="SourceData"/></cacheSource></pivotCacheDefinition>')
                z.writestr("xl/worksheets/_rels/sheet2.xml.rels",
                    '<Relationships><Relationship Type="test/pivotTable" Target="../pivotTables/pivotTable1.xml"/></Relationships>')
                z.writestr("xl/pivotTables/pivotTable1.xml",
                    f'<pivotTableDefinition xmlns="{X[1:-1]}"><location ref="A5:B7"/></pivotTableDefinition>')
            with ZipFile(src) as z:
                if dynamic:
                    with self.assertRaisesRegex(Error,"双语对照"):_pivot_ranges(z,[])
                    continue
                areas=_pivot_ranges(z,[])
                data=areas["xl/worksheets/sheet1.xml"]
                output=areas["xl/worksheets/sheet2.xml"]
                self.assertTrue(data(2,2) and data(3,3))
                self.assertFalse(data(3,5) or data(4,2))
                self.assertTrue(output(5,1) and output(7,2))
                self.assertFalse(output(8,2))

    def test_active_filters_preserve_only_filtered_column(self):
        from openpyxl.worksheet.table import Table
        from openpyxl.worksheet.filters import AutoFilter
        for mode in ("table","sheet","custom","inactive"):
            with self.subTest(mode=mode):
                src=self.root/f"filter-{mode}.xlsx"
                dest=self.root/f"result-{mode}.xlsx"
                if mode=="table":
                    book=Workbook()
                    sheet=book.active
                    sheet.append([None,"Group","Status","Note"])
                    sheet.append([None,"Label","Value","Value"])
                    sheet.append([None,"Value","Label","Label"])
                    sheet["C4"]="Value"
                    rule=AutoFilter(ref="B1:D3")
                    rule.add_filter_column(1,["Value"])
                    sheet.add_table(Table(displayName="Data",ref="B1:D3",autoFilter=rule))
                    book.save(src)
                else:
                    with xlsxwriter.Workbook(src) as book:
                        sheet=book.add_worksheet()
                        sheet.write_row("B1",["Group","Status","Note"])
                        sheet.write_row("B2",["Label","Value","Value"])
                        sheet.write_row("B3",["Value","Label","Label"])
                        sheet.write("C4","Value")
                        sheet.autofilter("B1:D3")
                        if mode=="sheet":sheet.filter_column_list("C",["Value"])
                        if mode=="custom":sheet.filter_column("C","x == Val*")
                report=translate_file(src,dest,self.translate)
                sheet=load_workbook(BytesIO(dest.read_bytes())).active
                active=mode!="inactive"
                self.assertEqual([sheet[f"C{i}"].value for i in (2,3,4)],
                                 ["Value","Label","数值"] if active else ["数值",LONG,"数值"])
                self.assertEqual([sheet["D2"].value,sheet["D3"].value],["数值",LONG])
                self.assertEqual("筛选" in str(report["warnings"]),active)
                rule=sheet.tables["Data"].autoFilter if mode=="table" else sheet.auto_filter
                self.assertEqual(rule.ref,"B1:D3")
                if active:
                    self.assertEqual(rule.filterColumn[0].colId,1)
                    if mode=="custom":
                        self.assertEqual(rule.filterColumn[0].customFilters.customFilter[0].val,"Val*")
                    else:self.assertEqual(rule.filterColumn[0].filters.filter,["Value"])

    def test_dropdown_values_and_sources(self):
        for shared in (False,True):
            src=self.root/f'list-{shared}.xlsx'
            dest=self.root/f'result-{shared}.xlsx'
            ref="'Team''s data'!$A$1:$A$2"
            if shared:
                with xlsxwriter.Workbook(src) as book:
                    options=book.add_worksheet("Team's data")
                    options.write_column("A1",["Value","Label"])
                    data=book.add_worksheet("Data")
                    data.write_row("A1",["Label","Value","Label","Value"])
                    data.data_validation("A1:A100",{"validate":"list","source":"="+ref})
                    data.data_validation("B1",{"validate":"list","source":["Label","Value"]})
                    data.write_formula("E1","=1+1")
                    data.write_url("F1",LINK,string="Value")
                    data.write_number("G1",0.125,book.add_format({"num_format":"0.00%"}))
            else:
                from openpyxl.worksheet.datavalidation import DataValidation
                book=Workbook()
                options=book.active
                options.title="Team's data"
                options["A1"]="Value"
                options["A2"]="Label"
                data=book.create_sheet("Data")
                data.append(["Label","Value","Label","Value","=1+1","Value",0.125])
                data["F1"].hyperlink=LINK
                data["G1"].number_format="0.00%"
                for area,source in (("A1:A100",ref),("B1",'"Label,Value"')):
                    data.add_data_validation(DataValidation(type="list",sqref=area,formula1=source))
                book.save(src)
            self.seen.clear()
            before=src.read_bytes()
            report=translate_file(src,dest,self.translate)
            self.assertEqual(src.read_bytes(),before)
            result=load_workbook(BytesIO(dest.read_bytes()))
            sheet=result["Data"]
            self.assertEqual([c.value for c in sheet[1]],["Label","Value",LONG,"数值","=1+1","数值",0.125])
            self.assertEqual([c.value for c in result.worksheets[0]["A"]],["Value","Label"])
            self.assertEqual(sheet["F1"].hyperlink.target,LINK)
            self.assertEqual(sheet["G1"].number_format,"0.00%")
            self.assertEqual([v.formula1 for v in sheet.data_validations.dataValidation],[ref,'"Label,Value"'])
            self.assertIn("下拉",str(report["warnings"]))

    def test_named_dropdown_and_dynamic_warning(self):
        src=self.root/"named.xlsx"
        dest=self.root/"translated.xlsx"
        with xlsxwriter.Workbook(src) as book:
            sheet=book.add_worksheet("Main")
            book.define_name("Choices","=Main!$C:$C")
            sheet.write_row("A1",["Label","Value","SourceLabel","Choices","Value"])
            sheet.write("C1000","SourceValue")
            sheet.data_validation("A1",{"validate":"list","source":"=Choices"})
            sheet.data_validation("B1",{"validate":"list","source":"=INDIRECT(D1)"})
        report=translate_file(src,dest,self.translate)
        self.assertEqual([b["text"] for b in self.seen],["Value"])
        self.assertIn("动态选项",str(report["warnings"]))
        saved=load_workbook(BytesIO(dest.read_bytes()))
        self.assertEqual([c.value for c in saved.active[1]],["Label","Value","SourceLabel","Choices","数值"])
        self.assertEqual(saved.active["C1000"].value,"SourceValue")

    def test_joined_criteria(self):
        from office_parts import _chains
        for formula in ('COUNTIF(A:A,INDIRECT("A1")&"*")','COUNTIF(A:A,LEFT(B1,2)&"*")',
                        'COUNTIF(A:A,[External.xlsx]Input!A1&"*")','"a & b"','=A1&" "&B1'):
            self.assertFalse(list(_chains(formula,'Data')),formula)
        for shared in (False, True):
            src=self.root/f'join-{shared}.xlsx'
            dest=self.root/f'join-result-{shared}.xlsx'
            criteria=['North A','East team','Red status','Label','Value']
            formulas=['=COUNTIF(A1:A5,"Nor"&"th"&"*")',
                      """=MATCH('Team''s data'!$B$1&" team",A1:A5,0)""",
                      '=COUNTIF(A1:A5,"<>"&B1&" status")','=A4&" "&A5']
            if shared:
                with xlsxwriter.Workbook(src) as book:
                    sheet=book.add_worksheet('Main')
                    sheet.write_column('A1',criteria)
                    sheet.write('B1','Red')
                    for i,formula in enumerate(formulas):sheet.write_formula(i,2,formula)
                    other=book.add_worksheet("Team's data")
                    other.write('B1','East')
                    other.hide()
            else:
                book=Workbook()
                sheet=book.active
                for value in criteria:sheet.append([value])
                sheet['B1']='Red'
                for i,formula in enumerate(formulas,1):sheet.cell(i,3,formula)
                other=book.create_sheet("Team's data")
                other['B1']='East'
                other.sheet_state='hidden'
                book.save(src)
            self.seen.clear()
            translate_file(src,dest,self.translate)
            self.assertEqual([b['text'] for b in self.seen],['Label','Value'])
            result=load_workbook(BytesIO(dest.read_bytes()))
            self.assertEqual([c.value for c in result.active['A']],criteria[:3]+[LONG,'数值'])
            self.assertEqual(result.active['B1'].value,'Red')
            self.assertEqual(result.worksheets[1]['B1'].value,'East')

    def test_excel_wildcards(self):
        from office_parts import _matches_key
        match=_matches_key({'open*','team ?','flag~?','note~*','end~~*','[ab]*','*','*case'})
        for text in ('OPEN','Open issue','Team A','Flag?','Note*','End~','[AB]Z','New case'):
            self.assertTrue(match(text),text)
        for text in ('Other','Team AB','FlagZ','Notes','End','AB','Active'):
            self.assertFalse(match(text),text)

    def test_translation_creating_matches(self):
        src=self.root/'collisions.xlsx'
        with xlsxwriter.Workbook(src) as book:
            sheet=book.add_worksheet()
            sheet.write_column('A1',['Pending','Pending','New','Open case','Value'])
            sheet.write_formula('B1','=COUNTIF(A1:A5,"Open*")')
            sheet.write_formula('B2','=COUNTIF(A1:A5,"Closed")')
        def translate(blocks):
            self.seen.extend(b['text'] for b in blocks)
            choices={'Pending':'Open again','New':'Closed','Value':'数值'}
            return [dict(id=b['id'],text=choices[b['text']]) for b in blocks]
        dest=self.root/'translated.xlsx'
        result=translate_file(src,dest,translate)
        self.assertEqual(self.seen,['Pending','New','Value'])
        self.assertIn('2 组译文会新增公式匹配',str(result['warnings']))
        out=load_workbook(BytesIO(dest.read_bytes()))
        self.assertEqual([c.value for c in out.active['A']],['Pending','Pending','New','Open case','数值'])

    def test_locked_book(self):
        src=self.root/'locked.xlsx'
        dest=self.root/'out.xlsx'
        book=Workbook()
        book.active['A1']='Value'
        book.security.lockStructure=True
        book.save(src)
        with self.assertRaisesRegex(Error,'受保护'):
            translate_file(src,dest,self.translate,bilingual=True)
        self.assertFalse(self.seen)
        self.assertFalse(dest.exists())

    def test_excel_layout_warnings(self):
        from openpyxl.styles import Alignment
        src=self.root/"layout.xlsx"
        dest=self.root/"translated.xlsx"
        doc=Workbook()
        sheet=doc.active
        for letter in "ABCD":
            sheet.column_dimensions[letter].width=14
        sheet.column_dimensions["C"].hidden=True
        for row in (1,2,3,4,5,6,8):
            sheet.cell(row,1,"Label")
        sheet.merge_cells("A2:D2")
        sheet.merge_cells("A3:C3")
        sheet["A4"].alignment=Alignment(wrap_text=True)
        sheet["A5"].alignment=Alignment(wrap_text=True)
        sheet.row_dimensions[5].height=16
        sheet.merge_cells("A6:B7")
        sheet["A6"].alignment=Alignment(wrap_text=True)
        sheet.row_dimensions[6].height=22
        sheet.row_dimensions[7].height=22
        sheet["A8"].alignment=Alignment(shrink_to_fit=True)
        sheet["A9"]="Value\nValue"
        sheet.row_dimensions[9].height=16
        sheet["B1"]=12.5
        sheet["B4"]="=B1*2"
        sheet["A2"].hyperlink=LINK
        doc.save(src)
        original=src.read_bytes()
        result=translate_file(src,dest,self.translate)
        issues=[s for s in result["warnings"] if "可能溢出" in s]
        self.assertEqual([msg.split(" 的 ")[1].split()[0] for msg in issues],["A3","A5","A9"])
        self.assertTrue(any("A1 已自动换行" in s for s in result["warnings"]))
        self.assertIn("行高不足",issues[-1])
        self.assertIn("超出列宽",issues[0])
        self.assertEqual(src.read_bytes(),original)
        with ZipFile(src) as old,ZipFile(dest) as new:
            from lxml import etree
            def styles(z):
                return etree.fromstring(z.read("xl/styles.xml")).find("{*}cellXfs")
            before,after=styles(old),styles(new)
            self.assertEqual(len(after),len(before)+1)
            self.assertEqual([etree.tostring(x) for x in before],[etree.tostring(x) for x in after[:-1]])
        out=load_workbook(BytesIO(dest.read_bytes())).active
        self.assertTrue(out["A1"].alignment.wrap_text)
        for cell in ("B1","A2","A3","A8","A9"):
            self.assertFalse(out[cell].alignment.wrap_text)
        self.assertEqual(out["A2"].hyperlink.target,LINK)
        self.assertEqual(out["B4"].value,"=B1*2")
        self.assertEqual(out["B1"].value,12.5)
        self.assertEqual(out.row_dimensions[5].height,16)
        self.assertEqual(out["A5"].value,LONG)

    def test_wrap_does_not_change_protected_rotated_or_fixed_cells(self):
        from openpyxl.styles import Alignment
        src=self.root/"special.xlsx"
        dest=self.root/"result.xlsx"
        doc=Workbook()
        sheet=doc.active
        sheet["A1"]="Label"
        sheet["A1"].alignment=Alignment(textRotation=90)
        sheet["A2"]="Label"
        sheet.row_dimensions[2].height=18
        sheet["A3"]="Label"
        sheet["A3"].alignment=Alignment(horizontal="centerContinuous")
        locked=doc.create_sheet("Locked")
        locked.protection.sheet=True
        locked["A1"]="Label"
        doc.save(src)
        result=translate_file(src,dest,self.translate)
        self.assertFalse(any("已自动换行" in s for s in result["warnings"]))
        with ZipFile(src) as a,ZipFile(dest) as b:
            self.assertEqual(a.read("xl/styles.xml"),b.read("xl/styles.xml"))
        out=load_workbook(BytesIO(dest.read_bytes()))
        self.assertTrue(out["Locked"].protection.sheet)
        self.assertEqual(out.active["A1"].alignment.textRotation,90)
        self.assertEqual(out.active.row_dimensions[2].height,18)
        self.assertEqual(out.active["A3"].alignment.horizontal,"centerContinuous")

    def test_shared_excel_layout_per_address(self):
        src=self.root/"reused.xlsx"
        with xlsxwriter.Workbook(src) as doc:
            sheet=doc.add_worksheet()
            sheet.set_column("A:A",10)
            sheet.set_column("B:B",64)
            sheet.write("A1","Label")
            sheet.write("B1","Label")
        result=translate_file(src,self.root/"out.xlsx",self.translate)
        issues=[s for s in result["warnings"] if "可能溢出" in s]
        self.assertFalse(issues)
        self.assertTrue(any("A1 已自动换行" in s for s in result["warnings"]))
        out=load_workbook(BytesIO((self.root/"out.xlsx").read_bytes())).active
        self.assertTrue(out["A1"].alignment.wrap_text)
        self.assertFalse(out["B1"].alignment.wrap_text)

    def test_many_shared_cells_keep_sheet_layouts_separate(self):
        from lxml import etree
        src=self.root/"shared-books.xlsx"
        with xlsxwriter.Workbook(src) as book:
            style=book.add_format({"bold":True,"font_color":"#2653A2"})
            for name,width in (("Narrow",16),("Wide",64)):
                sheet=book.add_worksheet(name)
                sheet.set_column("A:A",width)
                for i in range(500):
                    sheet.write(i,0,"Label",style)
                    sheet.write_formula(i,1,"=2+3")
        for bilingual in (False,True):
            dest=self.root/f"out-{bilingual}.xlsx"
            translate_file(src,dest,self.translate,bilingual=bilingual)
            with ZipFile(src) as old, ZipFile(dest) as new:
                def count(z):
                    return len(etree.fromstring(z.read("xl/styles.xml")).find("{*}cellXfs"))
                self.assertEqual(count(new),count(old)+1)
                if bilingual:
                    for f in ("xl/sharedStrings.xml","xl/worksheets/sheet1.xml","xl/worksheets/sheet2.xml"):
                        self.assertEqual(new.read(f),old.read(f))
            out=load_workbook(BytesIO(dest.read_bytes()))
            for name in ("Narrow","Wide"):
                for a,b in out[name].iter_rows():
                    self.assertEqual(a.value,"Label" if bilingual else LONG)
                    self.assertEqual(bool(a.alignment.wrap_text),not bilingual and name=="Narrow")
                    self.assertTrue(a.font.bold)
                    self.assertEqual(b.value,"=2+3")
            if bilingual:
                pairs=out["双语对照"]
                self.assertEqual(pairs.max_row,1001)
                for i in (2,501,502,1001):
                    self.assertIsNone(pairs.row_dimensions[i].height)
                    self.assertTrue(pairs[f"D{i}"].alignment.wrap_text)
                    self.assertEqual(pairs[f"D{i}"].value,LONG)
                    name="Narrow" if i<=501 else "Wide"
                    self.assertEqual(pairs[f"B{i}"].hyperlink.location,f"'{name}'!A{(i-2)%500+1}")
            out.close()

    def test_comparison_height_and_limit(self):
        src=self.root/"review.xlsx"
        dest=self.root/"out.xlsx"
        book=Workbook()
        sheet=book.active
        sheet["A1"]="Value"
        sheet["A2"]="Label "*6
        sheet["A3"]="Label "*60
        sheet["A4"]="Value\nValue\nValue"
        book.save(src)
        result=translate_file(src,dest,self.translate,bilingual=True)
        with ZipFile(src) as old,ZipFile(dest) as new:
            self.assertEqual(old.read("xl/worksheets/sheet1.xml"),new.read("xl/worksheets/sheet1.xml"))
        review=load_workbook(BytesIO(dest.read_bytes()))["双语对照"]
        self.assertIsNone(review.row_dimensions[2].height)
        self.assertIsNone(review.row_dimensions[3].height)
        self.assertEqual(review.row_dimensions[4].height,409)
        self.assertIsNone(review.row_dimensions[5].height)
        self.assertEqual(review["C5"].value,"Value\nValue\nValue")
        self.assertEqual(review["D4"].value.count(LONG),60)
        self.assertEqual(review["B4"].hyperlink.location,"'Sheet'!A3")
        self.assertTrue(review["D4"].alignment.wrap_text)
        self.assertTrue(any("A3" in s and "第 4 行可能溢出" in s for s in result["warnings"]))

    def test_inline_xlsx(self):
        s = self.root/'example.xlsx'
        doc=Workbook()
        w=doc.active
        w['A1']='Label'
        w['A1'].font=Font(bold=True)
        w['A1'].hyperlink=LINK
        w['B1']=12.5
        w['C1']='=SUM(B1:B2)'
        w['A2']='HIDDEN'
        w.row_dimensions[2].hidden=True
        w.add_image(Image(BytesIO(PNG)), 'D1')
        doc.save(s)
        out=load_workbook(BytesIO(self.process(s,{'xl/worksheets/sheet1.xml','xl/styles.xml'}).read_bytes()))
        w=out.active
        self.assertEqual(w['A1'].value,LONG)
        self.assertTrue(w['A1'].font.bold)
        self.assertEqual(w['A1'].hyperlink.target,LINK)
        self.assertEqual(w['B1'].value,12.5)
        self.assertEqual(w['C1'].value,'=SUM(B1:B2)')
        self.assertEqual(w['A2'].value,'HIDDEN')
        self.assertEqual(len(w._images),1)

    def test_fit_box_and_preserve_styles(self):
        s=self.root/"sizes.pptx"
        doc=Presentation()
        slide=doc.slides.add_slide(doc.slide_layouts[6])
        for width in [4,.5,9]:
            shape=slide.shapes.add_textbox(0,0,Inches(width),Inches(.75))
            shape.text_frame.word_wrap=False
            p=shape.text_frame.paragraphs[0]
            r=p.add_run()
            r.text="Label"
            r.font.name="Arial"
            r.font.bold=True
            r.font.size=Pt(24)
            r.font.color.rgb=RGBColor(18,34,56)
            r.hyperlink.address=LINK
            other=p.add_run()
            other.text=" Value"
            other.font.size=Pt(18)
            other.font.italic=True
        doc.save(s)
        out=self.root/"out.pptx"
        result=translate_file(s,out,self.translate)
        self.assertTrue(any("已缩小字号" in x for x in result["warnings"]))
        self.assertTrue(any("仍可能溢出" in x for x in result["warnings"]))
        shapes=Presentation(out).slides[0].shapes
        left,right=shapes[0].text_frame.paragraphs[0].runs
        self.assertLess(left.font.size.pt,24)
        self.assertGreaterEqual(right.font.size.pt,10)
        self.assertTrue(left.font.bold and right.font.italic)
        self.assertEqual(left.font.color.rgb,RGBColor(18,34,56))
        self.assertEqual(left.font.name,"Arial")
        self.assertEqual(left.hyperlink.address,LINK)
        self.assertEqual(shapes[1].text_frame.paragraphs[0].runs[0].font.size.pt,10)
        self.assertEqual(shapes[2].text_frame.paragraphs[0].runs[0].font.size.pt,24)

    def test_numeric_expressions_in_header_footer_table(self):
        import docx,local_translate
        cases=[("P = .05","P = 05"),("Rate .5%","Rate 5%"),
               ("Value − 3.2","Value 3.2"),("Count 2.4 × 10⁹/L","Count 2.4 × 10⁶/L"),
               ("Count 2.4 × 10⁹/L","Count 2.4 × 10⁹/mL"),
               ("Ratio 1:5","Ratio 1/5"),("Value = 7","Value 7"),
               ("Value ≤ −3.5","Value −3.5"),("Value 2.1e−3","Value 2.1e3")]
        for i,(old,new) in enumerate(cases):
            with self.subTest(expr=old,changed=new):
                doc=docx.Document()
                doc.sections[0].header.paragraphs[0].text="Header "+old
                doc.sections[0].footer.paragraphs[0].text="Footer "+old
                doc.add_table(1,1).cell(0,0).text="Cell "+old
                src=self.root/"sample.docx"
                dest=self.root/f"translated-{i}.docx"
                doc.save(src)
                raw=src.read_bytes()
                for label in ("Header","Footer","Cell"):
                    def change(batch):
                        return [dict(b,text=b["text"].replace(label+" "+old,label+" "+new)) for b in batch]
                    with self.assertRaises(Error):translate_file(src,dest,change)
                    self.assertFalse(dest.exists())
                self.assertIsNone(local_translate.restore_literals(old,new))
                def correct(batch):
                    return [dict(b,text=b["text"].replace("Header","页眉").replace("Footer","页脚").replace("Cell","单元格")) for b in batch]
                translate_file(src,dest,correct)
                saved=docx.Document(dest)
                self.assertEqual(saved.sections[0].header.paragraphs[0].text,"页眉 "+old)
                self.assertEqual(saved.sections[0].footer.paragraphs[0].text,"页脚 "+old)
                self.assertEqual(saved.tables[0].cell(0,0).text,"单元格 "+old)
                self.assertEqual(src.read_bytes(),raw)
                dest.unlink()

    def test_units_and_signs(self):
        src=self.root/"units.xlsx"
        workbook=Workbook()
        workbook.active["A1"]="Dose ≤ 12.5 mg/kg"
        workbook.save(src)
        for text in ["剂量 ≥ 12.5 mg/kg","剂量 ≤ 12.5 mg","剂量 ≤ 12.5 g/kg","剂量 12.5 mg/kg"]:
            target=self.root/"bad.xlsx"
            with self.assertRaisesRegex(Error,"比较符"):
                translate_file(src,target,lambda batch:[dict(batch[0],text=text)])
            self.assertFalse(target.exists())
        translate_file(src,self.root/"ok.xlsx",lambda batch:[dict(batch[0],text="剂量 ≤ 12.5 mg/kg")])

    def test_quantity_integrity_across_office(self):
        import docx
        cases=[("5 mg","5 g"),("5%","5"),("5 mg","6 mg"),("5 U/L","5 U"),
               ("5 mmol/l","5 mmol"),("5 mg kg⁻¹ day⁻¹","5 mg kg⁻¹"),
               ("5 mg per kg","5 mg per day"),("5 mg kg⁻¹","5 mg"),("5克","5"),
               ("5-10 mg","5 和 10 mg"),("12% to 15%","12% 和 15%"),
               ("18至25","18 and 25"),("5~10 mg","5 and 10 mg"),
               ("between 2 and 3 mg","2 and 3 mg")]
        text="Dose " + " | ".join(a for a,_ in cases)
        word=docx.Document()
        word.add_paragraph(text)
        word.save(self.root/"source.docx")
        slides=Presentation()
        slide=slides.slides.add_slide(slides.slide_layouts[6])
        slide.shapes.add_textbox(0,0,Inches(9),Inches(3)).text=text
        slides.save(self.root/"source.pptx")
        book=Workbook()
        book.active["A1"]=text
        book.save(self.root/"source.xlsx")
        for ext in ("docx","pptx","xlsx"):
            src=self.root/("source."+ext)
            raw=src.read_bytes()
            dst=self.root/("output."+ext)
            for i,(_,wrong) in enumerate(cases):
                with self.subTest(ext=ext,changed=i):
                    rejected=self.root/f"wrong-{i}.{ext}"
                    out="剂量 " + " | ".join(wrong if j==i else a for j,(a,_) in enumerate(cases))
                    with self.assertRaises(Error):
                        translate_file(src,rejected,lambda batch:[dict(batch[0],text=out)])
                    self.assertFalse(rejected.exists())
                    self.assertEqual(src.read_bytes(),raw)
            good=text.replace("Dose","剂量").replace("12% to 15%","12% 至 15%")
            translate_file(src,dst,lambda batch:[dict(batch[0],text=good)])
            if ext=="docx":saved=docx.Document(dst).paragraphs[0].text
            elif ext=="pptx":saved=Presentation(dst).slides[0].shapes[0].text
            else:saved=load_workbook(BytesIO(dst.read_bytes())).active["A1"].value
            self.assertEqual(saved,good)
            self.assertEqual(src.read_bytes(),raw)

    def test_ranges_allow_equivalent_words_and_keep_dates(self):
        from doc_translate import check_measures
        for before,after in (
            ("Range 12% to 15%","范围 12% 至 15%"),
            ("Between 5 and 10 mg","介于 5 和 10 mg 之间"),
            ("−5 to −2 °C","−5 到 −2 °C"),
            ("Date 2026-12-25","日期 2026年12月25日"),
            ("List 5 and 10 mg","列出 5 和 10 mg"),
        ):
            with self.subTest(before=before,after=after):
                check_measures(before,after)
        with self.assertRaisesRegex(Error,"范围"):
            check_measures("Limits 10 and 20 mg","限值 10 至 20 mg")

    def test_compound_measures(self):
        from doc_translate import check_measures
        for original,wrong in [
                ("5 mg/kg/day","5 mg/kg/week"),("5 mg/(kg·h)","5 mg/(kg·min)"),
                ("5 mg·kg⁻¹","5 mg·kg¹"),("8 mL／kg／d","8 mL／kg／h"),
                ("(mg/kg/day)","(mg/kg/year)"),("5 mg/（kg·h）","5 mg/（kg·s）")]:
            check_measures("Dose "+original,"剂量 "+original)
            with self.assertRaisesRegex(Error,"单位"):
                check_measures("Dose "+original,"剂量 "+wrong)
        check_measures("For 5 days","持续 5 天")
        import docx
        doc=docx.Document()
        p=doc.add_paragraph("Dose ")
        p.add_run("12.5").bold=True
        p.add_run(" mg/kg/day")
        src=self.root/"dose.docx"
        doc.save(src)
        dest=self.root/"translated.docx"
        with self.assertRaisesRegex(Error,"单位"):
            translate_file(src,dest,lambda batch:[dict(b,text=b["text"].replace("day","week")) for b in batch])
        self.assertFalse(dest.exists())

    def test_split_measure_and_table_headers(self):
        import docx
        doc=docx.Document()
        p=doc.add_table(1,1).cell(0,0).paragraphs[0]
        p.add_run("Dose ")
        p.add_run("≤ 12.5").bold=True
        p.add_run(" mg/kg daily")
        source=self.root/"原文.docx"
        doc.save(source)
        def transform(batch,unit="mg/kg"):
            self.assertNotIn("12.5",str(batch))
            return [dict(b,text=b["text"].replace("Dose","剂量").replace("mg/kg",unit).replace("daily","每日")) for b in batch]
        dest=self.root/"译文.docx"
        with self.assertRaisesRegex(Error,"单位"):
            translate_file(source,dest,lambda b:transform(b,"g/kg"))
        self.assertFalse(dest.exists())
        translate_file(source,dest,transform)
        cell=docx.Document(dest).tables[0].cell(0,0)
        self.assertEqual(cell.text,"剂量 ≤ 12.5 mg/kg 每日")
        self.assertTrue(cell.paragraphs[0].runs[1].bold)
        slides=Presentation()
        slide=slides.slides.add_slide(slides.slide_layouts[6])
        p=slide.shapes.add_textbox(0,0,Inches(6),Inches(1)).text_frame.paragraphs[0]
        for value in ("Dose ","≤ 12.5"," mg/kg daily"):
            p.add_run().text=value
        slides.save(self.root/"dose.pptx")
        with xlsxwriter.Workbook(self.root/"dose.xlsx") as book:
            sheet=book.add_worksheet()
            sheet.write_rich_string("A1","Dose ",book.add_format({"bold":True}),"≤ 12.5"," mg/kg daily")
        for suffix in ("pptx","xlsx"):
            source=self.root/("dose."+suffix)
            dest=self.root/("dose-out."+suffix)
            with self.assertRaisesRegex(Error,"单位"):
                translate_file(source,dest,lambda b:transform(b,"g/kg"))
            self.assertFalse(dest.exists())
            translate_file(source,dest,transform)
            actual=(Presentation(dest).slides[0].shapes[0].text if suffix=="pptx" else load_workbook(BytesIO(dest.read_bytes())).active["A1"].value)
            self.assertEqual(actual,"剂量 ≤ 12.5 mg/kg 每日")
        for suffix in ("xlsx","md","html"):
            source=self.root/("header."+suffix)
            dest=self.root/("result."+suffix)
            if suffix=="xlsx":
                doc=Workbook()
                doc.active["A1"]="Area (cm²)"
                doc.save(source)
            else:
                source.write_text("Area (cm²)" if suffix=="md" else "<p>Area (cm²)</p>",encoding="utf8")
            with self.assertRaisesRegex(Error,"单位"):
                translate_file(source,dest,lambda b:[dict(x,text=x["text"].replace("cm²","cm³")) for x in b])
            self.assertFalse(dest.exists())

    def test_inline_table_and_headerless_rows(self):
        from openpyxl.worksheet.table import Table
        src=self.root/'inline-table.xlsx'
        book=Workbook()
        sheet=book.active
        sheet.append(['Label','Value','Label'])
        sheet.append(['Value',12.5,'Value'])
        sheet.add_table(Table(displayName='WithHeader',ref='A1:B2'))
        sheet.add_table(Table(displayName='NoHeader',ref='C1:C2',headerRowCount=0))
        book.save(src)
        out=self.process(src,{'xl/worksheets/sheet1.xml','xl/styles.xml'})
        result=load_workbook(BytesIO(out.read_bytes())).active
        self.assertEqual([c.value for c in result[1]],['Label','Value',LONG])
        self.assertEqual([c.value for c in result[2]],['数值',12.5,'数值'])

    def test_structured_table_and_text_values(self):
        s=self.root/'table.xlsx'
        with xlsxwriter.Workbook(s) as doc:
            w=doc.add_worksheet('Data')
            w.add_table('B3:C6',{'name':'Sales','total_row':True,
                'columns':[{'header':'Label','total_string':'Value'},{'header':'Value','total_function':'sum'}]})
            w.write('B4','Label')
            w.write('B5','Value')
            w.write('C4',12.5)
            w.write('C5',3)
            w.write_formula('E1','=SUM(Sales[Value])')
            w.write_url('E2',LINK,string='Website')
            w.write('E3','TextOnly')
        original=s.read_bytes()
        def translate(blocks):
            return [dict(id=b['id'],text=b['text'].replace('TextOnly','=TODAY()')
                .replace('Label','标签').replace('Value','数值').replace('Website','网站')) for b in blocks]
        for bilingual in (False,True):
            out=self.root/f'readback-{bilingual}.xlsx'
            result=translate_file(s,out,translate,bilingual=bilingual)
            wb=load_workbook(BytesIO(out.read_bytes()))
            sheet=wb['Data']
            self.assertEqual([sheet[c].value for c in ('B3','C3')],sheet.tables['Sales'].column_names)
            self.assertEqual(sheet['B6'].value,'Value')
            self.assertEqual(sheet['E1'].value,'=SUM(Sales[Value])')
            self.assertEqual(sheet['E2'].hyperlink.target,LINK)
            self.assertEqual(sheet['C4'].value,12.5)
            with ZipFile(s) as src, ZipFile(out) as dst:
                self.assertEqual(src.read('xl/tables/table1.xml'),dst.read('xl/tables/table1.xml'))
            if bilingual:
                rows={row[1].value:row[3] for row in list(wb['双语对照'].rows)[1:]}
                self.assertEqual(rows['B3'].value,'标签')
                self.assertEqual(rows['C3'].value,'数值')
                self.assertEqual(sheet['B4'].value,'Label')
                text=rows['E3']
            else:
                self.assertIn('结构化表',str(result['warnings']))
                self.assertEqual(sheet['B4'].value,'标签')
                self.assertEqual(sheet['B5'].value,'数值')
                text=sheet['E3']
            self.assertEqual((text.value,text.data_type),('=TODAY()','s'))
            self.assertEqual(s.read_bytes(),original)

    def test_palette_masks(self):
        from openpyxl.styles import Color, PatternFill
        source=self.root/'palette.xlsx'
        doc=Workbook()
        doc._colors=list(doc._colors)
        doc._colors[17]='00ABCDEF'
        sheet=doc.active
        for row,ink,paper,text in [
            (1,Color(theme=0),'FFFFFF','SECRET theme'),
            (2,Color(indexed=2),'FF0000','SECRET indexed'),
            (5,Color(indexed=17),'ABCDEF','SECRET custom'),
            (3,Color(theme=0),'123456','Label visible'),
            (4,Color(theme=0,tint=-0.5),'FFFFFF','Value visible')]:
            cell=sheet.cell(row,1,text)
            cell.font=Font(color=ink)
            cell.fill=PatternFill('solid',fgColor=paper)
        doc.save(source)
        translate_file(source,self.root/'palette-out.xlsx',self.translate)
        self.assertNotIn('SECRET',str(self.seen))
        self.assertIn('Value visible',str(self.seen))
        self.assertIn('Label visible',str(self.seen))

    def test_same_color_text(self):
        source=self.root/'colors.xlsx'
        with xlsxwriter.Workbook(source) as book:
            sheet=book.add_worksheet()
            white=book.add_format({'font_color':'#FFFFFF'})
            blue=book.add_format({'font_color':'#164160','bg_color':'#164160'})
            reverse=book.add_format({'font_color':'#FFFFFF','bg_color':'#164160'})
            sheet.write('A1','SECRET white',white)
            sheet.write('A2','SECRET blue',blue)
            sheet.write('A3','Value visible',reverse)
            sheet.write('A4','Label visible')
            sheet.write_rich_string('A5','prefix ',white,'SECRET span')
            sheet.write('A6','SECRET blue')
            sheet.write('A7','=SUM(1,2)')
        original=source.read_bytes()
        for bilingual in (False,True):
            self.seen.clear()
            target=self.root/f'colors-{bilingual}.xlsx'
            result=translate_file(source,target,self.translate,bilingual=bilingual)
            self.assertNotIn('SECRET',str(self.seen))
            self.assertNotIn('prefix',str(self.seen))
            self.assertIn('Value visible',str(self.seen))
            self.assertIn('Label visible',str(self.seen))
            self.assertIn('同色',str(result['warnings']))
            out=load_workbook(BytesIO(target.read_bytes()))
            self.assertEqual(out.active['A7'].value,'=SUM(1,2)')
            self.assertEqual(out.active['A5'].value,'prefix SECRET span')
            if bilingual:self.assertEqual(out['双语对照'].max_row,3)
            else:self.assertEqual(out.active['A3'].value,'数值 visible')
            self.assertEqual(original,source.read_bytes())

    def test_conditional_extension_ranges(self):
        import office_parts as parts
        root=parts.etree.fromstring(b'''<worksheet xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
          xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">
          <extLst><ext><x14:conditionalFormatting>
            <x14:cfRule type="expression"><x14:dxf><numFmt formatCode=";;;"/></x14:dxf></x14:cfRule>
            <xm:sqref>$AA$1:$AA$1048576 C7</xm:sqref>
          </x14:conditionalFormatting></ext></extLst></worksheet>''')
        self.assertEqual(list(parts._conditional_ranges(root,set(),set())),
                         [(27,27,1,1048576),(3,3,7,7)])

    def test_conditional_masks(self):
        source=self.root/'conditional.xlsx'
        with xlsxwriter.Workbook(source) as doc:
            sheet=doc.add_worksheet()
            sheet.write('A1','Value visible')
            sheet.write('B2','SECRET conditional')
            sheet.write('C4','SECRET other')
            sheet.write('D5','SECRET conditional')
            sheet.write('C5','Label adjacent')
            sheet.write('B6','Value ordinary')
            sheet.write('D6','=SUM(2,3)')
            sheet.conditional_format('B2:B3',dict(type='formula',criteria='=1=1',
                multi_range='B2:B3 C4',format=doc.add_format({'num_format':';;;'})))
            sheet.conditional_format('B6',dict(type='formula',criteria='=TRUE',
                format=doc.add_format({'bold':True})))
        original=source.read_bytes()
        for parallel in (False,True):
            self.seen.clear()
            dest=self.root/f'conditional-{parallel}.xlsx'
            result=translate_file(source,dest,self.translate,bilingual=parallel)
            self.assertNotIn('SECRET',str(self.seen))
            self.assertIn('Value ordinary',str(self.seen))
            self.assertIn('Label adjacent',str(self.seen))
            self.assertIn('条件格式',str(result['warnings']))
            wb=load_workbook(BytesIO(dest.read_bytes()))
            self.assertEqual(wb.active['D6'].value,'=SUM(2,3)')
            self.assertEqual(wb.active['B2'].value,'SECRET conditional')
            self.assertEqual(len(wb.active.conditional_formatting),2)
            if parallel:self.assertEqual(wb['双语对照'].max_row,4)
            self.assertEqual(source.read_bytes(),original)

    def test_inherited_masked_style(self):
        source=self.root/'inherited.xlsx'
        book=Workbook()
        sheet=book.active
        sheet.column_dimensions['B'].number_format=';;;'
        sheet.row_dimensions[2].number_format=';;;'
        sheet['A1']='Label visible'
        sheet['B1']='SECRET column'
        sheet['A2']='SECRET row'
        sheet['B3']='Value explicit'
        sheet['B3'].number_format='@'
        book.save(source)
        translate_file(source,self.root/'inherit-result.xlsx',self.translate)
        self.assertNotIn('SECRET',str(self.seen))
        self.assertIn('Value explicit',str(self.seen))

    def test_suppressed_text_never_sent(self):
        for shared in (False,True):
            source=self.root/f'private-{shared}.xlsx'
            formats=[';;;','0;[Red]-0;0;','0;0;0;"masked@"','0;0;0;@','"a;b"0;0;0']
            texts=['SECRET one','SECRET two','SECRET three','Value visible','Label visible']
            if shared:
                with xlsxwriter.Workbook(source) as book:
                    sheet=book.add_worksheet()
                    for i,(text,fmt) in enumerate(zip(texts,formats)):
                        sheet.write(i,0,text,book.add_format({'num_format':fmt}))
                    sheet.write('B1',texts[0])
                    sheet.write('B2','=SUM(1,2)')
            else:
                book=Workbook()
                sheet=book.active
                for i,(text,fmt) in enumerate(zip(texts,formats),1):
                    sheet.cell(i,1,text).number_format=fmt
                sheet['B1']='SECRET zero height'
                sheet.row_dimensions[1].height=0
                sheet['B2']='=SUM(1,2)'
                book.save(source)
                # openpyxl omits ht when the value is zero. Exercise explicit OOXML.
                with ZipFile(BytesIO(source.read_bytes())) as raw, ZipFile(source,'w') as fixed:
                    for member in raw.namelist():
                        data=raw.read(member)
                        if member=='xl/worksheets/sheet1.xml':
                            data=data.replace(b'<row r="1" ',b'<row r="1" ht="0" ')
                            self.assertIn(b'ht="0"',data)
                        fixed.writestr(member,data)
            original=source.read_bytes()
            for parallel in (False,True):
                self.seen.clear()
                dest=self.root/f'output-{shared}-{parallel}.xlsx'
                result=translate_file(source,dest,self.translate,bilingual=parallel)
                self.assertNotIn('SECRET',str(self.seen))
                self.assertNotIn('SUM',str(self.seen))
                self.assertIn('Value visible',str(self.seen))
                self.assertIn('Label visible',str(self.seen))
                self.assertTrue(result['warnings'])
                out=load_workbook(BytesIO(dest.read_bytes()))
                self.assertEqual(out.active['B2'].value,'=SUM(1,2)')
                self.assertEqual([out.active[f'A{i}'].value for i in range(1,4)],texts[:3])
                if parallel:
                    self.assertEqual(out['双语对照'].max_row,3)
                else:
                    self.assertEqual(out.active['A4'].value,'数值 visible')
                self.assertEqual(source.read_bytes(),original)

    def test_rich_comparison(self):
        source=self.root/'rich.xlsx'
        dest=self.root/'review.xlsx'
        with xlsxwriter.Workbook(source) as doc:
            sheet=doc.add_worksheet("O'Brien 试验")
            emphasis=doc.add_format({'bold':True,'font_color':'#D53224'})
            italic=doc.add_format({'italic':True,'font_size':15})
            for pos in ('A1','A3'):
                sheet.write_rich_string(pos,'Value ',emphasis,'12.5%',italic,'\nValue')
            sheet.write_number('B1',12.5)
            sheet.write_formula('C1','=B1*2',None,25)
        before=source.read_bytes()
        translate_file(source,dest,self.translate,bilingual=True)
        self.assertEqual(source.read_bytes(),before)
        with ZipFile(source) as a,ZipFile(dest) as b:
            for path in ('xl/worksheets/sheet1.xml','xl/sharedStrings.xml'):
                self.assertEqual(a.read(path),b.read(path))
        out=load_workbook(BytesIO(dest.read_bytes()),rich_text=True)
        self.assertEqual(out.active['B1'].value,12.5)
        self.assertEqual(out.active['C1'].value,'=B1*2')
        review=out['双语对照']
        for row,addr in [(2,'A1'),(3,'A3')]:
            link=review[f'B{row}'].hyperlink
            self.assertIsNone(link.target)
            self.assertEqual(link.location,"'O''Brien 试验'!"+addr)
            for col,word in [('C','Value'),('D','数值')]:
                runs=review[f'{col}{row}'].value
                self.assertEqual(str(runs),word+' 12.5%\n'+word)
                self.assertTrue(runs[1].font.b)
                self.assertEqual(runs[1].font.color.rgb[-6:],'D53224')
                self.assertTrue(runs[2].font.i)
                self.assertEqual(runs[2].font.sz,15)

    def test_rich_inline_comparison_on_white(self):
        from openpyxl.cell.rich_text import CellRichText,TextBlock
        from openpyxl.cell.text import InlineFont
        from openpyxl.styles import PatternFill
        source=self.root/'inline.xlsx'
        dest=self.root/'review-inline.xlsx'
        book=Workbook()
        cell=book.active['A1']
        cell.fill=PatternFill('solid',fgColor='24435A')
        cell.value=CellRichText(['Value ',TextBlock(InlineFont(b=True,color='FFFFFF'),'12.5%')])
        book.save(source)
        translate_file(source,dest,self.translate,bilingual=True)
        out=load_workbook(BytesIO(dest.read_bytes()),rich_text=True)
        for pos in ('C2','D2'):
            font=out['双语对照'][pos].value[1].font
            self.assertTrue(font.b)
            self.assertIsNone(font.color)
        self.assertEqual(out.active['A1'].value[1].font.color.rgb[-6:],'FFFFFF')

    def test_shared_strings_xlsx(self):
        s=self.root/'shared.xlsx'
        with xlsxwriter.Workbook(s) as doc:
            w=doc.add_worksheet()
            w.write('A1','Label 0.034')
            w.write('B1','SECRET')
            w.write_rich_string('C1',doc.add_format({'bold':True}),'Value',' Label')
            other=doc.add_worksheet()
            other.write('A1','SECRET')
            other.hide()
        w=load_workbook(BytesIO(self.process(s,{'xl/sharedStrings.xml','xl/worksheets/sheet1.xml','xl/styles.xml'}).read_bytes())).active
        self.assertTrue(w["A1"].alignment.wrap_text)
        self.assertFalse(w["B1"].alignment.wrap_text)
        self.assertTrue(w["C1"].alignment.wrap_text)
        self.assertEqual(w["A1"].style_id,w["C1"].style_id)
        self.assertEqual(w['A1'].value,LONG+' 0.034')
        self.assertEqual(w['B1'].value,'SECRET')
        self.assertEqual(w['C1'].value,'数值 '+LONG)


if __name__ == '__main__':
    unittest.main()
