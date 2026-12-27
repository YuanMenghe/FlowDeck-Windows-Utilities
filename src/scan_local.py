"""Local OCR/export worker. All input and output paths point to staging."""
from dataclasses import dataclass
import io
import os
import importlib.util
import re
import shutil
import subprocess
import sys
import statistics
from pathlib import Path

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import scan_table

from file_formats import IMAGES, SCANS, DOCUMENTS
OUTPUTS = (".docx", ".md", ".xlsx", ".pptx")


class OCRUnavailable(RuntimeError):
    pass


def portable_ocr(root):
    folder = root/"ocr"
    if all((folder/name).is_file() for name in (
        "tesseract.exe","tessdata/chi_sim.traineddata","tessdata/eng.traineddata","tessdata/configs/tsv"
    )):
        return folder


def ocr_command():
    folder = portable_ocr(Path(__file__).resolve().parents[1])
    if folder:
        return [str(folder/"tesseract.exe"),"stdin","stdout","--tessdata-dir","tessdata"],folder
    paths=os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    exe=shutil.which("tesseract.exe",path=paths)
    if exe and Path(exe).is_absolute() and Path(exe).parent in map(Path,paths.split(os.pathsep)):
        return [exe,"stdin","stdout"],None
    return [],None


def recognize_tsv(data, language="chi_sim+eng"):
    cmd,folder = ocr_command()
    if not cmd:
        raise OCRUnavailable("请使用含 OCR 的便携包，或安装 Tesseract 中英文语言包。")
    env = os.environ.copy()
    env.pop("OCR_SPACE_API_KEY",None)
    if folder:
        env.pop("TESSDATA_PREFIX",None)
    return subprocess.run(cmd+["-l", language, "--psm", "6", "tsv"],
        cwd=folder, env=env, input=data, capture_output=True, timeout=40, check=True,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def requirements(ext):
    if ext != ".pdf" and ext not in IMAGES:
        return {}
    has = importlib.util.find_spec
    missing=[]
    if not has("PIL"):missing.append("Pillow")
    if ext==".pdf" and not has("pymupdf"):missing.append("PyMuPDF")
    if ext in IMAGES and not ocr_command()[0]:
        missing.append("Tesseract")
    libs=(("docx","python-docx"),(None,None),("openpyxl","openpyxl"),("pptx","python-pptx"))
    return {fmt:missing+([package] if lib and not has(lib) else [])
            for fmt,(lib,package) in zip(OUTPUTS,libs)}


def available(ext):
    return [fmt for fmt,missing in requirements(ext).items() if not missing]


@dataclass
class Word:
    x: float
    y: float
    w: float
    h: float
    text: str
    conf: float


def _clean(text):
    return "".join(c for c in text if c.isprintable()).strip()


def _ocr(image):
    data = io.BytesIO()
    image.save(data,format="PNG")
    result = recognize_tsv(data.getvalue())
    out = []
    for row in result.stdout.decode("utf-8","replace").splitlines():
        parts = row.split("\t",11)
        if len(parts)==12 and parts[0]=="5" and _clean(parts[11]):
            out.append(Word(*map(int, parts[6:10]),_clean(parts[11]),float(parts[10])))
    return out


def _score(words):
    useful = [w for w in words if any(c.isalnum() for c in w.text)]
    if not useful:
        return -1
    return sum((w.conf-30)*min(len(w.text),8) for w in useful) / len(useful)**0.65


def _small_table_ocr(image,grid):
    """Double small print in bounded strips. Only cut through clear dividers."""
    from PIL import Image
    width,height=image.size
    if width>4000 or height>8000:
        return None
    stride=2_500_000//width
    gray=image.convert("L")
    # Merged cells, side notes and other tables may cross a candidate cut.
    ink=gray.point(lambda v:255 if v<200 else 0).getprojection()[1]
    safe=[y for y in grid.ys if 1<y<height-1 and not any(ink[y-1:y+2])]
    cuts=[0]
    while height-cuts[-1]>stride:
        end=max((y for y in safe if cuts[-1]<y<=cuts[-1]+stride),default=0)
        if not end or len(cuts)>=8:
            return None
        cuts.append(end)
    cuts.append(height)
    out=[]
    for top,bottom in zip(cuts,cuts[1:]):
        crop=gray.crop((0,top,width,bottom))
        large=crop.resize((width*2,crop.height*2),Image.Resampling.BICUBIC)
        for word in _ocr(large):
            out.append(Word(word.x/2,top+word.y/2,word.w/2,word.h/2,word.text,word.conf))
        del large,crop
    return out or None


def _prefer_preview(preview, full):
    if not preview or not full or min(word.conf for word in preview)<80:
        return False
    if min(word.conf for word in full)>=72:
        return False
    preview_text=" ".join(word.text for word in preview)
    full_text=" ".join(word.text for word in full)
    length=len("".join(full_text.split()))
    if not length or length!=len("".join(preview_text.split())):
        return False
    numbers=r"[+\-−]?\d[\d.,/%％]*"
    if re.findall(numbers,preview_text)!=re.findall(numbers,full_text):
        return False

    def score(words):
        return sum(word.conf*len("".join(word.text.split())) for word in words)/length

    return score(preview)>=score(full)+3


def orient(image, preview_image=None,regions=()):
    """Respect EXIF first, then compare four right-angle rotations on a thumbnail."""
    original = preview_image if preview_image is not None else image
    preview = original.copy()
    preview.thumbnail((1400,1400))
    best, turn = None, 0
    for angle in (0,90,270,180):
        words = _ocr(preview.rotate(angle,expand=True))
        if best is None or _score(words)>_score(best):
            best, turn = words, angle
        if angle == 0 and len(words)>=4 and statistics.median(w.conf for w in words)>88:
            break
    if turn:
        image = image.rotate(turn,expand=True)
        if regions:
            regions=scan_table.detect_all(image)
    full=original.rotate(turn,expand=True) if turn else original
    if regions:
        grid=max(regions,key=lambda g:len(g.ys))
        if len(grid.ys)>=25 and statistics.median(b-a for a,b in zip(grid.ys,grid.ys[1:]))<=30:
            enlarged=_small_table_ocr(full,grid)
            if enlarged:
                return image,enlarged
    longest=max(image.size)
    if longest<=1400:
        return image,best
    words=_ocr(full)
    if longest<=1600 and not regions and _prefer_preview(best,words):
        # These boxes were measured on the orientation thumbnail, not the page.
        pw,ph=preview.size if turn in (0,180) else preview.size[::-1]
        sx,sy=full.width/pw,full.height/ph
        words=[Word(w.x*sx,w.y*sy,w.w*sx,w.h*sy,w.text,w.conf) for w in best]
    return image,words


def _native(page):
    from pymupdf import Rect

    words = []
    for item in page.get_text("words",sort=True):
        x,y,r,b = item[:4]
        text = _clean(item[4])
        if text and "�" not in text and r>x and b>y:
            words.append(Word(x,y,r-x,b-y,text,100))
    if not words:
        return words
    short_text=sum(len(w.text) for w in words)<30
    bounds=page.rect*page.derotation_matrix
    for info in page.get_image_info():
        image=Rect(info["bbox"]) & bounds
        coverage=image.get_area()/bounds.get_area()
        # A separate header, footer or watermark cannot substitute for the scan.
        if short_text and coverage>.4:
            return []
        if coverage<=.6:
            continue
        inside=[w for w in words if image.x0<=w.x+w.w/2<=image.x1
                and image.y0<=w.y+w.h/2<=image.y1]
        if not inside or max(w.y+w.h for w in inside)-min(w.y for w in inside)<image.height*.2:
            return []
    return words


def _pages(source, work, prefer_word, tables=False,*,new_tables=(),originals=None):
    from PIL import Image,ImageOps
    if source.suffix==".pdf":
        import pymupdf
        with pymupdf.open(str(source)) as pdf:
            if pdf.needs_pass or not 1<=len(pdf)<=150:
                raise ValueError("请使用未加密且不超过 150 页的 PDF")
            table_pages(new_tables,len(pdf))
            def ruled(page):
                scale=min(2,1600/max(1,page.rect.width,page.rect.height))
                pix=page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),colorspace=pymupdf.csGRAY,alpha=False)
                return bool(scan_table.detect_all(Image.frombytes("L",(pix.width,pix.height),pix.samples)))
            if (prefer_word and all(_native(page) for page in pdf)
                    and not (tables and any(ruled(page) for page in pdf))):
                (work/"word.flag").touch()
                return
            for i,page in enumerate(pdf,1):
                words = _native(page)
                zoom = min(2.8,3000/max(1,page.rect.width,page.rect.height))
                px = page.get_pixmap(matrix=pymupdf.Matrix(zoom,zoom), alpha=False, colorspace=pymupdf.csRGB)
                image = Image.frombytes("RGB",(px.width,px.height),px.samples)
                if originals is not None:
                    image.save(originals/f"page-{i:03d}.png")
                if tables and words:
                    matrix=page.rotation_matrix*pymupdf.Matrix(zoom,zoom)
                    for word in words:
                        rect=pymupdf.Rect(word.x,word.y,word.x+word.w,word.y+word.h)*matrix
                        word.x,word.y,word.w,word.h=rect.x0,rect.y0,rect.width,rect.height
                yield image,words
    else:
        with Image.open(source) as im:
            count = im.n_frames if im.format=="TIFF" else 1
            if count > 150:
                raise ValueError("请将 TIFF 拆到每份 150 页以内")
            table_pages(new_tables,count)
            for i in range(count):
                im.seek(i)
                if im.width*im.height>32_000_000:
                    raise ValueError("图片超过 3200 万像素")
                image = ImageOps.exif_transpose(im)
                if originals is not None:
                    # Render the visible page once before OCR downsizing. Do not
                    # forward EXIF, source comments or invisible RGB channels.
                    if image.mode != "RGB" or "transparency" in image.info:
                        rgba=image.convert("RGBA")
                        image=Image.new("RGB",rgba.size,"white")
                        image.paste(rgba,mask=rgba.getchannel("A"))
                        del rgba
                    image.info.clear()
                    image.save(originals/f"page-{i+1:03d}.png")
                    image.thumbnail((3000,3000))
                    yield image,[]
                    del image
                    continue
                image=image.convert("RGBA")
                image.thumbnail((3000,3000))
                white=Image.new("RGB",image.size,"white")
                white.paste(image,mask=image.getchannel("A"))
                yield white,[]


