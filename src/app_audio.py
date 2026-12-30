"""Windows application audio. Each selected process tree has a separate PCM pipe."""
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass, field
import os
import queue
import shutil
import struct
import tempfile
from pathlib import Path
import subprocess
import threading
import time

HELPER = Path(__file__).resolve().parents[1]/'tools'/'flowdeck-audio.exe'
RATE = 44100
LIMIT = 3*3600


@dataclass(frozen=True)
class Source:
    pid: int
    born: int
    name: str
    image: str = field(default='', repr=False)


def identify(pid):
    k = c.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetProcessTimes.argtypes = [w.HANDLE]+[c.c_void_p]*4
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        times = [c.c_uint64() for _ in range(4)]
        name = c.create_unicode_buffer(32768)
        size = w.DWORD(len(name))
        if not k.GetProcessTimes(handle, *(c.byref(t) for t in times)):
            raise c.WinError(c.get_last_error())
        if not k.QueryFullProcessImageNameW(handle, 0, name, c.byref(size)):
            raise c.WinError(c.get_last_error())
        return Source(pid, times[0].value, Path(name.value).stem, name.value)
    finally:
        k.CloseHandle(handle)


def choices():
    user = c.WinDLL('user32')
    user.IsWindowVisible.argtypes = [w.HWND]
    user.GetWindowTextLengthW.argtypes = [w.HWND]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    found = {}
    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, _):
        pid = w.DWORD()
        if user.IsWindowVisible(hwnd) and user.GetWindowTextLengthW(hwnd):
            user.GetWindowThreadProcessId(hwnd, c.byref(pid))
            if pid.value != os.getpid() and pid.value not in found:
                try:
                    found[pid.value] = identify(pid.value)
                except OSError:
                    pass
        return True
    user.EnumWindows(visit, 0)
    return sorted(found.values(), key=lambda s:(s.name.lower(),s.pid))


def mark_sparse(file):
    """NTFS may leave long periods of silence unallocated. Other volumes still work."""
    if os.name != "nt":
        return False
    import msvcrt
    size=w.DWORD()
    control=c.WinDLL("kernel32").DeviceIoControl
    control.argtypes=[w.HANDLE,w.DWORD,c.c_void_p,w.DWORD,c.c_void_p,w.DWORD,c.POINTER(w.DWORD),c.c_void_p]
    return bool(control(msvcrt.get_osfhandle(file.fileno()),0x900c4,None,0,None,0,c.byref(size),None))


class AppWave:
    """Stereo PCM. Keep a readable header even if the recorder exits unexpectedly."""
    def __init__(self, stack, path):
        self.file=stack.enter_context(path.open('xb'))
        self.sparse=mark_sparse(self.file)
        self.frames=0
        self.saved=0
        self.checkpoint()
        stack.callback(self.checkpoint)

    def tell(self):
        return self.frames

    def checkpoint(self):
        length=self.frames*4
        self.file.seek(0)
        self.file.write(struct.pack('<4sI4s4sIHHIIHH4sI',b'RIFF',36+length,b'WAVE',
            b'fmt ',16,1,2,RATE,RATE*4,4,16,b'data',length))
        self.file.seek(44+length)
        self.file.flush()
        self.saved=self.frames

    def writeframesraw(self,data):
        if len(data)%4 or self.frames*4+len(data)>0xffffffff-36:
            raise ValueError('音频帧超出 WAV 范围。')
        self.file.write(data)
        self.frames+=len(data)//4
        if self.frames-self.saved>=RATE:
            self.checkpoint()

    def gap(self,frames):
        if frames<=0:
            return
        if self.frames+frames>LIMIT*RATE+RATE:
            raise ValueError('静音段超过录音时限。')
        if not self.sparse and frames>RATE and shutil.disk_usage(self.file.name).free<frames*4+256*1024**2:
            raise OSError('空间不足，无法补齐静音段。')
        self.file.seek((frames-1)*4,1)
        self.file.write(bytes(4))
        self.frames+=frames
        self.checkpoint()


def silence(out, frames):
    if isinstance(out,AppWave):
        out.gap(frames)
        return
    buf = bytes(8192*4)
    while frames > 0:
        out.writeframesraw(buf[:min(8192, frames)*4])
        frames -= 8192


