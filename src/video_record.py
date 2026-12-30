"""Capture only after explicit selection and start. Window mode never reads the desktop."""
import ctypes
import os
from functools import lru_cache
from contextlib import ExitStack, contextmanager
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import wave

LIMIT = 600
FPS = 30
HIDDEN = subprocess.CREATE_NO_WINDOW


def rectangle(spec):
    x, y, w, h = map(int, spec.split(","))
    if not (2 <= w <= 8192 and 2 <= h <= 8192 and w*h <= 3840*2160):
        raise ValueError("请框选不超过 4K 像素总量的区域。")
    return x, y, x+w, y+h


@lru_cache(maxsize=1)
def _monitor_api():
    from ctypes import wintypes as win
    class Info(ctypes.Structure):
        _fields_ = [("size", win.DWORD), ("screen", win.RECT), ("work", win.RECT),
                    ("flags", win.DWORD), ("device", win.WCHAR*32)]
    api = ctypes.WinDLL("user32")
    dpi = api.SetThreadDpiAwarenessContext
    dpi.argtypes, dpi.restype = [ctypes.c_void_p], ctypes.c_void_p
    find = api.MonitorFromPoint
    find.argtypes, find.restype = [win.POINT, win.DWORD], win.HANDLE
    read = api.GetMonitorInfoW
    read.argtypes = [win.HANDLE, ctypes.POINTER(Info)]
    return dpi, find, read, Info, win.POINT


