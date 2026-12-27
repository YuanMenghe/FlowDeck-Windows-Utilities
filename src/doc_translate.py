"""Translate DOCX text runs. No external calls except the supplied batch translator."""
import os
from pathlib import Path
import re
import tempfile
from zipfile import ZipFile
from lxml import etree
import harness
import word_visibility

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
PART = re.compile(r'word/(?:document|header[0-9]*|footer[0-9]*)\.xml')
MARK = re.compile(r'\[\[FD\d+\]\]')
MAX_CHARS = 6000

# Preserve literal measured values even when a number and its unit are split
# between character runs. Standalone units (column headers) need checking too.
_UNIT = (r"(?:mmHg|kPa|MPa|Pa|mmol|μmol|µmol|umol|nmol|pmol|mol|mEq|"
         r"mIU|IU|mU|U|mcg|ng|pg|μg|µg|ug|mg|kg|g|"
         r"m²|cm²|cm³|mm²|mm³|m³|m2|cm2|cm3|mm2|mm3|m3|mm|cm|km|m|"
         r"mL|ml|uL|μL|µL|ul|μl|µl|dL|dl|L|l|"
         r"°C|°F|℃|Hz|kHz|MHz|GHz|kcal|kJ|bpm|ms|min|h|hr|s|"
         r"GB|MB|KB|kB|mgdL|%|‰|％)"
         r"(?![a-zA-Z])")
_POWER = r"(?:[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^[+\-−]?\d+)"
_FACTOR = _UNIT+_POWER+"?"
# Use time words only in denominators. Ordinary "5 days" remains translatable.
_TIME = r"(?:days?|weeks?|months?|years?|hours?|minutes?|seconds?|wk|yr|d)(?![a-zA-Z])"
_DENOM = r"(?:"+_FACTOR+"|"+_TIME+_POWER+"?)"
_PRODUCT = _DENOM+r"(?:\s*[·⋅×]\s*"+_DENOM+r")*"
_DIVISOR = r"(?:"+_DENOM+r"|\(\s*"+_PRODUCT+r"\s*\)|（\s*"+_PRODUCT+r"\s*）)"
# A blank alone is not a unit separator in prose. Require an explicit
# exponent for blank-separated factors, e.g. mg kg⁻¹ day⁻¹.
_SPACE = r"[ \u00a0\u2009\u202f]+"
_NEXT_FACTOR = (r"(?:\s*[/／·⋅]\s*"+_DIVISOR+"|"+_SPACE+
                r"(?:(?i:per)"+_SPACE+_DIVISOR+"|(?:"+_UNIT+"|"+_TIME+")"+_POWER+"))")
_MEASURE = re.compile(r"("+_FACTOR+_NEXT_FACTOR+r"*)")
_HEADER_UNIT = re.compile(r"[(（\[]\s*"+_MEASURE.pattern+r"\s*[)）\]]")
_QUANTITY_UNIT = r"(?:/\s*)?"+_MEASURE.pattern
_AFTER_NUMBER = re.compile(r"\s*("+_QUANTITY_UNIT+r")")
_OPERATOR = r"(?:<=|>=|<|>|≤|≥|±|≈|≠|=|[+\-−](?=\s)|(?<=\d)[ \t]*[:：/×÷–])"
_SIGN = re.compile(_OPERATOR+r"\s*$")
_RANGE_LINK = re.compile(r"(?:to|至|到|[-－–—~～])",re.I)
_ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_BETWEEN = re.compile(r"\bbetween\s*$",re.I)


_ZH_UNITS = {
    "毫米汞柱":"mmHg", "毫摩尔":"mmol", "微摩尔":"μmol", "纳摩尔":"nmol",
    "毫克":"mg", "微克":"μg", "纳克":"ng", "千克":"kg", "公斤":"kg",
    "毫升":"mL", "微升":"μL", "分升":"dL", "千米":"km", "公里":"km",
    "毫米":"mm", "厘米":"cm", "平方厘米":"cm²", "平方毫米":"mm²",
    "平方米":"m²", "立方厘米":"cm³", "立方毫米":"mm³", "立方米":"m³",
    "摄氏度":"°C", "华氏度":"°F", "千帕":"kPa", "兆帕":"MPa",
}
_ZH_SHORT = {"克":"g","升":"L"}
_ZH_DENOM = {**_ZH_UNITS,**_ZH_SHORT,"天":"day","日":"day","小时":"h"}
_ZH_QUANTITY = re.compile(r"(?<=\d)[ \u00a0]*("+"|".join(_ZH_UNITS)+r"|[克升](?![\u3400-\u9fff]))"
                          r"((?:[ \u00a0]*[/／][ \u00a0]*(?:"+"|".join(_ZH_DENOM)+r"))*)")


