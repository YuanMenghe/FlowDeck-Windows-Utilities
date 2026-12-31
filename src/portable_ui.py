"""Opt-in portable action layouts. Never enumerate the app profile or store history."""
from pathlib import Path
import json
import os
import secrets
import stat
import tempfile
import time
from tkinter import ttk, filedialog, messagebox, simpledialog
import layout_ui as layout


FORMAT = "FlowDeck.layout"
LIMIT = 16384
PACKAGE_LIMIT = 128 * 1024
PIN_LIMIT = 64 * 1024


class Groups(list):
    """Preserve page identity alongside rows, including empty pages."""
    def __init__(self, rows, pages):
        super().__init__(rows)
        self.pages = layout.validate_pages(pages)


def _validate(groups, pages=None):
    if pages is None:
        fallback = layout.DEFAULT_PAGES[:1] if isinstance(groups,list) and len(groups)==2 else layout.DEFAULT_PAGES
        pages = getattr(groups, "pages", fallback)
    if not isinstance(pages, list):
        raise ValueError("下屏页设置格式错误。")
    pages = layout.validate_pages(pages)
    if (not isinstance(groups, list) or len(groups) != len(pages)+1
            or any(type(row) is not list or len(row) > cap
                   for row, cap in zip(groups, [12]+[16]*len(pages)))):
        raise ValueError("分区数量或容量不符合本版布局。")
    checked = []
    seen = set()
    for row in groups:
        entries = []
        for item in row:
            if item is None:
                entries.append(None)
                continue
            if (type(item) not in (tuple, list) or len(item) != 3
                    or any(type(v) is not str or not v.isprintable() for v in item)):
                raise ValueError("动作、名称或图标格式错误。")
            action, caption, icon = item
            if ((action not in layout.BUILTIN and not layout.is_link(action)) or icon not in layout.BUILTIN
                    or not caption.strip() or len(caption) > 12 or action in seen):
                raise ValueError("存在未知动作、重复项或空白及超过 12 字的名称。")
            seen.add(action)
            entries.append((action, caption, icon))
        checked.append(entries)
    if len(layout.encode_layout(pages,checked)) >= LIMIT:
        raise ValueError("布局过大。")
    return Groups(checked,pages)


def _read(path, limit=LIMIT):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_size >= limit):
        raise ValueError("文件过大或不是普通本地文件。")
    with path.open("rb") as f:
        raw = f.read(limit)
    if len(raw) >= limit:
        raise ValueError("布局文件过大。")
    return raw


def current(path):
    try:
        raw = _read(path)
    except FileNotFoundError:
        raw = None
    try:
        pages,groups=layout.decode_layout(raw)
        return raw, _validate(groups,pages)
    except ValueError:
        raise ValueError("现有布局无法解析，未覆盖任何设置。请先检查 layout.tsv。") from None


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("重复字段")
    return obj


def _scope(cls):
    if not cls.startswith("@fd1:"):
        return cls, None
    key, sep, base = cls[5:].partition(":")
    if (not sep or not base.strip() or base.startswith("@fd1:") or len(key)!=64
            or any(c not in "0123456789abcdef" for c in key)):
        raise ValueError("精确标题规则损坏。")
    return base, key

def _pin_label(cls):
    base, key = _scope(cls)
    return f"{base} · 精确标题 #{key[:8]}" if key else base

def expanded_pin_scopes(original,planned):
    exact={(exe.casefold(),_scope(cls)[0]) for exe,cls in original if _scope(cls)[1]}
    return [(exe,cls) for exe,cls in planned if (exe.casefold(),cls) in exact]

def _pins(items):
    if type(items) is not list or len(items) > 32:
        raise ValueError("最多支持 32 条置顶规则。")
    seen, checked = set(), []
    for pair in items:
        if (type(pair) not in (tuple, list) or len(pair) != 2 or any(
                type(v) is not str or not v.strip() or not v.isprintable()
                or "/" in v or "\\" in v for v in pair)):
            raise ValueError("置顶规则须使用程序基名和窗口类名，不允许路径或控制符。")
        exe, cls = pair
        base, digest = _scope(cls)
        if len(cls.encode("utf-16-le")) > 510:
            raise ValueError("窗口类过长。")
        for app, old in checked:
            old_base, old_digest = _scope(old)
            if app.casefold()==exe.casefold() and base==old_base and bool(digest)!=bool(old_digest):
                raise ValueError("同一窗口类型已有不同范围的规则。为避免扩大置顶范围，请核对后使用替换导入。")
        key = (exe.casefold(), cls)
        if (not exe.lower().endswith(".exe") or not exe[:-4].strip(" .")
                or exe != exe.strip() or any(c in exe for c in ':*?"<>|')
                or key in seen):
            raise ValueError("置顶规则包含无效的 .exe 名称或重复项。")
        seen.add(key)
        checked.append((exe, cls))
    if len(_pin_bytes(checked)) >= PIN_LIMIT:
        raise ValueError("置顶规则文件过大。")
    return checked


def _pin_bytes(pins):
    return "".join(f"{exe}\t{cls}\n" for exe, cls in pins).encode("utf-8")


def current_pins(path):
    try:
        raw = _read(path, PIN_LIMIT)
    except FileNotFoundError:
        return None, []
    text = raw.decode("utf-8")
    if text.endswith("\n"):
        text = text[:-1]
    return raw, _pins([row.split("\t") for row in text.split("\n")] if raw else [])


# Same ids, MOD_NOREPEAT bits and virtual keys as hotkeys.rs.
KEY_NAMES={1:"动作盘",2:"窗口置顶",4:"截图备用键",6:"截图主键",7:"思源收藏",8:"思源分享",9:"清理格式后粘贴"}
MOD_NAMES={16384:"",16387:"Ctrl+Alt+",16390:"Ctrl+Shift+",16389:"Alt+Shift+",16391:"Ctrl+Alt+Shift+"}
DEFAULT_KEYS=((1,16387,32,1),(2,16387,84,1),(4,16387,83,1),(6,16384,112,1),(7,16387,78,1),(8,16387,72,1),(9,16391,86,1))

def validate_keys(rows):
    if type(rows) in (list,tuple) and len(rows)==6:
        off=any(type(row) in (list,tuple) and tuple(row[1:])==DEFAULT_KEYS[-1][1:] for row in rows)
        rows=[*rows,(*DEFAULT_KEYS[-1][:3],int(not off))]
    if type(rows) not in (list,tuple) or len(rows)!=len(KEY_NAMES):
        raise ValueError("快捷键设置入口数量不正确。")
    used=set()
    for expected,row in zip(KEY_NAMES,rows):
        if type(row) not in (list,tuple) or len(row)!=4 or any(type(n) is not int for n in row):
            raise ValueError("快捷键格式错误。")
        action,mods,key,on=row
        valid=112<=key<=122 or (mods!=16384 and (key==32 or 48<=key<=57 or 65<=key<=90))
        if action!=expected or mods not in MOD_NAMES or on not in (0,1) or not valid:
            raise ValueError("不支持此快捷键或入口。")
        if on:
            if (mods,key) in used:raise ValueError("多个已启用的入口使用同一快捷键。")
            used.add((mods,key))
    return tuple(map(tuple,rows))

def key_label(row):
    _,mods,k,on=row
    suffix="空格" if k==32 else f"F{k-111}" if k>=112 else chr(k)
    return MOD_NAMES[mods]+suffix, "启用" if on else "关闭"

def current_keys(path):
    try:raw=_read(path,1025)
    except FileNotFoundError:return None,DEFAULT_KEYS
    lines=raw.decode("ascii").replace("\r\n","\n").removesuffix("\n").split("\n")
    fields=[line.split("\t") for line in lines]
    if any(not n.isdecimal() for row in fields for n in row):raise ValueError("本机快捷键配置无效。")
    return raw,validate_keys([list(map(int,row)) for row in fields])

def plan_keys(raw,local,incoming,merge):
    if incoming is None or (merge and raw is not None):return local
    return validate_keys(incoming)

def checked_flow(steps):
    from text_flow import validate
    try:return validate(steps)
    except ValueError:raise ValueError("文本流程包含未知操作或超过 32 步。") from None


