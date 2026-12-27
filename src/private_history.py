"""Separate opt-in encrypted transfers for history and saved rename rules."""
from pathlib import Path
import hashlib,os,struct,subprocess,tempfile
from dataclasses import dataclass
from tkinter import ttk,BooleanVar,filedialog,messagebox
from siyuan import Error

MAGIC=b"FDHIST01"
CHUNK=1024*1024
EXE=Path(__file__).resolve().parents[1]/"FlowDeck.exe"

def cipher(password,salt):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise Error("私人迁移需安装 Python 组件 cryptography。") from None
    key=hashlib.scrypt(password.encode(),salt=salt,n=2**16,r=8,p=1,dklen=32,maxmem=128<<20)
    return AESGCM(key)

def seal(src,dst,password):
    salt=os.urandom(16)
    aes=cipher(password,salt)
    dst.write(MAGIC+salt)
    for i in range(100000):
        data=src.read(CHUNK)
        if i==0:
            count=int.from_bytes(data[:4],"little")
            if len(data)<4:raise Error("无法读取历史，请检查权限或关闭其他实例。")
            if not count:raise Error("所选范围没有可导出的记录。")
        block=aes.encrypt(i.to_bytes(12,"big"),data,MAGIC)
        dst.write(len(block).to_bytes(4,"little"))
        dst.write(block)
        if not data:return count
    raise Error("超过迁移包大小限制。")

def unseal(src,password):
    bad="口令不正确，或迁移包不完整。"
    if src.read(8)!=MAGIC:raise Error("请选择 FlowDeck 私人历史包。")
    salt=src.read(16)
    if len(salt)!=16:raise Error(bad)
    aes=cipher(password,salt)
    from cryptography.exceptions import InvalidTag
    pending=None
    for i in range(100000):
        n=int.from_bytes(src.read(4),"little")
        if not 16<=n<=CHUNK+16:raise Error(bad)
        block=src.read(n)
        if len(block)!=n:raise Error(bad)
        try:data=aes.decrypt(i.to_bytes(12,"big"),block,MAGIC)
        except InvalidTag:raise Error(bad) from None
        # Hold back the final payload until the authenticated terminator.
        if not data:
            if pending is None or src.read(1):raise Error(bad)
            yield pending
            return
        if pending is not None:yield pending
        pending=data
    raise Error(bad)

def worker(export):
    if not EXE.is_file():raise Error("请从完整安装包启动迁移助手。")
    return subprocess.Popen([EXE,"--history-export" if export else "--history-restore"],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE if export else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)

def backup(target,password,mask):
    if mask not in (1,2,3) and mask not in range(0x11,0x20) and mask not in range(0x31,0x40):
        raise Error("请勾选要迁移的记录。")
    if len(password.strip())<12:raise Error("请使用至少 12 个字符的独立口令。")
    if os.path.lexists(target):raise Error("文件已存在，请更换文件名。")
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp=Path(folder)/"history.enc"
        with worker(True) as child,tmp.open("xb") as out:
            child.stdin.write(bytes([mask]))
            child.stdin.close()
            count=seal(child.stdout,out,password)
            if child.wait()!=0:raise Error("读取未完成，请重新导出。")
        tmp.rename(target)
    return count

@dataclass(frozen=True)
class Preview:
    recent_text:int
    recent_images:int
    pinned_text:int
    pinned_images:int
    digest:bytes

    def question(self):
        return (f"最近记录　文字 {self.recent_text} 条，图片 {self.recent_images} 张\n"
                f"固定记录　文字 {self.pinned_text} 条，图片 {self.pinned_images} 张\n\n"
                "恢复以上全部记录到本机空历史库？已有历史时会停止，不合并、不覆盖。")

def preview(source,password):
    # Read only headers across chunk boundaries. Never collect the payloads.
    bad="历史包格式不正确，无法预览。"
    with source.open("rb") as src:
        digest=hashlib.sha256()
        class Reader:
            def read(self,n):
                data=src.read(n)
                digest.update(data)
                return data
        blocks=unseal(Reader(),password)
        buf=memoryview(b"")
        def consume(n,header=False):
            nonlocal buf
            result=bytearray()
            while n:
                if not buf:
                    buf=memoryview(next(blocks,b""))
                    if not buf:raise Error(bad)
                size=min(n,len(buf))
                if header:result.extend(buf[:size])
                buf=buf[size:]
                n-=size
            return result
        count=int.from_bytes(consume(4,True),"little")
        if not 1<=count<=1224:raise Error(bad)
        totals=[0]*4
        for _ in range(count):
            pin,w,h,size=struct.unpack("<BIII",consume(13,True))
            if pin>1 or not size or ((w or h) and w*h*4!=size):raise Error(bad)
            totals[pin*2+int(bool(w))]+=1
            consume(size)
        if buf or next(blocks,None) or sum(totals[:2])>200 or sum(totals[2:])>1024:
            raise Error(bad)
        return Preview(*totals,digest.digest())