def append_packet(out, data, elapsed):
    # Quiet apps can produce no packets for a long time. Preserve the common timeline.
    frames = len(data)//4
    gap = round(min(LIMIT,elapsed)*RATE)-out.tell()-frames
    if gap > RATE//20:
        silence(out,gap)
    elif gap < -RATE//20:
        data = data[min(frames,-gap)*4:]
    if data:
        out.writeframesraw(data)
    return data


class AppTrack:
    def __init__(self, stack, source, path, helper=HELPER):
        if identify(source.pid) != source:
            raise RuntimeError('应用已重新启动，请刷新列表。')
        self._open(stack,path,[helper,'--stream',str(source.pid),str(source.born)])

    def _open(self,stack,path,command,stderr=subprocess.DEVNULL):
        self.path = path
        self.proc = subprocess.Popen(command,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.error = None
        self.worker = None
        self.heard = False
        self.received = 0
        self.closed = False
        try:
            self.out = AppWave(stack,path)
        except BaseException:
            self.close()
            raise
        stack.callback(self.close)

    def start_stream(self,start):
        self.start = start
        self.proc.stdin.write(b'\x01')
        self.proc.stdin.flush()
        self.worker = threading.Thread(target=self.consume,daemon=True)
        self.worker.start()

    def consume(self):
        try:
            tail = b''
            while chunk := self.proc.stdout.read1(16384):
                data = tail+chunk
                n = len(data)//4*4
                tail = data[n:]
                if n:
                    kept=append_packet(self.out,data[:n],time.monotonic()-self.start)
                    self.received+=len(kept)//4
                    if not self.heard and kept and kept.count(0)!=len(kept):
                        self.heard=any(abs(v)>1 for v in memoryview(kept).cast('h'))
            if tail:
                raise RuntimeError('音频数据不完整。')
        except Exception as exc:
            self.error = exc

    def request_stop(self):
        if not self.proc.stdin.closed:
            try:
                self.proc.stdin.close()
            except OSError:
                pass

    def close(self):
        if self.closed:
            return
        self.request_stop()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        if self.worker:
            self.worker.join()
        self.proc.stdout.close()
        self.closed=True


class DefaultOutput(AppTrack):
    """One explicit WASAPI endpoint. Keep the WAV open across device changes."""
    channels=2
    rate=RATE
    overflows=0
    changed=False
    close_error=False

    def __init__(self,stack,path,*,mic=False):
        self.mic=mic
        self._open(stack,path,[HELPER,'--follow-mic' if mic else '--follow-output'],stderr=subprocess.PIPE)
        self.stream=self
        self.file=self.out

    def start_stream(self):
        super().start_stream(self.start)

    def is_active(self):
        return self.proc.poll() is None

    def close(self):
        if self.closed:return
        try:
            super().close()
            self.changed=(b'input-changed' if self.mic else b'output-changed') in self.proc.stderr.read()
        finally:
            self.proc.stderr.close()

    def finish(self):
        from video_record import AudioInterrupted
        self.close()
        if self.error or self.proc.returncode:
            raise AudioInterrupted("麦克风已断开。" if self.mic else "系统输出设备已断开。")
        if not self.file.tell():
            self.file.writeframesraw(bytes(4))


def can_follow_output(*,mic=False):
    if not HELPER.is_file():return False
    try:
        return subprocess.run([HELPER,'--probe-mic' if mic else '--probe-output'],stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              timeout=3,creationflags=subprocess.CREATE_NO_WINDOW).returncode==0
    except (OSError,subprocess.TimeoutExpired):
        return False


def record(folder, apps, stop, *, helper=HELPER, maximum=LIMIT):
    if not apps or len(set(a.pid for a in apps)) != len(apps):
        raise ValueError('请选择不同的应用。')
    with ExitStack() as stack:
        tracks = [AppTrack(stack,a,folder/f'{i:02}-{a.name}.wav',helper)
                  for i,a in enumerate(apps,1)]
        start = time.monotonic()
        for track in tracks:
            track.start_stream(start)
        while not stop.wait(.08) and time.monotonic()-start < maximum:
            if any(t.error or t.proc.poll() is not None for t in tracks):
                break
        end = time.monotonic()
        for t in tracks:
            t.request_stop()
        for t in tracks:
            t.close()
        frames = max(round((end-start)*RATE),*(t.out.tell() for t in tracks))
        warnings = []
        for t in tracks:
            silence(t.out,frames-t.out.tell())
            if t.error or t.proc.returncode:
                warnings.append(t.path.name+' 采集中断，已停止全部录音，请检查文件。')
            elif not t.heard:
                warnings.append(t.path.name+' 未检测到声音。')
        return warnings


class _ProcessEntry(c.Structure):
    _fields_ = [('size',w.DWORD),('usage',w.DWORD),('pid',w.DWORD),
                ('heap',c.c_size_t),('module',w.DWORD),('threads',w.DWORD),
                ('parent',w.DWORD),('priority',w.LONG),('flags',w.DWORD),
                ('exe',w.WCHAR*260)]


def process_parents():
    kernel=c.WinDLL('kernel32',use_last_error=True)
    snapshot=kernel.CreateToolhelp32Snapshot
    snapshot.argtypes=[w.DWORD,w.DWORD]
    snapshot.restype=w.HANDLE
    first,advance=kernel.Process32FirstW,kernel.Process32NextW
    first.argtypes=advance.argtypes=[w.HANDLE,c.POINTER(_ProcessEntry)]
    kernel.CloseHandle.argtypes=[w.HANDLE]
    entry=_ProcessEntry()
    entry.size=c.sizeof(entry)
    parents={}
    handle=snapshot(2,0)  # TH32CS_SNAPPROCESS
    if handle==w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        more=first(handle,c.byref(entry))
        while more:
            parents[entry.pid]=entry.parent
            more=advance(handle,c.byref(entry))
        if c.get_last_error()!=18:  # ERROR_NO_MORE_FILES
            raise c.WinError(c.get_last_error())
    finally:
        kernel.CloseHandle(handle)
    return parents


def application_roots(sources,parents):
    # Process loopback already includes descendants. Group only contiguous
    # generations of the same executable, never peers sharing just a name.
    known={s.pid:s for s in sources if s is not None}
    emitted=set()
    for source in sources:
        current=source
        visited=set()
        while current and current.image:
            visited.add(current.pid)
            pid=parents.get(current.pid)
            if not pid or pid in visited:
                break
            if pid not in known:
                try:
                    known[pid]=identify(pid)
                except OSError:
                    known[pid]=None
            parent=known[pid]
            if not parent or parent.born>current.born or parent.image!=current.image:
                break
            current=parent
        if current not in emitted:
            emitted.add(current)
            yield current


def active_apps():
    rows = subprocess.check_output([HELPER,'--sessions'], timeout=3,
             creationflags=subprocess.CREATE_NO_WINDOW).decode('ascii').splitlines()
    sources=[]
    for row in rows:
        pid,kind=row.split()
        if kind=='app' and int(pid)>0:
            try:
                sources.append(identify(int(pid)))
            except OSError:
                # Protected or short-lived processes must not mask later sessions.
                sources.append(None)
    if not any(sources):
        yield from sources
        return
    try:
        parents=process_parents()
    except OSError:
        parents={}
    yield from application_roots(sources,parents)


def session_updates(scan, stop, finished, updates):
    # A slow session query must never hold the stop button hostage.
    while not stop.is_set() and not finished.is_set():
        try:
            rows=tuple(scan())
        except Exception:
            rows=(None,)
        if stop.is_set() or finished.is_set():
            return
        try:
            updates.put_nowait(rows)
        except queue.Full:
            pass
        finished.wait(.65)


def signal_report(track,rate):
    if track.heard:
        state='检测到信号'
    elif track.received:
        state='仅静音或接近静音'
    else:
        state='没有写入音源数据'
    return f'{track.path.name}  {state}  实收 {track.received/rate:.3f} 秒（含音源静音）'


def finish_app(t, notes, frames=None, reports=None):
    try:
        t.close()
        if reports is not None:
            reports.append(signal_report(t,RATE))
        if t.error:
            notes.add(t.path.name+' 写入中断，请检查文件。')
        elif t.proc.returncode:
            notes.add(t.path.name+' 应用退出或音源不可用，已保留此前录音。')
        elif not t.heard:
            notes.add(t.path.name+' 未检测到有效声音。')
        if frames is not None and not t.error:
            silence(t.out,frames-t.out.tell())
    except (OSError,ValueError):
        notes.add(t.path.name+' 未能补齐静音或写入文件。')
    finally:
        try:
            t.resources.close()
        except OSError:
            notes.add(t.path.name+' 保存时出错，请检查剩余空间。')


def wave_limit(rate,channels):
    # Leave two seconds of headroom for the final device callbacks.
    return (0xffffffff-36)//(rate*channels*2)-2


def release_device(resources,notes,name):
    try:
        resources.close()
    except Exception:
        notes.add(name+' 关闭音源或写入文件时出错。')


def quick(folder,stop,*,scan=active_apps,devices=None,maximum=LIMIT):
    from video_record import inputs
    devices = devices or inputs
    notes = set()
    reports=[]
    with ExitStack() as stack:
        available=[]
        for system,label in [(True,'系统输出（含提示音和应用）'),(False,'麦克风')]:
            if stop.is_set():
                break
            resources=stack.enter_context(ExitStack())
            try:
                [track]=devices(resources,folder,system,not system,names=[label],limit=maximum)
                available.append((track,resources))
            except Exception:
                notes.add(label+' 未能打开。')
                release_device(resources,notes,label)
        start=time.monotonic()
        running={}
        # Retry only on fresh session snapshots. Keep a separate WAV per
        # attempt so a reconnect cannot truncate the previous segment.
        attempts={}
        serial=0
        tracks=[]
        requested=maximum
        for track,resources in available:
            if stop.is_set():
                break
            track.start=start
            try:
                track.stream.start_stream()
                tracks.append((track,resources))
                maximum=min(maximum,wave_limit(track.rate,track.channels))
            except Exception:
                notes.add(track.path.name+' 无法启动。')
                release_device(resources,notes,track.path.name)
        updates=queue.Queue(maxsize=1)
        finished=threading.Event()
        stack.callback(finished.set)
        observer=threading.Thread(target=session_updates,args=(scan,stop,finished,updates),daemon=True)
        observer.start()
        scanned=False
        next_space_check=start
        while not stop.is_set() and time.monotonic()-start < maximum:
            now=time.monotonic()
            if now>=next_space_check:
                next_space_check=now+1
                if shutil.disk_usage(folder).free<256*1024**2:
                    notes.add('剩余空间过低，已提前停止。')
                    break
            for track,resources in tracks[:]:
                try:
                    if track.error or not track.stream.is_active():
                        raise RuntimeError()
                except Exception:
                    notes.add(track.path.name+' 设备已断开或写入中断。')
                    tracks.remove((track,resources))
                    try:
                        track.finish()
                    except Exception:
                        pass
                    # Flush this WAV and release its endpoint while the remaining tracks continue.
                    release_device(resources,notes,track.path.name)
            for app,t in list(running.items()):
                if t.proc.poll() is not None or t.error:
                    finish_app(t,notes,reports=reports)
                    del running[app]
            try:
                rows=updates.get_nowait()
                scanned=True
            except queue.Empty:
                rows=()
            try:
                for app in dict.fromkeys(rows):
                    if stop.is_set() or time.monotonic()-start>=maximum:
                        break
                    if app is None:
                        notes.add('部分应用已退出或不允许读取音频会话。')
                        continue
                    previous=attempts.get(app,0)
                    if app in running or previous>=3:
                        continue
                    if len(running)>=16:
                        notes.add('超过 16 个并发应用，其余声音请查看系统总轨。')
                        break
                    attempts[app]=previous+1
                    serial+=1
                    path=folder/f'{serial:02}-{app.name}-{app.pid}.wav'
                    resources=ExitStack()
                    try:
                        t=AppTrack(resources,app,path)
                        t.resources=resources
                        t.start_stream(start)
                        running[app]=t
                        if previous:
                            notes.add(path.name+' 为重新连接后的分段，与其他文件从同一起点播放。')
                        stack.callback(resources.close)
                    except Exception:
                        resources.close()
                        notes.add(path.name+' 无法单独录制。')
            except Exception:
                notes.add('部分应用音频会话不可用。')
            if scanned and not running and not tracks:
                notes.add('未找到可用设备。')
                break
            stop.wait(max(0,min(.05,maximum-(time.monotonic()-start))))
        finished.set()
        end=time.monotonic()
        if maximum<requested and end-start>=maximum:
            notes.add('高采样率设备即将达到 WAV 文件大小上限，已停止并保存。')
        if not tracks and not running and not attempts and not any(t.received for t,_ in available):
            notes.add('未录入可保存的音轨。')
        for t in running.values():
            t.request_stop()
        for track,_ in tracks:
            try:
                track.finish()
            except Exception:
                notes.add(track.path.name+' 已中断，请检查文件。')
        observer.join(timeout=.1)
        # The helpers may still deliver their last packets after the stop click.
        # Drain them before choosing a common duration, preserving those samples.
        final_frames = round((end-start)*RATE)
        # A device can deliver one last buffer while finish() drains it.
        # Align the remaining live tracks to the longest saved tail.
        for track,_ in tracks:
            try:
                final_frames=max(final_frames,round(track.file.tell()*RATE/track.rate))
            except (ValueError,OSError):
                notes.add(track.path.name+' 无法读取结束位置，请检查文件。')
        for t in running.values():
            try:
                t.close()
            except OSError as exc:
                t.error = exc
            if not t.error:
                final_frames = max(final_frames,t.out.tell())
        for t in running.values():
            finish_app(t,notes,final_frames,reports)
        for track,_ in tracks:
            try:
                remaining=round(final_frames*track.rate/RATE)-track.file.tell()
                if isinstance(track.file,AppWave):
                    track.file.gap(remaining)
                    continue
                if remaining>track.rate and shutil.disk_usage(folder).free<remaining*track.channels*2+256*1024**2:
                    notes.add(track.path.name+' 空间不足，未补齐结尾静音。')
                    continue
                while remaining>0:
                    n=min(8192,remaining)
                    track.file.writeframesraw(bytes(n*2*track.channels))
                    remaining-=n
            except Exception:
                notes.add(track.path.name+' 已中断，请检查文件。')
        for track,resources in available:
            release_device(resources,notes,track.path.name)
    for track,_ in available:
        reports.append(signal_report(track,track.rate))
        if getattr(track,"changed",False):
            source='麦克风' if getattr(track,'mic',False) else '系统输出设备'
            notes.add(source+'发生切换或短暂断开，已保留同一时间线，切换处可能有静音。')
        if getattr(track,"close_error",False):
            notes.add(track.path.name+' 未能正常释放音源。')
        if track.overflows:
            notes.add(f'{track.path.name} 输入溢出 {track.overflows} 次，可能丢音。')
        if any(track is t for t,_ in tracks) and not track.heard and track.path.stem=='麦克风':
            notes.add('麦克风未检测到有效声音，请检查静音开关和默认输入设备。')
    (folder/'录音说明.txt').write_text(
        '音轨检查（不计程序补入的静音，检测到信号不代表人声清晰）\n'
        +'\n'.join(sorted(reports))+'\n\n'
        +('请检查\n'+'\n'.join(sorted(notes))+'\n\n' if notes else '')
        +'各音轨从同一起点对齐。双源录音默认播放系统与麦克风混音。分轨编辑时请静音混音轨，系统输出与应用轨也不要重复播放。\n'
        '同一程序路径下连续的父子进程共用一轨。不同程序之间存在父子关系时，父进程轨也可能含子进程声音。\n'
        '短音效或新启动应用的开头可能只有总轨收录。\n',encoding='utf-8-sig')
    return 2 if notes else 0


def directory_config():
    return Path(os.environ["LOCALAPPDATA"]) / "FlowDeck" / "audio-directory.txt"


def recording_directory():
    try:
        saved = Path(directory_config().read_text(encoding="utf8").strip())
        if saved.is_absolute():
            return saved
    except (OSError, UnicodeError):
        pass
    return Path.home() / "Documents" / "会议录音"


def set_recording_directory(directory):
    directory = Path(directory).resolve(strict=True)
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    config = directory_config()
    config.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=config.parent, delete=False, mode="w", encoding="utf8") as stream:
        pending = Path(stream.name)
        try:
            stream.write(str(directory))
            stream.close()
            pending.replace(config)
        finally:
            pending.unlink(missing_ok=True)
    return directory


