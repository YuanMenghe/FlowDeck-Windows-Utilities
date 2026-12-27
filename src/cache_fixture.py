"""Called by notes::mixed_cache_sessions with simulated or packaged offline inference."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cell_review
import translate_ui as translation

stop = threading.Event()


def document(hit):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "sample.docx"
        dst = Path(tmp) / "translated.docx"
        with ZipFile(src, "w") as z:
            z.writestr("word/document.xml",
                       '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       '<w:body><w:p><w:r><w:t>Value 12</w:t></w:r></w:p></w:body></w:document>')
        with patch.object(translation.harness, "translate",
                          return_value=[{"id":"b1", "text":"数值 12"}]) as model:
            result = translation._process(src, dst, "claude-login", "sonnet", "zh", stop, agreed=True)
        assert result["hits"] == int(hit) and model.call_count == int(not hit)
        with ZipFile(dst) as z:
            assert "数值 12" in z.read("word/document.xml").decode()


def rejected_measurement():
    with tempfile.TemporaryDirectory() as tmp:
        src=Path(tmp)/"example.md"
        dst=Path(tmp)/"wrong.md"
        src.write_text("Dose **12.5** mg/kg/day daily",encoding="utf8")
        def incorrect(batch,*args,**kw):
            return [dict(b,text=b["text"].replace("day","week")) for b in batch]
        with patch.object(translation.harness,"translate",side_effect=incorrect) as model:
            for _ in range(2):
                try:
                    translation._process(src,dst,"claude-login","sonnet","zh",stop,agreed=True)
                except translation.sy.Error as exc:
                    assert "单位" in str(exc)
                else:
                    raise AssertionError("accepted a changed denominator")
                assert not dst.exists()
            assert model.call_count==2


def glossary_only():
    with tempfile.TemporaryDirectory() as tmp:
        src=Path(tmp)/"terms.docx"
        dst=Path(tmp)/"resolved.docx"
        with ZipFile(src,"w") as z:
            rows="".join(f"<w:p><w:r><w:t>Dose {i}.5 mg</w:t></w:r></w:p>" for i in range(51))
            z.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body>'+rows+'</w:body></w:document>')
        with patch.object(translation.harness,"translate",side_effect=AssertionError) as model:
            result=translation._process(src,dst,"claude-login","sonnet","zh",stop,agreed=True,
                                        terms=("Dose => 剂量",))
        model.assert_not_called()
        assert result["resolved"]==51 and result["hits"]==result["sent"]==0
        with ZipFile(dst) as z:
            text=z.read("word/document.xml").decode()
            assert all(f">剂量 {i}.5 mg<" in text for i in range(51))


def cell(index, hit=False, invalid=False):
    image = Image.new("RGB", (15, 8), (index, 80, 92))
    answer = {"text":str(index), "clear":not invalid}
    with patch.object(cell_review.harness, "console_call", return_value=answer) as model:
        try:
            result = cell_review.external(image, "fixture", "dummy", stop, agreed=True)
        except cell_review.harness.Failure:
            assert invalid and model.call_count == 1
            return
        assert not invalid
        assert result == (str(index), "内存缓存" if hit else "视觉模型")
        assert model.call_count == int(not hit)


def overlay(hit):
    cache=translation.overlay_cache
    src="Dose 12 mg"
    model="11434:fixture"
    expected="剂量 12 mg"
    assert cache(model,"en",src) is None
    assert cache("11435:fixture","zh",src) is None
    assert cache(model,"zh",src+" ") is None
    assert cache(model,"zh",src)==(expected if hit else None)
    if not hit:cache(model,"zh",src,expected)
    try:cache(model,"zh",src,"剂量 13 mg")
    except translation.harness.Failure:pass
    else:raise AssertionError("changed dose accepted")
    assert cache(model,"zh",src)==expected


def document_context():
    """Change one setting at a time through the shipping document pipeline."""
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        src=root/"context.docx"
        with ZipFile(src,"w") as z:
            z.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>FlowDeck example 17</w:t></w:r></w:p></w:body></w:document>')
        def translate(hit,*,provider="claude-login",model="sonnet",target="zh",
                      term="甲",version=translation.VERSION,answer="样例",cancel=False):
            dst=root/"translated.docx"
            def reply(blocks,*args,**kw):
                assert len(blocks)==1
                assert "FlowDeck" not in blocks[0]["text"]
                return [dict(b,text=b["text"].replace("example",answer)) for b in blocks]
            with patch.object(translation,"VERSION",version),patch.object(
                    translation.harness,"translate",side_effect=reply) as api:
                try:
                    result=translation._process(src,dst,provider,model,target,stop,agreed=True,
                        terms=("FlowDeck => "+term,),review=lambda *_:not cancel)
                except translation.sy.Error as exc:
                    if not cancel or "取消" not in str(exc):raise
                    assert not dst.exists()
                    api.assert_not_called()
                    return
                assert not cancel
                assert result["hits"]==int(hit) and result["sent"]==api.call_count==int(not hit)
            with ZipFile(dst) as z:
                assert (term+" "+answer+" 17") in z.read("word/document.xml").decode()
            dst.unlink()
        translate(False)
        for change in (dict(provider="claude-api"),dict(model="opus"),dict(target="en"),
                       dict(term="乙"),dict(version=translation.VERSION+"-changed")):
            translate(False,**change,answer="新结果")
            translate(True,**change,answer="新结果")
            translate(True)
        # Six successful calls so far. A cancelled seventh and all reads
        # must leave the first result available through success number 50.
        translate(False,model="cancelled",cancel=True)
        for i in range(44):
            translate(False,model=f"fixture-{i}")
        translate(True)
        translate(False,model="cancelled")
        translate(True,provider="claude-api",answer="新结果")
        translate(False,answer="重新翻译")


def offline(stage):
    import local_translate
    import json
    import re
    records=[]
    def infer(index,hit):
        target="en" if index==49 else "zh"
        model=local_translate.model_id(target)
        text=("请打开文件。" if target=="en" else "Open the file.")+f" {1000+index}"
        with tempfile.TemporaryDirectory() as folder:
            src=Path(folder)/"input.md"
            dst=Path(folder)/"output.md"
            src.write_text(text,"utf8")
            with patch.object(local_translate,"translate",wraps=local_translate.translate) as engine, \
                 patch.object(translation.harness,"translate",side_effect=AssertionError("external call")):
                result=translation._process(src,dst,"local",model,target,stop)
            output=dst.read_text("utf8")
            assert str(1000+index) in output and output.strip()!=text,output
            assert re.search("[A-Za-z]" if target=="en" else "[一-鿿]",output),output
            assert result["hits"]==int(hit) and engine.call_count==int(not hit),(stage,index,result)
            records.append([index,engine.call_count,result["hits"]])
    if stage=="fill":
        for i in range(50):infer(i,False)
    elif stage=="read":
        infer(0,True)
        infer(49,True)
        infer(50,False)
    elif stage=="evict":
        infer(1,True)
        infer(50,True)
        infer(0,False)
        infer(1,False)
    elif stage=="empty":
        infer(0,False)
    else:
        raise ValueError(stage)
    log=Path.cwd()/("offline-"+os.environ["FLOWDECK_CACHE_TEST_HOST"]+"-"+stage+".json")
    log.write_text(json.dumps(records),"utf8")


def run(stage):
    if os.getenv("FLOWDECK_REAL_OFFLINE_CACHE")=="1":
        return offline(stage)
    if stage == "fill":
        document(False)
        overlay(False)
        for index in range(2, 50):
            cell(index)
    elif stage == "read":
        glossary_only()
        rejected_measurement()
        cell(50, invalid=True)
        document(True)
        overlay(True)
        cell(50)
    elif stage == "evict":
        overlay(True)
        cell(50, True)
        document(False)
        cell(2, True)
        overlay(False)
        document_context()
    elif stage == "empty":
        overlay(False)
        document(False)
        cell(50, False)
    else:
        raise ValueError(stage)


if __name__ == "__main__":
    run(sys.argv[1])
