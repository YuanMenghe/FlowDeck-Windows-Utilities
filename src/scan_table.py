"""Separate ruled tables by whitespace. No page-to-page column inference."""
from bisect import bisect_right
from dataclasses import dataclass, field
import re


@dataclass
class Grid:
    xs: list
    ys: list
    spans: list
    unsure: set


@dataclass
class Table:
    rows: list
    spans: list
    before: list
    after: list
    cuts: tuple=()
    warnings: dict=field(default_factory=dict)
    vertical: tuple=()


def _bands(data, fraction):
    active = bytes(1 if v >= 255*fraction else 0 for v in data)
    return [(m.start()+m.end()-1)//2 for m in re.finditer(b"\x01+",active)
            if m.end()-m.start() <= 16]


def covered(spans):
    """Map covered slots to the upper left of each inclusive rectangle."""
    return {(r,c):(top,left) for top,left,bottom,right in spans
            for r in range(top,bottom+1) for c in range(left,right+1)
            if (r,c)!=(top,left)}


def detect(image):
    from PIL import Image
    w,h = image.size
    if min(w,h)<48:
        return None
    ink = image.convert("L").point(lambda x: 255 if x<148 else 0)
    ys = _bands(ink.resize((1,h),Image.Resampling.BOX).tobytes(),.29)
    if not 3<=len(ys)<=257 or min(b-a for a,b in zip(ys,ys[1:]))<16:
        return None
    band = ink.crop((0,ys[0],w,ys[-1]+1))
    xs = _bands(band.resize((w,1),Image.Resampling.BOX).tobytes(),.41)
    if len(xs)>256:
        return None
    if len(ys)>101 or len(xs)>33:
        # Repeated digits can form dark vertical bands. A real divider must
        # span at least one row, including the space above and below text.
        def ruled_column(x):
            strip=band.crop((x-2,0,x+3,band.height)).resize((1,band.height),Image.Resampling.BOX).tobytes()
            return any(sum(v>=30 for v in strip[a-ys[0]+2:b-ys[0]-1]) >= .82*(b-a-3)
                       for a,b in zip(ys,ys[1:]))
        xs=[x for i,x in enumerate(xs) if i in (0,len(xs)-1) or ruled_column(x)]
    if not 3<=len(xs)<=97 or min(b-a for a,b in zip(xs,xs[1:]))<18:
        return None
    # Bound per-grid divider checks and the number of generated blank cells.
    if (len(xs)-1)*(len(ys)-1)>8192 or xs[-1]-xs[0]<w*.33:
        return None

    def vertical(x,y,b):
        data = ink.crop((x-3,y+3,x+4,b-2)).resize((1,b-y-5),Image.Resampling.BOX)
        return sum(v>=30 for v in data.tobytes())/(b-y-5)

    def horizontal(y,x,b):
        data=ink.crop((x+3,y-3,b-2,y+4)).resize((b-x-5,1),Image.Resampling.BOX)
        return sum(v>=30 for v in data.tobytes())/(b-x-5)

    # Connect adjacent slots only through absent dividers. Reject L shapes
    # and partially bisected rectangles rather than guessing their owner.
    edges={}
    unsure=set()
    def divider(p,q,coverage):
        if coverage<.53:
            edges.setdefault(p,set()).add(q)
            edges.setdefault(q,set()).add(p)
        if .15<coverage<.82:
            unsure.update((p,q))
    for c,(a,b) in enumerate(zip(xs,xs[1:])):
        if min(horizontal(y,a,b) for y in (ys[0],ys[-1]))<.8:
            return None
        for r,y in enumerate(ys[1:-1],1):
            divider((r-1,c),(r,c),horizontal(y,a,b))
    for r,(a,b) in enumerate(zip(ys,ys[1:])):
        if min(vertical(x,a,b) for x in [xs[0],xs[-1]])<.8:
            return None
        for i,x in enumerate(xs[1:-1],1):
            divider((r,i-1),(r,i),vertical(x,a,b))
    spans=[]
    seen=set()
    for first in edges:
        if first in seen:
            continue
        group=set()
        queue=[first]
        while queue:
            cell=queue.pop()
            if cell not in group:
                group.add(cell)
                queue.extend(edges[cell]-group)
        seen.update(group)
        rows,cols=zip(*group)
        top,left,bottom,right=min(rows),min(cols),max(rows),max(cols)
        height,width=bottom-top+1,right-left+1
        if (len(group)!=height*width or
            sum(len(edges[cell]) for cell in group)!=2*((height-1)*width+(width-1)*height)):
            return None
        spans.append((top,left,bottom,right))
    owners=covered(spans)
    return Grid(xs,ys,spans,{owners.get(cell,cell) for cell in unsure})