def restore(source,password,expected=None):
    with source.open("rb") as src:
        if expected is not None:
            digest=hashlib.sha256()
            for chunk in iter(lambda:src.read(CHUNK),b""):digest.update(chunk)
            if digest.digest()!=expected.digest:raise Error("历史包已变化，请重新预览。")
            src.seek(0)
        parts=unseal(src,password)
        first=next(parts)
        count=int.from_bytes(first[:4],"little")
        with worker(False) as child:
            try:
                child.stdin.write(first)
                for part in parts:child.stdin.write(part)
                child.stdin.close()
            except OSError:
                child.stdin.close()
            code=child.wait()
            if code==3:raise Error("请先右键托盘退出 FlowDeck，保留迁移窗口。也请确认本机历史库可读。")
            if code==4:raise Error("本机已有历史，已停止恢复。不会清空或覆盖现有内容。")
            if code:raise Error("未能恢复，请检查包内容、可用空间和本机历史保存上限。可先在剪贴板条数菜单恢复默认保存设置，再重试。")
        return count

RULE_MAGIC=b"FDRULE01"
RULE_LIMIT=256*1024


def export_rules(target,secret,selected):
    import json,rename_ui as rename
    if len(secret.strip())<12:raise Error("请使用至少 12 个字符的独立口令。")
    if not selected or len(set(selected))!=len(selected) or any(m not in rename.RULES for m in selected):
        raise Error("请勾选要迁移的改名规则。")
    if os.path.lexists(target):raise Error("文件已存在，请更换文件名。")
    try:
        rules=[[mode,rename.read_rule(mode)] for mode in selected]
    except Exception:
        raise Error("所选规则不可用，请在批量重命名窗口检查后再试。") from None
    salt,nonce=os.urandom(16),os.urandom(12)
    header=RULE_MAGIC+salt+nonce
    payload=json.dumps(rules,ensure_ascii=False).encode()
    data=header+cipher(secret,salt).encrypt(nonce,payload,header)
    if len(data)>RULE_LIMIT:raise Error("规则包过大。")
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp=Path(folder)/"rules.enc"
        tmp.write_bytes(data)
        rename._move(tmp,target)
    return len(rules)


def preview_rules(source,secret):
    import json,rename_ui as rename
    with source.open('rb') as stream:data=stream.read(RULE_LIMIT+1)
    if not data.startswith(RULE_MAGIC) or not 52<len(data)<=RULE_LIMIT:
        raise Error("请选择有效的 FlowDeck 改名规则包。")
    aes=cipher(secret,data[8:24])
    try:
        rows=json.loads(aes.decrypt(data[24:36],data[36:],data[:36]))
        if not isinstance(rows,list) or not 1<=len(rows)<=len(rename.RULES):raise ValueError()
        result={}
        for row in rows:
            if not isinstance(row,list) or len(row)!=2:raise ValueError()
            mode,values=row
            if mode not in rename.RULES or mode in result:raise ValueError()
            result[mode]=rename.checked_rule(mode,values)
        return result
    except Exception:
        raise Error("口令不正确，或改名规则包不完整。") from None


def import_rules(rules,selected):
    import rename_ui as rename
    if not selected or any(m not in rules or m not in rename.RULES for m in selected):
        raise Error("请先勾选要导入的规则。")
    saved,skipped,failed=[],[],[]
    for mode in selected:
        try:rename.write_rule(mode,rules[mode],overwrite=False)
        except FileExistsError:skipped.append(mode)
        except (OSError,Error,rename.Error):failed.append(mode)
        else:saved.append(mode)
    return saved,skipped,failed