def standard_units(text):
    """Normalize explicit Chinese units without scaling or touching placeholders."""
    def replace(match):
        parts=re.split(r"[/／]",match[2])[1:]
        return " "+_ZH_DENOM[match[1]]+"".join("/"+_ZH_DENOM[p.strip()] for p in parts)
    if not re.search(r"[\u3400-\u9fff]",text):return text
    pieces=[]
    pos=0
    for slot in harness.SLOT.finditer(text):
        pieces.extend((_ZH_QUANTITY.sub(replace,text[pos:slot.start()]),slot[0]))
        pos=slot.end()
    return "".join(pieces)+_ZH_QUANTITY.sub(replace,text[pos:])


def _measures(text):
    text=standard_units(text)
    for match in harness.NUM.finditer(text):
        sign=_SIGN.search(text,max(0,match.start()-64),match.start())
        unit=_AFTER_NUMBER.match(text,match.end())
        yield (sign[0].strip() if sign else "", match[0], unit[1] if unit else "")


def range_bounds(text):
    """Locate ranges in text whose explicit units have been normalized."""
    dates={i for date in _ISO_DATE.finditer(text) for i in (date.start()+4,date.start()+7)}
    numbers=list(harness.NUM.finditer(text))
    for index,(left,right) in enumerate(zip(numbers,numbers[1:])):
        left_unit=_AFTER_NUMBER.match(text,left.end())
        start=left_unit.end() if left_unit else left.end()
        gap=text[start:right.start()].strip()
        if start in dates:
            continue
        right_unit=_AFTER_NUMBER.match(text,right.end())
        end=right_unit.end() if right_unit else right.end()
        if (_RANGE_LINK.fullmatch(gap)
                or (gap.casefold()=="and" and _BETWEEN.search(text,max(0,left.start()-32),left.start()))
                or (gap in ("和","与","與") and text[end:].lstrip().startswith("之间"))):
            yield index,left.start(),start,right.start(),end


def _range_links(text):
    return [index for index,*_ in range_bounds(standard_units(text))]


class Error(Exception):
    pass


def check_measures(before, after):
    if (list(_measures(before)) != list(_measures(after))
            or _range_links(before) != _range_links(after)
            or _HEADER_UNIT.findall(before) != _HEADER_UNIT.findall(after)
            or (_MEASURE.fullmatch(before.strip()) and before.strip()!=after.strip())):
        raise Error("译文改变了数字、单位、范围或比较符，已停止另存")


def _visible_lines(parts, ext, visibility=None):
    # Numeric-only runs are never sent to the model. Verify the assembled
    # text locally too, including a number split from its unit by formatting.
    if ext==".docx":
        for root in parts.values():
            yield from _segments(root, verify=True, visibility=visibility)
    else:
        from office_parts import A,X,_invisible_runs
        for root in parts.values():
            if ext==".pptx":
                for p in root.iter(A+"p"):
                    hidden=_invisible_runs(p.getparent(),p)
                    yield [t for t in p.findall(A+"r/"+A+"t") if t.getparent() not in hidden]
            else:
                for item in root.iter(X+"si",X+"is"):
                    yield list(item.iter(X+"t"))


def _check_split_runs(parts, ext, blocks, groups, visibility=None):
    # Reuse the existing source blocks. Do not keep another copy of all
    # paragraphs or shared strings in memory for large documents.
    indexes = {nodes[0]: i for i,nodes in enumerate(groups)}
    for line in _visible_lines(parts,ext,visibility):
        if len(line)<2:
            continue
        i=next((indexes[t] for t in line if t in indexes),None)
        if i is None or len(line)==len(groups[i]):
            continue
        old=dict(zip(groups[i],MARK.split(blocks[i]["text"]),strict=True))
        before="".join(old.get(t,t.text or "") for t in line)
        after="".join(t.text or "" for t in line)
        if before != after:
            check_measures(before,after)