def directory_settings(ui):
    from tkinter import filedialog

    ui.root.title("FlowDeck · 录音保存位置")
    ui.section.configure(text="FLOWDECK    /    录音")
    ui.page("录音保存位置")
    current = ui.label(str(recording_directory()))

    def choose():
        directory = recording_directory()
        directory = filedialog.askdirectory(
            parent=ui.root, initialdir=str(directory if directory.is_dir() else directory.parent),
            mustexist=True,
        )
        if not directory:
            return
        try:
            saved = set_recording_directory(directory)
        except OSError:
            ui.msg.set("无法保存录音目录设置。")
        else:
            current.configure(text=str(saved))
            ui.msg.set("下次录音使用此目录。")

    ui.recording_actions([("选择文件夹…", choose, True), ("关闭", ui.close, False)])


def save_recording(folder, tracks, status):
    """Publish one lossless file before releasing any captured WAV."""
    from video_record import encoder, HIDDEN

    recording = folder.parent / ("录音-" + folder.name + ".mka")
    pending = folder / "recording.mka"
    # Players generally decode only the first/default track. Keep all originals.
    tracks = sorted(tracks, key=lambda entry: not entry[0].stem.startswith("系统输出"))
    try:
        command = [encoder(), "-v", "error", "-nostdin", "-n"]
        for track, _ in tracks:
            command.extend(["-i", str(track)])
        mic = next((i for i, (p, _) in enumerate(tracks) if p.stem == "麦克风"), None)
        streams = [(f"{i}:a:0", p.stem) for i, (p, _) in enumerate(tracks)]
        if mic is not None and tracks[0][0].stem.startswith("系统输出"):
            # Never sum application tracks into loopback: it already includes them.
            # Reduce rumble and ease down quiet gaps without muting soft speech.
            # Only the playback mix is filtered, never the archived microphone.
            command.extend(["-filter_complex",
                            f"[{mic}:a:0]highpass=f=80,agate=threshold=0.008:range=0.32:"
                            "ratio=2:attack=3:release=220:knee=3[voice];"
                            "[0:a:0][voice]amix=inputs=2:duration=longest:"
                            "weights='1 2':normalize=0,alimiter=limit=0.95:level=0:latency=1[mix]"])
            streams.insert(0, ("[mix]", "会议混音（系统输出 + 麦克风）"))
        for index, (source, title) in enumerate(streams):
            command.extend(["-map", source, f"-metadata:s:a:{index}", f"title={title}",
                            f"-disposition:a:{index}", "default" if index == 0 else "0"])
        command.extend(["-c:a", "flac", "-compression_level", "3", str(pending)])
        subprocess.run(command, check=True, timeout=600, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN)
        if not pending.stat().st_size:
            raise OSError("Empty recording")
        pending.rename(recording)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            pass
        return False

    report = folder / "录音说明.txt"
    try:
        if status:
            report.rename(recording.with_suffix(".txt"))
        else:
            report.unlink(missing_ok=True)
        for track, _ in tracks:
            track.unlink()
        folder.rmdir()
    except OSError:
        # The final recording is already safe. Preserve any remaining files.
        pass
    return True


