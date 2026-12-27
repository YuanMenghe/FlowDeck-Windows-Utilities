"""Offline, single-file reader for one SiYuan Markdown document."""
import base64
import io
import re
import secrets
import shutil
import subprocess
from html import escape
from html.parser import HTMLParser
from urllib.parse import unquote
from collections.abc import Callable

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f6f8fb;color:#20354a;font:16px/1.9 "Segoe UI","Microsoft YaHei UI",sans-serif}
main{max-width:1120px;margin:0 auto;padding:56px 32px;display:grid;grid-template-columns:185px minmax(0,1fr);gap:46px}
aside{position:sticky;top:48px;align-self:start;max-height:80vh;overflow:auto;padding-top:12px}
aside b,small{font-size:12px;font-weight:600;letter-spacing:.14em;color:#52778d}
aside a{display:block;text-decoration:none;padding:6px 0;font-size:14px;color:#466078;overflow-wrap:anywhere}
aside a:hover{color:#09669b;text-decoration:underline}
aside span{display:inline-block;width:30px;color:#749baa;font:12px monospace}
article{min-width:0;background:white;border:1px solid #e6ebf0;border-radius:20px;padding:clamp(24px,5vw,64px);overflow-wrap:anywhere}
header{margin-bottom:36px;padding-bottom:30px;border-bottom:1px solid #e4ebf2}
header i{display:inline-block;background:#68bfae;width:10px;height:10px;border-radius:50%;margin-right:10px;box-shadow:15px 0 #8eade4,30px 0 #f6c27c}
header small{margin-left:36px}
h1,h2,h3,h4,h5,h6{line-height:1.45;color:#152f47;scroll-margin-top:32px;margin:1.6em 0 .5em}
h1{font-size:clamp(27px,4vw,38px);margin:.45em 0 0;letter-spacing:-.025em}
h2{font-size:23px}h3{font-size:20px}
p{margin:.7em 0 1.25em}
.task-state{display:inline-block;font:1.1em/1 "Segoe UI Symbol",sans-serif;vertical-align:-.04em}
.task-state.done{color:#176a5c}
ul>li:has(> .task-state:first-child),ul>li:has(> p:first-child > .task-state:first-child){list-style:none}
blockquote{margin:24px 0;padding:10px 20px;background:#ecf7f4;color:#235548;border-left:3px solid #78c0b1;border-radius:0 10px 10px 0}
blockquote p{margin:.4em 0}
section,pre{max-width:100%;overflow:auto;overscroll-behavior-x:contain}
section:focus-visible,aside a:focus-visible{outline:2px solid currentColor;outline-offset:3px}
table{border-collapse:collapse;width:100%;font-size:15px;white-space:nowrap}
td,th{text-align:left;padding:10px 16px;border-bottom:1px solid #e0e8f1}th{background:#eff4fb;color:#34577a}
pre,code{background:#f1f4f8;padding:2px 5px;border-radius:6px}pre{padding:16px}
img,svg.shared{max-width:100%;height:auto;vertical-align:middle}figure{margin:1em 0}
.photo,.viewport{display:block;max-width:100%}
.viewport{overflow:auto;max-height:72vh;overscroll-behavior-x:contain}
.viewport:focus-visible{outline:2px solid currentColor;outline-offset:2px}
.photo input{accent-color:#257568}
.photo label{font-size:14px;cursor:pointer;padding:6px;display:inline-block}
.photo input:checked~.viewport :is(img,svg.shared){max-width:none}
.gaps{margin-bottom:18px;max-height:32vh;overflow:auto}.gaps a{display:inline-block;margin:0 10px 0 0}
.missing{display:inline-block;background:#fff1ce;color:#704711;border-radius:6px;scroll-margin-top:22vh}
.missing:target{outline:3px solid #db9436;outline-offset:3px}
@media print{.photo input,.photo label{display:none}.viewport{max-height:none;overflow:visible}.photo .viewport :is(img,svg.shared),.photo input:checked~.viewport :is(img,svg.shared){max-width:100%;max-height:90vh}}
hr{border:0;border-top:1px solid #e4ebf2}footer{margin-top:50px;color:#61778d;font-size:13px}
.reader-nav{display:none}
@media screen and (max-width:810px){
 main{display:block;padding:0 16px 16px;background:inherit}
 aside{position:static;max-height:34vh;overflow:auto;margin:0 8px 18px;padding:0}
 aside>b,aside:not(:has(a)){display:none}
 aside a{display:block;padding:9px 0;max-width:100%}
 aside .gaps{max-height:none;overflow:visible;margin-bottom:6px}
 article{padding:22px}
 .reader-nav{display:flex;position:sticky;top:0;z-index:1;background:inherit;justify-content:space-between;align-items:center}
 .reader-nav a{padding:10px 8px;font-size:14px;text-decoration:none;color:inherit;font-weight:600}
 .reader-nav a:hover{text-decoration:underline}
 .reader-nav a:focus-visible,aside:focus-visible{outline:2px solid currentColor;outline-offset:-2px}
 html{scroll-padding-top:52px}
 #reader-start{scroll-margin-top:28px}
}
@media print{aside,footer{display:none}main,article{display:block;padding:0;border:0}body{background:white}tr,blockquote{break-inside:avoid}table{white-space:normal}}
"""

# Theme declarations apply only on screens so printed copies stay light.
THEMES = ("浅色","暖纸","深色")
_STYLES = {
    "浅色":"",
    "暖纸":"""@media screen{
        body{color:#453e35;background:#ede7db}
        article{background:#fffbf1;border-color:#e5d9c7}
        h1,h2,h3,h4,h5,h6{color:#493426}
        aside a,aside b,small,footer{color:#78553a}
        aside a:hover,aside span{color:#98512b}
        header,td,th,hr{border-color:#e6dac5}
        blockquote{color:#4d472a;background:#f5eed8;border-color:#b39156}
        th,pre,code{background:#f3eadb;color:#5d422e}
    }""",
    "深色":"""@media screen{
        :root{color-scheme:dark}
        .task-state.done{color:#91e1cb}
        body{color:#dce6f2;background:#101721}
        article{background:#192331;border-color:#304257}
        h1,h2,h3,h4,h5,h6{color:#f4f8fd}
        aside a{color:#c1d3ea}
        aside b,small,footer,aside span{color:#9eb9d4}
        aside a:hover{color:#91e1cb}
        header,td,th,hr{border-color:#34475c}
        blockquote{color:#c1efdf;background:#1c3938;border-color:#6ec5ae}
        th,pre,code{background:#24364a;color:#cfe5ff}
    }""",
}

# Keep the reader completely inert. Do not let through attributes from Pandoc
# (including links, identifiers and styles) or trust Markdown's raw HTML.
TAGS = set("p strong b i em del s u sub sup code pre ul ol li blockquote figure figcaption table caption thead tbody tfoot tr td th br hr".split())
HEADINGS = set("h1 h2 h3 h4 h5 h6".split())
# Keep quoted values (including spaces) together. A table boundary or
# Chinese sentence delimiter ends a bare value, not punctuation like @.
SECRET_LABEL = (
    r"(?:authorization|api[ _-]?(?:key|token|密钥|令牌)|(?:access|refresh|auth)[ _-]?token|"
    r"token|password|bearer|access[ _-]?auth[ _-]?code|(?:app|client|api)[ _-]?secret|"
    r"(?:应用|客户端)?密钥(?:[（(](?:app|client|api)[ _-]?secret[）)])?|"
    r"(?:访问|下载|解压)?密码|(?:下载|访问)?口令|(?:网盘)?提取码|访问令牌|令牌|访问授权码|授权码)"
)
ASSIGNMENT = (
    SECRET_LABEL
    + r"""[ \t*_'"\x60]*(?:[:=：]|(?:是|为(?!什么)|\bis\b)(?:[ \t]*[:=：])?)"""
    r"""[ \t]*(?:(?:bearer|token)[ \t]+)?"""
    r"""(?:"[^"\r\n|]+"|'[^'\r\n|]+'|“[^”\r\n|]+”|[^\s|，。；）]+)"""
)

# Recognize home and sync folders as written. Never expand a variable or read
# a local directory when preparing a share.
PROFILE_VAR = (
    r"(?:userprofile|appdata|localappdata|programdata|public|temp|tmp|home|"
    r"homepath|onedrive(?:commercial|consumer)?|icloudDrive|dropbox)"
)
PROFILE_PATH = (
    rf"(?:~|%{PROFILE_VAR}%|\$(?:env:)?{PROFILE_VAR}|\$\{{(?:env:)?{PROFILE_VAR}\}})[\\/]"
)
# A plain "API" can also mean documentation. Only treat a long, unbroken
# value next to that short label as a credential.
API_VALUE = (r"(?:[a-z0-9_+.-]{16}|(?=[a-z0-9_+./=-]{12})[a-z_+./=-]{0,15}[0-9])"
             r"[^\s|，。；）]*")
SHORT_API = r"""(?<![a-z0-9_])api[ \t*_'"`]*[:=：][ \t*_'"`“]*""" + API_VALUE
PRIVATE = re.compile(
    "(?i)" + ASSIGNMENT + "|" + SHORT_API + "|"
    # Local paths can contain literal spaces. Match file URIs before generic URLs.
    rf"(?:{PROFILE_PATH}|file:/+|(?<![a-z0-9])[a-z]:[\\/]|\\{{1,2}}[\w.-]+\\"
    r"|(?<![a-z0-9:/])//[\w.-]+/|(?<![a-z0-9./])/(?:volume\d+|home|users|mnt|data/assets)/)[^\r\n，。；）]+"
    r"|(?<![a-z0-9_.-])(?:[\w-]{1,63}\.){1,12}(?:local|lan|internal|ts\.net)(?![a-z0-9_-])[^\s，。；）]*"
    r"|(?:[a-z][a-z0-9+.-]{0,31}://|www\.|assets/|localhost\b)[^\s，。；）]*"
    r"|(?<![a-z0-9_.-])(?:[a-z0-9-]{1,63}\.){0,12}[a-z][a-z0-9-]{0,62}:(?:[0-9]{1,5}(?=[/?#])[^\s，。；）]*|6806(?![0-9]))"
    r"|(?<!\d)(?:10|127)\.\d{1,3}(?:\.\d{1,3})?(?=:\d|/)[^\s，。；）]*"
    r"|(?<!\d)(?:(?:127|10)\.\d{1,3}|169\.254|192\.168|172\.(?:1[6-9]|2\d|3[01])"
    r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\d)[^\s，。；）]*"
    r"|\[?(?:(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f]*:|::(?:1\b|ffff:))[^\s，。；）]*"
    r"|(?:authorization|(?:api[_ -]?)?(?:key|token)|bearer|password|access[_-]?auth[_-]?code|密钥|密码)\b[\"'\s:=：]+(?:bearer\s+|token\s+)?[a-z0-9_+./=-]+"
    r"|\b(?:sk-[\w-]{12,}|\d{14}-[a-z0-9]{7}|[a-z0-9_-]{32,})\b"
)

# Detect common credentials before Markdown divides a label and value across
# emphasis, inline code, or multiple generated HTML elements.
CREDENTIAL = re.compile(
    "(?i)" + ASSIGNMENT + "|"
    r"(?:authorization|api[ _-]?(?:key|token)|token|password|bearer|access[_-]?auth[_-]?code|密钥|密码)"
    r"(?:[\s*`_'\"=:：])+(?:(?:bearer|token)\s+)?[a-z0-9_+./=-]{4,}"
)


# Ignore discretionary breaks and invisible formatting for matching only.
# Keep original positions so unrelated emoji sequences and scripts survive.
INVISIBLE = re.compile(r"[\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
BREAKS = re.compile(INVISIBLE.pattern + r"|&(?:#[0-9]{1,8}|#[xX][0-9a-fA-F]{1,6}|[a-zA-Z]{2,32});")


def break_spans(text):
    # Mistune may escape a literal character reference where Pandoc decodes it.
    from html import unescape
    for mark in BREAKS.finditer(text):
        if len(mark[0]) == 1 or INVISIBLE.fullmatch(unescape(mark[0])):
            yield mark.span()


def without_breaks(text):
    chunks = []
    cursor = 0
    for left, right in break_spans(text):
        chunks.append(text[cursor:left])
        cursor = right
    return "".join(chunks) + text[cursor:]


def contains_asset_name(label, name):
    # SiYuan may append its block ID before the extension while keeping
    # the pre-upload filename as the visible link label.
    from unicodedata import normalize
    def fold(value):
        return normalize("NFC", without_breaks(value)).casefold()
    stored = fold(name)
    original = re.sub(r"-[0-9]{14}-[a-z0-9]{7}(?=\.[^./\\]+$)", "", stored)
    # Client._multipart replaces the basename with a random token. Markdown
    # still displays the original name, so matching the stored basename fails.
    uploaded = re.fullmatch(r"flowdeck-[0-9a-f]{16}(\.[a-z0-9]+)",original)
    visible = without_breaks(label)
    for text in (fold(visible), fold(unquote(visible))):
        if uploaded and text.rstrip().endswith(uploaded[1]):
            return True
        if stored and stored in text:
            return True
        if original != stored and not original.startswith(".") and original in text:
            return True
    return False


# Copied NAS paths can contain literal spaces. A URL match can stop at the
# first space before the filename, so also scan the asset path independently
# and merge overlapping ranges, including after Markdown removes one slash.
NETWORK_PATH = re.compile(
    r"(?i)(?:(?:smb|cifs|webdavs?|davs?)://[^\s/，。；）]+/"
    r"|(?<![a-z0-9./])/share/|(?<![a-z0-9_-])assets/"
    r"|\\{1,2}[\w.-][\w .-]{0,62}\\)"
    # A dot followed by spaces can be inside a folder name (e.g. Team.v2 Files).
    # Use the same path boundaries as local drive letters.
    r"[^\r\n，。；）]+"
)


def visible_spans(text):
    ordinary = (m.span() for m in PRIVATE.finditer(text))
    if "/" not in text and "\\" not in text:
        yield from ordinary
        return
    yield from merged_spans(ordinary, (m.span() for m in NETWORK_PATH.finditer(text)))


def literal_spans(text):
    original = visible_spans(text)
    if not BREAKS.search(text):
        yield from original
        return
    from array import array
    offsets = array("I")
    cursor = 0
    for left, right in break_spans(text):
        offsets.extend(range(cursor, left))
        cursor = right
    if not cursor:
        yield from original
        return
    offsets.extend(range(cursor, len(text)))
    folded = ((offsets[start], offsets[end-1]+1)
              for start,end in visible_spans(without_breaks(text)))
    # Keep both interpretations. Joining adjacent words may erase a boundary.
    yield from merged_spans(original, folded)


def merged_spans(original, folded):
    from heapq import merge
    start = end = -1
    for left, right in merge(original, folded):
        if left > end:
            if end >= 0:
                yield start, end
            start = left
        end = max(end, right)
    if end >= 0:
        yield start, end


# Fold printable ASCII escapes only for matching. Encoded whitespace stays
# inside the URL, so a filename after %20 is hidden along with the server.
URL_ESCAPE = re.compile(r"%(?:25)?(?:2[1-9a-fA-F]|[3-6][0-9a-fA-F]|7[0-9a-eA-E])")


def escaped_spans(text):
    from array import array
    # Map invisible separators as well, even when they split a %HH escape.
    if BREAKS.search(text):
        compact = without_breaks(text)
        if compact != text and URL_ESCAPE.search(compact):
            cursor = 0
            positions = array("I")
            for left,right in break_spans(text):
                positions.extend(range(cursor,left))
                cursor = right
            positions.extend(range(cursor,len(text)))
            mapped = ((positions[left],positions[right-1]+1)
                      for left,right in decoded_spans(compact))
            yield from merged_spans(decoded_spans(text),mapped)
            return
    yield from decoded_spans(text)


def mapped_spans(text, pattern, decode, find):
    """Fold one escape into one character, keeping original span boundaries."""
    from array import array
    offsets = array("I", [0])
    cursor = 0
    def fold(mark):
        nonlocal cursor
        char = decode(mark[0])
        if len(char) != 1:
            return mark[0]
        offsets.extend(range(cursor+1, mark.start()+1))
        cursor = mark.end()
        offsets.append(cursor)
        return char
    decoded = pattern.sub(fold, text)
    boundary = len(offsets)-1
    def original(pos):
        return offsets[pos] if pos <= boundary else cursor+pos-boundary
    for left, right in find(decoded):
        yield original(left), original(right)


def decoded_spans(text):
    yield from mapped_spans(text, URL_ESCAPE, lambda value: chr(int(value[-2:],16)), literal_spans)


def address_spans(text):
    if "%" not in text or not (URL_ESCAPE.search(text) or BREAKS.search(text)):
        yield from literal_spans(text)
        return
    yield from merged_spans(literal_spans(text), escaped_spans(text))


# Match East Asian input variants without changing the displayed text or the
# offsets into Markdown fragments. Keep Chinese sentence delimiters as boundaries.
WIDTH_MAP = {n:n-0xfee0 for n in range(0xff01,0xff5f) if chr(n) not in "，；）"}
WIDTH_MAP[ord("｡")] = ord(".")
WIDTH_MARK = re.compile(r"[\uff01-\uff5e｡]")
HOST_DOT = re.compile(r"(?<=\d)。(?=\d)|(?<=[\w-])。(?=(?:lan|local|internal|ts[.。]net|net)\b)",re.I)


def match_width(text):
    if WIDTH_MARK.search(text):
        text = text.translate(WIDTH_MAP)
    return HOST_DOT.sub(".",text) if "。" in text else text


def width_spans(text):
    folded = match_width(text)
    if folded == text:
        yield from address_spans(text)
    else:
        yield from merged_spans(address_spans(text),address_spans(folded))


def private_spans(text):
    # A Markdown engine may leave character references literal, especially
    # inside code. Decode only for matching, never for the output HTML.
    if "&" in text and BREAKS.search(text):
        from html import unescape
        yield from merged_spans(width_spans(text),mapped_spans(text,BREAKS,unescape,width_spans))
    else:
        yield from width_spans(text)


def suggested_name(title):
    if ("\n" in title or "\r" in title or next(private_spans(title), None)
            or CREDENTIAL.search(without_breaks(title))):
        return "思源笔记"
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", title)[:75].strip(" .")
    if re.match(r"(?i)^(?:con|aux|nul|prn|com\d|lpt\d)(?:\.|$)", name):
        return "思源笔记"
    return name or "思源笔记"


ATTACHMENT = re.compile(r"assets/[\w()+,@\[\] -][\w .()+,@\[\]\-]{0,220}\.(pdf|txt|docx|xlsx|pptx)",re.I)


# SiYuan can attach quoted attributes to inline content. Remove these before
# Markdown turns embedded links or markup into separate elements. A quoted
# value may contain braces, but must never consume the following paragraph.
INLINE_ATTRIBUTES = re.compile(
    r"""\{:(?:[ \t]+[\w.-]+[ \t]*=[ \t]*(?:"(?:[^"\\\r\n]|\\[^\r\n])*"|'(?:[^'\\\r\n]|\\[^\r\n])*'))+[ \t]*\}"""
)


ATTRIBUTES = re.compile(
    r"(?m)^(?P<indent>[ \t]*)(?:" + INLINE_ATTRIBUTES.pattern +
    r"|\{:[^{}\r\n]*\})[ \t]*\r?$|" + INLINE_ATTRIBUTES.pattern
)


def strip_attributes(markdown, reader, exe):
    if "{:" not in markdown:
        return markdown
    examples = set()
    # Let the same Markdown engine resolve nested fences, escaped delimiters
    # and variable-length code spans. The probe never reads an attachment.
    if any(s in markdown for s in ("`", "~~~", "\n    ", "\n\t")) or markdown.startswith(("    ", "\t")):
        nonce = secrets.token_hex(8)
        marker = re.compile(nonce + r"([0-9]+)Z")
        def mark(match):
            return (match["indent"] or "") + f"{nonce}{match.start()}Z"
        probe, count = ATTRIBUTES.subn(mark, markdown)
        if count:
            class Code(HTMLParser):
                inside = False
                def handle_starttag(self, tag, attrs):
                    if tag == "code": self.inside = True
                def handle_endtag(self, tag):
                    if tag == "code": self.inside = False
                def handle_data(self, text):
                    if self.inside:
                        examples.update(int(m[1]) for m in marker.finditer(text))
            code = Code()
            code.feed(markdown_html(probe, exe))
            code.close()

    def clean(match):
        if match.start() in examples:
            return match[0]
        reader.warn("已去掉思源块属性" if match["indent"] is not None else
                    "已去掉思源行内属性，请复核原图尺寸和排版")
        return ""

    return ATTRIBUTES.sub(clean, markdown)


def attachment_link(number,path,page=None):
    ext=ATTACHMENT.fullmatch(path)[1].lower()
    jump=f"#page={page}" if ext=="pdf" and type(page) is int and 0<page<=999999 else ""
    label=f" · 第 {page} 页" if jump else ""
    return f'<a target="_blank" rel="noopener noreferrer" href="attachments/file-{number:03}.{ext}{jump}">〔附件 {number:02} · {ext.upper()}{label}〕</a>'


class TablePrivacy:
    """Track credential headers and label/value pairs in one table only."""
    label = re.compile(SECRET_LABEL, re.I)

    def __init__(self):
        self.row = 0
        self.occupied = {}
        self.private = set()
        self.adjacent = {}
        self.api_columns = set()
        self.api_adjacent = {}
        self.api_value = False
        self.columns = ()
        self.text = ""
        self.new_row()

    def new_row(self):
        self.row += 1
        self.col = 0
        self.last_header = ()
        self.last_api_header = ()

    def begin(self, tag, width, height):
        # A row header (<th>Password</th><td>...</td>) labels the
        # following value, not the first column of all subsequent rows.
        row_label = bool(self.last_header) and tag == "td"
        if row_label:
            self.private.difference_update(self.last_header)
        api_label = bool(self.last_api_header) and tag == "td"
        if api_label:
            self.api_columns.difference_update(self.last_api_header)
        self.last_api_header = ()
        self.last_header = ()
        while self.occupied.get(self.col, 0) >= self.row:
            self.col += 1
        self.end_row = self.row + height - 1
        # Bound state for hostile or malformed colspan/rowspan attributes.
        if self.col + width > 4096:
            self.col = 4096
            self.columns = ()
            return True
        self.columns = range(self.col, self.col + width)
        self.api_value = (api_label or self.api_adjacent.get(self.col,0) >= self.row
                          or not self.api_columns.isdisjoint(self.columns))
        mask = row_label or self.adjacent.get(self.col, 0) >= self.row or not self.private.isdisjoint(self.columns)
        if height > 1:
            for col in self.columns:
                self.occupied[col] = self.end_row
        self.col += width
        self.text = ""
        return mask

    def finish(self, tag):
        from html import unescape
        name = re.sub(r"[\s_：:-]", "", match_width(without_breaks(unescape(self.text))))
        if self.columns and self.label.fullmatch(name):
            if tag == "th":
                self.last_header = self.columns
                self.private.update(self.columns)
            else:
                self.adjacent[self.col] = self.end_row
        elif self.columns and name.lower()=="api":
            if tag=="th":
                self.last_api_header=self.columns
                self.api_columns.update(self.columns)
            else:
                self.api_adjacent[self.col]=self.end_row
        self.columns = ()
        self.text = ""


class Reader(HTMLParser):
    def __init__(self, read_asset, candidates=None, selected=()):
        super().__init__()
        self.read_asset = read_asset
        self.candidates = candidates
        self.selected = selected
        self.asset_label = None
        self.attachment_pages = {}
        self.suppressed = None
        self.warnings = {}
        self.parts, self.headings = [], []
        self.heading = None
        self.used = 0
        self.runs = []
        self.image_number = 0
        self.assets = {}
        self.images = {}
        self.figures = []
        self.missing = {}
        self.gap_chapters = {}
        self.failed_assets = {}
        self.tables = []
        self.mask_depth = 0
        self.reason = ""

    def warn(self, message):
        self.warnings[message] = self.warnings.get(message, 0) + 1

    def clean(self, text):
        parts = []
        cursor = 0
        for start, end in private_spans(text):
            parts.extend((text[cursor:start], "〔已隐藏〕"))
            cursor = end
        if parts:
            self.warn("已隐藏疑似地址、标识或凭据，请复核")
        return "".join(parts) + text[cursor:]

    def image(self, path):
        path = unquote(path).removeprefix("./")
        self.reason="外部来源或不支持的图片路径"
        # Use the decoded, single-file asset name. SiYuan can retain punctuation
        # from the original filename, including in names with upload suffixes.
        if not self.read_asset or not re.fullmatch(r"assets/[\w .()+,@\[\]-]+\.(?:png|jpe?g|gif|webp|bmp)", path, re.I):
            raise ValueError()
        # Paths and failures live only during this parse, never in the draft.
        if path not in self.assets:
            try:
                self.reason="已达到图片总量上限"
                if self.used >= 24_000_000:raise ValueError()
                self.reason="无法读取思源附件"
                data = self.read_asset(path)
                self.reason="图片损坏、过大或格式不支持"
                # Keep the per-source decoding budget, but retain each PNG once.
                image=self.encode_image(data)
                entry=(self.images.setdefault(image,image),[])
                self.figures.append(entry)
                self.assets[path]=entry
            except Exception:
                self.assets[path]=self.reason
                self.failed_assets[path]=[self.image_number]
                raise
        entry=self.assets[path]
        if isinstance(entry,str):
            self.reason=entry
            self.failed_assets[path].append(self.image_number)
            raise ValueError()
        entry[1].append((len(self.parts),self.image_number))

    def encode_image(self,data):
        from PIL import Image, ImageOps
        if len(data) > 12_000_000:
            raise ValueError()
        with Image.open(io.BytesIO(data), formats=("PNG","JPEG","GIF","WEBP","BMP")) as source:
            if source.width * source.height > 16_000_000:
                raise ValueError()
            if getattr(source,"is_animated",False):
                self.warn("动图只保留首帧")
            img = ImageOps.exif_transpose(source).convert("RGBA")
            img.info.clear()
            # A transparent PNG may retain the original RGB under a cutout.
            # Only erase invisible pixels; partial alpha must keep its exact colour.
            if img.getextrema()[3][0] == 0:
                hidden = img.getchannel("A").point([255] + [0]*255)
                img.paste((0, 0, 0, 0), (0, 0, img.width, img.height), hidden)
                del hidden
            out = io.BytesIO()
            img.save(out, format="PNG")
        if self.used + out.tell() > 24_000_000:
            self.reason="超过图片总量上限"
            raise ValueError()
        self.used += out.tell()
        return base64.b64encode(out.getvalue()).decode("ascii"), img.width, img.height

    def flush_text(self):
        # Match across emphasis, links and inline code before escaping the
        # individual fragments. Keep formatting outside the hidden spans.
        if not self.runs:
            return
        visible = "".join(text for _,text in self.runs)
        matches = private_spans(visible)
        if self.tables and self.tables[-1].api_value:
            from html import unescape
            value=match_width(without_breaks(unescape(visible)))
            if re.search(API_VALUE,value,re.I):
                matches=iter([(0,len(visible))])
        match = next(matches,None)
        if match:
            self.warn("已隐藏疑似地址、标识或凭据，请复核")
        start = 0
        for index,text in self.runs:
            end = start + len(text)
            cursor = start
            pieces = []
            while match and match[0] < end:
                if match[0] >= start:
                    pieces.extend((visible[cursor:match[0]],"〔已隐藏〕"))
                cursor = min(end,match[1])
                if match[1] > end:
                    break
                match = next(matches,None)
            pieces.append(visible[cursor:end])
            clean = escape("".join(pieces))
            self.parts[index] = clean
            if self.heading is not None:
                self.heading.append(clean)
            start = end
        self.runs.clear()

    # Only displayed block boundaries separate text. Discarded markup must
    # not split an address or credential that will render as one string.
    BLOCKS = HEADINGS | {"img"} | (TAGS - {"strong","b","i","em","del","s","u","sub","sup","code"})

    def handle_starttag(self, tag, attrs):
        if self.mask_depth:
            if tag in ("td","th"):self.mask_depth += 1
            return
        if tag in ("script","style"):
            self.suppressed=tag
            self.warn("已移除脚本或样式")
            return
        if tag in self.BLOCKS and not self.asset_label:
            self.flush_text()
        if tag=="label":
            # Pandoc wraps task text in a label. Keep its content only.
            return
        if tag=="input" and dict(attrs).get("type")=="checkbox":
            # Keep a printable snapshot, never a form control or its attributes.
            done=any(key=="checked" for key,_ in attrs)
            state,glyph,style=("已完成","☑"," done") if done else ("未完成","☐","")
            self.parts.append(f'<span class="task-state{style}" role="img" aria-label="{state}">{glyph}</span> ')
            return
        if tag in HEADINGS:
            self.heading = []
            self.parts.append(f'<h{min(6,int(tag[1])+1)} id="chapter-{len(self.headings)+1}">')
        elif tag in TAGS:
            if tag == "table":
                self.tables.append(TablePrivacy())
                self.parts.append('<section tabindex="0" aria-label="表格，可横向滚动">')
            if tag == "tr" and self.tables:
                self.tables[-1].new_row()
            if tag in ("td","th"):
                # Rebuild only bounded, unambiguous numeric spans. Never copy
                # arbitrary attributes, CSS, or event handlers into the page.
                spans=[]
                size = {}
                for key in ("rowspan","colspan"):
                    values=[v for k,v in attrs if k==key]
                    if not values:continue
                    if len(values)!=1 or not re.fullmatch(r"[1-9][0-9]{0,2}",values[0] or ""):
                        self.warn("有无效或过大的合并单元格，请复核表格")
                    elif values[0]!="1":
                        size[key] = int(values[0])
                        spans.append(f' {key}="{values[0]}"')
                self.parts.append(f"<{tag}{''.join(spans)}>")
                if self.tables and self.tables[-1].begin(tag,size.get("colspan",1),size.get("rowspan",1)):
                    self.mask_depth = 1
                    self.parts.append("〔已隐藏〕")
                    self.warn("已隐藏疑似凭据单元格，请复核表格")
                return
            if tag == "ol":
                start = dict(attrs).get("start") or ""
                if re.fullmatch(r"[0-9]{1,9}", start):
                    self.parts.append(f'<ol start="{int(start)}">')
                    return
            self.parts.append(f"<{tag}>")
        elif tag == "img":
            self.image_number += 1
            try:
                self.image(dict(attrs).get("src") or "")
                self.parts.append("")
            except Exception:
                self.missing[self.image_number]=(len(self.parts),self.reason)
                self.gap_chapters[self.image_number]=len(self.headings)+int(self.heading is not None)
                self.parts.append(f'<span class="missing" id="missing-{self.image_number}" tabindex="-1">〔图片未导出 · 第 {self.image_number} 张〕</span>')
        elif tag == "a":
            target = unquote(dict(attrs).get("href") or "")
            if target.startswith(("assets/","./assets/")):
                path=target.removeprefix("./")
                # Remove URL suffixes for label redaction, even when the link
                # is ineligible for export. Only a numeric PDF page may travel.
                basename=re.split(r"[?#]",path,1)[0].split("/")[-1]
                self.asset_label=(len(self.runs),basename)
                page=None
                jump=re.fullmatch(r"(.+\.pdf)#page=([1-9][0-9]{0,5})",path,re.I)
                if jump:
                    path,page=jump[1],int(jump[2])
                match=ATTACHMENT.fullmatch(path)
                if match and self.candidates is not None:
                    self.candidates.setdefault(path,[]).append(len(self.parts))
                    if page:self.attachment_pages[len(self.parts)]=page
                if match and path in self.selected:
                    number=self.selected.index(path)+1
                    self.parts.append(attachment_link(number,path,page))
                else:
                    self.parts.append("〔附件未导出〕")
                    self.warn("部分附件未导出，仅保留说明")
            else:
                self.warn("已移除链接地址，仅保留可见文本")
        else:
            self.warn("部分复杂格式已转为普通文字或省略")

    def handle_endtag(self, tag):
        if self.mask_depth:
            if tag in ("td","th"):self.mask_depth -= 1
            if self.mask_depth:return
        if self.tables:
            if tag in ("td","th"):
                self.flush_text()
                self.tables[-1].finish(tag)
                self.tables[-1].api_value=False
            elif tag == "table":self.tables.pop()
        if tag==self.suppressed:
            self.suppressed=None
            return
        if tag=="a":
            if self.asset_label:
                # Compare the complete visible label, including nested emphasis.
                # Keep the original runs for cross-link address filtering.
                start,name=self.asset_label
                label="".join(value for _,value in self.runs[start:])
                if contains_asset_name(label, name):
                    for i in range(start,len(self.runs)):
                        self.runs[i]=(self.runs[i][0],"")
                    self.warn("已隐藏含原文件名的附件标签")
            self.asset_label=None
        if tag in self.BLOCKS and not self.asset_label:
            self.flush_text()
        if tag in HEADINGS and self.heading is not None:
            self.parts.append(f"</h{min(6,int(tag[1])+1)}>")
            self.headings.append("".join(self.heading).strip() or "章节")
            self.heading = None
        elif tag in TAGS and tag not in ("hr","br"):
            self.parts.append(f"</{tag}>")
            if tag == "table":
                self.parts.append("</section>")

    def handle_data(self, data):
        if self.suppressed or self.mask_depth:return
        if self.tables and self.tables[-1].columns:
            table = self.tables[-1]
            if len(table.text) < 128:table.text += data[:128-len(table.text)]
        self.runs.append((len(self.parts),data))
        self.parts.append("")


def picture(n,encoded,width,height,shared=None):
    if shared is None:
        tag=f'<img alt="文中插图" src="data:image/png;base64,{encoded}">'
    else:
        # Only generated numeric IDs and re-encoded PNGs enter the SVG.
        content=(f'<image id="picture-{n}" width="{width}" height="{height}" href="data:image/png;base64,{encoded}"/>'
                 if shared==n else f'<use href="#picture-{shared}"/>')
        tag=(f'<svg class="shared" role="img" aria-label="文中插图" width="{width}" height="{height}" '
             f'viewBox="0 0 {width} {height}">{content}</svg>')
    if width<=240 and height<=480:return tag
    return (f'<span class="photo"><input type="checkbox" id="zoom-{n}" autocomplete="off">'
            f'<label for="zoom-{n}">原尺寸 · {width} × {height}</label>'
            f'<span class="viewport" role="region" aria-label="插图 {n}，可滚动" tabindex="0">{tag}</span></span>')


def render(title,markdown,read_asset=None,theme="浅色",*,candidates=None,selected=()):
    return prepare(title,markdown,read_asset,theme,candidates=candidates,selected=selected).output()


def prepare(title: str, markdown: str, read_asset: Callable[[str],bytes] | None = None,
            theme: str = "浅色", *, candidates=None, selected=()):
    if theme not in THEMES:
        raise ValueError("请选择浅色、暖纸或深色。")
    exe = shutil.which("pandoc")
    if len(markdown.encode()) > 4_000_000:
        raise RuntimeError("单篇正文超过 4 MB，请拆分后导出")
    reader = Reader(read_asset,candidates,selected)
    markdown = strip_attributes(markdown, reader, exe)
    markdown, count = CREDENTIAL.subn("〔已隐藏〕", markdown)
    if count:
        reader.warn("已隐藏疑似凭据，请复核")
    markdown, count = re.subn(r"\(\(\d{14}-[a-z0-9]{7}.*?\)\)|\{\{.*?\}\}", "〔动态内容未展开〕", markdown, flags=re.S)
    if count or re.search(r"(?m)^(?:\$\$|```(?:mermaid|echarts|math))|<[^>]+>", markdown):
        reader.warn("存在引用、公式、HTML 或图表，请检查显示结果")
    reader.feed(markdown_html(markdown, exe))
    reader.close()
    reader.flush_text()
    title, count = CREDENTIAL.subn("〔已隐藏〕", title)
    if count:
        reader.warn("已隐藏疑似凭据，请复核")
    title = escape(reader.clean(title.strip() or "未命名文档"))
    return Draft(reader,title,theme)


def markdown_html(markdown, exe):
    if exe:
        try:
            doc = subprocess.run([exe,"--sandbox","-f","gfm-raw_html","-t","html5","--wrap=none"],
                                 input=markdown.encode(), capture_output=True, timeout=30, check=True,
                                 creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).stdout.decode()
        except (OSError,subprocess.SubprocessError,UnicodeError):
            raise RuntimeError("Pandoc 转换失败，请检查安装版本或文档格式") from None
    else:
        try:
            import mistune
        except ImportError:
            raise RuntimeError("导出网页需 Pandoc 或 Mistune 3，请检查便携基础包。") from None
        class Inert(mistune.HTMLRenderer):
            def inline_html(self,html):return ""
            def block_html(self,html):
                # Reader parses this intermediate fragment and rebuilds each
                # allowed element. This is never the exported HTML.
                if re.fullmatch(r"\s*<table(?=[\s>]).*?</table\s*>\s*",html,re.I|re.S):
                    return html
                return ""
        engine=mistune.create_markdown(renderer=Inert(escape=True),plugins=["table","strikethrough","task_lists"])
        # CommonMark raw blocks end at a blank line. A standalone HTML table
        # needs to end at its closing tag instead, without eating the next
        # paragraph. Let the block parser shield fenced and indented code.
        boundary=re.compile(r"(?im)</table[ \t]*>|<table(?=[\s>])|^ {0,3}(?:```|~~~)")
        def parse_table(block,match,state):
            # Pair nested tables once per block, including malformed input
            # with many unmatched openings. Never pair across a code fence.
            if not hasattr(state,"flowdeck_tables"):
                stack=[]
                pairs=state.flowdeck_tables={}
                for tag in boundary.finditer(state.src,match.start()):
                    if tag[0].startswith("</"):
                        if stack:
                            pairs[stack.pop()]=tag.end()
                    elif tag[0].startswith("<"):
                        stack.append(tag.end())
                    else:
                        stack.clear()
            end=state.flowdeck_tables.get(match.end())
            if end is None:return None
            state.append_token({"type":"block_html","raw":state.src[match.start():end]})
            return end+1 if state.src.startswith("\n",end) else end
        engine.block.register("standalone_table",r"^ {0,3}(?i:<table)(?=[\s>])",parse_table,before="raw_html")
        doc=engine(markdown)
    return doc


def image_key(img):
    # Keep masks for a repaired image even after undo, without retaining its PNG.
    import hashlib
    return hashlib.sha256(img[0].encode("ascii")).digest()


def covered_image(img, boxes):
    """Overwrite RGBA pixels in the exported PNG. Never embed the source below a mask."""
    if not boxes:return img
    from PIL import Image
    encoded,w,h=img
    with Image.open(io.BytesIO(base64.b64decode(encoded)),formats=["PNG"]) as im:
        if im.mode!="RGBA" or im.size!=(w,h):raise ValueError("插图格式已变化。")
        for left,top,right,bottom in boxes:
            if not (0<=left<right<=w and 0<=top<bottom<=h):raise ValueError("遮挡位置超出插图。")
            im.paste((32,40,54,255),(left,top,right,bottom))
        im.info.clear()
        out=io.BytesIO()
        im.save(out,format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii"),w,h


class Draft:
    """Retain only sanitized fragments. Replacing a gap never reads the server again."""
    def __init__(self,reader,title,theme):
        self.title,self.theme=title,theme
        self.parts,self.headings=reader.parts,reader.headings
        self.figures=reader.figures
        self.gaps,self.warnings=reader.missing,reader.warnings
        self.gap_chapters=reader.gap_chapters
        self.attachment_pages=reader.attachment_pages
        self.related={}
        for numbers in reader.failed_assets.values():
            if len(numbers)>1:
                group=tuple(numbers)
                self.related.update(dict.fromkeys(group,group))
        self.used=reader.used
        self.patches={}
        self.excluded=set()
        self.covers={}

    def image_groups(self):
        """Group by sanitized PNG, including duplicates from different paths and repairs."""
        groups={}
        for img,slots in self.figures:
            groups.setdefault(img,[]).extend(n for _,n in slots)
        for n,(img,_,_) in self.patches.items():
            groups.setdefault(img,[]).append(n)
        return sorted(((img,sorted(ids)) for img,ids in groups.items()),key=lambda pair:pair[1][0])

    def gap_location(self,n):
        from html import unescape
        chapter=self.gap_chapters[n]
        if not chapter or chapter>len(self.headings):
            return "正文开头" if self.headings else "正文"
        # Only reuse the sanitized TOC, never the source path or the original alt text.
        title=" ".join(unescape(self.headings[chapter-1]).split())
        return f"目录 {chapter:02} · "+title[:36]+("…" if len(title)>36 else "")

    def repair_slots(self,n):
        return tuple(k for k in self.related.get(n,(n,)) if k==n or k not in self.patches)

    def replace(self,n,data,*,related=False):
        if n not in self.gaps:raise ValueError("无此缺图位置")
        encoder=Reader(None)
        img=encoder.encode_image(data)
        img=next((existing for existing,_ in self.image_groups() if existing==img),img)
        slots=self.repair_slots(n) if related else (n,)
        # A repair can reuse an original PNG or another repair. Charge retained
        # bytes once, while Word expansion below still counts every occurrence.
        originals={picture for picture,_ in self.figures}
        remaining={p[0]:p[1] for k,p in self.patches.items() if k!=n}
        remaining[img]=encoder.used
        if self.used+sum(size for key,size in remaining.items() if key not in originals)>24_000_000:
            raise ValueError("图片总量超限")
        self.patches.update(dict.fromkeys(slots,(img,encoder.used,encoder.warnings)))
        if self.excluded:self.excluded.intersection_update(dict(self.image_groups()))

    def undo(self,n):
        self.patches.pop(n,None)
        if self.excluded:self.excluded.intersection_update(dict(self.image_groups()))

    def output(self,*,expand=False,attachment_slots=()):
        parts=self.parts.copy()
        warnings=self.warnings.copy()
        for number,(path,indices) in enumerate(attachment_slots,1):
            for index in indices:
                if parts[index]!="〔附件未导出〕":raise ValueError("附件位置已变化，请重新预览。")
                parts[index]=attachment_link(number,path,self.attachment_pages.get(index))
            warning="部分附件未导出，仅保留说明"
            warnings[warning]-=len(indices)
            if not warnings[warning]:del warnings[warning]
        if expand:
            # Bound Word expansion before decoding any masks, then recheck
            # actual output bytes below because pixels can change PNG size.
            total=self.used+sum(size for img,size,_ in self.patches.values() if img not in self.excluded)
            for img,slots in self.figures:
                encoded=img[0]
                size=len(encoded)//4*3-int(encoded.endswith("="))-int(encoded.endswith("=="))
                total+=-size if img in self.excluded else size*(len(slots)-1)
            if total>24_000_000:
                raise ValueError("重复插图展开后超过 Word 输出上限，请改用网页或 ZIP，或拆分笔记。")
        total=0
        # Tie the definition to the first visible occurrence, including repairs.
        # Undoing a repair may move the definition to a later original image.
        positions={n:index for _,slots in self.figures for index,n in slots}
        positions.update((n,self.gaps[n][0]) for n in self.patches)
        for img,slots in self.image_groups():
            if img in self.excluded:
                for n in slots:parts[positions[n]]="〔插图已省略〕"
                continue
            if self.covers:img=covered_image(img,self.covers.get(image_key(img)))
            encoded=img[0]
            size=len(encoded)//4*3-int(encoded.endswith("="))-int(encoded.endswith("=="))
            total+=size*(len(slots) if expand else 1)
            if total>24_000_000:
                if expand:raise ValueError("重复插图展开后超过 Word 输出上限，请改用网页或 ZIP，或拆分笔记。")
                raise ValueError("遮挡后的插图总量超过上限，请省略部分插图。")
            shared=None if expand or len(slots)==1 else slots[0]
            for n in slots:
                parts[positions[n]]=picture(n,*img,shared=shared)
        for img,_,extra in {id(p):p for p in self.patches.values()}.values():
            if img in self.excluded:continue
            for message,count in extra.items():
                warnings[message]=warnings.get(message,0)+count
        missing=[n for n in self.gaps if n not in self.patches]
        gaps=""
        if missing:
            jumps="".join(f'<a href="#missing-{n}">第 {n} 张</a>' for n in missing)
            gaps=f'<nav class="gaps"><b>缺图 {len(missing)} 处</b><br>{jumps}</nav>'
            indices="、".join(map(str,missing[:12]))+("…" if len(missing)>12 else "")
            warnings[f"第 {indices} 张图片未导出，请检查外部来源、权限、大小或格式"]=len(missing)
        return document(self.title,self.theme,self.headings,parts,gaps),[f"{m}（{n} 处）" for m,n in warnings.items()]


def document(title,theme,headings,parts,gaps):
    links = "".join(f'<a href="#chapter-{i}"><span>{i:02}</span>{label}</a>' for i,label in enumerate(headings,1))
    navigation = ""
    if links or gaps:
        label = f"目录 · {len(headings)} 节" if links else "缺图位置"
        navigation = (f'<nav class="reader-nav" aria-label="阅读导航"><a href="#reader-index">↑ {label}</a>'
                      '<a href="#reader-start">跳到正文 ↓</a></nav>')
    policy = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{CSS}{_STYLES[theme]}</style></head>
<body><main>{navigation}<aside id="reader-index" tabindex="-1">{gaps}<b>{'目 录' if links else 'FLOWDECK'}</b>{links}</aside>
<article><header><i id="reader-start"></i><small>FLOWDECK / 阅读版</small><h1>{title}</h1></header>
{''.join(parts)}<footer><hr>FlowDeck · 离线阅读</footer></article></main></body></html>"""
    return html