def screen_at(box):
    """Resolve the physical display under the selection centre, never the nearest one."""
    dpi, find, read, Info, point = _monitor_api()
    previous = dpi(-4)
    if not previous:
        return None
    try:
        x, y, r, b = box
        monitor = find(point((x+r)//2, (y+b)//2), 0)
        info = Info(ctypes.sizeof(Info))
        if not monitor or not read(monitor, ctypes.byref(info)):
            return None
        s = info.screen
        return info.device, (s.left, s.top, s.right, s.bottom), monitor
    finally:
        dpi(previous)


def check_screen(screen):
    if screen and screen_at(screen[1]) != screen:
        raise RuntimeError("显示器或分辨率已变化，录制已停止。请重新框选。")


@lru_cache(maxsize=1)
def _window_api():
    from ctypes import wintypes as w
    user = ctypes.WinDLL("user32")
    gdi = ctypes.WinDLL("gdi32")
    handle = w.HANDLE
    pointer = ctypes.c_void_p
    def bind(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
    bind(user, "GetWindowThreadProcessId", w.DWORD, handle, pointer)
    bind(user, "GetWindowTextW", ctypes.c_int, handle, pointer, ctypes.c_int)
    bind(user, "GetClassNameW", ctypes.c_int, handle, pointer, ctypes.c_int)
    bind(user, "GetWindowRect", w.BOOL, handle, pointer)
    bind(user, "WindowFromPoint", handle, w.POINT)
    bind(user, "GetAncestor", handle, handle, w.UINT)
    bind(user, "GetWindowDpiAwarenessContext", handle, handle)
    bind(user, "PrintWindow", w.BOOL, handle, handle, w.UINT)
    bind(user, "GetDC", handle, handle)
    bind(user, "ReleaseDC", ctypes.c_int, handle, handle)
    bind(user, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
    bind(user, "SetWindowDisplayAffinity", w.BOOL, handle, w.DWORD)
    bind(user, "GetWindowDisplayAffinity", w.BOOL, handle, pointer)
    for name in ("IsWindowVisible", "IsIconic", "IsHungAppWindow"):
        bind(user, name, w.BOOL, handle)
    bind(gdi, "CreateCompatibleDC", handle, handle)
    bind(gdi, "CreateDIBSection", handle, handle, pointer, w.UINT, pointer, handle, w.DWORD)
    bind(gdi, "SelectObject", handle, handle, handle)
    bind(gdi, "DeleteObject", w.BOOL, handle)
    bind(gdi, "DeleteDC", w.BOOL, handle)
    bind(gdi, "BitBlt", w.BOOL, handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
         handle, ctypes.c_int, ctypes.c_int, w.DWORD)
    bind(gdi, "GdiFlush", w.BOOL)
    return user, gdi


def window_info(hwnd):
    from ctypes import wintypes as w
    user, _ = _window_api()
    pid = w.DWORD()
    cls = ctypes.create_unicode_buffer(256)
    rect = w.RECT()
    thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if (not thread or not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd)
            or user.IsHungAppWindow(hwnd) or not user.GetClassNameW(hwnd, cls, len(cls))
            or not user.GetWindowRect(hwnd, ctypes.byref(rect))):
        raise RuntimeError("目标窗口已关闭、最小化或无响应。")
    width, height = rect.right-rect.left, rect.bottom-rect.top
    try:
        rectangle(f"0,0,{width},{height}")
    except ValueError as exc:
        raise RuntimeError("窗口尺寸超出录制范围。") from exc
    return (hwnd, pid.value, thread, cls.value), (width, height)


def window_choices():
    from collections import Counter
    from ctypes import wintypes as w

    user, _ = _window_api()
    windows = []
    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)
    def visit(hwnd, _):
        try:
            identity, size = window_info(hwnd)
        except RuntimeError:
            return 1
        if identity[1] != os.getpid() and identity[3] not in ("Progman", "WorkerW", "Shell_TrayWnd"):
            title = ctypes.create_unicode_buffer(256)
            if user.GetWindowTextW(hwnd, title, len(title)):
                windows.append((identity,size,title.value))
        return 1
    user.EnumWindows(visit, 0)

    titles = Counter(title for _,_,title in windows)
    process_names = {}
    choices = {}
    for index,(identity,size,title) in enumerate(windows,1):
        label = f"{index} · {title}"
        if titles[title] > 1:
            from app_audio import identify

            hwnd,pid,_,_ = identity
            if pid not in process_names:
                try:
                    process_names[pid] = identify(pid).name
                except OSError:
                    process_names[pid] = f"PID {pid}"
            rect = w.RECT()
            position = f" @ {rect.left},{rect.top}" if user.GetWindowRect(hwnd,ctypes.byref(rect)) else ""
            label = f"{index} · {process_names[pid]} · {size[0]}×{size[1]}{position} · {title}"
        choices[label] = identity
    return choices


def window_size(identity):
    current, size = window_info(identity[0])
    if current != identity:
        raise RuntimeError("目标窗口已改变，请重新选择。")
    return size


def window_frame(identity, output):
    # PrintWindow paints in the source application's logical units, even when
    # our encoder uses physical pixels on a scaled display.
    user, _ = _window_api()
    dpi = _monitor_api()[0]
    context = user.GetWindowDpiAwarenessContext(identity[0])
    previous = dpi(context) if context else None
    if not previous:
        raise RuntimeError("无法读取目标窗口的缩放比例。")
    try:
        return _paint_window(identity, output)
    finally:
        dpi(previous)


def _paint_window(identity, output):
    import struct
    from PIL import Image, ImageOps
    user, gdi = _window_api()
    width, height = window_size(identity)
    header = struct.pack("<IiiHH6I", 40, width, -height, 1, 32, *([0]*6))
    pixels = ctypes.c_void_p()
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        raise RuntimeError("无法创建录制画布。")
    bitmap = old = None
    try:
        bitmap = gdi.CreateDIBSection(dc, header, 0, ctypes.byref(pixels), None, 0)
        if bitmap:
            old = gdi.SelectObject(dc, bitmap)
        if not old or not pixels.value or not user.PrintWindow(identity[0], dc, 2):
            raise RuntimeError("该窗口不支持独立录制。")
        gdi.GdiFlush()
        window_size(identity)
        raw = ctypes.string_at(pixels, width*height*4)
        frame = Image.frombytes("RGB", (width,height), raw, "raw", "BGRX")
        if frame.getbbox() is None:
            raise RuntimeError("窗口返回黑屏，已停止录制。")
        return frame if frame.size == output else ImageOps.pad(frame, output, color="black")
    finally:
        if old:
            gdi.SelectObject(dc, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def window_reader(identity, size, stack):
    # PrintWindow is synchronous. Isolate a stalled renderer from the encoder and audio.
    import queue
    requests, results = queue.Queue(), queue.Queue()
    def render():
        dpi = _monitor_api()[0]
        if not dpi(-4):
            results.put(RuntimeError("无法确认屏幕缩放比例。"))
            return
        while requests.get():
            try:
                results.put(window_frame(identity, size))
            except Exception as exc:
                results.put(exc)
                return
    threading.Thread(target=render, daemon=True).start()
    stack.callback(requests.put, False)
    def read(_box):
        requests.put(True)
        try:
            result = results.get(timeout=2)
        except queue.Empty:
            raise RuntimeError("目标窗口响应超时。") from None
        if isinstance(result, Exception):
            raise result
        return result
    return read


def components():
    import sys
    from doctor_ui import recording_components
    base = Path(__file__).resolve().parent.parent
    return recording_components(base, Path(sys.executable)==base/"runtime/python.exe")


def encoder():
    path, _ = components()
    if path:
        return str(path)
    raise RuntimeError("需要 FFmpeg，请将 ffmpeg.exe 放入 FlowDeck 的 tools 目录。")


def mix(exe, movie, tracks, out):
    cmd = [exe, "-v", "error", "-n", "-i", movie]
    for path in tracks:
        cmd.extend(["-i", path])
    cmd.extend(["-map", "0:v", "-c:v", "copy"])
    if tracks:
        graph = "".join(f"[{i+1}:a]" for i in range(len(tracks)))
        graph += f"amix=inputs={len(tracks)}:duration=longest,apad[a]"
        cmd.extend(["-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-shortest"])
    cmd.extend(["-movflags", "+faststart", out])
    subprocess.run(cmd, check=True, creationflags=HIDDEN, stdin=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=120)


class AudioInterrupted(RuntimeError):
    pass


class Track:
    def __init__(self, stack, pa, device, path, audio, limit=LIMIT):
        self.path = path
        self.rate = int(device["defaultSampleRate"])
        self.channels = min(2, int(device["maxInputChannels"]))
        if self.channels < 1:
            raise RuntimeError("音源没有可录制的通道。")
        self.file = stack.enter_context(wave.open(str(path), "wb"))
        self.file.setparams((self.channels, 2, self.rate, 0, "NONE", ""))
        self.error = False
        self.close_error = False
        self.start = None
        self.received = 0
        self.heard = False
        self.overflows = 0

        def receive(data, count, timing, status):
            try:
                if self.start is not None:
                    if time.monotonic()-self.start >= limit:
                        return None,audio.paContinue
                    # WASAPI loopback can omit callbacks while the output is idle.
                    if status & getattr(audio, "paInputOverflow", 2):
                        self.overflows += 1
                    elapsed = min(limit, time.monotonic()-self.start)
                    gap = round(elapsed*self.rate)-count-self.file.tell()
                    tolerance = self.rate//20
                    if gap > tolerance:
                        # A long silent stretch must not allocate minutes of PCM in one callback.
                        chunk = bytes(min(gap, 8192)*self.channels*2)
                        while gap > 0:
                            n = min(gap, 8192)
                            self.file.writeframesraw(chunk[:n*self.channels*2])
                            gap -= n
                    elif gap < -tolerance:
                        # Late callbacks may arrive in a burst after a scheduling stall.
                        data = data[min(-gap, count)*self.channels*2:]
                    self.file.writeframesraw(data)
                    self.received += len(data)//(self.channels*2)
                    if not self.heard and data and data.count(0) != len(data):
                        self.heard = any(abs(v)>1 for v in memoryview(data).cast('h'))
                return None, audio.paContinue
            except Exception:
                self.error = True
                return None, audio.paAbort

        stream = pa.open(format=audio.paInt16, channels=self.channels, rate=self.rate,
                         input=True, input_device_index=device["index"], start=False,
                         frames_per_buffer=1024, stream_callback=receive)
        self.stream = stream
        stack.callback(self.close)

    def close(self):
        try:
            self.stream.close()
        except OSError:
            self.close_error = True

    def finish(self):
        try:
            if not self.stream.is_active():
                raise AudioInterrupted("录音设备已断开。")
            self.stream.stop_stream()
        except OSError as exc:
            raise AudioInterrupted("录音设备无法正常停止。") from exc
        if self.error:
            raise AudioInterrupted("音源中断。")
        if not self.file.tell():
            self.file.writeframesraw(bytes(self.channels*2))


def inputs(stack, folder, system, mic, *, names=None, limit=LIMIT):
    if not (system or mic):
        return []
    if system:
        from app_audio import DefaultOutput,can_follow_output
        if can_follow_output():
            output=DefaultOutput(stack,folder/f"{names[0] if names else 0}.wav")
            if not mic:return [output]
            remaining=names[1:] if names else ["1"]
            return [output,*inputs(stack,folder,False,True,names=remaining,limit=limit)]
    if mic and not system:
        from app_audio import DefaultOutput,can_follow_output
        if can_follow_output(mic=True):
            return [DefaultOutput(stack,folder/f"{names[0] if names else 0}.wav",mic=True)]
    try:
        import pyaudiowpatch as audio
    except ImportError:
        raise RuntimeError("录音需要 PyAudioWPatch。可取消声音选项，继续无声录制。")
    pa = audio.PyAudio()
    tracks = []
    def terminate():
        try:
            pa.terminate()
        except OSError:
            for track in tracks:
                track.close_error = True
    stack.callback(terminate)
    devices = []
    if system:
        loopback = pa.get_default_wasapi_loopback()
        if not loopback.get("isLoopbackDevice"):
            raise RuntimeError("未找到系统回环音源。")
        devices.append(loopback)
    if mic:
        device = pa.get_default_wasapi_device(d_in=True)
        if device.get("isLoopbackDevice"):
            raise RuntimeError("默认输入为回环设备，请先选择麦克风。")
        devices.append(device)
    for i,dev in enumerate(devices):
        tracks.append(Track(stack,pa,dev,folder/f"{names[i] if names else i}.wav",audio,limit))
    return tracks


def _region_copy(box, source_dc, stack):
    """Allocate one top-down DIB and copy exactly the requested source rectangle."""
    import struct
    _, gdi = _window_api()
    left, top, right, bottom = box
    width, height = right-left, bottom-top
    rectangle(f"{left},{top},{width},{height}")
    dc = gdi.CreateCompatibleDC(source_dc)
    if not dc:
        raise RuntimeError("无法创建录制画布。")
    stack.callback(gdi.DeleteDC,dc)
    pixels=ctypes.c_void_p()
    header=struct.pack("<IiiHH6I",40,width,-height,1,32,*([0]*6))
    bitmap=gdi.CreateDIBSection(dc,header,0,ctypes.byref(pixels),None,0)
    if bitmap:
        stack.callback(gdi.DeleteObject,bitmap)
    if not bitmap or not pixels.value:
        raise RuntimeError("无法分配选区画布。")
    old=gdi.SelectObject(dc,bitmap)
    if not old or old==ctypes.c_void_p(-1).value:
        raise RuntimeError("无法选择录制画布。")
    stack.callback(gdi.SelectObject,dc,old)

    def copy():
        # CAPTUREBLT includes visible layered windows. The control panel
        # requests WDA_EXCLUDEFROMCAPTURE on the UI thread.
        if not gdi.BitBlt(dc,0,0,width,height,source_dc,left,top,0x40CC0020) or not gdi.GdiFlush():
            raise RuntimeError("无法继续采集画面。")
        return ctypes.string_at(pixels,width*height*4)
    return copy


def desktop_reader(box, stack):
    user,_=_window_api()
    def bounds():
        x,y,w,h=(user.GetSystemMetrics(key) for key in (76,77,78,79))
        return x,y,x+w,y+h
    initial=bounds()
    if not (initial[0]<=box[0]<box[2]<=initial[2] and initial[1]<=box[1]<box[3]<=initial[3]):
        raise RuntimeError("录屏选区已超出当前桌面范围。")
    source=user.GetDC(None)
    if not source:
        raise RuntimeError("无法读取桌面画面。")
    stack.callback(user.ReleaseDC,None,source)
    copy=_region_copy(box,source,stack)
    def read():
        if bounds()!=initial:
            raise RuntimeError("显示器布局已改变，已停止录制。")
        frame=copy()
        if bounds()!=initial:
            raise RuntimeError("显示器布局已改变，已停止录制。")
        return frame
    return read


def desktop(box):
    from PIL import Image
    with ExitStack() as stack:
        raw=desktop_reader(box,stack)()
    return Image.frombytes("RGB",(box[2]-box[0],box[3]-box[1]),raw,"raw","BGRX")


@contextmanager
def recording_folder(parent):
    folder = Path(tempfile.mkdtemp(dir=parent, prefix=".flowdeck-"))
    try:
        yield folder
    finally:
        # Windows can retain a transient sharing lock even after FFmpeg exits.
        for delay in (.04, .1, .25, .5, 0):
            try:
                shutil.rmtree(folder)
                break
            except PermissionError as exc:
                if not delay or getattr(exc, "winerror", None) not in (32, 33):
                    raise RuntimeError(f"录制临时文件未清理，请检查 {folder}") from exc
                time.sleep(delay)


def over_recording_panel(user, panel, point):
    if not panel:
        return False
    hit = user.WindowFromPoint(point)
    return bool(hit and (hit == panel or user.GetAncestor(hit, 2) == panel))


class MouseClicks:
    """Collect short mouse presses on a dedicated Win32 message thread."""
    def __init__(self, panel=None):
        from collections import deque
        self.events=deque(maxlen=16)
        self.ready=threading.Event()
        self.stopping=threading.Event()
        self.installed=False
        self.thread_id=0
        self.panel=panel
        self.worker=threading.Thread(target=self._listen,daemon=True)

    def start(self):
        self.worker.start()
        return self.ready.wait(1.0) and self.installed

    def _listen(self):
        from ctypes import wintypes as w
        user=ctypes.WinDLL("user32")
        kernel=ctypes.WinDLL("kernel32")
        callback_type=ctypes.WINFUNCTYPE(ctypes.c_ssize_t,ctypes.c_int,w.WPARAM,w.LPARAM)
        user.SetWindowsHookExW.argtypes=[ctypes.c_int,callback_type,w.HINSTANCE,w.DWORD]
        user.SetWindowsHookExW.restype=w.HANDLE
        user.CallNextHookEx.argtypes=[w.HANDLE,ctypes.c_int,w.WPARAM,w.LPARAM]
        user.CallNextHookEx.restype=ctypes.c_ssize_t
        user.UnhookWindowsHookEx.argtypes=[w.HANDLE]
        kernel.GetModuleHandleW.argtypes=[w.LPCWSTR]
        kernel.GetModuleHandleW.restype=w.HMODULE
        kernel.GetCurrentThreadId.restype=w.DWORD
        msg=w.MSG()
        user.PeekMessageW(ctypes.byref(msg),None,0,0,0)
        self.thread_id=kernel.GetCurrentThreadId()
        hit_test_user = _window_api()[0] if self.panel else None

        @callback_type
        def mouse(code,event,data):
            try:
                if code==0 and event in (0x0201,0x0204) and data and not self.stopping.is_set():
                    point=ctypes.cast(data,ctypes.POINTER(w.POINT)).contents
                    self.note_press(hit_test_user, point, time.monotonic())
            except (ValueError,OSError):
                pass
            return user.CallNextHookEx(None,code,event,data)

        hook=None
        dpi=_monitor_api()[0]
        old=dpi(-4)
        try:
            if old and not self.stopping.is_set():
                hook=user.SetWindowsHookExW(14,mouse,kernel.GetModuleHandleW(None),0)
            self.installed=bool(hook)
            self.ready.set()
            if hook:
                while not self.stopping.is_set() and user.GetMessageW(ctypes.byref(msg),None,0,0)>0:
                    user.DispatchMessageW(ctypes.byref(msg))
        finally:
            if hook:
                user.UnhookWindowsHookEx(hook)
            if old:
                dpi(old)
            self.ready.set()

    def note_press(self, user, point, when):
        if not over_recording_panel(user, self.panel, point):
            self.events.append((point.x,point.y,when))

    def drain(self):
        presses=[]
        for _ in range(16):
            try:
                presses.append(self.events.popleft())
            except IndexError:
                break
        return presses

    def close(self):
        self.stopping.set()
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id,0x0012,0,0)
        self.worker.join(timeout=1.0)
        self.events.clear()


class PointerEffects:
    """Draw only into output frames. Never enlarge the selected capture area."""
    def __init__(self, pointer, clicks, zoom, panel=None):
        self.pointer,self.clicks,self.zoom=pointer,clicks,zoom
        self.down=False
        self.hit=None
        self.press_events=None
        self.panel=panel

    def enable_click_events(self, stack):
        if not (self.clicks or self.zoom):
            return True
        listener=MouseClicks(self.panel)
        if not listener.start():
            listener.close()
            return False
        self.press_events=listener
        stack.callback(listener.close)
        return True

    def sample(self, size, box, window):
        from ctypes import wintypes as w
        user,_=_window_api()
        point=w.POINT()
        if not user.GetCursorPos(ctypes.byref(point)):
            return None
        width,height = size
        left,top = box[:2]
        if window:
            rect=w.RECT()
            if not user.GetWindowRect(window[0],ctypes.byref(rect)):
                return None
            left,top=rect.left,rect.top
            source_w,source_h=rect.right-left,rect.bottom-top
            if min(source_w,source_h)<1:
                return None
            # The frame is fitted and padded to the original video size after a resize.
            scale=min(width/source_w,height/source_h)
            fitted_w,fitted_h=(max(1,round(value*scale)) for value in (source_w,source_h))
            offset_x,offset_y=round((width-fitted_w)/2),round((height-fitted_h)/2)

        def output_point(x,y):
            local_x,local_y=x-left,y-top
            if not window:
                return local_x,local_y
            if not (0<=local_x<source_w and 0<=local_y<source_h):
                return -1,-1
            hit=user.WindowFromPoint(w.POINT(x,y))
            if hit!=window[0] and (not hit or user.GetAncestor(hit,2)!=window[0]):
                return -1,-1
            return (offset_x+local_x*fitted_w//source_w,
                    offset_y+local_y*fitted_h//source_h)

        now=time.monotonic()
        pressed = False
        if self.press_events is not None:
            for x,y,when in self.press_events.drain():
                x,y=output_point(x,y)
                if 0<=x<width and 0<=y<height and now-when<1.35:
                    self.hit=(x,y,min(now,when))
        elif self.clicks or self.zoom:
            pressed=bool((user.GetAsyncKeyState(1)|user.GetAsyncKeyState(2)) & 0x8000)
        x,y = output_point(point.x,point.y)
        if 0 <= x < width and 0 <= y < height and over_recording_panel(user, self.panel, point):
            x,y = -1,-1
        return x,y,pressed,now

    def apply(self, frame, box, window):
        point = self.sample(frame.size, box, window)
        return self.draw(frame, *point) if point is not None else frame

    def apply_bgr0(self, raw, size, box):
        """Leave unmodified capture frames in their native format."""
        point = self.sample(size, box, None)
        if point is None:
            return raw
        x,y,down,now = point
        inside = self.note_press(size, x, y, down, now)
        clicks, zoom = self.active_effects(now)
        if not clicks and not zoom:
            return raw
        from PIL import Image
        frame=Image.frombytes("RGB", size, raw, "raw", "BGRX")
        return self.draw_sampled(frame, x, y, now, inside, clicks, zoom).tobytes("raw", "BGRX")

    def draw(self, frame, x, y, down, now):
        inside = self.note_press(frame.size, x, y, down, now)
        return self.draw_sampled(frame, x, y, now, inside, *self.active_effects(now))

    def note_press(self, size, x, y, down, now):
        w,h = size
        inside=0<=x<w and 0<=y<h
        if inside and down and not self.down:
            self.hit=(x,y,now)
        self.down=down
        return inside

    def active_effects(self, now):
        if self.hit is None:
            return False, False
        age = now - self.hit[2]
        return self.clicks and 0 <= age < .48, self.zoom and 0 < age < 1.35

    def draw_sampled(self, frame, x, y, now, inside, clicks, zoom):
        if not (self.pointer and inside or clicks or zoom):
            return frame
        from PIL import ImageDraw,Image
        w,h=frame.size
        pen=ImageDraw.Draw(frame,"RGBA")
        if self.pointer and inside:
            pen.polygon([(x,y),(x+1,y+30),(x+8,y+23),(x+15,y+36),
                         (x+21,y+33),(x+14,y+20),(x+25,y+19)],
                        fill="#182A45",outline="white",width=2)
        if clicks or zoom:
            cx,cy,t=self.hit
            age=now-t
            if clicks:
                r=9+int(46*age)
                pen.ellipse((cx-r,cy-r,cx+r,cy+r),outline=(46,128,245,int(250*(1-age/.48))),width=3)
            if zoom:
                level=min(1,age/.23,(1.35-age)/.32)
                scale=1+.55*level*level*(3-2*level)
                cw,ch=round(w/scale),round(h/scale)
                a,b=round(cx*(1-1/scale)),round(cy*(1-1/scale))
                a,b=min(a,w-cw),min(b,h-ch)
                return frame.resize((w,h),Image.Resampling.BILINEAR,box=(a,b,a+cw,b+ch))
        return frame


def record(box, target, system, mic, stop, discard, grab=desktop, sources=inputs, *, screen=None, window=None, app=None, fps=FPS, effects=None):
    if fps not in (30,60):
        raise ValueError("请选择 30 或 60 FPS。")
    if app and system:
        raise ValueError("应用声音与系统总轨不能同时混音。")
    if target.exists():
        raise FileExistsError
    exe = encoder()
    x, y, right, bottom = box
    width, height = right-x, bottom-y
    if screen:
        if box != screen[1]:
            raise ValueError("录屏范围与显示器不一致。")
        rectangle(f"{x},{y},{width},{height}")
        check_screen(screen)
    use_region=grab is desktop and not window
    with ExitStack() as session, recording_folder(target.parent) as folder:
        if use_region or window:
            dpi=_monitor_api()[0]
            previous_dpi=dpi(-4)
            if not previous_dpi:
                raise RuntimeError("无法确认屏幕缩放比例，已取消录制。")
            session.callback(dpi,previous_dpi)
        if window:
            width, height = window_size(window)
            box = (0, 0, width, height)
        read_region=desktop_reader(box,session) if use_region else None
        bgr0=read_region is not None and (effects is None or not effects.pointer)
        movie = folder/"video.mp4"
        cmd = [exe, "-v", "error", "-n", "-f", "rawvideo", "-pixel_format", "bgr0" if bgr0 else "rgb24",
               "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0",
               "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
               "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", movie]
        with ExitStack() as stack:
            if window:
                if screen or window_size(window) != (width,height):
                    raise RuntimeError("窗口范围有变化，请重新开始。")
                grab = window_reader(window, (width,height), stack)
            reason = None
            audio_paths, audio_notices = [], []
            audio = ExitStack()

            def close_audio(resources):
                try:
                    resources.close()
                except (OSError,wave.Error):
                    audio_notices.append("部分音轨未能正常写完。")

            stack.callback(close_audio, audio)
            tracks = []
            for enabled, label, use_system, use_mic, filename in (
                (system, "系统声音", True, False, "system"),
                (mic, "麦克风", False, True, "microphone"),
            ):
                if not enabled:
                    continue
                resources = audio.enter_context(ExitStack())
                try:
                    track, = sources(resources, folder, use_system, use_mic, names=(filename,))
                except (OSError, RuntimeError, wave.Error):
                    audio_notices.append(label+"不可用，画面继续录制。")
                    close_audio(resources)
                else:
                    tracks.append((label, track, resources))
            if effects and not effects.enable_click_events(stack):
                audio_notices.append("点击事件不可用，鼠标特效按录屏帧采样。")
            selected=None
            selected_interrupted=False
            if app:
                from app_audio import AppTrack
                app_resources = audio.enter_context(ExitStack())
                try:
                    selected = AppTrack(app_resources, app, folder/"application.wav")
                except (OSError, RuntimeError, wave.Error):
                    audio_notices.append("指定应用音源不可用，画面继续录制。")
                    close_audio(app_resources)
            with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=HIDDEN) as proc:
                try:
                    if stop.is_set():
                        return
                    start = time.monotonic()
                    if selected:
                        try:
                            selected.start_stream(start)
                        except OSError:
                            selected = None
                            audio_notices.append("指定应用音源未能开始，画面继续录制。")
                            close_audio(app_resources)
                    active_tracks = []
                    for label, track, resources in tracks:
                        track.start = start
                        try:
                            track.stream.start_stream()
                        except (OSError, RuntimeError):
                            audio_notices.append(label+"未能开始，画面继续录制。")
                            close_audio(resources)
                        else:
                            active_tracks.append((label, track))
                    count = 0
                    previous = None
                    next_space_check = start
                    while not stop.is_set() and time.monotonic()-start < LIMIT:
                        if selected and not selected_interrupted and (
                            selected.error or selected.proc.poll() is not None
                        ):
                            selected_interrupted=True
                            selected.request_stop()
                            audio_notices.append("指定应用音源已停止，画面继续录制。")
                        try:
                            now=time.monotonic()
                            if now>=next_space_check:
                                if shutil.disk_usage(folder).free < 128*1024**2:
                                    raise RuntimeError("磁盘空间不足，已停止录制。")
                                next_space_check=now+1
                            check_screen(screen)
                            if bgr0:
                                frame=read_region()
                                if effects:
                                    frame=effects.apply_bgr0(frame,(width,height),box)
                            else:
                                if read_region is not None:
                                    from PIL import Image
                                    pixels=Image.frombytes("RGB",(width,height),read_region(),"raw","BGRX")
                                else:
                                    pixels=grab(box)
                                if effects:
                                    pixels=effects.apply(pixels,box,window)
                                frame=pixels.tobytes()
                            check_screen(screen)
                            # Repeat earlier frames on the encoder time base after short stalls.
                            due=min(LIMIT*fps,int((time.monotonic()-start)*fps)+1)
                            if due-count > 3*fps:
                                raise RuntimeError("编码未跟上设定帧率，已停止录制。请缩小录制区域或选择 30 FPS。")
                        except RuntimeError as exc:
                            if not count:
                                raise
                            reason = str(exc)
                            break
                        while count < due and not discard.is_set():
                            # Hold the preceding frame across a stall. Never show the
                            # newly captured content before the time it appeared.
                            proc.stdin.write(previous if previous is not None and count+1 < due else frame)
                            count += 1
                        previous = frame
                        stop.wait(max(0, start+count/fps-time.monotonic()))
                    if discard.is_set() or not count:
                        proc.kill()
                        return
                    for label, track in active_tracks:
                        try:
                            track.finish()
                        except AudioInterrupted:
                            audio_notices.append(label+"已中断。")
                            if not track.file.tell():
                                continue
                        except (OSError,wave.Error):
                            audio_notices.append(label+"写入失败，已略过该音轨。")
                            continue
                        audio_paths.append(track.path)
                    if selected:
                        try:
                            selected.close()
                            if not selected.heard and not selected_interrupted:
                                audio_notices.append("所选应用未检测到声音。")
                        except (OSError,wave.Error):
                            audio_notices.append("所选应用音轨写入失败，已略过该音轨。")
                        else:
                            if selected.out.tell():
                                audio_paths.append(selected.path)
                    proc.stdin.close()
                    if proc.wait(timeout=15) and not discard.is_set():
                        raise RuntimeError("视频编码失败，请检查 FFmpeg 的 libx264 支持。")
                finally:
                    if proc.poll() is None:
                        proc.kill()
        if not discard.is_set():
            for label, track, _ in tracks:
                if getattr(track,"changed",False):
                    audio_notices.append(("麦克风" if getattr(track,"mic",False) else "系统输出")+"发生切换或短暂断开，切换处可能有静音。")
                if getattr(track,"close_error",False):
                    audio_notices.append(label+"未能正常释放。")
            output = movie
            if audio_paths:
                muxed=folder/"result.mp4"
                try:
                    mix(exe,movie,audio_paths,muxed)
                except (OSError,subprocess.SubprocessError):
                    audio_notices.append("合成音轨失败，已保存无声视频。")
                else:
                    output=muxed
            if not discard.is_set():
                try:
                    output.rename(target)  # Windows refuses to replace an existing file.
                except FileExistsError:
                    target = recording_path(target.parent)
                    output.rename(target)
                    audio_notices.append("原文件名已被占用，录屏已另存到同一文件夹。")
                return target, "".join([reason or "", *audio_notices])


def recording_path(folder):
    folder.mkdir(parents=True,exist_ok=True)
    return folder / (time.strftime("FlowDeck-%Y%m%d-%H%M%S-")+str(time.time_ns()%1_000_000_000)+".mp4")


def receipt(ui, target, notice=""):
    root=ui.root
    root.title("FlowDeck · 录屏")
    ui.section.configure(text="FLOWDECK    /    "+target.suffix[1:].upper())
    ui.page("录屏已保存")
    if not target.is_absolute() or target.suffix.lower() not in (".gif",".mp4"):
        ui.msg.set("找不到录屏文件。")
        return
    if not ui.recording_exists(target):
        return
    try:
        size = target.stat().st_size
    except OSError:
        ui.msg.set("无法读取录屏文件，可能已被移动或删除。")
        return
    ui.label(f"{target.name}   ·   {size/1048576:.2f} MB")
    ui.label(str(target.parent))
    ui.recording_actions([
        ("播放",lambda:ui.open_recording(target),True),
        ("打开文件夹",lambda:ui.open_recording(target.parent,directory=True),False),
        ("外部编辑",lambda:ui.edit_recording(target),False),
        ("关闭",ui.close,False),
    ])
    ui.msg.set(notice)
    root.deiconify()
    root.lift()


def speaker_icon(root, muted, color):
    from PIL import Image, ImageDraw, ImageTk

    image = Image.new("RGBA", (32, 32))
    draw = ImageDraw.Draw(image)
    draw.polygon([(3, 12), (8, 12), (15, 5), (15, 27), (8, 20), (3, 20)], fill=color)
    if muted:
        draw.line((20, 11, 29, 21), fill=color, width=3)
        draw.line((29, 11, 20, 21), fill=color, width=3)
    else:
        draw.arc((12, 9, 25, 23), -55, 55, fill=color, width=3)
        draw.arc((10, 4, 31, 28), -55, 55, fill=color, width=3)
    size = max(14, round(root.winfo_fpixels("10p")))
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)


def recording_work_size(root):
    from ui_theme import window_work_size
    return window_work_size(root)


def recording_options(ui):
    from tkinter import Canvas, ttk

    root = ui.root
    footer = ttk.Frame(ui.main)
    footer.pack(side="bottom", fill="x", pady=(8, 0))
    host = ttk.Frame(ui.main)
    host.pack(fill="both", expand=True)
    canvas = Canvas(host, highlightthickness=0, bd=0,
                    background=ttk.Style(root).lookup("TFrame", "background") or "#f7f9fc")
    canvas.pack(side="left", fill="both", expand=True)
    scroll = ttk.Scrollbar(host, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scroll.set)
    body = ttk.Frame(canvas)
    item = canvas.create_window(0, 0, window=body, anchor="nw")
    pending = None

    def fit():
        nonlocal pending
        pending = None
        work_w, work_h = recording_work_size(root)
        margin = round(root.winfo_fpixels("36p"))
        max_w, max_h = max(1, work_w - margin), max(1, work_h - margin)
        body_h = body.winfo_reqheight()
        desired_w = max(412, body.winfo_reqwidth(), footer.winfo_reqwidth())
        fixed_h = ui.frame.winfo_reqheight() - canvas.winfo_reqheight()
        height = min(body_h, max(1, max_h - fixed_h))
        width = min(desired_w, max(1, max_w - 28 - scroll.winfo_reqwidth()))
        if root.maxsize() != (max_w, max_h):
            root.maxsize(max_w, max_h)
        min_w = min(max_w, width + 28 + (scroll.winfo_reqwidth() if height < body_h else 0))
        min_h = min(max_h, fixed_h + round(root.winfo_fpixels("20p")))
        if root.minsize() != (min_w, min_h):
            root.minsize(min_w, min_h)
        if (int(canvas.cget("width")), int(canvas.cget("height"))) != (width, height):
            canvas.configure(width=width, height=height)
        shown = bool(scroll.winfo_manager())
        needed = body_h > canvas.winfo_height()
        if needed and not shown:
            scroll.pack(side="right", before=canvas, fill="y")
        elif shown and not needed:
            scroll.pack_forget()
        canvas.itemconfigure(item, width=canvas.winfo_width())
        canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), body_h))
        if root.winfo_width() > 28:
            ui.status_label.configure(wraplength=root.winfo_width() - 28)

    def queue_fit(_=None):
        nonlocal pending
        if pending is None:
            pending = host.after_idle(fit)

    def window_moved(event):
        if event.widget is root:
            queue_fit()

    def wheel(event):
        if str(event.widget).startswith(str(host) + ".") and scroll.winfo_manager():
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

    def reveal(event):
        widget = event.widget
        body_h = body.winfo_height()
        visible = canvas.winfo_height()
        if body_h <= visible or not str(widget).startswith(str(body) + "."):
            return
        offset = widget.winfo_rooty() - body.winfo_rooty()
        top = canvas.canvasy(0)
        bottom = offset + widget.winfo_height()
        if offset < top:
            canvas.yview_moveto(offset / body_h)
        elif bottom > top + visible:
            canvas.yview_moveto((bottom - visible) / body_h)

    wheel_id = root.bind("<MouseWheel>", wheel, add="+")
    focus_id = root.bind("<FocusIn>", reveal, add="+")
    move_id = root.bind("<Configure>", window_moved, add="+")

    def cleanup(event):
        if event.widget is host:
            if pending is not None:
                host.after_cancel(pending)
            root.unbind("<MouseWheel>", wheel_id)
            root.unbind("<FocusIn>", focus_id)
            root.unbind("<Configure>", move_id)

    body.bind("<Configure>", queue_fit)
    host.bind("<Configure>", queue_fit)
    host.bind("<Map>", queue_fit)
    host.bind("<Destroy>", cleanup)
    queue_fit()
    return body, footer


