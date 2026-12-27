"""In-process CPU translation using the optional FlowDeck screenshot model pack."""
from pathlib import Path
from functools import lru_cache
import os,re,sys
import harness
from doc_translate import _MEASURE, _HEADER_UNIT, _QUANTITY_UNIT, _OPERATOR, _range_links, range_bounds, standard_units

ROOT=Path(__file__).resolve().parents[1]/"translation"

def directory(target):
    return ROOT if target=="zh" else ROOT/"zh-en"

def available(target):
    folder=directory(target)
    from doctor_ui import MODEL_FILES
    try:
        return all((folder/name).is_file() and (folder/name).stat().st_size for name in MODEL_FILES)
    except OSError:
        return False

def missing_hint(target):
    if available(target):
        return ""
    from doctor_ui import compact_without_translation, COMPACT_GUIDE
    if compact_without_translation(ROOT.parent):
        return COMPACT_GUIDE
    direction="英译中" if target=="zh" else "中译英"
    return f"未找到完整的{direction}模型。请在换机自检中检查模型和翻译运行库。"

def model_id(target):
    folder=directory(target)
    hint=missing_hint(target)
    if hint:raise harness.Failure(hint)
    return "local-v8-"+str(max(p.stat().st_mtime_ns for p in [folder/"model/model.bin",folder/"sentencepiece.model"]))

@lru_cache(maxsize=1)
def load(target,identity):
    try:
        # Avoid the large MKL allocation on Windows. Only affects this helper.
        os.environ.setdefault("CT2_USE_MKL","0")
        import ctranslate2
        if str(ROOT) not in sys.path:sys.path.append(str(ROOT))
        import sentencepiece
        folder=directory(target)
        sp=sentencepiece.SentencePieceProcessor(model_proto=(folder/"sentencepiece.model").read_bytes())
        return sp,ctranslate2.Translator(str(folder/"model"),device="cpu",intra_threads=3)
    except Exception:raise harness.Failure("离线翻译依赖不可用，请检查模型、CTranslate2 和 SentencePiece。") from None

BOUNDARY=re.compile(harness.SLOT.pattern+r"|\r\n|[\n\r\t⚑]")
KEEP=re.compile(BOUNDARY.pattern+"|"+_HEADER_UNIT.pattern+"|"+_OPERATOR+
                r"(?=\s*[+\-−]?\.?\d)|"+harness.NUM.pattern+
                r"(?:[ ]*"+_QUANTITY_UNIT+r")?|\r\n|[\n\r\t]")
def tokenize(text,pattern=KEEP):
    start=0
    for m in pattern.finditer(text):
        yield False,text[start:m.start()]
        yield True,m.group()
        start=m.end()
    yield False,text[start:]

def restore_literals(source,translated):
    """Allow typographic equivalents only, then restore the exact source spans."""
    def canonical(token):
        if harness.SLOT.fullmatch(token):return token
        token=re.sub(r"(?<=m)[²³]",lambda m:"2" if m[0]=="²" else "3",token)
        return token.replace("−","-")
    wanted=[m[0] for m in KEEP.finditer(source)]
    if "%" in source and translated.count("%")<source.count("%"):
        translated=re.sub(r"(?<=\d)[ \u00a0]+per *cent\b","%",translated,flags=re.I)
    actual=list(KEEP.finditer(translated))
    if len(wanted)!=len(actual):return None
    pieces=[]
    pos=0
    for original,m in zip(wanted,actual):
        if original!=m[0] and canonical(original)!=canonical(m[0]):return None
        pieces.extend((translated[pos:m.start()],original))
        pos=m.end()
    pieces.append(translated[pos:])
    restored="".join(pieces)
    if [m[0] for m in KEEP.finditer(restored)]!=wanted:return None
    return restored


_LABELS = {
    "Ratio":"比值", "Percentage":"百分比", "Value":"数值", "Count":"计数",
    "Median":"中位数", "Mean":"均值", "Maximum":"最大值", "Minimum":"最小值",
    "Standard deviation":"标准差", "Sample size":"样本量",
}
_SHORT_LABELS = {"zh":{k.lower():v for k,v in _LABELS.items()},
                 "en":{v:k for k,v in _LABELS.items()}}

