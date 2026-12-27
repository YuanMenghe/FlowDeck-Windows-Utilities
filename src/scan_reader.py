"""Offline reading copies of rasterized pages, with escaped, selectable OCR."""
from base64 import b64encode
from datetime import datetime,timezone
from html import escape
from uuid import uuid4
from zipfile import ZipFile,ZIP_STORED,ZIP_DEFLATED

CSS="""
body{font:1em/1.75 system-ui,sans-serif;color:#203552;background:#f4f7fa;margin:0 auto;max-width:58em}
nav,article{padding:1.4em;background:white;margin:1em auto;border-radius:1em}
h1,h2{font-size:1.2em;color:#205f59}a{color:#23655f}nav a{display:inline-block;margin-right:1em}
p,td{white-space:pre-wrap;overflow-wrap:anywhere}img{display:block;width:auto;max-width:100%;height:auto}
figure{margin:1.2em 0}figcaption{font-size:.85em;color:#52677b}
table{border-collapse:collapse;width:100%}td{border:1px solid #b8cbd5;padding:.45em}
.check{background:#ffefbf;color:#663e00}.scroll{overflow:auto}
@media print{nav,.back{display:none}article{break-before:page}body{background:white}}
"""

def _text(cell):
    value,marked=cell
    text=escape(value)
    return f'<span class="check">{text} ⚑</span>' if marked else text

def _content(rows,sections,render=None):
    def paragraphs(start,end):
        return "".join("<p>"+"    ".join(render(r,c,item) if render else _text(item)
            for c,item in enumerate(rows[r]))+"</p>" for r in range(start,end))
    cursor=0
    chunks=[]
    for table,offset in sections:
        chunks.extend((paragraphs(cursor,offset),_table(table,render,offset)))
        cursor=offset+len(table.rows)
    return "".join(chunks)+paragraphs(cursor,len(rows))

def _table(table,render=None,offset=0):
    from scan_table import covered
    owners=covered(table.spans)
    spans={(r,a):(end,b) for r,a,end,b in table.spans}
    result=['<div class="scroll"><table><tbody>']
    for r,row in enumerate(table.rows):
        result.append("<tr>")
        c=0
        while c<len(row):
            if (r,c) in owners:
                c+=1
                continue
            end,last=spans.get((r,c),(r,c))
            width=last-c+1
            height=f' rowspan="{end-r+1}"' if end>r else ''
            value=render(offset+r,c,row[c]) if render else _text(row[c])
            result.append(f'<td colspan="{width}"{height}>{value}</td>')
            c+=width
        result.append("</tr>")
    result.append("</tbody></table></div>")
    return "".join(result)

def _article(n,label,rows,info):
    return f'<article id="p{n}"><h2>{escape(label)}</h2>'+_content(rows,info)

