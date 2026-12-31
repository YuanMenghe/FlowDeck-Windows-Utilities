"""Customize built-in action slots without changing their command identities."""
from pathlib import Path
import os
import tempfile
import time
import tkinter as tk
from ui_theme import tone
from tkinter import ttk, messagebox, simpledialog
import re
import secrets
from contextlib import contextmanager

DEFAULT = (
    ("置顶窗口","Everything","思源笔记","飞书消息切换","虚拟副屏","录音","防休眠"),
    ("PDF 工具","文档转换"),
    ("批量重命名","显隐扩展名","文件夹预览"),
)
EXTRA = ("资源管理器","任务管理器","记事本","计算器","画图","控制面板","放大镜","设置","AI 文档翻译")
BUILTIN = sum(DEFAULT, ()) + EXTRA
LOCAL = ("程序或文件…","文件夹…","HTTPS 网页…")


def is_link(name):
    return bool(re.fullmatch("local-[0-9a-f]{32}",name))


def link_target(value):
    if not value.isprintable() or '"' in value or len(value.encode())>4096:
        raise ValueError("目标无效或过长。")
    if value.startswith("https://"):
        from urllib.parse import urlsplit
        parts=urlsplit(value)
        if (not parts.hostname or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?",parts.netloc)
                or parts.port==0 or "\\" in value or any(c.isspace() for c in value)):
            raise ValueError("请输入有效的 HTTPS 网页地址，不要带账号或密码。")
        return value,parts.hostname[:12],"Everything"
    if not re.match(r"^[a-zA-Z]:[\\/]",value) or ":" in value[2:]:
        raise ValueError("请选择本机路径或输入 https:// 开头的网页地址。")
    path=Path(value)
    if not path.exists():
        raise ValueError("找不到指定文件或目录。")
    return str(path),(path.stem or path.drive)[:12],"资源管理器"
LABELS = ("常用动作","下屏 · 01","下屏 · 02")
START = (0,12,28)
CAP = (12,16,16)
DEFAULT_PAGES = [("office","文件与办公"), ("files","文件管理")]
MAX_PAGES = 12


def capacity(group):
    return 16 if group else 12


def labels(pages):
    return ["常用动作"] + [f"{i:02} · {name}" for i, (_, name) in enumerate(pages, 1)]


class Pages(list):
    def __init__(self, rows, bindings=None):
        super().__init__(rows)
        self.bindings={}
        if bindings is None:return
        if type(bindings) is not dict or len(bindings)>128:
            raise ValueError("应用关联应为最多 128 条的映射。")
        ids={key for key,_ in rows}
        for name,key in bindings.items():
            if type(name) is not str or type(key) is not str or key not in ids:
                raise ValueError("应用关联缺少对应的页面。")
            exe,sep,term=name.lower().partition("|")
            if sep and (not term or not term.isprintable() or term.strip()!=term or "|" in term or len(term)>64):
                raise ValueError("标题关键词需 1 到 64 个可见字符，不能包含竖线。")
            rule=exe+sep+term
            if term.startswith("host:"):
                host=term[5:]
                if exe not in ("chrome.exe","msedge.exe") or not all(
                        re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label)
                        for label in host.split(".")):
                    raise ValueError("域名规则请写 chrome.exe | host:docs.example.com 或 msedge.exe | host:example.com，不填路径或端口。")
            if exe=="explorer.exe" and term.startswith("*.") and not re.fullmatch(r"\*\.[^\\/:*?\"<>|.\s]+",term):
                raise ValueError("请每行填写一个文件扩展名，例如 explorer.exe | *.pdf。")
            if (len(exe)<=4 or not exe.endswith(".exe") or exe.strip()!=exe
                    or not exe.isprintable() or len(exe.encode("utf-16-le"))>510
                    or re.search(r'[\\/:*?"<>|]',exe) or rule in self.bindings):
                raise ValueError("请填写不含路径的程序名，例如 Feishu.exe。每条规则只可关联一页。")
            self.bindings[rule]=key

def validate_pages(pages):
    if type(pages) not in (list, tuple, Pages) or not 1 <= len(pages) <= MAX_PAGES:
        raise ValueError("下屏需要保留 1 到 12 页。")
    seen, out = set(), []
    for row in pages:
        if type(row) not in (list,tuple) or len(row) != 2 or not all(type(v) is str for v in row):
            raise ValueError("页面数据格式错误。")
        key, title = row
        if not re.fullmatch("[a-z0-9]{1,16}", key) or key in seen:
            raise ValueError("页面编号格式不正确或重复。")
        if not title.isprintable() or not 1 <= len(title.strip()) <= 10:
            raise ValueError("页面名称需 1 到 10 个可见字符。")
        out.append((key, title.strip()))
        seen.add(key)
    return Pages(out,getattr(pages,"bindings",{}))


def locate(slot):
    if -MAX_PAGES-1 <= slot < 0:
        return -slot-1,0
    if not 0 <= slot < 12 + 16 * MAX_PAGES:
        raise ValueError("未知位置")
    if slot < 12:
        return 0, slot
    page, offset = divmod(slot-12,16)
    return page+1, offset


def decode_layout(raw):
    if raw is None:
        return Pages(DEFAULT_PAGES[:1]), [[(name,name,name) for name in row]
                                         for row in (DEFAULT[0], DEFAULT[1] + DEFAULT[2])]
    if len(raw) >= 16384:
        raise ValueError("布局文件过大。")
    lines = raw.decode("utf-8").replace("\r\n","\n").removesuffix("\n").split("\n") if raw else []
    headers = []
    while lines and lines[0].startswith("@page\t"):
        headers.append(lines.pop(0).split("\t")[1:])
    pages = validate_pages(headers or DEFAULT_PAGES)
    rules={}
    while lines and lines[0].startswith("@app\t"):
        _,exe,key=lines.pop(0).split("\t")
        if exe in rules:raise ValueError("应用关联重复。")
        rules[exe]=key
    pages=Pages(pages,rules)
    groups = [[] for _ in range(len(pages)+1)]
    seen = set()
    for line in lines:
        pos,name,alias,icon = line.split("\t")
        if not pos.isascii() or not pos.isdecimal():
            raise ValueError("位置格式错误")
        group,offset = locate(int(pos))
        if (group >= len(groups) or offset < len(groups[group]) or name in seen
                or (name not in BUILTIN and not is_link(name)) or icon not in BUILTIN
                or not alias.strip() or not alias.isprintable() or len(alias)>12):
            raise ValueError("存在重复、未知或错位的动作")
        seen.add(name)
        groups[group].extend([None]*(offset-len(groups[group])))
        groups[group].append((name,alias,icon))
    return pages,groups