# Isolated words in formatting runs have no sentence context. Never perform
# substring substitution within a longer sentence or a glossary placeholder.
_WORDS={"today":"今天","yesterday":"昨天","tomorrow":"明天","hello":"你好","notes":"备注",
        "this week":"本周","last week":"上周","next week":"下周",
        "this month":"本月","last month":"上月","next month":"下月"}
_STANDALONE={"zh":_WORDS,"en":{v:k.capitalize() for k,v in _WORDS.items()}}
_SUBTITLE=re.compile(r"\{\s*\\(?:fn|fs|bord|shad|pos\(|an[1-9]|[1-4]?[ca]&?H)",re.I)


_PHYSICAL_LABELS={
    "weight":"重量","mass":"质量","volume":"体积","concentration":"浓度",
    "length":"长度","width":"宽度","height":"高度","temperature":"温度",
    "pressure":"压力","area":"面积","diameter":"直径","thickness":"厚度",
}
_PHYSICAL_CLAUSE=re.compile(
    r"(?:[Tt]he )?([a-zA-Z]+) (is|was) ("+harness.NUM.pattern+r"[ \u00a0]*"+_QUANTITY_UNIT+r")")


def measurement_statement(value):
    """Translate simple measured quantities only, never free-standing ambiguous terms."""
    text=value.strip()
    clauses=re.split(r" and |, (?:and )?",text.removesuffix("."))
    lines=[]
    for clause in clauses:
        m=_PHYSICAL_CLAUSE.fullmatch(clause)
        if not m or m[1].lower() not in _PHYSICAL_LABELS:return None
        key=m[1].lower()
        unit=m[4]
        if key=="volume" and unit not in {"mL","ml","L","dL","dl","μL","µL","uL","cm³","m³","mm³"}:
            return None
        if key=="concentration" and not any(c in unit for c in "/／%％‰") and not m[3].endswith(("%","‰")):
            return None
        lines.append(_PHYSICAL_LABELS[key]+("为 " if m[2]=="is" else "曾为 ")+m[3])
    return value[:len(value)-len(value.lstrip())]+"，".join(lines)+("。" if text.endswith(".") else "")+value[len(value.rstrip()):]


def quantity_label(value,target):
    """Only standalone statistical labels followed by a literal quantity."""
    m=re.fullmatch(r"([ \t]*)([A-Za-z\u3400-\u9fff]{1,16}(?: [A-Za-z]{1,16})?)([ \t:：]*)([.\d≤≥±≈≠<>=+−-].*)",value)
    if not m:return None
    label=_SHORT_LABELS[target].get(m[2].lower())
    if not label or not harness.NUM.search(m[4]):return None
    if any(not fixed and part.strip() for fixed,part in tokenize(m[4])):return None
    gap=m[3] or (" " if target=="en" else "")
    return m[1]+label+gap+m[4]


_MONTHS="January February March April May June July August September October November December".split()
_MONTH_ZH="一 二 三 四 五 六 七 八 九 十 十一 十二".split()
_MONTH="(?:"+"|".join(_MONTHS)+")"
_CALENDAR=re.compile(
    r"(?<![0-9])(?:(?P<year>[0-9]{4})年\s*(?P<month>[0-9]{1,2})月\s*(?P<day>[0-9]{1,2})日"
    r"|(?<![a-z])(?P<mdy>"+_MONTH+r") +(?P<md>[0-9]{1,2}),? +(?P<my>[0-9]{4})(?![0-9a-z])"
    r"|(?P<dd>[0-9]{1,2}) +(?P<dmy>"+_MONTH+r") +(?P<dy>[0-9]{4})(?![0-9a-z]))",re.I)
_CLOCK=re.compile(
    r"(?<![0-9.:：])(?:(?P<period>上午|早上|下午)\s*(?P<h>[0-9]{1,2})"
    r"(?:\s*[:：]\s*|[时点])(?P<m>[0-9]{2})(?![0-9:：])分?"
    r"|(?P<hour>[0-9]{1,2})\s*[:：.]\s*(?P<minute>[0-9]{2})\s*(?P<ampm>[ap])\.?m(?![a-z]))",re.I)


