"""Windows x64 OLE drop target for the editor's slot list. No global hooks."""
import ctypes as c
from uuid import UUID

P, U, H = c.c_void_p, c.c_ulong, c.c_long
Point = c.c_int64  # POINTL passed by value on Windows x64
Effect = c.POINTER(U)
ole, user, kernel, shell = map(c.WinDLL, ("ole32", "user32", "kernel32", "shell32"))


def api(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes, fn.restype = args, result
    return fn


initialize = api(ole, "OleInitialize", H, P)
uninitialize = api(ole, "OleUninitialize", None)
register = api(ole, "RegisterDragDrop", H, P, P)
revoke = api(ole, "RevokeDragDrop", H, P)
release_medium = api(ole, "ReleaseStgMedium", None, P)
size = api(kernel, "GlobalSize", c.c_size_t, P)
lock = api(kernel, "GlobalLock", P, P)
unlock = api(kernel, "GlobalUnlock", H, P)
files = api(shell, "DragQueryFileW", U, P, U, c.c_wchar_p, U)
url_format = api(user, "RegisterClipboardFormatW", U, c.c_wchar_p)("UniformResourceLocatorW")
formats = (url_format, 15, 13)  # browser URL, CF_HDROP, CF_UNICODETEXT


class Format(c.Structure):
    _fields_ = [("kind", c.c_ushort), ("device", P), ("aspect", U), ("index", H), ("medium", U)]


class Medium(c.Structure):
    _fields_ = [("kind", U), ("handle", P), ("owner", P)]


def method(obj, index, result, *args):
    table = c.cast(obj, c.POINTER(c.POINTER(P))).contents
    return c.WINFUNCTYPE(result, P, *args)(table[index])


def offered(data):
    query = method(data, 5, H, P)
    return next((k for k in formats if k and query(data, c.byref(Format(k, None, 1, -1, 1))) == 0), None)


def values(data, kind):
    fmt = Format(kind, None, 1, -1, 1)
    m = Medium()
    if method(data, 3, H, P, P)(data, c.byref(fmt), c.byref(m)) != 0:
        raise ValueError("无法读取拖入内容。")
    try:
        if m.kind != 1 or not m.handle or not 0 < size(m.handle) <= 262144:
            raise ValueError("拖入内容为空、过大或格式不支持。")
        if kind == 15:
            count = files(m.handle, 0xffffffff, None, 0)
            if not 1 <= count <= 16:
                raise ValueError("一次请拖入 1 至 16 个本机文件或文件夹。")
            result = []
            for i in range(count):
                n = files(m.handle, i, None, 0)
                if not 0 < n <= 4096:
                    raise ValueError("路径无效或过长。")
                buf = c.create_unicode_buffer(n + 1)
                if files(m.handle, i, buf, n + 1) != n:
                    raise ValueError("无法读取文件路径。")
                result.append(buf.value)
            return result
        ptr = lock(m.handle)
        if not ptr:
            raise ValueError("无法读取拖入的链接。")
        try:
            raw = c.string_at(ptr, min(size(m.handle), 8194))
        finally:
            unlock(m.handle)
        end = next((i for i in range(0, len(raw)-1, 2) if raw[i:i+2] == b"\0\0"), None)
        if end is None:
            raise ValueError("网址过长或格式不正确。")
        url = raw[:end].decode("utf-16-le").strip()
        if not url.startswith("https://"):
            raise ValueError("拖入的文字必须是单个 HTTPS 网页地址。")
        return [url]
    finally:
        release_medium(c.byref(m))


class Target:
    def __init__(self, widget, accept, message):
        self.widget, self.accept, self.message = widget, accept, message
        self.window = widget.winfo_id()
        self.refs = 1
        self.kind = None
        self.callbacks = [
            c.WINFUNCTYPE(H, P, P, c.POINTER(P))(self.query),
            c.WINFUNCTYPE(U, P)(self.addref),
            c.WINFUNCTYPE(U, P)(self.release),
            c.WINFUNCTYPE(H, P, P, U, Point, Effect)(self.enter),
            c.WINFUNCTYPE(H, P, U, Point, Effect)(self.over),
            c.WINFUNCTYPE(H, P)(self.leave),
            c.WINFUNCTYPE(H, P, P, U, Point, Effect)(self.drop),
        ]
        self.table = (P*7)(*(c.cast(fn, P) for fn in self.callbacks))
        self.obj = P(c.addressof(self.table))
        if initialize(None) < 0:
            raise OSError("OLE initialization failed")
        if register(self.window, c.byref(self.obj)) < 0:
            uninitialize()
            raise OSError("Drop registration failed")
        widget.bind("<Destroy>", self.close, add="+")

    def close(self, event):
        if self.window:
            revoke(self.window)
            self.window = None
            uninitialize()

    def addref(self, obj):
        self.refs += 1
        return self.refs

    def release(self, obj):
        self.refs -= 1
        return self.refs

    def query(self, obj, iid, out):
        out[0] = None
        if c.string_at(iid, 16) not in (
                UUID("00000000-0000-0000-c000-000000000046").bytes_le,
                UUID("00000122-0000-0000-c000-000000000046").bytes_le):
            return -2147467262
        out[0] = obj
        self.addref(obj)
        return 0

    def enter(self, obj, data, keys, point, effect):
        self.kind = offered(data) if data else None
        return self.over(obj, keys, point, effect)

    def over(self, obj, keys, point, effect):
        effect[0] = (effect[0] & 5) if self.kind else 0
        if effect[0] & 1:
            effect[0] = 1
        return 0

    def leave(self, obj):
        self.kind = None
        return 0

    def drop(self, obj, data, keys, point, effect):
        allowed = effect[0] & 5  # copy/link only, never move or delete originals
        effect[0] = 0
        try:
            kind = offered(data) if data else None
            if allowed and kind:
                items = values(data, kind)
                y = c.c_int32(point >> 32).value - self.widget.winfo_rooty()
                if hasattr(self.widget,"slot_at"):
                    x=c.c_int32(point).value-self.widget.winfo_rootx()
                    index=self.widget.slot_at(x,y)
                    if index is None:return self.leave(obj)
                else:
                    index=self.widget.nearest(y)
                if self.accept(items, index):
                    effect[0] = 1 if allowed & 1 else 4
        except (ValueError, OSError) as error:
            self.message(str(error))
        except Exception:
            self.message("添加失败，请从「添加动作」选择目标。")
        return self.leave(obj)
