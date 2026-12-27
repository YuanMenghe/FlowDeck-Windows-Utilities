"""Conservative local text offsets. Never render HTML, follow links or read media."""
import html
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import tempfile
import harness

EXTENSIONS = ('.md','.markdown','.html','.htm')
_SKIP = set('script style code pre kbd samp math svg template noscript textarea iframe object canvas'.split())
_VOID = set('area base br col embed hr img input link meta param source track wbr'.split())
_URL = re.compile(r'(?:[a-z][\w+.-]*://|www\.|mailto:|data:)\S+|[\w.+-]+@[\w.-]+\.\w+',re.I)
_PROTECT = re.compile(_URL.pattern+r'|&(?:#x[\da-f]+|#\d+|\w+);|'+harness.SLOT.pattern,re.I)
_MD_TOKENS = re.compile(r'\\.|[*_~|#]+|(?<!\w)!(?=\[)|\$\$?[^$\n]+\$\$?|'
                        r'(?<!\w)__(?!\w)|\[\^[^\]]+\]|\[\[[^\]]*\]\]')
_PREFIX = re.compile(r'^(?:[ \t]*>[ \t]?)*[ \t]*(?:(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?|#{1,6}\s+)?')
_FENCE = re.compile(r'^(?:[ \t]*>[ \t]?)*[ \t]*(\x60{3,}|~{3,})(.*)$')
_LINE = re.compile(r'[^\r\n]+')
_ESCAPE = re.compile(r'([\\\x60*_{}\[\]()<>|~#!$])')


class TextError(Exception):
    pass