def detect_all(image):
    """Split on clear gutters before testing borders, retaining page coordinates."""
    mask=image.convert("L").point(lambda x: 255 if x<148 else 0)
    result=[]
    def visit(box,depth):
        x,y,right,bottom=box
        if min(right-x,bottom-y)<48 or len(result)>=32:
            return
        if depth<4:
            xink,yink=mask.crop(box).getprojection()
            for axis,projection in ((1,yink),(0,xink)):
                gaps=[m for m in re.finditer(b"\x00{6,}",bytes(projection))
                      if m.start() and m.end()<len(projection)]
                if not gaps:
                    continue
                start=0
                for end in [(m.start()+m.end())//2 for m in gaps]+[len(projection)]:
                    visit((x,y+start,right,y+end) if axis else (x+start,y,x+end,bottom),depth+1)
                    start=end
                return
        # Crop excess margin without including nearby paragraphs in projections.
        bounds=mask.crop(box).getbbox()
        if not bounds:
            return
        a,b,c,d=bounds
        left,top=max(x,x+a-5),max(y,y+b-5)
        grid=detect(image.crop((left,top,min(right,x+c+5),min(bottom,y+d+5))))
        if grid:
            grid.xs=[v+left for v in grid.xs]
            grid.ys=[v+top for v in grid.ys]
            result.append(grid)
    visit((0,0,*image.size),0)
    if not result:
        single=detect(image)
        if single:
            result.append(single)
    return result


def deskew(image):
    """Only accept a small rotation if it reveals a validated ruled table."""
    from PIL import Image
    if min(image.size)<80:
        return image,[],0
    thumb=image.convert("L")
    thumb.thumbnail((840,840))
    mask=thumb.point(lambda v:255 if v<170 else 0)
    if not mask.getbbox():
        return image,[],0
    def score(angle):
        trial=mask.rotate(angle,expand=True)
        rows=trial.resize((1,trial.height),Image.Resampling.BOX).tobytes()
        return sum(v*v for v in rows if v>55)
    coarse=max((i/2 for i in range(-10,11)),key=score)
    angle=max((coarse+i/10 for i in range(-3,4) if abs(coarse+i/10)<=5),key=score)
    if abs(angle)<.2 or score(angle)<=max(10000,score(0)*1.4):
        return image,[],0
    corrected=image.rotate(angle,expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC)
    regions=detect_all(corrected)
    return (corrected,regions,angle) if regions else (image,[],0)


def erase(image, grid, *, inplace=False):
    """Remove borders for OCR only. Never paint across a spanning cell."""
    from PIL import ImageDraw
    out=image if inplace else image.copy()
    draw=ImageDraw.Draw(out)
    xs,ys=grid.xs,grid.ys
    owners=covered(grid.spans)
    for r,y in enumerate(ys):
        for c,(a,b) in enumerate(zip(xs,xs[1:])):
            if owners.get((r,c),(r,c))[0]==r:
                draw.rectangle((a-4,y-4,b+4,y+4),fill="white")
    for r,(a,b) in enumerate(zip(ys,ys[1:])):
        for c,x in enumerate(xs):
            if owners.get((r,c),(r,c))[1]==c:
                draw.rectangle((x-4,a,x+4,b),fill="white")
    return out


def _text(words):
    lines=[]
    for w in sorted(words,key=lambda v:v.y+v.h/2):
        if not lines or abs(w.y+w.h/2-lines[-1][0].y-lines[-1][0].h/2)>.6*max(w.h,lines[-1][0].h):
            lines.append([])
        lines[-1].append(w)
    text="\n".join(" ".join(w.text for w in sorted(line,key=lambda v:v.x)) for line in lines)
    text=re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])","",text)
    # Only join existing punctuation; never infer a missing decimal separator.
    text=re.sub(r"(?<=\d) *([.,]) *(?=\d)",r"\1",text)
    return re.sub(r"(?<=\d) +(?=[%‰])","",text)