def _temporal(value):
    """Only unambiguous full dates and clocks with an explicit half-day."""
    import datetime
    matches=[]
    for m in _CALENDAR.finditer(value):
        month=m["mdy"] or m["dmy"]
        y=m["year"] or m["my"] or m["dy"]
        d=m["day"] or m["md"] or m["dd"]
        mo=m["month"] or str(_MONTHS.index(month.title())+1)
        try:key=datetime.date(int(y),int(mo),int(d))
        except ValueError:continue
        # The per-run validator requires all source digits in their original order.
        if m["year"]:replacement=f"{y}-{mo}-{d}"
        elif m["mdy"]:replacement=f"{_MONTH_ZH[key.month-1]}月{d}日（{y}年）"
        else:replacement=m[0]
        matches.append((m,key,replacement))
    for m in _CLOCK.finditer(value):
        h,minute=m["h"] or m["hour"],m["m"] or m["minute"]
        if not 1<=int(h)<=12 or int(minute)>59:continue
        pm=m["period"]=="下午" or (m["ampm"] or "").lower()=="p"
        sep="：" if "：" in m[0] else "." if re.search(r"\d\.\d",m[0]) else ":"
        literal=h+sep+minute
        if m["period"]:
            replacement=literal+(" PM" if pm else " AM")
        else:
            replacement=("下午" if pm else "上午")+literal
        matches.append((m,(int(h),int(minute),pm),replacement))
    return sorted(matches,key=lambda entry:entry[0].start())


def _paired_time(source,proposal,target,src,dst):
    """Reorder only a single adjacent date/time phrase, never two separate events."""
    if len(src)!=2 or len(dst)!=2 or src[0][1]!=dst[1][1] or src[1][1]!=dst[0][1]:return None
    first,second=src[0][0],src[1][0]
    a,b=dst[0][0],dst[1][0]
    before=proposal[:a.start()]
    after=proposal[b.end():]
    gap=source[first.end():second.start()].strip()
    join=proposal[a.end():b.start()].strip()
    if target=="en" and first.re is _CALENDAR and second.re is _CLOCK:
        prep=re.search(r"\b(at|by)\s+$",before,re.I)
        if (not prep or gap or join.lower() not in ("on",". on") or
                not first["year"] or not second["period"]):return None
        return before[:prep.start()]+"on "+src[0][2]+" "+prep[1].lower()+" "+src[1][2]+after
    if target=="zh" and first.re is _CLOCK and second.re is _CALENDAR:
        if gap.lower() not in ("on",". on") or join or not first["ampm"] or not second["mdy"]:return None
        date=src[1][2].replace("（","，").removesuffix("）")
        return before+src[0][2]+"（"+date+"）"+after
    return None


def restore_temporal(source,proposal,target):
    if not re.search(r"[0-9]",source):return proposal
    src=_temporal(source)
    if not src:return proposal
    # Verbal times in the source have no colon. Retain the original numeric guard.
    if any(m.re is _CLOCK and ("时" in m[0] or "点" in m[0]) for m,_,_ in src):
        return proposal
    dst=_temporal(proposal)
    if [k for _,k,_ in src]!=[k for _,k,_ in dst]:
        paired=_paired_time(source,proposal,target,src,dst)
        if paired is not None:return paired
        raise harness.Failure("日期、时间或上午下午标记不一致，请核对原文或拆分句子。")
    for (old,_,replacement),(new,_,_) in reversed(list(zip(src,dst))):
        chinese=bool(old.groupdict().get("year") or old.groupdict().get("period"))
        if chinese!=(target=="en"):replacement=old[0]
        end=new.end()
        if (new.re is _CLOCK and new["ampm"] and new[0].lower().endswith(".m")
                and re.match(r"\.(?:\s+[a-z]|[,;:])",proposal[end:])):
            end+=1
        proposal=proposal[:new.start()]+replacement+proposal[end:]
    return proposal


