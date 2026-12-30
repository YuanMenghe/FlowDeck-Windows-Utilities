"""Batch rename editor. Stages changes in memory until explicit confirmation."""
import os
import json
from pathlib import Path
import re
import secrets
import stat
import tkinter as tk
from tkinter import font as tkfont
from ui_theme import follow_work_area, text_selection_style, tone, window_work_size
from tkinter import ttk, filedialog, messagebox
from dataclasses import dataclass


class Error(Exception):
    pass


def invalid(s):
    if not s or not s.strip(' .'):
        return '文件名为空'
    if re.search(r'[\x00-\x1f<>:"/\\|?*]',s):
        return '含非法字符'
    if s.endswith((' ','.')):
        return '末尾有点或空格'
    if len(s.encode('utf-16-le'))>510:
        return '文件名过长'
    if re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]',
                    s.split('.')[0].rstrip(),re.I):
        return '系统保留名'
    return ''


def stamp(path):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400:
        raise Error('仅支持普通文件，不支持链接和目录')
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns


@dataclass(frozen=True)
class File:
    path: Path
    version: tuple

    @classmethod
    def read(cls, path):
        p=Path(path).absolute()
        return cls(p,stamp(p))


def key(name):
    return name.casefold()


def validate(files, names, occupied):
    if not files or len(files)!=len(names):
        raise Error(f'已选 {len(files)} 个文件，编辑框有 {len(names)} 行，请逐行对应')
    if len({f.path.parent for f in files})!=1:
        raise Error('请一次选择同一文件夹中的文件')
    originals={key(f.path.name) for f in files}
    if len(originals)!=len(files):
        raise Error('原始文件重复或仅大小写不同')
    others={key(n) for n in occupied}-originals
    errors=[invalid(n) for n in names]
    seen={}
    for i,name in enumerate(names):
        k=key(name)
        if errors[i]:
            continue
        if k in others:
            errors[i]='已存在'
        elif k in seen:
            errors[i]=errors[seen[k]]='目标重复'
        seen[k]=i
    return errors


def number_conflicts(files,names,occupied,hidden_ext=None):
    """Keep existing owners and explicit draft names ahead of generated suffixes."""
    errors=validate(files,names,occupied)
    for i,error in enumerate(errors,1):
        if error and error not in ('已存在','目标重复'):
            raise Error(f'第 {i} 行{error}，请先修正')
    originals={key(f.path.name) for f in files}
    taken={key(n) for n in occupied}-originals
    owners={key(name):i for i,(f,name) in enumerate(zip(files,names))
            if key(f.path.name)==key(name)}
    reserved=taken | {key(n) for n in names}
    result=list(names)
    counters={}
    for i,name in enumerate(names):
        k=key(name)
        if k not in taken and owners.setdefault(k,i)==i:
            continue
        ext=Path(name).suffix if hidden_ext is None else hidden_ext[i]
        stem=name.removesuffix(ext)
        group=(key(stem),key(ext))
        n=counters.get(group,2)
        while True:
            candidate=f'{stem} ({n}){ext}'
            if invalid(candidate):
                raise Error(f'第 {i+1} 行加编号后文件名过长，请先缩短名称')
            n+=1
            if key(candidate) not in reserved:
                break
        counters[group]=n
        reserved.add(key(candidate))
        result[i]=candidate
    return result


def _move(src, dst):
    if os.name=='nt':
        os.rename(src,dst)  # Win32 fails when dst exists, including a dangling link.
    else:
        # Test hosts without Win32. Never use POSIX rename, which can overwrite.
        os.link(src,dst,follow_symlinks=False)
        os.unlink(src)


def _checked_move(src,dst,version):
    if stamp(src)!=version:
        raise Error('文件已变化，请重新选择')
    if os.path.lexists(dst):
        raise Error('目标被占用')
    _move(src,dst)


def _store():
    return Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"rename-recovery"


def _records():
    if os.name!='nt' or not os.environ.get("LOCALAPPDATA"):return []
    return sorted(p for p in _store().glob('*.dpapi') if re.fullmatch(r'[a-f0-9]{32}\.dpapi',p.name))


class Record:
    """Hold an exclusive byte lock until this batch finishes or the editor closes."""
    def __init__(self,path,mode):
        import msvcrt
        self.path=path
        self.file=path.open(mode)
        try:msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.file.close()
            raise Error("这批文件仍由另一个窗口处理，请稍后再试。") from None

    @classmethod
    def save(cls,changes,stages):
        import siyuan
        parent=changes[0][0].path.parent
        rows=[[f.path.name,dst.name,tmp.name,f.version] for (f,dst),tmp in zip(changes,stages)]
        try:
            data=siyuan.dpapi(json.dumps(["rename-v1",str(parent),rows]).encode(),True)
            folder=_store()
            folder.mkdir(exist_ok=True,parents=True)
            record=cls(folder/(secrets.token_hex(16)+'.dpapi'),'x+b')
        except (OSError,siyuan.Error,KeyError):
            raise Error("无法保存本机恢复清单，未改动文件。") from None
        try:
            record.file.write(data)
            record.file.flush()
            os.fsync(record.file.fileno())
        except OSError:
            record.finish()
            raise Error("恢复清单写入失败，未改动文件。") from None
        return record

    def finish(self):
        self.file.close()
        try:self.path.unlink()
        except OSError:pass  # Reopening must always recheck the actual names.

    def read(self):
        import siyuan
        try:
            fmt,folder,rows=json.loads(siyuan.dpapi(self.file.read(),False))
            parent=Path(folder)
            if fmt!="rename-v1" or not parent.is_absolute() or not rows:raise ValueError()
            changes,stages=[],[]
            for src,dst,tmp,version in rows:
                if (invalid(src) or invalid(dst) or not re.fullmatch(r'\.flowdeck-[a-f0-9]{24}\.tmp',tmp)
                        or len(version)!=4 or not all(type(v) is int for v in version)):
                    raise ValueError()
                changes.append((File(parent/src,tuple(version)),parent/dst))
                stages.append(parent/tmp)
        except (ValueError,TypeError,siyuan.Error,OverflowError):
            raise Error("恢复清单损坏或不属于当前 Windows 用户，未改动文件。") from None
        return changes,stages

    def reconstruct(self,changes,stages):
        parent=changes[0][0].path.parent
        names=set(os.listdir(parent))
        locations=[]
        pending=[]
        for i,((f,dst),tmp) in enumerate(zip(changes,stages)):
            matches=[p for p in (f.path,tmp,dst) if p.name in names and stamp(p)==f.version]
            if len(matches)!=1 or not f.version[1]:
                raise Error(f'无法唯一核实「{f.path.name}」的身份，请检查文件是否已移动或修改。未自动恢复。')
            locations.append(matches[0])
            if matches[0].name==dst.name:pending.append((i,dst,tmp))
        occupied={key(name) for name in names}-{key(p.name) for p in locations}
        if any(key(f.path.name) in occupied or key(tmp.name) in occupied
               for (f,_),tmp in zip(changes,stages)):
            raise Error("原名或暂存名被其他文件占用，未移动任何文件。请先处理冲突。")
        # Free all destination names before restoring cycles and case-only changes.
        pending.extend((i,stages[i],f.path) for i,(f,_) in enumerate(changes)
                       if locations[i].name!=f.path.name)
        return Recovery(changes,locations,pending,self)


class Recovery(Error):
    """Retry only unfinished reverse moves, checking identity on every move."""
    def __init__(self,changes,locations,pending,record=None):
        self.record=record
        self.changes=changes
        self.locations=locations
        self.pending=pending
        super().__init__('未完全恢复原名')

    def __str__(self):
        rows=[f'{self.locations[i].name} → {f.path.name}'
              for i,(f,_) in enumerate(self.changes) if self.locations[i].name!=f.path.name]
        return ('未完全恢复原名。请勿删除临时文件。解除占用后可在本窗口重试恢复。'
                '\n'+str(self.changes[0][0].path.parent)+'\n'+'\n'.join(rows))

    def retry(self):
        failed=[]
        for i,src,dst in self.pending:
            # If the first reverse move failed, never touch a different file
            # that happens to occupy its staging name.
            if self.locations[i].name!=src.name:
                failed.append((i,src,dst))
                continue
            try:
                _checked_move(src,dst,self.changes[i][0].version)
            except (Error,OSError):
                failed.append((i,src,dst))
            else:
                self.locations[i]=dst
        self.pending=failed
        if not failed and self.record:self.record.finish()
        return not failed


def _saved_path():
    return _store()/'saved-undo.dpapi'


def save_undo(plan):
    import siyuan
    files,names=plan
    folder=files[0].path.parent
    if any(validate(files,names,os.listdir(folder))):
        raise Error('原名已被占用，无法保存可用的撤销记录。')
    rows=[]
    for f,name in zip(files,names,strict=True):
        if not f.version[1] or stamp(f.path)!=f.version:
            raise Error('文件已变化或无法核实身份，未保存撤销记录。')
        rows.append([f.path.name,name,f.version])
    data=siyuan.dpapi(json.dumps(['undo-v1',str(folder),rows]).encode(),True)
    dest=_saved_path()
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_suffix('.'+secrets.token_hex(12)+'.tmp')
    out=tmp.open('xb')
    try:
        with out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        _move(tmp,dest)
    except FileExistsError:
        raise Error('本机已有一批记录，请先撤销或清除旧记录。') from None
    finally:
        tmp.unlink(missing_ok=True)