def _missed_mark(gray,word,left_edge):
    """Inspect nearby ink, without converting the OCR text to a numeric value."""
    x,y,w,h=map(round,(word.x,word.y,word.w,word.h))
    if not 10<=h<=500 or w<5:return ""
    # A sign or decimal point may be outside the OCR box. Stop at the
    # cell border and inspect only the nearest disconnected component.
    start=max(0,left_edge,x-h)
    if x-start>=3:
        strip=gray.crop((start,y,x,y+h)).convert("L").point(lambda v:255 if v<160 else 0)
        spans=list(re.finditer(b"\x01+",bytes(strip.getprojection()[0])))
        if spans:
            last=spans[-1]
            length=last.end()-last.start()
            bounds=strip.crop((last.start(),0,last.end(),h)).getbbox()
            if bounds and x-start-last.end()<=.45*h and last.start()>0:
                height=bounds[3]-bounds[1]
                if .22*h<=length<=.85*h and height<=.26*h and .25*h<=(bounds[1]+bounds[3])/2<=.75*h:
                    return "数字左侧有短线，核对是否漏了负号。"
                if length<=.3*h and height<=.32*h and bounds[1]>=.65*h and length*height>=3:
                    return "数字左侧有小点，核对是否漏了小数点。"
    # Only flag an extra isolated low mark between tall digit components.
    # In particular, don't treat the dots of a percent sign as decimals.
    number=re.fullmatch(r"(\d{2,14})([%‰]?)",word.text)
    if not number or w>18*h:return ""
    ink=gray.crop((x,y,x+w,y+h)).convert("L").point(lambda v:255 if v<160 else 0)
    pieces=list(re.finditer(b"\x01+",bytes(ink.getprojection()[0])))
    digits=len(number[1])
    if number[2]:
        if len(pieces)<digits+2:return ""
        pieces=pieces[:digits+1]
    elif len(pieces)!=digits+1:return ""
    shapes=[ink.crop((p.start(),0,p.end(),h)).getbbox() for p in pieces]
    for i,box in enumerate(shapes[1:-1],1):
        if (box and box[1]>=.65*h and box[2]<=.32*h and box[2]*(box[3]-box[1])>=3
                and all(b and b[3]-b[1]>=.55*h for b in (shapes[i-1],shapes[i+1]))):
            return "数字之间有小点，核对是否漏了小数点或逗号。"
    return ""


def numeric_warning(gray,part,text,*,left_edge=0):
    """Flag isolated marks before OCR digits without reconstructing a value."""
    if not part or not any(c.isdigit() for c in text):
        return ""
    if re.search(r"[<>≤≥=]",text):
        return "对照原图，核对比较符是否带等号。"
    if not text[0].isdigit() or "\n" in text:
        return ""
    first=min(part,key=lambda w:w.x)
    if reason:=_missed_mark(gray,first,left_edge):
        return reason
    x,y,w,h=map(round,(first.x,first.y,first.w,first.h))
    if not 10<=h<=500 or w<5:
        return ""
    # A dropped leading dot can remain inside the word rectangle even
    # when the engine reports high confidence for the following digit.
    patch=gray.crop((x,y,x+min(w,2*h),y+h))
    if patch.mode!="L":
        patch=patch.convert("L")
    ink=patch.point(lambda v:255 if v<160 else 0)
    columns=ink.getprojection()[0]
    spans=re.finditer(b"\x01+",bytes(columns))
    mark=next(spans,None)
    if not mark or mark.end()-mark.start()>.85*h or next(spans,None) is None:
        return ""
    bounds=ink.crop((mark.start(),0,mark.end(),h)).getbbox()
    if bounds and bounds[3]-bounds[1]<=.32*h:
        if bounds[1]>=.6*h:
            return "数字前有小点，核对是否漏了小数点。"
        if mark.end()-mark.start()>=.23*h:
            return "数字前有短线，核对是否漏了负号。"
    return ""