def present_rules(ui,back):
    import rename_ui as rename
    ui.page("迁移批量改名规则")
    ui.label("只带勾选的参数和输入文字，不含文件清单、撤销记录或凭据。规则文字可能涉及隐私，请单独保管口令。")
    def choices(modes,importing):
        fields={}
        for i,mode in enumerate(modes):
            if i%2==0:row=ui.row()
            var=BooleanVar(ui.root)
            exists=os.path.lexists(rename.rule_path(mode))
            enabled=not exists if importing else exists
            note="" if enabled else ("（本机已有）" if importing else "（未保存）")
            box=ttk.Checkbutton(row,text=mode+note,variable=var,width=22)
            box.pack(side="left")
            if enabled:
                fields[mode]=var
                ui.buttons.append(box)
            else:box.state(["disabled"])
        return lambda:tuple(m for m,v in fields.items() if v.get())
    selected=choices(rename.RULES,False)
    ui.label("迁移口令（导出至少 12 个字符，遗失无法恢复）")
    password=ui.entry(hide=True)
    ui.label("再次输入口令（仅导出需要）")
    repeat=ui.entry(hide=True)
    def review(rules):
        ui.page("选择要导入的改名规则")
        ui.label("仅保存到本机账户，不覆盖已有规则，也不会执行改名。请只导入来自可信来源的规则。")
        pick=choices(rules,True)
        def done(outcome):
            saved,skipped,failed=outcome
            present_rules(ui,back)
            ui.msg.set(f"已导入 {len(saved)} 项，保留本机已有 {len(skipped)} 项。"+
                       ("未能导入 "+"、".join(failed) if failed else "可在批量重命名的「我的规则」载入。"))
        def apply():
            modes=pick()
            if not modes:ui.msg.set("请勾选本机尚未保存的规则。");return
            ui.run(lambda:import_rules(rules,modes),done)
        row=ui.row()
        ui.button(row,"导入所选规则",apply,True)
        ui.button(row,"取消",lambda:present_rules(ui,back))
    def start(export):
        modes=selected()
        secret=password.get()
        if export and not modes:ui.msg.set("请先勾选要导出的规则。");return
        if not secret:ui.msg.set("请输入迁移口令。");return
        if export and (len(secret.strip())<12 or secret!=repeat.get()):
            ui.msg.set("请输入至少 12 个字符，两次口令需相同。");return
        opts=dict(parent=ui.root,filetypes=[("改名规则包","*.fdrules")])
        path=(filedialog.asksaveasfilename(**opts,initialfile="FlowDeck.fdrules",defaultextension=".fdrules")
              if export else filedialog.askopenfilename(**opts))
        if not path:return
        for field in (password,repeat):field.delete(0,"end")
        if export:
            ui.run(lambda:export_rules(Path(path),secret,modes),
                   lambda n:ui.msg.set(f"已加密导出 {n} 项规则。"),locked=(password,repeat))
        else:ui.run(lambda:preview_rules(Path(path),secret),review,locked=(password,repeat))
    row=ui.row()
    ui.button(row,"加密导出所选规则",lambda:start(True),True)
    ui.button(row,"打开规则包…",lambda:start(False))
    ui.button(row,"返回",back)


def present(ui,back):
    ui.page("私人剪贴历史")
    ui.label("只导出勾选类型。富文本可能含链接或嵌入内容。请单独保管口令，遗失无法恢复。")
    row=ui.row()
    choices=[BooleanVar(ui.root,value=False) for _ in range(4)]
    for name,var in zip(("最近文字","最近图片","固定文字","固定图片"),choices):
        b=ttk.Checkbutton(row,text=name,variable=var)
        b.pack(side="left",padx=5)
        ui.buttons.append(b)
    plain=BooleanVar(ui.root,value=False)
    strip=ttk.Checkbutton(ui.main,text="文字只带纯文本 · 相同正文合并，优先保留固定项",variable=plain)
    strip.pack(anchor="w",pady=3)
    ui.buttons.append(strip)
    ui.label("迁移口令（导出至少 12 个字符）")
    password=ui.entry(hide=True)
    ui.label("再次输入口令（仅导出需要）")
    repeat=ui.entry(hide=True)
    ui.label("恢复整包时请先右键退出托盘，保留本窗口。仅可恢复到空历史库，完成后重新打开 FlowDeck。")
    def run(export):
        mask=sum(1<<i for i,var in enumerate(choices) if var.get())
        secret=password.get()
        if export and not mask:ui.msg.set("请勾选需要导出的记录。");return
        if not secret:ui.msg.set("请输入迁移口令。");return
        if export and (len(secret.strip())<12 or secret!=repeat.get()):
            ui.msg.set("请输入至少 12 个字符，两次口令需相同。");return
        opts=dict(parent=ui.root,filetypes=[("私人剪贴历史","*.fdhist")])
        path=(filedialog.asksaveasfilename(**opts,initialfile="FlowDeck.fdhist",defaultextension=".fdhist")
              if export else filedialog.askopenfilename(**opts))
        if not path:return
        for entry in (password,repeat):entry.delete(0,"end")
        path=Path(path)
        def start(task,done):ui.run(task,done,locked=(password,repeat))
        def confirm(summary):
            if not messagebox.askyesno("恢复整包",summary.question(),default="no",parent=ui.root):
                ui.msg.set("已取消，未写入历史。")
                return
            start(lambda:restore(path,secret,summary),
                  lambda n:ui.msg.set(f"已恢复 {n} 条，请重新启动 FlowDeck。"))
        if export:
            request=(0x30 if plain.get() and mask&5 else 0x10)|mask
            start(lambda:backup(path,secret,request),lambda n:ui.msg.set(f"已加密导出 {n} 条。"))
        else:start(lambda:preview(path,secret),confirm)
    row=ui.row()
    ui.button(row,"加密导出",lambda:run(True),True)
    ui.button(row,"预览并恢复",lambda:run(False))
    ui.button(row,"返回",back)