def read_undo(record):
    import siyuan
    try:
        fmt,folder,rows=json.loads(siyuan.dpapi(record.file.read(),False))
        parent=Path(folder)
        if fmt!='undo-v1' or not parent.is_absolute() or not rows:
            raise ValueError()
        files,names=[],[]
        for current,original,version in rows:
            if (invalid(current) or invalid(original) or current==original or
                    len(version)!=4 or not all(type(n) is int for n in version) or not version[1]):
                raise ValueError()
            files.append(File(parent/current,tuple(version)))
            names.append(original)
        return files,names
    except (ValueError,TypeError,OverflowError,siyuan.Error):
        raise Error('无法读取撤销记录，请检查当前 Windows 账户或清除损坏记录。') from None


def forget_matching(plan):
    if os.name!='nt' or not os.environ.get("LOCALAPPDATA"):return
    try:
        record=Record(_saved_path(),'r+b')
    except (OSError,Error):
        return
    try:
        if read_undo(record)==plan:
            record.finish()
    except (OSError,Error):
        pass
    finally:
        record.file.close()


def occupied_names(parent):
    """Read long and 8.3 names together. Only trusted bundled builds have this worker."""
    import subprocess,sys
    base=Path(__file__).resolve().parent.parent
    exe=base/"FlowDeck.exe"
    if os.name!='nt' or not exe.is_file() or Path(sys.executable)!=base/"runtime"/"python.exe":
        return os.listdir(parent)
    try:
        data=subprocess.run([str(exe),"--rename-inventory"],input=str(parent).encode("utf8"),
                            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW,check=True).stdout
        if not data.endswith(b'\0'):
            raise OSError('无法完整检查目录')
        return data[:-1].decode("utf8").split('\0')
    except (subprocess.SubprocessError,UnicodeError) as exc:
        raise OSError('目录检查超时或读取失败，未改名') from exc


def commit(files,names):
    """Return an undo plan. Neither forward nor reverse operation replaces a file."""
    if not files:
        raise Error('请先选择文件')
    parent=files[0].path.parent
    errors=validate(files,names,occupied_names(parent))
    if any(errors):
        raise Error(f'第 {next(i for i,e in enumerate(errors,1) if e)} 行有冲突，请修正')
    for f in files:
        if stamp(f.path)!=f.version:
            raise Error('文件已变化，请重新选择')
    changes=[(f,parent/name) for f,name in zip(files,names) if f.path.name!=name]
    if not changes:
        raise Error('文件名没有变化')
    stages=[parent/('.flowdeck-'+secrets.token_hex(12)+'.tmp') for _ in changes]
    journal=[]
    locations=[f.path for f,_ in changes]
    record=Record.save(changes,stages) if os.name=='nt' else None
    try:
        for i,((f,dst),tmp) in enumerate(zip(changes,stages)):
            _checked_move(f.path,tmp,f.version)
            locations[i]=tmp
            journal.append((i,tmp,f.path))
        for i,((f,dst),tmp) in enumerate(zip(changes,stages)):
            _checked_move(tmp,dst,f.version)
            locations[i]=dst
            journal.append((i,dst,tmp))
    except (Error,OSError) as exc:
        recovery=Recovery(changes,locations,journal[::-1],record)
        if not recovery.retry():
            raise recovery from exc
        raise Error('改名中止，已恢复原名。请检查占用、权限和名称冲突。') from exc
    if record:record.finish()
    return ([File(dst,f.version) for f,dst in changes],[f.path.name for f,_ in changes])


def search_pattern(value,case=False,word=False,regex=False):
    if not value:
        raise Error('请输入查找内容')
    pattern=value if regex else re.escape(value)
    if word:
        pattern=r'(?<!\w)(?:'+pattern+r')(?!\w)'
    try:
        return re.compile(pattern,0 if case else re.I)
    except (OverflowError, RecursionError) as exc:
        raise Error('正则表达式嵌套过深或重复次数过大，请简化规则。') from exc


def transform(lines, mode, value='', replacement='', position=0, count=1,
              case=False, word=False, regex=False, start=1, digits=2):
    if mode=='查找替换':
        rx=search_pattern(value,case,word,regex)
        return [rx.sub(replacement if regex else lambda _:replacement,s) for s in lines]
    if not 1<=digits<=12 or count<1 or start<0:
        raise Error('位数须为 1 至 12，删除长度至少为 1，起始编号不可为负')
    out=[]
    for i,s in enumerate(lines):
        pos=min(len(s),max(0,position-1 if position>=0 else
                           len(s)+position+(0 if mode=='删除字符' else 1)))
        if mode=='删除字符':
            s=s[:pos]+s[pos+count:]
        elif mode=='全文替换':
            s=value
        else:
            token=(str(i+start).zfill(digits)+value) if mode=='自动编号' else value
            s=s[:pos]+token+s[pos:]
        out.append(s)
    return out


RULES={
    '查找替换':('find',('value','replacement','case','word','regex')),
    '逐个替换':('single',('value','replacement','case','word','regex')),
    '增加字符':('insert',('position','value')),
    '删除字符':('remove',('position','count')),
    '全文替换':('replace',('value',)),
    '自动编号':('number',('position','start','digits','separator')),
}


def rule_path(mode):
    return _store().parent/'rename-rules'/(RULES[mode][0]+'.dpapi')


def checked_rule(mode,values):
    if not isinstance(values,dict) or set(values)!=set(RULES[mode][1]):
        raise Error('规则字段不完整。')
    for key,v in values.items():
        if key in ('case','word','regex'):
            if type(v) is not bool:raise Error('查找选项无效。')
        elif not isinstance(v,str) or len(v)>1024 or re.search(r'[\x00\r\n\ud800-\udfff]',v):
            raise Error('每个参数限 1024 个字符，不能含换行。')
        elif key in ('position','count','start','digits'):
            if not re.fullmatch(r'[+-]?[0-9]{1,12}',v.strip()):
                raise Error('请检查规则中的数字。')
            n=int(v)
            if (key=='digits' and not 1<=n<=12 or key=='start' and n<0 or key=='count' and n<1):
                raise Error('位数须为 1 至 12，删除长度至少为 1，起始编号不可为负。')
    if 'regex' in values:
        rx=search_pattern(values['value'],values['case'],values['word'],values['regex'])
        if values['regex']:rx.sub(values['replacement'],'')
    elif mode in ('增加字符','全文替换') and not values['value']:
        raise Error('请先输入文字。')
    return values


def write_rule(mode,values,*,overwrite=True):
    import siyuan
    path=rule_path(mode)
    payload=json.dumps(['rename-rule-v1',mode,checked_rule(mode,values)]).encode()
    data=siyuan.dpapi(payload,True)
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_suffix('.'+secrets.token_hex(12)+'.tmp')
    out=tmp.open('xb')
    try:
        with out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if overwrite:os.replace(tmp,path)
        else:_move(tmp,path)
    finally:tmp.unlink(missing_ok=True)


def read_rule(mode):
    import siyuan
    with rule_path(mode).open('rb') as stream:
        data=stream.read(65537)
    if len(data)>65536:raise Error('规则记录过大，请重新保存。')
    payload=json.loads(siyuan.dpapi(data,False))
    if not isinstance(payload,list) or len(payload)!=3 or payload[:2]!=['rename-rule-v1',mode]:
        raise Error('规则类型不匹配，请重新保存。')
    return checked_rule(mode,payload[2])


def column(text):
    text=text.replace('\r\n','\n').replace('\r','\n').removesuffix('\n')
    if '\t' in text:
        raise Error('请只复制一列文件名')
    return text.split('\n')