def tray_record(*, root=None):
    import sys
    root = recording_directory() if root is None else root
    root.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(dir=root,prefix=time.strftime('%Y%m%d-%H%M%S-')))
    stop=threading.Event()
    def watch():
        try:
            os.read(sys.stdin.fileno(),1)
        finally:
            stop.set()
    threading.Thread(target=watch,daemon=True).start()
    status=quick(folder,stop)
    tracks = available_wavs(folder)
    if tracks:
        if not save_recording(folder, tracks, status):
            status = 3
        # Only the short session name crosses the worker stdout pipe.
        print(folder.name,flush=True)
        return status
    return 1


def session_name(value):
    import re
    return re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-zA-Z0-9_]{8}",value) is not None


def available_wavs(folder):
    import wave
    tracks=[]
    for path in sorted(folder.glob("*.wav")):
        try:
            if not path.is_file() or path.resolve().parent!=folder.resolve():
                continue
            with wave.open(str(path),"rb") as stream:
                frames,rate=stream.getnframes(),stream.getframerate()
            if frames and rate:
                tracks.append((path,frames/rate))
        except (OSError,EOFError,wave.Error):
            continue
    return tracks


class WavePlayback:
    def __init__(self):
        self.alias=f"flowdeckwave{id(self):x}"
        self.opened=False

    def send(self, command):
        send=c.windll.winmm.mciSendStringW
        send.argtypes=(w.LPCWSTR,w.LPWSTR,w.UINT,w.HWND)
        send.restype=w.DWORD
        reply=c.create_unicode_buffer(64)
        code=send(command,reply,len(reply),None)
        if code:
            raise OSError(code,"Windows WAV playback failed")
        return reply.value

    def play(self, path):
        self.close()
        if '"' in str(path):
            raise OSError("Invalid WAV path")
        self.send(f'open "{path}" type waveaudio alias {self.alias}')
        self.opened=True
        try:
            self.send(f"play {self.alias}")
        except OSError:
            self.close()
            raise

    def playing(self):
        return self.opened and self.send(f"status {self.alias} mode").lower()=="playing"

    def close(self):
        if self.opened:
            self.send(f"close {self.alias}")
            self.opened=False


