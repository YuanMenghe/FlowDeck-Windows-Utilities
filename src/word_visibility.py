"""Shared conservative Word text visibility for translation and plain copies."""
from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
FLAGS = {W+tag for tag in ("vanish","webHidden","specVanish")}


def hidden(props):
    return props is not None and any(
        flag.tag in FLAGS and flag.get(W+"val","1").lower() not in ("0","false","off")
        for flag in props)


class Visibility:
    def __init__(self, package):
        self.masked = set()
        self.defaults = {}
        self.all_hidden = False
        # A hidden ancestor takes precedence over ambiguous style overrides.
        parents = {}
        for name in ("word/styles.xml", "word/stylesWithEffects.xml"):
            if name not in package.namelist():
                continue
            if package.getinfo(name).file_size > 8*1024**2:
                raise ValueError("Word 样式过大，无法确认可见文字")
            root = etree.fromstring(package.read(name), etree.XMLParser(
                resolve_entities=False, load_dtd=False, no_network=True))
            if root.getroottree().docinfo.doctype or root.tag != W+"styles":
                raise ValueError("无法核对 Word 样式")
            self.all_hidden |= hidden(root.find(W+"docDefaults/"+W+"rPrDefault/"+W+"rPr"))
            for style in root.findall(W+"style"):
                key = style.get(W+"styleId")
                if not key:
                    continue
                kind = style.get(W+"type")
                if style.get(W+"default","0").lower() in ("1","true","on"):
                    self.defaults.setdefault(kind,set()).add(key)
                parent = style.find(W+"basedOn")
                if parent is not None:
                    parents.setdefault(parent.get(W+"val"),set()).add(key)
                if hidden(style.find(W+"rPr")) or any(
                    hidden(part.find(W+"rPr")) for part in style.findall(W+"tblStylePr")):
                    self.masked.add(key)
        pending = list(self.masked)
        while pending:
            for child in parents.get(pending.pop(),()):
                if child not in self.masked:
                    self.masked.add(child)
                    pending.append(child)

    def styled(self, element, prop, style, kind):
        ref = element.find(W+prop+"/"+W+style)
        if ref is None:
            return not self.masked.isdisjoint(self.defaults.get(kind,()))
        return ref.get(W+"val") in self.masked

    def __call__(self, run, paragraph):
        if self.all_hidden or hidden(run.find(W+"rPr")):
            return True
        if not self.masked:
            return False
        return (self.styled(run,"rPr","rStyle","character")
                or self.styled(paragraph,"pPr","pStyle","paragraph")
                or any(self.styled(table,"tblPr","tblStyle","table")
                       for table in paragraph.iterancestors(W+"tbl")))