def confirm_long_batch(parent, folder, changes, extension_count, *,
                       title='确认重命名', action='确认改名', draft_note=''):
    dialog = tk.Toplevel(parent)
    dialog.title(title)
    dialog.transient(parent)
    follow_work_area(dialog,initial_window=parent,work_size=window_work_size)
    max_w = dialog.maxsize()[0]
    frame = ttk.Frame(dialog, padding=14)
    frame.pack(fill='both', expand=True)
    folder_name = tk.StringVar(dialog, str(folder))
    ttk.Entry(frame, textvariable=folder_name, state='readonly', width=28).pack(fill='x')
    summary = f'共 {len(changes)} 项'
    if extension_count:
        summary += f'  ·  {extension_count} 项扩展名会改变，改名不会转换格式。'
    if draft_note:
        summary += '\n' + draft_note
    ttk.Label(frame, text=summary, wraplength=max(1, min(540, max_w - 28))).pack(anchor='w', pady=(4, 8))
    footer = ttk.Frame(frame)
    footer.pack(side='bottom', fill='x', pady=(8, 0))
    preview = ttk.Frame(frame)
    preview.pack(fill='both', expand=True)
    face = tkfont.Font(root=dialog, family='Microsoft YaHei UI', size=10)
    ttk.Style(dialog).configure('Review.Treeview', font=face, rowheight=face.metrics('linespace') + 6)
    tree = ttk.Treeview(preview, style='Review.Treeview', show='headings',
                        height=min(len(changes), 8), selectmode='browse',
                        columns=('original', 'draft', 'status'))
    for column, label, width, stretch in (
        ('original', '原文件名', 220, True),
        ('draft', '新文件名', 220, True),
        ('status', '检查', 88, False),
    ):
        tree.heading(column, text=label)
        tree.column(column, width=width, stretch=stretch)
    tree.tag_configure('extension', foreground=tone('#945717'))
    for index, (original, draft) in enumerate(changes):
        extension = Path(original).suffix != Path(draft).suffix
        tree.insert('', 'end', iid=str(index), values=(original, draft, '扩展名变化' if extension else '待改名'),
                    tags=('extension',) if extension else ())
    vertical = ttk.Scrollbar(preview, command=tree.yview)
    horizontal = ttk.Scrollbar(preview, orient='horizontal', command=tree.xview)
    tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    vertical.pack(side='right', fill='y')
    horizontal.pack(side='bottom', fill='x')
    tree.pack(fill='both', expand=True)
    names = ttk.Frame(frame)
    names.pack(side='bottom', fill='x', pady=(6, 0), before=preview)
    details = tk.Text(names, height=2, width=24, wrap='char', relief='flat',
                      background=tone('#f6f9fc'), foreground=tone('#1c354b'),
                      padx=6, pady=3, state='disabled', takefocus=True, **text_selection_style())
    details_scroll = ttk.Scrollbar(names, command=details.yview)
    details.configure(yscrollcommand=details_scroll.set)
    details_scroll.pack(side='right', fill='y')
    details.pack(side='left', fill='x', expand=True)

    def describe(_=None):
        selected = tree.selection()
        if selected:
            original, draft = changes[int(selected[0])]
            details.configure(state='normal')
            details.delete('1.0', 'end')
            details.insert('1.0', f'原名  {original}\n新名  {draft}')
            details.configure(state='disabled')

    tree.bind('<<TreeviewSelect>>', describe)
    tree.selection_set(tree.get_children()[0])
    describe()
    confirmed = False

    def apply():
        nonlocal confirmed
        confirmed = True
        dialog.destroy()

    ttk.Button(footer, text=action, command=apply, style='Go.TButton').pack(side='right')
    cancel = ttk.Button(footer, text='返回编辑', command=dialog.destroy)
    cancel.pack(side='right', padx=(0, 8))
    dialog.bind('<Escape>', lambda _: dialog.destroy())
    dialog.wait_visibility()
    dialog.grab_set()
    cancel.focus_set()
    parent.wait_window(dialog)
    return confirmed