def reading_order(lines, height):
    """Split sustained prose columns, keeping spanning headings and tables in place."""
    if len(lines)<3:
        return lines
    left=min(row[0][0].x for row in lines)
    right=max(row[-1][-1].x+row[-1][-1].w for row in lines)
    width=right-left
    def prose(part):
        text="".join(w.text for w in part)
        return (sum(c.isalpha() for c in text)>=7 and
                sum(c.isdigit() for c in text)<=len(text)*.35)
    def side(part,mid):
        if part[-1].x+part[-1].w<=mid:return 0
        if part[0].x>=mid:return 1
        return -1
    best=[]
    for fraction in (.50,.45,.55,.40,.60,.35,.65):
        mid=left+width*fraction
        groups=[]
        pair=[[],[]]
        def flush():
            a,b=pair
            if min(len(a),len(b))>=3:
                # Require substantial vertical overlap and substantial prose in both columns.
                start=max(a[0][0].y,b[0][0].y)
                end=min(a[-1][0].y,b[-1][0].y)
                if end-start>=height*1.5 and all(
                    sum(map(prose,col))>=max(2,len(col)*.55) and
                    max(p[-1].x+p[-1].w-p[0].x for p in col)>=width*.19
                    for col in pair):
                    groups.append((begin,idx,a+b))
        begin=0
        for idx,row in enumerate(lines):
            sides=[side(p,mid) for p in row]
            if sides not in ([0],[1],[0,1]):
                flush()
                pair=[[],[]]
                begin=idx+1
            else:
                for part,s in zip(row,sides):
                    pair[s].append(part)
        idx=len(lines)
        flush()
        if sum(len(parts) for _,_,parts in groups)>sum(len(parts) for _,_,parts in best):
            best=groups
    if not best:return lines
    out=[]
    cursor=0
    for start,end,parts in best:
        out.extend(lines[cursor:start])
        out.extend([p] for p in parts)
        cursor=end
    return out+lines[cursor:]


