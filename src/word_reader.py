"""Local reading copies of DOCX body text and embedded pictures without Office."""
from base64 import b64encode
from html import escape
from io import BytesIO
from pathlib import Path
import re
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import scan_reader
from zipfile import ZipFile
from word_visibility import Visibility
from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from PIL import Image,ImageOps


class Reader:
    def __init__(self,src,target):
        with ZipFile(src) as package:
            self.visibility=Visibility(package)
        self.doc=Document(src)
        self.target=target
        self.md=target.suffix==".md"
        self.assets={}
        self.size=0
        self.field_depth=0

    def text(self,value):
        safe=escape(value,quote=False)
        if self.md:
            safe=re.sub(r"([\\*_~\[\]#!|+\x60-])",r"\\\1",safe)
        return safe

    def picture(self,rid):
        part=self.doc.part.related_parts.get(rid)
        if not part or not part.content_type.startswith("image/"):
            return "〔图片未导出〕"
        if rid not in self.assets:
            try:
                with Image.open(BytesIO(part.blob),formats=("PNG","JPEG","GIF","BMP","TIFF","WEBP")) as image:
                    if image.width*image.height>24_000_000:
                        raise ValueError()
                    pixels=ImageOps.exif_transpose(image).convert("RGBA")
                    pixels.info.clear()
            except (OSError,ValueError,Image.DecompressionBombError):
                return "〔图片过大或格式不支持〕"
            folder=self.target.parent/"images"
            folder.mkdir(exist_ok=True)
            path=folder/f"figure-{len(self.assets)+1}.png"
            pixels.save(path)
            self.assets[rid]=path
        path=self.assets[rid]
        if self.md:
            return f"![插图](images/{path.name})"
        uri="images/"+path.name if self.target.suffix==".md" else path.name
        if self.target.suffix==".html":
            self.size+=path.stat().st_size
            if self.size>96*1024*1024:
                raise ValueError("图片总量过大，请分篇导出")
            uri="data:image/png;base64,"+b64encode(path.read_bytes()).decode("ascii")
        return f'<img alt="插图" src="{uri}"/>'

    def paragraph(self,p):
        out=[]
        title=[]
        for run in p.iter(qn("w:r")):
            if any(a.tag in (qn("w:del"),qn("w:moveFrom"),qn("w:txbxContent"),qn("w:fldSimple"))
                   for a in run.iterancestors()):
                continue
            props=run.find(qn("w:rPr"))
            def enabled(key):
                value=props.find(qn(key)) if props is not None else None
                return value is not None and value.get(qn("w:val")) not in ("0","off","false")
            hidden=self.visibility(run,p)
            for child in run:
                if child.tag==qn("w:fldChar"):
                    typ=child.get(qn("w:fldCharType"))
                    if typ=="begin" and not self.field_depth and not hidden:
                        out.append("〔动态域已省略〕")
                    self.field_depth+=int(typ=="begin")-int(typ=="end")
                    if self.field_depth<0:
                        raise ValueError("域结构不完整")
                elif hidden or self.field_depth:
                    continue
                elif child.tag==qn("w:t") and child.text:
                    title.append(child.text)
                    value=self.text(child.text)
                    if enabled("w:b"):
                        value=f"**{value}**" if self.md else f"<strong>{value}</strong>"
                    if enabled("w:i"):
                        value=f"*{value}*" if self.md else f"<em>{value}</em>"
                    out.append(value)
                elif child.tag in (qn("w:br"),qn("w:cr")):
                    out.append("<br/>")
                elif child.tag==qn("w:tab"):
                    out.append("    ")
                elif child.tag==qn("w:drawing"):
                    pictures=list(child.iter(qn("a:blip")))
                    if not pictures:
                        out.append("〔图形或图表已省略〕")
                    for node in pictures:
                        out.append(self.picture(node.get(qn("r:embed"))))
                elif child.tag in (qn("w:object"),qn("w:pict")):
                    out.append("〔嵌入对象已省略〕")
        return "".join(out),"".join(title).strip()

    def table(self,table):
        # Pipe tables have no spans or nested cells. Emit an inline
        # HTML table in Markdown only when these structures are present.
        pipe=self.md
        if pipe and any(next(table.iterdescendants(qn(tag)),None) is not None
                        for tag in ("w:gridSpan","w:vMerge","w:tbl","w:gridBefore","w:gridAfter")):
            self.md=False
        try:
            return self._table(table)
        finally:
            self.md=pipe

    def _table(self,table):
        def size(node,key,default):
            item=node.find(qn(key))
            n=int(item.get(qn("w:val"))) if item is not None else default
            if not default<=n<=512:
                raise ValueError("表格跨度异常")
            return n
        rows=[]
        spans={}
        previous={}
        for row in table.findall(qn("w:tr")):
            props=row.find(qn("w:trPr"))
            offset=size(props,"w:gridBefore",0) if props is not None else 0
            after=size(props,"w:gridAfter",0) if props is not None else 0
            cells=[(None,offset)] if offset else []
            current={}
            for cell in row.findall(qn("w:tc")):
                props=cell.find(qn("w:tcPr"))
                count=size(props,"w:gridSpan",1) if props is not None else 1
                merge=props.find(qn("w:vMerge")) if props is not None else None
                key=(offset,count)
                offset+=count
                if merge is not None:
                    mode=merge.get(qn("w:val"),"continue")
                    if mode=="restart":
                        current[key]=cell
                    elif mode=="continue" and key in previous and not cell.xpath(".//w:r/*[not(self::w:rPr)]|./w:tbl"):
                        # Never drop runs containing data in a malformed continuation.
                        anchor=previous[key]
                        current[key]=anchor
                        spans[anchor]=spans.get(anchor,1)+1
                        continue
                cells.append((cell,count))
            if after:cells.append((None,after))
            rows.append(cells)
            previous=current
        lines=[]
        for row in rows:
            cells=[]
            for cell,count in row:
                if cell is None:
                    cells.append(f'<td colspan="{count}"></td>')
                    continue
                parts=[]
                for item in cell:
                    if item.tag==qn("w:p"):
                        parts.append(self.paragraph(item)[0])
                    elif item.tag==qn("w:tbl"):
                        parts.append(self.table(item))
                value="<br/>".join(parts)
                if self.md:
                    cells.extend([value]+[""]*(count-1))
                else:
                    height=spans.get(cell,1)
                    attr=f' rowspan="{height}"' if height>1 else ""
                    cells.append(f'<td colspan="{count}"{attr}>{value}</td>')
            if self.md:
                lines.append("| "+" | ".join(cells)+" |")
                if len(lines)==1:
                    lines.append("|"+"---|"*len(cells))
            else:
                lines.append("<tr>"+"".join(cells)+"</tr>")
        return "\n".join(lines) if self.md else '<div class="scroll"><table><tbody>'+"".join(lines)+"</tbody></table></div>"

    def chapters(self):
        title="正文"
        blocks=[]
        for element in self.doc.element.body:
            if element.tag==qn("w:tbl"):
                blocks.append(self.table(element))
            elif element.tag==qn("w:p"):
                text,plain=self.paragraph(element)
                if not text.strip():
                    continue
                style=Paragraph(element,self.doc).style
                match=re.fullmatch(r"(?:Heading|标题)\s*([1-9])",style.name if style else "",re.I)
                level=min(6,int(match[1])) if match else 0
                if not level and (element.find(qn("w:pPr")+"/"+qn("w:numPr")) is not None
                                  or style and style.name.startswith(("List Bullet","List Number"))):
                    text=("- " if self.md else "• ")+text
                if level==1 and plain:
                    if blocks:
                        yield title,"\n\n".join(blocks)
                        blocks=[]
                    title=plain
                tag=f"h{level}" if level else "p"
                blocks.append((("#"*level+" " if level else "")+text) if self.md else f"<{tag}>{text}</{tag}>")
        if self.field_depth:
            raise ValueError("域结构不完整")
        if blocks:
            yield title,"\n\n".join(blocks)

    def write(self):
        chapters=list(self.chapters())
        if not chapters:
            raise ValueError("未找到可读取正文")
        if self.md:
            self.target.write_text("\n\n".join(body for _,body in chapters),encoding="utf8")
        elif self.target.suffix==".epub":
            scan_reader.write_epub(self.target,chapters,((p.name,p) for p in self.assets.values()))
        elif self.target.suffix==".html":
            with self.target.open("x",encoding="utf8") as f:
                f.write("""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>图文阅读版</title><style>""")
                f.write(scan_reader.CSS+'</style></head><body><nav id="toc">')
                for i,(title,_) in enumerate(chapters,1):
                    f.write(f'<a href="#p{i}">{escape(title)}</a>')
                f.write("</nav>")
                for i,(_,body) in enumerate(chapters,1):
                    f.write(f'<article id="p{i}">{body}<a class="back" href="#toc">返回目录</a></article>')
                f.write("</body></html>")
        else:
            raise ValueError("不支持的格式")

if __name__=="__main__":
    Reader(Path(sys.argv[1]),Path(sys.argv[2])).write()
