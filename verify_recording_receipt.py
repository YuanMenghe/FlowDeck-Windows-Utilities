"""Verify packaged MP4 Stop and Save on an isolated Windows desktop."""
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import traceback
import uuid


def require_desktop(expected):
    user = ctypes.windll.user32
    user.GetThreadDesktop.restype = ctypes.c_void_p
    desk = user.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
    name = ctypes.create_unicode_buffer(128)
    size = ctypes.c_ulong()
    assert user.GetUserObjectInformationW(ctypes.c_void_p(desk), 2, name, ctypes.sizeof(name), ctypes.byref(size))
    assert expected.startswith("FlowDeckRecordReceipt") and name.value == expected


def target(desktop, ready):
    require_desktop(desktop)
    import tkinter as tk
    root = tk.Tk()
    root.title("FlowDeck synthetic red target")
    root.geometry("320x220+70+75")
    root.configure(background="#db241b")
    root.update()
    ready.touch()
    root.mainloop()


def descendants(root):
    yield root
    for child in root.winfo_children():
        yield from descendants(child)


def find(root, kind, text=None):
    return next((widget for widget in descendants(root)
                 if isinstance(widget, kind) and (text is None or widget.cget("text") == text)), None)


def wait(root, predicate, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        if predicate():
            return
        time.sleep(.02)
    raise TimeoutError("Timed out waiting for recording UI")


def exercise(package, work, desktop, gif_host=None):
    require_desktop(desktop)
    sys.path.insert(0, str(package / "src"))
    from tkinter import ttk, filedialog, TclError
    from contextlib import suppress
    from unittest.mock import patch
    from PIL import Image, ImageSequence
    import notes_ui
    import video_record

    if gif_host:
        prepare_gif(gif_host, work, desktop)
    ready = work / "target-ready"
    target_proc = subprocess.Popen([sys.executable, "-I", "-B", __file__, "--target", desktop, str(ready)])
    checks = []
    editor = work / "外部 编辑器.exe"
    receipt = editor.with_suffix(".txt")

    def deliver(ui, output, *, local_playback=False):
        assert [b.cget("text") for b in ui.buttons] == ["播放", "打开文件夹", "外部编辑", "关闭"]
        with patch.object(os,"startfile") as shell:
            if not local_playback:
                ui.buttons[0].invoke()
            ui.buttons[1].invoke()
            ui.buttons[2].invoke()
            expected=[(str(output.parent),),(str(output),"openas")]
            if not local_playback:
                expected.insert(0,(str(output),))
            assert [call.args for call in shell.call_args_list]==expected
        receipt.unlink(missing_ok=True)
        with patch.object(os, "startfile", side_effect=OSError("picker unavailable")), \
             patch.object(filedialog, "askopenfilename", return_value=str(editor)):
            ui.buttons[2].invoke()
        wait(ui.root, lambda: receipt.is_file() and receipt.stat().st_size, 5)
        assert Path(receipt.read_text(encoding="utf-8")) == output
        missing=output.with_suffix(".held")
        output.rename(missing)
        try:
            with patch.object(os,"startfile") as shell:
                ui.buttons[0].invoke()
                shell.assert_not_called()
                assert "找不到录制文件" in ui.msg.get()
        finally:
            missing.rename(output)
        return dict(directory_reaches_shell=True,playback_reaches_shell=not local_playback,
                    external_editor_received_file=True,missing_file_refused=True)

    try:
        app_fixture = work / "audio-players"
        cases = [(30, False), (60, False)]
        if app_fixture.is_dir():
            sys.path.append(str(Path(__file__).resolve().parent))
            cases.append((60, True))
        for fps, with_audio in cases:
            folder = work / (f"录制 {fps}" + (" 指定应用" if with_audio else ""))
            os.environ["FLOWDECK_RECORDINGS_DIR"] = str(folder)
            ui = notes_ui.Window()
            try:
                wait(ui.root, ready.is_file, 6)
                video_record.present(ui, "0,0,320,220")
                ui.root.deiconify()
                ui.root.update()
                find(ui.root, ttk.Radiobutton, "跟随窗口").invoke()
                picker = find(ui.root, ttk.Combobox)
                picker.tk.call("eval", picker.cget("postcommand"))
                picker.set(next(label for label in picker.cget("values") if "synthetic red target" in label))
                picker.event_generate("<<ComboboxSelected>>")
                find(ui.root, ttk.Radiobutton, f"{fps} FPS").invoke()
                if with_audio:
                    record_test_application(ui, app_fixture, video_record)
                else:
                    find(ui.root, ttk.Button, "开始录制").invoke()
                    assert ui.busy, ui.msg.get()
                    finish_at = time.monotonic() + 1.1
                    wait(ui.root, lambda: time.monotonic() >= finish_at, 3)
                    assert ui.busy, ui.msg.get()
                    find(ui.root, ttk.Button, "停止并保存").invoke()
                    wait(ui.root, lambda: not ui.busy, 18)
                files = list(folder.iterdir())
                assert len(files) == 1 and files[0].suffix == ".mp4", (files, ui.msg.get())
                output = files[0]
                video = subprocess.run(
                    [video_record.encoder(), "-hide_banner", "-i", output, "-an", "-vf", "crop=2:2",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                    capture_output=True, check=True, timeout=20,
                )
                info = video.stderr.decode("utf-8", "replace").split("Stream mapping:")[0]
                assert re.search(rf"\b{fps}(?:\.0+)? fps\b", info), info
                audio_signature = "Audio: aac" if with_audio else "Audio:"
                assert (audio_signature in info) == with_audio, info
                pixels = video.stdout
                assert len(pixels) % 12 == 0 and len(pixels) // 12 >= fps // 4
                assert all(r > 150 and g < 85 and b < 85 for r, g, b in zip(pixels[::3], pixels[1::3], pixels[2::3]))
                check = dict(format="MP4", fps=fps, frames=len(pixels) // 12,
                             **deliver(ui,output))
                if with_audio:
                    check["application_audio"] = measure_application_audio(video_record.encoder(), output)
                checks.append(check)
            finally:
                ui.root.destroy()
    finally:
        target_proc.terminate()
        target_proc.wait(timeout=8)
    gif_request = work / "gif-fixture" / "gif-receipt-path.txt"
    if gif_request.is_file():
        output = Path(gif_request.read_text(encoding="utf-8"))
        with Image.open(output) as image:
            assert image.format == "GIF" and image.size == (64, 48)
            frames = [frame.convert("RGB").getcolors() for frame in ImageSequence.Iterator(image)]
            assert frames == [[(64*48, (255, 0, 0))], [(64*48, (0, 255, 0))]], frames
        ui = notes_ui.Window()
        try:
            ui.start("recorded="+str(output))
            checks.append(dict(format="GIF", frames=len(frames), input="synthetic",
                               **deliver(ui,output)))
        finally:
            ui.root.destroy()
    # The real Windows playback device receives synthetic silence only.
    import wave
    import app_audio
    session="20261217-221500-test_wav"
    folder=Path(os.environ["LOCALAPPDATA"])/"FlowDeck"/"Recordings"/session
    folder.mkdir(parents=True)
    system,selected=(folder/f"{name}.wav" for name in ("系统输出","位置 测试"))
    for path in (system,selected):
        with wave.open(str(path),"wb") as sample:
            sample.setparams((1,2,44100,0,"NONE",""))
            sample.writeframes(bytes(88200))
    ui=notes_ui.Window()
    player=app_audio.WavePlayback()
    try:
        with patch.object(app_audio,"WavePlayback",return_value=player):
            app_audio.recording_receipt(ui,"0,"+session)
        with patch.object(player,"play",wraps=player.play) as play:
            ui.buttons[0].invoke()
            play.assert_called_once_with(system)
            assert player.playing()
        tracks=find(ui.root,ttk.Combobox)
        tracks.set(next(label for label in tracks.cget("values") if label.startswith(selected.stem)))
        tracks.event_generate("<<ComboboxSelected>>")
        assert not player.opened and ui.buttons[0].cget("text")=="播放"
        with patch.object(player,"play",wraps=player.play) as play:
            ui.buttons[0].invoke()
            play.assert_called_once_with(selected)
            assert player.playing()
            player.send(f"set {player.alias} time format milliseconds")
            wait(ui.root, lambda:int(player.send(f"status {player.alias} position"))>0,1)
        ui.buttons[0].invoke()
        assert not player.opened and ui.buttons[0].cget("text")=="播放"
        ui.buttons[0].invoke()
        wait(ui.root, lambda:not player.opened,3)
        assert ui.buttons[0].cget("text")=="播放"
        checks.append(dict(format="WAV",tracks=2,selected_track=selected.stem,
                           native_playback=True,automatic_stop=True,
                           **deliver(ui,selected,local_playback=True)))
        ui.buttons[0].invoke()
        assert player.playing()
        ui.close()
        assert not player.opened
    finally:
        with suppress(TclError):
            ui.root.destroy()
        player.close()
    return checks


def record_test_application(ui, fixture, video_record):
    from contextlib import ExitStack
    from tkinter import ttk
    from unittest.mock import patch
    import app_audio
    from verify_audio_isolation import launch

    with ExitStack() as stack:
        players = launch(stack, fixture, visible=True)
        sources = [app_audio.identify(process.pid) for process in players]
        assert all(Path(source.image).parent == fixture for source in sources)
        find(ui.root, ttk.Radiobutton, "录声音").invoke()
        find(ui.root, ttk.Radiobutton, "指定应用").invoke()
        ui.root.update()
        picker = next(widget for widget in descendants(ui.root)
                      if isinstance(widget, ttk.Combobox) and widget.get() == "请选择要录制的应用")
        picker.tk.call("eval", picker.cget("postcommand"))
        label = f"{sources[0].name} · {sources[0].pid}"
        assert label in picker.cget("values")
        picker.set(label)
        assert find(ui.root, ttk.Checkbutton, "加麦克风").instate(["!selected"])

        original_record = video_record.record
        def safe_sources(stack, folder, system, mic, **kwargs):
            assert not system and not mic
            return []

        def guarded_record(box, target, system, mic, stop, discard, *, app, **options):
            assert not system and not mic and app == sources[0]
            return original_record(box, target, system, mic, stop, discard,
                                   app=app, sources=safe_sources, **options)

        with patch.object(video_record, "record", side_effect=guarded_record):
            find(ui.root, ttk.Button, "开始录制").invoke()
            assert ui.busy, ui.msg.get()
            ready_at = time.monotonic() + .65
            wait(ui.root, lambda: time.monotonic() >= ready_at, 2)
            assert ui.busy, ui.msg.get()
            for child in players:
                child.stdin.write(b"start\n")
                child.stdin.flush()
            deadline = time.monotonic() + 2
            while not set(sources).issubset(set(app_audio.active_apps())):
                assert time.monotonic() < deadline, "Both test players must actually be sounding"
                ui.root.update()
                time.sleep(.05)
            finish_at = time.monotonic() + 3.0
            wait(ui.root, lambda: time.monotonic() >= finish_at, 4)
            assert ui.busy, ui.msg.get()
            find(ui.root, ttk.Button, "停止并保存").invoke()
            wait(ui.root, lambda: not ui.busy, 18)


def measure_application_audio(encoder, path):
    from array import array
    from math import log10
    from verify_audio_isolation import FREQ, RATE, magnitude

    audio = subprocess.check_output(
        [encoder, "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1",
         "-ar", str(RATE), "-f", "s16le", "pipe:1"], timeout=15,
    )
    samples = array("h", audio)
    width = RATE // 10
    scores = []
    for start in range(0, len(samples)-width+1, width):
        window = samples[start:start+width]
        requested = magnitude(window, FREQ[0])
        if requested >= 4:
            other = magnitude(window, FREQ[1])
            scores.append(20 * log10(requested / max(.0001, other)))
    interior = scores[1:-1]
    assert len(interior) >= 20 and min(interior) >= 25, scores
    return dict(analyzed_ms=len(interior)*100, separation_db=round(min(interior),2),
                both_test_players_active=True, mic=False, system_mix=False)


def prepare_gif(host, work, desktop):
    folder=work/"gif-fixture"
    folder.mkdir()
    output=folder/"保存"
    native=subprocess.run([host,"--ignored","--exact","motion::tests::gif_save_on_private_desktop"],
                          cwd=folder,creationflags=subprocess.CREATE_NO_WINDOW,
                          env=dict(os.environ,FD_GIF_SAVE_DIR=str(output),FD_PANEL_DESKTOP=desktop,
                                   LOCALAPPDATA=str(folder),APPDATA=str(folder)),
                          timeout=20,capture_output=True)
    if native.returncode or b"1 passed" not in native.stdout:
        raise RuntimeError(native.stdout.decode("utf-8","replace")+native.stderr.decode("utf-8","replace"))
    [saved]=output.iterdir()
    assert saved.suffix==".gif"
    assert Path((folder/"gif-receipt-path.txt").read_text("utf-8"))==saved


def verify(package, report, gif_host=None, live_app_audio=False):
    import win32api
    import win32con
    import win32event
    import win32job
    import win32process
    import win32service

    prefix = "FlowDeckRecordReceipt"
    name = (prefix + uuid.uuid4().hex)[:40]
    desktop = win32service.CreateDesktop(name, 0, 0x1ff, None)
    try:
        with tempfile.TemporaryDirectory(prefix="flowdeck-receipt-") as tmp:
            work = Path(tmp)
            source = work / "receiver.rs"
            source.write_text("""
fn main() {
    let path = std::env::args().nth(1).unwrap();
    assert!(std::path::Path::new(&path).is_file());
    let receipt = std::env::current_exe().unwrap().with_extension("txt");
    std::fs::write(receipt, path).unwrap();
}
""", encoding="utf-8")
            subprocess.run(["rustc", source, "-o", work / "外部 编辑器.exe"], check=True, timeout=20)
            if live_app_audio:
                from verify_audio_isolation import compile_player
                fixture = work / "audio-players"
                fixture.mkdir()
                compile_player(fixture)
            runtime = package / "runtime" / "python.exe"
            args = [str(runtime), "-I", "-B", str(Path(__file__).resolve()),
                    "--worker", str(package), str(work), name]
            if gif_host:
                args.append(str(gif_host))
            startup = win32process.STARTUPINFO()
            startup.lpDesktop = name
            job = win32job.CreateJobObject(None, name)
            limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
            proc, thread, _, _ = win32process.CreateProcess(
                str(runtime), subprocess.list2cmdline(args), None, None, False,
                0x08000000 | win32con.CREATE_SUSPENDED,
                dict(os.environ, LOCALAPPDATA=tmp, APPDATA=tmp), tmp, startup,
            )
            try:
                win32job.AssignProcessToJobObject(job, proc)
                win32process.ResumeThread(thread)
                if win32event.WaitForSingleObject(proc, 55000 if live_app_audio else 40000) != 0:
                    raise TimeoutError((work / "stack").read_text(encoding="utf-8"))
                if win32process.GetExitCodeProcess(proc):
                    raise RuntimeError((work / "error").read_text(encoding="utf-8"))
            finally:
                if win32event.WaitForSingleObject(proc, 0) != 0:
                    win32process.TerminateProcess(proc, 1)
                    win32event.WaitForSingleObject(proc, 5000)
                thread.Close()
                proc.Close()
                win32api.CloseHandle(job)
            checks = json.loads((work / "result.json").read_text(encoding="utf-8"))
    finally:
        desktop.CloseDesktop()
    report.write_text(json.dumps({"private_desktop": True, "audio_recorded": live_app_audio, "results": checks},
                                 indent=2) + "\n", encoding="utf-8")
    print(checks)


if __name__ == "__main__":
    if sys.argv[1] == "--target":
        target(sys.argv[2], Path(sys.argv[3]))
    elif sys.argv[1] == "--worker":
        import faulthandler
        work = Path(sys.argv[3])
        try:
            with (work / "stack").open("w", encoding="utf-8") as stack:
                faulthandler.dump_traceback_later(15, file=stack)
                try:
                    checks = exercise(Path(sys.argv[2]), work, sys.argv[4],
                                      Path(sys.argv[5]) if len(sys.argv)>5 else None)
                finally:
                    faulthandler.cancel_dump_traceback_later()
            (work / "result.json").write_text(json.dumps(checks), encoding="utf-8")
        except Exception:
            (work / "error").write_text(traceback.format_exc(), encoding="utf-8")
            raise
    else:
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument("package", type=Path)
        parser.add_argument("report", type=Path)
        parser.add_argument("gif_host", type=Path, nargs="?")
        parser.add_argument("--live-app-audio", action="store_true")
        args = parser.parse_args()
        verify(args.package.resolve(strict=True), args.report,
               args.gif_host.resolve(strict=True) if args.gif_host else None,
               live_app_audio=args.live_app_audio)