def _sparse_columns(pieces,height,column):
    """Bracket single-value rows by two nearby rows with shared columns."""
    def right(part):
        return part[-1].x+part[-1].w
    def center(i):
        w=pieces[i][0][0]
        return w.y+w.h/2
    previous=None
    result={}
    for end,line in enumerate(pieces):
        if len(line)<2:continue
        start,previous=previous,end
        if start is None or end==start+1:continue
        if any(center(i)-center(i-1)>height*6 for i in range(start+1,end+1)):
            continue
        above={column(p):p for p in pieces[start]}
        below={column(p):p for p in line}
        common=above.keys() & below.keys()
        for i in range(start+1,end):
            part=pieces[i][0]
            numeric=any(c.isdigit() for w in part for c in w.text)
            if not numeric and end!=start+2:continue
            matches=[]
            for col in common:
                refs=(above[col],below[col])
                if (all(abs(p[0].x-part[0].x)<height*.75 for p in refs)
                        or numeric and all(abs(right(p)-right(part))<height*.45 for p in refs)):
                    matches.append(col)
            if len(common)>=2 and len(matches)==1:
                result[i]=matches[0]
            elif numeric:
                result[i]=None
    return result


def cells(words, scanned, *, reading=False, boxes=None, offset=0, image=None, warnings=None):
    """Cluster row centres and infer column starts from conspicuous gaps."""
    if not words:
        return [[("未识别出文字，请对照原图",True)]]
    height = max(1,statistics.median(w.h for w in words))
    rows=[]
    for w in sorted(words,key=lambda x:x.y+x.h/2):
        if not rows or abs((w.y+w.h/2) - (rows[-1][0].y+rows[-1][0].h/2))>.65*height:
            rows.append([])
        rows[-1].append(w)
    pieces=[]
    anchors=[]
    for row in rows:
        parts=[]
        last=0
        for w in sorted(row,key=lambda v:v.x):
            if not parts or w.x-last>height*1.45:
                parts.append([])
            parts[-1].append(w)
            last=w.x+w.w
        pieces.append(parts)
        if len(parts)>1:
            for part in parts:
                if not any(abs(x-part[0].x)<height*1.6 for x in anchors):
                    anchors.append(part[0].x)
    if reading:
        pieces=reading_order(pieces,height)
    anchors.sort()
    def column(part):
        return min(range(len(anchors)),key=lambda i:abs(anchors[i]-part[0].x))
    sparse=_sparse_columns(pieces,height,column) if not reading and anchors else {}
    out=[]
    for index,parts in enumerate(pieces):
        row=[]
        for part in parts:
            position=column(part) if len(parts)>1 else sparse.get(index,0)
            col=position if position is not None else 0
            while len(row)<col:
                row.append(("",False))
            value=" ".join(w.text for w in part)
            value=re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])","",value)
            uncertain=scanned and (any(w.conf<75 for w in part) or any(c.isdigit() for c in value))
            if position is None:
                uncertain=True
            if warnings is not None:
                reason=scan_table.numeric_warning(image,part,value) if scanned and image is not None else ""
                if position is None:
                    reason="列位置不确定，暂列在首列，请对照原图。"+reason
                if reason:
                    warnings[offset+len(out),len(row)]=reason
            if boxes is not None:
                boxes[offset+len(out),len(row)]=(min(w.x for w in part),min(w.y for w in part),
                    max(w.x+w.w for w in part),max(w.y+w.h for w in part))
            row.append((value,uncertain))
        out.append(row)
    return out