def _column_warnings(rows,warnings):
    """Flag OCR outliers, never infer or overwrite an identifier or number."""
    from collections import Counter
    if len(rows)<9:return
    for c,column in enumerate(zip(*rows)):
        values=[(r,text) for r,(text,_) in enumerate(column) if text]
        if len(values)<9:continue
        prefixes=Counter(m[1] for _,text in values if (m:=re.fullmatch(r"([a-zA-Z]{1,8}[-_]?)\d+",text)))
        marks=Counter(m[1] for _,text in values if (m:=re.fullmatch(r"[-+−]?\d+([.,])\d+%?",text)))
        for counts in (prefixes,marks):
            if not counts:continue
            common,n=counts.most_common(1)[0]
            if n<8 or n<.8*len(values):continue
            for r,text in values:
                if counts is prefixes:
                    if not text.startswith(common):continue
                    tail=text[len(common):]
                    if tail.isdigit() or not re.fullmatch(r"[0-9OoIlZSsB]+",tail):continue
                    reason="编号格式与同列多数不同，请核对字母和数字。"
                else:
                    match=re.fullmatch(r"[-+−]?\d+([.,])\d+%?",text)
                    if not match or match[1]==common:continue
                    reason="数字分隔符与同列多数不同，请核对点号和逗号。"
                warnings.setdefault((r,c),reason)
                rows[r][c]=(text,True)


def assemble(grid, words, scanned, image):
    xs,ys=grid.xs,grid.ys
    spans={(r,c):(b,j) for r,c,b,j in grid.spans}
    owners=covered(grid.spans)
    before,after=[],[]
    slots={}
    uncertain=set(grid.unsure)
    warnings={}
    for word in words:
        x=word.x+word.w/2
        y=word.y+word.h/2
        r,c=bisect_right(ys,y)-1,bisect_right(xs,x)-1
        if r<0:
            before.append(word)
        elif r>=len(ys)-1:
            after.append(word)
        elif not 0<=c<len(xs)-1:
            # Side-by-side content cannot be placed unambiguously.
            return None
        else:
            r,c=owners.get((r,c),(r,c))
            bottom,right=spans.get((r,c),(r,c))
            if word.x<xs[c]-2 or word.x+word.w>xs[right+1]+2 or word.y<ys[r]-2 or word.y+word.h>ys[bottom+1]+2:
                uncertain.add((r,c))
            slots.setdefault((r,c),[]).append(word)
    rows=[]
    gray=image if image.mode=="L" else image.convert("L")
    for r,(top,bottom) in enumerate(zip(ys,ys[1:])):
        row=[]
        for c,left in enumerate(xs[:-1]):
            if (r,c) in owners:
                row.append(("",False))
                continue
            part=slots.get((r,c),[])
            text=_text(part)
            if scanned and (reason:=numeric_warning(gray,part,text,left_edge=left+3)):
                warnings[r,c]=reason
            flag=(r,c) in uncertain or (scanned and (
                any(w.conf<75 for w in part) or any(s.isdigit() for s in text)))
            if not text:
                end,last=spans.get((r,c),(r,c))
                # Ink with no recognized text must not look like a confirmed blank.
                crop=gray.crop((left+6,top+6,xs[last+1]-5,ys[end+1]-5))
                flag |= sum(crop.histogram()[:140])>6
            row.append((text,flag))
        rows.append(row)
    if scanned:_column_warnings(rows,warnings)
    cuts=tuple((x-xs[0])/(xs[-1]-xs[0]) for x in xs[1:-1])
    table=Table(rows,grid.spans,before,after,cuts,warnings,(ys[0],ys[-1]))
    if scanned:
        _warn_scanned_units(table)
    return table