def parse(raw):
    return decode_layout(raw)[1]


def encode_layout(pages, groups):
    pages = validate_pages(pages)
    if not isinstance(groups,(list,tuple)) or len(groups) != len(pages)+1:
        raise ValueError("布局分区数量与页数不一致。")
    lines = ["@page\t" + key + "\t" + title for key,title in pages] if pages!=DEFAULT_PAGES else []
    lines.extend("@app\t"+exe+"\t"+key for exe,key in sorted(pages.bindings.items()))
    checked = []
    for group,row in enumerate(groups):
        if type(row) not in (list,tuple) or len(row)>capacity(group):
            raise ValueError("分区容量不正确。")
        checked.append([])
        for i,item in enumerate(row):
            if item is None:
                checked[-1].append(None)
                continue
            if type(item) not in (list,tuple) or len(item)!=3 or not all(type(v) is str for v in item):
                raise ValueError("动作结构不正确。")
            checked[-1].append(tuple(item))
            slot = (12 + 16*(group-1) if group else 0) + i
            lines.append(str(slot) + "\t" + "\t".join(item))
    data = "\n".join(lines).encode("utf-8")
    decoded=decode_layout(data)
    if decoded != (pages,checked) or decoded[0].bindings!=pages.bindings:
        raise ValueError("无法保存，请检查位置和显示名称")
    return data


def serialize(groups):
    fallback = DEFAULT_PAGES[:1] if len(groups)==2 else DEFAULT_PAGES
    return encode_layout(getattr(groups,"pages",fallback), groups)


def occupied(row):
    return len(row)-row.count(None)


def at(row,index):
    return row[index] if 0<=index<len(row) else None


def put(row,index,item):
    row.extend([None]*(index+1-len(row)))
    row[index]=item
    while row and row[-1] is None:
        row.pop()


def free_slot(row,group):
    if len(row)<capacity(group):
        return len(row)
    if None in row:
        return row.index(None)
    raise ValueError("目标分区已满。")


def move_item(groups, group, index, dest, offset=None):
    if (not 0<=group<len(groups) or not 0<=dest<len(groups)
            or not at(groups[group],index)):
        raise ValueError("动作位置已变化。")
    if dest==group and offset is None:
        return group,index
    spot = free_slot(groups[dest],dest) if offset is None else offset
    if not 0<=spot<capacity(dest):
        raise ValueError("目标位置越界。")
    item = groups[group][index]
    other = at(groups[dest],spot)
    put(groups[group],index,other)
    put(groups[dest],spot,item)
    return dest,spot


def read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@contextmanager
def layout_lock(folder):
    """Serialize cooperating Windows writers, including migration and recovery."""
    if os.name!="nt":
        yield
        return
    import hashlib,ctypes
    from ctypes import wintypes
    api=ctypes.WinDLL("kernel32",use_last_error=True)
    api.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
    api.CreateMutexW.restype=wintypes.HANDLE
    api.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
    api.WaitForSingleObject.restype=wintypes.DWORD
    api.ReleaseMutex.argtypes=api.CloseHandle.argtypes=[wintypes.HANDLE]
    key=hashlib.sha256(os.path.normcase(os.path.abspath(folder)).encode()).hexdigest()
    mutex=api.CreateMutexW(None,False,"Local\\FlowDeck.Layout."+key)
    if not mutex:raise ctypes.WinError(ctypes.get_last_error())
    try:
        status=api.WaitForSingleObject(mutex,2500)
        if status==258:raise ValueError("另一窗口正在保存配置，请稍后再次保存。")
        if status not in (0,128):raise ctypes.WinError(ctypes.get_last_error())
        try:yield
        finally:api.ReleaseMutex(mutex)
    finally:
        api.CloseHandle(mutex)


def merge_edits(initial,edited,current):
    """Compare stable page IDs, never the page number before a reorder."""
    versions=[decode_layout(raw) for raw in (initial,edited,current)]
    def choose(values,label):
        old,mine,theirs=values
        if old==mine:return theirs
        if old==theirs or mine==theirs:return mine
        raise ValueError(f"{label}已在另一窗口修改。草稿已保留，请核对后再保存。")
    titles=[dict(pages) for pages,_ in versions]
    rules=[p.bindings for p,_ in versions]
    zones=[dict(zip([None,*t],groups)) for t,(_,groups) in zip(titles,versions)]
    base,mine,current_order=map(list,titles)
    def page_state(i,key):
        return (titles[i].get(key),zones[i].get(key),
                {exe for exe,page in rules[i].items() if page==key})
    for key in base:
        for i,other in ((1,2),(2,1)):
            if key not in titles[i] and key in titles[other] and page_state(0,key)!=page_state(other,key):
                raise ValueError(f"「{titles[0][key]}」同时被删除和修改。草稿已保留，请核对后再保存。")
    shared_new=(titles[1].keys() & titles[2].keys())-titles[0].keys()
    for key in shared_new:
        if page_state(1,key)!=page_state(2,key):
            raise ValueError("新增页面编号冲突。草稿已保留，请重新核对布局。")
    # Independent appends keep the already saved page numbers. Never guess
    # where to insert a page when both editors also changed the order.
    if not shared_new and mine[:len(base)]==base and current_order[:len(base)]==base:
        order=current_order+mine[len(base):]
    else:
        order=choose([base,mine,current_order],"页面顺序")
    if len(order)>MAX_PAGES:
        raise ValueError("合并后下屏超过 12 页。草稿已保留，请减少页面后再保存。")
    names=[(k,choose([t.get(k) for t in titles],"页面名称")) for k in order]
    bindings={}
    for exe in sorted(set().union(*rules)):
        target=choose([r.get(exe) for r in rules],f"应用关联「{exe}」")
        if target is not None:bindings[exe]=target
    # Alias and icon follow an action across swaps and page reordering.
    # Absence participates in all three comparisons so removal vs edit conflicts.
    actions=[{item[0]:((k,i),item[1],item[2])
              for k,row in zone.items() for i,item in enumerate(row) if item}
             for zone in zones]
    headings={None:"常用动作",**dict(names)}
    rows={key:[] for key in headings}
    for action in sorted(set().union(*actions)):
        label="本机快捷方式" if is_link(action) else action
        states=[a.get(action,(None,None,None)) for a in actions]
        positions,aliases,icons=zip(*states)
        dest=choose(positions,f"「{label}」的位置")
        key,index=dest or positions[0]
        slot=f"「{headings.get(key,titles[0].get(key))}」第 {index+1} 格"
        alias=choose(aliases,slot+"的名称")
        icon=choose(icons,slot+"的图标")
        if dest is None:continue
        if at(rows[key],index):
            raise ValueError(f"{slot}有两个动作。草稿已保留，请核对后再保存。")
        put(rows[key],index,(action,alias,icon))
    return encode_layout(Pages(names,bindings),list(rows.values()))