def present(ui, spec):
    from tkinter import BooleanVar, StringVar, ttk, filedialog, IntVar
    from ui_theme import tone
    box = rectangle(spec)
    x, y, r, b = box
    root = ui.root
    root.title("FlowDeck · 录屏")
    root.resizable(True,True)
    ui.frame.configure(padding=(14,10))
    ui.main.pack_configure(fill="both", expand=True, pady=(4,0))
    ui.status_label.pack_configure(side="bottom", before=ui.main, pady=(5,0))
    ui.section.configure(text="FLOWDECK    /    MP4")
    ui.page("录屏设置")
    body, footer = recording_options(ui)

    def group(title):
        row=ttk.Frame(body)
        row.pack(fill="x", pady=(6,0))
        ttk.Label(row,text=title,width=7,foreground=tone("#476785")).pack(side="left")
        return row

    def hint(text):
        label = ttk.Label(body, text=text, wraplength=380, foreground=tone("#476785"))
        label.pack(anchor="w", pady=4)
        return label
    mode = StringVar(root, value="region")
    screen = screen_at(box)
    area = group("范围")
    selected = ttk.Radiobutton(area, text="框选区域", variable=mode, value="region")
    selected.pack(side="left", padx=6)
    options = [selected]
    if screen:
        _, (left, top, right, bottom), _ = screen
        w, h = right-left, bottom-top
        label = "整屏"
        whole = ttk.Radiobutton(area, text=label, variable=mode, value="screen")
        whole.pack(side="left", padx=6)
        try:
            rectangle(f"{left},{top},{w},{h}")
        except ValueError:
            whole.configure(state="disabled", text=label+"（超过 4K）")
        else:
            options.append(whole)
    follow = ttk.Radiobutton(area, text="跟随窗口", variable=mode, value="window")
    follow.pack(side="left", padx=6)
    options.append(follow)
    choices = {}
    def load_choices():
        previous = choices.get(picker.get())
        choices.clear()
        choices.update(window_choices())
        picker.configure(values=list(choices))
        picker.set(next((k for k,v in choices.items() if v==previous), "请选择要录制的窗口"))
    window_row=group("窗口")
    picker = ttk.Combobox(window_row, state="readonly", width=16, postcommand=load_choices)
    picker.set("请选择要录制的窗口")
    picker.pack(side="left", fill="x", expand=True, padx=6)
    picker.bind("<<ComboboxSelected>>", lambda _: mode.set("window"))
    detail_row=group("")
    detail = ttk.Label(detail_row,foreground=tone("#476785"))
    detail.pack(side="left", padx=6)
    def refresh(*_):
        if mode.get()=="window":
            window_row.pack(fill="x",before=detail_row,pady=(6,0))
            info="窗口最小化或关闭时保存已有画面"
        else:
            window_row.pack_forget()
            box_now=screen[1] if screen and mode.get()=="screen" else box
            left,top,right,bottom=box_now
            info=f"{right-left} × {bottom-top}   ·   ({left}, {top})"
        detail.configure(text=info)
    mode.trace_add("write", refresh)
    refresh()
    rate = IntVar(root,value=FPS)
    rates = group("帧率")
    for speed in (30,60):
        item = ttk.Radiobutton(rates,text=f"{speed} FPS",value=speed,variable=rate)
        item.pack(side="left",padx=6)
        options.append(item)
    pointer_vars=[BooleanVar(root) for _ in range(3)]
    effects_row=group("鼠标效果")
    for name,flag in zip(("放大指针","点击光圈","点击平滑放大"),pointer_vars):
        item=ttk.Checkbutton(effects_row,text=name,variable=flag)
        item.pack(side="left",padx=6)
        options.append(item)
    ffmpeg, pyaudio = components()
    audio = bool(ffmpeg and pyaudio)
    if not ffmpeg:
        hint("未检出 FFmpeg。请将 ffmpeg.exe 放入程序的 tools 目录后重新打开录屏。GIF 仍可用。")
    elif not audio:
        hint("系统声音和麦克风不可用。请在换机自检中查看修复方法。")
    from doctor_ui import missing_application_audio
    base = Path(__file__).resolve().parent.parent
    application_audio = None
    if ffmpeg and not missing_application_audio(base):
        try:
            import app_audio as application_audio
        except ImportError:
            pass
    if ffmpeg and application_audio is None:
        hint("指定软件声音不可用。请恢复同版录音组件。")
    audio_on = BooleanVar(root)
    source = StringVar(root, value="system" if audio else "app")
    mic = BooleanVar(root)
    row = group("声音")
    audio_buttons = []
    for label, value, available in (
        ("静音", False, True),
        ("录声音", True, audio or application_audio is not None),
    ):
        icon = speaker_icon(root, not value, tone("#476785"))
        item = ttk.Radiobutton(row, text=label, image=icon, compound="left",
                               variable=audio_on, value=value)
        item.speaker_icon = icon
        item.pack(side="left", padx=6)
        audio_buttons.append((item, available))
    mic_button = ttk.Checkbutton(row, text="加麦克风", variable=mic)
    source_row = group("音源")
    for label, value, available in (
        ("系统声音", "system", audio),
        ("指定应用", "app", application_audio is not None),
        ("仅麦克风", "mic", audio),
    ):
        item = ttk.Radiobutton(source_row, text=label, variable=source, value=value)
        item.pack(side="left", padx=6)
        audio_buttons.append((item, available))
    sound_row=group("应用")
    sound_apps={}
    sound=ttk.Combobox(sound_row,state="readonly",width=16)
    none="请选择要录制的应用"
    def refresh_audio():
        selected = sound_apps.get(sound.get())
        sound_apps.clear()
        if application_audio is not None:
            sound_apps.update({f"{a.name} · {a.pid}":a for a in application_audio.choices()})
        sound.configure(values=[none,*sound_apps])
        if selected is None or sound_apps.get(sound.get()) != selected:
            sound.set(none)
    sound.configure(postcommand=refresh_audio)
    sound.set(none)
    sound.pack(side="left",fill="x",expand=True,padx=6)
    guidance=hint("最长 10 分钟。框选和整屏会录入遮挡的窗口。")
    def audio_changed(*_):
        if audio_on.get():
            source_row.pack(fill="x", before=guidance, pady=(6,0))
        else:
            source_row.pack_forget()
        if audio_on.get() and source.get() == "app":
            sound_row.pack(fill="x",before=guidance,pady=(6,0))
        else:
            sound_row.pack_forget()
        if audio and audio_on.get() and source.get() != "mic":
            mic_button.pack(side="left", padx=6)
        else:
            mic_button.pack_forget()
    audio_on.trace_add("write", audio_changed)
    source.trace_add("write", audio_changed)
    audio_changed()
    stop, discard = threading.Event(), threading.Event()
    result = []

    def end(cancel=False):
        if cancel:
            discard.set()
        stop.set()
        finish.configure(state="disabled")
        cancel_btn.configure(state="disabled")
        ui.msg.set("正在取消…" if cancel else "正在保存…")

    timer = None
    def tick():
        nonlocal timer
        timer = None
        if worker.is_alive():
            if not stop.is_set():
                elapsed = int(time.monotonic()-started)
                root.title(f"● {elapsed//60:02}:{elapsed%60:02}   FlowDeck")
                ui.msg.set("录制中   ·   返回此窗口停止或放弃")
            timer = root.after(250, tick)
            return
        ui.busy = False
        exclude_panel(False)
        root.title("FlowDeck · 录屏")
        enable(False)
        if result and isinstance(result[0],tuple):
            return receipt(ui,*result[0])
        ui.msg.set(result[0] if result else "录制中断。")

    def enable(active):
        for widget, available in audio_buttons + [(mic_button, audio)]:
            widget.configure(state="normal" if available and not active else "disabled")
        sound.configure(state="disabled" if active or application_audio is None else "readonly")
        picker.configure(state="disabled" if active else "readonly")
        for widget in options+[start]:
            widget.configure(state="disabled" if active else "normal")
        if not ffmpeg:
            start.configure(state="disabled")
        for widget in [finish, cancel_btn]:
            widget.configure(state="normal" if active else "disabled")

    worker, started = None, 0

    def exclude_panel(active):
        if not root.winfo_ismapped():
            return True
        user,_=_window_api()
        hwnd=int(root.frame(),0)
        if not active:
            return bool(user.SetWindowDisplayAffinity(hwnd,0))
        affinity=0x11
        if not user.SetWindowDisplayAffinity(hwnd,affinity):
            return False
        actual=ctypes.c_ulong()
        if user.GetWindowDisplayAffinity(hwnd,ctypes.byref(actual)) and actual.value==affinity:
            # Affinity can be reported before the desktop has exposed the
            # surface beneath the panel. Wait for the transition to be composed.
            flush=ctypes.windll.dwmapi.DwmFlush
            if flush()==0 and flush()==0:
                return True
        user.SetWindowDisplayAffinity(hwnd,0)
        return False

    def begin():
        nonlocal worker, started
        window = choices.get(picker.get()) if mode.get()=="window" else None
        if mode.get()=="window" and not window:
            picker.focus_set()
            return ui.msg.set("请先选择目标窗口。")
        audio_source = source.get() if audio_on.get() else None
        app = sound_apps.get(sound.get()) if audio_source == "app" else None
        if audio_source == "app" and app is None:
            sound.focus_set()
            return ui.msg.set("请选择要录制声音的应用。")
        try:
            default_folder=Path(os.environ.get("FLOWDECK_RECORDINGS_DIR",""))
            if not default_folder.is_absolute():
                default_folder=Path.home()/"Videos"/"FlowDeck"
            target = recording_path(default_folder)
            with tempfile.TemporaryFile(dir=target.parent):
                pass
        except OSError:
            path = filedialog.asksaveasfilename(parent=root, title="选择可写的录屏位置",
                defaultextension=".mp4",filetypes=[("MP4","*.mp4")])
            if not path:
                return
            target = Path(path)
        if target.suffix.lower() != ".mp4" or target.exists():
            return ui.msg.set("请选择新的 .mp4 文件名，已有文件不会覆盖。")
        flags = audio_source == "system", bool(
            audio and (audio_source == "mic" or (audio_source is not None and mic.get()))
        )
        fps = rate.get()
        settings=[flag.get() for flag in pointer_vars]
        effects=PointerEffects(*settings, panel=int(root.frame(),0)) if any(settings) else None
        display = screen if mode.get()=="screen" else None
        region = display[1] if display else box
        stop.clear()
        discard.clear()
        result.clear()
        if not window and not exclude_panel(True):
            return ui.msg.set("系统无法隐藏录制面板，请改用跟随窗口。")
        panel_transition = not window and root.winfo_ismapped()

        def run():
            try:
                # GDI can briefly return the old panel area as black even
                # after the compositor has accepted the exclusion.
                if panel_transition and stop.wait(.20):
                    result.append("已取消" if discard.is_set() else "未录制画面。")
                    return
                saved = record(region, target, *flags, stop, discard, screen=display,
                               window=window, app=app, fps=fps, effects=effects)
                result.append(saved or "已取消")
            except FileExistsError:
                result.append("文件名已占用，未覆盖。")
            except RuntimeError as exc:
                result.append(str(exc))
            except Exception:
                result.append("录制失败，请检查音源权限、磁盘空间和 FFmpeg。")

        ui.busy = True
        enable(True)
        started = time.monotonic()
        worker = threading.Thread(target=run)
        worker.start()
        tick()

    start = ui.button(footer, "开始录制", begin, True)
    finish = ui.button(footer, "停止并保存", end)
    cancel_btn = ui.button(footer, "放弃录制", lambda: end(True))
    enable(False)
    def end_on_destroy(event):
        if event.widget is root:
            if timer is not None:
                root.after_cancel(timer)
            discard.set()
            stop.set()
    root.bind("<Destroy>", end_on_destroy, add="+")