PROOF_CSS="""
body{max-width:86em;padding:0 1em}nav{display:flex;align-items:center;gap:.6em;flex-wrap:wrap;padding:1em 1.4em}
nav h1{margin:0 1em 0 0}nav a,.back{font-size:.9em;background:#edf6f5;border-radius:1.6em;padding:.25em .9em;text-decoration:none}
.back{display:inline-block;margin-top:1em}h2{margin:0 0 .6em}
.pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:1.5em}
.paper{position:relative;display:block}.paper img{width:100%}
.pair figure{margin:0}.pair p{margin:.45em 0}
.original,.reading{min-width:0;max-height:76vh;overflow:auto}
.spot{display:block;position:absolute;box-sizing:border-box;scroll-margin:22vh}
.spot:target,.spot:hover,.spot:focus-visible{background:#ffd7544a;outline:2px solid #146c64;z-index:1}
.line{color:inherit;text-decoration:none;scroll-margin:20vh}
.line:target,.line:hover,.line:focus-visible{background:#cfede7;outline:2px solid #26857b}
.tools{display:flex;flex-wrap:wrap;gap:.7em;align-items:center;margin-bottom:1em;color:#38615d;font-size:.92em}
.tools label{cursor:pointer}.tools a,.back{text-underline-offset:3px}
article:has(.zoom:checked) .paper{width:190%}
article:has(.mark:checked) .flag:not(:target):not(:hover):not(:focus-visible){outline:1px solid #b66312;background:#ffc34130}
.paper .spot:target{background:#33bba444;outline:3px solid #007566;outline-offset:-2px}
.reading td:has(.line:target){background:#d9f4ee}.line:target .check{background:transparent;color:#16584f}
.tools input{accent-color:#167566}.tools label{background:#f2f6fa;padding:.25em .6em;border-radius:.6em}
.steps{display:none;user-select:none;font:14px/1.8 system-ui;color:#245955;white-space:nowrap}
.line:target+.steps,.steps:focus-within{display:flex;align-items:center;gap:.3em;flex-wrap:wrap;margin:.3em 0}
.steps:before{content:attr(data-position)}
.steps a{background:#e4f4f0;border-radius:.6em;padding:.15em .65em;text-decoration:none}
.steps a:after{content:attr(aria-label)}.steps a:focus-visible{outline:2px solid #167566}
nav .start,.tools .start{background:#fff0cf;color:#754509;text-decoration:none;border-radius:.7em;padding:.25em .65em}
@media(max-width:850px){.pair{display:flex;flex-direction:column;gap:.6em}
.original,.reading{max-height:34vh}article{padding:.8em}}
@media print{.pair{display:block}.tools,.spot,.steps{display:none!important}.original,.reading{overflow:visible;max-height:none}
article:has(.zoom:checked) .paper{width:100%}.line:target{outline:none;background:none}}
"""

def _checks(rows,sections):
    from scan_table import covered
    hidden={(offset+r,c) for table,offset in sections for r,c in covered(table.spans)}
    return [(r,c) for r,row in enumerate(rows) for c,(_,marked) in enumerate(row)
            if marked and (r,c) not in hidden]


def _steps(keys,index):
    links=[f'<span class="steps" data-position="{index+1} / {len(keys)}">']
    if index:
        links.append(f'<a href="#t{keys[index-1]}" aria-label="上一处"></a>')
    if index+1<len(keys):
        links.append(f'<a href="#t{keys[index+1]}" aria-label="下一处"></a>')
    else:
        links.append('<a href="#toc" aria-label="返回目录"></a>')
    return "".join(links)+"</span>"


def compare(page,rows,info,geometry,keys=(),positions=None):
    (width,height),areas=geometry
    overlay=[]
    def render(r,c,item):
        text=_text(item)
        name=f"{page}-{r}-{c}"
        controls=_steps(keys,positions[name]) if positions and name in positions else ""
        x,y,end,bottom=areas.get((r,c),(0,0,0,0))
        left,top=max(0,x),max(0,y)
        w,h=min(width,end)-left,min(height,bottom)-top
        if not (w>0 and h>0):
            if not controls:return text
            return f'<span class="line" id="t{name}" tabindex="-1">{text}</span>'+controls
        rect=f"left:{left/width:.4%};top:{top/height:.4%};width:{w/width:.4%};height:{h/height:.4%}"
        mark=" flag" if item[1] else ""
        overlay.append(f'<a class="spot{mark}" id="s{name}" href="#t{name}" aria-label="定位第 {r+1} 行第 {c+1} 项" style="{rect}"></a>')
        return f'<a class="line" id="t{name}" href="#s{name}">{text or "&#160;"}</a>'+controls
    body=_content(rows,info,render)
    return body,"".join(overlay)