class _Visible(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.skip=[]
        self.spans=[]
        self.offsets=[0]+[m.end() for m in re.finditer('\n',source)]
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        flags=dict(attrs)
        if tag not in _VOID and (self.skip or tag in _SKIP or 'hidden' in flags or
                                flags.get('translate')=='no' or flags.get('aria-hidden')=='true'):
            self.skip.append(tag)

    def handle_endtag(self,tag):
        if self.skip and tag==self.skip[-1]:
            self.skip.pop()

    def handle_startendtag(self,tag,attrs):
        pass

    def handle_data(self,data):
        if self.skip:
            return
        row,col=self.getpos()
        start=self.offsets[row-1]+col
        self.spans.append((start,start+len(data)))


def _close(s, pos, left, right):
    depth=1
    i=pos+1
    while i<len(s):
        if s[i]=='\\':
            i+=2
            continue
        if s[i]==left:
            depth+=1
        elif s[i]==right:
            depth-=1
            if depth==0:
                return i+1
        i+=1
    return len(s)


def _mask_md(source):
    # Mark protected text before HTML parsing so that code examples containing
    # '<script>' cannot hide the rest of the document. Keep offsets intact.
    mask=bytearray(len(source))
    def hide(a,b):
        mask[a:b]=b'\1'*(b-a)
    fence=None
    front=None
    math=False
    for line in _LINE.finditer(source):
        s=line.group()
        m=_FENCE.match(s)
        if line.start()==0 and s.strip() in ('---','+++'):
            front=s.strip()
        elif front and s.strip() in (front,'...'):
            front=None
            hide(*line.span())
            continue
        if front:
            hide(*line.span())
            continue
        if fence:
            if m and m[1][0]==fence[0] and len(m[1])>=len(fence) and not m[2].strip():
                fence=None
            hide(*line.span())
            continue
        if m:
            fence=m[1]
            hide(*line.span())
            continue
        if s.strip()=='$$':
            math=not math
            hide(*line.span())
            continue
        if math or re.match(r'^(?: {4}|\t| {0,3}\[[^\]]+\]:| {0,3}\{[:%])',s):
            hide(*line.span())
            continue
        hide(line.start(),line.start()+_PREFIX.match(s).end())
    i=0
    while i<len(source):
        if mask[i]:
            i+=1
            continue
        if source[i]=='\\':
            end=min(i+2,len(source))
            hide(i,end)
            i=end
            continue
        if source[i]=='\x60':
            j=i+1
            while j<len(source) and source[j]=='\x60':
                j+=1
            k=source.find(source[i:j],j)
            end=len(source) if k<0 else k+j-i
            hide(i,end)
            i=end
            continue
        if source[i]=='[':
            end=_close(source,i,'[',']')
            image=i>0 and source[i-1]=='!'
            if source[end:end+1]=='(':
                last=_close(source,end,'(',')')
                hide(end,last)
                if image:
                    hide(i-1,end)
                    i=last
                else:
                    hide(i,i+1)
                    hide(end-1,end)
                    i+=1
            else:
                # Shortcut and reference-style labels form part of link identity.
                last=_close(source,end,'[',']') if source[end:end+1]=='[' else end
                hide(i-1 if image else i,last)
                i=last
            continue
        i+=1
    for m in _MD_TOKENS.finditer(source):
        hide(*m.span())
    return ''.join(' ' if mask[i] and c not in '\r\n' else c for i,c in enumerate(source)),mask


def _spans(source, markdown, *, include_numeric=False):
    masked,mask=_mask_md(source) if markdown else (source,bytearray(len(source)))
    for start,end in _Visible(masked).spans:
        # Preserve URL and template spans even when they include '_' or '*'.
        for m in _PROTECT.finditer(source,start,end):
            mask[m.start():m.end()]=b'\1'*(m.end()-m.start())
        for m in re.finditer(b'\x00+',mask[start:end]):
            for line in _LINE.finditer(source,start+m.start(),start+m.end()):
                value=line.group().strip()
                if value and (include_numeric or any(c.isalpha() for c in value)):
                    left=line.start()+len(line.group())-len(line.group().lstrip())
                    yield left,left+len(value)


_INLINE_TAG=re.compile(r"</?(?:b|i|strong|em|span|u|mark|sub|sup|small|a)(?:\s[^<>]*)?>",re.I)
_ENTITY=re.compile(r"&(?:#x[\da-f]+|#\d+|\w+);",re.I)


def _check_inline(source,changes,md):
    """Rejoin styled measurements locally, never sending numeric-only fragments."""
    from doc_translate import check_measures,Error
    before,after=[],[]
    def verify():
        if len(before)>1 and before!=after:
            try:check_measures("".join(before),"".join(after))
            except Error as exc:raise TextError(str(exc)) from None
        before.clear()
        after.clear()
    last=0
    # Stream the verification pass instead of keeping every numeric fragment
    # from a large table alive throughout translation.
    for a,b in _spans(source,md,include_numeric=True):
        if before:
            gap=source[last:a]
            # Keep table cells, code, hidden text and block elements separate.
            join=None
            if len(gap)<=2048 and "\n" not in gap and "\r" not in gap:
                gap=_INLINE_TAG.sub("",gap)
                if md:gap=re.sub(r"[*_~]+","",gap)
                if not _ENTITY.sub("",gap).strip():
                    join=html.unescape(gap)
            if join is None:verify()
            else:
                before.append(join)
                after.append(join)
        original=source[a:b]
        before.append(original)
        after.append(changes.get(a,original))
        last=b
    verify()


def _render(value,markdown):
    if not value.strip() or re.search(r'[\x00-\x1f]',value):
        raise TextError("译文空白或含额外换行")
    value=html.escape(value.strip(),quote=False)
    if markdown:
        value=_ESCAPE.sub(r'\\\1',value)
        value=re.sub(r'^([-+])(?=\s)',r'\\\1',value)
        value=re.sub(r'^(\d+)\.(?=\s)',r'\1\\.',value)
    return value


def translate_text(source, dest, translate, bilingual=False):
    source,dest=Path(source),Path(dest)
    if source.suffix.lower() not in EXTENSIONS or source.suffix.lower()!=dest.suffix.lower():
        raise TextError("请另存为相同格式")
    if dest.exists() or dest.is_symlink() or not dest.parent.is_dir():
        raise TextError("输出文件已存在或目录不可用")
    if source.stat().st_size>8*1024**2:
        raise TextError("文本文件超过 8 MB")
    raw=source.read_bytes()
    bom=b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b''
    try:
        text=raw.decode('utf-8-sig')
    except UnicodeError:
        raise TextError("请先将文本另存为 UTF-8") from None
    md=source.suffix.lower() in ('.md','.markdown')
    spans=list(_spans(text,md))
    changes={}
    if not spans:
        raise TextError("没有可翻译的文字")
    if any(b-a>6000 for a,b in spans):
        raise TextError("单段文字超过 6000 字，请先分段")
    parts=[]
    i=cursor=batches=0
    while i<len(spans):
        batch=[]
        size=0
        while i<len(spans) and len(batch)<32:
            a,b=spans[i]
            size+=b-a
            if size>6000:
                break
            batch.append({'id':f'b{i+1}','text':text[a:b]})
            i+=1
        try:
            out=translate([dict(block) for block in batch])
            harness.validate(batch,{'blocks':out})
        except harness.Failure as e:
            raise TextError(str(e)) from None
        except Exception:
            raise TextError("翻译服务未完成当前批次") from None
        batches+=1
        for (a,b),item in zip(spans[i-len(batch):i],out):
            value=item['text']
            old=text[a:b]
            if harness.NUM.findall(value)!=harness.NUM.findall(old):
                raise TextError("译文数字顺序改变")
            import doc_translate
            try:
                doc_translate.check_measures(old,value)
            except doc_translate.Error as exc:
                raise TextError(str(exc)) from None
            parts.append(text[cursor:a])
            if old==value:
                parts.append(old)
            else:
                changes[a]=value.strip()
                parts.append((old+' / ' if bilingual else '')+_render(value,md))
            cursor=b
    parts.append(text[cursor:])
    if changes and re.search(r"[\d(（\[]",text):
        _check_inline(text,changes,md)
    fd,tmp=tempfile.mkstemp(dir=dest.parent,suffix='.tmp')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(bom+''.join(parts).encode('utf-8'))
        if os.name=='nt':
            os.rename(tmp,dest)
        else:
            os.link(tmp,dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return dict(path=str(dest),blocks=len(spans),batches=batches,warnings=[])
