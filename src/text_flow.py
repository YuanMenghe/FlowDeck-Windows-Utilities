"""Local selection workflows. Persist only allowlisted step identifiers."""
import html
import json
import os
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from ui_theme import tone
from urllib.parse import unquote

LIMIT = 262144


def lines(fn):
    def apply(text):
        separator = "\r\n" if "\r\n" in text else "\n"
        return separator.join(fn(text.replace("\r\n", "\n").split("\n")))
    return apply


STEPS = {
    "strip": ("去掉每行首尾空白", lines(lambda rows: map(str.strip, rows))),
    "compact": ("删除空行", lines(lambda rows: (x for x in rows if x.strip()))),
    "unique": ("重复行只保留第一条", lines(dict.fromkeys)),
    "join": ("合并为一段", lines(lambda rows: [" ".join(rows)])),
    "html": ("还原 HTML 转义字符", html.unescape),
    "url": ("解码网址中的转义字符", lambda s: unquote(s, errors="strict")),
    "upper": ("转大写", str.upper),
    "lower": ("转小写", str.lower),
}


def validate(steps):
    if (type(steps) is not list or len(steps) > 32 or
            any(type(s) is not str or s not in STEPS for s in steps)):
        raise ValueError
    return steps


def save(path, steps):
    data = json.dumps(validate(steps))
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(data, encoding="ascii")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def load(path):
    try:
        with path.open("rb") as f:
            data = f.read(4097)
    except FileNotFoundError:
        return []
    if len(data) > 4096:
        raise ValueError
    return validate(json.loads(data))


class Editor:
    def __init__(self, parent, current, accept, path=None):
        self.path = path or Path(os.environ["LOCALAPPDATA"]) / "FlowDeck" / "text-flow.json"
        self.current, self.accept = current, accept
        self.original = current()
        self.pending = None
        self.index = 0
        self.win = w = tk.Toplevel(parent)
        w.title("FlowDeck   ·   文本流程")
        w.transient(parent)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>", lambda e: self.close())
        outer = ttk.Frame(w, padding=16)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="按顺序处理当前预览    ·    仅保存步骤，不保存文字").pack(anchor="w")
        def row():
            bar = ttk.Frame(outer)
            bar.pack(fill="x", pady=5)
            return bar
        def button(bar, label, cmd):
            b = ttk.Button(bar, text=label, command=cmd)
            b.pack(side="left", padx=(0, 5))
            return b
        bar = row()
        self.choice = ttk.Combobox(bar, state="readonly", width=24,
                                   values=[v[0] for v in STEPS.values()])
        self.choice.current(0)
        self.choice.pack(side="left", padx=(0, 8))
        button(bar, "添加", self.add)
        button(bar, "上移", lambda: self.move(-1))
        button(bar, "下移", lambda: self.move(1))
        button(bar, "移除", lambda: self.move(0))
        self.list = tk.Listbox(outer, height=6, exportselection=False, relief="flat",
                               selectbackground=tone("#ceeae3"), selectforeground=tone("#183f45"))
        self.list.pack(fill="x")
        bar = row()
        button(bar, "从头运行", self.start)
        button(bar, "单步", lambda: self.advance(False))
        button(bar, "停止", self.stop)
        button(bar, "重试 / 继续", lambda: self.advance(True))
        button(bar, "保存步骤", self.persist)
        ttk.Label(outer, text="中间结果可修改，重试从当前步骤开始").pack(anchor="w")
        self.preview = tk.Text(outer, width=64, height=9, wrap="word", relief="flat", undo=True)
        self.preview.pack(fill="both", expand=True, pady=6)
        self.status = tk.StringVar(w)
        ttk.Label(outer, textvariable=self.status).pack(anchor="w")
        bar = row()
        self.apply = button(bar, "放回预览", self.finish)
        button(bar, "取消", self.close)
        try:
            self.steps = load(self.path)
            self.initial = self.steps.copy()
        except (OSError, ValueError, RecursionError):
            self.steps = []
            self.path = None
        self.reset(0)
        if self.path is None:
            self.status.set("无法读取流程，已禁止覆盖原配置。")
        w.grab_set()

    def persist(self):
        if self.path is None:
            self.status.set("原配置读取失败，不能保存。")
            return
        try:
            from layout_ui import layout_lock
            with layout_lock(self.path.parent):
                if load(self.path) != self.initial:
                    self.status.set("流程已在其他窗口修改，请重新打开。")
                    return
                save(self.path, self.steps)
                self.initial = self.steps.copy()
            self.status.set("已保存，下次打开时载入。")
        except (OSError, ValueError, RecursionError):
            self.status.set("无法保存，请检查目录权限。")

    def select(self, i):
        self.list.selection_clear(0, "end")
        self.list.selection_set(i)
        self.list.see(i)

    def reset(self, i):
        self.stop()
        self.index = 0
        self.apply.configure(state="disabled")
        self.preview.replace("1.0", "end-1c", self.original)
        self.preview.edit_reset()
        self.list.delete(0, "end")
        for n, key in enumerate(self.steps, 1):
            self.list.insert("end", f"  {n:02}    {STEPS[key][0]}")
        if self.steps:
            self.select(min(i, len(self.steps)-1))
        self.status.set("从原预览开始，最多 32 步。")

    def add(self):
        if len(self.steps) >= 32:
            self.status.set("最多可添加 32 步。")
            return
        self.steps.append(tuple(STEPS)[self.choice.current()])
        self.reset(len(self.steps)-1)

    def move(self, delta):
        if not self.list.curselection():
            return
        i, = self.list.curselection()
        j = i + delta
        if 0 <= j < len(self.steps):
            key = self.steps.pop(i)
            if delta:
                self.steps.insert(j, key)
            self.reset(j)

    def stop(self):
        if self.pending is not None:
            self.win.after_cancel(self.pending)
            self.pending = None
            self.status.set(f"已停止，下一步为第 {self.index+1} 步。")
        self.preview.configure(state="normal")

    def start(self):
        self.reset(0)
        self.advance(True)

    def advance(self, auto):
        self.stop()
        if self.index >= len(self.steps):
            return
        i = self.index
        self.select(i)
        label, op = STEPS[self.steps[i]]
        try:
            value = op(self.preview.get("1.0", "end-1c"))
            if len(value.encode()) > LIMIT or "\0" in value:
                raise ValueError
        except ValueError:
            self.status.set(f"第 {i+1} 步「{label}」失败，请检查编码、空字符或长度。")
            return
        self.preview.replace("1.0", "end-1c", value)
        self.index += 1
        self.status.set(f"已完成 {self.index} / {len(self.steps)}    {label}")
        if self.index == len(self.steps):
            self.apply.configure(state="normal")
        elif auto:
            self.preview.configure(state="disabled")
            self.pending = self.win.after(350, self.resume)

    def resume(self):
        self.pending = None
        self.advance(True)

    def finish(self):
        if self.current() != self.original:
            self.status.set("外层预览已更改，请重新打开流程。")
            return
        value = self.preview.get("1.0", "end-1c")
        if not value or len(value.encode()) > LIMIT or "\0" in value:
            self.status.set("结果为空、包含空字符或超过 256 KiB。")
            return
        self.accept(value)
        self.close()

    def close(self):
        self.stop()
        self.win.destroy()
