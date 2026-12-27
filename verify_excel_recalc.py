"""Recalculate only synthetic translation fixtures in a new hidden Excel process."""
from pathlib import Path
from tempfile import TemporaryDirectory
import gc
import sys
import win32api
import win32event
import win32process
from win32com.client import DispatchEx
import xlsxwriter

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from doc_translate import translate_file


def sample(path):
    with xlsxwriter.Workbook(path) as book:
        data = book.add_worksheet("Data")
        data.add_table("A1:B4", {"name": "Records",
                                  "columns": [{"header": "Status"}, {"header": "Amount"}],
                                  "data": [["Open", 12.5], ["Closed", 3], ["OPEN", 4]]})
        data.merge_range("D1:E2", "Report")
        data.write_array_formula("D4:D5", "=B2:B3*2")
        data.write_column("F1", ["Open case", "Team A", "Note*", "Flag?", "End~", "Other"])
        data.write_column("G1", ["North team","South team","Green status","East unit"])
        data.write("H1","South")
        data.write_column("I1",["Northwest branch","Team ZX","Remote site","Local site"])
        data.write_column("J1",[5,7,11,13])
        summary = book.add_worksheet("Summary")
        summary.write("B1","Green")
        summary.write_column("B2",["Northwest*","Team Z?","<>Local site","Remote site"])
        for row, formula in enumerate([
            '=COUNTIF(Data!A2:A4,"Open")',
            '=SUMIF(Data!A2:A4,"=Open",Data!B2:B4)',
            '=IF(Data!A3="Closed",1,0)',
            '=SUM(Records[Amount])',
            '=MATCH("OPEN",Data!A2:A4,0)',
            '=SUM(Data!D4:D5)',
            '=COUNTIF(Data!F1:F6,"Open*")',
            '=MATCH("Team ?",Data!F1:F6,0)',
            '=COUNTIF(Data!F1:F6,"Note~*")',
            '=COUNTIF(Data!F1:F6,"Flag~?")',
            '=COUNTIF(Data!F1:F6,"End~~*")',
            '=COUNTIF(Data!F1:F6,"<>*case")',
            '=COUNTIF(Data!F1:F6,"*")',
            '=COUNTIF(Data!G1:G4,"No"&"rth"&"*")',
            '=MATCH(Data!$H$1&"*",Data!G1:G4,0)',
            '=COUNTIF(Data!G1:G4,"="&B1&" status")',
            '=COUNTIF(Data!G1:G4,"<>"&"East"&" unit")',
            '=COUNTIF(Data!I1:I4,$B$2)',
            '=SUMIF(Data!I1:I4,B3,Data!J1:J4)',
            '=COUNTIFS(Data!I1:I4,B4,Data!J1:J4,">5")',
            '=SUMIFS(Data!J1:J4,Data!I1:I4,B5)',
            '=IFERROR(MATCH(Summary!B5,Data!I1:I4,0),-1)',
        ]):
            summary.write_formula(row, 0, formula, None, -999)


def recalc(app, path, mode):
    assert not app.Visible and app.Workbooks.Count == 0
    book = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=True, AddToMru=False)
    try:
        assert book.ReadOnly and app.Workbooks.Count == 1
        app.CalculateFullRebuild()
        assert app.CalculationState == 0
        data = book.Worksheets("Data")
        assert data.Range("D1").Value2 == ("报告" if mode == "single" else "Report")
        assert data.Range("D1").MergeArea.Count == 4
        assert data.Range("D4").CurrentArray.Count == 2
        assert data.Range("B2").Value2 == 12.5
        assert data.Range("F6").Value2 == "Other"
        if mode == "parallel":
            assert book.Worksheets.Count == 3
            translations = book.Worksheets(3).UsedRange.Value2
            assert ("Data","A2","Open","打开") in translations
            assert ("Data","D1","Report","报告") in translations
            assert ("Data","F6","Other","Open another case") in translations
        cells = book.Worksheets("Summary").Range("A1:A22")
        result = tuple(v for v, in cells.Value2)
        print(mode, result, flush=True)
        return result, cells.Formula
    finally:
        book.Close(False)


def exercise(app, root):
    src = root / "source.xlsx"
    sample(src)
    before = src.read_bytes()
    original = recalc(app, src, "source")
    assert original[0] == (2, 16.5, 1, 19.5, 1, 31, 1, 2, 1, 1, 1, 5, 6, 1, 2, 1, 3, 1, 7, 2, 11, 3)
    def translate(blocks):
        terms = {"open":"打开", "closed":"关闭", "report":"报告", "status":"状态", "amount":"金额"}
        terms["other"]="Open another case"  # would now match both Open* and *case
        return [dict(id=b["id"], text=terms.get(b["text"].casefold(),"其他")) for b in blocks]
    results = []
    for mode in ("single","parallel"):
        target = root / (mode + ".xlsx")
        report=translate_file(src, target, translate, bilingual=mode == "parallel")
        if mode=="single":
            assert any("新增公式匹配" in text for text in report["warnings"])
        results.append(recalc(app, target, mode))
    assert src.read_bytes() == before
    assert results == [original, original], "formula text or recalculated values changed"


def main():
    before = set(win32process.EnumProcesses())
    app = DispatchEx("Excel.Application")
    pid = win32process.GetWindowThreadProcessId(app.Hwnd)[1]
    if not pid or pid in before or app.Visible or app.Workbooks.Count:
        raise RuntimeError("Excel instance is not isolated")
    handle = win32api.OpenProcess(0x100000, False, pid)
    failure = None
    try:
        app.AutomationSecurity = 3
        app.EnableEvents = False
        with TemporaryDirectory() as folder:
            exercise(app, Path(folder))
    except Exception:
        import traceback
        failure = traceback.format_exc()
    finally:
        if not app.Visible and not app.Workbooks.Count:
            app.Quit()
        del app
        gc.collect()
        try:
            assert win32event.WaitForSingleObject(handle, 30000) == 0
        finally:
            handle.Close()
    if failure:
        raise AssertionError(failure)
    print("PASS Excel formula text, recalculation, translated cells and isolated exit")


if __name__ == "__main__":
    main()