def _header_depth(table):
    # Require a horizontal group above distinct leaf labels. A lone vertical
    # merge might instead be the first data row. Never split a merged range.
    top=[span for span in table.spans if span[0]==0]
    if not top:
        return 1
    # Infer depth from a full-height stub only when every grouping level
    # narrows its parent's range. Never use repeated body text as evidence.
    depth=max((end+1 for _,a,end,b in top if a==b),default=1)
    if depth>=3:
        width=len(table.rows[0])
        if depth>=len(table.rows) or depth>width:return 0
        levels=[[] for _ in range(depth-1)]
        for r,a,end,b in table.spans:
            if r>=depth:continue
            if r==depth-1 or end>=depth or (a<b and end!=r):return 0
            if a<b:levels[r].append((a,b))
        if not all(levels):return 0
        for parents,children in zip(levels,levels[1:]):
            for a,b in children:
                if not any(left<=a<b<=right and b-a<right-left for left,right in parents):
                    return 0
        return depth
    if (len(table.rows)<3 or not any(a<b and end==0 for _,a,end,b in top)
            or any(r==1 or (r==0 and end>1) for r,_,end,_ in table.spans)):
        return 0
    return 2


def _annual_header(names):
    # Require a text stub and an ordered run of adjacent four-digit years.
    # A single numeric label or a row of measurements is insufficient.
    if len(names)<3 or not any(c.isalpha() for c in names[0]):
        return False
    if not all(re.fullmatch(r"(?:19|20)[0-9]{2}",s) for s in names[1:]):
        return False
    years=list(map(int,names[1:]))
    steps={b-a for a,b in zip(years,years[1:])}
    return steps in ({1},{-1})


def _signature(sections):
    if len(sections)!=1:
        return None
    table,_=sections[0]
    depth=_header_depth(table)
    if not depth:
        return None
    if depth>1:
        spans=tuple(sorted(s for s in table.spans if s[0]<depth))
        owners=covered(spans)
        # Validate years within each immediate parent, never across groups.
        annual=set()
        for r,a,end,b in spans:
            if r==end==depth-2 and a<b:
                leaves=[table.rows[depth-1][j][0].strip() for j in range(a,b+1)]
                if _annual_header([table.rows[r][a][0],*leaves]):
                    annual.update(range(a,b+1))
        labels=[]
        for col in range(len(table.rows[0])):
            parts=[]
            for r in range(depth):
                row,c=owners.get((r,col),(r,col))
                if row!=r:
                    continue
                value=" ".join(table.rows[row][c][0].split())
                year_leaf=row==depth-1 and col in annual
                if not value or ((row>0 or depth>=3) and not year_leaf
                                 and not any(ch.isalpha() for ch in value)):
                    return None
                parts.append(value)
            labels.append(tuple(parts))
        if len(set(labels))!=len(labels) or len(table.cuts)!=len(labels)-1:
            return None
        return tuple(labels),table.cuts,spans
    names=tuple(" ".join(text.split()) for text,_ in table.rows[0])
    if (len(names)<2 or len(set(names))!=len(names) or
            (any(not any(c.isalpha() for c in name) for name in names)
             and not _annual_header(names))):
        return None
    return names,table.cuts


