"""Shared palette for on-demand Tk windows. Keep document and image colors intact."""
import os
from functools import lru_cache
from pathlib import Path
from tkinter import ttk

CANVAS="#19212c"
PANEL="#273544"
INK="#edf3fb"
SUBTLE="#b1c2d6"
MINT="#88e0cf"
EDGE="#435469"
SELECT="#26534f"
HOVER="#344b63"
MUTED="#98aabd"
DARK=False


@lru_cache(maxsize=1)
def _work_area_api():
    import ctypes as c
    from ctypes import wintypes as w

    class MonitorInfo(c.Structure):
        _fields_ = [("size", w.DWORD), ("screen", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]

    user = c.WinDLL("user32")
    nearest = user.MonitorFromWindow
    nearest.argtypes, nearest.restype = [w.HWND, w.DWORD], w.HANDLE
    read = user.GetMonitorInfoW
    read.argtypes, read.restype = [w.HANDLE, c.POINTER(MonitorInfo)], w.BOOL
    return c, MonitorInfo, nearest, read


def _window_work_rect(root):
    if os.name != "nt":
        return None
    c, info_type, nearest, read = _work_area_api()
    monitor = nearest(int(root.frame(), 0), 2)
    info = info_type(c.sizeof(info_type))
    if monitor and read(monitor, c.byref(info)):
        work = info.work
        return work.left, work.top, work.right, work.bottom
    return None


def window_work_size(root):
    work = _window_work_rect(root)
    if work is not None:
        left, top, right, bottom = work
        return right - left, bottom - top
    return root.winfo_screenwidth(), root.winfo_screenheight()


@lru_cache(maxsize=1)
def _window_position_api():
    import ctypes as c
    from ctypes import wintypes as w

    user = c.WinDLL("user32")
    read = user.GetWindowRect
    read.argtypes, read.restype = [w.HWND, c.POINTER(w.RECT)], w.BOOL
    move = user.SetWindowPos
    move.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
    move.restype = w.BOOL
    return c, w.RECT, read, move


def _fit_window_position(window, work):
    c, rect_type, read, move = _window_position_api()
    hwnd = int(window.frame(), 0)
    current = rect_type()
    if not read(hwnd, c.byref(current)):
        return
    left, top, right, bottom = work
    if right <= left or bottom <= top:
        return
    width = min(current.right - current.left, right - left)
    height = min(current.bottom - current.top, bottom - top)
    x = max(left, min(current.left, right - width))
    y = max(top, min(current.top, bottom - height))
    if (x, y, x + width, y + height) != (current.left,current.top,current.right,current.bottom):
        move(hwnd, None, x, y, width, height, 0x0004 | 0x0010)  # preserve stacking and focus


def follow_work_area(window, *, minimum=None, initial_window=None, work_size=None):
    """Keep a top-level window within the work area of its current monitor."""
    work_size = work_size or window_work_size
    last_area = None
    pending = None

    def settle():
        nonlocal last_area, pending
        pending = None
        area = _window_work_rect(window)
        if area is None or area == last_area or not window.winfo_ismapped():
            return
        last_area = area
        if window.state() == "normal":
            _fit_window_position(window, area)

    def fit(event=None):
        nonlocal last_area, pending
        if event is not None and event.widget is not window:
            return
        source = initial_window if event is None and initial_window is not None else window
        margin = round(window.winfo_fpixels("28p"))
        maximum = tuple(max(1,size-margin) for size in work_size(source))
        if window.maxsize() != maximum:
            window.maxsize(*maximum)
        if minimum is not None:
            size = tuple(min(requested,limit) for requested,limit in zip(minimum,maximum))
            if window.minsize() != size:
                window.minsize(*size)
        if event is None:
            last_area = _window_work_rect(source)
        elif os.name == "nt":
            if pending is not None:
                window.after_cancel(pending)
                pending = None
            if _window_work_rect(window) != last_area:
                # Wait until the pointer or keyboard stops moving the window.
                pending = window.after(120, settle)

    def cleanup(event):
        if event.widget is window and pending is not None:
            window.after_cancel(pending)

    fit()
    window.bind("<Destroy>", cleanup, add="+")
    return window.bind("<Configure>", fit, add="+")

def system_dark():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            value,kind=winreg.QueryValueEx(key,"AppsUseLightTheme")
            return kind==winreg.REG_DWORD and value==0
    except (ImportError,OSError):
        return False

def prefers_dark():
    base=Path(os.environ.get("LOCALAPPDATA",""))
    if not base.is_absolute():return False
    try:
        with (base/"FlowDeck/theme.txt").open("rb") as stream:
            mode=stream.read(8)
    except OSError:
        return False
    return mode==b"dark" or (mode==b"system" and system_dark())

# Only explicit widget colors pass through this table. Unrecognized colors,
# including user-selected ink, are left as supplied.
_PALETTE={value:target for target,values in (
    (CANVAS,"white #ffffff"),
    (PANEL,"#edf3fb #f5f8fd #f1f5fb #f4f8fc #f3f7fc #f5f8fc #f6f9fc #f6f8fc #f7f9fc #edf2f6 #e9eff4 #f3f6fa"),
    (INK,"#172f48 #253752 #203552 #1c354b #213e52 #183f45 #193c52 #173957"),
    (SUBTLE,"#44566b #547384 #476785 #426087 #758896"),
    ("#aacbff","#376a82 #336e93 #315f7b #214b96 #7892bc"),
    (MINT,"#24776b #215a64 #236b62 #147669"),
    ("#ffcd92","#a64b24 #875421 #725223 #994420 #945717"),
    ("#ffaba2","#b83838 #b44632"),
    (SELECT,"#cdeae4 #ceeae3 #def2ee #edf5f7 #bee7dc #c4e8e1"),
    (HOVER,"#e7efff #ecf2ff"),
    (EDGE,"#dce6eb #edf1f6"),
    ("#613c40","#ffd6cb"),
    ("#58482b","#fff0c4"),
) for value in values.split()}

def component_missing(key):
    import sys
    from pathlib import Path
    base = Path(__file__).resolve().parent.parent
    runtime = base / "runtime"
    if Path(sys.executable) != runtime / "python.exe" or not (base / "edition.txt").is_file():
        return False
    images = ("PIL/Image.py", "PIL/_imaging.cp313-win_amd64.pyd", "PIL/ImageTk.py")
    markers = {
        "image": images,
        "siyuan": ("mistune/__init__.py","mistune/markdown.py"),
        "xml": ("lxml/etree.cp313-win_amd64.pyd",),
        "private": ("cryptography/hazmat/bindings/_rust.pyd", "cffi/__init__.py",
                    "_cffi_backend.cp313-win_amd64.pyd", "pycparser/__init__.py"),
        "office": images + ("docx/__init__.py", "pptx/__init__.py", "openpyxl/__init__.py",
                   "xlsxwriter/__init__.py", "et_xmlfile/__init__.py",
                   "lxml/etree.cp313-win_amd64.pyd"),
    }
    return any(not (runtime / name).is_file() for name in markers[key])


def ensure_component(ui, key):
    """Keep the caller and its draft alive while the component manager runs."""
    import importlib, subprocess, tkinter
    from pathlib import Path
    if not component_missing(key):
        return True
    base = Path(__file__).resolve().parent.parent
    try:
        child = subprocess.Popen([str(base / "tools/FlowDeckSetup.exe"), "--need-" + key], cwd=base)
    except OSError:
        ui.msg.set("无法打开组件管理器，请检查程序目录。")
        return False
    done = tkinter.BooleanVar(master=ui.root)
    def poll():
        if child.poll() is None:
            ui.root.after(200, poll)
        else:
            done.set(True)
    ui.root.attributes("-disabled", True)
    try:
        ui.root.after(100, poll)
        ui.root.wait_variable(done)
    finally:
        ui.root.attributes("-disabled", False)
        ui.root.lift()
    importlib.invalidate_caches()
    if child.returncode != 20 or component_missing(key):
        ui.msg.set("组件尚未就绪，已保留当前内容。")
        return False
    ui.msg.set("")
    return True


def offer_office(ui, parent, refresh):
    if component_missing("office"):
        def install_office():
            if ensure_component(ui, "office"):
                button.pack_forget()
                refresh()
        button = ui.button(parent, "补装 Office…", install_office)


def tone(value):
    return _PALETTE.get(value,value) if DARK else value


def text_selection_style():
    background=tone("#c4e8e1")
    return {
        "selectbackground": background,
        "inactiveselectbackground": background,
        "selectforeground": tone("#173957"),
    }

def install(root):
    global DARK
    DARK=prefers_dark()
    root.configure(bg=CANVAS if DARK else "white")
    root.option_add("*Font","{Microsoft YaHei UI} 10")
    style=ttk.Style(root)
    style.theme_use("clam")
    surface=tone("#f6f9fc")
    edge=tone("#dce6eb")
    ink=tone("#203552")
    hover=tone("#e7efff")
    disabled=MUTED if DARK else "#657785"
    style.configure(".",font=("Microsoft YaHei UI",10),background=tone("white"),foreground=ink,
                    fieldbackground=surface,troughcolor=surface,bordercolor=edge,
                    lightcolor=edge,darkcolor=edge,arrowcolor=ink)
    style.configure("TButton",padding=(10,5),background=tone("#edf3fb"),borderwidth=0)
    style.map("TButton",background=[("disabled",surface),("active",hover)],
              foreground=[("disabled",disabled)])
    style.configure("Go.TButton",background="#226b62",foreground="#ffffff")
    style.map("Go.TButton",background=[("disabled",surface),("active","#195851")],
              foreground=[("disabled",disabled)])
    style.configure("Treeview.Heading",background=surface,foreground=ink,relief="flat",
                    lightcolor=surface,darkcolor=surface,borderwidth=1)
    style.map("Treeview.Heading",background=[("active",hover)])
    for bar in ("Horizontal.TScrollbar","Vertical.TScrollbar"):
        style.configure(bar,background=edge,foreground=ink,troughcolor=surface,
                        bordercolor=surface,lightcolor=edge,darkcolor=edge,
                        relief="flat",borderwidth=1,arrowsize=10,width=10)
        style.map(bar,background=[("active",hover)])
    if not DARK:return
    style.configure(".",troughcolor=CANVAS,bordercolor=EDGE,lightcolor=EDGE,darkcolor=EDGE,
                    fieldbackground=PANEL,selectbackground=SELECT,selectforeground=INK,
                    insertcolor=INK,arrowcolor=INK,focuscolor=MINT)
    style.map(".",foreground=[("disabled",MUTED)],background=[("active",HOVER),("disabled",PANEL)])
    for widget in ("TEntry","TSpinbox","TCombobox"):
        style.configure(widget,background=PANEL,foreground=INK,fieldbackground=PANEL)
        style.map(widget,fieldbackground=[("disabled",CANVAS),("readonly",PANEL),("focus",PANEL)],
                  foreground=[("disabled",MUTED),("readonly",INK)],
                  bordercolor=[("focus",MINT)],arrowcolor=[("disabled",MUTED),("!disabled",INK)])
    for widget in ("TCheckbutton","TRadiobutton"):
        style.configure(widget,indicatorbackground=PANEL,indicatorforeground=INK)
        style.map(widget,indicatorbackground=[("selected",MINT),("!selected",EDGE)],
                  background=[("active",HOVER)],foreground=[("disabled",MUTED),("!disabled",INK)])
    style.configure("Treeview",background=PANEL,fieldbackground=PANEL,foreground=INK)
    style.map("Treeview",background=[("selected",SELECT)],foreground=[("selected",INK)])
    style.configure("TNotebook.Tab",background=PANEL,foreground=SUBTLE)
    style.map("TNotebook.Tab",background=[("selected",SELECT)],foreground=[("selected",INK)])
    for option,value in (("background",CANVAS),("foreground",INK),("insertBackground",INK),
                         ("selectBackground",SELECT),("selectForeground",INK),
                         ("activeBackground",HOVER),("activeForeground",INK),
                         ("disabledForeground",MUTED),("highlightBackground",EDGE),
                         ("highlightColor",MINT),("troughColor",PANEL)):
        root.option_add("*"+option,value)
    for widget in ("Listbox","Text","Entry","Spinbox"):
        root.option_add("*"+widget+".background",PANEL)