def save(path, initial, groups, pages=None, *, merge=False):
    data = serialize(groups) if pages is None else encode_layout(pages, groups)
    path.parent.mkdir(parents=True,exist_ok=True)
    with layout_lock(path.parent):
        current=read(path)
        if merge and current!=initial:
            data=merge_edits(initial,data,current)
            initial=current
        _write_layout(path,initial,data)
    return data


def _write_layout(path,initial,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
    try:
        for delay in (0,.05,.15,.35,.65):
            if delay:time.sleep(delay)
            try:
                if read(path) != initial:
                    raise ValueError("布局已经在其他窗口更新，请重新打开编辑。")
                os.replace(tmp.name,path)
                break
            except PermissionError as exc:
                if getattr(exc,"winerror",None) not in (5,32,33) or delay==.65:
                    raise
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def batch_plan(groups, selected, dest):
    selected = set(selected)
    if not selected:
        raise ValueError("请先选择动作。")
    new, moved = [list(row) for row in groups], []
    for g,i in sorted(selected):
        if not 0<=g<len(groups) or not at(groups[g],i):
            raise ValueError("动作位置已变化，请重新选择。")
        moved.append(groups[g][i])
        put(new[g],i,None)
    if dest is not None:
        if not 0<=dest<len(new):
            raise ValueError("请选择目标分区。")
        if occupied(new[dest])+len(moved)>capacity(dest):
            raise ValueError("目标分区容量不足，未移动任何动作。")
        spots=[i for i in range(len(new[dest]),capacity(dest))]
        spots.extend(i for i,v in enumerate(new[dest]) if v is None)
        for i,item in zip(sorted(spots[:len(moved)]),moved):
            put(new[dest],i,item)
    return new


class Batch:
    def __init__(self, editor):
        self.editor = editor
        self.win = win = tk.Toplevel(editor.ui.root)
        win.title("批量整理动作")
        win.transient(editor.ui.root)
        win.configure(bg=tone("white"))
        frame = ttk.Frame(win,padding=18)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="按 Ctrl 多选或 Shift 连选。按原分区及格位顺序追加到目标页。").pack(anchor="w")
        bar = ttk.Frame(frame)
        bar.pack(fill="both",expand=True,pady=10)
        self.list = tk.Listbox(bar,width=58,height=12,selectmode="extended",exportselection=False,
                    relief="flat",bg=tone("#f4f8fc"),selectbackground=tone("#ceeae3"),selectforeground=tone("#183f45"))
        scroll = ttk.Scrollbar(bar,command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left",fill="both",expand=True)
        scroll.pack(side="left",fill="y")
        names = labels(editor.pages)
        self.keys = []
        for g,row in enumerate(editor.groups):
            for i,item in enumerate(row):
                if item is None:continue
                name,alias,_=item
                self.keys.append((g,i))
                self.list.insert("end",f"  {names[g]}    #{i+1}    {alias}" + (f" · {name}" if alias!=name else ""))
        self.dest = ttk.Combobox(frame,values=names,state="readonly")
        self.dest.pack(fill="x")
        self.dest.current(editor.group)
        self.status = tk.StringVar(master=win,value="仅修改编辑草稿，保存布局后生效。")
        ttk.Label(frame,textvariable=self.status,foreground=tone("#376a82")).pack(anchor="w",pady=8)
        actions = ttk.Frame(frame)
        actions.pack(fill="x")
        for label,fn in [("全选",lambda:self.list.selection_set(0,"end")),
                         ("移至所选页",lambda:self.commit(self.dest.current())),
                         ("移除所选",lambda:self.commit(None)),("取消",win.destroy)]:
            ttk.Button(actions,text=label,command=fn).pack(side="left",padx=(0,6))
        win.bind("<Escape>",lambda e:win.destroy())
        win.grab_set()
        self.list.focus_set()

    def commit(self,dest):
        selected = [self.keys[i] for i in self.list.curselection()]
        try:
            groups = batch_plan(self.editor.groups,selected,dest)
        except ValueError as err:
            self.status.set(str(err))
            return
        if dest is None and not messagebox.askyesno("移除所选",
                f"从动作盘移除 {len(selected)} 个入口？可重新添加。",parent=self.win,default="no"):
            return
        moved={self.editor.groups[g][i][0] for g,i in selected}
        self.editor.groups = groups
        if dest is not None:
            self.editor.group = dest
            self.editor.index = next(i for i,v in enumerate(groups[dest]) if v and v[0] in moved)
        self.win.destroy()
        self.editor.refresh()
        self.editor.ui.msg.set(f"已更新 {len(selected)} 个入口，请保存布局。取消将放弃本次编辑。")


class StaleAction(ValueError):
    pass


class Editor:
    def __init__(self,ui,slot,path,expected=None):
        self.ui = ui
        self.path = path
        self.raw = read(path)
        self.pending={}
        self.history=[]
        self.cursor=-1
        self.pages, self.groups = decode_layout(self.raw)
        self.old_links={x[0] for row in self.groups for x in row if x and is_link(x[0])}
        self.group, self.index = locate(slot)
        # A different editor may have saved a move while the panel was open.
        if expected:
            match=next(((g,i) for g,items in enumerate(self.groups)
                        for i,item in enumerate(items) if item and item[0]==expected),None)
            if match is None:
                raise StaleAction("这个动作已被移除，请重新打开动作盘。")
            self.group,self.index=match
        elif expected=="" and (self.group>=len(self.groups) or at(self.items,self.index)):
            raise StaleAction("这个空位已经变化，请重新打开动作盘。")
        if self.group >= len(self.groups):
            raise ValueError("页面已被其他窗口移除。")
        empty_slot = slot >= 0 and not at(self.items,self.index)
        self.drag = None
        self.hover_job = self.hover_page = None
        ui.root.title("FlowDeck   ·   编辑动作盘")
        ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    动作盘")
        ui.page("编辑动作盘")
        tools = ui.row()
        for label,command in [("新建页",self.create_page),("改页名",self.rename_page),
                ("页上移",lambda:self.shift_page(-1)),("页下移",lambda:self.shift_page(1)),("删除页",self.delete_page)]:
            ui.button(tools,label,command)
        row = ui.row()
        self.tabs = tk.Listbox(row,width=24,height=9,bg=tone("#f4f8fc"),relief="flat",
            selectbackground=tone("#ceeae3"),selectforeground=tone("#183f45"),exportselection=False,activestyle="none")
        self.tabs.pack(side="left", fill="y")
        page_scroll = ttk.Scrollbar(row,command=self.tabs.yview)
        self.tabs.configure(yscrollcommand=page_scroll.set)
        page_scroll.pack(side="left",fill="y",padx=(0,8))
        self.tabs.bind("<<ListboxSelect>>",self.page_select)
        from slot_grid import Slots
        middle=ttk.Frame(row)
        middle.pack(side="left",fill="both",expand=True)
        self.grid=Slots(middle,self,BUILTIN)
        self.grid.pack(fill="both",expand=True)
        self.list = tk.Listbox(middle, width=31, height=9, bg=tone("#f4f8fc"),relief="flat",
            selectbackground=tone("#ceeae3"),selectforeground=tone("#183f45"),exportselection=False,activestyle="none")
        self.scroll = scroll = ttk.Scrollbar(middle,command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        tools = ttk.Frame(row)
        tools.pack(side="left",padx=(12,0))
        self.toggle=ttk.Button(tools,text="列表视图",command=self.toggle_view)
        self.toggle.pack(fill="x",pady=(0,8))
        history_bar=ttk.Frame(tools)
        history_bar.pack(fill="x",pady=(0,6))
        self.undo_button=ttk.Button(history_bar,text="撤销",width=5,command=lambda:self.travel(-1))
        self.redo_button=ttk.Button(history_bar,text="重做",width=5,command=lambda:self.travel(1))
        self.undo_button.pack(side="left",expand=True,fill="x")
        self.redo_button.pack(side="left",expand=True,fill="x")
        for control in (self.grid,self.tabs,self.list):
            control.bind("<Control-z>",lambda _:self.travel(-1))
            control.bind("<Control-y>",lambda _:self.travel(1))
        for label,cmd in [("上移",lambda:self.shift(-1)),("下移",lambda:self.shift(1)),("移除",self.remove)]:
            ttk.Button(tools,text=label,command=cmd).pack(fill="x",pady=2)
        self.apps=ttk.Button(tools,text="关联应用",command=self.bind_apps)
        self.apps.pack(fill="x",pady=(12,2))
        self.list.bind("<<ListboxSelect>>",self.select)
        self.list.bind("<Delete>",lambda _:self.remove())
        self.list.bind("<ButtonPress-1>", self.begin_drag)
        self.list.bind("<B1-Motion>", self.drag_over)
        self.list.bind("<ButtonRelease-1>", self.drop)
        self.list.bind("<Escape>", self.cancel_drag)
        self.external_drop=None
        self.grid_drop=None
        if os.name=="nt":
            try:
                from layout_drop import Target
                self.external_drop=Target(self.list,self.drop_links,ui.msg.set)
                self.grid_drop=Target(self.grid,self.drop_links,ui.msg.set)
                ui.main.winfo_children()[0].configure(text="编辑动作盘    ·    可拖入文件或网页链接")
            except (ImportError,OSError,AttributeError):
                pass  # the manual picker remains available on non-STA hosts
        def field(label,values=None):
            bar = ui.row()
            ttk.Label(bar,text=label,width=9).pack(side="left")
            widget = ttk.Entry(bar,width=24) if values is None else ttk.Combobox(
                bar,values=values,width=22,state="readonly")
            widget.pack(side="left",fill="x",expand=True,ipady=3,padx=(0,8))
            return widget,bar
        self.alias,bar = field("显示名称")
        self.icon,bar = field("图标来源",BUILTIN)
        self.gallery=ttk.Button(bar,text="查看图标…",command=self.pick_icon)
        self.gallery.pack(side="left")
        self.icon.bind("<<ComboboxSelected>>",lambda _:self.grid.draw())
        self.alias.bind("<KeyRelease>",lambda _:self.grid.draw())
        self.dest,bar = field("放入分区",LABELS)
        self.spot=ttk.Combobox(bar,state="readonly",width=23,height=16)
        self.spot.pack(side="left",padx=(0,8),ipady=3)
        self.dest.bind("<<ComboboxSelected>>",self.positions)
        self.spot.bind("<<ComboboxSelected>>",self.explain_position)
        ui.button(bar,"应用修改",self.apply)
        self.new,bar = field("添加动作",())
        ui.button(bar,"添加",self.add)
        self.change=ui.button(bar,"更换目标…",lambda:self.choose_link(None))
        bar = ui.row()
        ui.button(bar,"保存布局",self.commit,True)
        ui.button(bar,"批量整理…",self.open_batch)
        ui.button(bar,"取消",ui.close)
        self.refresh()
        if empty_slot:
            self.new.focus_set()
            self.ui.msg.set("可拖文件、文件夹或 HTTPS 链接到空位，保存后生效。"
                            if self.grid_drop else "添加动作会放入选中的空格，其他位置不变。")
        elif slot >= 0:
            self.alias.focus_set()
            self.alias.selection_range(0,"end")

    def pick_icon(self):
        if not at(self.items,self.index):return
        from slot_grid import IconPicker
        def choose(name):
            self.icon.set(name)
            self.grid.draw()
        return IconPicker(self.ui.root,self.grid,BUILTIN,self.icon.get(),choose)

    @property
    def items(self):
        return self.groups[self.group]

    def positions(self,event=None):
        dest=self.dest.current()
        self.spot_group=dest
        selected=at(self.items,self.index)
        self.spot.configure(state="readonly" if selected else "disabled")
        options=["保持原位" if dest==self.group else "自动选择空位"]
        for index in range(capacity(dest)):
            other=at(self.groups[dest],index)
            action=("原位" if (dest,index)==(self.group,self.index) else
                    "交换 · "+other[1] if other else "空位")
            options.append(f"{index//4+1} 行 {index%4+1} 列 · {action}")
        self.spot.configure(values=options)
        self.spot.current(0)
        if event is not None:self.explain_position()

    def explain_position(self,event=None):
        dest=self.dest.current()
        pos=self.spot.current()-1
        if pos<0:
            if dest==self.group:
                self.ui.msg.set("可指定行列，移到空位或与另一个动作交换。")
            elif occupied(self.groups[dest])>=capacity(dest):
                self.ui.msg.set("目标分区已满，可指定行列与已有动作交换。")
            else:
                self.ui.msg.set("默认移到空位，也可以指定行列。")
            return
        other=at(self.groups[dest],pos)
        if (self.group,self.index)==(dest,pos):
            self.ui.msg.set("这是当前位置，名称和图标仍可修改。")
            return
        location=f"「{labels(self.pages)[dest]}」第 {pos//4+1} 行第 {pos%4+1} 列"
        self.ui.msg.set((f"将与{location}的「{other[1]}」交换位置。" if other else
                         f"将移到{location}。")+"保存布局后生效。")

    def position_changed(self):
        return self.dest.current()!=self.group or self.spot.current() not in (0,self.index+1)

    def checkpoint(self):
        # Keep only active local targets in each in-memory draft. Pages is a
        # list subclass, so compare its application bindings separately.
        active={v[0] for row in self.groups for v in row if v}
        self.pending={k:v for k,v in self.pending.items() if k in active}
        state=(tuple(self.pages),dict(self.pages.bindings),tuple(map(tuple,self.groups)),self.pending.copy())
        entry=(state,self.group,self.index)
        if self.history and self.history[self.cursor][0]==state:
            self.history[self.cursor]=entry
        else:
            del self.history[self.cursor+1:]
            self.history.append(entry)
            if len(self.history)>51:self.history.pop(0)
            self.cursor=len(self.history)-1
        self.undo_button.configure(state="normal" if self.cursor>0 else "disabled")
        self.redo_button.configure(state="normal" if self.cursor+1<len(self.history) else "disabled")

    def travel(self,step):
        if self.ui.root.grab_current() is not None:return "break"
        item=at(self.items,self.index)
        if item and (self.position_changed() or (self.alias.get(),self.icon.get())!=item[1:]):
            self.ui.msg.set("请先应用当前动作的修改，再撤销或重做。")
            return "break"
        if not 0<=self.cursor+step<len(self.history):return "break"
        self.cancel_drag(None)
        self.cursor+=step
        state,self.group,self.index=self.history[self.cursor]
        pages,bindings,groups,pending=state
        self.pages=Pages(pages,bindings)
        self.groups=list(map(list,groups))
        self.pending=pending.copy()
        self.refresh()
        self.ui.msg.set(("已撤销" if step<0 else "已重做")+"一步，保存布局后生效。")
        return "break"

    def keep_fields(self):
        item=at(self.items,self.index)
        if not item:return True
        if self.position_changed():
            self.ui.msg.set("请先应用分区或位置修改，再切换动作。")
            return False
        name=self.alias.get().strip()
        if not name or not name.isprintable() or len(name)>12:
            self.ui.msg.set("请输入 1 到 12 个可见字符，再切换位置。")
            return False
        self.items[self.index]=(item[0],name,self.icon.get())
        return True

    def open_batch(self):
        if self.keep_fields():
            Batch(self)

    def toggle_view(self):
        if not self.keep_fields():return
        if self.drag:self.cancel_drag(None)
        if self.grid.winfo_manager():
            self.grid.pack_forget()
            self.list.pack(side="left",fill="both",expand=True)
            self.scroll.pack(side="left",fill="y")
            self.toggle.configure(text="网格视图")
        else:
            self.list.pack_forget()
            self.scroll.pack_forget()
            self.grid.pack(fill="both",expand=True)
            self.toggle.configure(text="列表视图")
        self.refresh()

    def refresh(self):
        self.tabs.delete(0,"end")
        self.show_apps()
        names = labels(self.pages)
        for i,label in enumerate(names):
            self.tabs.insert("end", f"  {label}   {occupied(self.groups[i])}/{capacity(i)}")
        self.tabs.selection_set(self.group)
        self.tabs.activate(self.group)
        self.tabs.see(self.group)
        self.dest.configure(values=names)
        self.list.delete(0,"end")
        for i in range(capacity(self.group)):
            prefix=f"  {i//4+1} 行 {i%4+1} 列    "
            item=at(self.items,i)
            if item:
                name,alias,_=item
                note="本机快捷方式" if is_link(name) else name
                self.list.insert("end",prefix+alias+(f"   ·   {note}" if alias!=note else ""))
            else:
                self.list.insert("end",prefix+"＋ 空位")
                self.list.itemconfig(i,foreground=tone("#758896"))
        self.index = max(0,min(self.index,capacity(self.group)-1))
        self.list.selection_set(self.index)
        self.list.activate(self.index)
        self.list.see(self.index)
        used = {item[0] for group in self.groups for item in group if item}
        available = [name for name in BUILTIN if name not in used]+list(LOCAL)
        self.new.configure(values=available)
        self.new.set(available[0] if available else "")
        self.load()

    def load(self):
        self.checkpoint()
        occupied_slot=bool(at(self.items,self.index))
        self.gallery.configure(state="normal" if occupied_slot else "disabled")
        self.icon.configure(state="readonly" if occupied_slot else "disabled")
        local=at(self.items,self.index) and is_link(self.items[self.index][0])
        if self.change is not None:
            self.change.configure(state="normal" if local else "disabled")
        self.alias.delete(0,"end")
        self.dest.current(self.group)
        self.dest.configure(state="readonly" if at(self.items,self.index) else "disabled")
        self.positions()
        if at(self.items,self.index):
            name,alias,icon = self.items[self.index]
            self.alias.insert(0,alias)
            self.icon.set(icon)
            self.grid.draw()
            if local:
                self.ui.msg.set("目标只存在本机。导出含显示名称，换机后请重新指定目标。")
                return
                self.ui.msg.set(f"「{name}」拖到空位可移动，拖到动作可交换。停在左侧页名上可预览该页。")
        else:
            self.icon.set("")
            self.grid.draw()
            self.ui.msg.set("可在选中的空位添加动作，其他位置不变。")

    def select(self,*args):
        if self.list.curselection():
            if not self.keep_fields():
                self.list.selection_clear(0,"end")
                self.list.selection_set(self.index)
                return
            self.index = self.list.curselection()[0]
            self.load()

    def switch(self,group):
        if not self.keep_fields():
            self.tabs.selection_clear(0,"end")
            self.tabs.selection_set(self.group)
            return
        self.group,self.index = group,0
        self.refresh()

    def page_select(self,*args):
        selected = self.tabs.curselection()
        if selected and selected[0]!=self.group:
            self.switch(selected[0])

    def _editable(self):
        if not self.group:
            self.ui.msg.set("常用动作固定在上屏。请先选中下屏页面。")
            return False
        return True

    def show_apps(self):
        count=sum(k==self.pages[self.group-1][0] for k in self.pages.bindings.values()) if self.group else 0
        self.apps.configure(text=f"关联应用 ({count})" if count else "关联应用",state="normal" if self.group else "disabled")

    def bind_apps(self):
        if not self._editable():return
        key,title=self.pages[self.group-1]
        rules=self.pages.bindings
        dlg=tk.Toplevel(self.ui.root)
        dlg.title("关联应用 · "+title)
        dlg.transient(self.ui.root)
        frame=ttk.Frame(dlg,padding=16)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="在这些应用中打开动作盘时，优先显示「"+title+"」。").pack(anchor="w")
        ttk.Label(frame,text="每行一条。只写 Feishu.exe 可关联整个应用。").pack(anchor="w",pady=4)
        ttk.Label(frame,text="按选中文件切换可写 explorer.exe | *.pdf，多选时须全部指向同一页。").pack(anchor="w")
        ttk.Label(frame,text="按窗口标题切换可写 msedge.exe | 思源 或 WINWORD.EXE | .docx。").pack(anchor="w")
        ttk.Label(frame,text="Chrome / Edge 可写 chrome.exe | host:docs.example.com。").pack(anchor="w")
        ttk.Label(frame,text="标题优先。设置域名后打开动作盘会读取网页地址，只匹配完整域名。").pack(anchor="w")
        ttk.Label(frame,text="较长的关键词优先。关键词随配置导出，请避免填写隐私信息。").pack(anchor="w",pady=4)
        entry=tk.Text(frame,width=50,height=8,wrap="none",undo=True)
        entry.insert("1.0","\n".join(sorted(n for n,k in rules.items() if k==key)))
        entry.pack(fill="both",expand=True)
        def pick():
            from tkinter import filedialog
            name=filedialog.askopenfilename(parent=dlg,filetypes=[("程序","*.exe")])
            if name:entry.insert("end","\n"+Path(name).name)
        def accept():
            names={"|".join(p.strip() for p in s.lower().split("|"))
                   for s in entry.get("1.0","end").splitlines() if s.strip()}
            updated={n:k for n,k in rules.items() if k!=key}
            moved=names.intersection(updated)
            updated.update(dict.fromkeys(names,key))
            try:checked=Pages(self.pages,updated)
            except ValueError as err:
                messagebox.showerror("请检查程序名",str(err),parent=dlg)
                return
            if moved and not messagebox.askyesno("移动关联","以下应用已关联其他页，改为当前页？\n"+"、".join(sorted(moved)),parent=dlg,default="no"):return
            self.pages=checked
            self.checkpoint()
            self.show_apps()
            self.ui.msg.set(f"「{title}」有 {len(names)} 条关联规则。保存布局后生效。")
            dlg.destroy()
        row=ttk.Frame(frame)
        row.pack(fill="x",pady=(10,0))
        ttk.Button(row,text="选择程序…",command=pick).pack(side="left")
        ttk.Button(row,text="应用",command=accept).pack(side="right")
        ttk.Button(row,text="取消",command=dlg.destroy).pack(side="right",padx=6)
        dlg.bind("<Escape>",lambda e:dlg.destroy())
        dlg.grab_set()
        entry.focus_set()

    def name_page(self,create):
        if not self.keep_fields():return
        if create and len(self.pages)>=MAX_PAGES:
            self.ui.msg.set("下屏最多 12 页。")
            return
        if not create and not self._editable():
            return
        key,old = (secrets.token_hex(6),"") if create else self.pages[self.group-1]
        name = simpledialog.askstring("新建页面" if create else "页面改名","页面名称（1 到 10 字）",
                                      initialvalue=old,parent=self.ui.root)
        if name is None:
            return
        pages = list(self.pages)
        if create:
            pages.append((key,name))
        else:
            pages[self.group-1] = (key,name)
        try:
            self.pages = Pages(validate_pages(pages),self.pages.bindings)
        except ValueError as err:
            self.ui.msg.set(str(err))
            return
        if create:
            self.groups.append([])
            self.switch(len(self.pages))
        else:
            self.refresh()

    def create_page(self):
        self.name_page(True)

    def rename_page(self):
        self.name_page(False)

    def delete_page(self):
        if not self._editable():
            return
        if len(self.pages)<=1:
            self.ui.msg.set("下屏至少保留一页。")
            return
        key,title = self.pages[self.group-1]
        if not messagebox.askyesno("删除页面",f"移除「{title}」和其中 {occupied(self.items)} 个入口？"
                      "本页的应用关联也会移除。保存布局后才生效。",default="no",parent=self.ui.root):
            return
        self.pages.pop(self.group-1)
        self.pages.bindings={n:k for n,k in self.pages.bindings.items() if k!=key}
        self.groups.pop(self.group)
        self.group,self.index=min(self.group,len(self.pages)),0
        self.refresh()

    def shift_page(self,step):
        if not self.keep_fields():return
        dest = self.group+step
        if not self._editable() or not 1<=dest<=len(self.pages):
            return
        self.pages.insert(dest-1,self.pages.pop(self.group-1))
        self.groups.insert(dest,self.groups.pop(self.group))
        self.group = dest
        self.refresh()

    def begin_drag(self,event):
        self.drag = None
        if not self.keep_fields():return "break"
        self.list.focus_set()
        if self.list.size():
            idx = self.list.nearest(event.y)
            box = self.list.bbox(idx)
            if box and box[1]<=event.y<box[1]+box[3]:
                self.index = idx
                self.list.selection_clear(0,"end")
                self.list.selection_set(idx)
                self.list.activate(idx)
                self.load()
                if at(self.items,idx):
                    self.drag = (self.group,idx)
        return "break"

    def target(self,event,*,scroll=False):
        for widget in (self.grid if self.grid.winfo_manager() else self.list,self.tabs):
            x,y = event.x_root-widget.winfo_rootx(), event.y_root-widget.winfo_rooty()
            if 0<=x<widget.winfo_width() and 0<=y<widget.winfo_height():
                if widget is self.grid:
                    return self.grid.page,self.grid.slot_at(x,y)
                if scroll:
                    if y<6:
                        widget.yview_scroll(-1,"units")
                    elif y>=widget.winfo_height()-6:
                        widget.yview_scroll(1,"units")
                idx = widget.nearest(y)
                box = widget.bbox(idx)
                if box and box[1]<=y<box[1]+box[3]:
                    return (self.group,idx) if widget is self.list else (idx,None)
        return None

    def hover_tab(self,page):
        if getattr(self,"hover_page",None)==page:return
        if self.hover_job is not None:
            self.ui.root.after_cancel(self.hover_job)
            self.hover_job=None
        self.hover_page=page
        if page is None or page==self.grid.page or not self.grid.winfo_manager():return
        start=self.drag
        def show():
            self.hover_job=None
            if self.drag!=start or self.hover_page!=page or page>=len(self.groups):return
            # Only preview the grid. The fields and undo cursor still belong
            # to the source until a drop has actually succeeded.
            self.grid.preview_page=page
            self.tabs.selection_clear(0,"end")
            self.tabs.selection_set(page)
            self.grid.draw()
            self.ui.msg.set(f"正在预览「{labels(self.pages)[page]}」。拖到空位移动，拖到动作交换，Esc 取消。")
        self.hover_job=self.ui.root.after(420,show)

    def end_preview(self):
        self.hover_tab(None)
        if isinstance(self.grid.preview_page,int):
            self.grid.preview_page=None
            self.tabs.selection_clear(0,"end")
            self.tabs.selection_set(self.group)
            self.grid.draw()
        self.grid.highlight(None)

    def drag_over(self,event):
        if self.drag:
            dest = self.target(event,scroll=True)
            self.hover_tab(dest[0] if dest and dest[1] is None else None)
            self.grid.highlight(dest[1] if dest else None)
            if dest:
                page,pos = dest
                label=labels(self.pages)[page]
                if pos is None:
                    full=occupied(self.groups[page])>=capacity(page)
                    hint="已满，请拖到具体动作交换" if full else "松开移到空位"
                    if page==self.drag[0]:hint="松开保留原位"
                    if self.grid.winfo_manager() and page!=self.grid.page:hint+="，停留可预览"
                    self.ui.msg.set(f"「{label}」{hint}。")
                elif dest==self.drag:
                    self.ui.msg.set("松开保留原位。")
                else:
                    other=at(self.groups[page],pos)
                    action=f"与「{other[1]}」交换" if other else "移动到空位"
                    self.ui.msg.set(f"「{label}」第 {pos//4+1} 行第 {pos%4+1} 列，松开{action}。Esc 取消。")
            else:
                self.ui.msg.set("松开鼠标取消移动。")
        return "break"

    def cancel_drag(self,event):
        self.drag = None
        self.end_preview()
        self.ui.msg.set("已取消拖动。")
        return "break"

    def drop(self,event):
        start,self.drag = self.drag,None
        dest = self.target(event) if start else None
        self.end_preview()
        if start:
            if dest is None:
                return self.cancel_drag(event)
            if dest==start:
                return "break"
            if not self.keep_fields():return "break"
            try:
                self.group,self.index = move_item(self.groups,*start,*dest)
                self.refresh()
            except ValueError as err:
                self.ui.msg.set(str(err))
        return "break"

    def shift(self,step):
        if not self.keep_fields():return
        target = self.index+step
        if at(self.items,self.index) and 0<=target<capacity(self.group):
            self.group,self.index=move_item(self.groups,self.group,self.index,self.group,target)
            self.refresh()

    def remove(self):
        if self.drag:return "break"
        if at(self.items,self.index):
            put(self.items,self.index,None)
            self.refresh()

    def drop_links(self,values,start):
        if self.ui.root.grab_current() is not None or self.drag is not None:
            self.ui.msg.set("请先完成当前操作。")
            return False
        cap=capacity(self.group)
        slots=[i%cap for i in range(start,start+cap) if not at(self.items,i%cap)]
        if not values or len(slots)<len(values):
            self.ui.msg.set(f"本区剩余 {len(slots)} 个空位，未添加任何动作。")
            return False
        try:
            additions=[link_target(v) for v in values]
        except (ValueError,OSError) as exc:
            self.ui.msg.set(str(exc))
            return False
        if at(self.items,self.index):
            _,title,icon=self.items[self.index]
            if (self.alias.get(),self.icon.get(),self.dest.current())!=(title,icon,self.group):
                self.ui.msg.set("请先应用当前动作的修改，再拖入新动作。")
                return False
        trial=list(self.items)
        links={}
        for slot,(target,title,icon) in zip(slots,additions):
            key="local-"+secrets.token_hex(16)
            links[key]=target
            put(trial,slot,(key,title,icon))
        groups=list(self.groups)
        groups[self.group]=trial
        try:
            encode_layout(self.pages,groups)
        except ValueError as exc:
            self.ui.msg.set(str(exc))
            return False
        self.groups[self.group]=trial
        self.pending.update(links)
        self.index=slots[0]
        self.refresh()
        self.alias.focus_set()
        self.alias.selection_range(0,"end")
        self.ui.msg.set(f"已添加 {len(links)} 个草稿，保存布局后生效。原文件未移动。")
        return True

    def choose_link(self,kind):
        from tkinter import filedialog
        edit=kind is None
        item=at(self.items,self.index)
        if edit and not (item and is_link(item[0])):
            self.ui.msg.set("请先选中一个本机快捷方式。")
            return
        if kind==LOCAL[0]:
            value=filedialog.askopenfilename(parent=self.ui.root,title="选择程序或文件")
        elif kind==LOCAL[1]:
            value=filedialog.askdirectory(parent=self.ui.root,title="选择文件夹")
        else:
            old="https://"
            if edit:
                old=self.pending.get(item[0])
                if old is None:
                    try:
                        with (self.path.parent/"shortcuts"/item[0]).open(encoding="utf8") as f:
                            old=f.read(4097)
                    except (OSError,UnicodeError):
                        old=""
            value=simpledialog.askstring("更换目标" if edit else "添加网页",
                "本机完整路径或 HTTPS 网页" if edit else "HTTPS 网页地址（请勿包含密钥）",
                initialvalue=old,parent=self.ui.root)
        if not value:return
        try:
            target,title,icon=link_target(value)
            if kind==LOCAL[2] and not target.startswith("https://"):
                raise ValueError("请输入 HTTPS 网页。")
        except (ValueError,OSError) as err:
            self.ui.msg.set(str(err))
            return
        if edit:
            if not self.apply():return
            _,title,icon=self.items[self.index]
        elif item:
            self.index=free_slot(self.items,self.group)
        key="local-"+secrets.token_hex(16)
        self.pending[key]=target
        put(self.items,self.index,(key,title,icon))
        self.refresh()
        self.alias.focus_set()
        self.alias.selection_range(0,"end")

    def add(self):
        if not self.keep_fields():return
        name = self.new.get()
        if name and occupied(self.items)<capacity(self.group):
            if name in LOCAL:return self.choose_link(name)
            if at(self.items,self.index):
                self.index = free_slot(self.items,self.group)
            put(self.items,self.index,(name,name,name))
            self.refresh()
        else:
            self.ui.msg.set("本区已满或没有更多可添加的动作。")

    def apply(self):
        if not at(self.items,self.index):
            return True
        alias = self.alias.get().strip()
        dest = self.dest.current()
        if not alias or not alias.isprintable() or len(alias)>12:
            self.ui.msg.set("请输入 1 到 12 个可见字符，短名称更便于显示。")
            return False
        if not 0<=dest<len(self.groups):
            self.ui.msg.set("请重新选择目标分区。")
            return False
        offset=self.spot.current()-1
        if offset>=0 and self.spot_group!=dest:
            self.positions()
            self.ui.msg.set("目标分区已变化，请重新选择位置。")
            return False
        if offset<0 and dest!=self.group and occupied(self.groups[dest])>=capacity(dest):
            self.ui.msg.set("目标分区已满，请指定行列与已有动作交换。")
            return False
        name = self.items[self.index][0]
        if dest!=self.group or offset>=0:
            self.group,self.index=move_item(self.groups,self.group,self.index,dest,
                                            offset if offset>=0 else None)
        self.items[self.index]=(name,alias,self.icon.get())
        self.refresh()
        return True

    def commit(self):
        if not self.apply():
            return
        written=[]
        cleanup_failed=False
        try:
            # Migration and other editors use this same mutex to rebind shortcuts.
            with layout_lock(self.path.parent):
                shortcuts=self.path.parent/"shortcuts"
                try:
                    for row in self.groups:
                        for item in row:
                            if not item or item[0] not in self.pending:continue
                            file=shortcuts/item[0]
                            shortcuts.mkdir(parents=True,exist_ok=True)
                            with file.open("xb") as f:
                                written.append(file)
                                f.write(self.pending[item[0]].encode())
                    saved=save(self.path,self.raw,self.groups,pages=self.pages,merge=True)
                except (OSError,ValueError) as exc:
                    for file in written:
                        try:
                            file.unlink(missing_ok=True)
                        except OSError:
                            cleanup_failed=True
                    if cleanup_failed:
                        raise ValueError(f"{exc} 未能清理部分新建快捷方式记录。") from None
                    raise
                kept={item[0] for row in parse(saved) for item in row if item}
                for key in self.old_links-kept:
                    try:
                        (shortcuts/key).unlink(missing_ok=True)
                    except OSError:
                        cleanup_failed=True
        except (OSError,ValueError) as exc:
            self.ui.msg.set(str(exc))
            return
        if cleanup_failed:
            messagebox.showwarning("布局已保存","旧快捷方式的本机记录未能清理。",parent=self.ui.root)
        self.ui.close()


def present(ui,slot:int,expected=None):
    try:
        return Editor(ui,slot,Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"layout.tsv",expected)
    except StaleAction as err:
        ui.page("动作盘已更新")
        ui.label(str(err))
        ui.button(ui.row(),"关闭",ui.close)
    except (KeyError,OSError,ValueError):
        ui.page("无法读取动作盘布局")
        ui.label("请检查布局文件和本机访问权限。原文件未覆盖。")
        ui.button(ui.row(),"关闭",ui.close)