def _match_header(key,other):
    if (not other or key[2:]!=other[2:] or len(key[0])!=len(other[0])
            or len(key[1])!=len(other[1]) or any(abs(a-b)>.025 for a,b in zip(key[1],other[1]))):
        return False
    if key[0]==other[0]:
        return True
    if len(key)>2 or _annual_header(key[0]):
        return False
    # One ambiguous I/l glyph only, with at least two unchanged columns.
    # Preserve each source header and expose the mismatch in the review copy.
    diffs=[(a,b) for a,b in zip(key[0],other[0]) if a!=b]
    if len(key[0])<3 or len(diffs)!=1:
        return False
    a,b=diffs[0]
    return len(a)==len(b)>=3 and [(x,y) for x,y in zip(a,b) if x!=y] in ([("I","l")],[("l","I")])


def reviewed_grids(book,grids):
    """Match against edited headers without changing the original OCR tables."""
    from dataclasses import replace
    result=[]
    for sheet,sections in zip(book.worksheets,grids,strict=True):
        reviewed=[]
        for table,offset in sections:
            depth=_header_depth(table)
            headers=[]
            for r,entries in enumerate(table.rows[:depth]):
                header=[]
                for j,(_,flag) in enumerate(entries,1):
                    value=sheet.cell(offset+2+r,j).value
                    header.append((str(value) if value is not None else "",flag))
                headers.append(header)
            reviewed.append((replace(table,rows=headers+table.rows[depth:]),offset))
        result.append(reviewed)
    return result


def _edge_signature(sections,last):
    if len(sections)<2:return _signature(sections)
    edge=sections[-1 if last else 0]
    others=sections[:-1] if last else sections[1:]
    table=edge[0]
    key=_signature([edge])
    if not key or not table.vertical or len(table.rows)<=_header_depth(table):return None
    top,bottom=table.vertical
    for other in others:
        bounds=other[0].vertical
        if not bounds or (bounds[1]>=top if last else bounds[0]<=bottom):return None
        # A second plausible match on this page makes the boundary ambiguous.
        if _match_header(key,_signature([other])):return None
    return key


def continuation_groups(grids,*,break_before=()):
    """Start a fresh match at each user-selected zero-based page index."""
    breaks=frozenset(break_before)
    first=0
    while first<len(grids):
        key=_edge_signature(grids[first],True)
        end=first+1
        while key and end<len(grids) and end not in breaks:
            other=_edge_signature(grids[end],False)
            if not _match_header(key,other):
                break
            if (len(grids[first])>1 or len(grids[end])>1) and key[0]!=other[0]:
                break
            end+=1
            if len(grids[end-1])>1:break
        if end-first>1:
            yield first,end
            if len(grids[end-1])>1:
                first=end-1
                continue
        first=end


_UNIT_ONLY = re.compile(
    r"(?P<unit>%|％|‰|千克|克|毫克|微克|纳克|升|毫升|微升|"
    r"(?:kg|g|mg|[µμu]g|ng|pg|[mµμun]?mol|[mµμu]?L|[mµμu]?l|IU|mIU|U|mmHg|cm|mm|m)"
    r"(?:\s*/\s*(?:kg|g|[dmµμu]?[Ll]|m[²2]|day|h|min)){0,2})"
)


_UNIT = re.compile(
    r"[<>≤≥≈~]?\s*[+\-−]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:[eE][+\-]?\d+)?\s*"
    + _UNIT_ONLY.pattern
)


def _quantity_unit(value,*,standalone=False):
    if not isinstance(value,str) or len(value)>96:return None
    text=value.strip()
    match=_UNIT.fullmatch(text)
    if not match and standalone:
        match=_UNIT_ONLY.fullmatch(text)
    if not match:return None
    unit="".join(match["unit"].split()).replace("µ","μ").replace("％","%")
    unit=re.sub(r"(?<![a-z])u(?=g|[Ll]|mol)","μ",unit)
    unit=re.sub(r"(?<![a-z])([dmμ]?)l\b",r"\1L",unit)
    return {"千克":"kg","克":"g","毫克":"mg","微克":"μg","纳克":"ng",
            "升":"L","毫升":"mL","微升":"μL"}.get(unit,unit.replace("/m2","/m²"))