def _segments(root, verify=False, visibility=None):
    # Traverse fields in story order, including those spanning paragraphs.
    # Keep display values, instructions, deleted text and drawing subtrees off the wire.
    depth = 0
    for p in root.iter(W+'p'):
        if any(a.tag in (W+'drawing', W+'pict', W+'del', W+'moveFrom', W+'txbxContent',
                         W+'fldSimple', W+'object') for a in p.iterancestors()):
            continue
        texts = []
        for r in p.iter(W+'r'):
            anc = list(r.iterancestors())
            if next((a for a in anc if a.tag == W+'p'), None) is not p:
                continue
            if any(a.tag in (W+'del', W+'moveFrom', W+'fldSimple') for a in anc):
                continue
            style = r.find(W+'rPr/'+W+'rStyle')
            hidden = ((visibility(r,p) if visibility else word_visibility.hidden(r.find(W+'rPr')))
                      or (style is not None and style.get(W+"val")=="FlowDeckPageLabel"))
            for item in r:
                if item.tag == W+'fldChar':
                    kind = item.get(W+'fldCharType')
                    if kind == 'begin':
                        depth += 1
                    elif kind == 'end':
                        depth -= 1
                        if depth < 0:
                            raise Error("域结构不完整，请在 Word 中检查文档")
                elif (item.tag == W+'t' and not depth and not hidden and item.text
                      and (verify or any(c.isalpha() for c in item.text))):
                    texts.append(item)
        if texts:
            yield texts
    if depth:
        raise Error("域结构不完整，请在 Word 中检查文档")


def _docx_parts(package, visibility=None):
    visibility = visibility or word_visibility.Visibility(package)
    parts, groups = {}, []
    warnings = []
    def visible_check(run, paragraph):
        masked = visibility(run, paragraph)
        if masked and not warnings and run.find(W+"t") is not None:
            warnings.append("检测到隐藏文字或隐藏样式，已跳过相关文字。Word 文件中仍保留原内容，分享前请检查。")
        return masked
    for name in package.namelist():
        if not PART.fullmatch(name):
            continue
        parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
        root = etree.fromstring(package.read(name), parser=parser)
        if root.getroottree().docinfo.doctype:
            raise Error("不支持带外部实体声明的文档")
        if name == 'word/document.xml' and root.tag != W+'document':
            raise Error("暂不支持此 Word 格式，请先另存为标准 DOCX")
        for fields in _segments(root, visibility=visible_check):
            groups.append(fields)
            parts[name] = root
    return parts, groups, lambda: warnings


def _plan(package, ext, bilingual=False, visibility=None):
    if ext == '.docx':
        parts, groups, report = _docx_parts(package, visibility)
    else:
        from office_parts import slides, workbook
        parts, groups, report = (slides if ext == '.pptx' else workbook)(package,bilingual)
    blocks = []
    for n,fields in enumerate(groups,1):
        run_texts = [node.text for node in fields]
        if any(MARK.search(t) for t in run_texts):
            raise Error("文档包含保留的格式标记，请先移除双括号 FD 编号")
        text = ''.join((f'[[FD{i}]]' if i else '') + t for i,t in enumerate(run_texts))
        if len(text) > MAX_CHARS:
            raise Error("单段文字超过 6000 字，请分段后重试")
        blocks.append({'id': 'b'+str(n), 'text': text})
    if not blocks:
        raise Error("未找到可翻译的可见文字")
    return parts, blocks, groups, report


def _replace(nodes, old, new, term_boundaries=(), empty_terms=()):
    if MARK.findall(old) != MARK.findall(new):
        raise Error("格式标记顺序或换行发生变化")
    a,b=MARK.sub("",old),MARK.sub("",new)
    check_measures(a,b)
    separators=["",*MARK.findall(new),""]
    for i,(node, value) in enumerate(zip(nodes, MARK.split(new))):
        src = node.text
        if _MEASURE.fullmatch(src.strip()) and src.strip()!=value.strip():
            raise Error("译文改变了单位，已停止另存")
        if re.findall(r'[\r\n\t]', src) != re.findall(r'[\r\n\t]',value):
            raise Error("换行或制表符发生变化")
        if (not value.strip() and not (value=="" and i in empty_terms)) or any(pattern.findall(src) != pattern.findall(value)
                                    for pattern in (harness.NUM, harness.SLOT)):
            raise Error("分段内容缺失或数字、占位符发生变化")
        # Keep the original run boundaries and significant spaces.
        left=value if separators[i] in term_boundaries else src
        right=value if separators[i+1] in term_boundaries else src
        leading = left[:len(left)-len(left.lstrip())]
        trailing = right[len(right.rstrip()):]
        node.text = leading + value.strip() + trailing
        if (leading or trailing) and getattr(node,"tag",None)==W+"t":
            node.set("{http://www.w3.org/XML/1998/namespace}space","preserve")