class Editor:
    def __init__(self,ui):
        self.ui=ui
        self.files=[]
        self.ext=[]
        self.occupied=[]
        self.source_errors={}
        self.issues={}
        self.history=[]
        self.redo=[]
        self.undo_plan=None
        self.recovery=None
        self.preview_base=None
        self.preview_rows=[]
        self.prefilling=False
        self.drag=None
        self.visible=False
        self.locked=False
        root=ui.root
        root.title('FlowDeck  ·  批量重命名')
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.resizable(True,True)
        follow_work_area(root,work_size=window_work_size)
        ui.frame.configure(padding=(14,8))
        ui.frame.winfo_children()[0].configure(text='FLOWDECK    /    文件与办公')
        ui.main.pack_configure(fill='both',expand=True,pady=(4,0))
        ui.status_label.pack_configure(side='bottom',before=ui.main,pady=(6,0))
        ui.page('批量重命名')
        page_title = ui.main.winfo_children()[0]
        top=ui.row()
        ui.button(top,'选择文件…',self.choose)
        ui.button(top,'撤销',lambda:self.travel(False))
        ui.button(top,'重做',lambda:self.travel(True))
        self.toggle=ui.button(top,'显示扩展名',self.toggle_ext)
        more=ttk.Menubutton(top,text='其他操作')
        more.pack(side='left')
        self.more_menu=tk.Menu(more,tearoff=False)
        more.configure(menu=self.more_menu)
        for label,command in [('粘贴一列',self.paste),('联动修改',self.linked),('恢复原名',self.reset)]:
            self.more_menu.add_command(label=label,command=command)
        self.more_menu.add_separator()
        for label,kind in [('按名称排序','name'),('按修改时间排序','date'),('反向排列','reverse')]:
            self.more_menu.add_command(label=label,command=lambda k=kind:self.sort(k))
        self.more_menu.add_separator()
        for label,step in [('放大文件名',1),('缩小文件名',-1),('重置缩放',0)]:
            self.more_menu.add_command(label=label,command=lambda step=step:self.zoom(step))
        self.folder=tk.StringVar(value='请选择同一文件夹中的多个文件')
        pathbar=ui.row()
        path_entry=ttk.Entry(pathbar,textvariable=self.folder,state='readonly',width=16)
        path_entry.pack(side='top',fill='x',pady=(0,5))
        self.recheck_button=ui.button(pathbar,'重新检查 F5',self.recheck)
        self.next_issue=ui.button(pathbar,'下一处异常 F8',self.jump_issue)
        self.skip_button=ttk.Button(pathbar,text='跳过异常原件',command=self.skip_sources)
        root.bind('<F5>',lambda _:self.recheck())
        root.bind('<F8>',lambda _:self.jump_issue())
        root.bind('<Shift-F8>',lambda _:self.jump_issue(-1))
        self.mode=tk.StringVar(value='查找替换')
        bar=ui.row()
        modes=tuple(RULES)
        if os.name=='nt' and os.environ.get('LOCALAPPDATA'):
            button=ttk.Menubutton(pathbar,text='我的规则')
            button.pack(side='left',padx=(6,0))
            self.rules_menu=tk.Menu(button,tearoff=False,postcommand=self.list_rules)
            self.remove_rules=tk.Menu(self.rules_menu,tearoff=False)
            button.configure(menu=self.rules_menu)
        self.rule=ttk.Combobox(bar,textvariable=self.mode,values=modes,state='readonly',width=8)
        self.rule.pack(side='left',padx=(0,6))
        self.rule.bind('<<ComboboxSelected>>',self.rule_fields)
        self.fields=ttk.Frame(bar)
        self.fields.pack(side='left',fill='x',expand=True)
        self.fields.bind('<Configure>',lambda _: self.fit_match_options())
        self.apply_button=ui.button(bar,'应用这一步',self.apply_rule)
        self.apply_button.configure(width=0)
        self.apply_button.pack_configure(side='right',before=self.fields)
        self.hit=None
        self.opts={k:tk.StringVar(value=v) for k,v in
                   dict(value='',replacement='',position='0',count='1',start='1',digits='2',separator='_').items()}
        self.flags={k:tk.BooleanVar() for k in ('case','word','regex')}
        self.rule_fields()
        order=ui.row()
        ui.button(order,'取消预览',self.cancel_preview)
        self.tip=ttk.Label(order,text='Enter 保留预览   ·   Ctrl+F 查找',foreground=tone('#24776b'))
        self.tip.pack(side='left')
        self.nav=ttk.Frame(order)
        ui.button(self.nav,'上一处 ⇧F3',lambda:self.find_one(-1))
        ui.button(self.nav,'下一处 F3',self.find_one)
        self.counter=ttk.Label(self.nav,foreground=tone('#24776b'))
        self.counter.pack(side='left')
        root.bind('<Control-f>',self.open_find)
        root.bind('<F3>',lambda _:self.find_one())
        root.bind('<Shift-F3>',lambda _:self.find_one(-1))
        grid=ui.row()
        grid.pack_configure(fill='both',expand=True)
        grid.columnconfigure(0,weight=2)
        grid.columnconfigure(1,weight=3)
        grid.rowconfigure(1,weight=1)
        head=ttk.Frame(grid)
        self.edit_head=head
        head.grid(row=0,column=0,sticky='ew',pady=(0,1))
        ttk.Style(root).configure('Zoom.TButton',padding=(5,3))
        ttk.Label(head,text='F2 选名  ·  Tab 下一行',foreground=tone('#24776b')).pack(side='left')
        self.scale_label=tk.StringVar(master=root,value='100%')
        ttk.Button(head,text='+',style='Zoom.TButton',width=3,command=lambda:self.zoom(1)).pack(side='right')
        ttk.Button(head,textvariable=self.scale_label,style='Zoom.TButton',width=6,command=lambda:self.zoom(0)).pack(side='right')
        ttk.Button(head,text='−',style='Zoom.TButton',width=3,command=lambda:self.zoom(-1)).pack(side='right')
        self.face=tkfont.Font(root=root,family='Microsoft YaHei UI',size=10)
        self.base_char=max(1,self.face.measure('0'))
        self.base_line=self.face.metrics('linespace')
        self.zoom_steps=0
        pane=ttk.Frame(grid)
        pane.grid(row=1,column=0,sticky='nsew')
        self.gutter=tk.Canvas(pane,width=32,height=1,highlightthickness=0,bg=tone('#f1f5fb'),cursor='hand2')
        self.gutter.pack(side='left',fill='y')
        self.edit=tk.Text(pane,wrap='none',width=32,height=12,padx=5,pady=0,spacing1=1,spacing3=2,borderwidth=0,highlightthickness=0,
                          font=self.face,undo=False,background=tone('#f6f9fc'),foreground=tone('#1c354b'),
                          **text_selection_style())
        self.edit.tag_configure('found',background=tone('#fff0c4'),foreground=tone('#24334c'))
        self.tree=ttk.Treeview(grid,style='Rename.Treeview',show='headings',columns=('i','src','dst','check'),height=12,selectmode='browse')
        for col,title,w in [('i','#',38),('src','原文件名',150),('dst','预览 · 含扩展名',165),('check','检查',96)]:
            self.tree.heading(col,text=title)
            self.tree.column(col,width=w,stretch=col in ('src','dst'))
        self.tree.grid(row=0,column=1,rowspan=2,sticky='nsew')
        for col in ('src','dst'):
            self.tree.heading(col,command=lambda c=col:self.fit_column(c))
        self.tree.bind('<Configure>',self.align_header)
        self.tree.tag_configure('bad',foreground=tone('#b83838'))
        self.tree.tag_configure('ok',foreground=tone('#24776b'))
        self.tree.tag_configure('extension',foreground=tone('#945717'))
        self.tree.bind('<ButtonPress-1>',self.begin_drag)
        self.tree.bind('<ButtonRelease-1>',self.end_drag)
        self.tree.bind('<Double-Button-1>',self.edit_row)
        for col,widget in enumerate([self.edit,self.tree]):
            x=ttk.Scrollbar(grid,orient='horizontal',command=widget.xview)
            x.grid(row=2,column=col,sticky='ew')
            widget.configure(xscrollcommand=x.set)
        y=ttk.Scrollbar(grid,command=self.tree.yview)
        y.grid(row=1,column=2,sticky='ns')
        self.tree.configure(yscrollcommand=y.set)
        preview_scroll = next(widget for widget in grid.grid_slaves(row=2, column=1)
                              if isinstance(widget, ttk.Scrollbar))
        preview_widgets = (self.tree, preview_scroll, y)

        def toggle_preview():
            showing = bool(self.tree.winfo_manager())
            for widget in preview_widgets:
                if showing:
                    widget.grid_remove()
                else:
                    widget.grid()
            grid.columnconfigure(1, weight=0 if showing else 3)
            self.preview_button.configure(text='显示对照' if showing else '隐藏对照')
            if showing:
                self.edit_head.grid_configure(pady=(0, 1))
            else:
                self.align_preview()
            self.edit.focus_set()

        self.preview_button = ui.button(pathbar, '隐藏对照', toggle_preview)
        left=ttk.Scrollbar(pane,command=self.edit.yview)
        left.pack(side='right',fill='y')
        self.edit.pack(side='left',fill='both',expand=True)
        def scroll(first,last):
            left.set(first,last)
            self.draw_numbers()
            self.align_preview()
        self.edit.configure(yscrollcommand=scroll)
        self.gutter.bind('<Button-1>',self.pick_number)
        self.gutter.bind('<MouseWheel>',lambda e:self.edit.event_generate('<MouseWheel>',delta=e.delta))
        for widget in (self.edit,self.gutter,self.tree):
            widget.bind('<Control-MouseWheel>',self.wheel_zoom)
        for key,step in [('plus',1),('equal',1),('KP_Add',1),('minus',-1),('KP_Subtract',-1),('0',0)]:
            root.bind('<Control-'+key+'>',lambda _,step=step:self.zoom(step))
        self.edit.bind('<Configure>',self.draw_numbers)
        self.edit.bind('<ButtonRelease-1>',self.follow_edit)
        self.edit.bind('<KeyRelease>',self.follow_edit)
        self.zoom(0)
        self.edit.bind('<<Modified>>',self.modified)
        self.edit.bind('<Control-z>',lambda _:self.travel(False))
        self.edit.bind('<Control-y>',lambda _:self.travel(True))
        self.edit.bind('<Control-l>',self.linked)
        self.edit.bind('<F2>',lambda _:self.select_name(0))
        self.edit.bind('<Tab>',lambda event:None if event.state & 4 else self.select_name(1))
        self.edit.bind('<Shift-Tab>',lambda event:None if event.state & 4 else self.select_name(-1))
        self.edit.bind('<<Paste>>',self.smart_paste)
        row=ui.row()
        self.commit_button=ui.button(row,'确认改名…',lambda:self.confirm(False),True)
        self.undo_button=ui.button(row,'撤销上一批…',lambda:self.confirm(True))
        self.number_button=ui.button(row,'重名加序号',self.resolve_names)
        if os.name=='nt' and os.environ.get('LOCALAPPDATA'):
            menu_button=ttk.Menubutton(row,text='跨次撤销')
            menu_button.pack(side='left',padx=(0,8))
            menu=tk.Menu(menu_button,tearoff=False)
            for label,action in [('保存上一批到本机…','save'),('撤销本机保存的批次…','undo'),('清除本机记录…','clear')]:
                menu.add_command(label=label,command=lambda a=action:self.saved_action(a))
            menu_button.configure(menu=menu)
        self.recover_button=ttk.Button(row,text='重试恢复…',command=self.recover)
        self.resume_button=ttk.Button(row,text='检查中断的改名…',command=self.resume)
        if _records():self.resume_button.pack(side='left',padx=(0,8))
        self.hint=tk.StringVar()
        status=ui.row()
        row.pack_configure(side='bottom',before=top,pady=(6,0))
        status.pack_configure(side='bottom',before=top,pady=(4,0))
        ttk.Label(status,textvariable=self.hint,foreground=tone('#24776b')).pack(side='left')
        self.issue_label=ttk.Label(status,text='查看异常',foreground=tone('#b83838'),cursor='hand2',takefocus=True)
        self.issue_label.bind('<Button-1>',lambda _:self.jump_issue())
        self.issue_label.bind('<Return>',lambda _:self.jump_issue())
        for section in (top,pathbar,bar,order,grid):
            section.pack_configure(pady=(4,0))
        for section in (top,pathbar,order,self.nav,row):
            for widget in section.winfo_children():
                if isinstance(widget,(ttk.Button,ttk.Menubutton)):
                    widget.configure(width=0)

        compact = False

        def fit_status(*_):
            if compact and not ui.msg.get():
                if ui.status_label.winfo_manager():
                    ui.status_label.pack_forget()
            elif not ui.status_label.winfo_manager():
                ui.status_label.pack(side='bottom',before=ui.main,fill='x',pady=(6,0))

        def fit_editor(event):
            nonlocal compact
            if event.widget is not root:
                return
            small = event.height < round(root.winfo_fpixels("285p"))
            if compact != small:
                compact = small
                path_entry.pack_forget()
                if compact:
                    page_title.pack_forget()
                    path_entry.pack(side='left',fill='x',expand=True)
                else:
                    page_title.pack(anchor='w',pady=4,before=top)
                    path_entry.pack(side='top',fill='x',pady=(0,5),before=self.recheck_button)
                fit_status()
            short = event.height < round(root.winfo_fpixels("153p"))
            if short and self.edit_head.winfo_manager():
                self.edit_head.grid_remove()
            elif not short and not self.edit_head.winfo_manager():
                self.edit_head.grid()

        root.bind('<Configure>',fit_editor,add='+')
        trace = ui.msg.trace_add('write',fit_status)
        page_title.bind('<Destroy>',lambda _:ui.msg.trace_remove('write',trace))
        self.last=self.snapshot()
        self.refresh()
        toggle_preview()
        for v in (*self.opts.values(),*self.flags.values()):
            v.trace_add('write',self.preview)

    def fit_column(self,col):
        # Fit long names inside the horizontal scroll area, not by growing
        # the top-level window beyond the monitor.
        if self.tree.winfo_ismapped():
            root=self.ui.root
            root.geometry(f'{root.winfo_width()}x{root.winfo_height()}')
        minimum=max(140,self.face.measure('文')*9+10)
        if self.tree.column(col,'minwidth')>minimum:
            self.tree.column(col,minwidth=minimum,width=minimum)
            return
        names=(self.tree.set(i,col) for i in self.tree.get_children())
        width=max(minimum,max((self.face.measure(name) for name in names),default=0)+20)
        self.tree.column(col,minwidth=width,width=width)

    def align_header(self,event=None):
        if not self.files or not self.tree.winfo_ismapped() or not self.edit_head.winfo_manager():return
        index=round(self.tree.yview()[0]*len(self.files))
        if not self.tree.exists(str(index)):return
        box=self.tree.bbox(str(index))
        if box:
            pad=max(0,box[1]-self.edit_head.winfo_reqheight())
            self.edit_head.grid_configure(pady=(0,pad))

    def wheel_zoom(self,event):
        self.zoom_steps+=event.delta
        while abs(self.zoom_steps)>=120:
            step=1 if self.zoom_steps>0 else -1
            self.zoom_steps-=120*step
            self.zoom(step)
        return 'break'

    def zoom(self,step):
        size=max(8,min(20,self.face['size']+step)) if step else 10
        if not step:self.zoom_steps=0
        top=self.edit.index('@0,0')
        self.face.configure(size=size)
        self.scale_label.set(f'{size*10}%')
        line=self.face.metrics('linespace')
        rows=max(5,round(12*self.base_line/line))
        self.edit.configure(width=max(12,round(32*self.base_char/max(1,self.face.measure('0')))),height=rows)
        self.tree.configure(height=rows)
        ttk.Style(self.ui.root).configure('Rename.Treeview',font=self.face,rowheight=line+3)
        self.tree.column('i',width=max(38,self.face.measure(str(max(999,len(self.files))))+12))
        self.tree.column('check',width=max(96,self.face.measure('行数不符')+14))
        for col in ('src','dst'):
            self.tree.column(col,minwidth=max(140,self.face.measure('文')*9+10))
        self.edit.yview(top)
        self.draw_numbers()
        return 'break'

    def draw_numbers(self,event=None):
        self.gutter.delete('all')
        count=int(self.edit.index('end-1c').split('.')[0])
        x=self.face.measure('0'*max(2,len(str(count))))+7
        if int(self.gutter['width'])!=x+6:self.gutter.configure(width=x+6)
        current=int(self.edit.index('insert').split('.')[0])
        first=int(self.edit.index('@0,0').split('.')[0])
        for number in range(first,count+1):
            info=self.edit.dlineinfo(f'{number}.0')
            if not info:break
            self.gutter.create_text(x,info[1]+1,anchor='ne',text=str(number),font=self.face,
                fill=tone('#24776b' if number==current else '#426087'))

    def align_preview(self):
        count=len(self.files)
        if count and int(self.edit.index('end-1c').split('.')[0])==count:
            first=int(self.edit.index('@0,0').split('.')[0])
            self.tree.yview_moveto((first-1)/count)

    def pick_number(self,event):
        line=int(self.edit.index(f'@0,{event.y}').split('.')[0])
        info=self.edit.dlineinfo(f'{line}.0')
        if info and info[1]<=event.y<info[1]+info[3] and self.ready():
            self.focus_line(line-1)
            self.draw_numbers()

    def follow_edit(self,event=None):
        self.draw_numbers()
        # Releasing Ctrl after wheel zoom must not jump to a distant caret.
        if event is not None and not self.edit.dlineinfo('insert'):return
        row=str(int(self.edit.index('insert').split('.')[0])-1)
        if self.tree.exists(row) and int(self.edit.index('end-1c').split('.')[0])==len(self.files):
            self.tree.selection_set(row)
            self.tree.see(row)

    def list_rules(self):
        menu=self.rules_menu
        menu.delete(0,'end')
        remove=self.remove_rules
        remove.delete(0,'end')
        mode=self.mode.get()
        menu.add_command(label=f'记住当前「{mode}」…',command=lambda:self.rule_action('save',mode))
        menu.add_separator()
        saved=[name for name in RULES if rule_path(name).is_file()]
        if not saved:
            menu.add_command(label='本机暂无已记住的规则',state='disabled')
            return
        for name in saved:
            menu.add_command(label='载入 · '+name,command=lambda m=name:self.rule_action('load',m))
            remove.add_command(label=name,command=lambda m=name:self.rule_action('clear',m))
        menu.add_separator()
        menu.add_cascade(label='删除规则',menu=remove)

    def rule_action(self,action,mode):
        import siyuan
        if self.locked:return
        path=rule_path(mode)
        try:
            if action=='clear':
                if messagebox.askokcancel('删除规则',f'删除本机的「{mode}」配置？当前草稿保留。',
                                          parent=self.ui.root,default='cancel'):
                    path.unlink(missing_ok=True)
                    self.ui.msg.set('已删除本机规则。')
            elif action=='save':
                if mode!=self.mode.get():return
                fields={**self.opts,**self.flags}
                values=checked_rule(mode,{k:fields[k].get() for k in RULES[mode][1]})
                detail='将替换这类规则的旧记录。' if path.exists() else ''
                if messagebox.askokcancel('记住规则',f'记住「{mode}」的参数和输入文字？{detail}\n'
                        '仅加密保存在本机当前账户，不保存文件列表。下次需手动载入。',
                        parent=self.ui.root,default='cancel'):
                    write_rule(mode,values)
                    self.ui.msg.set(f'已记住「{mode}」。下次可从「我的规则」载入。')
            elif action=='load':
                if self.preview_base is not None:
                    raise Error('请先应用或取消当前预览，再载入规则。')
                values=read_rule(mode)
                self.prefilling=True
                try:
                    self.mode.set(mode)
                    fields={**self.opts,**self.flags}
                    for key,value in values.items():fields[key].set(value)
                    self.rule_fields()
                finally:self.prefilling=False
                step='下一处 F3' if mode=='逐个替换' else '应用这一步'
                self.ui.msg.set(f'已载入「{mode}」，草稿未变。核对参数后点「{step}」。')
        except Error as exc:
            self.ui.msg.set(str(exc))
        except (OSError,ValueError,IndexError,OverflowError,re.error,siyuan.Error):
            self.ui.msg.set('操作失败，请检查规则参数、本机记录和当前账户。')

    def rule_fields(self,event=None):
        single=self.mode.get()=='逐个替换'
        if single and getattr(self,'last_mode','')=='查找替换':
            self.cancel_preview()
        else:
            self.keep_preview()
        self.last_mode=self.mode.get()
        self.apply_button.configure(text='替换此处' if single else '应用这一步')
        if hasattr(self,'nav'):
            self.clear_hit()
            self.tip.pack_forget()
            self.nav.pack_forget()
            (self.nav if single else self.tip).pack(side='left')
        for widget in self.fields.winfo_children():
            widget.destroy()
        self.match_flags = ()
        self.match_menu = None
        mode=self.mode.get()
        def field(label,key,size):
            ttk.Label(self.fields,text=label).pack(side='left')
            box=ttk.Entry(self.fields,textvariable=self.opts[key],width=size)
            box.pack(side='left',padx=(3,5),ipady=3)
            box.bind('<Return>',lambda _:self.find_one() if single and key=='value' else self.apply_rule())
            if key=='value':
                self.query=box
            box.bind('<Escape>',lambda _:self.cancel_preview())
            if key=='replacement':
                self.replacement=box
        if mode in ('查找替换','逐个替换'):
            field('查找','value',6)
            field('替换','replacement',6)
            self.match_fields = tuple(self.fields.winfo_children())
            self.match_menu = ttk.Menubutton(self.fields,text='匹配选项',width=0)
            menu = tk.Menu(self.match_menu,tearoff=False)
            self.match_menu.configure(menu=menu)
            flags = []
            for label,key in [('区分大小写','case'),('全字','word'),('正则','regex')]:
                flags.append(ttk.Checkbutton(self.fields,text=label,variable=self.flags[key]))
                menu.add_checkbutton(label=label,variable=self.flags[key])
            self.match_flags = tuple(flags)
            self.fit_match_options()
        else:
            if mode!='全文替换':
                field('位置','position',4)
            if mode=='自动编号':
                field('起始','start',4)
                field('位数','digits',3)
                field('分隔','separator',4)
            elif mode=='删除字符':
                field('长度','count',4)
            else:
                field('文字','value',16)
            if mode!='全文替换':
                ttk.Label(self.fields,text='0 或 1 开头，-1 末尾').pack(side='left')

    def fit_match_options(self):
        if self.match_menu is None:
            return
        full_width = sum(w.winfo_reqwidth() for w in (*self.match_fields,*self.match_flags)) + 20
        available = self.fields.winfo_width()
        if available <= 1:
            available = self.fields.master.winfo_width() - self.rule.winfo_reqwidth() - self.apply_button.winfo_reqwidth() - 18
        if available < full_width:
            for widget in self.match_flags:
                if widget.winfo_manager():
                    widget.pack_forget()
            if not self.match_menu.winfo_manager():
                self.match_menu.pack(side='left')
        else:
            if self.match_menu.winfo_manager():
                self.match_menu.pack_forget()
            for widget in self.match_flags:
                if not widget.winfo_manager():
                    widget.pack(side='left')

    def clear_hit(self):
        self.hit=None
        self.edit.tag_remove('found','1.0','end')
        self.counter.configure(text='')

    def open_find(self,event=None):
        if self.locked:return 'break'
        selection=self.edit.tag_ranges('sel')
        text=self.edit.get(*selection) if selection else ''
        self.mode.set('逐个替换')
        self.rule_fields()
        if text and '\n' not in text:
            self.flags['regex'].set(False)
            self.opts['value'].set(text)
        self.query.focus_set()
        self.query.selection_range(0,'end')
        self.ui.msg.set('回车查找，F3 下一处，Shift+F3 上一处。只修改草稿。')
        return 'break'

    def find_one(self,direction=1,replace=False,anchor=None):
        if self.locked:return 'break'
        if self.mode.get()!='逐个替换':return self.open_find()
        if not self.ready():return 'break'
        lines=self.lines()
        try:
            rx=search_pattern(self.opts['value'].get(),**{k:v.get() for k,v in self.flags.items()})
            # Keep only the selected occurrence and its neighbours, even for
            # a one-character query across a long list of files.
            first=last=current=target=None
            count=0
            for row,line in enumerate(lines):
                for match in rx.finditer(line):
                    if match.start()==match.end():continue
                    count+=1
                    hit=(count,row,match)
                    if first is None:first=hit
                    if anchor is not None:
                        if target is None and (row,match.start())>=anchor:target=hit
                    elif self.hit==(row,match.span(),line):
                        current=hit
                        if direction<0:target=last
                    elif current and direction>0 and target is None:
                        target=hit
                    last=hit
            if not first:
                self.clear_hit()
                self.counter.configure(text='无匹配')
                self.ui.msg.set('未找到匹配的文字。逐个替换会跳过零长度匹配。')
                return 'break'
            if replace and current is not None:
                _,i,m=current
                value=self.opts['replacement'].get()
                if self.flags['regex'].get():value=m.expand(value)
                if '\n' in value or '\r' in value:
                    raise Error('文件名不能包含换行')
                if value!=m[0]:
                    lines[i]=lines[i][:m.start()]+value+lines[i][m.end():]
                    self.replace(lines)
                return self.find_one(anchor=(i,m.start()+len(value)))
            j,i,m=target or (first if direction>0 else last)
            self.clear_hit()
            self.hit=(i,m.span(),lines[i])
            def index(offset):
                units=self.edit.tk.call('string','length',lines[i][:offset])
                return f'{i+1}.{units}'
            self.edit.tag_add('found',index(m.start()),index(m.end()))
            self.edit.see(index(m.start()))
            self.tree.selection_set(str(i))
            self.tree.see(str(i))
            self.counter.configure(text=f'{j} / {count}')
            self.ui.msg.set('已定位到第 %d 行。点击「替换此处」只改高亮文字。'%(i+1))
        except (Error,re.error,IndexError,ValueError,OverflowError) as exc:
            self.clear_hit()
            self.ui.msg.set('查找或替换无效。'+str(exc))
        return 'break'

    def linked(self,event=None):
        try:
            selected=self.edit.get('sel.first','sel.last')
        except tk.TclError:
            selected=''
        if not selected or '\n' in selected:
            self.ui.msg.set('请在左侧选中一行里的文字，再按 Ctrl+L 联动修改同名片段。')
            return 'break'
        self.prefilling=True
        self.mode.set('查找替换')
        self.opts['value'].set(selected)
        self.opts['replacement'].set(selected)
        for k,v in self.flags.items():
            v.set(k=='case')
        self.prefilling=False
        self.rule_fields()
        self.replacement.focus_set()
        self.replacement.selection_range(0,'end')
        matches=sum(selected in line for line in self.lines())
        self.ui.msg.set(f'已匹配 {matches} 行。输入替换文字并按回车，可预览所有同名片段的修改。')
        return 'break'

    def lines(self):
        return self.edit.get('1.0','end-1c').split('\n')

    def snapshot(self):
        return (list(self.files),list(self.ext),self.visible,self.lines())

    def edit_location(self,files,lines):
        # Keep positions only when rows still refer to the same files.
        if not files or self.files!=files or len(files)!=len(lines):
            return None
        if int(self.edit.index('end-1c').split('.')[0])!=len(files):
            return None
        def mapped(index):
            row=int(self.edit.index(index).split('.')[0])
            if row>len(lines):return 'end-1c'
            old=self.edit.get(f'{row}.0',f'{row}.end')
            new=lines[row-1]
            pos=len(self.edit.get(f'{row}.0',index))
            # Anchor to the unchanged suffix for a prefix insertion or
            # removal. An extension at the end stays outside a stem selection.
            if not (new.startswith(old) or old.startswith(new)):
                tail=0
                for a,b in zip(reversed(old),reversed(new)):
                    if a!=b:break
                    tail+=1
                if tail and pos>=len(old)-tail:
                    pos+=len(new)-len(old)
            return f'{row}.0+{min(pos,len(new))}c'
        selection=self.edit.tag_ranges('sel')
        return (self.edit.yview()[0],self.edit.xview()[0],mapped('insert'),
                tuple(mapped(i) for i in selection),self.edit.get(*selection) if selection else '')

    def restore(self,state):
        location=self.edit_location(state[0],state[3])
        self.clear_hit()
        self.files,self.ext,self.visible,lines=state
        self.edit.delete('1.0','end')
        self.edit.insert('1.0','\n'.join(lines))
        if location:
            y,x,caret,selection,original=location
            self.edit.mark_set('insert',caret)
            # Never leave a changed name selected for the next paste.
            if selection and self.edit.get(*selection)==original:
                self.edit.tag_add('sel',*selection)
            self.edit.yview_moveto(y)
            self.edit.xview_moveto(x)
        self.edit.edit_modified(False)
        self.toggle.configure(text='隐藏扩展名' if self.visible else '显示扩展名')
        self.last=self.snapshot()
        self.refresh()

    def remember(self):
        self.keep_preview()
        self.history.append(self.last)
        self.history=self.history[-50:]
        self.redo.clear()

    def replace(self,lines,files=None,ext=None,visible=None):
        self.remember()
        self.restore((files if files is not None else self.files,ext if ext is not None else self.ext,
                      self.visible if visible is None else visible,lines))

    def modified(self,event=None):
        if self.edit.edit_modified():
            self.edit.edit_modified(False)
            new=self.snapshot()
            if new!=self.last:
                self.clear_hit()
                self.remember()
                self.last=new
                self.refresh()

    def travel(self,forward):
        if self.preview_base is not None:
            return self.cancel_preview()
        source,target=(self.redo,self.history) if forward else (self.history,self.redo)
        if source and not self.locked:
            target.append(self.last)
            previous_count=len(self.files)
            self.restore(source.pop())
            if len(self.files)!=previous_count:self.recheck()
        return 'break'

    def load(self,paths):
        files=[File.read(p) for p in paths]
        if not files:
            return
        names=[f.path.name for f in files]
        occupied=occupied_names(files[0].path.parent)
        validate(files,names,occupied)
        self.occupied=occupied
        self.source_errors={}
        self.preview_base=None
        self.folder.set(str(files[0].path.parent))
        self.history.clear()
        self.redo.clear()
        self.restore((files,[f.path.suffix for f in files],False,[f.path.stem for f in files]))

    def has_draft(self):
        return bool(self.files) and self.full()!=[f.path.name for f in self.files]

    def discard_draft(self,action):
        return not self.has_draft() or messagebox.askokcancel(action,
            f'{action}会丢弃当前未提交的改名草稿。文件仍保留磁盘上的名称。继续吗？',
            default='cancel',parent=self.ui.root)

    def choose(self):
        if self.locked or self.recovery:return
        paths=filedialog.askopenfilenames(parent=self.ui.root,title='选择要重命名的文件')
        if not paths or not self.discard_draft('切换文件'):return
        try:
            self.load(paths)
        except (OSError,Error) as exc:
            self.ui.msg.set(str(exc))

    def reset(self):
        if self.files:
            self.replace([f.path.name if self.visible else f.path.stem for f in self.files],
                         ext=[f.path.suffix for f in self.files])

    def full(self,lines=None):
        if lines is None:
            lines=self.lines()
        return lines if self.visible else [line+(self.ext[i] if i<len(self.ext) else '')
                                           for i,line in enumerate(lines)]

    def ready(self):
        if self.files and len(self.files)==len(self.lines()):
            return True
        self.ui.msg.set('请先选择文件，并保持每个文件对应一行')
        return False

    def toggle_ext(self):
        if not self.ready():
            return
        if self.visible:
            names=self.lines()
            if any(invalid(name) for name in names):
                self.ui.msg.set('请修正文件名后再隐藏扩展名')
                return
            self.replace([Path(n).stem for n in names],ext=[Path(n).suffix for n in names],visible=False)
        else:
            self.replace(self.full(),visible=True)

    def skip_sources(self):
        if self.locked or self.recovery or not self.ready():return
        self.modified()
        shown=dict(self.source_errors)
        self.recheck()
        if self.source_errors!=shown:
            self.ui.msg.set('原件状态已更新，请核对列表。本次没有跳过文件。')
            return
        keep=[i for i,f in enumerate(self.files) if f.path not in shown]
        if not keep or len(keep)==len(self.files):return
        lines=self.lines()
        self.replace([lines[i] for i in keep],[self.files[i] for i in keep],
                     [self.ext[i] for i in keep])
        self.recheck()
        self.ui.msg.set(f'已跳过 {len(shown)} 个异常原件，未更改文件。可撤销编辑。'+
                        ('其余名称仍有冲突，请按 F8 核对。' if self.issues else ''))

    def recheck(self):
        if self.locked or self.recovery or not self.files:return
        try:
            self.occupied=occupied_names(self.files[0].path.parent)
        except OSError:
            self.source_errors={f.path:'目录不可访问' for f in self.files}
        else:
            self.source_errors={}
            for f in self.files:
                try:
                    if stamp(f.path)!=f.version:self.source_errors[f.path]='原件已变化'
                except (OSError,Error):
                    self.source_errors[f.path]='原件不可用'
        self.refresh()
        if not self.ready():return
        if self.issues:self.jump_issue(first=True)
        else:self.ui.msg.set('已重新检查文件夹，未发现异常。草稿未改动。')

    def jump_issue(self,direction=1,*,first=False):
        if self.locked or self.recovery or not self.ready() or not self.issues:return
        rows=list(self.issues)
        selected=self.tree.selection()
        current=int(selected[0]) if selected else -1
        if first:index=0
        elif direction>0:index=next((j for j,i in enumerate(rows) if i>current),0)
        else:index=next((j for j in reversed(range(len(rows))) if rows[j]<current),len(rows)-1)
        i=rows[index]
        self.focus_line(i)
        error=self.issues[i]
        advice='Shift+F8 返回上一处。'
        if self.files[i].path in self.source_errors:
            advice='可跳过异常原件，保留其余草稿。' if len(self.source_errors)<len(self.files) else '请重新选择文件。'
        self.ui.msg.set(f'异常 {index+1}/{len(rows)} · 第 {i+1} 行{error}。'+advice)

    def refresh(self):
        self.ui.msg.set('')
        self.hint.set('')
        self.issues={}
        self.issue_label.pack_forget()
        self.next_issue.state(['disabled'])
        self.skip_button.pack_forget()
        self.recheck_button.state(['!disabled' if self.files and not self.recovery else 'disabled'])
        self.commit_button.state(['disabled'])
        self.number_button.state(['disabled'])
        self.undo_button.state(['!disabled' if self.undo_plan else 'disabled'])
        previous=self.preview_rows
        if len(previous)>len(self.files):
            self.tree.delete(*(str(i) for i in range(len(self.files),len(previous))))
        if not self.files:
            self.preview_rows=[]
            return
        lines=self.lines()
        names=self.full(lines)
        aligned=len(names)==len(self.files)
        try:
            errors=validate(self.files,names,self.occupied)
            for i,line in enumerate(lines):
                if not line.strip():
                    errors[i]='名称为空'
        except Error as exc:
            self.ui.msg.set(str(exc))
            errors=['行数不符']*len(self.files)
        changes=0
        rows=[]
        for i,(f,err) in enumerate(zip(self.files,errors)):
            err=self.source_errors.get(f.path,err)
            if err:self.issues[i]=err
            name=names[i] if aligned else ''
            changed=aligned and name!=f.path.name
            extension=changed and Path(name).suffix!=f.path.suffix
            changes+=int(changed)
            status='扩展名变化' if extension else '待改名' if changed else '未变化'
            style='bad' if err else 'extension' if extension else 'ok' if changed else 'same'
            row=(f.path.name,name,err or status,style)
            rows.append(row)
            if i<len(previous) and previous[i]==row:
                continue
            values=(i+1,*row[:3])
            if i<len(previous):
                self.tree.item(str(i),values=values,tags=(style,))
            else:
                self.tree.insert('','end',iid=str(i),values=values,tags=(style,))
        self.preview_rows=rows
        self.align_header()
        conflicts=len(self.issues)
        self.hint.set(f'共 {len(self.files)} 项   ·   更改 {changes} 项   ·   异常 {conflicts} 项'
                      if aligned else f'共 {len(self.files)} 项   ·   草稿 {len(names)} 行')
        if not self.recovery and self.files:
            if not self.source_errors:self.number_button.state(['!disabled'])
            elif len(self.source_errors)<len(self.files) and len(names)==len(self.files):
                self.skip_button.pack(side='left',before=self.next_issue,padx=(0,6))
            if conflicts and len(names)==len(self.files):
                self.next_issue.state(['!disabled'])
                self.issue_label.pack(side='left',padx=(8,0))
        if self.recovery:
            self.undo_button.state(['disabled'])
            self.ui.msg.set('上次改名未完全恢复，请先点击「重试恢复」。')
        elif not conflicts and changes:
            self.commit_button.state(['!disabled'])

    def select_name(self,step):
        if self.locked or self.recovery or not self.ready():return 'break'
        current=int(self.edit.index('insert').split('.')[0])-1
        self.focus_line((current+step)%len(self.files),stem_only=True)
        return 'break'

    def focus_line(self,i,*,stem_only=False):
        line=i+1
        self.tree.selection_set(str(i))
        self.tree.see(str(i))
        self.edit.focus_set()
        self.edit.tag_remove('sel','1.0','end')
        end=f'{line}.end'
        if stem_only and self.visible:
            name=self.edit.get(f'{line}.0',end)
            suffix=Path(name).suffix
            if suffix:
                end=f'{line}.end-{len(suffix)}c'
        self.edit.tag_add('sel',f'{line}.0',end)
        self.edit.mark_set('insert',end)
        self.edit.see('insert')
        self.draw_numbers()
        self.align_preview()

    def edit_row(self,event):
        self.drag=None
        row=self.tree.identify_row(event.y)
        if row and self.ready():
            self.focus_line(int(row))
        return 'break'

    def resolve_names(self):
        if self.locked or self.recovery or not self.ready():
            return
        try:
            self.modified()
            self.occupied=occupied_names(self.files[0].path.parent)
            self.refresh()
            names=self.full()
            for i,(line,name) in enumerate(zip(self.lines(),names)):
                error=invalid(name) if line.strip() else '名称为空'
                if error:
                    self.focus_line(i)
                    raise Error(f'第 {i+1} 行{error}，请先修正')
            fixed=number_conflicts(self.files,names,self.occupied,None if self.visible else self.ext)
            changed=[i for i,(a,b) in enumerate(zip(names,fixed)) if a!=b]
            if not changed:
                self.ui.msg.set('已重新检查文件夹，未发现重名。')
                return
            self.replace(fixed if self.visible else [n.removesuffix(e) for n,e in zip(fixed,self.ext)])
            self.focus_line(changed[0])
            self.ui.msg.set(f'已为 {len(changed)} 项重名添加序号，仅更新草稿。Ctrl+Z 可撤销。')
        except (Error,OSError) as exc:
            self.ui.msg.set(str(exc))

    def paste(self,text=None,rows=None):
        if self.locked or self.recovery:return 'break'
        try:
            lines=column(self.edit.clipboard_get() if text is None else text)
            start,stop=rows if rows else (0,len(self.files))
            if len(lines)!=stop-start:
                scope='选中' if rows else '全部'
                raise Error(f'剪贴板 {len(lines)} 行，与{scope}的 {stop-start} 个文件不符，尚未粘贴')
            self.modified()
            if rows:
                if not self.ready():return 'break'
                draft=self.lines()
                draft[start:stop]=lines
                self.replace(draft)
                self.edit.mark_set('insert',f'{start+1}.0')
                self.edit.see('insert')
                self.edit.tag_remove('sel','1.0','end')
                self.edit.tag_add('sel',f'{start+1}.0',f'{stop}.end')
                self.ui.msg.set(f'已替换第 {start+1} 至 {stop} 行草稿。Ctrl+Z 可撤销。')
            else:
                self.replace(lines)
        except (tk.TclError,Error) as exc:
            self.ui.msg.set(str(exc))
        return 'break'

    def smart_paste(self,event):
        try:
            text=self.edit.clipboard_get()
            bounds=self.edit.tag_ranges('sel')
            if bounds:
                first,last=(self.edit.index(pos) for pos in bounds)
                start=int(first.split('.')[0])-1
                line,col=map(int,last.split('.'))
                # A selection through a line break ends at the next row's
                # column zero. Do not consume the following filename.
                if line>start+1 or re.search('[\r\n\t]',text):
                    return self.paste(text,(start,line-int(col==0)))
            if re.search('[\r\n\t]',text):
                return self.paste(text)
        except tk.TclError:
            return 'break'

    def keep_preview(self):
        if self.preview_base is not None:
            self.history.append(self.preview_base)
            self.history=self.history[-50:]
            self.redo.clear()
            self.preview_base=None

    def cancel_preview(self):
        if self.preview_base is not None:
            base,self.preview_base=self.preview_base,None
            self.restore(base)
        return 'break'

    def preview(self,variable=None,*_):
        if self.mode.get()=='逐个替换':
            if variable!=str(self.opts['replacement']):
                self.clear_hit()
            return
        if self.prefilling or not self.files or self.locked:
            return
        if self.mode.get()=='查找替换' and self.flags['regex'].get():
            self.cancel_preview()
            return
        self.apply_rule(live=True)

    def apply_rule(self,live=False):
        if self.mode.get()=='逐个替换':
            return self.find_one(replace=True)
        if not self.ready():
            return
        if not live and self.preview_base is not None:
            self.keep_preview()
            self.ui.msg.set('已保留到草稿，可继续编辑。')
            return
        try:
            mode=self.mode.get()
            vals={k:v.get() for k,v in self.opts.items()}
            sep=vals.pop('separator')
            if mode=='自动编号':
                vals['value']=sep
            for k in ('start','digits','count','position'):
                vals[k]=int(vals[k]) if (mode=='自动编号' and k in ('start','digits')
                     or mode=='删除字符' and k=='count' or k=='position' and mode in
                     ('增加字符','删除字符','自动编号')) else 1
            base=self.preview_base or self.snapshot()
            lines=transform(base[3],mode,**vals,**{k:v.get() for k,v in self.flags.items()})
            if live:
                self.preview_base=base if lines!=base[3] else None
                self.restore((*base[:3],lines))
            else:
                self.replace(lines)
        except (Error,ValueError,IndexError,re.error) as exc:
            self.cancel_preview()
            self.ui.msg.set('规则无效，请检查输入。'+str(exc))

    def reorder(self,indices):
        if self.ready():
            old=self.lines()
            self.replace([old[i] for i in indices],[self.files[i] for i in indices],
                         [self.ext[i] for i in indices])

    def sort(self,kind):
        order=list(range(len(self.files)))
        if kind=='reverse':
            order.reverse()
        else:
            order.sort(key=lambda i:self.files[i].version[-1] if kind=='date'
                       else [int(x) if x.isdecimal() else x for x in
                             re.split(r'(\d+)',key(self.files[i].path.name))])
        self.reorder(order)

    def begin_drag(self,e):
        self.drag=self.tree.identify_row(e.y)

    def end_drag(self,e):
        row=self.tree.identify_row(e.y)
        if self.drag and row and row!=self.drag:
            order=list(range(len(self.files)))
            order.insert(int(row),order.pop(int(self.drag)))
            self.reorder(order)
        elif row:
            self.edit.see(str(int(row)+1)+'.0')
        self.drag=None

    def resume(self):
        if self.locked or self.recovery:return
        for path in _records():
            record=None
            try:
                record=Record(path,'r+b')
                changes,stages=record.read()
                parent=changes[0][0].path.parent
                if not messagebox.askyesno('检查中断的改名',
                        f'{parent}\n共 {len(changes)} 项。检查此目录的文件状态？检查不会改名。',
                        parent=self.ui.root,default='no'):
                    continue
                recovery=record.reconstruct(changes,stages)
                if not recovery.pending:
                    record.finish()
                    self.ui.msg.set('文件均已是原名，已清理这批恢复清单。')
                    continue
                if all(p.name==dst.name for p,(_,dst) in zip(recovery.locations,changes)):
                    answer=messagebox.askyesnocancel('文件均已改名',
                        f'{parent}\n所有目标名称均已生效。选择「是」保留新名并清除清单，'
                        '「否」查看恢复原名的预览，「取消」稍后处理。',default='cancel',parent=self.ui.root)
                    if answer is None:continue
                    if answer:
                        record.finish()
                        continue
                if not messagebox.askokcancel('确认恢复原名',str(recovery),default='cancel',parent=self.ui.root):
                    continue
                if recovery.retry():
                    self.ui.msg.set('已恢复中断前的文件名。请重新选择文件后再编辑。')
                else:
                    self.recovery=recovery
                    record=None
                    self.recover_button.pack(side='left',before=self.commit_button,padx=(0,8))
                    self.refresh()
                    messagebox.showerror('仍有未恢复的文件',str(recovery),parent=self.ui.root)
                    return
            except (Error,OSError) as exc:
                messagebox.showerror('无法恢复',str(exc),parent=self.ui.root)
            finally:
                if record:record.file.close()
        if not _records():self.resume_button.pack_forget()

    def close(self):
        if self.locked:
            return
        if not self.recovery and not self.discard_draft('关闭窗口'):return
        if self.recovery and not messagebox.askyesno('仍有未恢复的文件',
                '关闭后文件将保留当前名称。下次可在本机检查中断的改名。确定关闭吗？\n\n'+
                str(self.recovery),default='no',parent=self.ui.root):
            return
        if self.recovery and self.recovery.record:self.recovery.record.file.close()
        self.ui.close()

    def recover(self):
        if self.locked or not self.recovery:
            return
        if not messagebox.askokcancel('重试恢复',str(self.recovery),parent=self.ui.root):
            return
        if not self.recovery.retry():
            messagebox.showerror('仍有未恢复的文件',str(self.recovery),parent=self.ui.root)
            return
        self.recovery=None
        self.recover_button.pack_forget()
        if not _records():self.resume_button.pack_forget()
        if self.files:
            try:self.occupied=occupied_names(self.files[0].path.parent)
            except OSError:pass
        self.refresh()
        self.ui.msg.set('已恢复到本次操作前的文件名。编辑内容仍在预览中。')

    def saved_action(self,action):
        if self.locked or self.recovery:return
        import siyuan
        try:
            if action=='save':
                if not self.undo_plan:
                    self.ui.msg.set('请先完成一批重命名。')
                    return
                if messagebox.askokcancel('保存撤销记录',
                        '仅保留一批。文件路径、原名和身份信息将由当前 Windows 账户加密保存，直到撤销或手动清除。不会复制文件内容。',
                        default='cancel',parent=self.ui.root):
                    save_undo(self.undo_plan)
                    self.ui.msg.set('已保存。下次可从「跨次撤销」恢复原名。')
                return
            if not _saved_path().exists():
                self.ui.msg.set('本机暂无已保存的撤销记录。')
                return
            record=Record(_saved_path(),'r+b')
            try:
                if action=='clear':
                    if not messagebox.askokcancel('清除撤销记录','只删除本机保存的撤销记录，文件名保持不变。',
                                                 default='cancel',parent=self.ui.root):return
                elif action!='undo' or not self.confirm(True,read_undo(record)):
                    return
                record.file.close()
                record.path.unlink()
                if action=='clear':self.ui.msg.set('已清除本机撤销记录。')
            finally:
                record.file.close()
        except (OSError,Error,siyuan.Error) as exc:
            messagebox.showerror('本机撤销记录',str(exc),parent=self.ui.root)

    def confirm(self,undo,saved=None):
        if self.locked or self.recovery:
            return
        if undo:
            if not (saved or self.undo_plan):
                return
            files,names=saved or self.undo_plan
        else:
            self.recheck()
            if self.commit_button.instate(['disabled']):
                return
            files,names=self.files,self.full()
        changes=[(f.path.name,name) for f,name in zip(files,names) if f.path.name!=name]
        # Undo only affects the files actually renamed, not the full selection.
        preserve=undo and bool(self.files) and not {f.path for f in files}.intersection(f.path for f in self.files)
        discard=undo and not preserve and self.has_draft()
        extensions=[(a,b) for a,b in changes if Path(a).suffix!=Path(b).suffix]
        preview=extensions+[(a,b) for a,b in changes if Path(a).suffix==Path(b).suffix]
        summary='\n'.join(a+' → '+b for a,b in preview[:6])
        warning=f'{len(extensions)} 项扩展名会改变，改名不会转换格式。\n' if extensions else ''
        draft_note=('撤销涉及正在编辑的文件，会丢弃当前草稿。' if discard else
                    '当前文件列表和草稿将保留。' if preserve else '')
        if draft_note:warning+=draft_note+'\n'
        title='撤销已保存批次' if saved else '撤销上一批' if undo else '确认重命名'
        if len(changes)>6:
            accepted=confirm_long_batch(self.ui.root,files[0].path.parent,preview,len(extensions),
                                        title=title,action='确认撤销' if undo else '确认改名',
                                        draft_note=draft_note)
        else:
            accepted=messagebox.askokcancel(title,
                f'{files[0].path.parent}\n共 {len(changes)} 项\n'+warning+summary,
                parent=self.ui.root,
                default='cancel' if saved or discard or extensions else 'ok')
        if not accepted:
            return
        self.locked=True
        try:
            reverse=commit(files,names)
        except Recovery as exc:
            self.recovery=exc.with_traceback(None)
            self.recover_button.pack(side='left',before=self.commit_button,padx=(0,8))
            self.refresh()
            messagebox.showerror('部分文件未恢复',str(exc),parent=self.ui.root)
            return
        except (Error,OSError) as exc:
            if not undo:
                self.locked=False
                self.recheck()
            if undo or not self.issues:self.ui.msg.set(str(exc))
            messagebox.showerror('未完成',str(exc),parent=self.ui.root)
            return
        finally:
            self.locked=False
        if not undo:
            self.undo_batch=[f.path for f in files]
        elif not saved:
            forget_matching(self.undo_plan)
        if not saved or self.undo_plan==saved:
            self.undo_plan=None if undo else reverse
        try:
            if preserve:
                self.occupied=occupied_names(self.files[0].path.parent)
                self.refresh()
                self.ui.msg.set('已撤销，当前文件列表和草稿已保留。')
                return True
            self.load(self.undo_batch if undo and not saved else [f.path.parent/name for f,name in zip(files,names)])
            self.ui.msg.set('已撤销已保存批次。' if saved else '已撤销上一批。' if undo else '已完成。需要下次撤销时，请在「跨次撤销」中保存。')
        except (OSError,Error):
            self.undo_button.state(['!disabled' if self.undo_plan else 'disabled'])
            self.ui.msg.set('文件名已改变，但刷新失败，请重新选择文件。')
        return True


def present(ui):
    ui.rename_editor=Editor(ui)
    if getattr(ui,'selected',None):
        try:ui.rename_editor.load(ui.selected)
        except (OSError,Error):ui.msg.set('无法安全使用原选区，请手动选择文件。')
    return ui.rename_editor
