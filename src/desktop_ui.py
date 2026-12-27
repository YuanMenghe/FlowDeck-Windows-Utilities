"""Opt-in one-click actions. Preferences stay on the current computer."""
import os,subprocess,tempfile,tkinter as tk
from tkinter import ttk
from pathlib import Path
from siyuan import Error

LABELS={"feishu":"飞书消息切换","display":"虚拟副屏开关"}
# Only confirmed outcomes may dismiss the helper. Keep these exit codes
# paired with desktop_notice in notes.rs, never relay arbitrary helper text.
TRAY_RESULTS={
    ("feishu","已切换并核验  ·  隐藏消息详情"):41,
    ("feishu","已切换并核验  ·  显示消息详情"):42,
    ("display","虚拟副屏驱动已禁用"):43,
    ("display","虚拟副屏驱动已启用"):44,
}

def preference(action):
    if action not in LABELS:raise Error("未知动作")
    return Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/(action+".quick")

def remember(action,enabled):
    p=preference(action)
    if enabled:
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(b"1")
    else:p.unlink(missing_ok=True)

def quick(action):
    try:return preference(action).read_bytes()==b"1"
    except OSError:return False

def banner(change):
    helper=Path(__file__).resolve().parents[1]/"FeishuBanner.exe"
    recent=preference("feishu").with_suffix(".recent")
    try:recent.unlink(missing_ok=True)
    except OSError:pass
    if not helper.is_file():raise Error("缺少飞书助手，请完整解压便携包。")
    try:
        code=subprocess.run([str(helper),"--toggle" if change else "--read"],timeout=30).returncode
    except subprocess.TimeoutExpired:raise Error("飞书响应超时，请查看通知设置确认结果。") from None
    if code in (10,11):
        temporary=None
        try:
            recent.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=recent.parent,delete=False) as file:
                temporary=Path(file.name)
                file.write(b"show" if code==11 else b"hide")
            temporary.replace(recent)
        except OSError:
            if temporary is not None:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass
        return ("已切换并核验" if change else "当前设置")+"  ·  "+("显示" if code==11 else "隐藏")+"消息详情"
    raise Error({2:"请先启动飞书桌面端。",3:"没有找到横幅消息通知，请确认飞书语言和版本。",
                 4:"选项不可用，请检查横幅消息通知总开关。",5:"无法判定当前选项，未操作。",
                 6:"前台窗口或选项已变化，已停止。",7:"该版本不支持控件操作，请手动切换。",
                 8:"未确认切换结果，请在飞书中核对。",9:"飞书控件已变化，请核对实际结果。"
                 }.get(code,"飞书助手未完成，请检查通知设置。"))

def execute(action,change):
    if action=="feishu":return banner(change)
    if action!="display":raise Error("未知动作")
    import vdd
    try:return vdd.toggle() if change else vdd.inspect_device()
    except vdd.Error as e:raise Error(str(e)) from None

def present(ui,action):
    label=LABELS[action]
    ui.root.title("FlowDeck   ·   "+label)
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    桌面动作")
    ui.page(label)
    if action=="display":
        ui.label("仅切换 Virtual Display Driver（Root\\MttVDD）。启停需要管理员确认，可能引起窗口重新排列。不会修改开机任务。")
    else:
        ui.label("打开飞书桌面端的「通知」设置，在横幅消息通知的「显示消息详情」和「隐藏消息详情」之间切换。不会关闭主窗口。")
    auto=tk.BooleanVar(ui.root,value=quick(action))
    def save():
        try:remember(action,auto.get())
        except OSError:
            auto.set(quick(action))
            ui.msg.set("无法保存本机偏好。")
    ttk.Checkbutton(ui.row(),text="下次点动作盘直接切换",variable=auto,command=save).pack(side="left")
    ui.label("按住 Shift 打开此动作可跳过自动切换，回到这里修改。")
    def run(change):
        ui.run(lambda:execute(action,change),ui.msg.set)
    bar=ui.row()
    ui.button(bar,"查看当前状态",lambda:run(False))
    ui.button(bar,"切换",lambda:run(True),True)
    ui.button(bar,"关闭",ui.close)
    requested=os.environ.pop("FLOWDECK_QUICK_ACTION","")
    tray=os.environ.pop("FLOWDECK_TRAY_RESULT","")=="1"
    if not auto.get() or requested!=action:return
    if not tray:
        run(True)
        return
    # Do not steal focus from the original application before Feishu opens.
    ui.root.withdraw()
    def attempt():
        try:
            message=execute(action,True)
            return TRAY_RESULTS.get((action,message)),message
        except Error as exc:
            return None,str(exc)
        except Exception:
            return None,"操作结果未确认，请先查看当前状态。不会自动重试。"
    def finish(result):
        code,message=result
        if code is not None:
            ui.desktop_exit=code
            ui.close()
            return
        ui.msg.set(message)
        ui.root.deiconify()
    ui.run(attempt,finish)