def html(target,pages,grids,coordinates=None):
    by_page=[_checks(page[2],sections) for page,sections in zip(pages,grids,strict=True)]
    keys=[f"{n}-{r}-{c}" for n,checks in enumerate(by_page,1) for r,c in checks]
    positions={key:i for i,key in enumerate(keys)}
    with target.open("x",encoding="utf-8",newline="\n") as out:
        out.write("""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>图文阅读版</title><style>"""+CSS+PROOF_CSS+'</style></head><body><nav id="toc"><h1>图文阅读版</h1>')
        if keys:
            out.write(f'<a class="start" href="#t{keys[0]}">逐项核对 · 共 {len(keys)} 处</a>')
        for n,checks in enumerate(by_page,1):
            count=len(checks)
            hint=f" · {count} 处待核对" if count else ""
            out.write(f'<a href="#p{n}">第 {n} 页{hint}</a>')
        out.write("</nav>")
        for n,((label,path,rows),info) in enumerate(zip(pages,grids,strict=True),1):
            body,overlay=compare(n,rows,info,coordinates[n-1] if coordinates else ((1,1),{}),keys,positions)
            out.write(f'<article id="p{n}"><h2>{escape(label)}</h2><div class="tools">')
            if by_page[n-1]:
                r,c=by_page[n-1][0]
                out.write(f'<a class="start" href="#t{n}-{r}-{c}">核对本页</a>')
            if overlay:
                out.write('<span>点击文字或原图定位另一侧</span><label><input class="mark" type="checkbox"> 标出待核对位置</label>')
            out.write('<label><input class="zoom" type="checkbox"> 放大原页</label></div>')
            out.write(f'<div class="pair"><div class="reading">{body}</div><figure class="original"><figcaption>原页对照</figcaption><div class="paper"><img alt="第 {n} 页原图" src="data:image/png;base64,')
            with path.open("rb") as image:
                while chunk:=image.read(3*65536):
                    out.write(b64encode(chunk).decode("ascii"))
            out.write('">'+overlay+'</div></figure></div><a class="back" href="#toc">返回目录</a></article>')
        out.write("</body></html>")

def _xhtml(title,body):
    return (f'<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
            f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN"><head><title>{title}</title>'
            f'<link rel="stylesheet" href="reader.css" type="text/css"/></head><body>{body}</body></html>')

def epub(target,pages,grids):
    def chapters():
        for n,((label,path,rows),info) in enumerate(zip(pages,grids,strict=True),1):
            title=f"第 {n} 页"
            article=_article(n,label,rows,info)
            article+=f'<figure><figcaption>原页对照</figcaption><img alt="{title}原图" src="p{n}.png"/></figure></article>'
            yield title,article
    write_epub(target,chapters(),((f"p{n}.png",page[1]) for n,page in enumerate(pages,1)))

def write_epub(target,chapters,images):
    manifest=['<item id="toc" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
              '<item id="css" href="reader.css" media-type="text/css"/>']
    spine=[]
    links=[]
    with ZipFile(target,"x",compression=ZIP_DEFLATED) as book:
        book.writestr("mimetype","application/epub+zip",compress_type=ZIP_STORED)
        book.writestr("META-INF/container.xml",'''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="EPUB/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>''')
        book.writestr("EPUB/reader.css",CSS)
        for n,(heading,article) in enumerate(chapters,1):
            title=escape(heading)
            book.writestr(f"EPUB/p{n}.xhtml",_xhtml(title,article))
            manifest.append(f'<item id="p{n}" href="p{n}.xhtml" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="p{n}"/>')
            links.append(f'<li><a href="p{n}.xhtml">{title}</a></li>')
        for n,(filename,path) in enumerate(images,1):
            book.write(path,"EPUB/"+filename,compress_type=ZIP_STORED)
            manifest.append(f'<item id="i{n}" href="{filename}" media-type="image/png"/>')
        nav='<nav epub:type="toc"><h1>目录</h1><ol>'+"".join(links)+'</ol></nav>'
        book.writestr("EPUB/nav.xhtml",_xhtml("目录",nav))
        stamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        book.writestr("EPUB/book.opf",f'''<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="uid">urn:uuid:{uuid4()}</dc:identifier><dc:title>图文阅读版</dc:title>
<dc:language>zh-CN</dc:language><meta property="dcterms:modified">{stamp}</meta></metadata>
<manifest>{"".join(manifest)}</manifest><spine>{"".join(spine)}</spine></package>''')
