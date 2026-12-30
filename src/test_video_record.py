import gc
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import wave
from array import array
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
import video_record as video


def descendants(root):
    for child in root.winfo_children():
        yield child
        yield from descendants(child)


class Video(unittest.TestCase):
    def setUp(self):
        # Collect any Tk callback cycles on the GUI thread before the next
        # recording worker can trigger Python's cyclic collector.
        self.addCleanup(gc.collect)

    def compact_result(self, root):
        old=root.tk.call("tk","scaling")
        self.addCleanup(root.tk.call,"tk","scaling",old)
        root.tk.call("tk","scaling",2.66)
        root.geometry("330x350+30000+30000")

    def assert_result_controls_fit(self, ui):
        ui.root.update()
        self.assertGreater(len({button.winfo_rooty() for button in ui.buttons}),1)
        for button in ui.buttons:
            self.assertTrue(button.winfo_ismapped(),button.cget("text"))
            right=button.winfo_rootx()-ui.root.winfo_rootx()+button.winfo_width()
            bottom=button.winfo_rooty()-ui.root.winfo_rooty()+button.winfo_height()
            self.assertLessEqual(right,ui.root.winfo_width())
            self.assertLessEqual(bottom,ui.root.winfo_height())
            self.assertGreaterEqual(button.winfo_width(),button.winfo_reqwidth())

    def test_compact_setup_expands_only_selected_inputs(self):
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.geometry("440x420+30000+30000")
        with (
            patch.object(video,"screen_at",return_value=("DISPLAY2",(-1920,0,0,1080),123)),
            patch.object(video,"components",return_value=(Path("ffmpeg.exe"),True)),
            patch("doctor_ui.missing_application_audio",return_value=False),
        ):
            ui.start("video=-400,40,320,180")
        def text_widget(name,kind):
            return next(w for w in descendants(ui.main) if w.winfo_class()==kind and w.cget("text")==name)
        window,app=tuple(w for w in descendants(ui.main) if w.winfo_class()=="TCombobox")
        self.assertFalse(window.master.winfo_manager())
        self.assertFalse(app.master.winfo_manager())
        text_widget("跟随窗口","TRadiobutton").invoke()
        text_widget("录声音","TRadiobutton").invoke()
        text_widget("指定应用","TRadiobutton").invoke()
        ui.root.update()
        for widget in (window,app,*ui.buttons):
            self.assertTrue(widget.winfo_ismapped(),str(widget))
            x=widget.winfo_rootx()-ui.root.winfo_rootx()
            y=widget.winfo_rooty()-ui.root.winfo_rooty()
            self.assertLessEqual(x+widget.winfo_width(),440)
            self.assertLessEqual(y+widget.winfo_height(),420)
        system=text_widget("系统声音","TRadiobutton")
        system.invoke()
        self.assertFalse(app.master.winfo_manager())
        text_widget("指定应用","TRadiobutton").invoke()
        self.assertNotIn("selected",system.state())
        text_widget("静音","TRadiobutton").invoke()
        self.assertFalse(app.master.winfo_manager())
        self.assertFalse(system.master.winfo_manager())

    def test_short_work_area_keeps_recording_buttons_visible(self):
        import notes_ui
        ui = notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        original_scaling = ui.root.tk.call("tk", "scaling")
        self.addCleanup(ui.root.tk.call, "tk", "scaling", original_scaling)
        ui.root.tk.call("tk", "scaling", 2.66)
        ui.root.geometry("+30000+30000")
        with (
            patch.object(video, "recording_work_size", return_value=(650, 384)),
            patch.object(video, "components", return_value=(Path("ffmpeg.exe"), True)),
            patch("doctor_ui.missing_application_audio", return_value=False),
        ):
            ui.start("video=0,0,320,180")
            for label in ("跟随窗口", "录声音", "指定应用"):
                next(w for w in descendants(ui.main) if w.winfo_class()=="TRadiobutton"
                     and w.cget("text")==label).invoke()
            ui.root.update()
            canvas = next(w for w in descendants(ui.main) if w.winfo_class()=="Canvas")
            scrollbar = next(w for w in descendants(ui.main) if w.winfo_class()=="TScrollbar")
            self.assertTrue(scrollbar.winfo_ismapped())
            self.assertLess(canvas.yview()[1], 1)
            for button in ui.buttons:
                bottom = button.winfo_rooty() + button.winfo_height()
                right = button.winfo_rootx() + button.winfo_width()
                self.assertTrue(button.winfo_ismapped())
                self.assertLessEqual(bottom - ui.root.winfo_rooty(), ui.root.winfo_height())
                self.assertLessEqual(right - ui.root.winfo_rootx(), ui.root.winfo_width())
            canvas.yview_moveto(1)
            ui.root.update()
            self.assertEqual(canvas.yview()[1], 1)

    def test_recording_refuses_unverified_panel_exclusion_and_restores_visibility(self):
        import notes_ui

        ui = notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.geometry("+30000+30000")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(video,"components",return_value=(Path("ffmpeg.exe"),False)),
            patch.dict(video.os.environ,{"FLOWDECK_RECORDINGS_DIR":folder}),
            patch.object(video,"record") as record,
        ):
            ui.start("video=0,0,320,180")
            ui.root.update()
            self.assertTrue(ui.root.winfo_ismapped())
            hwnd = int(ui.root.frame(),0)
            user = Mock()
            for applied, confirmed, expected in (
                (False,False,[(hwnd,0x11)]),
                (True,False,[(hwnd,0x11),(hwnd,0)]),
                (True,True,[(hwnd,0x11),(hwnd,0)]),
            ):
                user.reset_mock()
                user.SetWindowDisplayAffinity.return_value = applied
                # A successful read can still report an affinity different from 0x11.
                user.GetWindowDisplayAffinity.return_value = confirmed
                with patch.object(video,"_window_api",return_value=(user,None)):
                    ui.buttons[0].invoke()
                self.assertEqual([call.args for call in user.SetWindowDisplayAffinity.call_args_list],expected)
                record.assert_not_called()
                self.assertFalse(ui.busy)
                self.assertIn("系统无法隐藏录制面板",ui.msg.get())
            def read_affinity(_hwnd, output):
                output._obj.value = 0x11
                return True
            user.reset_mock()
            user.GetWindowDisplayAffinity.side_effect = read_affinity
            with (
                patch.object(video,"_window_api",return_value=(user,None)),
                patch.object(video.ctypes.windll.dwmapi,"DwmFlush",side_effect=(0,-1)) as flush,
            ):
                ui.buttons[0].invoke()
            self.assertEqual(flush.call_count,2)
            self.assertEqual([call.args for call in user.SetWindowDisplayAffinity.call_args_list],
                             [(hwnd,0x11),(hwnd,0)])
            record.assert_not_called()
            self.assertFalse(ui.busy)

    def test_cancel_while_recording_panel_is_being_excluded(self):
        import notes_ui

        ui = notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.geometry("+30000+30000")
        user = Mock()
        def read_affinity(_hwnd, output):
            output._obj.value = 0x11
            return True
        user.GetWindowDisplayAffinity.side_effect = read_affinity
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(video,"components",return_value=(Path("ffmpeg.exe"),False)),
            patch.dict(video.os.environ,{"FLOWDECK_RECORDINGS_DIR":folder}),
            patch.object(video,"_window_api",return_value=(user,None)),
            patch.object(video.ctypes.windll.dwmapi,"DwmFlush",return_value=0),
            patch.object(video,"record") as record,
        ):
            ui.start("video=0,0,320,180")
            ui.root.update()
            hwnd = int(ui.root.frame(),0)
            ui.buttons[0].invoke()
            self.assertTrue(ui.busy)
            ui.buttons[2].invoke()
            deadline = time.monotonic()+2
            while ui.busy and time.monotonic()<deadline:
                ui.root.update()
                time.sleep(.01)
            self.assertFalse(ui.busy)
            self.assertEqual(ui.msg.get(),"已取消")
            record.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()),[])
            self.assertEqual([call.args for call in user.SetWindowDisplayAffinity.call_args_list],
                             [(hwnd,0x11),(hwnd,0)])

    def test_recording_start_respects_audio_mode(self):
        import app_audio
        import notes_ui

        with tempfile.TemporaryDirectory() as tmp:
            app = app_audio.Source(1234, 100, "Test player")
            for mode, expected in (
                ("静音", (False, False, None)),
                ("系统声音", (True, True, None)),
                ("指定应用", (False, True, app)),
                ("仅麦克风", (False, True, None)),
            ):
                with self.subTest(mode=mode):
                    ui = notes_ui.Window()
                    ui.root.withdraw()
                    ready = threading.Event()
                    try:
                        with (
                            patch.dict(video.os.environ, FLOWDECK_RECORDINGS_DIR=tmp),
                            patch.object(video, "components", return_value=(Path("ffmpeg.exe"), True)),
                            patch("doctor_ui.missing_application_audio", return_value=False),
                            patch.object(app_audio, "choices", return_value=[app]) as choices,
                            patch.object(video, "record", side_effect=lambda *_, **__: ready.set()) as record,
                        ):
                            ui.start("video=0,0,320,180")
                            def select(label):
                                return next(w for w in descendants(ui.main)
                                            if w.winfo_class() in ("TRadiobutton", "TCheckbutton")
                                            and w.cget("text")==label)
                            select("录声音").invoke()
                            select("加麦克风").invoke()
                            select("指定应用").invoke()
                            picker = next(w for w in descendants(ui.main)
                                          if w.winfo_class()=="TCombobox"
                                          and w.get()=="请选择要录制的应用")
                            post = picker.cget("postcommand")
                            picker.tk.call(post)
                            picker.current(1)
                            choices.return_value = [app_audio.Source(app.pid, 200, app.name)]
                            picker.tk.call(post)
                            self.assertEqual(picker.current(), 0)
                            choices.return_value = [app]
                            picker.tk.call(post)
                            picker.current(1)
                            select(mode).invoke()
                            ui.buttons[0].invoke()
                            self.assertTrue(ready.wait(3))
                            args, kwargs = record.call_args
                            self.assertEqual((*args[2:4], kwargs["app"]), expected)
                    finally:
                        ui.root.destroy()

    def test_mouse_press_between_frames_uses_event_coordinates(self):
        import ctypes
        from ctypes import wintypes
        frame=Image.new("RGB",(120,96),"white")
        effect=video.PointerEffects(False,True,False)
        events=video.MouseClicks()
        effect.press_events=events
        events.events.extend([(-490,100,.98),(-550,112,.99),(-450,122,1.01)])
        def get_cursor(ptr):
            point=ctypes.cast(ptr,ctypes.POINTER(wintypes.POINT)).contents
            point.x,point.y=-410,150
            return True
        user=SimpleNamespace(GetCursorPos=get_cursor)
        with patch.object(video,"_window_api",return_value=(user,None)), patch.object(video.time,"monotonic",return_value=1.016):
            image=effect.apply(frame.copy(),(-500,90,-380,186),None)
        self.assertEqual(effect.hit,(50,32,1.01))
        red,green,blue=image.getpixel((59,32))
        self.assertLess(red,green)
        self.assertLess(green,blue)
        self.assertEqual(image.getpixel((90,60)),(255,255,255))
        self.assertEqual(events.drain(),[])

    def test_recording_panel_does_not_add_pointer_or_click_effects(self):
        import ctypes
        from ctypes import wintypes

        frame = Image.new("RGB", (120, 96), "white")
        panel, child, other = 10, 20, 30
        hit = child

        def get_cursor(ptr):
            point = ctypes.cast(ptr, ctypes.POINTER(wintypes.POINT)).contents
            point.x, point.y = -450, 122
            return True

        user = SimpleNamespace(
            GetCursorPos=get_cursor,
            WindowFromPoint=lambda point: hit,
            GetAncestor=lambda hwnd, flag: panel if hwnd == child else other,
        )
        effects = video.PointerEffects(True, True, True, panel=panel)
        effects.press_events = video.MouseClicks(panel)
        point = wintypes.POINT(-450, 122)
        box = (-500, 90, -380, 186)
        with patch.object(video, "_window_api", return_value=(user, None)), \
                patch.object(video.time, "monotonic", return_value=1.016):
            effects.press_events.note_press(user, point, 1.0)
            shaded = effects.apply(frame.copy(), box, None)
            self.assertEqual(shaded.tobytes(), frame.tobytes())
            self.assertIsNone(effects.hit)

            # The same coordinates are valid once another window is on top.
            hit = other
            effects.press_events.note_press(user, point, 1.0)
            self.assertNotEqual(effects.apply(frame.copy(), box, None).tobytes(), frame.tobytes())
            self.assertEqual(effects.hit, (50, 32, 1.0))

    def test_follow_window_pointer_uses_fitted_bounds_and_ignores_cover(self):
        import ctypes
        from ctypes import wintypes

        target,child,cover = 10,20,30
        hit = child
        bounds = (-500,90,-340,250)
        point = (-460,170)

        def cursor(ptr):
            result = ctypes.cast(ptr,ctypes.POINTER(wintypes.POINT)).contents
            result.x,result.y = point
            return True

        def window_rect(hwnd,ptr):
            result = ctypes.cast(ptr,ctypes.POINTER(wintypes.RECT)).contents
            result.left,result.top,result.right,result.bottom = bounds
            return True

        user = SimpleNamespace(GetCursorPos=cursor,GetWindowRect=window_rect,
                               WindowFromPoint=lambda _:hit,
                               GetAncestor=lambda hwnd,_:target if hwnd==child else cover)
        size = (320,180)
        box = (0,0,*size)
        identity = (target,42,12,'Fixture')
        effects = video.PointerEffects(True,True,True)
        effects.press_events = video.MouseClicks(None)

        with patch.object(video,'_window_api',return_value=(user,None)), \
             patch.object(video.time,'monotonic',return_value=1.02):
            effects.press_events.events.append((*point,1.0))
            self.assertEqual(effects.sample(size,box,identity)[:2],(115,90))
            self.assertEqual(effects.hit,(115,90,1.0))

            bounds = (-650,130,-170,250)
            point = (-250,190)
            effects.press_events.events.append((*point,1.01))
            self.assertEqual(effects.sample(size,box,identity)[:2],(266,90))
            self.assertEqual(effects.hit,(266,90,1.01))

            hit = cover
            effects.hit = None
            effects.press_events.events.append((*point,1.01))
            frame = Image.new('RGB',size,'white')
            self.assertEqual(effects.apply(frame.copy(),box,identity).tobytes(),frame.tobytes())
            self.assertIsNone(effects.hit)

    def test_audio_receipt_lists_tracks_and_opens_chosen_wav(self):
        import os
        import app_audio
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        self.compact_result(ui.root)
        ui.root.withdraw()
        session="20261226-150701-abcd1234"
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,LOCALAPPDATA=tmp):
            folder=Path(tmp)/"FlowDeck"/"Recordings"/session
            folder.mkdir(parents=True)
            for name in ("系统输出（含提示音和应用）","麦克风"):
                with wave.open(str(folder/(name+".wav")),"wb") as stream:
                    stream.setparams((1,2,8000,0,"NONE",""))
                    stream.writeframes(bytes(8000))
            (folder/"invalid.wav").write_bytes(b"not a wave")
            with (
                patch.object(app_audio.os,"startfile") as execute,
                patch.object(app_audio,"WavePlayback") as playback,
            ):
                player=playback.return_value
                player.opened=False
                ui.start(f"recorded_audio=2,{session}")
                ui.root.deiconify()
                self.assert_result_controls_fit(ui)
                self.assertIn("部分音轨",ui.msg.get())
                picker=next(w for w in ui.main.winfo_children() if w.winfo_class()=="TCombobox")
                self.assertEqual(len(picker.cget("values")),2)
                self.assertTrue(picker.get().startswith("系统输出"))
                picker.current(next(i for i,name in enumerate(picker.cget("values")) if name.startswith("麦克风")))
                mic=str(folder/"麦克风.wav")
                ui.buttons[0].invoke()
                player.play.assert_called_once_with(Path(mic))
                self.assertEqual(ui.buttons[0].cget("text"),"停止")
                player.opened=True
                ui.buttons[0].invoke()
                player.close.assert_called_once()
                player.opened=False
                self.assertEqual(ui.buttons[0].cget("text"),"播放")
                for button in ui.buttons[1:3]:
                    button.invoke()
                self.assertEqual([call.args for call in execute.call_args_list],
                                 [(str(folder),),(mic,"openas")])
                self.assertFalse(app_audio.session_name("../outside"))
                program=Path(tmp)/"外部 编辑器.exe"
                program.touch()
                editor=str(program)
                execute.side_effect=OSError("no picker")
                with patch.object(notes_ui.filedialog,"askopenfilename",return_value=editor), \
                     patch.object(subprocess,"Popen") as launch:
                    ui.buttons[2].invoke()
                launch.assert_called_once_with([editor,mic],executable=editor)
                Path(mic).unlink()
                execute.reset_mock()
                player.play.reset_mock()
                ui.buttons[0].invoke()
                execute.assert_not_called()
                player.play.assert_not_called()
                self.assertIn("找不到录制文件",ui.msg.get())

    def test_mp4_start_respects_windows_recordings_folder(self):
        import os
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/"自定义视频"/"FlowDeck"
            invoked=threading.Event()
            with (
                patch.dict(os.environ,FLOWDECK_RECORDINGS_DIR=str(folder)),
                patch.object(video,"components",return_value=(Path("ffmpeg.exe"),True)),
                patch.object(video,"record",side_effect=lambda *_,**__:invoked.set()) as record,
            ):
                ui.start("video=0,0,320,180")
                ui.buttons[0].invoke()
                self.assertTrue(invoked.wait(3))
                self.assertTrue(folder.is_dir())
                target=record.call_args.args[1]
                self.assertEqual(target.parent,folder)
                self.assertEqual(target.suffix,".mp4")

    def test_native_copy_reads_only_the_selected_pixels(self):
        import ctypes
        import struct
        _,gdi=video._window_api()
        w,h=12,8
        data=bytes(channel for y in range(h) for x in range(w) for channel in (x,y,200,0))
        with ExitStack() as stack:
            dc=gdi.CreateCompatibleDC(None)
            self.assertTrue(dc)
            stack.callback(gdi.DeleteDC,dc)
            bits=ctypes.c_void_p()
            header=struct.pack("<IiiHH6I",40,w,-h,1,32,*([0]*6))
            bitmap=gdi.CreateDIBSection(dc,header,0,ctypes.byref(bits),None,0)
            self.assertTrue(bitmap and bits.value)
            stack.callback(gdi.DeleteObject,bitmap)
            old=gdi.SelectObject(dc,bitmap)
            self.assertTrue(old)
            stack.callback(gdi.SelectObject,dc,old)
            ctypes.memmove(bits,data,len(data))
            copy=video._region_copy((3,2,8,5),dc,stack)
            expected=Image.frombytes("RGB",(w,h),data,"raw","BGRX").crop((3,2,8,5))
            for _ in range(2):
                cropped=Image.frombytes("RGB",(5,3),copy(),"raw","BGRX")
                self.assertEqual(cropped.tobytes(),expected.tobytes())

    def test_raw_region_encodes_correct_color_and_size(self):
        stop=threading.Event()
        def read():
            stop.set()
            return bytes((20,50,220,0))*48*32
        try:
            encoder=video.encoder()
        except RuntimeError:
            self.skipTest("FFmpeg unavailable")
        with tempfile.TemporaryDirectory() as folder, patch.object(video,"desktop_reader",return_value=read):
            path=Path(folder)/"region.mp4"
            video.record((-301,10,-253,42),path,False,False,stop,threading.Event(),fps=60)
            raw=subprocess.check_output([encoder,"-v","error","-i",path,"-frames:v","1",
                "-f","rawvideo","-pix_fmt","rgb24","pipe:1"],creationflags=video.HIDDEN)
            self.assertEqual(len(raw),48*32*3)
            self.assertTrue(all(abs(got-wanted)<=6 for got,wanted in zip(raw[:3],(220,50,20))))

    def test_missing_components(self):
        import notes_ui
        for encoder, sound in ((None,True),(Path("ffmpeg.exe"),False),(Path("ffmpeg.exe"),True)):
            ui = notes_ui.Window()
            try:
                ui.root.withdraw()
                with patch.object(video,"components",return_value=(encoder,sound)):
                    ui.start("video=10,10,320,180")
                def children(widget):
                    for child in widget.winfo_children():
                        yield child
                        yield from children(child)
                audio = [w for w in children(ui.root) if w.winfo_class()=="TRadiobutton"
                         and w.cget("text") in ("系统声音","仅麦克风")]
                self.assertEqual(len(audio),2)
                self.assertEqual(ui.buttons[0].instate(["disabled"]),not encoder)
                for item in audio:
                    self.assertEqual(item.instate(["disabled"]),not (encoder and sound))
            finally:
                ui.root.destroy()

    def test_sharing_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(video.time, "sleep", side_effect=lambda delay: stream.close()) as retry:
                with video.recording_folder(tmp) as folder:
                    stream = (folder/"video.mp4").open("wb")
            self.assertEqual(retry.call_count, 1)
            self.assertFalse(folder.exists())

    @patch.object(video,"components",return_value=(Path("ffmpeg.exe"),True))
    def test_window_picker(self,_components):
        import notes_ui
        ui = notes_ui.Window()
        identity = (123, 456, 789, "Fixture")
        try:
            ui.root.withdraw()
            with patch.object(video,"window_choices",return_value={"Fixture":identity}) as choices, \
                 patch("tkinter.filedialog.asksaveasfilename",return_value="unit.mp4") as save, \
                 patch.object(video,"record") as call:
                ui.start("video=20,10,300,150")
                def children(w):
                    for child in w.winfo_children():
                        yield child
                        yield from children(child)
                widgets = list(children(ui.root))
                radio = next(w for w in widgets if w.winfo_class()=="TRadiobutton" and w.cget("text")=="跟随窗口")
                radio.invoke()
                ui.buttons[0].invoke()
                save.assert_not_called()
                choices.assert_not_called()
                picker = next(w for w in widgets if w.winfo_class()=="TCombobox" and w.get()=="请选择要录制的窗口")
                picker.tk.call(picker.cget("postcommand"))
                picker.current(0)
                called = threading.Event()
                call.side_effect = lambda *a,**kw: called.set()
                ui.buttons[0].invoke()
                self.assertTrue(called.wait(2))
                self.assertEqual(call.call_args.kwargs["window"], identity)
                self.assertIsNone(call.call_args.kwargs["screen"])
        finally:
            ui.root.destroy()

    def test_reused_handle(self):
        with patch.object(video, "window_info", return_value=((1,2,4,"Other"),(320,180))):
            with self.assertRaisesRegex(RuntimeError, "重新选择"):
                video.window_size((1,2,3,"Target"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg")
    def test_follow_window(self):
        import gc
        import tkinter as tk
        import ctypes
        import time
        gc.collect()  # Finalize earlier Tk variables on their owning thread.
        root = tk.Tk()
        root.overrideredirect(True)
        root.configure(bg="#de2020")
        root.geometry("320x180+20+30")
        cover = tk.Toplevel(root)
        cover.overrideredirect(True)
        cover.configure(bg="#2020de")
        cover.geometry("600x320+10+20")
        root.update()
        cover.lift()
        root.update()
        user = ctypes.WinDLL("user32")
        user.GetAncestor.restype = ctypes.c_void_p
        hwnd = user.GetAncestor(ctypes.c_void_p(root.winfo_id()), 2)
        identity, _ = video.window_info(hwnd)
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)/"follow.mp4"
            stop = threading.Event()
            reasons = []
            def run():
                try:
                    reasons.append(video.record((0,0,32,32), dest, False, False,
                                                stop, threading.Event(), grab=video.desktop, window=identity))
                except Exception as exc:
                    reasons.append(exc)
            worker = threading.Thread(target=run)
            captured = []
            render = video.window_frame
            def observe(*args):
                image = render(*args)
                captured.append(image.getpixel((image.width//2, image.height//2)))
                return image
            try:
                # A mapped Tk window may still have an unpainted backing surface
                # on the Windows runner. Require a real red frame before recording.
                deadline = time.monotonic() + 3
                while True:
                    root.update()
                    try:
                        probe = render(identity, (32, 32))
                    except RuntimeError as exc:
                        if "黑屏" not in str(exc) or time.monotonic() >= deadline:
                            raise
                    else:
                        if probe.getpixel((16, 16))[0] > 140:
                            break
                    if time.monotonic() >= deadline:
                        self.fail("The red recording fixture did not paint")
                    time.sleep(.02)
                with patch.object(video,"desktop",side_effect=AssertionError("desktop")), \
                     patch.object(video,"window_frame",side_effect=observe):
                    worker.start()
                    start = time.monotonic()
                    stage = 0
                    while worker.is_alive() and time.monotonic()-start < 15:
                        if stage==0 and sum(r>140 for r,g,b in captured)>=6:
                            root.geometry("280x200+180+70")
                            root.configure(bg="#20de20")
                            cover.lift()
                            stage = 1
                        if stage==1 and sum(g>140 for r,g,b in captured)>=6:
                            root.withdraw()
                            stage = 2
                        root.update()
                        time.sleep(.005)
                    self.assertFalse(worker.is_alive())
                    self.assertTrue(dest.exists(), reasons)
                    self.assertEqual(stage, 2, captured[:12])
                    self.assertIn("目标窗口", str(reasons), reasons)
                    raw = subprocess.check_output([video.encoder(), "-v","error","-i",dest,
                        "-vf","crop=16:16","-pix_fmt","rgb24","-f","rawvideo","-"],creationflags=video.HIDDEN)
                    frames = [tuple(raw[i:i+3]) for i in range(0,len(raw),16*16*3)]
                    self.assertGreater(len(frames), 5)
                    self.assertGreater(frames[0][0], 140, frames)
                    self.assertGreater(frames[-1][1], 110, frames)
                    self.assertTrue(all(b < 80 for r,g,b in frames), frames)
            finally:
                stop.set()
                root.destroy()
                if worker.ident is not None:
                    worker.join(4)

    def test_screen_change(self):
        bounds = (-1920, 0, 0, 1080)
        screen = ("DISPLAY2", bounds, 123)
        with patch.object(video, "screen_at", return_value=screen):
            video.check_screen(screen)
        for new in (None, ("DISPLAY1", bounds, 123), ("DISPLAY2", bounds, 124),
                    ("DISPLAY2", (-1280, 0, 0, 720), 123)):
            with patch.object(video, "screen_at", return_value=new):
                with self.assertRaisesRegex(RuntimeError, "显示器"):
                    video.check_screen(screen)

    def test_screen_changes_between_capture_and_encode(self):
        box=(-192,0,-128,48)
        screen=("DISPLAY2",box,123)
        active=screen
        frames=0

        def grab(_):
            nonlocal active,frames
            frames+=1
            if frames==2:
                active=None
            return Image.new("RGB",(64,48),"red" if active else "lime")

        with tempfile.TemporaryDirectory() as folder, patch.object(video,"screen_at",side_effect=lambda _:active):
            dest=Path(folder)/"partial.mp4"
            saved, notice=video.record(box,dest,False,False,threading.Event(),threading.Event(),grab=grab,screen=screen)
            self.assertEqual(saved, dest)
            self.assertIn("显示器",notice)
            raw=subprocess.check_output([video.encoder(),"-v","error","-i",dest,
                "-f","rawvideo","-pix_fmt","rgb24","pipe:1"],creationflags=video.HIDDEN)
            self.assertGreaterEqual(len(raw),64*48*3)
            self.assertEqual(len(raw)%(64*48*3),0)
            self.assertTrue(all(pixel>200 for pixel in raw[::3]))
            self.assertTrue(all(pixel<25 for pixel in raw[1::3]))

    def test_audio_mux_failure_preserves_encoded_video(self):
        stop=threading.Event()
        def grab(_):
            stop.set()
            return Image.new("RGB",(64,48),"red")
        def sources(stack, folder, system, mic, *, names):
            return [SimpleNamespace(stream=SimpleNamespace(start_stream=lambda:None),
                finish=lambda:None,path=folder/"track.wav")]
        with tempfile.TemporaryDirectory() as d, patch.object(video,"mix",
                side_effect=subprocess.CalledProcessError(1,"ffmpeg")):
            dest=Path(d)/"partial.mp4"
            saved, notice=video.record((0,0,64,48),dest,True,False,stop,threading.Event(),
                                grab=grab,sources=sources)
            self.assertEqual(saved, dest)
            self.assertIn("已保存无声视频",notice)
            raw=subprocess.check_output([video.encoder(),"-v","error","-i",dest,"-frames:v","1",
                "-f","rawvideo","-pix_fmt","rgb24","pipe:1"],creationflags=video.HIDDEN)
            self.assertEqual(len(raw),64*48*3)

    def test_recording_keeps_picture_and_other_track_if_wav_finalization_fails(self):
        stop=threading.Event()

        def grab(_):
            stop.set()
            return Image.new("RGB",(64,48),"red")

        def write_error():
            raise OSError("synthetic WAV write failure")

        def sources(stack, folder, system, mic, *, names):
            sound=SimpleNamespace(start_stream=lambda:None)
            if system:
                stack.callback(write_error)
                return [SimpleNamespace(stream=sound,finish=write_error,path=folder/"system.wav")]
            valid_path=folder/"microphone.wav"
            valid=stack.enter_context(wave.open(str(valid_path),"wb"))
            valid.setparams((1,2,8000,0,"NONE",""))
            valid.writeframesraw(bytes(3200))
            return [SimpleNamespace(stream=sound,finish=lambda:None,path=valid_path)]

        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)/"partial.mp4"
            saved,notice=video.record((0,0,64,48),dest,True,True,stop,threading.Event(),
                                     grab=grab,sources=sources)
            self.assertEqual(saved,dest)
            self.assertEqual(list(Path(folder).iterdir()),[dest])
            self.assertIn("系统声音写入失败",notice)
            self.assertIn("部分音轨未能正常写完",notice)
            subprocess.run([video.encoder(),"-v","error","-xerror","-i",dest,
                            "-map","0:v:0","-map","0:a:0","-f","null","-"],
                            check=True,timeout=20,creationflags=video.HIDDEN)

    def test_audio_startup_failure_keeps_video_and_available_mic(self):
        for failed in ("system_open", "system_start", "stale_application"):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as folder:
                stop = threading.Event()
                frames = 0
                released = Mock()

                def grab(_):
                    nonlocal frames
                    frames += 1
                    if frames == 8:
                        stop.set()
                    return Image.new("RGB",(64,48),"red")

                def unavailable():
                    raise OSError("synthetic device failure")

                def sources(stack, directory, system, mic, *, names):
                    self.assertEqual((system,mic), (not mic,mic))
                    self.assertEqual(names, ("system" if system else "microphone",))
                    path = directory / (names[0]+".wav")
                    if system:
                        stack.callback(released)
                        if failed == "system_open":
                            unavailable()
                        return [SimpleNamespace(stream=SimpleNamespace(start_stream=unavailable),path=path)]
                    output = stack.enter_context(wave.open(str(path),"wb"))
                    output.setparams((1,2,8000,0,"NONE",""))
                    output.writeframesraw(array("h",[3000]*3200).tobytes())
                    return [SimpleNamespace(stream=SimpleNamespace(start_stream=lambda:None),
                                            finish=lambda:None,path=path)]

                app = failed == "stale_application"
                dest = Path(folder)/"录屏.mp4"
                with patch("app_audio.AppTrack", side_effect=RuntimeError("应用已重新启动")) as open_app:
                    saved,notice = video.record((0,0,64,48),dest,not app,True,stop,threading.Event(),
                                                grab=grab,sources=sources,app=object() if app else None)
                self.assertEqual(saved,dest)
                self.assertEqual(frames,8)
                self.assertEqual(list(Path(folder).iterdir()),[dest])
                self.assertIn(
                    {"system_open":"系统声音不可用","system_start":"系统声音未能开始",
                     "stale_application":"指定应用音源不可用"}[failed], notice
                )
                self.assertEqual(open_app.call_count,int(app))
                self.assertEqual(released.call_count,int(not app))
                sound = subprocess.check_output(
                    [video.encoder(),"-v","error","-i",dest,"-map","0:a:0","-ac","1",
                     "-ar","8000","-f","s16le","pipe:1"], timeout=15, creationflags=video.HIDDEN
                )
                self.assertGreater(max(array("h",sound)),2000)

    def test_recording_keeps_video_and_mic_after_selected_application_exits(self):
        stop = threading.Event()
        frames = 0
        stopped = Mock()
        closed = Mock()

        def grab(_):
            nonlocal frames
            frames += 1
            if frames == 12:
                stop.set()
            return Image.new("RGB",(64,48),"red" if frames <= 3 else "lime")

        def make_track(stack,path,pair,count):
            out = stack.enter_context(wave.open(str(path),"wb"))
            out.setparams((2,2,8000,0,"NONE",""))
            out.writeframesraw(array("h",pair).tobytes()*count)
            return out

        def application(stack,_,path):
            out = make_track(stack,path,[7000,0],640)
            return SimpleNamespace(
                path=path, out=out, heard=True, error=None,
                proc=SimpleNamespace(poll=lambda: 1 if frames >= 3 else None),
                start_stream=lambda _:None, request_stop=stopped, close=closed,
            )

        def microphone(stack,folder,system,mic,*,names):
            self.assertFalse(system)
            self.assertTrue(mic)
            path=folder/"mic.wav"
            make_track(stack,path,[0,6000],4000)
            return [SimpleNamespace(path=path,finish=lambda:None,
                                    stream=SimpleNamespace(start_stream=lambda:None))]

        with tempfile.TemporaryDirectory() as folder, patch("app_audio.AppTrack",application):
            dest=Path(folder)/"录屏.mp4"
            saved,notice=video.record((0,0,64,48),dest,False,True,stop,threading.Event(),
                                      grab=grab,sources=microphone,app=object())
            self.assertEqual(saved,dest)
            self.assertEqual(frames,12)
            self.assertEqual(notice.count("指定应用音源已停止"),1)
            stopped.assert_called_once()
            closed.assert_called_once()
            image=subprocess.check_output([video.encoder(),"-v","error","-i",dest,"-an",
                "-vf","scale=1:1","-f","rawvideo","-pix_fmt","rgb24","pipe:1"],
                timeout=15,creationflags=video.HIDDEN)
            self.assertGreater(image[0],200)
            self.assertGreater(image[-2],200)
            sound=subprocess.check_output([video.encoder(),"-v","error","-i",dest,"-map","0:a:0",
                "-ar","8000","-ac","2","-f","s16le","pipe:1"],timeout=15,creationflags=video.HIDDEN)
            samples=array("h",sound)
            self.assertGreater(max(samples[:640:2]),1000)
            self.assertLess(max(map(abs,samples[-800::2])),100)
            self.assertGreater(max(samples[-799::2]),1000)

    def test_late_mp4_name_collision_keeps_both_files(self):
        import notes_ui
        ui = notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        ui.root.geometry("+30000+30000")
        ui.root.withdraw()
        with tempfile.TemporaryDirectory() as folder:
            expected = Path(folder)/"录屏.mp4"
            stop = threading.Event()
            def grab(_):
                expected.write_bytes(b"foreign file")
                stop.set()
                return Image.new("RGB",(64,48),"red")
            saved, notice = video.record((0,0,64,48),expected,False,False,stop,
                                         threading.Event(),grab=grab)
            self.assertEqual(expected.read_bytes(), b"foreign file")
            self.assertEqual(saved.parent, expected.parent)
            self.assertNotEqual(saved, expected)
            self.assertEqual(set(Path(folder).iterdir()), {expected,saved})
            self.assertIn("已另存", notice)
            subprocess.run([video.encoder(),"-v","error","-xerror","-i",saved,"-f","null","-"],
                           check=True,timeout=20,creationflags=video.HIDDEN)
            with patch.object(video.os, "startfile") as play:
                video.receipt(ui, saved, notice)
                ui.buttons[0].invoke()
                play.assert_called_once_with(str(saved))

    @patch.object(video,"components",return_value=(Path("ffmpeg.exe"),True))
    def test_screen_ui(self,_components):
        import notes_ui
        screen = ("DISPLAY2", (-1920, 0, 0, 1080), 123)
        for whole in (False, True):
            ui = notes_ui.Window()
            try:
                ui.root.withdraw()
                with patch.object(video, "screen_at", return_value=screen), \
                     patch("tkinter.filedialog.asksaveasfilename", return_value="unit.mp4"), \
                     patch.object(video, "record") as call:
                    ui.start("video=-301,10,301,141")
                    def children(w):
                        for child in w.winfo_children():
                            yield child
                            yield from children(child)
                    radios = [w for w in children(ui.root) if w.winfo_class()=="TRadiobutton"]
                    self.assertTrue(radios[0].instate(["selected"]))
                    if whole:
                        radios[1].invoke()
                    called = threading.Event()
                    call.side_effect = lambda *args, **kwargs: called.set()
                    ui.buttons[0].invoke()
                    self.assertTrue(called.wait(2))
                    self.assertEqual(call.call_args.args[0], screen[1] if whole else (-301,10,0,151))
                    self.assertEqual(call.call_args.kwargs["screen"], screen if whole else None)
            finally:
                ui.root.destroy()

    def test_loopback_silence_and_callback_burst(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            pa = Mock()
            audio = SimpleNamespace(paContinue=0, paAbort=2, paInt16=8)
            track = video.Track(stack, pa, dict(defaultSampleRate=48000,
                                maxInputChannels=2, index=0), Path(tmp)/"test.wav", audio)
            track.start = 0
            callback = pa.open.call_args.kwargs["stream_callback"]
            sizes = []
            # Count silent bytes without writing a 100 MiB fixture.
            track.file = SimpleNamespace(tell=lambda: sum(sizes)//4,
                                         writeframesraw=lambda data: sizes.append(len(data)))
            with patch.object(video, "time", SimpleNamespace(monotonic=lambda: 590.0)):
                for _ in range(12):
                    self.assertEqual(callback(bytes(4096), 1024, {}, 0), (None, 0))
            self.assertLessEqual(max(sizes), 32768)
            self.assertLessEqual(abs(track.file.tell()/48000-590), .05)
            track.finish()
            pa.open.return_value.stop_stream.assert_called_once()
        pa.open.return_value.close.assert_called_once()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools")
    def test_ten_minute_timeline(self):
        # Advance a synthetic clock. Real encoder, muxer and decoder, no desktop or device.
        now = [0.0]
        stop = threading.Event()
        def advance(seconds):
            now[0] += seconds + 0.000001
        stop.wait = advance
        def grab(box):
            if 1 <= now[0] < 1.1:
                now[0] += 1.0
            return Image.new("RGB", (32, 32), "white" if now[0]>=2 else "black")
        class Silent:
            def __init__(self, path):
                self.stream = self
                self.path = path
            def start_stream(self):
                with wave.open(str(self.path), "wb") as f:
                    f.setparams((1, 2, 8000, 0, "NONE", ""))
                    for _ in range(600):
                        f.writeframesraw(bytes(16000))
            def finish(self):
                pass
        def sources(stack, folder, system, mic, *, names):
            return [Silent(folder/f"{name}.wav") for name in names]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/"long.mp4"
            with patch.object(video, "time", SimpleNamespace(monotonic=lambda: now[0])):
                video.record((0,0,32,32),target,True,True,stop,threading.Event(),grab,sources)
            streams = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams",
                                "-of","json",target],creationflags=video.HIDDEN))["streams"]
            self.assertEqual(int(streams[0]["nb_frames"]), 600 * video.FPS)
            self.assertEqual(len(streams), 2)
            for stream in streams:
                self.assertLess(abs(float(stream["duration"])-600), .15)
            for when, white in [("1.5",False), ("2.1",True)]:
                frame = subprocess.check_output([video.encoder(),"-v","error","-ss",when,
                          "-i",target,"-frames:v","1","-f","rawvideo","-pix_fmt","gray","pipe:1"],
                          creationflags=video.HIDDEN)
                self.assertEqual(len(frame), 1024)
                self.assertEqual(frame[0]>128, white)

    def test_click_only_leaves_idle_bgr0_frames_untouched(self):
        size = (120, 96)
        box = (0, 0, *size)
        raw = bytes((24, 90, 200, 0)) * (size[0] * size[1])
        effects = video.PointerEffects(False, True, False)
        with patch.object(effects, "sample", side_effect=[
                (40, 30, False, .1), (40, 30, True, .2), (40, 30, False, .8)]):
            self.assertIs(effects.apply_bgr0(raw, size, box), raw)
            modified = effects.apply_bgr0(raw, size, box)
            self.assertIs(effects.apply_bgr0(raw, size, box), raw)
        expected = video.PointerEffects(False, True, False).draw(
            Image.frombytes("RGB", size, raw, "raw", "BGRX"), 40, 30, True, .2)
        decoded = Image.frombytes("RGB", size, modified, "raw", "BGRX")
        self.assertEqual(decoded.tobytes(), expected.tobytes())
        self.assertNotEqual(decoded.getpixel((49, 30)), (200, 90, 24))
        self.assertEqual(decoded.getpixel((0, 0)), (200, 90, 24))

    def test_click_only_raw_capture_encodes_the_effect_at_60_fps(self):
        effects = video.PointerEffects(False, True, False)
        size = (96, 64)
        stop = threading.Event()
        def read():
            stop.set()
            return bytes((24, 90, 200, 0)) * (size[0] * size[1])
        try:
            encoder = video.encoder()
        except RuntimeError:
            self.skipTest("FFmpeg unavailable")
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(video, "desktop_reader", return_value=read),
              patch.object(effects, "enable_click_events", return_value=True),
              patch.object(effects, "sample", return_value=(40, 30, True, .2))):
            target = Path(folder)/"click.mp4"
            video.record((0, 0, *size), target, False, False, stop, threading.Event(),
                         fps=60, effects=effects)
            pixels = subprocess.check_output([encoder, "-v", "error", "-i", target,
                "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                creationflags=video.HIDDEN)
        image = Image.frombytes("RGB", size, pixels)
        self.assertTrue(all(abs(a-b)<=6 for a,b in zip(image.getpixel((0,0)),(200,90,24))))
        blue_on_ring = max(image.getpixel((x, 30))[2] for x in range(47, 52))
        self.assertGreater(blue_on_ring, 140)

    def test_bounds(self):
        self.assertEqual(video.rectangle("-301,10,301,141"), (-301,10,0,151))
        for bad in ("0,0,0,2", "0,0,4096,4096", "a,b,1,2"):
            with self.assertRaises(ValueError):
                video.rectangle(bad)

    def test_effects_inside_region_only(self):
        src=Image.new("RGB",(120,96),"white")
        effect=video.PointerEffects(True,True,True)
        self.assertEqual(effect.draw(src.copy(),-10,2,True,0).tobytes(),src.tobytes())
        self.assertIsNone(effect.hit)
        effect.draw(src.copy(),40,30,False,.1)
        first=effect.draw(src.copy(),40,30,True,.2)
        self.assertNotEqual(first.tobytes(),src.tobytes())
        zoom=effect.draw(src.copy(),40,30,False,.6)
        self.assertEqual(zoom.size,src.size)
        self.assertNotEqual(first.tobytes(),zoom.tobytes())
        self.assertEqual(effect.draw(src.copy(),-1,2,False,2).tobytes(),src.tobytes())

    def test_receipt(self):
        import notes_ui
        ui=notes_ui.Window()
        self.addCleanup(ui.root.destroy)
        self.compact_result(ui.root)
        with tempfile.TemporaryDirectory() as folder, patch.object(video.os,"startfile") as opened:
            for suffix in (".gif",".mp4"):
                file=Path(folder)/f"录屏{suffix}"
                file.write_bytes(b"fixture")
                ui.start("recorded="+str(file))
                self.assertEqual([b.cget("text") for b in ui.buttons],["播放","打开文件夹","外部编辑","关闭"])
                self.assert_result_controls_fit(ui)
                for action in ui.buttons[:3]:
                    action.invoke()
                self.assertEqual([call.args for call in opened.call_args_list],
                                 [(str(file),),(folder,),(str(file),"openas")])
                opened.reset_mock()
            program=Path(folder)/"外部 编辑器.exe"
            program.touch()
            editor=str(program)
            opened.side_effect=OSError("no picker")
            with patch.object(notes_ui.filedialog,"askopenfilename",return_value=editor) as choose, \
                 patch.object(subprocess,"Popen") as launch:
                ui.buttons[2].invoke()
                launch.assert_called_once_with([editor,str(file)],executable=editor)
                choose.return_value=""
                launch.reset_mock()
                ui.buttons[2].invoke()
                launch.assert_not_called()
                invalid_program=Path(folder)/"不能执行.txt"
                invalid_program.touch()
                choose.return_value=str(invalid_program)
                ui.buttons[2].invoke()
                launch.assert_not_called()
                self.assertIn("有效的外部编辑器",ui.msg.get())

                def move_during_picker(**_):
                    file.rename(file.with_name("已移动.mp4"))
                    return editor

                choose.side_effect=move_during_picker
                ui.buttons[2].invoke()
                launch.assert_not_called()
                self.assertIn("找不到录制文件",ui.msg.get())
                choose.reset_mock()
                ui.buttons[2].invoke()
                choose.assert_not_called()
                self.assertIn("找不到录制文件",ui.msg.get())
                opened.reset_mock()
                ui.buttons[0].invoke()
                opened.assert_not_called()
                self.assertIn("找不到录制文件",ui.msg.get())

    def test_disabled(self):
        self.assertEqual(video.inputs(None, None, False, False), [])

    def test_ui(self):
        import notes_ui
        ui = notes_ui.Window()
        try:
            ui.root.withdraw()
            ui.start("video=-301,10,301,141")
            self.assertEqual([b.cget("text") for b in ui.buttons],
                             ["开始录制", "停止并保存", "放弃录制"])
            self.assertTrue(ui.buttons[1].instate(["disabled"]))
        finally:
            ui.root.destroy()

    def test_mp4_keeps_picture_and_audio_when_one_device_disconnects(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        encoder,_=video.components()
        if not encoder:
            self.skipTest("FFmpeg encoder")
        pcm=b"\x00\x10"*480
        real_mix=video.mix
        for partial in (False,True):
            with self.subTest(partial=partial), tempfile.TemporaryDirectory() as tmp:
                target=Path(tmp)/"断开后.mp4"
                stop=threading.Event()
                calls=0
                captured={}
                def grab(box):
                    nonlocal calls
                    calls+=1
                    if calls==5:
                        stop.set()
                    return Image.new("RGB",(64,48),(64,96,128))
                def devices(stack,folder,system,mic,*,names):
                    pa=Mock()
                    pa.open.return_value.is_active.return_value=mic
                    if system and partial:
                        pa.open.return_value.close.side_effect=OSError("device removed")
                    info=dict(defaultSampleRate=48000,maxInputChannels=1,index=0)
                    fmt=SimpleNamespace(paContinue=0,paAbort=2,paInt16=8)
                    track=video.Track(stack,pa,info,folder/f"{names[0]}.wav",fmt)
                    if mic or partial:
                        deliver=pa.open.call_args.kwargs["stream_callback"]
                        track.stream.start_stream.side_effect=lambda: deliver(pcm,480,{},0)
                    return [track]
                def mux(exe,movie,tracks,out):
                    for path in tracks:
                        with wave.open(str(path)) as saved:
                            captured[path.stem]=saved.readframes(saved.getnframes())
                    real_mix(exe,movie,tracks,out)
                with patch.object(video,"mix",side_effect=mux):
                    saved, reason=video.record((0,0,64,48),target,True,True,stop,threading.Event(),grab,devices)
                self.assertEqual(saved, target)
                self.assertIn("系统声音",reason)
                self.assertIn("已中断",reason)
                self.assertEqual("未能正常释放" in reason,partial)
                self.assertEqual(captured,{"system":pcm,"microphone":pcm} if partial else {"microphone":pcm})
                subprocess.run([encoder,"-v","error","-xerror","-i",target,
                    "-map","0:v:0","-map","0:a:0","-f","null","-"],
                    check=True,timeout=20,creationflags=video.HIDDEN)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools")
    def test_mp4(self):
        class Silent:
            def __init__(self, path):
                self.path = path
                self.stream = self
            def start_stream(self):
                with wave.open(str(self.path), "wb") as f:
                    f.setparams((1, 2, 48000, 0, "NONE", ""))
                    f.writeframes(bytes(96000))
            def finish(self):
                pass

        def tracks(stack, folder, system, mic, *, names):
            return [Silent(folder/f"{name}.wav") for name in names]

        for system, mic, cancel in [(False,False,False), (True,False,False),
                                    (False,True,False), (True,True,False), (True,True,True)]:
            with self.subTest(system=system, mic=mic, cancel=cancel), tempfile.TemporaryDirectory() as tmp:
                stop, discard = threading.Event(), threading.Event()
                target = Path(tmp)/"录制.mp4"
                count = 0
                def grab(box):
                    nonlocal count
                    count += 1
                    if count >= 6:
                        if cancel:
                            discard.set()
                        stop.set()
                    return Image.new("RGB", (301,141), (count*20, 128, 20))
                video.record(video.rectangle("-301,10,301,141"), target, system, mic,
                             stop, discard, grab, tracks)
                if cancel:
                    self.assertFalse(list(Path(tmp).iterdir()))
                    continue
                data = json.loads(subprocess.check_output(["ffprobe", "-v", "error",
                        "-show_streams", "-of", "json", target], creationflags=video.HIDDEN))
                streams = data["streams"]
                self.assertEqual([s["codec_name"] for s in streams], ["h264"]+(["aac"] if system or mic else []))
                self.assertEqual((streams[0]["width"],streams[0]["height"]), (302,142))
                if len(streams)>1:
                    self.assertLess(abs(float(streams[0]["duration"])-float(streams[1]["duration"])), .12)
                with self.assertRaises(FileExistsError):
                    video.record(None,target,False,False,stop,discard)