def _unit_columns(table,depth,read):
    # Restrict bare symbols like m, U and g to explicit leaf headers.
    owners=covered(span for span in table.spans if span[0]<depth)
    result=set()
    for column in range(len(table.rows[0])):
        r,c=owners.get((depth-1,column),(depth-1,column))
        label=read(r,c)
        if isinstance(label,str) and label.strip().casefold() in {
                "单位","计量单位","剂量单位","检测单位","unit","units","unit of measure"}:
            result.add(column)
    return result


def _warn_scanned_units(table):
    depth=_header_depth(table)
    if not depth:return
    columns=_unit_columns(table,depth,lambda r,c:table.rows[r][c][0])
    for r in range(depth,len(table.rows)):
        for c in columns:
            value,_=table.rows[r][c]
            if not value.strip() or _quantity_unit(value,standalone=True):continue
            table.rows[r][c]=(value,True)
            prior=table.warnings.get((r,c),"")
            reason="单位未能自动核对，请对照原图。"
            if value.strip()=="Hg":
                reason+="请特别检查首字符是否为 µ。"
            table.warnings[r,c]=(prior+"\n"+reason).strip()


def _sheet_unit_columns(sheet,table,offset,depth):
    cols=_unit_columns(table,depth,lambda r,c:sheet.cell(offset+2+r,c+1).value)
    return {c+1 for c in cols}


def unit_conflicts(book,grids,first,end):
    """Compare explicit units in the current workbook, including manual corrections."""
    sources=book.worksheets
    columns={}
    for page in range(first,end):
        table,offset=grids[page][-1 if page==first else 0]
        depth=_header_depth(table)
        standalone=_sheet_unit_columns(sources[page],table,offset,depth)
        for i in range(depth,len(table.rows)):
            for col in range(1,len(table.rows[i])+1):
                unit=_quantity_unit(sources[page].cell(offset+2+i,col).value,
                                    standalone=col in standalone)
                if unit:
                    columns.setdefault(col,{}).setdefault(page,set()).add(unit)
    return {col:pages for col,pages in columns.items()
            if len({frozenset(units) for units in pages.values()})>1}