def current_flow(path):
    try:raw=_read(path,4097)
    except FileNotFoundError:return None,[]
    try:return raw,checked_flow(json.loads(raw))
    except (RecursionError,ValueError):
        raise ValueError("本机文本流程格式错误。") from None


THEMES={"light":"浅色","dark":"深色","system":"跟随系统"}

def checked_theme(value):
    if type(value) is not str or value not in THEMES:raise ValueError("外观设置无效。")
    return value

def current_theme(path):
    try:raw=_read(path,32)
    except FileNotFoundError:return None,"light"
    return raw,checked_theme(raw.decode("ascii"))

LANGUAGES={"zh":"简体中文","en":"English"}

def checked_language(value):
    if type(value) is not str or value not in LANGUAGES:raise ValueError("界面语言无效。")
    return value

def current_language(path):
    try:raw=_read(path,32)
    except FileNotFoundError:return None,"zh"
    return raw,checked_language(raw.decode("ascii"))

def load_package(path,*,with_keys=False,with_flow=False,with_theme=False,with_language=False):
    try:
        obj = json.loads(_read(path, PACKAGE_LIMIT).decode("utf-8"), object_pairs_hook=_unique)
    except (RecursionError, ValueError):
        raise ValueError("配置包损坏或超出大小限制。") from None
    fields = {"format", "version", "groups"}
    versions={1:fields,2:fields|{"pins"},3:fields|{"pins","pages"}}
    versions[4]=versions[3]|{"bindings"}
    versions[5]=versions[4]|{"hotkeys"}
    versions[6]=versions[5]|{"text_flow"}
    versions[7]=versions[6]|{"theme"}
    versions[8]=versions[7]|{"language"}
    if (type(obj) is not dict or obj.get("format") != FORMAT or type(obj.get("version")) is not int
            or set(obj) != versions.get(obj["version"])):
        raise ValueError("仅支持 FlowDeck.layout 第 1 至 8 版，且不得包含额外字段。")
    pages=obj.get("pages",layout.DEFAULT_PAGES)
    if not isinstance(pages,list):
        raise ValueError("页设置格式错误。")
    if obj["version"]>=4:
        if not isinstance(obj["bindings"],dict):raise ValueError("应用关联格式无效。")
        pages=layout.Pages(layout.validate_pages(pages),obj["bindings"])
    keys=validate_keys(obj["hotkeys"]) if obj["version"]>=5 else None
    theme=checked_theme(obj["theme"]) if obj["version"]==7 or obj.get("theme") is not None else None
    language=checked_language(obj["language"]) if obj["version"]==8 else None
    flow=checked_flow(obj["text_flow"]) if obj["version"]==6 or obj.get("text_flow") is not None else None
    result=(_validate(obj["groups"],pages), _pins(obj["pins"]) if obj["version"]>=2 else None)
    if with_language:return (*result,keys,flow,theme,language)
    if with_theme:return (*result,keys,flow,theme)
    if with_flow:return (*result,keys,flow)
    return (*result,keys) if with_keys else result


def neutral_layout(groups):
    """Keep slot identities for rebinding, never turn title matches into app-wide rules."""
    groups=_validate(groups)
    bindings={rule:key for rule,key in groups.pages.bindings.items()
              if "|" not in rule or rule.startswith("explorer.exe|*.")}
    pages=layout.Pages([(key,f"页面 {i:02}") for i,(key,_) in enumerate(groups.pages,1)],bindings)
    rows=[]
    number=0
    for row in groups:
        items=[]
        for item in row:
            if item is None:
                items.append(None)
                continue
            action,_,icon=item
            caption=action
            if layout.is_link(action):
                number+=1
                caption=f"快捷方式 {number:02}"
            items.append((action,caption,icon))
        rows.append(items)
    return _validate(rows,pages)


def _package_bytes(groups,pins,*,pages=None,keys=None,flow=None,theme=None,language=None):
    groups=_validate(groups,pages)
    payload=dict(format=FORMAT, version=3, pages=groups.pages, groups=groups, pins=_pins(pins))
    if groups.pages.bindings:payload.update(version=4,bindings=groups.pages.bindings)
    if keys is not None:payload.update(version=5,bindings=groups.pages.bindings,hotkeys=validate_keys(keys))
    if flow is not None:
        if keys is None:raise ValueError("文本流程需要完整配置。")
        payload.update(version=6,text_flow=checked_flow(flow))
    if theme is not None:
        if keys is None:raise ValueError("外观迁移需要完整配置。")
        payload.update(version=7,theme=checked_theme(theme),text_flow=payload.get("text_flow"))
    if language is not None:
        if keys is None:raise ValueError("界面语言迁移需要完整配置。")
        payload.update(version=8,language=checked_language(language),theme=payload.get("theme"),text_flow=payload.get("text_flow"))
    data = json.dumps(payload,
                      ensure_ascii=False, indent=2).encode()
    if len(data) >= PACKAGE_LIMIT:
        raise ValueError("配置包过大。")
    return data


def export_package(path, groups, pins, *, pages=None,keys=None,flow=None,theme=None,language=None):
    if path.suffix.lower() != ".json":
        raise ValueError("请使用 .json 扩展名。")
    data=_package_bytes(groups,pins,pages=pages,keys=keys,flow=flow,theme=theme,language=language)
    _publish_new(path,data)


