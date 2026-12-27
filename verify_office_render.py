"""Check the locally translated fixtures with installed Office and its PDF renderer."""
import pymupdf
from verify_glossary import run_office

def compact(text):
    return "".join(text.split())

def render(root,translations):
    metrics={key:{} for key in translations}
    def output(key,kind):
        return str(root/f"{key}-{kind}.pdf")
    def word(app):
        for key in translations:
            doc=app.Documents.Open(str(root/f"{key}-out.docx"),ReadOnly=True,Visible=False,
                                   AddToRecentFiles=False,ConfirmConversions=False)
            try:
                doc.Repaginate()
                assert doc.ComputeStatistics(2)==1 and doc.InlineShapes.Count==1
                doc.ExportAsFixedFormat(output(key,"word"),17,False)
            finally:doc.Close(0)
    def excel(app):
        for key in translations:
            book=app.Workbooks.Open(str(root/f"{key}-out.xlsx"),UpdateLinks=0,ReadOnly=True,AddToMru=False)
            try:
                sheet=book.Worksheets(1)
                sheet.Calculate()
                assert sheet.Range("C2").Value2==0.25 and sheet.Shapes.Count==1
                assert sheet.Range("B2").Text.replace(",",".")=="12.50%"
                sheet.ExportAsFixedFormat(0,output(key,"excel"))
                if key=="en":
                    narrow=book.Worksheets(2)
                    assert narrow.Range("A1").WrapText and narrow.Range("B1").Value2==1
                    narrow.ExportAsFixedFormat(0,output(key,"narrow"))
                    with pymupdf.open(output(key,"narrow")) as pdf:
                        assert len(pdf)==1
                        page=pdf[0]
                        lines=page.get_text().splitlines()
                        assert "1" in lines,lines
                        line=compact("".join(x for x in lines if x!="1"))
                        assert compact(translations[key][2])==line,lines
                        metrics[key]["excel_narrow"]=dict(clipped=False,wrapped=True,
                            height_pt=narrow.Range("A1").RowHeight,lines=lines)
            finally:book.Close(False)
        book=app.Workbooks.Open(str(root/"comparison.xlsx"),UpdateLinks=0,ReadOnly=True,AddToMru=False)
        try:
            sheet=book.Worksheets("双语对照")
            assert sheet.Range("D2").Value2==" ".join(["W"*30]*3)
            assert sheet.Range("C2").Value2=="宽词 宽词 宽词"
            height=sheet.Rows(2).RowHeight
            sheet.ExportAsFixedFormat(0,output("en","comparison"))
            with pymupdf.open(output("en","comparison")) as pdf:
                text="".join(page.get_text() for page in pdf)
                assert compact(text).count("W"*90)==1,text
            sheet.Rows(2).AutoFit()
            assert height>=sheet.Rows(2).RowHeight-.1
            metrics["en"]["comparison"]=dict(height_pt=height,wide_letters=90,full_text=True)
        finally:book.Close(False)
    def slides(app):
        for key in translations:
            deck=app.Presentations.Open(str(root/f"{key}-out.pptx"),-1,0,0)
            try:
                slide=deck.Slides(1)
                assert slide.Shapes.Count==2 and slide.Hyperlinks.Count==1
                shape=slide.Shapes(1)
                frame=shape.TextFrame2
                space=(shape.Width-frame.MarginLeft-frame.MarginRight,
                       shape.Height-frame.MarginTop-frame.MarginBottom)
                extent=(frame.TextRange.BoundWidth,frame.TextRange.BoundHeight)
                assert all(a<=b+1 for a,b in zip(extent,space)),(key,extent,space)
                metrics[key]["ppt_text_pt"]=list(map(lambda x:round(x,2),extent))
                metrics[key]["ppt_space_pt"]=list(map(lambda x:round(x,2),space))
                metrics[key]["ppt_font_pt"]=round(frame.TextRange.Font.Size,2)
                deck.SaveCopyAs(output(key,"slides"),32)
            finally:deck.Close()
    run_office(word,excel,slides)
    for key,(title,heading,sentence,footer,cell) in translations.items():
        for kind,expected in (("word",[title,heading,sentence,footer,cell,"12.50%"]),
                              ("excel",[title,sentence,"12.50%","0.25"]),("slides",[sentence])):
            with pymupdf.open(output(key,kind)) as pdf:
                assert len(pdf)==1,(key,kind,len(pdf))
                page=pdf[0]
                text=compact(page.get_text()).replace(",",".")
                for token in expected:
                    assert compact(token) in text,(key,kind,text,token)
                assert page.get_image_info(),(key,kind,"missing image")
                spans=[s for block in page.get_text("dict")["blocks"]
                       for line in block.get("lines",[]) for s in line["spans"]]
                assert all(page.rect.contains(pymupdf.Rect(s["bbox"])) for s in spans)
                metrics[key][kind]=dict(pages=1,images=len(page.get_image_info()),matched=len(expected))
    return metrics