def _plain(rows):
    return ["    ".join(text+(" ⚑" if mark else "") for text,mark in row) for row in rows]


def _layout(im,words,scanned,regions,*,reading=False,boxes=None,warnings=None):
    def loose(items,offset=0):
        return cells(items,scanned,reading=reading,boxes=boxes,offset=offset,image=im,warnings=warnings)
    if not regions:
        return loose(words),[],[]
    buckets=[[] for _ in regions]
    outside=[]
    for word in words:
        x,y=word.x+word.w/2,word.y+word.h/2
        for grid,bucket in zip(regions,buckets):
            if grid.xs[0]<=x<grid.xs[-1] and grid.ys[0]<=y<grid.ys[-1]:
                bucket.append(word)
                break
        else:
            outside.append(word)
    gray=im.convert("L")
    rows,sections,locations=[],[],[]
    for grid,bucket in zip(regions,buckets):
        table=scan_table.assemble(grid,bucket,scanned,gray)
        if not table:
            outside.extend(bucket)
            continue
        preceding=[w for w in outside if w.y+w.h/2<grid.ys[0]]
        outside=[w for w in outside if w.y+w.h/2>=grid.ys[0]]
        if preceding:
            rows.extend(loose(preceding,len(rows)))
        elif sections:
            rows.append([("",False)])
        locations.append((len(rows)+2,grid))
        if boxes is not None:
            spans={(r,c):(b,d) for r,c,b,d in table.spans}
            covered=scan_table.covered(table.spans)
            for r,line in enumerate(table.rows):
                for c,_ in enumerate(line):
                    if (r,c) not in covered:
                        bottom,right=spans.get((r,c),(r,c))
                        boxes[len(rows)+r,c]=(grid.xs[c],grid.ys[r],grid.xs[right+1],grid.ys[bottom+1])
        sections.append((table,len(rows)))
        rows.extend(table.rows)
    if outside:
        rows.extend(loose(outside,len(rows)))
    return rows,sections,locations


