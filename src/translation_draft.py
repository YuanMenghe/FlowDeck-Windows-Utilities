"""Local conversion and optional bilingual Word layout around the translation engine."""
from pathlib import Path
import tempfile
import os
import shutil
from zipfile import ZipFile
import convert_local as converter
import doc_translate
import word_visibility
import scan_local
import siyuan as sy

from scan_local import SCANS,DOCUMENTS
DUAL=DOCUMENTS
W="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

def _paragraphs(root,*,keep_breaks=False,visibility=None):
    # Keep a plain reference only for visible text in the same paragraph.
    # Fields may span several paragraphs. Never turn field values or edits into plain text.
    depth=0
    out=[]
    for p in root.iter(W+"p"):
        parts=[]
        for r in p.iter(W+"r"):
            if next(r.iterancestors(W+"p"),None) is not p:continue
            if any(a.tag in (W+"del",W+"moveFrom",W+"fldSimple",W+"txbxContent") for a in r.iterancestors()):continue
            hidden=visibility(r,p) if visibility else word_visibility.hidden(r.find(W+"rPr"))
            for t in r:
                if t.tag==W+"fldChar":
                    kind=t.get(W+"fldCharType")
                    depth+=int(kind=="begin")-int(kind=="end")
                elif not depth and not hidden:
                    if t.tag==W+"t":parts.append(t.text or "")
                    if t.tag in (W+"br",W+"cr",W+"tab"):
                        parts.append("\n" if keep_breaks and t.tag!=W+"tab" else " ")
        out.append((p,"".join(parts)))
    return out

def _parallel(before,after,dest,stop):
    """Add plain reference text, never copy links, bookmarks, drawings or field IDs."""
    from lxml import etree as xml
    parser=xml.XMLParser(resolve_entities=False,no_network=True,load_dtd=False)
    paired=0
    with ZipFile(before) as original, ZipFile(after) as translated, ZipFile(dest,"x") as out:
        visibility=word_visibility.Visibility(original)
        for entry in translated.infolist():
            _check(stop)
            name=entry.filename
            raw=translated.read(entry)
            if doc_translate.PART.fullmatch(name):
                root=xml.fromstring(raw,parser)
                a=_paragraphs(xml.fromstring(original.read(name),parser),visibility=visibility)
                b=_paragraphs(root,visibility=visibility)
                if len(a)!=len(b):
                    raise sy.Error("译文段落与原文无法一一对应，未生成对照稿。")
                for (_,old),(p,new) in zip(a,b):
                    if old.strip()==new.strip() or not old.strip():continue
                    # A new run avoids a second list number and preserves the original paragraph style.
                    run=xml.Element(W+"r")
                    props=xml.SubElement(run,W+"rPr")
                    xml.SubElement(props,W+"color",{W+"val":"52677B"})
                    text=xml.SubElement(run,W+"t",{"{http://www.w3.org/XML/1998/namespace}space":"preserve"})
                    text.text=old
                    xml.SubElement(run,W+"br")
                    p.insert(1 if p.find(W+"pPr") is not None else 0,run)
                    paired+=1
                raw=xml.tostring(root,encoding="UTF-8",xml_declaration=True,standalone=True)
            out.writestr(entry,raw)
    with ZipFile(dest) as check:
        if check.testzip() is not None:raise sy.Error("对照稿未通过完整性检查。")
    return paired

def _check(stop):
    if stop.is_set():raise sy.Error("已取消，未保存译文。")

def translate(source,destination,batch,stop,bilingual,layout=None):
    src,dest=Path(source).absolute(),Path(destination).absolute()
    ext,fmt=src.suffix.lower(),dest.suffix.lower()
    scan=ext in SCANS
    if not scan and (ext!=".docx" or not bilingual):
        return doc_translate.translate_file(src,dest,batch,bilingual=bilingual)
    _check(stop)
    if fmt not in ((".docx",".pdf") if scan else (".docx",)):
        raise sy.Error("请选择可编辑的 Word 文档或 PDF。")
    if os.path.lexists(dest):raise sy.Error("目标文件已存在，请另选文件名。")
    if not src.is_file() or not dest.parent.is_dir():raise sy.Error("请检查源文件和保存目录。")
    if fmt==".pdf" and not converter._word_available():
        raise sy.Error("译文导出 PDF 需要本机 Word，亦可直接另存为 DOCX。")
    try:
        with tempfile.TemporaryDirectory(prefix=".flowdeck-translate-",dir=dest.parent) as tmp:
            stage=Path(tmp)
            if scan:
                doc=converter.convert(src,stage/"draft.docx",stop,**({"layout":layout} if layout is not None else {}))
            else:
                doc=stage/"original.docx"
                shutil.copyfile(src,doc)
            _check(stop)
            translated=stage/"translated.docx"
            result=doc_translate.translate_file(doc,translated,batch)
            warnings=list(result.get("warnings") or [])
            _check(stop)
            if bilingual:
                parallel=stage/"parallel.docx"
                count=_parallel(doc,translated,parallel,stop)
                result["pairs"]=count
                if not count:warnings.append("没有发现文字变化，请核对翻译方向和原文。")
                translated=parallel
            if scan:
                warnings.insert(0,"PDF 或图片经 Word 重排，分页和图文位置可能改变。请核对原页、表格、数字及识别结果。")
            if fmt==".pdf":
                translated=converter.convert(translated,stage/"output.pdf",stop)
                with translated.open("rb") as f:
                    if f.read(5)!=b"%PDF-":raise sy.Error("Word 未生成有效的 PDF。")
            _check(stop)
            converter._publish(translated,dest)
            result.update(path=str(dest),warnings=warnings)
            return result
    except InterruptedError:raise sy.Error("已取消转换。") from None
    except FileExistsError:raise sy.Error("输出已存在，请换一个文件名。") from None
    except (RuntimeError,TimeoutError,ValueError) as exc:
        if isinstance(exc,(sy.Error,doc_translate.Error)):raise
        raise sy.Error("本机转换未完成。"+str(exc)[:180]) from None
    except (ImportError,OSError):
        raise sy.Error("无法生成中间文档，请检查 Office、OCR、Python 组件和保存目录。") from None