def _apply(blocks, groups, translate):
    batches = start = 0
    while start < len(blocks):
        end, length = start, 0
        while end < min(start+32, len(blocks)):
            length += len(blocks[end]['text'])
            if length > MAX_CHARS:
                break
            end += 1
        batch = blocks[start:end]
        try:
            out = translate([dict(b) for b in batch])
            harness.validate(batch, {'blocks':out})
        except harness.Failure as e:
            raise Error(str(e)) from None
        except Exception:
            raise Error("翻译服务未成功完成当前批次") from None
        for nodes, before, after in zip(groups[start:end], batch, out):
            layout=getattr(translate,"term_layout",{}).get(before["id"],())
            _replace(nodes, before['text'], after['text'],*layout)
        start = end
        batches += 1
    return batches


def translate_docx(source, destination, translate):
    """translate(list[dict(id,text)]) must return the same IDs with translated text."""
    source, dest = Path(source), Path(destination)
    if any(p.suffix.lower() != '.docx' for p in (source,dest)):
        raise Error("输入和输出文件都需要使用 DOCX 格式")
    return translate_file(source, dest, translate)


def translate_file(source, destination, translate, bilingual=False):
    source, dest = Path(source), Path(destination)
    ext = source.suffix.lower()
    if ext in ('.md','.markdown','.html','.htm'):
        from text_translate import translate_text, TextError
        try:
            return translate_text(source,dest,translate,bilingual)
        except TextError as e:
            raise Error(str(e)) from None
        except Exception:
            raise Error("文本读取或另存失败，请检查文件、权限及路径") from None
    if bilingual and ext=='.docx':
        raise Error("Word 双语对照请使用文档翻译入口")
    roots = {'.docx':'word/document.xml','.pptx':'ppt/presentation.xml','.xlsx':'xl/workbook.xml'}
    if ext not in roots or dest.suffix.lower() != ext:
        raise Error("仅支持同格式另存 DOCX、PPTX 或 XLSX")
    if dest.exists() or dest.is_symlink():
        raise Error("输出文件已存在，请另选文件名")
    if not dest.parent.is_dir():
        raise Error("目标文件夹不存在")
    try:
        with ZipFile(source) as package:
            names = package.namelist()
            if (roots[ext] not in names or len(set(names)) != len(names)
                    or len(names) > 10000 or sum(i.file_size for i in package.infolist()) > 256*1024**2
                    or any(n.lower().startswith('_xmlsignatures/') for n in names)):
                raise Error("文档过大、含签名或包结构异常，不能处理")
            visibility=word_visibility.Visibility(package) if ext==".docx" else None
            parts, blocks, groups, report = _plan(package, ext, bilingual, visibility)
            batches = _apply(blocks, groups, translate)
            _check_split_runs(parts,ext,blocks,groups,visibility)
            warnings = report()
            fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix='.tmp')
            try:
                with os.fdopen(fd, 'wb') as f, ZipFile(f, 'w') as output:
                    for item in package.infolist():
                        name = item.filename
                        content = (etree.tostring(parts[name], encoding='UTF-8', xml_declaration=True,
                                                 standalone=True) if name in parts else package.read(item))
                        output.writestr(name, content)
                    for name in parts.keys()-set(names):
                        output.writestr(name,etree.tostring(parts[name],encoding='UTF-8',xml_declaration=True))
                with ZipFile(tmp) as check:
                    if check.testzip() is not None:
                        raise Error("输出文件校验失败")
                if os.name == 'nt':
                    os.rename(tmp, dest)  # Windows refuses replacement.
                else:
                    os.link(tmp, dest)
            finally:
                Path(tmp).unlink(missing_ok=True)
        return {'path': str(dest), 'blocks':len(blocks), 'batches':batches, 'warnings':warnings}
    except Error:
        raise
    except Exception:
        raise Error("无法读取或另存 Office 文档，请检查文件、权限和目标路径") from None