class TablePageError(ValueError):
    pass


def table_pages(pages,count=150):
    """One-based new-table pages. None means original sheets only."""
    if pages is None:return None
    if not isinstance(pages,(list,tuple)) or any(type(n) is not int or not 2<=n<=count for n in pages):
        raise TablePageError("另起表页码须从 2 开始，且不能超过文档页数。")
    return tuple(sorted(set(pages)))


def extract(source, target, prefer_word=False, *, capture=None, review=None,layout=None,new_tables=(),ocr_failures=None):
    work = target.parent
    pages=[]
    images=work/"images"
    if capture is None:
        images.mkdir(exist_ok=True)
    elif target.suffix!=".xlsx":
        raise ValueError("截图提表仅支持 Excel")
    tables=target.suffix in (".docx",".xlsx",".html",".epub")
    grids=[]
    loose_warnings=[]
    coordinates=[]
    originals=images if target.suffix==".md" else None
    inputs=_pages(source,work,prefer_word,tables,new_tables=new_tables,originals=originals) if capture is None else [(capture,[])]
    for i,(im,words) in enumerate(inputs,1):
        scanned=not words
        regions=scan_table.detect_all(im) if tables else []
        correction=0
        ocr_error=None
        if scanned:
            source_image=im
            if tables and not regions:
                im,regions,correction=scan_table.deskew(im)
            preview=im.copy() if regions else None
            for grid in regions:
                scan_table.erase(preview,grid,inplace=True)
            original=im
            try:
                im,words=orient(im,preview,regions)
            except (OCRUnavailable, subprocess.SubprocessError, FileNotFoundError, PermissionError) as exc:
                if capture is not None or target.suffix==".xlsx":
                    raise
                im,regions,correction=source_image,[],0
                ocr_error="OCR 超时" if isinstance(exc,subprocess.TimeoutExpired) else "OCR 无法完成"
            if tables and im is not original and ocr_error is None:
                regions=scan_table.detect_all(im)
            del preview,original,source_image
        review_page=capture is None and review is not None and target.suffix==".xlsx"
        boxes={} if target.suffix==".html" or (review is not None and target.suffix==".xlsx") else None
        warnings={} if target.suffix==".xlsx" else None
        loose_warnings.append(warnings)
        rows,sections,locations=_layout(im,words,scanned,regions,reading=target.suffix!=".xlsx",
                                       boxes=boxes,warnings=warnings)
        if target.suffix==".html":
            coordinates.append((im.size,boxes))
        if capture is not None and review is not None:
            review.update(image=im,locations=locations,boxes=boxes)
        grids.append(sections)
        path=images/f"page-{i:03d}.png"
        if capture is None:
            if originals is None:
                if review_page:
                    review.setdefault("pages",[]).append(dict(path=path,locations=locations,boxes=boxes,original={}))
                elif target.suffix!=".md":
                    im.thumbnail((1800,1800))
                im.info.clear()
                im.save(path)
        elif not words:
            raise ValueError("没有识别到文字，请框选更清晰的表格。")
        label=f"第 {i} 页 · "+("OCR · ⚑ 数值或识别不确定，请核对" if scanned else "文本层")
        if sections:
            label=f"第 {i} 页 · "+("OCR" if scanned else "文本层")+f" · {len(sections)} 张表格 · 黄色为待核对项（含疑似漏识空格）"
            if correction:
                label+=f" · 纠偏 {correction:+.1f}°"
        if target.suffix==".xlsx" and (warnings or any(table.warnings for table,_ in sections)):
            label+=" · 浅红格请优先核对符号或列位置，详见批注"
        if ocr_error:
            label=f"第 {i} 页 · {ocr_error}，已保留原图"
            if ocr_failures is not None:
                ocr_failures.append(i)
            # Keep one page in the slide deck even when no OCR rows are available.
            rows=[[("请查看本页原图",True)]] if target.suffix==".pptx" else []
        elif not words:
            label=f"第 {i} 页 · OCR 未识别出文字，请查看原图"
            # The page marker already states this. A second placeholder in the
            # Word body would be mistaken for actual source text by translators.
            if target.suffix==".docx" and not sections:
                rows=[]
        pages.append((label,path,rows))
    if not pages:
        return
    if target.suffix in (".html",".epub"):
        import scan_reader
        if target.suffix==".html":
            scan_reader.html(target,pages,grids,coordinates)
        else:
            scan_reader.epub(target,pages,grids)
    elif target.suffix==".md":
        chunks=[]
        for label,path,rows in pages:
            # A code block prevents untrusted captured text becoming Markdown links or HTML.
            text="\n".join("    "+line for line in _plain(rows))
            chunks.append(f"## {label}\n\n{text}\n\n![原页](images/{path.name})")
        target.write_text("\n\n".join(chunks),encoding="utf-8")
    elif target.suffix==".docx":
        from docx import Document
        from docx.shared import Mm
        from docx.enum.style import WD_STYLE_TYPE
        doc=Document()
        width=88.9
        if layout is not None:
            import word_layout
            width=word_layout.apply(doc,layout)
        marker=doc.styles.add_style("FlowDeckPageLabel",WD_STYLE_TYPE.CHARACTER)
        for i,(label,path,rows) in enumerate(pages):
            if i:
                doc.add_page_break()
            doc.add_heading(level=2).add_run(label,style=marker)
            cursor=0
            for table,offset in grids[i]:
                for line in _plain(rows[cursor:offset]):
                    doc.add_paragraph(line)
                scan_table.to_docx(doc,table)
                cursor=offset+len(table.rows)
            for line in _plain(rows[cursor:]):
                doc.add_paragraph(line)
            doc.add_picture(str(path),width=Mm(width))
        doc.save(target)
    elif target.suffix==".xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import PatternFill,Font
        from openpyxl.utils import get_column_letter
        book=Workbook()
        book.remove(book.active)
        amber=PatternFill("solid",fgColor="FFE7A3")
        for i,(label,path,rows) in enumerate(pages,1):
            sh=book.create_sheet(f"第{i}页")
            sh.freeze_panes="A2"
            sh["A1"]=label.replace("⚑","黄色标记")
            sh["A1"].font=Font(bold=True,color="215A64")
            for r,row in enumerate(rows,2):
                for c,(text,mark) in enumerate(row,1):
                    if not text and not mark:
                        continue
                    cell=sh.cell(r,c,text or None)
                    cell.data_type="s"
                    if mark:
                        cell.fill=amber
                    key=get_column_letter(c)
                    sh.column_dimensions[key].width=max(sh.column_dimensions[key].width,min(70,2*len(text)+3))
            scan_table.mark_warnings(sh,loose_warnings[i-1],2)
            for table,offset in grids[i-1]:
                scan_table.to_xlsx(sh,table,2+offset)
        if capture is not None or review is not None:
            if capture is None:
                review["grids"]=grids
            return book
        starts=table_pages(new_tables,len(grids))
        if len(grids)>1 and starts is not None:
            scan_table.continuation_sheets(book,grids,break_before=(n-1 for n in starts))
        book.save(target)
    elif target.suffix==".pptx":
        from pptx import Presentation
        from pptx.util import Inches,Pt
        from pptx.dml.color import RGBColor
        from PIL import Image
        deck=Presentation()
        deck.slide_width,deck.slide_height=Inches(13.33),Inches(7.5)
        for label,path,rows in pages:
            lines=[]
            for line in _plain(rows):
                lines.extend(line[i:i+22] for i in range(0,len(line),22))
            for n in range(0,len(lines),15):
                slide=deck.slides.add_slide(deck.slide_layouts[6])
                def box(x,y,w,h,text,size):
                    shape=slide.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
                    shape.text_frame.word_wrap=True
                    shape.text=text
                    for p in shape.text_frame.paragraphs:
                        p.font.size=Pt(size)
                        p.font.color.rgb=RGBColor.from_string("1A4755")
                        p.line_spacing=Pt(size+6)
                        p.space_after=Pt(0)
                box(.35,.18,12.6,.52,label,19)
                with Image.open(path) as image:
                    scale=min(5.75/image.width,6.1/image.height)
                    slide.shapes.add_picture(str(path),Inches(.4),Inches(.95),Inches(image.width*scale))
                box(6.4,.9,6.65,6.25,"\n".join(lines[n:n+15]),17)
        deck.save(target)
    else:
        raise ValueError("不支持的输出格式")


if __name__=="__main__":
    import json
    layout=json.loads(Path("layout.json").read_text(encoding="utf-8")) if sys.argv[3]=="layout" else None
    starts=json.loads(sys.argv[4]) if sys.argv[3]=="tables" else ()
    failures=[]
    try:
        extract(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3]=="word",
                layout=layout,new_tables=starts,ocr_failures=failures)
    except TablePageError:
        sys.exit(33)
    if failures:
        Path("ocr-review.json").write_text(json.dumps(failures),encoding="utf8")
