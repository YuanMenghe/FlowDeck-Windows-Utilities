"""PPTX/XLSX part selection and conservative layout estimates. No Office automation."""
import math
from copy import deepcopy
import posixpath
import re
import unicodedata
from collections import defaultdict
from lxml import etree

P = '{http://schemas.openxmlformats.org/presentationml/2006/main}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
X = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
YES = ('1','true','on')


def _xml(package, name):
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
    root = etree.fromstring(package.read(name), parser=parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError('doctype')
    return root


def _ordered(package, source, tag, pattern, *, only_sheets=None,validation_only=False):
    folder, base = posixpath.split(source)
    root = _xml(package, source)
    rels = _xml(package, folder+'/_rels/'+base+'.rels')
    targets = {r.get('Id'):posixpath.normpath(posixpath.join(folder, r.get('Target'))).lstrip('/')
               for r in rels if r.get('TargetMode')!='External' and r.get('Target')}
    for n, ref in enumerate(root.iter(tag),1):
        if only_sheets is not None and ref.get('name','').casefold() not in only_sheets:
            continue
        name = targets.get(ref.get(REL), '')
        if re.fullmatch(pattern, name):
            if validation_only:
                with package.open(name) as stream:
                    tail=b''
                    for chunk in iter(lambda:stream.read(65536),b''):
                        if b'dataValidation' in tail+chunk or b'\x00' in chunk:break
                        tail=chunk[-14:]
                    else:continue
            yield n, ref, name, _xml(package,name)


def _eligible(nodes):
    return [node for node in nodes if node.text and any(c.isalpha() for c in node.text)]


def _width(text):
    return sum(2 if unicodedata.east_asian_width(c) in ('W','F') else 1 for c in text)


def _slide_grid(table):
    """Map visible anchors to their full cell rectangles. Reject ambiguous merges."""
    cols=table.findall(A+'tblGrid/'+A+'gridCol')
    rows=table.findall(A+'tr')
    grid=[row.findall(A+'tc') for row in rows]
    if not cols or any(len(row)!=len(cols) for row in grid):
        return None
    widths=[int(col.get("w","0")) for col in cols]
    heights=[int(row.get("h","0")) for row in rows]
    anchors={}
    covered=set()
    for r,row in enumerate(grid):
        for c,cell in enumerate(row):
            if cell in covered:continue
            nr=int(cell.get("rowSpan","1"))
            nc=int(cell.get("gridSpan","1"))
            if nr<1 or nc<1 or r+nr>len(rows) or c+nc>len(cols):return None
            for y in range(r,r+nr):
                for x in range(c,c+nc):
                    part=grid[y][x]
                    if (part in covered or (part.get("hMerge") in YES)!=(x>c)
                            or (part.get("vMerge") in YES)!=(y>r)):
                        return None
                    if part is not cell:covered.add(part)
            w=sum(widths[c:c+nc])
            h=sum(heights[r:r+nr])
            anchors[cell]=(r+1,c+1,(w,h))
    return anchors


def _space(body,cell_size=None):
    """Usable width/height in points, or None for inherited/rotated geometry."""
    parent=body.getparent()
    pr=body.find(A+'bodyPr')
    if pr is not None and (pr.get('vert','horz')!='horz' or int(pr.get('rot','0')) or
                           int(pr.get('numCol','1'))!=1 or pr.find(A+'normAutofit') is not None):
        return None
    wrap=pr is None or pr.get('wrap')!='none'
    if parent.tag==A+'tc':
        if not cell_size or min(cell_size)<=0:return None
        width,height=cell_size
        cell=parent.find(A+'tcPr')
        props=cell.attrib if cell is not None else {}
        if props.get('vert','horz')!='horz':return None
        side=['marL','marR','marT','marB']
    else:
        ext=parent.find(P+'spPr/'+A+'xfrm/'+A+'ext')
        if ext is None or any(node.tag==P+'grpSp' for node in parent.iterancestors()):
            return None
        width,height=float(ext.get('cx','0')),float(ext.get('cy','0'))
        props=pr.attrib if pr is not None else {}
        side=['lIns','rIns','tIns','bIns']
    l,r,t,b=[float(props.get(key,d)) for key,d in zip(side,(91440,91440,45720,45720))]
    return max(1,(width-l-r)/12700),max(1,(height-t-b)/12700),wrap


def _spacing(paragraph,name):
    node=paragraph.find(A+'pPr/'+A+name)
    if node is not None:
        points=node.find(A+'spcPts')
        if points is not None:return (0,max(0,int(points.get("val","0")))/100)
        percent=node.find(A+'spcPct')
        if percent is not None:return (max(0,int(percent.get("val","0")))/100000,0)
    return (1 if name=="lnSpc" else 0,0)


def _fit(body,before,cell_size=None,bilingual_breaks=(),fixed_runs=()):
    # Use widths derived from runs, not a single maximum font. Preserve font
    # families, colors, hyperlinks, bold/italic and inter-run size ratios.
    current=sum(_width(t.text or '') for t in body.iter(A+'t'))
    space=_space(body,cell_size)
    if not space:
        return "尺寸或自动适应设置由模板控制，请检查换行" if current>before*1.15 else ""
    width,height,wrap=space
    lines=[]
    runs=[]
    paragraphs=body.findall(A+'p')
    for p in paragraphs:
        spacing=_spacing(p,"lnSpc")
        start=_spacing(p,"spcBef")
        end=_spacing(p,"spcAft")
        default=p.find(A+'pPr/'+A+'defRPr')
        default_size=int(default.get("sz","1800")) if default is not None else 1800
        parts=[]
        for run in p:
            if run.tag==A+'br':
                lines.append((parts,spacing,start,(0,0)))
                start=(0,0)
                parts=[]
            if run.tag not in (A+'r',A+'fld'):
                continue
            props=run.find(A+'rPr')
            pt=int(props.get("sz",default_size)) if props is not None else default_size
            text=run.findtext(A+'t') or ""
            if not text:
                continue
            weight=0.57 if props is not None and props.get("b") in YES else 0.54
            # Transparent text still takes up space. Do not resize it.
            parts.append((_width(text)*weight,pt,run in fixed_runs))
            if run not in fixed_runs:
                runs.append((run,pt))
        lines.append((parts,spacing,start,end))
    def scaled(pt,ratio):
        # Half-point steps, with a 10 pt floor. Never enlarge small labels.
        if ratio==1:
            return pt
        return min(pt,max(1000,math.floor(pt*ratio/50)*50))
    def fits(ratio,*,single=False):
        used=0
        for parts,(multiple,fixed),start,end in lines:
            span=sum(count*scaled(pt,1 if locked else ratio)/100 for count,pt,locked in parts)
            if (single or not wrap) and span>width:
                return False
            rows=max(1,math.ceil(span/width))
            natural=max((scaled(pt,1 if locked else ratio)/100 for _,pt,locked in parts),default=18)*1.23
            advance=fixed+natural*multiple
            used+=natural+(rows-1)*advance
            used+=sum(pct*natural+pts for pct,pts in (start,end))
        return used<=height
    if not runs or fits(1.0):
        return ""
    if current<=before or body.find('.//'+A+'fld') is not None:
        return "可能溢出，请核对字号和换行"
    # Retain stacked pairs when possible. Only replace the breaks we inserted,
    # never an author's existing line break, paragraph or text run.
    inline=False
    if (bilingual_breaks and len(bilingual_breaks)==len(paragraphs)
            and len(lines)==2*len(paragraphs) and not fits(0)):
        plain=True
        for para,br in zip(paragraphs,bilingual_breaks):
            pp=para.find(A+'pPr')
            if br.getparent() is not para or (pp is not None and
                    (any(pp.get(k,'0')!='0' for k in ('lvl','marL','marR','indent'))
                     or any(c.tag in (A+'buChar',A+'buAutoNum',A+'buBlip') for c in pp))):
                plain=False
                break
        if plain and not any('\t' in (r.findtext(A+'t') or '') for r,_ in runs):
            separator='  ·  '
            pt=min(size for _,size in runs)
            stacked=lines
            gap=(_width(separator)*0.57,pt,False)
            lines=[(first[0]+[gap]+second[0],first[1],first[2],second[3])
                   for first,second in zip(stacked[::2],stacked[1::2])]
            # Leave some horizontal room for font substitution and word spacing.
            width*=0.90
            if fits(0,single=True):
                for para,br in zip(paragraphs,bilingual_breaks):
                    sep=etree.Element(A+'r')
                    first_run=para.find(A+'r')
                    style=first_run.find(A+'rPr') if first_run is not None else None
                    props=deepcopy(style) if style is not None else etree.Element(A+'rPr')
                    for node in list(props):
                        if node.tag in (A+'hlinkClick',A+'hlinkMouseOver'):props.remove(node)
                    props.set('sz',str(pt))
                    sep.append(props)
                    etree.SubElement(sep,A+'t').text=separator
                    para.replace(br,sep)
                    runs.append((sep,pt))
                inline=True
            else:
                lines=stacked
                width=space[0]
    # A coarse search avoids expanding the translated text box or clipping.
    ratio=next((i/100 for i in range(100,0,-1) if fits(i/100,single=inline)),0)
    changed=False
    for run,pt in runs:
        size=scaled(pt,ratio)
        if size<pt:
            props=run.find(A+'rPr')
            if props is None:
                props=etree.Element(A+'rPr')
                run.insert(0,props)
            props.set('sz',str(size))
            changed=True
    note=("已改为同行对照，" if inline else "")+("已缩小字号，" if changed else "")
    return note+("仍可能溢出，请缩短译文或增大文本区域" if not ratio else "请核对实际换行和图文位置")


def _invisible_runs(body, paragraph):
    # Resolve direct text fills before local paragraph and list defaults.
    # Shape background fills have no bearing on text visibility.
    pp=paragraph.find(A+'pPr')
    level=int(pp.get('lvl','0')) if pp is not None else 0
    defaults=[paragraph.find(A+'pPr/'+A+'defRPr')]
    for slot in (f'lvl{level+1}pPr','defPPr'):
        defaults.append(body.find(A+'lstStyle/'+A+slot+'/'+A+'defRPr'))
    hidden=set()
    for run in paragraph.findall(A+'r'):
        for props in (run.find(A+'rPr'),*defaults):
            if props is None:continue
            if props.find(A+'noFill') is not None:
                hidden.add(run)
                break
            solid=props.find(A+'solidFill')
            if solid is not None:
                if any(re.fullmatch(r'0+(?:[.]0+)?%?',v.get('val',''))
                       for v in solid.iter(A+'alpha',A+'alphaMod')):
                    hidden.add(run)
                break
            if any(props.find(A+kind) is not None for kind in ('gradFill','blipFill','pattFill','grpFill')):
                break
    return hidden


def _selection_label(body):
    # Use only the visible object's selection-pane name. Never quote slide text,
    # notes, alternative descriptions or the contents of hidden runs.
    for node in body.iterancestors():
        if node.tag not in (P+'sp',P+'graphicFrame'):
            continue
        meta=node.find('./*/'+P+'cNvPr')
        if meta is None:return ''
        name=' '.join(meta.get('name','').split())
        name=''.join(c for c in name if c.isprintable())
        if len(name)>64:name=name[:63]+'…'
        return ' · 选择窗格「'+name+'」' if name else ''
    return ''


def slides(package,bilingual=False):
    parts, groups, checks, warnings = {}, [], [], []
    originals=[]
    for n, _, name, root in _ordered(package,'ppt/presentation.xml',P+'sldId',r'ppt/slides/slide\d+\.xml'):
        if root.get('show') in ('0','false','off'):
            warnings.append(f'第 {n} 页已隐藏，跳过翻译')
            continue
        tables={table:number for number,table in enumerate(root.iter(A+'tbl'),1)}
        grids={}
        for i, body in enumerate(root.iter(P+'txBody',A+'txBody'),1):
            if any(a.tag in (P+'sp',P+'grpSp',P+'graphicFrame') and
                   any(v.get('hidden') in YES for v in a.findall('./*/'+P+'cNvPr'))
                   for a in body.iterancestors()):
                continue
            where=f'第 {n} 页第 {i} 个文本区域'
            size=None
            cell=body.getparent()
            if cell.tag==A+'tc':
                table=cell.getparent().getparent()
                if table not in tables:continue
                label=f'第 {n} 页第 {tables[table]} 个表格'
                if table not in grids:
                    try:
                        grids[table]=_slide_grid(table)
                    except ValueError:
                        grids[table]=None
                    if grids[table] is None:
                        warnings.append(label+'合并关系无法确认，保留该表原文')
                grid=grids[table]
                if grid is None:continue
                if cell not in grid:
                    if any(t.text for t in body.iter(A+'t')):
                        warnings.append(label+'合并区域内含隐藏文字，已跳过该处')
                    continue
                row,col,size=grid[cell]
                where=label+f'第 {row} 行第 {col} 列'
            start = len(groups)
            masked=set()
            for p in body.findall(A+'p'):
                hidden=_invisible_runs(body,p)
                masked.update(hidden)
                fields = _eligible(t for t in p.findall(A+'r/'+A+'t') if t.getparent() not in hidden)
                if fields:
                    if bilingual:
                        if any(child.tag not in (A+'pPr',A+'r',A+'br',A+'endParaRPr') for child in p):
                            warnings.append(where+'含动态字段，保留原段落')
                            continue
                        originals.append((p,[deepcopy(child) for child in p
                                             if child.tag in (A+'r',A+'br') and child not in hidden],hidden))
                    groups.append(fields)
            if masked:
                warnings.append(where+'含透明或无填充文字，已跳过相关文字，原文件内容仍在。请核对排版。')
            if len(groups)>start:
                parts[name] = root
                checks.append((where,size,body,sum(_width(t.text or '') for t in body.iter(A+'t')),masked))

    def report():
        inserted={}
        for p,runs,hidden in originals:
            if [r.findtext(A+'t') for r in runs if r.tag==A+'r']==[r.findtext(A+'t') for r in p.findall(A+'r') if r not in hidden]:
                continue
            first=1 if p.find(A+'pPr') is not None else 0
            br=etree.Element(A+'br')
            p[first:first]=runs+[br]
            inserted.setdefault(p.getparent(),[]).append(br)
        for where,size,body,before,masked in checks:
            note=_fit(body,before,size,inserted.get(body,()),masked)
            if note:
                warnings.append(where+note+_selection_label(body))
        return warnings
    return parts, groups, report


def _column(ref):
    number = 0
    for c in re.match('[A-Z]+',ref)[0]:
        number = number*26 + ord(c)-64
    return number


def _strings(item):
    if item is None or item.find(X+'rPh') is not None:
        return []
    return _eligible(item.findall(X+'t')+item.findall(X+'r/'+X+'t'))


def _comparison_rich(item,palette):
    # Keep only text runs and their font properties. The review sheet has a
    # white background even when the source uses a dark cell fill.
    runs=item.findall(X+'r')
    if not runs:return None
    rich=etree.Element(X+'is')
    for run in runs:
        dest=etree.SubElement(rich,X+'r')
        props=run.find(X+'rPr')
        if props is not None:
            props=deepcopy(props)
            color=props.find(X+'color')
            if color is not None and _same_color(_color_key(color,palette),None):
                props.remove(color)
            if len(props):dest.append(props)
        text=etree.SubElement(dest,X+'t')
        text.set('{http://www.w3.org/XML/1998/namespace}space','preserve')
        text.text=run.findtext(X+'t','')
    return rich


def _cell_extent(text,width,points,wrap):
    """Approximate Excel digit widths. Keep explicit blank lines, including a trailing one."""
    lines=text.replace('\r\n','\n').replace('\r','\n').split('\n')
    capacity=max(1,width*11/points)
    sizes=[_width(line.expandtabs(4)) for line in lines]
    count=sum(max(1,math.ceil(size/capacity)) for size in sizes) if wrap else len(lines)
    return max(sizes)>capacity,math.ceil(count*points*1.32)


def _rich_points(item,base):
    if item is None:return base
    return max([base]+[float(sz.get('val',base)) for sz in item.findall(X+'r/'+X+'rPr/'+X+'sz')])


def _comparison(package,parts,rows,warnings):
    # Keep the original cells (and formula inputs) byte-for-byte intact.
    parts.clear()
    def edit(name):
        parts[name]=_xml(package,name)
        return parts[name]
    book=edit('xl/workbook.xml')
    sheets=book.find(X+'sheets')
    names=[s.get('name') for s in sheets]
    rels=edit('xl/_rels/workbook.xml.rels')
    types=edit('[Content_Types].xml')
    ids={r.get('Id') for r in rels}
    paths={path.lower() for path in package.namelist()}
    i=1
    while f'rId{i}' in ids or f'xl/worksheets/sheet{i}.xml' in paths:
        i+=1
    label='双语对照'
    j=1
    while label in names:
        j+=1
        label=f'双语对照 {j}'
    target=f'worksheets/sheet{i}.xml'
    rid=f'rId{i}'
    sheet_id=1+max(int(s.get('sheetId')) for s in sheets)
    etree.SubElement(sheets,X+'sheet',{'name':label,'sheetId':str(sheet_id),REL:rid})
    etree.SubElement(rels,'{http://schemas.openxmlformats.org/package/2006/relationships}Relationship',
                     Id=rid,Target=target,Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet')
    etree.SubElement(types,'{http://schemas.openxmlformats.org/package/2006/content-types}Override',
                     PartName='/xl/'+target,ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
    root=parts['xl/'+target]=etree.Element(X+'worksheet',nsmap={None:X[1:-1]})
    view=etree.SubElement(etree.SubElement(root,X+'sheetViews'),X+'sheetView',workbookViewId='0')
    etree.SubElement(view,X+'pane',ySplit='1',topLeftCell='A2',activePane='bottomLeft',state='frozen')
    cols=etree.SubElement(root,X+'cols')
    for k,width in enumerate((24,14,56,56),1):
        etree.SubElement(cols,X+'col',min=str(k),max=str(k),width=str(width),customWidth='1')
    wrap=None
    base=11
    if 'xl/styles.xml' in package.namelist():
        styles=edit('xl/styles.xml')
        formats=styles.find(X+'cellXfs')
        size=styles.find(X+'fonts/'+X+'font/'+X+'sz')
        if size is not None:base=max(1,float(size.get("val",11)))
        if formats is not None and 0<len(formats)<64000:
            wrap=str(len(formats))
            fmt=etree.SubElement(formats,X+'xf',numFmtId='0',fontId='0',fillId='0',borderId='0',xfId='0',applyAlignment='1')
            etree.SubElement(fmt,X+'alignment',vertical='top',wrapText='1')
            formats.set('count',str(len(formats)))
    data=etree.SubElement(root,X+'sheetData')
    def write(index,values,rich=None):
        row=etree.SubElement(data,X+'row',r=str(index))
        height=0
        clipped=False
        for col,value in zip('ABCD',values):
            runs=rich[0 if col=='C' else 1] if rich and col in 'CD' else None
            # Reserve room for word breaks and cell padding on the new sheet only.
            wide,needed=_cell_extent(value,{'A':21,'B':12,'C':48,'D':48}[col],
                                     _rich_points(runs,base),wrap is not None)
            height=max(height,needed)
            clipped|=wide and wrap is None
            cell=etree.SubElement(row,X+'c',r=col+str(index),t='inlineStr')
            if wrap is not None:
                cell.set('s',wrap)
            if rich and col in 'CD':
                cell.append(deepcopy(rich[0 if col=='C' else 1]))
                continue
            text=etree.SubElement(etree.SubElement(cell,X+'is'),X+'t')
            text.set('{http://www.w3.org/XML/1998/namespace}space','preserve')
            text.text=value
        # Let Excel measure wrapped lines with the installed font. An estimated
        # fixed height disables automatic sizing on this unmerged review sheet.
        if height>409 or (wrap is None and height>15):
            row.set('ht',str(min(409,height+3)))
            row.set('customHeight','1')
        return clipped or height>409
    write(1,('工作表','单元格 ↗','原文','译文'))
    for index,(n,address,original,translated,rich) in enumerate(rows,2):
        if write(index,(names[n-1],address,original,translated),rich):
            warnings.append(f'工作表 {n} 的 {address} 在双语对照表第 {index} 行可能溢出，请在编辑栏查看全文')
    etree.SubElement(root,X+'autoFilter',ref=f'A1:D{len(rows)+1}')
    links=etree.SubElement(root,X+'hyperlinks')
    for index,(n,address,*_) in enumerate(rows[:65530],2):
        location="'"+names[n-1].replace("'","''")+"'!"+address
        etree.SubElement(links,X+'hyperlink',ref=f'B{index}',location=location,tooltip='查看原单元格')


def _filter_events(root,events):
    """An active filter compares original values when Excel reapplies it."""
    from doc_translate import Error
    for rule in root.findall(X+'autoFilter'):
        active=[f for f in rule.findall(X+'filterColumn') if len(f)]
        if not active:continue
        bounds=re.fullmatch(r'([A-Z]{1,3})([1-9]\d{0,6}):([A-Z]{1,3})([1-9]\d{0,6})',
                            rule.get('ref','').upper().replace('$',''))
        if not bounds:
            raise Error('无法定位 Excel 筛选范围，请检查筛选设置或使用双语对照。')
        left,top,right,bottom=_column(bounds[1]),int(bounds[2]),_column(bounds[3]),int(bounds[4])
        for f in active:
            col=left+int(f.get('colId','-1'))
            if not left<=col<=right<=16384 or not top<=bottom<=1048576:
                raise Error('Excel 筛选区域或列号异常，请检查后重试。')
            if bottom>top:
                events.extend(((top+1,col,col,1),(bottom+1,col,col,-1)))


def _table_labels(package,name,root,filter_events):
    """Ranges by row, avoiding edits to names referenced by structured formulas."""
    refs=root.findall(X+'tableParts/'+X+'tablePart')
    rows=defaultdict(list)
    if not refs:return rows
    folder,base=posixpath.split(name)
    rels=_xml(package,folder+'/_rels/'+base+'.rels')
    targets={r.get('Id'):r.get('Target') for r in rels
             if r.get('TargetMode')!='External' and r.get('Type','').endswith('/table')}
    for ref in refs:
        dest=posixpath.normpath(posixpath.join(folder,targets[ref.get(REL)])).lstrip('/')
        if not dest.startswith('xl/tables/'):raise ValueError('invalid table target')
        table=_xml(package,dest)
        _filter_events(table,filter_events)
        bounds=table.get('ref','').replace('$','').split(':')
        if table.tag!=X+'table' or len(bounds)>2 or not all(
                re.fullmatch('[A-Z]{1,3}[1-9][0-9]{0,6}',v) for v in bounds):
            raise ValueError('invalid table range')
        first,last=bounds[0],bounds[-1]
        span=(_column(first),_column(last))
        if int(table.get('headerRowCount','1')):
            rows[int(re.search('[0-9]+',first)[0])].append(span)
        if int(table.get('totalsRowCount','0')):
            rows[int(re.search('[0-9]+',last)[0])].append(span)
    return rows


def _masks_text(code):
    # Only an explicit fourth section changes how Excel displays text.
    # Literal @ and semicolons in quoted/escaped runs are not placeholders.
    visible=re.sub(r'"[^"]*"|\[[^\]]*\]|[\\_*].', '', code)
    sections=visible.split(';')
    return len(sections)>=4 and '@' not in sections[3]


def _palette(package,styles):
    colors={'index:'+str(i):v for i,v in enumerate(
        ['000000','FFFFFF','FF0000','00FF00','0000FF','FFFF00','FF00FF','00FFFF']*2)}
    for i,entry in enumerate(styles.findall(X+'colors/'+X+'indexedColors/'+X+'rgbColor')):
        if entry.get('rgb'):colors['index:'+str(i)]=entry.get('rgb')[-6:].upper()
    if 'xl/theme/theme1.xml' in package.namelist():
        theme=_xml(package,'xl/theme/theme1.xml')
        for i,slot in enumerate(['lt1','dk1','lt2','dk2','accent1','accent2','accent3',
                                 'accent4','accent5','accent6','hlink','folHlink']):
            entry=theme.find('./{*}themeElements/{*}clrScheme/{*}'+slot)
            if entry is None or not len(entry):continue
            value=entry[0].get('lastClr') or entry[0].get('val','')
            if re.fullmatch('[a-fA-F0-9]{6}',value):colors['theme:'+str(i)]=value.upper()
    return colors


def _color_key(node,palette):
    if node is None or node.get('auto') in YES:return None
    if node.get('rgb'):
        value=node.get('rgb')[-6:].upper()
    elif node.get('theme'):
        value='theme:'+node.get('theme')
    elif node.get('indexed'):
        value='index:'+node.get('indexed')
    else:return None
    return palette.get(value,value),float(node.get('tint','0'))


def _same_color(ink,paper):
    if ink is None:return False
    if paper is not None:return ink==paper
    # No fill normally renders on white. A table style may override that.
    return ink in {('FFFFFF',0),('theme:0',0),('index:1',0),('index:9',0)}


def _rich_mask(item,paper,palette):
    return item is not None and any(_same_color(_color_key(color,palette),paper)
        for color in item.iterfind(X+'r/'+X+'rPr/'+X+'color'))


def _masked_styles(package):
    if 'xl/styles.xml' not in package.namelist():
        return set(),set(),set(),{},set(),{},{}
    styles=_xml(package,'xl/styles.xml')
    masked={int(fmt.attrib['numFmtId']) for fmt in styles.findall(X+'numFmts/'+X+'numFmt')
            if _masks_text(fmt.get('formatCode',''))}
    normal={i for i,xf in enumerate(styles.findall(X+'cellXfs/'+X+'xf'))
            if int(xf.get('numFmtId','0')) in masked}
    differential={i for i,dxf in enumerate(styles.findall(X+'dxfs/'+X+'dxf'))
                  if _hidden_format(dxf,masked)}
    palette=_palette(package,styles)
    fonts=[_color_key(font.find(X+'color'),palette) for font in styles.findall(X+'fonts/'+X+'font')]
    fills=[]
    for fill in styles.findall(X+'fills/'+X+'fill'):
        pattern=fill.find(X+'patternFill')
        if pattern is not None and pattern.get('patternType')=='solid':
            fills.append(_color_key(pattern.find(X+'fgColor'),palette))
        elif fill.find(X+'gradientFill') is not None or (
                pattern is not None and pattern.get('patternType','none')!='none'):
            fills.append(('pattern',0))
        else:fills.append(None)
    papers={}
    layouts={}
    sizes=[max(1,float(node.get("val",11))) if node is not None else 11
           for node in (font.find(X+'sz') for font in styles.findall(X+'fonts/'+X+'font'))]
    same=set()
    for i,xf in enumerate(styles.findall(X+'cellXfs/'+X+'xf')):
        font=int(xf.get('fontId','0'))
        alignment=xf.find(X+'alignment')
        attrs=alignment.attrib if alignment is not None else {}
        layouts[i]=(sizes[font] if 0<=font<len(sizes) else 11,attrs.get('wrapText') in YES,
                    attrs.get('shrinkToFit') in YES,int(attrs.get('indent',0)))
        fill=int(xf.get('fillId','0'))
        paper=fills[fill] if 0<=fill<len(fills) else None
        papers[i]=paper
        if 0<=font<len(fonts) and _same_color(fonts[font],paper):same.add(i)
    return normal,differential,masked,papers,same,palette,layouts


def _hidden_format(style,masked):
    return any(_masks_text(fmt.get('formatCode','')) if 'formatCode' in fmt.attrib
               else int(fmt.get('numFmtId','0')) in masked for fmt in style.findall('./{*}numFmt'))


def _conditional_ranges(root,differential,masked):
    # Never evaluate workbook formulas. A rule can hide text after recalculation.
    def point(address):
        if not re.fullmatch('[A-Z]{1,3}[1-9][0-9]{0,6}',address):
            raise ValueError('invalid conditional formatting range')
        return _column(address),int(re.search('[0-9]+',address)[0])

    for group in root.iterfind('.//{*}conditionalFormatting'):
        if not any(int(rule.get('dxfId','-1')) in differential or
                   any(_hidden_format(dxf,masked) for dxf in rule.findall('./{*}dxf'))
                   for rule in group.findall('./{*}cfRule')):
            continue
        refs=group.get('sqref') or group.findtext('./{*}sqref','')
        if not refs.strip():raise ValueError('missing conditional formatting range')
        for ref in refs.upper().replace('$','').split():
            start,_,end=ref.partition(':')
            a,b=point(start)
            c,d=point(end or start)
            yield min(a,c),max(a,c),min(b,d),max(b,d)


def _covered_cells(root,anchors=None):
    """Query formula results and non-anchor merged cells in worksheet row order."""
    from doc_translate import Error
    events=[]

    def point(ref):
        match=re.fullmatch(r"\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6})",ref.upper())
        if match and (col:=_column(match[1]))<=16384 and (row:=int(match[2]))<=1048576:
            return col,row
        raise Error("无法确认公式或合并单元格范围，请在 Excel 中检查后重新保存")

    def add(left,top,right,bottom):
        if left<=right and top<=bottom:
            events.append((top,left,right,1))
            events.append((bottom+1,left,right,-1))

    for node in root.iter(X+'mergeCell',X+'f'):
        merged=node.tag==X+'mergeCell'
        ref=node.get('ref','')
        if not merged and not ref and node.get('t') not in ('array','dataTable'):
            continue
        first,sep,last=ref.partition(':')
        left,top=point(first)
        right,bottom=point(last) if sep else (left,top)
        if right<left or bottom<top:
            raise Error("公式或合并单元格范围逆序，请在 Excel 中检查后重新保存")
        if merged:
            if anchors is not None:anchors[top,left]=(bottom,right)
            add(left+1,top,right,top)
            add(left,top+1,right,bottom)
        else:
            add(left,top,right,bottom)
    return _range_lookup(events)


def _range_lookup(events):
    from doc_translate import Error
    if not events:return None
    # Sweep row boundaries, using a Fenwick tree of column differences.
    # Even a full-column formula never materializes a million cell addresses.
    events.sort(reverse=True)
    counts=[0]*16385
    previous=0
    def covered(row,col):
        nonlocal previous
        if row<previous or not 1<=col<=16384 or row>1048576:
            raise Error("工作表行列顺序或地址异常，无法安全识别公式和合并区域")
        previous=row
        while events and events[-1][0]<=row:
            _,left,right,delta=events.pop()
            for i,value in ((left,delta),(right+1,-delta)):
                while i<len(counts):
                    counts[i]+=value
                    i+=i & -i
        total=0
        while col:
            total+=counts[col]
            col-=col & -col
        return total>0
    return covered


def _criterion_keys(value):
    if value:
        yield value
        criterion=re.sub(r'^(?:<>|<=|>=|[=<>])','',value)
        if criterion and criterion!=value:
            yield criterion


_TERM=re.compile(
    r'"(?P<text>(?:[^"]|"")*)"|'
    r"(?:(?P<sheet>'(?:[^']|'')+'|[\w.]+)!)?(?P<cell>\$?[A-Za-z]{1,3}\$?[1-9]\d{0,6})(?![\w.])"
)


def _cell_key(token,sheet):
    name=token['sheet'] or sheet
    if name.startswith("'"):
        name=name[1:-1].replace("''","'")
    return name.casefold(),token['cell'].replace('$','').upper()


_ARG_TOKENS=re.compile(r'''"(?:[^"]|"")*"|'(?:[^']|'')*'|(?<![\w.])[\w.]+(?=\s*\()|[()\[\]{},;]''')


def _direct_criteria(formula,sheet):
    # Only take direct cell arguments in known criterion positions. Ignore
    # commas inside quoted sheet names, structured references and arrays.
    stack=[]
    nesting=0
    function=''
    for match in _ARG_TOKENS.finditer(formula):
        token=match[0]
        if token in ('[','{'):
            nesting+=1
        elif token in (']','}'):
            nesting=max(0,nesting-1)
        elif nesting:
            continue
        elif token=='(':
            stack.append((function,0,match.end()))
        elif stack and token in (',',';',')'):
            name,i,start=stack.pop()
            if token!=')':
                stack.append((name,i+1,match.end()))
            if ((i==0 and name in ('MATCH','XMATCH','LOOKUP','XLOOKUP','VLOOKUP','HLOOKUP'))
                or (i==1 and name in ('COUNTIF','SUMIF','AVERAGEIF'))
                or (i%2==1 and name=='COUNTIFS')
                or (i>=2 and i%2==0 and name in ('SUMIFS','AVERAGEIFS','MAXIFS','MINIFS'))):
                ref=_TERM.fullmatch(formula[start:match.start()].strip())
                if ref and ref['cell'] and '[' not in (ref['sheet'] or ''):
                    yield [_cell_key(ref,sheet)]
        function=token.upper().removeprefix('_XLFN.') if token[0].isalpha() or token[0]=='_' else ''


def _chains(formula,sheet):
    # Parse only literal strings and direct references joined by &. Never
    # evaluate functions, fetch linked workbooks or use cached formula results.
    formula=formula.lstrip().removeprefix('=')
    if '&' not in formula:
        return
    chain=[]
    end=0
    for token in _TERM.finditer(formula):
        gap=formula[end:token.start()].strip()
        end=token.end()
        if gap!='&':
            if len(chain)>1 and gap.startswith((',',')',';')):
                yield chain
            chain=[]
            # Plain display expressions like A1&" "&B1 should still translate.
            if not gap.endswith(('(',',',';','=','<','>')):
                continue
        elif not chain:
            continue
        if token['text'] is not None:
            chain.append(token['text'].replace('""','"'))
        else:
            chain.append(_cell_key(token,sheet))
    tail=formula[end:].strip()
    if len(chain)>1 and (not tail or tail.startswith((',',')',';'))):
        yield chain


def _joined_keys(package,chains):
    wanted=defaultdict(set)
    for chain in chains:
        for term in chain:
            if isinstance(term,tuple):
                wanted[term[0]].add(term[1])
    values={}
    if wanted:
        strings=None
        for _,ref,_,root in _ordered(package,'xl/workbook.xml',X+'sheet',r'xl/worksheets/sheet\d+\.xml',
                                    only_sheets=wanted):
            name=ref.get('name','').casefold()
            for cell in root.iter(X+'c'):
                address=cell.get('r')
                if address not in wanted[name] or cell.find(X+'f') is not None:
                    continue
                if cell.get('t')=='s':
                    if strings is None:
                        strings=_xml(package,'xl/sharedStrings.xml').findall(X+'si')
                    index=int(cell.findtext(X+'v'))
                    if not 0<=index<len(strings):
                        raise ValueError('bad string index')
                    item=strings[index]
                elif cell.get('t')=='inlineStr':
                    item=cell.find(X+'is')
                else:
                    continue
                if item is not None:
                    text=''.join(t.text or '' for t in item.findall(X+'t')+item.findall(X+'r/'+X+'t'))
                    values[name,address]=text
                    yield text.casefold()
    for chain in chains:
        pieces=[values.get(t) if isinstance(t,tuple) else t for t in chain]
        if None not in pieces and sum(map(len,pieces))<=32767:
            yield from _criterion_keys(''.join(pieces).casefold())


def _formula_keys(nodes,chains=None,sheet=''):
    # Excel escapes a quote in a string literal by doubling it. Include
    # criteria such as "<>Closed" as well as exact lookup strings.
    for node in nodes:
        if chains is not None and node.text:
            if '(' in node.text:
                chains.extend(_direct_criteria(node.text,sheet))
            if '&' in node.text:
                chains.extend(_chains(node.text,sheet))
        for match in re.finditer(r'"((?:[^"]|"")*)"', node.text or ''):
            value=match[1].replace('""','"').casefold()
            yield from _criterion_keys(value)


def _matches_key(keys):
    # Excel treats brackets literally and uses ~ to escape wildcard tokens.
    # fnmatch.translate handles repeated stars without recursive backtracking.
    from fnmatch import translate
    patterns=set()
    literals=set()
    for key in keys:
        if not ('*' in key or '?' in key):
            continue
        pieces=[]
        wildcard=False
        for token in re.findall(r'~[~*?]|.',key,re.S):
            if token in ('*','?'):
                wildcard=True
                pieces.append(token)
            elif token in ('~*','~?'):
                pieces.append('['+token[1]+']')
            else:
                pieces.append('[[]' if token=='[' else token[-1])
        if wildcard:
            # "*" alone counts every text cell, including its translation.
            if key.strip('*'):
                patterns.add(''.join(pieces))
        else:
            literals.add(re.sub(r'~([~*?])',r'\1',key))
    keys.update(literals)
    tests=[re.compile(translate(p)).fullmatch for p in patterns]
    def matches(value):
        folded=value.casefold()
        return folded in keys or any(test(folded) for test in tests)
    return matches


def translation_risks(path,stop):
    """Read only workbook metadata and formula nodes. Never resolve external links."""
    from zipfile import ZipFile
    from doc_translate import Error
    risks=[]
    with ZipFile(path) as package:
        names=package.namelist()
        if (len(names)>10000 or len(set(names))!=len(names)
                or sum(i.file_size for i in package.infolist())>256*1024**2):
            raise Error("工作簿过大或结构异常，无法检查公式。")
        book=_xml(package,'xl/workbook.xml')
        protection=book.find(X+'workbookProtection')
        locked=protection is not None and protection.get('lockStructure') in YES
        if book.find(X+'externalReferences') is not None or any(
                name.lower().startswith('xl/externallinks/') for name in names):
            risks.append("外部工作簿引用")
        functions=re.compile(r'\b(?:INDIRECT|OFFSET|(?:H|V|X)?LOOKUP|X?MATCH|'
                             r'(?:COUNT|SUM|MIN|MAX|AVERAGE)IFS?|EXACT|SEARCH|FIND|FILTER)\s*\(',re.I)
        count=0
        samples=[]
        for name in names:
            if stop.is_set():raise Error("已取消检查。")
            if not re.fullmatch(r'xl/(?:workbook|worksheets/sheet\d+)\.xml',name):continue
            with package.open(name) as stream:
                for _,node in etree.iterparse(stream,events=('end',),resolve_entities=False,
                                              load_dtd=False,no_network=True):
                    if stop.is_set():raise Error("已取消检查。")
                    if node.tag in (X+'f',X+'definedName') and node.text:
                        text=node.text
                        if functions.search(text) or re.search(r'[=<>]',text):
                            count+=1
                            parent=node.getparent()
                            address=parent.get('r','') if parent is not None else ''
                            if len(samples)<3 and re.fullmatch(r'[A-Z]{1,3}[1-9]\d{0,6}',address):
                                samples.append(address)
                    node.clear()
                    while node.getprevious() is not None:
                        del node.getparent()[0]
        if count:
            hint="（如 "+"、".join(samples)+"）" if samples else ""
            risks.append(f"{count} 处查找、条件或比较表达式"+hint)
    return risks,locked


def _merged_sizes(root,anchors,cols,default,height):
    """Sum visible dimensions without enumerating rows in very tall merged cells."""
    if not anchors:return {}
    from bisect import bisect_left,bisect_right
    from itertools import accumulate
    widths=[default]*max(right for _,right in anchors.values())
    for lo,hi,w,hidden,_ in reversed(cols):
        lo,hi=max(1,lo),min(hi,len(widths))
        if lo<=hi:widths[lo-1:hi]=[0 if hidden else w]*(hi-lo+1)
    x=list(accumulate(widths,initial=0))
    changes=sorted((int(row.get('r')),0 if row.get('hidden') in YES else float(row.get('ht',height)))
                   for row in root.iter(X+'row') if row.get('r') and ('ht' in row.attrib or row.get('hidden') in YES))
    indices=[i for i,_ in changes]
    delta=list(accumulate((h-height for _,h in changes),initial=0))
    return {(r,c):(x[right]-x[c-1],height*(bottom-r+1)+delta[bisect_right(indices,bottom)]-
                   delta[bisect_left(indices,r)]) for (r,c),(bottom,right) in anchors.items()}


def _dropdown_ranges(package):
    """Keep validated values and static list sources together across sheets."""
    events=defaultdict(list)
    unresolved=0
    book=_xml(package,'xl/workbook.xml')
    names={(n.get('localSheetId'),n.get('name','').casefold()):n.text or ''
           for n in book.iter(X+'definedName')}
    sheets={s.get('name','').casefold() for s in book.iter(X+'sheet')}
    def add(sheet,ref):
        ref=ref.upper().replace('$','')
        m=re.fullmatch(r'([A-Z]{1,3})([1-9]\d{0,6})?(?::([A-Z]{1,3})([1-9]\d{0,6})?)?',ref)
        if not m or (not m[2] and not m[3]) or (m[3] and bool(m[2])!=bool(m[4])):
            return False
        left,right=_column(m[1]),_column(m[3] or m[1])
        top,bottom=int(m[2] or 1),int(m[4] or m[2] or 1048576)
        if sheet not in sheets or not 1<=left<=right<=16384 or not 1<=top<=bottom<=1048576:
            return False
        events[sheet].extend(((top,left,right,1),(bottom+1,left,right,-1)))
        return True
    # A later worksheet can borrow its options from an earlier sheet.
    for index,ref,name,root in _ordered(package,'xl/workbook.xml',X+'sheet',
                                        r'xl/worksheets/sheet\d+\.xml',validation_only=True):
        sheet=ref.get('name','').casefold()
        for rule in root.iterfind('.//{*}dataValidation'):
            if rule.get('type')!='list':continue
            target=rule.get('sqref') or rule.findtext('./{*}sqref','')
            for area in target.split():
                if not add(sheet,area):unresolved+=1
            formula=rule.find('./{*}formula1')
            value=''.join(formula.itertext()).strip().lstrip('=') if formula is not None else ''
            if value.startswith('"') and value.endswith('"'):continue
            key=value.casefold()
            value=names.get((str(index-1),key),names.get((None,key),value)).strip().lstrip('=')
            # Preserve the address/name selector without evaluating INDIRECT.
            indirect=re.fullmatch(r'INDIRECT\(\s*([^(),"]+?)\s*\)',value,re.I)
            if indirect:
                unresolved+=1
                value=indirect[1]
            owner,sep,area=value.rpartition('!')
            if owner.startswith("'") and owner.endswith("'"):
                owner=owner[1:-1].replace("''","'")
            if not add(owner.casefold() if sep else sheet,area) and not indirect:unresolved+=1
    return {sheet:_range_lookup(rows) for sheet,rows in events.items()},unresolved


def _pivot_ranges(package,warnings):
    """Keep source fields, group labels and cached output in sync on refresh."""
    from doc_translate import Error
    files=set(package.namelist())
    caches=[p for p in files if re.fullmatch(r'xl/pivotCache/pivotCacheDefinition\d+\.xml',p)]
    if not caches:return {}
    book=_xml(package,'xl/workbook.xml')
    rels=_xml(package,'xl/_rels/workbook.xml.rels')
    targets={r.get('Id'):posixpath.normpath(posixpath.join('xl',r.get('Target'))).lstrip('/')
             for r in rels if r.get('TargetMode')!='External' and r.get('Target')}
    sheets={ref.get('name','').casefold():targets.get(ref.get(REL)) for ref in book.iter(X+'sheet')}
    events=defaultdict(list)
    def add(sheet,area,above=0):
        m=re.fullmatch(r'([A-Z]{1,3})([1-9]\d{0,6}):([A-Z]{1,3})([1-9]\d{0,6})',
                       area.replace('$','').upper())
        if not sheet or not m:
            raise Error('无法定位数据透视表范围，请使用双语对照。')
        left,top,right,end=_column(m[1]),int(m[2]),_column(m[3]),int(m[4])
        if not left<=right<=16384 or not top<=end<=1048576:
            raise Error('数据透视表范围异常，请检查原工作簿。')
        events[sheet].extend(((max(1,top-above),left,right,1),(end+1,left,right,-1)))
    named={}
    for node in book.iter(X+'definedName'):
        owner,sep,area=(node.text or '').rpartition('!')
        if sep and node.get('localSheetId') is None:
            named[node.get('name','').casefold()]=(sheets.get(owner.strip("'").replace("''","'").casefold()),area)
    for sheet in sheets.values():
        if not sheet:continue
        folder,base=posixpath.split(sheet)
        path=folder+'/_rels/'+base+'.rels'
        if path not in files:continue
        for rel in _xml(package,path):
            kind=rel.get('Type','').split('/')[-1]
            if kind not in ('pivotTable','table') or rel.get('TargetMode')=='External':continue
            part=posixpath.normpath(posixpath.join(folder,rel.get('Target'))).lstrip('/')
            root=_xml(package,part)
            if kind=='table':
                for attr in ('name','displayName'):
                    if root.get(attr):named[root.get(attr).casefold()]=(sheet,root.get('ref',''))
            else:
                location=root.find(X+'location')
                if location is None:raise Error('无法定位透视表结果，请使用双语对照。')
                pages=len(root.findall(X+'pageFields/'+X+'pageField'))
                add(sheet,location.get('ref',''),pages+1 if pages else 0)
    for path in caches:
        source=_xml(package,path).find(X+'cacheSource/'+X+'worksheetSource')
        if source is None or source.get(REL):
            warnings.append('存在外部或复杂数据透视表来源，请在 Excel 中核对刷新结果。')
        elif source.get('ref'):
            add(sheets.get(source.get('sheet','').casefold()),source.get('ref'))
        else:
            add(*named.get(source.get('name','').casefold(),(None,'')))
    return {sheet:_range_lookup(rows) for sheet,rows in events.items()}


def _wrapped_style(styles,style_id,cache):
    """Clone once per source style. Other cells may share the same xf."""
    if style_id in cache:return cache[style_id]
    formats=styles.find(X+'cellXfs')
    if formats is None or not 0<=style_id<len(formats)<64000:return None
    xf=deepcopy(formats[style_id])
    if xf.tag!=X+'xf':return None
    align=xf.find(X+'alignment')
    if align is None:
        align=etree.Element(X+'alignment')
        xf.insert(0,align)
    if (align.get('horizontal','general') not in ('general','left','right','center')
            or align.get('textRotation','0')!='0' or xf.get('applyAlignment') in ('0','false')):
        return None
    align.set('wrapText','1')
    xf.set('applyAlignment','1')
    cache[style_id]=str(len(formats))
    formats.append(xf)
    formats.set('count',str(len(formats)))
    return cache[style_id]


def workbook(package,bilingual=False):
    parts, groups, checks, warnings = {}, [], [], []
    protection=_xml(package,'xl/workbook.xml').find(X+'workbookProtection') if bilingual else None
    if protection is not None and protection.get('lockStructure') in YES:
        from doc_translate import Error
        raise Error('工作簿受保护，无法新增双语对照表')
    shared = defaultdict(list)
    masked,differential,formats,papers,same,palette,layouts=_masked_styles(package)
    color_skips=0
    conditional=0
    excluded = set()
    protected=set()
    labels=0
    dropdowns,unresolved=({},0) if bilingual else _dropdown_ranges(package)
    dropdown_count=0
    filter_count=0
    pivots={} if bilingual else _pivot_ranges(package,warnings)
    pivot_count=0
    formulas = hidden = covered_count = 0
    keys=set()
    chains=[]
    if not bilingual:
        keys.update(_formula_keys(_xml(package,'xl/workbook.xml').iter(X+'definedName')))
    for n,ref,name,root in _ordered(package,'xl/workbook.xml',X+'sheet',r'xl/worksheets/sheet\d+\.xml'):
        if not bilingual:
            keys.update(_formula_keys(root.iter(X+'f'),chains,ref.get('name','')))
        invisible = ref.get('state','visible')!='visible'
        dropdown=dropdowns.get(ref.get('name','').casefold())
        ranges=tuple(_conditional_ranges(root,differential,formats))
        anchors={}
        covered=_covered_cells(root,None if bilingual else anchors)
        reserved={}
        filter_events=[]
        if not bilingual and not invisible:
            _filter_events(root,filter_events)
            reserved=_table_labels(package,name,root,filter_events)
        filtered=_range_lookup(filter_events)
        pivot=pivots.get(name)
        settings = root.find(X+'sheetFormatPr')
        default = float(settings.get('defaultColWidth','8.43')) if settings is not None else 8.43
        cols = [(int(c.get('min')),int(c.get('max')),float(c.get('width',default)),c.get('hidden') in YES,c.get('style'))
                for c in root.findall(X+'cols/'+X+'col')]
        height=float(settings.get('defaultRowHeight','15')) if settings is not None else 15
        merged=_merged_sizes(root,anchors,cols,default,height)
        editable=root.find(X+'sheetProtection') is None
        for cell in root.iter(X+'c'):
            formula = cell.find(X+'f') is not None
            formulas += int(formula)
            kind = cell.get('t')
            if kind not in ('inlineStr','s'):
                continue
            address = cell.get('r','')
            if not re.fullmatch('[A-Z]{1,3}[1-9][0-9]*',address):
                raise ValueError('invalid cell reference')
            col = _column(address)
            width,omit,style=next(((w,h,s) for lo,hi,w,h,s in cols if lo<=col<=hi),(default,False,None))
            row=cell.getparent()
            style_id=int(cell.get('s',row.get('s',style or '0')))
            row_number=int(re.search('[0-9]+',address)[0])
            inside=covered is not None and covered(row_number,col)
            covered_count+=int(inside and not formula)
            suppressed=bool(ranges) and any(a<=col<=c and b<=row_number<=d for a,c,b,d in ranges)
            conditional+=int(suppressed)
            if style_id in same:color_skips+=1
            skip = (invisible or omit or width<=0 or row.get('hidden') in YES or formula or inside
                    or float(row.get('ht','1'))<=0 or style_id in masked or suppressed or style_id in same)
            hidden += int(skip and not inside and not formula)
            label=bool(reserved) and any(lo<=col<=hi for lo,hi in
                       reserved.get(row_number,()))
            labels+=int(label)
            if not skip and pivot and pivot(row_number,col):
                pivot_count+=1
                label=True
            if not skip and filtered and filtered(row_number,col):
                filter_count+=1
                label=True
            if not skip and dropdown and dropdown(row_number,col):
                dropdown_count+=1
                label=True
            layout=None
            if not bilingual and not skip and not label:
                # An unmerged auto-height row can grow, up to Excel's row height limit.
                limit=float(row.get('ht',height)) if row.get('customHeight') in YES else 409
                w,h=merged.get((row_number,col),(width,limit))
                auto=editable and (row_number,col) not in merged and row.get('customHeight') not in YES and 'ht' not in row.attrib
                layout=(w,h,style_id,name,cell if auto else None)
            if kind == 's':
                index = int(cell.findtext(X+'v'))
                if skip:
                    excluded.add(index)
                elif label:
                    protected.add(index)
                else:
                    shared[index].append((n,address,layout,name,cell,papers.get(style_id)))
            elif not skip and not label:
                item = cell.find(X+'is')
                if _rich_mask(item,papers.get(style_id),palette):
                    color_skips+=1
                    continue
                nodes = _strings(item)
                if nodes:
                    groups.append(nodes)
                    parts[name]=root
                    checks.append((n,address,layout,item))
    if shared:
        name = 'xl/sharedStrings.xml'
        root = _xml(package,name)
        items = root.findall(X+'si')
        for index, locations in shared.items():
            if index in excluded:
                continue
            if index < 0 or index >= len(items):
                raise ValueError('bad string index')
            item = items[index]
            if any(_rich_mask(item,loc[-1],palette) for loc in locations):
                color_skips+=len(locations)
                continue
            if index in protected and _strings(item):
                # A data cell can share its SST index with a table heading.
                # Repoint only the data cells, retaining rich text and formatting.
                item=deepcopy(item)
                new_index=len(items)
                items[-1].addnext(item)
                items.append(item)
                root.set('uniqueCount',str(len(items)))
                for _,_,_,sheet,cell,_ in locations:
                    cell.find(X+'v').text=str(new_index)
                    parts[sheet]=cell.getroottree().getroot()
            nodes = _strings(item)
            if nodes:
                groups.append(nodes)
                parts[name]=root
                checks.extend((n,address,layout,item) for n,address,layout,_,_,_ in locations)

    def content(item):
        return ''.join(t.text or '' for t in item.iter(X+'t'))
    key_count=0
    if chains:
        keys.update(_joined_keys(package,chains))
        chains.clear()
    guarded=[]
    if keys:
        # A later sheet can reference the first. Filter only after collecting
        # the whole workbook, including hidden sheets, before any model call.
        keep=[]
        matched=set()
        matches=_matches_key(keys)
        for group in groups:
            item=group[0].getparent()
            if item.tag==X+'r':
                item=item.getparent()
            if not matches(content(item)):
                keep.append(group)
                guarded.append((item,group,tuple(node.text for node in group)))
            else:
                matched.add(item)
        groups=keep
        original_count=len(checks)
        checks=[row for row in checks if row[3] not in matched]
        key_count=original_count-len(checks)
    if bilingual:
        if len(checks)>1048575:
            from doc_translate import Error
            raise Error('双语对照表超出 Excel 行数上限，请拆分工作簿')
        rich_pairs={}
        originals={item:content(item) for _,_,_,item in checks}
        for item in originals:
            rich=_comparison_rich(item,palette)
            if rich is not None:rich_pairs[item]=[rich,None]
    else:
        widths={item:_width(content(item)) for _,_,_,item in checks}
    def report():
        restored=0
        for item,group,source in guarded:
            if matches(content(item)):
                for node,text in zip(group,source):
                    node.text=text
                restored+=1
        if restored:
            warnings.append(f'有 {restored} 组译文会新增公式匹配，已恢复原文。需要译文可选双语对照。')
        if key_count:
            warnings.append(f'保留了与公式文字条件匹配的 {key_count} 个单元格，避免影响统计和查找。需要译文可选双语对照。')
        if covered_count:
            warnings.append(f'已跳过公式结果或合并区域内部的 {covered_count} 个文本格及与其共享的文字。')
        if labels:
            warnings.append(f'保留结构化表的 {labels} 个表头或汇总文本，避免影响公式引用。需要译文可选双语对照。')
        if pivot_count:
            warnings.append(f'保留数据透视表来源及结果中的 {pivot_count} 个文本值，避免刷新时改变分组和汇总。需要译文可选双语对照。')
        if filter_count:
            warnings.append(f'保留了当前筛选列中的 {filter_count} 个文本值，避免重新筛选时改变结果。需要译文可选双语对照。')
        if dropdown_count:
            warnings.append(f'保留了 {dropdown_count} 个下拉单元格或选项来源的原文。需要译文可选双语对照。')
        if unresolved:
            warnings.append(f'有 {unresolved} 处下拉范围或来源无法定位，请在 Excel 中核对动态选项，或使用双语对照。')
        if formulas and not bilingual:
            warnings.append(f'保留 {formulas} 个公式，依赖文字的匹配或查询结果请在 Excel 中重新核对')
        if hidden:
            warnings.append('已跳过隐藏区域、格式隐藏的文字及与其共享的文本')
        if color_skips:
            warnings.append('已跳过与背景同色或默认白底上的白色文字，含局部同色的整格和共享文本。表格底色可能影响判断。')
        if conditional:
            warnings.append(f'已跳过 {conditional} 个可能被条件格式隐藏的文本单元格。未计算规则，当前可见的文字也可能保留原文。')
        rows=[]
        wrapped={}
        styles=None
        for n,address,layout,item in checks:
            text = content(item)
            if len(text.encode('utf-16-le'))//2 > 32767:
                raise ValueError('cell too long')
            if bilingual:
                pair=rich_pairs.get(item)
                if pair and pair[1] is None:pair[1]=_comparison_rich(item,palette)
                rows.append((n,address,originals[item],text,pair))
                continue
            w,h,style_id,sheet,cell=layout
            points,wrap,shrink,indent=layouts.get(style_id,(11,False,False,0))
            font=_rich_points(item,points)
            width=w-indent*3
            wide,needed=_cell_extent(text,width,font,wrap)
            if (wide and not wrap and not shrink and cell is not None and style_id in layouts
                    and width>=4 and _width(text)>widths[item]
                    and _cell_extent(text,width,font,True)[1]<=h):
                if styles is None:styles=_xml(package,'xl/styles.xml')
                index=_wrapped_style(styles,style_id,wrapped)
                if index is not None:
                    cell.set('s',index)
                    parts[sheet]=cell.getroottree().getroot()
                    parts['xl/styles.xml']=styles
                    warnings.append(f'工作表 {n} 的 {address} 已自动换行，请核对打印效果')
                    continue
            if needed>h or (wide and not wrap and not shrink):
                reason='行高不足' if needed>h else '超出列宽'
                warnings.append(f'工作表 {n} 的 {address} 可能溢出（{reason}），请复核')
        if bilingual:
            if len(rows)>65530:
                warnings.append('双语对照表前 65530 条地址可点击跳转，其余保留工作表名和单元格地址。')
            rows.sort(key=lambda r:(r[0],int(re.search('[0-9]+',r[1])[0]),_column(r[1])))
            _comparison(package,parts,rows,warnings)
        return warnings
    return parts,groups,report