def recording_receipt(ui, request):
    from tkinter import ttk
    status,separator,name=request.partition(",")
    root=Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"Recordings"
    if not separator or status not in ("0","2") or not session_name(name):
        return
    folder=root/name
    try:
        if not folder.is_dir() or folder.resolve().parent!=root.resolve():
            return
    except OSError:
        return
    tracks=available_wavs(folder)
    ui.root.title("FlowDeck · 录音")
    ui.section.configure(text="FLOWDECK    /    WAV")
    ui.page("录音已保存")
    ui.label(f"{len(tracks)} 条音轨  ·  {name[:8]}  {name[9:11]}:{name[11:13]}:{name[13:15]}")
    picker=ttk.Combobox(ui.main,state="readonly",width=26,
                       values=[f"{path.stem}  ·  {duration:.1f} 秒" for path,duration in tracks])
    if tracks:
        picker.current(next((i for i,(p,_) in enumerate(tracks) if p.stem.startswith("系统输出")),0))
        picker.pack(fill="x",pady=(3,0))

    def selected_track(action):
        index=picker.current()
        if index>=0:
            action(tracks[index][0])

    player=WavePlayback()
    timer=None

    def stop(*_, destroyed=False):
        nonlocal timer
        if timer is not None:
            ui.root.after_cancel(timer)
            timer=None
        try:
            player.close()
        except OSError:
            if not destroyed:
                ui.msg.set("无法停止音轨，请关闭录音结果窗口。")
        else:
            if not destroyed:
                play_button.configure(text="播放")

    def check_playback():
        nonlocal timer
        timer=None
        try:
            if player.playing():
                timer=ui.root.after(200,check_playback)
                return
        except OSError:
            ui.msg.set("试听中断，可从文件夹打开 WAV。")
        stop()

    def play_track():
        nonlocal timer
        if player.opened:
            stop()
            return
        index=picker.current()
        if index<0:
            return
        path=tracks[index][0]
        if not ui.recording_exists(path):
            return
        try:
            player.play(path)
        except OSError:
            ui.msg.set("无法试听此音轨，可从文件夹打开 WAV。")
            return
        ui.msg.set("")
        play_button.configure(text="停止")
        timer=ui.root.after(200,check_playback)

    actions=[]
    if tracks:
        actions.append(("播放",play_track,True))
    actions.append(("打开文件夹",lambda:ui.open_recording(folder,directory=True),False))
    if tracks:
        actions.append(("外部编辑",lambda:selected_track(ui.edit_recording),False))
    actions.append(("关闭",ui.close,False))
    ui.recording_actions(actions)
    if tracks:
        play_button=ui.buttons[0]
        picker.bind("<<ComboboxSelected>>",stop)
        picker.bind("<Destroy>",lambda event:stop(destroyed=True) if event.widget is picker else None)
    if status=="2":
        ui.msg.set("部分音轨不可用，详情见目录中的录音说明。")


if __name__ == '__main__':
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    if sys.argv[1:]==['--quick'] and not sys.stdin.isatty():
        raise SystemExit(tray_record())
    raise SystemExit('请从 FlowDeck 动作盘启动录音。')