def translate(blocks,target,cancel):
    harness._check(blocks)
    def check():
        if cancel.is_set():raise harness.Failure("已取消")
    check()
    sp,engine=load(target,model_id(target))
    source=re.compile("[a-zA-Z]" if target=="zh" else "[\u3400-\u9fff]")
    # Always retain formatting marks in place. Split long text before inference
    # instead of allowing the model's default input truncation.
    def part(value):
        if not source.search(value) or _MEASURE.fullmatch(value.strip()):return value
        text=value.strip()
        word=_STANDALONE[target].get(text.lower())
        if word is not None:
            return value[:len(value)-len(value.lstrip())]+word+value[len(value.rstrip()):]
        tokens=sp.encode(text,out_type=str)
        if len(tokens)>180:
            mid=len(text)//2
            stops=[m.end() for m in re.finditer(r"[.!?。！？；;，,、\s]",text) if mid//2<m.end()<mid*1.5]
            cut=min(stops,key=lambda x:abs(x-mid)) if stops else mid
            if cut<1:raise harness.Failure("无法安全分段，请缩短原文。")
            translated=part(text[:cut])+part(text[cut:])
        else:
            check()
            out=engine.translate_batch([tokens],beam_size=4,max_input_length=0,max_decoding_length=512,
                                       no_repeat_ngram_size=3)[0].hypotheses[0]
            if not out or len(out)>=511:raise harness.Failure("本地翻译结果为空或过长。")
            translated="".join(out).replace("▁"," ").strip()
            if _SUBTITLE.search(translated):
                raise harness.Failure("离线模型生成了多余的字幕格式代码，未保存。请调整原文分段或使用术语表。")
        return value[:len(value)-len(value.lstrip())]+translated+value[len(value.rstrip()):]
    def sentence(value):
        if target=="en":value=standard_units(value)
        if target=="zh":
            statement=measurement_statement(value)
            if statement is not None:return statement
        label=quantity_label(value,target)
        if label is not None:return label
        # Keep numeric expressions in context when the model returns them intact.
        # If it changes a measurement, translate around protected literals instead.
        candidate=restore_temporal(value,part(value),target)
        proposed=restore_literals(value,candidate)
        ranges=_range_links(value)
        if proposed is not None and ranges==_range_links(proposed):return proposed
        if ranges:
            value=standard_units(value)
            separator=" 至 " if target=="zh" else " to "
            fixed=[]
            for _,start,gap,end_gap,end in range_bounds(value):
                original=value[gap:end_gap]
                link=separator if original.strip().casefold() in ("to","and","至","到","和","与","與") else original
                if fixed and start<fixed[-1][1]:
                    first,_,literal=fixed.pop()
                    fixed.append((first,end,literal+link+value[end_gap:end]))
                else:
                    fixed.append((start,end,value[start:gap]+link+value[end_gap:end]))
            pieces=[]
            cursor=0
            for start,end,literal in fixed:
                pieces.extend((part(value[cursor:start]),literal))
                cursor=end
            pieces.append(part(value[cursor:]))
            restored=restore_literals(value,"".join(pieces))
            if restored is not None and ranges==_range_links(restored):
                return restored
            raise harness.Failure("离线译文未能保留数值范围，请缩短句子后重试。")
        if harness.NUM.search(value) and _temporal(value):
            raise harness.Failure("日期或时间所在句子的数字、单位或标记有变化，未保存。")
        def literals(text):
            return [m.group(0) for m in KEEP.finditer(text)]
        pieces=[]
        for fixed,x in tokenize(value):
            piece=x if fixed else part(x)
            if not piece:continue
            if target=="en" and pieces and (pieces[-1][-1].isalnum() or pieces[-1][-1] in "%‰") and piece[0].isalnum():
                pieces.append(" ")
            pieces.append(piece)
        safe="".join(pieces)
        if literals(value)!=literals(safe):
            raise harness.Failure("离线译文中的数字、单位或标记有变化，未保存。")
        return safe
    result=[]
    for b in blocks:
        check()
        result.append({"id":b["id"],"text":"".join(x if keep else sentence(x) for keep,x in tokenize(b["text"],BOUNDARY))})
    check()
    return harness.validate(blocks,{"blocks":result})