def _publish_new(path,data):
    """Write completely before publishing. Never replace an existing record."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            identity=temp.stat()
        except OSError:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if os.name == "nt":
            os.rename(temp, path)  # refuses existing destinations on Windows
        else:
            os.link(temp, path)
        return identity
    finally:
        temp.unlink(missing_ok=True)


def combine(existing, incoming, *, extra_pages=False):
    """Keep current ordering and overrides. Append genuinely new actions only."""
    merged = _validate(existing)
    incoming = _validate(incoming)
    positions={id_:i for i,(id_,_) in enumerate(merged.pages,1)}
    seen = {item[0] for row in merged for item in row if item}
    overflow=[]
    def merge_slots(group,source):
        row=merged[group]
        deferred=[]
        for i,item in enumerate(source):
            if not item or item[0] in seen:continue
            if layout.at(row,i):
                deferred.append(item)
            else:
                layout.put(row,i,item)
        for item in deferred:
            if extra_pages and layout.occupied(row)==layout.capacity(group):
                overflow.append(item)
                continue
            layout.put(row,layout.free_slot(row,group),item)
    merge_slots(0,incoming[0])
    for (id_,title),row in zip(incoming.pages,incoming[1:]):
        if id_ not in positions:
            if len(merged.pages)>=layout.MAX_PAGES:
                raise ValueError("合并后超过 12 页，请改用替换或先整理分页。")
            positions[id_]=len(merged)
            merged.pages.append((id_,title))
            merged.append([])
        merge_slots(positions[id_],row)
    for exe,key in incoming.pages.bindings.items():
        merged.pages.bindings.setdefault(exe,key)
    # Reserve all incoming pages first, including empty ones and binding targets.
    size=layout.capacity(1)
    needed=(len(overflow)+size-1)//size
    if len(merged.pages)+needed>layout.MAX_PAGES:
        raise ValueError(f"有 {len(overflow)} 个动作放不下，还需 {needed} 个下屏页，合并后超过 12 页。请先整理分页或取消勾选动作盘。")
    titles={title for _,title in merged.pages}
    number=1
    for start in range(0,len(overflow),size):
        while f"迁入动作 {number}" in titles:number+=1
        title=f"迁入动作 {number}"
        titles.add(title)
        key=secrets.token_hex(6)
        while key in positions:key=secrets.token_hex(6)
        positions[key]=len(merged)
        merged.pages.append((key,title))
        merged.append(overflow[start:start+size])
    return _validate(merged)


def changes(before, after):
    def index(groups):
        titles=["常用动作"]+[f"{k} · {t}" for k,(_,t) in enumerate(groups.pages,1)]
        return {action: (f"{titles[i]} #{j+1}", caption, icon)
                for i, row in enumerate(groups) for j, item in enumerate(row) if item
                for action,caption,icon in [item]}
    before,after=_validate(before),_validate(after)
    old, new = index(before), index(after)
    pages=[]
    for i in range(max(len(before.pages),len(after.pages))):
        a=before.pages[i] if i<len(before.pages) else None
        b=after.pages[i] if i<len(after.pages) else None
        if a!=b:
            pages.append((f"下屏第 {i+1} 页",a,b))
    def binding(g,exe):
        key=g.pages.bindings.get(exe)
        return (key,dict(g.pages)[key]) if key else None
    for exe in sorted(before.pages.bindings.keys()|after.pages.bindings.keys()):
        a,b=binding(before,exe),binding(after,exe)
        if a!=b:pages.append(("应用 · "+exe,a,b))
    links=sorted(a for a in old.keys()|new.keys() if layout.is_link(a))
    return pages+[(("本机快捷方式" if layout.is_link(action) else action), old.get(action), new.get(action))
            for action in (*layout.BUILTIN,*links) if old.get(action) != new.get(action)]


def plan_pins(original, incoming, merge):
    if incoming is None:
        return _pins(original)
    if not merge:
        return _pins(incoming)
    keys = {(exe.casefold(), cls) for exe, cls in original}
    return _pins(original + [(exe, cls) for exe, cls in incoming if (exe.casefold(), cls) not in keys])


def _write_pins(path, initial, pins):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
    try:
        temp.write_bytes(_pin_bytes(pins))
        if current_pins(path)[0] != initial:
            raise ValueError("预览后置顶规则已变更，请重新导入。")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _replace_checked(path,reader,expected,data):
    if reader(path)[0]!=expected:raise ValueError("配置已变化。")
    if data is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        temp=Path(out.name)
    try:
        temp.write_bytes(data)
        for delay in (.025,.075,.15,None):
            if reader(path)[0]!=expected:raise ValueError("配置已变化。")
            try:
                os.replace(temp,path)
                break
            except PermissionError as exc:
                if delay is None or getattr(exc,"winerror",None) not in (5,32,33):raise
                time.sleep(delay)
    finally:
        temp.unlink(missing_ok=True)

def apply(path, expected, planned, expected_pins, planned_pins, *, confirmed=False,expected_keys=None,planned_keys=None,
          expected_flow=None,planned_flow=None,expected_theme=None,planned_theme=None,expected_language=None,planned_language=None):
    if confirmed is not True:
        raise ValueError("尚未确认，未保存。")
    with layout.layout_lock(path.parent):
        return _apply_locked(path,expected,planned,expected_pins,planned_pins,expected_keys,planned_keys,expected_flow,planned_flow,expected_theme,planned_theme,expected_language,planned_language)


def _apply_locked(path,expected,planned,expected_pins,planned_pins,expected_keys,planned_keys,expected_flow,planned_flow,expected_theme,planned_theme,expected_language,planned_language):
    planned = _validate(planned)
    initial, original = current(path)
    pin_path = path.with_name("pins.tsv")
    initial_pins, original_pins = current_pins(pin_path)
    planned_pins = plan_pins(original_pins, planned_pins, False)
    key_path=path.with_name("hotkeys.tsv")
    key_raw,original_keys=current_keys(key_path)
    if planned_keys is not None and key_raw!=expected_keys:
        raise ValueError("预览后快捷键已变化，请重新导入。")
    keys=plan_keys(key_raw,original_keys,planned_keys,False)
    flow_path=path.with_name("text-flow.json")
    original_flow=None
    theme_path=path.with_name("theme.txt")
    original_theme=None
    lang_path=path.with_name("language.txt")
    original_lang=None
    if planned_language is not None:
        checked_language(planned_language)
        lang_raw,original_lang=current_language(lang_path)
        if lang_raw!=expected_language:raise ValueError("预览后界面语言已变化，请重新导入。")
    if planned_theme is not None:
        checked_theme(planned_theme)
        theme_raw,original_theme=current_theme(theme_path)
        if theme_raw!=expected_theme:raise ValueError("预览后外观已变化，请重新导入。")
    if planned_flow is not None:
        checked_flow(planned_flow)
        flow_raw,original_flow=current_flow(flow_path)
        if flow_raw!=expected_flow:raise ValueError("预览后文本流程已变化，请重新导入。")
    if initial != expected or initial_pins != expected_pins:
        raise ValueError("预览后本机设置已修改。请重新导入。")
    changed=original!=planned or original.pages!=planned.pages or original.pages.bindings!=planned.pages.bindings
    if not changed and original_pins == planned_pins and keys==original_keys and original_flow==planned_flow and original_theme==planned_theme and original_lang==planned_language:
        return None
    folder = path.parent / "layout-backups"
    folder.mkdir(parents=True, exist_ok=True)
    if getattr(folder.lstat(), "st_file_attributes", 0) & 0x400 or folder.is_symlink():
        raise ValueError("备份目录不能是链接。")
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    backup = folder / ("layout-" + stamp + ".json")
    export_package(backup, original, original_pins,keys=original_keys,flow=original_flow,theme=original_theme,language=original_lang)
    checked,checked_pins,checked_keys,checked_steps,checked_mode,checked_lang=load_package(backup,with_language=True)
    if checked_lang!=original_lang:raise ValueError("界面语言备份校验失败。")
    if checked_mode!=original_theme:raise ValueError("外观备份校验失败。")
    if checked_steps!=original_flow:raise ValueError("文本流程备份校验失败。")
    if checked_keys!=original_keys or (checked,checked_pins)!=(original,original_pins) or checked.pages!=original.pages or checked.pages.bindings!=original.pages.bindings:
        raise ValueError("备份校验失败，已停止导入。")
    undo=[]
    try:
        if changed:
            written=layout.encode_layout(planned.pages,list(planned))
            layout.save(path, initial, list(planned),pages=planned.pages)
            undo.append((path,current,written,initial))
        if planned_pins != original_pins:
            _write_pins(pin_path, initial_pins, planned_pins)
            undo.append((pin_path,current_pins,_pin_bytes(planned_pins),initial_pins))
        if keys!=original_keys:
            data="".join("\t".join(map(str,row))+"\n" for row in keys).encode("ascii")
            _replace_checked(key_path,current_keys,key_raw,data)
            undo.append((key_path,current_keys,data,key_raw))
        if planned_theme!=original_theme:
            mode_bytes=planned_theme.encode("ascii")
            _replace_checked(theme_path,current_theme,theme_raw,mode_bytes)
            undo.append((theme_path,current_theme,mode_bytes,theme_raw))
        if planned_language!=original_lang:
            encoded=planned_language.encode("ascii")
            _replace_checked(lang_path,current_language,lang_raw,encoded)
            undo.append((lang_path,current_language,encoded,lang_raw))
        if planned_flow!=original_flow:
            _replace_checked(flow_path,current_flow,flow_raw,json.dumps(planned_flow).encode("ascii"))
    except (ValueError, OSError) as cause:
        failed=[]
        for dest,reader,written,prior in reversed(undo):
            try:
                for delay in (0,.05,.15,.35,.65):
                    if delay:time.sleep(delay)
                    try:
                        _replace_checked(dest,reader,written,prior)
                        break
                    except PermissionError as exc:
                        if getattr(exc,"winerror",None) not in (5,32,33) or delay==.65:
                            raise
            except (OSError, ValueError):
                failed.append(dest.name)
        if failed:raise ValueError(f"未能自动回滚 {'、'.join(failed)}，请核对备份 {backup}") from None
        reason=f"Windows 错误 {cause.winerror}" if getattr(cause,"winerror",None) else type(cause).__name__
        raise ValueError(f"配置写入失败（{reason}），本次变更已撤销。备份 {backup}") from cause
    return backup


SECTIONS = {
    "layout.tsv": ("动作盘", current),
    "pins.tsv": ("置顶规则", current_pins),
    "hotkeys.tsv": ("快捷键", current_keys),
}
OPTIONAL_SECTIONS = {
    "text-flow.json": ("文本流程", current_flow),
    "theme.txt": ("外观", current_theme),
    "language.txt": ("界面语言", current_language),
}


def _snapshot(path):
    # Read uninterpreted bytes even when the normal parser rejects a damaged section.
    return (_read(path, 1024 * 1024 + 1),)


def damaged_sections(folder, *, optional=False):
    bad = {}
    sections = OPTIONAL_SECTIONS if optional else SECTIONS
    for name, (_, reader) in sections.items():
        dest = folder / name
        try:
            reader(dest)
        except ValueError:
            try:
                original = _snapshot(dest)[0]
            except ValueError:
                raise ValueError(f"{name} 超过 1 MiB 或不是普通文件，未改动。") from None
            try:
                reader(dest)
            except ValueError:
                bad[name] = original
    return bad


def repair_plan(damaged, source):
    groups, pins, keys = source[:3]
    result = {}
    if "layout.tsv" in damaged:
        groups = _validate(groups)
        result["layout.tsv"] = layout.encode_layout(groups.pages, list(groups))
    if "pins.tsv" in damaged:
        if pins is None:
            raise ValueError("这份备份缺少置顶规则，请选择其他备份。")
        result["pins.tsv"] = _pin_bytes(_pins(pins))
    if "hotkeys.tsv" in damaged:
        if keys is None:
            raise ValueError("这份备份缺少快捷键，请选择其他备份。")
        result["hotkeys.tsv"] = "".join(
            "\t".join(map(str, row)) + "\n" for row in validate_keys(keys)).encode("ascii")
    for index,(name,(label,_)) in enumerate(OPTIONAL_SECTIONS.items(),3):
        if name not in damaged:
            continue
        if index>=len(source) or source[index] is None:
            raise ValueError(f"这份备份缺少{label}，请选择其他备份或预览默认值。")
        value=source[index]
        if name=="text-flow.json":
            result[name]=json.dumps(checked_flow(value)).encode("ascii")
        elif name=="theme.txt":
            result[name]=checked_theme(value).encode("ascii")
        else:
            result[name]=checked_language(value).encode("ascii")
    if result.keys()!=damaged.keys():
        raise ValueError("包含不支持修复的配置。")
    return result


def repair(folder, damaged, source, *, confirmed=False):
    if confirmed is not True or not damaged:
        raise ValueError("尚未确认修复，未保存。")
    with layout.layout_lock(folder):
        return _repair_locked(folder,damaged,source)


def _repair_locked(folder,damaged,source):
    optional = set(damaged).issubset(OPTIONAL_SECTIONS)
    sections = OPTIONAL_SECTIONS if optional else SECTIONS
    if damaged_sections(folder,optional=optional) != damaged:
        raise ValueError("配置已变化，请重新检查。")
    plan = repair_plan(damaged, source)
    archive = folder / "layout-backups"
    archive.mkdir(exist_ok=True)
    if archive.is_symlink() or getattr(archive.lstat(), "st_file_attributes", 0) & 0x400:
        raise ValueError("备份目录不能是链接。")
    backup = archive / (time.strftime("damaged-%Y%m%d-%H%M%S-") + secrets.token_hex(5))
    backup.mkdir()
    for name, raw in damaged.items():
        with (backup / name).open("xb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        if _snapshot(backup / name)[0] != raw:
            raise ValueError("损坏文件留存失败，未执行修复。")
    written = []
    try:
        for name, data in plan.items():
            dest = folder / name
            _replace_checked(dest, _snapshot, damaged[name], data)
            written.append(name)
            if sections[name][1](dest)[0] != data:
                raise ValueError("修复后复核失败。")
    except (OSError, ValueError) as exc:
        failed = []
        for name in reversed(written):
            try:
                _replace_checked(folder / name, _snapshot, plan[name], damaged[name])
            except (OSError, ValueError):
                failed.append(name)
        if failed:
            raise ValueError(f"未能自动回滚 {'、'.join(failed)}。原文件保存在 {backup}") from exc
        raise ValueError(f"修复失败，本次变更已撤销。原文件保存在 {backup}") from exc
    return backup


def missing_links(path,groups):
    """Inspect only record presence. Never open targets, URLs or network drives."""
    if not any(item and layout.is_link(item[0]) for row in groups for item in row):return {}
    folder=path.parent/"shortcuts"
    try:
        info=folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info,"st_file_attributes",0)&0x400:
            raise ValueError("快捷方式目录异常，请检查本机配置。")
    except FileNotFoundError:
        pass
    titles=["常用动作"]+[f"{i} · {name}" for i,(_,name) in enumerate(groups.pages,1)]
    missing={}
    for i,row in enumerate(groups):
        for j,item in enumerate(row):
            if not item or not layout.is_link(item[0]):continue
            try:(folder/item[0]).lstat()
            except FileNotFoundError:
                missing[item[0]]=(f"{titles[i]} #{j+1}",item[1])
    return missing


def _fixed_drive(root):
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(str(root))==3


def _local_status(value):
    """True for existing, False for missing, None for unchecked."""
    if (len(value)<3 or not value[0].isascii() or not value[0].isalpha()
            or value[1:3] not in (":\\",":/") or ":" in value[2:] or not value.isprintable()):
        return None
    file=Path(value)
    if ".." in file.parts or not _fixed_drive(file.anchor):return None
    current=Path(file.anchor)
    try:
        for name in file.parts[1:]:
            current=current/name
            if getattr(current.lstat(),"st_file_attributes",0)&0x400:return None
    except (FileNotFoundError,NotADirectoryError):
        return False
    except OSError:return None
    return True


def broken_links(path,groups):
    absent=missing_links(path,groups)
    titles=layout.labels(groups.pages)
    broken,previous={},{}
    skipped=0
    for i,row in enumerate(groups):
        for j,item in enumerate(row):
            if not item or not layout.is_link(item[0]) or item[0] in absent:continue
            key=item[0]
            try:
                data=_read(path.parent/"shortcuts"/key,4097)
                status=_local_status(data.decode("utf8"))
            except (ValueError,OSError):status=None
            if status is None:skipped+=1
            elif not status:
                broken[key]=(f"{titles[i]} #{j+1}",item[1])
                previous[key]=data
    return broken,previous,skipped


def repair_links(path,expected,previous,targets,*,confirmed=False):
    if confirmed is not True or not targets:raise ValueError("请先确认替换目标。")
    with layout.layout_lock(path.parent):
        raw,groups=current(path)
        if raw!=expected:raise ValueError("布局已变化，请重新检查。")
        _,current_targets,_=broken_links(path,groups)
        if any(k not in current_targets or current_targets[k]!=previous.get(k) for k in targets):
            raise ValueError("原目标已恢复或记录已变化，请重新检查。")
        values={k:layout.link_target(v)[0].encode("utf8") for k,v in targets.items()}
        folder=path.parent/"shortcuts"
        written=[]
        try:
            for k,data in values.items():
                if _local_status(previous[k].decode("utf8")) is not False:
                    raise ValueError("原目标已恢复或无法确认，请重新检查。")
                _replace_checked(folder/k,_snapshot,previous[k],data)
                written.append(k)
        except (OSError,ValueError) as exc:
            failed=False
            for k in reversed(written):
                try:_replace_checked(folder/k,_snapshot,values[k],previous[k])
                except (OSError,ValueError):failed=True
            if failed:raise ValueError("部分目标未能恢复，请逐项核对。") from exc
            raise
    return len(written)


def match_files(missing,pending,paths,*,previous=None):
    """Suggest only unambiguous matches among explicitly selected files."""
    names={}
    for key,(_,title) in missing.items():
        label=Path(previous[key].decode("utf8")).name if previous else title
        names.setdefault(label.lower(),set()).add(key)
    options={}
    used={Path(value) for value in pending.values() if not value.startswith("https://")}
    conflicts=set()
    for file in dict.fromkeys(map(Path,paths)):
        keys=names.get(file.name.lower(),set())
        if not previous:keys=keys | names.get(file.stem.lower(),set())
        if not keys:continue
        if len(keys)!=1 or file in used:
            conflicts.update(keys)
            continue
        key=next(iter(keys))
        if key in pending:continue
        options.setdefault(key,[]).append(file)
    result={}
    for key,files in options.items():
        if len(files)>1:
            conflicts.add(key)
        elif key not in conflicts:
            file=files[0]
            value=layout.link_target(str(file))[0]
            if not file.is_file():raise ValueError("所选文件已变化，请重新选择。")
            result[key]=value
    return result,conflicts-pending.keys()


def bind_missing(path,expected,targets,*,confirmed=False):
    if confirmed is not True or not targets:
        raise ValueError("请先选择并确认要补齐的目标。")
    with layout.layout_lock(path.parent):
        raw,groups=current(path)
        if raw!=expected or not set(targets)<=missing_links(path,groups).keys():
            raise ValueError("布局或快捷方式已变化，请返回迁移页重新核对。")
        values={key:layout.link_target(value)[0].encode("utf8") for key,value in targets.items()}
        folder=path.parent/"shortcuts"
        folder.mkdir(exist_ok=True)
        created=[]
        try:
            for key,data in values.items():
                dest=folder/key
                identity=_publish_new(dest,data)
                created.append((dest,identity,data))
        except OSError:
            failed=False
            for dest,identity,data in reversed(created):
                try:
                    if not os.path.samestat(identity,dest.lstat()):
                        failed=True
                        continue
                    _replace_checked(dest,_snapshot,data,None)
                except FileNotFoundError:
                    continue
                except (OSError,ValueError):
                    failed=True
            if failed:raise ValueError("部分记录未能撤回，请返回迁移页重新检查。") from None
            raise
    return len(created)


def sidecar():
    return Path(__file__).resolve().parents[1]/"FlowDeck-settings.json"


def save_sidecar(target,groups,pins,keys,confirm,check,*,flow=None,theme=None,language=None):
    try:
        try:before=_read(target,PACKAGE_LIMIT)
        except FileNotFoundError:
            check()
            export_package(target,groups,pins,keys=keys,flow=flow,theme=theme,language=language)
            return "已保存"
        # Never silently replace an unrelated or damaged file with the same name.
        load_package(target,with_keys=True)
        data=_package_bytes(groups,pins,keys=keys,flow=flow,theme=theme,language=language)
        if data==before:
            check()
            return "配置已是最新"
        if not confirm(target):return "已取消更新"
        check()
        _replace_checked(target,lambda p:(_read(p,PACKAGE_LIMIT),),before,data)
        return "已更新"
    except FileExistsError:
        raise ValueError("程序旁的配置刚刚发生变化，请重新核对。") from None
    except OSError:
        raise ValueError("程序目录无法写入，请检查只读属性、权限和空间，或用“导出配置”另选目录。") from None


def present(ui):
    ui.root.title("FlowDeck   ·   迁移设置")
    title = ui.frame.winfo_children()[0]
    if isinstance(title, ttk.Label):
        title.configure(text="FLOWDECK    /    迁移设置")
    path = Path(os.environ["LOCALAPPDATA"]) / "FlowDeck" / "layout.tsv"
    pin_path = path.with_name("pins.tsv")
    raw = groups = pin_raw = pins = None
    key_path=path.with_name("hotkeys.tsv")
    key_raw=keys=None
    flow_path=path.with_name("text-flow.json")
    flow_raw=flow=None
    theme_path=path.with_name("theme.txt")
    theme_raw=theme=None
    lang_path=path.with_name("language.txt")
    lang_raw=lang=None
    from tkinter import BooleanVar
    neutral=BooleanVar(ui.root,value=False)

    def outgoing():
        return neutral_layout(groups) if neutral.get() else groups

    def attempt(fn):
        def click():
            try:
                fn()
            except FileExistsError:
                ui.msg.set("文件已存在，请选择新文件名。")
            except ValueError as exc:
                ui.msg.set(str(exc))
            except OSError:
                ui.msg.set("无法读取配置或写入目标，请检查权限与可用空间。")
        return click

    def grid(headers, rows):
        frame = ui.row()
        table = ttk.Treeview(frame, columns=("name", "old", "new"), height=8, show="headings")
        for key, header, width in zip(("name", "old", "new"), headers, (112, 300, 300)):
            table.heading(key, text=header)
            table.column(key, width=width)
        scroll = ttk.Scrollbar(frame, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(side="left", fill="x", expand=True)
        for row in rows:
            table.insert("", "end", values=row)
        return table

    def relink(missing,previous=None):
        ui.page("修复失效快捷方式" if previous else "补齐本机快捷方式")
        ui.label("选中一行后指定目标。可只补一部分，确认后才写入本机，不会打开文件或访问网页。")
        table=grid(("位置","显示名","本机目标"),[(where,title,"待指定") for where,title in missing.values()])
        table.configure(selectmode="browse")
        table.column("name",width=190)
        table.column("old",width=160)
        table.column("new",width=362)
        ids=dict(zip(table.get_children(),missing))
        pending={}
        matched=set()
        kinds={}
        if previous:
            old=ttk.Entry(ui.main,state="readonly")
            old.pack(fill="x",pady=(6,0))
        detail=ttk.Entry(ui.main,state="readonly")
        detail.pack(fill="x",pady=(6,0))
        def show_target(event=None):
            selected=table.selection()
            if not selected:return
            if previous:
                old.configure(state="normal")
                old.delete(0,"end")
                old.insert(0,"原目标　"+previous[ids[selected[0]]].decode("utf8"))
                old.configure(state="readonly")
            detail.configure(state="normal")
            detail.delete(0,"end")
            detail.insert(0,pending.get(ids[selected[0]],"尚未指定目标"))
            detail.configure(state="readonly")
        table.bind("<<TreeviewSelect>>",show_target)
        def focus(row):
            table.selection_set(row)
            table.focus(row)
            table.see(row)
            show_target()
        focus(next(iter(ids)))
        def choose_target(kind):
            if not table.selection():return
            row=table.selection()[0]
            key=ids[row]
            title=missing[key][1]
            if kind=="清除":
                pending.pop(key,None)
                kinds.pop(key,None)
            else:
                if kind=="文件":
                    value=filedialog.askopenfilename(parent=ui.root,title="为「"+title+"」选择程序或文件")
                elif kind=="目录":
                    value=filedialog.askdirectory(parent=ui.root,title="为「"+title+"」选择文件夹")
                else:
                    value=simpledialog.askstring("为「"+title+"」指定网页","HTTPS 地址，请勿包含密钥。",
                            initialvalue="https://",parent=ui.root)
                if not value:return
                if (kind=="网页")!=value.startswith("https://"):
                    raise ValueError("网页只支持 HTTPS，文件和目录请选择本机路径。")
                pending[key]=layout.link_target(value)[0]
                kinds[key]=kind
            matched.discard(key)
            table.set(row,"new",pending.get(key,"待指定"))
            show_target()
            ui.msg.set(f"已指定 {len(pending)} / {len(missing)} 项，尚未保存。")
            if kind!="清除":focus(next((r for r,k in ids.items() if k not in pending),row))
        def batch():
            paths=filedialog.askopenfilenames(parent=ui.root,title="选择要匹配的程序或文件，可多选")
            if not paths:return
            additions,conflicts=match_files(missing,pending,paths,previous=previous)
            pending.update(additions)
            matched.update(additions)
            kinds.update(dict.fromkeys(additions,"文件"))
            for row,key in ids.items():
                if key in additions:table.set(row,"new","匹配 · "+pending[key])
                elif key in conflicts:table.set(row,"new","重名或冲突，请手动指定")
                elif key not in pending:table.set(row,"new","待指定")
            focus(next((r for r,k in ids.items() if k in additions or k in conflicts),next(iter(ids))))
            ui.msg.set(f"新匹配 {len(additions)} 项，冲突 {len(conflicts)} 项，仍待指定 {len(missing)-len(pending)} 项。请核对后保存。")
        def clear_matches():
            for row,key in ids.items():
                if key in matched:
                    pending.pop(key,None)
                    kinds.pop(key,None)
                    table.set(row,"new","待指定")
            matched.clear()
            show_target()
            ui.msg.set(f"已撤回批量匹配，保留 {len(pending)} 项手动指定的目标。")
        def commit():
            if not pending:raise ValueError("请先指定至少一个目标。")
            if not messagebox.askyesno("确认替换失效目标" if previous else "确认补齐",f"保存 {len(pending)} 个本机目标，其中 {len(matched)} 个由文件名匹配？其余入口保持不变。",
                                       default="no",parent=ui.root):return
            for key,value in pending.items():
                kind=kinds[key]
                if kind=="网页":continue
                target=Path(value)
                if not (target.is_dir() if kind=="目录" else target.is_file()):
                    raise ValueError(f"「{missing[key][1]}」的{kind}已不可用，请重新指定。未保存。")
            count=(repair_links(path,raw,previous,pending,confirmed=True) if previous
                   else bind_missing(path,raw,pending,confirmed=True))
            home()
            ui.msg.set(("已修复" if previous else "已补齐")+f" {count} 个快捷方式。目标仅保存在本机。")
        auto=ui.row()
        ui.button(auto,"批量匹配文件…",attempt(batch))
        ui.button(auto,"撤回匹配",clear_matches)
        ttk.Label(auto,text="按原文件名匹配，扩展名须一致" if previous else "按显示名匹配完整文件名或去掉扩展名的文件名").pack(side="left")
        row=ui.row()
        for label,kind in [("程序或文件…","文件"),("文件夹…","目录"),("HTTPS 网页…","网页"),("清除选择","清除")]:
            ui.button(row,label,attempt(lambda k=kind:choose_target(k)))
        ui.button(row,"确认保存",attempt(commit),True)
        ui.button(row,"取消",attempt(home))

    def recovery(bad):
        if not bad:
            return home()
        ui.page("修复本机配置")
        sections = {**SECTIONS, **OPTIONAL_SECTIONS}
        names = "、".join(sections[name][0] for name in bad)
        ui.label(f"无法读取{names}。只修复这些项目，其余配置保持原样。")
        ui.label("可选自动备份或已导出的 JSON 文件。没有备份时可恢复默认值。确认前不会写入。")

        def choose_source():
            folder = path.parent / "layout-backups"
            file = filedialog.askopenfilename(parent=ui.root, initialdir=str(folder if folder.is_dir() else path.parent),
                                               filetypes=[("FlowDeck 设置", "*.json")])
            if file:
                preview(load_package(Path(file), with_language=True), Path(file).name)

        def preview(source, title):
            repair_plan(bad, source)
            groups, rules, shortcuts, steps, mode, language = source
            ui.page("修复预览")
            ui.label(f"来源为「{title}」。仅替换无法读取的配置，先把原文件单独留存。")
            rows = []
            if "layout.tsv" in bad:
                rows.append(("动作盘", "layout.tsv", f"{len(groups.pages)} 页，{sum(map(layout.occupied,groups))} 个动作"))
                for group_title, group in zip(["常用动作"] + [t for _, t in groups.pages], groups):
                    for slot, item in enumerate(group, 1):
                        if item:
                            action, caption, _ = item
                            label = "本机快捷方式" if layout.is_link(action) else action
                            rows.append((f"{group_title} #{slot}", "layout.tsv", f"{label} / {caption}"))
                for rule, page in groups.pages.bindings.items():
                    rows.append(("应用关联", "layout.tsv", f"{rule} / {dict(groups.pages)[page]}"))
            if "pins.tsv" in bad:
                rows.append(("置顶规则", "pins.tsv", f"{len(rules)} 条"))
                rows.extend(("置顶规则", "pins.tsv", f"{exe} / {_pin_label(cls)}") for exe, cls in rules)
            if "hotkeys.tsv" in bad:
                rows.extend((KEY_NAMES[k[0]], "hotkeys.tsv", " / ".join(key_label(k))) for k in shortcuts)
            if "text-flow.json" in bad:
                from text_flow import STEPS
                rows.extend((f"文本流程 #{i}", "text-flow.json", STEPS[key][0])
                            for i,key in enumerate(steps,1))
                if not steps:rows.append(("文本流程","text-flow.json","无步骤"))
            if "theme.txt" in bad:rows.append(("外观","theme.txt",THEMES[mode]))
            if "language.txt" in bad:rows.append(("界面语言","language.txt",LANGUAGES[language]))
            grid(("项目", "损坏文件", "修复后"), rows)

            def commit():
                if not messagebox.askyesno("确认修复", f"使用「{title}」恢复{names}吗？",
                                          parent=ui.root, default="no"):
                    return
                backup = repair(path.parent, bad, source, confirmed=True)
                home()
                ui.msg.set(f"已修复{names}。请重启 FlowDeck。原文件保存在 {backup}")

            bar = ui.row()
            ui.button(bar, "留存并修复", attempt(commit), True)
            ui.button(bar, "取消", attempt(lambda: recovery(bad)))

        bar = ui.row()
        ui.button(bar, "选择备份", attempt(choose_source), True)
        ui.button(bar, "预览默认值", attempt(lambda: preview(
            (_validate(layout.parse(None)), [], DEFAULT_KEYS, [], "light", "zh"), "默认值")))
        if set(bad).issubset(OPTIONAL_SECTIONS):
            ui.button(bar, "返回迁移", attempt(home))
        ui.button(bar, "重新检查", attempt(home))
        ui.button(bar, "关闭", ui.close)

    def home():
        nonlocal raw, groups, pin_raw, pins,key_raw,keys,flow_raw,flow
        nonlocal theme_raw,theme,lang_raw,lang
        ui.page("迁移动作盘、快捷键、置顶规则与文本流程")
        try:lang_raw,lang=current_language(lang_path)
        except (OSError,ValueError):
            lang_raw=lang=None
            ui.label("无法读取界面语言，本次迁移跳过该项。","#a64b24")
        try:theme_raw,theme=current_theme(theme_path)
        except (OSError,ValueError):
            theme_raw=theme=None
            ui.label("无法读取外观，本次迁移跳过该项。","#a64b24")
        try:flow_raw,flow=current_flow(flow_path)
        except (OSError,ValueError):
            flow_raw=flow=None
            ui.label("无法读取文本流程，本次迁移跳过该项。","#a64b24")
        try:
            key_raw,keys=current_keys(key_path)
            raw, groups = current(path)
            pin_raw, pins = current_pins(pin_path)
        except ValueError:
            bad = damaged_sections(path.parent)
            if bad:
                return recovery(bad)
            raise
        if flow is None or theme is None or lang is None:
            ui.button(ui.row(),"修复跳过的配置",attempt(lambda: recovery(
                damaged_sections(path.parent,optional=True))))
        ui.label(f"保存 {len(groups.pages)} 个下屏页面（含空页）、动作、{len(pins)} 条置顶规则和 {len(flow or [])} 步文本流程。流程不含正文。")
        from text_flow import STEPS
        ui.label("快捷方式只带名称、图标和位置，换机后请重新指定目标。应用页码记忆、凭据、笔记、历史、截图、贴图和 AI 缓存留在本机。")
        ui.label("配置文件中可直接读到自定义名称和应用关联关键词。精确置顶规则只保存标题摘要。")
        table=grid(("位置或规则", "实际动作 / 显示名或程序", "图标或窗口类"),[])
        def preview_export():
            rows=outgoing()
            titles=["常用动作"]+[f"{i} · {name}" for i,(_,name) in enumerate(rows.pages,1)]
            table.delete(*table.get_children())
            for record in (
                 [(f"下屏第 {i} 页", f"{name}  /  {id_}", f"{layout.occupied(rows[i])} 个动作")
                  for i,(id_,name) in enumerate(rows.pages,1)] +
                 [(f"{titles[i]} #{j+1}", f"{'本机快捷方式' if layout.is_link(a) else a}  /  {b}", c)
                  for i, group in enumerate(rows) for j,item in enumerate(group) if item for a,b,c in [item]] +
                 [("应用关联",exe,dict(rows.pages)[key]) for exe,key in rows.pages.bindings.items()] +
                 [("置顶规则", exe, _pin_label(cls)) for exe, cls in pins]+
                 [(KEY_NAMES[row[0]],*key_label(row)) for row in keys]+
                 [(f"文本流程 #{i}",STEPS[key][0],"") for i,key in enumerate(flow or [],1)]+
                 ([("外观",THEMES[theme],"")] if theme_raw is not None else [])+
                 ([("界面语言",LANGUAGES[lang],"")] if lang_raw is not None else [])):
                table.insert("", "end", values=record)
            if neutral.get():
                count=len(groups.pages.bindings)-len(rows.pages.bindings)
                ui.msg.set(f"导出使用通用名称，省略 {count} 条标题关联。保留程序名、扩展名规则和置顶规则。本机不变。")
            else:ui.msg.set("")
        ttk.Checkbutton(ui.main,text="导出和保存到程序旁时隐藏自定义名称和标题关键词",
                        variable=neutral,command=preview_export).pack(anchor="w",pady=4)
        preview_export()
        row = ui.row()
        ui.button(row, "导出配置", attempt(export), True)
        ui.button(row, "导入并预览", attempt(lambda: choose(False)))
        ui.button(row, "恢复备份", attempt(lambda: choose(True)))
        def private():
            from ui_theme import ensure_component
            if not ensure_component(ui, "private"):return
            import private_history
            private_history.present(ui,attempt(home))
        ui.button(row, "私人历史…", private)
        try:missing=missing_links(path,groups)
        except (OSError,ValueError):
            ui.msg.set("无法检查快捷方式记录，请检查本机目录权限。")
        else:
            if missing:ui.button(row,f"补齐目标 · {len(missing)}",attempt(lambda:relink(missing)))
            if any(item and layout.is_link(item[0]) and item[0] not in missing for group in groups for item in group):
                def inspect_targets():
                    broken,previous,skipped=broken_links(path,groups)
                    if broken:relink(broken,previous)
                    ui.msg.set(f"发现 {len(broken)} 个失效目标。跳过网页、非固定盘或无法核对的记录共 {skipped} 项。")
                ui.button(ui.row(),"检查本机路径",attempt(inspect_targets))
        ui.button(row, "关闭", ui.close)

        row=ui.row()
        ui.button(row,"保存到程序旁",attempt(save_next_to_app))
        ui.button(row,"预览随包配置",attempt(preview_sidecar))
        def rules():
            from ui_theme import ensure_component
            if not ensure_component(ui, "private"):return
            import private_history
            private_history.present_rules(ui,attempt(home))
        ui.button(row,"改名规则…",rules)
        ui.label("换机时复制整个程序目录。手动保存到 FlowDeck-settings.json，预览并确认后才应用。")

    def save_next_to_app():
        def check():
            if theme is not None and current_theme(theme_path)[0]!=theme_raw:raise ValueError("外观已变化，请重新打开迁移设置。")
            if lang is not None and current_language(lang_path)[0]!=lang_raw:raise ValueError("界面语言已变化，请重新打开迁移设置。")
            if current(path)[0]!=raw or current_pins(pin_path)[0]!=pin_raw or current_keys(key_path)[0]!=key_raw or (flow is not None and current_flow(flow_path)[0]!=flow_raw):
                home()
                raise ValueError("本机配置已变化，请核对后再次保存。")
        def confirm(target):
            return messagebox.askokcancel("更新随包配置",f"用当前设置替换以下配置文件？\n{target}\n如需保留旧版，请先另行复制。",parent=ui.root)
        target=sidecar()
        status=save_sidecar(target,outgoing(),pins,keys,confirm,check,flow=flow or None,theme=theme if theme_raw is not None else None,language=lang if lang_raw is not None else None)
        ui.msg.set(f"{status} · {target}")

    def preview_sidecar():
        try:incoming=load_package(sidecar(),with_language=True)
        except FileNotFoundError:
            ui.msg.set("程序目录中没有 FlowDeck-settings.json，请先在原电脑上保存到程序旁。")
            return
        draw(*incoming,False)

    def export():
        name = filedialog.asksaveasfilename(parent=ui.root, initialfile="FlowDeck-layout.json",
                       defaultextension=".json", filetypes=[("FlowDeck 设置", "*.json")])
        if name:
            if theme is not None and current_theme(theme_path)[0]!=theme_raw:raise ValueError("外观已变化，请重新打开迁移设置。")
            if lang is not None and current_language(lang_path)[0]!=lang_raw:raise ValueError("界面语言已变化，请重新打开迁移设置。")
            if current(path)[0] != raw or current_pins(pin_path)[0] != pin_raw or current_keys(key_path)[0]!=key_raw or (flow is not None and current_flow(flow_path)[0]!=flow_raw):
                home()
                ui.msg.set("配置已变化，请核对后再次导出。")
                return
            export_package(Path(name), outgoing(), pins,keys=keys,flow=flow or None,theme=theme if theme_raw is not None else None,language=lang if lang_raw is not None else None)
            ui.msg.set("已导出至 " + name)

    def choose(restore):
        folder = path.parent / "layout-backups"
        if restore and not folder.is_dir():
            ui.msg.set("尚无自动备份。每次替换或合并前会先备份。")
            return
        name = filedialog.askopenfilename(parent=ui.root, filetypes=[("FlowDeck 设置", "*.json")],
                                        **({"initialdir": str(folder)} if restore else {}))
        if name:
            draw(*load_package(Path(name),with_language=True), False)

    def draw(incoming, incoming_pins, incoming_keys, incoming_flow, incoming_theme, incoming_lang, merge, enabled=(True,True,True,True,True,True), overrides=frozenset()):
        import tkinter as tk
        from text_flow import STEPS
        take_layout,take_pins,take_keys,take_flow,take_theme,take_lang=enabled
        can_lang=lang is not None and incoming_lang is not None and not (merge and lang_raw is not None)
        next_lang=incoming_lang if can_lang and take_lang and incoming_lang!=lang else None
        can_theme=theme is not None and incoming_theme is not None and not (merge and theme_raw is not None)
        next_theme=incoming_theme if can_theme and take_theme and incoming_theme!=theme else None
        can_flow=flow is not None and incoming_flow is not None and not (merge and flow)
        next_flow=incoming_flow if can_flow and take_flow else None
        planned = (combine(groups, incoming,extra_pages=True) if merge else incoming) if take_layout else groups
        planned_pins = plan_pins(pins, incoming_pins, merge) if take_pins else pins
        expanded=expanded_pin_scopes(pins,planned_pins)
        warning=(f"有 {len(expanded)} 条置顶规则从精确标题扩大到同一程序的全部同类窗口。"
                 if expanded else "")
        if take_layout and merge:
            local_rules=groups.pages.bindings
            imported=incoming.pages.bindings
            conflicts=sorted(rule for rule in imported.keys() & local_rules.keys()
                             if imported[rule]!=local_rules[rule])
            for rule in conflicts:
                if rule in overrides:planned.pages.bindings[rule]=imported[rule]
            if conflicts:
                note=f"{len(conflicts)} 条应用关联指向不同页面，其中 {len(overrides.intersection(conflicts))} 条采用迁入设置，其余保留本机。"
                warning="\n".join(filter(None,(warning,note)))
            remote={item[0]:item for row in incoming for item in row if item}
            styles={}
            for i,row in enumerate(groups):
                for j,item in enumerate(row):
                    if not item:continue
                    action=item[0]
                    other=remote.get(action)
                    if not other or item[1:]==other[1:]:continue
                    key=("style",action)
                    label="本机快捷方式" if layout.is_link(action) else action
                    styles[key]=(f"{layout.labels(groups.pages)[i]} #{j+1} · {label}",
                                 " / ".join(item[1:])," / ".join(other[1:]))
                    if key in overrides:planned[i][j]=other
            if styles:
                note=f"{len(styles)} 个动作的名称或图标不同，其中 {len(overrides.intersection(styles))} 个采用迁入设置，位置保留本机。"
                warning="\n".join(filter(None,(warning,note)))
            reserved=set(dict(groups.pages))|set(dict(incoming.pages))
            extra=[row for (key,_),row in zip(planned.pages,planned[1:]) if key not in reserved]
            if extra:
                note=f"原分区已满，{sum(map(len,extra))} 个新动作将放到下屏末尾的 {len(extra)} 个新页，需手动翻页查看。"
                warning="\n".join(filter(None,(warning,note)))
        delta = changes(groups, planned)
        next_keys=plan_keys(key_raw,keys,incoming_keys,merge) if take_keys else keys
        affected=[]
        if delta:affected.append("动作盘和应用关联")
        if planned_pins!=pins:affected.append("置顶规则")
        if next_keys!=keys:affected.append("快捷键")
        if next_theme is not None:
            affected.append("外观")
            delta.append(("外观",(THEMES[theme],),(THEMES[next_theme],)))
        if next_lang is not None:
            affected.append("界面语言")
            delta.append(("界面语言",(LANGUAGES[lang],),(LANGUAGES[next_lang],)))
        if next_flow is not None and next_flow!=flow:
            from itertools import zip_longest
            affected.append("文本流程")
            for i,(old,new) in enumerate(zip_longest(flow,next_flow),1):
                if old!=new:
                    delta.append((f"文本流程 #{i}",(STEPS[old][0],) if old else None,(STEPS[new][0],) if new else None))
        for before,after in zip(keys,next_keys):
            if before!=after:delta.append((KEY_NAMES[before[0]],key_label(before),key_label(after)))
        for i in range(max(len(pins), len(planned_pins))):
            before = pins[i] if i < len(pins) else None
            after = planned_pins[i] if i < len(planned_pins) else None
            if before != after:
                def show(pair):
                    if not pair:return None
                    exe,cls=pair
                    return (exe,_pin_label(cls) if _scope(cls)[1] else cls+" · 全部标题")
                label="扩大范围" if after in expanded else "置顶规则"
                delta.append((f"{label} #{i+1}", show(before), show(after)))
        ui.page("合并预览" if merge else "替换预览")
        options=ui.row()
        ttk.Label(options,text="导入范围").grid(row=0,column=0,rowspan=2,padx=(0,12))
        def toggle(i,var):
            updated=list(enabled)
            updated[i]=var.get()
            # A failed merge must not leave a new checkmark over an old plan.
            var.set(enabled[i])
            draw(incoming,incoming_pins,incoming_keys,incoming_flow,incoming_theme,incoming_lang,merge,tuple(updated),overrides)
        available=(True,incoming_pins is not None,incoming_keys is not None and not (merge and key_raw is not None),can_flow,can_theme,can_lang)
        for i,label in enumerate(("动作盘和应用关联","置顶规则","快捷键","文本流程","外观","界面语言")):
            if i==5 and incoming_lang is None:continue
            if i==4 and incoming_theme is None:continue
            if i==3 and incoming_flow is None:continue
            var=tk.BooleanVar(master=ui.root,value=available[i] and enabled[i])
            box=ttk.Checkbutton(options,text=label,variable=var,
                command=attempt(lambda i=i,var=var:toggle(i,var)))
            if not available[i]:box.state(["disabled"])
            box.grid(row=i//3,column=1+i%3,sticky="w",padx=(0,14))
        if take_layout and merge and (conflicts or styles):
            def resolve(actions=False):
                if actions:
                    ui.page("选择动作名称和图标")
                    ui.label("按住 Ctrl 或 Shift 多选。每行按名称 / 图标显示，保留本机位置和快捷方式目标。")
                    choices=styles
                else:
                    ui.page("选择应用关联")
                    ui.label("选中一条或多条规则，再指定用哪一边。页码和名称按合并后的布局显示。")
                    titles={key:f"{i:02} · {title}" for i,(key,title) in enumerate(planned.pages,1)}
                    choices={rule:(rule,titles[local_rules[rule]],titles[imported[rule]]) for rule in conflicts}
                chosen=set(overrides)
                def cells(rule):
                    label,left,right=choices[rule]
                    return (label,left if rule in chosen else "✓ "+left,
                            "✓ "+right if rule in chosen else right)
                table=grid(("本机位置与动作" if actions else "应用或关键词","保留本机","采用迁入"),map(cells,choices))
                table.column("name",width=265)
                for column in ("old","new"):table.column(column,width=180)
                rules=dict(zip(table.get_children(),choices))
                info=ui.label("")
                def show(*_):
                    picked=table.selection()
                    if len(picked)==1:
                        rule=rules[picked[0]]
                        label,left,right=choices[rule]
                        info.configure(text=f"{label}  →  {right if rule in chosen else left}")
                    else:info.configure(text=f"已选中 {len(picked)} 条，共 {len(chosen.intersection(choices))} 条采用迁入设置。")
                def assign(use_import):
                    for item in table.selection():
                        rule=rules[item]
                        (chosen.add if use_import else chosen.discard)(rule)
                        table.item(item,values=cells(rule))
                    show()
                table.bind("<<TreeviewSelect>>",show)
                table.selection_set(table.get_children()[0])
                show()
                line=ui.row()
                ui.button(line,"保留本机",lambda:assign(False))
                ui.button(line,"采用迁入",lambda:assign(True))
                ui.button(line,"全选",lambda:table.selection_set(*table.get_children()))
                def back(values):
                    draw(incoming,incoming_pins,incoming_keys,incoming_flow,incoming_theme,incoming_lang,True,enabled,values)
                line=ui.row()
                ui.button(line,"更新预览",attempt(lambda:back(frozenset(chosen))),True)
                ui.button(line,"放弃本次选择",attempt(lambda:back(overrides)))
            controls=ui.row()
            if conflicts:ui.button(controls,"选择关联…",attempt(resolve))
            if styles:ui.button(controls,"选择名称和图标…",attempt(lambda:resolve(True)))
        if take_layout:
            ui.label("相同页面 ID 保留本机名称和顺序。新页面追加至末尾，补入缺少的动作。" if merge else
                     "按包内顺序、页名和空页替换本机布局。旧版包按默认的两个下屏页面导入。")
            ui.label(f"下屏由 {len(groups.pages)} 页变为 {len(planned.pages)} 页。手动关联 {len(planned.pages.bindings)} 条。自动翻页记忆不迁移。")
        else:ui.label("保留本机动作盘、页面和应用关联。")
        ui.label("旧版包没有置顶规则，将完整保留本机规则。" if incoming_pins is None else
                 "保留本机置顶规则。" if not take_pins else
                 f"置顶规则由 {len(pins)} 条变为 {len(planned_pins)} 条。请核对程序和窗口类。")
        if warning:ui.label(warning,"#a64b24")
        reason=("旧版包未附快捷键，保留本机设置。" if incoming_keys is None else
                "合并保留本机已保存的快捷键。" if merge and key_raw is not None else
                "保留本机快捷键。" if not take_keys else
                "快捷键将在重启 FlowDeck 后生效，届时检查系统占用。" if keys!=next_keys else "快捷键未变化。")
        if next_flow is None:reason+=" 保留本机文本流程。"
        if next_theme is not None:reason+=" 外观重启后生效。"
        if next_lang is not None:reason+=" 界面语言重启后生效。"
        ui.label(f"{reason} 共 {len(delta)} 项差异。应用前先备份。")
        try:missing=missing_links(path,planned) if take_layout else {}
        except (OSError,ValueError):
            ui.label("未能检查快捷方式目标，请检查本机配置目录。")
        else:
            if missing:ui.label(f"本机缺少 {len(missing)} 个快捷方式目标。应用后可在迁移页集中补齐。")
        def fmt(record):
            return "  /  ".join(record) if record else "—"
        table=grid(("动作或规则", "本机", "应用后"),
                   [(a, fmt(b), fmt(c)) for a,b,c in delta])
        detail=ui.label("选择一行可查看完整差异。" if delta else "当前范围没有需要应用的变更。")
        def inspect_row(_):
            selected=table.selection()
            if selected:
                label,before,after=table.item(selected[0],"values")
                detail.configure(text=f"{label}　本机 {before}\n应用后 {after}")
        table.bind("<<TreeviewSelect>>",inspect_row)
        def commit():
            if not messagebox.askyesno("确认应用配置", (warning+"\n" if warning else "")+f"将{'合并' if merge else '替换'} {len(delta)} 项。\n仅更新{'、'.join(affected)}。\n"
                           "确认备份并应用吗？", parent=ui.root, default="no"):
                return
            restart=keys!=next_keys or next_theme is not None or next_lang is not None
            backup = apply(path, raw, planned, pin_raw, planned_pins, confirmed=True,expected_keys=key_raw,planned_keys=next_keys,
                           expected_flow=flow_raw,planned_flow=next_flow,expected_theme=theme_raw,planned_theme=next_theme,
                           expected_language=lang_raw,planned_language=next_lang)
            home()
            ui.msg.set(("请重启 FlowDeck 使配置生效。" if restart else "已更新配置。")+"备份位置 " + str(backup))
        row = ui.row()
        if delta:
            ui.button(row, "备份并应用", attempt(commit), True)
        ui.button(row, "查看替换" if merge else "查看合并", attempt(lambda: draw(incoming, incoming_pins,incoming_keys,incoming_flow,incoming_theme,incoming_lang, not merge,enabled,overrides)))
        ui.button(row, "取消", attempt(home))

    attempt(home)()