def continuation_sheets(book,grids,*,break_before=()):
    """Append review-only copies. Source sheets and row references stay intact."""
    from copy import copy
    from openpyxl.utils import get_column_letter, quote_sheetname
    from openpyxl.worksheet.hyperlink import Hyperlink
    sources=book.worksheets
    for first,end in continuation_groups(grids,break_before=break_before):
        if end-first>1:
            key=_signature(grids[first][-1:])
            sheet=book.create_sheet(f"疑似续表 {first+1}-{end}")
            conflicts=unit_conflicts(book,grids,first,end)
            depth=_header_depth(grids[first][-1][0])
            sheet.freeze_panes=f"B{depth+2}"
            sheet["A1"]="点击来源行返回原表，核对是否连续。黄色数值仍需复核。"
            sheet["A2"]="来源（页 / 行）"
            sheet.column_dimensions["A"].width=20
            row=2
            for page in range(first,end):
                section=len(grids[page])-1 if page==first else 0
                table,offset=grids[page][section]
                source=sources[page]
                standalone=_sheet_unit_columns(source,table,offset,depth) if conflicts else set()
                skip=depth if page!=first else 0
                if _signature([(table,offset)])[0]!=key[0]:
                    from openpyxl.styles import PatternFill
                    sheet["A1"]="表头有 I / l 字形差异，已保留差异行。请核对各页原表后使用。"
                    sheet.cell(row,1,f"第{page+1}页 / 表头待核")
                    for j,(text,_) in enumerate(table.rows[0],2):
                        header=sheet.cell(row,j,text)
                        header.data_type="s"
                        header.fill=PatternFill("solid",fgColor="FFE7A3")
                    row+=1
                start=row-skip
                for i in range(skip,len(table.rows)):
                    if i>=depth:
                        label=f"第{page+1}页"
                        if len(grids[page])>1:label+=f" 表{section+1}"
                        origin=sheet.cell(row,1,f"{label} / {offset+2+i}")
                        origin.hyperlink=Hyperlink(ref=origin.coordinate,
                            location=f"{quote_sheetname(source.title)}!A{offset+2+i}")
                        origin.style="Hyperlink"
                    for j in range(1,len(table.rows[i])+1):
                        src=source.cell(offset+2+i,j)
                        dst=sheet.cell(row,j+1)
                        dst.value=src.value
                        if src.value is not None:
                            dst.data_type="s"
                        dst._style=copy(src._style)
                        if src.comment:
                            dst.comment=copy(src.comment)
                        if i>=depth and j in conflicts and _quantity_unit(src.value,standalone=j in standalone):
                            from openpyxl.comments import Comment
                            from openpyxl.styles import PatternFill
                            previous=src.comment.text+"\n" if src.comment else ""
                            dst.comment=Comment(previous+"跨页单位不同，请核对各页原表。未换算数值。","FlowDeck")
                            if not src.fill.patternType:
                                dst.fill=PatternFill("solid",fgColor="FFE7A3")
                    row+=1
                for j in range(1,len(table.rows[0])+1):
                    col=sheet.column_dimensions[get_column_letter(j+1)]
                    col.width=max(col.width,source.column_dimensions[get_column_letter(j)].width)
                for r,a,b,c in table.spans:
                    if r<skip:
                        continue
                    sheet.merge_cells(start_row=start+r,start_column=a+2,end_row=start+b,end_column=c+2)
            if conflicts:
                from openpyxl.comments import Comment
                from openpyxl.styles import PatternFill
                details=[]
                for col,pages in conflicts.items():
                    labels=[f"第{p+1}页 {'、'.join(sorted(units))}" for p,units in pages.items()]
                    details.append(f"{get_column_letter(col+1)} 列  "+" · ".join(labels))
                sheet["A1"]="跨页单位不同，请核对。"+sheet["A1"].value
                sheet["A1"].comment=Comment("\n".join(details)[:32000],"FlowDeck")
                sheet["A1"].fill=PatternFill("solid",fgColor="FFD6CB")


def to_docx(doc,table):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    grid=doc.add_table(rows=len(table.rows),cols=len(table.rows[0]))
    grid.style="Table Grid"
    for r,a,end,b in table.spans:
        grid.cell(r,a).merge(grid.cell(end,b))
    for r,entries in enumerate(table.rows):
        row=grid.rows[r].cells
        for c,(value,flag) in enumerate(entries):
            if value or flag:
                cell=row[c]
                cell.text=value
                if flag:
                    shade=OxmlElement("w:shd")
                    shade.set(qn("w:fill"),"FFE7A3")
                    cell._tc.get_or_add_tcPr().append(shade)


def mark_warnings(sheet,warnings,start):
    from openpyxl.comments import Comment
    from openpyxl.styles import PatternFill
    for (r,c),message in warnings.items():
        cell=sheet.cell(start+r,c+1)
        cell.comment=Comment(message,"FlowDeck")
        cell.fill=PatternFill("solid",fgColor="FFD6CB")


def to_xlsx(sheet,table,start):
    mark_warnings(sheet,table.warnings,start)
    from openpyxl.styles import Border, Side, Alignment
    edge=Side(style="thin",color="B4C8D1")
    for row in sheet.iter_rows(min_row=start,max_row=start+len(table.rows)-1,min_col=1,
                               max_col=len(table.rows[0])):
        for cell in row:
            cell.border=Border(left=edge,right=edge,top=edge,bottom=edge)
            cell.alignment=Alignment(vertical="center",wrap_text=True)
    for r,a,end,b in table.spans:
        sheet.merge_cells(start_row=start+r,start_column=a+1,end_row=start+end,end_column=b+1)
