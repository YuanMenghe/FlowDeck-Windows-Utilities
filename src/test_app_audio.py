"""No audio device access. Mock endpoints and silent PCM pipes only."""
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
import app_audio as a


class Process:
    def __init__(self, *args, **kwargs):
        self.stdin=io.BytesIO()
        self.stdout=io.BytesIO(bytes(400))
        self.returncode=None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        assert self.stdin.closed
        if self.returncode is None:
            self.returncode=0
        return self.returncode


class AudioTests(unittest.TestCase):
    def test_default_playback_uses_both_sources_without_duplicating_apps(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "test"
            mic, app, system = [(folder / (name + ".wav"), 1)
                                for name in ("麦克风", "app", "系统输出")]
            for tracks, expected in [
                ([app, mic, system], ["[mix]", "0:a:0", "1:a:0", "2:a:0"]),
                ([mic], ["0:a:0"]), ([app, system], ["0:a:0", "1:a:0"])
            ]:
                with patch("video_record.encoder", return_value="ffmpeg"), patch.object(
                    a.subprocess, "run", side_effect=OSError("stop before publish")
                ) as run:
                    a.save_recording(folder, tracks, 0)
                cmd = run.call_args.args[0]
                self.assertEqual([cmd[i+1] for i,x in enumerate(cmd) if x == "-map"], expected)
                self.assertEqual(cmd.count("default"), 1)
                self.assertEqual(cmd[cmd.index("-disposition:a:0")+1], "default")
                if "[mix]" in expected:
                    graph = cmd[cmd.index("-filter_complex")+1]
                    self.assertIn("[2:a:0]highpass=", graph)
                    self.assertIn("agate=", graph)
                    self.assertIn("[0:a:0][voice]amix", graph)
                else:
                    self.assertNotIn("-filter_complex", cmd)

    def test_audio_directory_is_saved_and_loaded(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(a.os.environ, LOCALAPPDATA=tmp):
            folder = Path(tmp) / "会议 录音"
            folder.mkdir()
            self.assertEqual(a.set_recording_directory(folder), folder.resolve())
            self.assertEqual(a.recording_directory(), folder.resolve())

    def test_failed_archive_retains_wav_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            track = folder / "麦克风.wav"
            report = folder / "录音说明.txt"
            track.write_bytes(b"test data")
            report.write_text("test report", encoding="utf8")
            with patch("video_record.encoder", side_effect=RuntimeError("unavailable")):
                self.assertFalse(a.save_recording(folder, [(track, 1)], 0))
            self.assertTrue(track.is_file())
            self.assertTrue(report.is_file())

    def test_wave_playback_closes_device_if_start_fails(self):
        player=a.WavePlayback()
        path=Path("C:/QA 空格/合成.wav")
        with patch.object(player,"send",side_effect=[None,OSError("start failed"),None]) as send:
            with self.assertRaisesRegex(OSError,"start failed"):
                player.play(path)
        self.assertFalse(player.opened)
        self.assertEqual([call.args[0] for call in send.call_args_list],[
            f'open "{path}" type waveaudio alias {player.alias}',
            f'play {player.alias}',f'close {player.alias}',
        ])

    def test_delayed_last_device_packet_aligns_both_wavs(self):
        class Fixture:
            channels=2
            rate=a.RATE
            heard=True
            received=100
            overflows=0
            error=None
            def start_stream(self):pass
            def is_active(self):return True
            def finish(self):
                self.file.writeframesraw(b"\x01\x10"*2*self.last)
        def devices(stack,folder,system,mic,names,**kwargs):
            t=Fixture()
            t.path=folder/("output.wav" if system else "mic.wav")
            t.file=a.AppWave(stack,t.path)
            t.stream=t
            t.last=100 if system else a.RATE//2
            return [t]
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            a.quick(folder,threading.Event(),scan=lambda:[],devices=devices,maximum=.1)
            with wave.open(str(folder/"output.wav")) as left,wave.open(str(folder/"mic.wav")) as right:
                self.assertEqual(left.getnframes(),right.getnframes())
                self.assertGreaterEqual(left.getnframes(),a.RATE//2)
                self.assertEqual(left.readframes(100),b"\x01\x10"*200)
                self.assertEqual(left.readframes(a.RATE//2-100),bytes(4*(a.RATE//2-100)))

    def test_output_switch_preserves_audio_and_wall_clock_gap(self):
        import video_record as video
        first=b'\x01\x10'*200
        second=b'\x02\x20'*200
        proc=Process()
        proc.stderr=io.BytesIO(b'output-changed\n')
        class Switched(io.BytesIO):
            def read1(self,size):
                return self.read(400)
        proc.stdout=Switched(first+second)
        original=a.append_packet
        def feed(out,data,elapsed):
            return original(out,data,0 if data==first else .25)
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'can_follow_output',return_value=True), \
                patch.object(a.subprocess,'Popen',return_value=proc) as launch,patch.object(a,'append_packet',side_effect=feed):
            folder=Path(tmp)
            with a.ExitStack() as stack:
                [track]=video.inputs(stack,folder,True,False)
                self.assertEqual(launch.call_args.args[0],[a.HELPER,'--follow-output'])
                track.start=a.time.monotonic()
                track.stream.start_stream()
                track.finish()
                self.assertTrue(track.changed and track.heard)
                self.assertEqual(track.received,200)
            self.assertTrue(proc.stderr.closed and proc.stdin.closed and proc.stdout.closed)
            with wave.open(str(track.path)) as wav:
                self.assertEqual(wav.getframerate(),a.RATE)
                self.assertEqual(wav.getnframes(),a.RATE//4)
                self.assertEqual(wav.readframes(a.RATE),first+bytes((a.RATE//4-200)*4)+second)

    def test_microphone_route_and_reconnect(self):
        import video_record as video
        proc=Process()
        proc.stderr=io.BytesIO(b'input-changed\n')
        proc.stdout=io.BytesIO(b'\x01\x10'*200)
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'can_follow_output',return_value=True) as probe, \
                patch.object(a.subprocess,'Popen',return_value=proc) as launch:
            with a.ExitStack() as stack:
                [track]=video.inputs(stack,Path(tmp),False,True)
                probe.assert_called_once_with(mic=True)
                self.assertEqual(launch.call_args.args[0],[a.HELPER,'--follow-mic'])
                track.start=a.time.monotonic()
                track.start_stream()
                track.finish()
                self.assertTrue(track.mic and track.changed)

    def test_quick_output_change_report(self):
        import video_record as video
        proc=Process()
        proc.stderr=io.BytesIO(b'output-changed\n')
        proc.stdout=io.BytesIO(b'\x01\x10'*200)
        def devices(stack,folder,system,mic,**kwargs):
            if mic:raise OSError()
            return video.inputs(stack,folder,system,mic,**kwargs)
        with tempfile.TemporaryDirectory() as tmp, patch.object(a,'can_follow_output',return_value=True), \
                patch.object(a.subprocess,'Popen',return_value=proc):
            folder=Path(tmp)
            a.quick(folder,threading.Event(),devices=devices,scan=lambda:[],maximum=.2)
            self.assertIn("切换处可能有静音",(folder/"录音说明.txt").read_text("utf-8-sig"))
            with wave.open(str(next(folder.glob("*.wav")))) as wav:
                self.assertGreaterEqual(wav.getnframes(),a.RATE//6)

    def test_disconnected_device_closes_while_other_track_records(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import video_record as video

        stop = threading.Event()
        detached = threading.Event()
        device_released = []
        running = []
        statuses = []
        samples = b"\x00\x20"*480
        def fake(stack,folder,system,mic,*,names,limit):
            pa = Mock()
            info = dict(defaultSampleRate=48000,maxInputChannels=1,index=0)
            fmt = SimpleNamespace(paContinue=0,paAbort=2,paInt16=8)
            if system:
                stack.callback(detached.set)
            stack.callback(device_released.append,system)
            track = video.Track(stack,pa,info,folder/(names[0]+'.wav'),fmt,limit)
            callback = pa.open.call_args.kwargs['stream_callback']
            track.stream.start_stream.side_effect=lambda: callback(samples,480,{},0)
            track.stream.is_active.return_value=not system
            running.append(track)
            return [track]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            worker=threading.Thread(target=lambda:statuses.append(
                a.quick(root,stop,scan=lambda:[],devices=fake,maximum=8)))
            worker.start()
            try:
                self.assertTrue(detached.wait(2))
                self.assertTrue(worker.is_alive())
                system,mic=running
                system.stream.close.assert_called_once()
                mic.stream.close.assert_not_called()
                self.assertEqual(device_released,[True])
                with wave.open(str(system.path)) as saved:
                    self.assertEqual(saved.readframes(saved.getnframes()),samples)
            finally:
                stop.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(statuses,[2])
            self.assertEqual(device_released,[True,False])
            mic.stream.close.assert_called_once()
            report=(root/'录音说明.txt').read_text('utf-8-sig')
            self.assertIn('设备已断开或写入中断',report)

    def test_device_report_ignores_padding_and_detects_overflow(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import video_record as video
        def fake(stack,folder,system,mic,*,names,limit):
            pa=Mock()
            info=dict(defaultSampleRate=48000,maxInputChannels=1,index=0)
            fmt=SimpleNamespace(paContinue=0,paAbort=2,paInt16=8,paInputOverflow=2)
            t=video.Track(stack,pa,info,folder/(names[0]+'.wav'),fmt,limit)
            cb=pa.open.call_args.kwargs['stream_callback']
            block=(b'\x00\x80' if system else b'\x01\x00')*480
            t.stream.start_stream.side_effect=lambda:cb(block,480,{},2 if system else 0)
            return [t]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            code=a.quick(root,threading.Event(),scan=lambda:[],devices=fake,maximum=.2)
            report=(root/'录音说明.txt').read_text('utf-8-sig')
            self.assertEqual(code,2)
            self.assertEqual(report.count('实收 0.010 秒'),2)
            self.assertIn('麦克风.wav  仅静音或接近静音',report)
            self.assertIn('含提示音和应用）.wav  检测到信号',report)
            self.assertIn('输入溢出 1 次',report)
            for path in root.glob('*.wav'):
                with wave.open(str(path)) as wav:
                    self.assertGreater(wav.getnframes(),480)

    def test_discarded_burst_does_not_count_as_signal(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        t=a.AppTrack.__new__(a.AppTrack)
        t.start=1
        t.proc=SimpleNamespace(stdout=io.BytesIO(b'\x00\x80'*128))
        t.received=0
        t.heard=False
        t.error=None
        t.out=Mock()
        t.out.tell.return_value=a.RATE
        with patch.object(a.time,'monotonic',return_value=1):
            t.consume()
        self.assertIsNone(t.error)
        self.assertFalse(t.heard)
        self.assertEqual(t.received,0)
        t.out.writeframesraw.assert_not_called()

    def test_browser_sessions_share_root_even_if_parent_starts_audio_later(self):
        sources={pid:a.Source(pid,pid*10,'app',r'C:\Test\app.exe') for pid in range(1,5)}
        with patch.object(a,'identify',side_effect=sources.__getitem__), \
                patch.object(a,'process_parents',return_value={2:1,3:2,4:1}), \
                patch.object(a.subprocess,'check_output',side_effect=[b'3 app\n4 app\n',b'1 app\n3 app\n']):
            self.assertEqual(list(a.active_apps()),[sources[1]])
            self.assertEqual(list(a.active_apps()),[sources[1]])

    def test_reused_parent_or_different_path_never_merges(self):
        old=a.Source(3,10,'app',r'C:\Test\app.exe')
        newer=a.Source(1,20,'app',old.image)
        other=a.Source(2,30,'app',r'D:\Test\app.exe')
        peer=a.Source(4,40,'app',old.image)
        rows=[old,newer,other,peer]
        self.assertEqual(list(a.application_roots(rows,{3:1,2:1})),rows)
        with patch.object(a,'identify',side_effect=OSError()):
            self.assertEqual(list(a.application_roots([old],{3:99})),[old])

    def test_snapshot_error_still_records_application(self):
        source=a.Source(5,5,'app',r'C:\Test\app.exe')
        with patch.object(a,'identify',return_value=source), \
                patch.object(a,'process_parents',side_effect=OSError()), \
                patch.object(a.subprocess,'check_output',return_value=b'5 app\n'):
            self.assertEqual(list(a.active_apps()),[source])

    def test_real_windows_parent_snapshot_no_audio(self):
        import os,subprocess
        # Windows venv's sys.executable may be a redirector, so start
        # the actual parent image to exercise identical executable paths.
        parent=a.identify(os.getpid())
        with subprocess.Popen([parent.image,'-I','-B','-S','-c','import sys;sys.stdin.buffer.read()'],
                              stdin=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW) as child:
            try:
                parents=a.process_parents()
                self.assertEqual(parents[child.pid],os.getpid())
                source=a.identify(child.pid)
                self.assertEqual(source.image,parent.image)
                self.assertEqual(list(a.application_roots([source],{child.pid:parent.pid})),[parent])
            finally:
                child.stdin.close()
                child.wait(timeout=5)

    def test_high_sample_rate_size_limit(self):
        self.assertGreater(a.wave_limit(48000,2),a.LIMIT)
        self.assertLess(a.wave_limit(192000,2),a.LIMIT)
        self.assertLess((a.wave_limit(192000,2)+2)*192000*4+36,2**32)

    def test_gap_is_silent_and_header_survives_between_checkpoints(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'late.wav'
            with a.ExitStack() as stack:
                track=a.AppWave(stack,path)
                track.writeframesraw(bytes(4))
                track.gap(2*a.RATE)
                with wave.open(str(path)) as sample:
                    self.assertEqual(sample.getnframes(),2*a.RATE+1)
                    self.assertFalse(any(sample.readframes(2*a.RATE+1)))
                track.writeframesraw(bytes(12))
            with wave.open(str(path)) as sample:
                self.assertEqual(sample.getnframes(),2*a.RATE+4)

    def test_non_sparse_low_space_preserves_existing_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'full.wav'
            with a.ExitStack() as stack, patch.object(a,'mark_sparse',return_value=False), \
                    patch.object(a.shutil,'disk_usage') as disk:
                disk.return_value.free=4096
                track=a.AppWave(stack,path)
                track.writeframesraw(bytes(400))
                with self.assertRaises(OSError):
                    track.gap(3600*a.RATE)
            with wave.open(str(path)) as sample:
                self.assertEqual(sample.getnframes(),100)

    def test_early_stop_opens_no_device(self):
        stop=threading.Event()
        stop.set()
        with tempfile.TemporaryDirectory() as folder,patch.object(a,'active_apps') as scan:
            def denied(*args,**kwargs):
                self.fail('device opened after stop')
            a.quick(Path(folder),stop,scan=scan,devices=denied)
            scan.assert_not_called()
            self.assertFalse(list(Path(folder).glob('*.wav')))

    def test_stop_during_stalled_session_scan(self):
        stop,scanning,release=threading.Event(),threading.Event(),threading.Event()
        def scan():
            scanning.set()
            release.wait(5)
            return []
        def denied(*args,**kwargs):
            raise OSError()
        with tempfile.TemporaryDirectory() as folder:
            thread=threading.Thread(target=a.quick,args=(Path(folder),stop),
                                    kwargs=dict(scan=scan,devices=denied,maximum=6))
            thread.start()
            try:
                self.assertTrue(scanning.wait(2))
                stop.set()
                thread.join(1)
                self.assertFalse(thread.is_alive())
                self.assertTrue((Path(folder)/'录音说明.txt').exists())
            finally:
                release.set()
                thread.join(2)

    def test_bad_session_does_not_hide_following_application(self):
        valid=a.Source(12,50,'app')
        with patch.object(a.subprocess,'check_output',return_value=b'0 system\n11 app\n12 app\n'), \
                patch.object(a,'identify',side_effect=[OSError(),valid]):
            self.assertEqual(list(a.active_apps()),[None,valid])

    def test_app_exit_closes_wav_before_other_devices_stop(self):
        proc=Process()
        proc.returncode=1
        source=a.Source(1,5,'closed')
        def denied(*args,**kwargs):
            raise OSError()
        with tempfile.TemporaryDirectory() as folder,patch.object(a.subprocess,'Popen',return_value=proc), \
                patch.object(a,'identify',return_value=source):
            root=Path(folder)
            status=a.quick(root,threading.Event(),scan=lambda:[source],devices=denied,maximum=2)
            self.assertEqual(status,2)
            self.assertIn('已保留此前录音',(root/'录音说明.txt').read_text('utf-8-sig'))
            self.assertTrue(proc.stdout.closed)
            with wave.open(str(next(root.glob('*.wav')))) as wav:
                self.assertEqual(wav.getnframes(),100)

    def test_reconnect_preserves_first_segment_and_common_timeline(self):
        keeper=a.Source(1,10,'stable')
        other=a.Source(2,20,'restart')
        first=Process()
        first.returncode=1
        processes=[Process(),first,Process()]
        def denied(*args,**kwargs):
            raise OSError()
        def snapshots(scan,stop,finished,updates):
            updates.put((keeper,other,other))
            if not finished.wait(.25):
                updates.put((keeper,other))
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(a,'identify',lambda pid:keeper if pid==1 else other), \
                patch.object(a,'session_updates',snapshots), \
                patch.object(a.subprocess,'Popen',side_effect=processes) as spawn, \
                patch.object(a,'append_packet',wraps=a.append_packet) as packets:
            root=Path(folder)
            a.quick(root,threading.Event(),devices=denied,maximum=.65)
            self.assertEqual(spawn.call_count,3)
            self.assertTrue(all(p.stdout.closed and p.stdin.closed for p in processes))
            lengths=[]
            for path in sorted(root.glob('*.wav')):
                with wave.open(str(path)) as wav:
                    lengths.append(wav.getnframes())
            self.assertEqual(len(lengths),3)
            self.assertGreaterEqual(lengths[1],100)
            self.assertLess(lengths[1],lengths[0])
            self.assertEqual(lengths[0],lengths[2])
            self.assertGreaterEqual(packets.call_args_list[-1].args[2],.2)
            self.assertIn('03-restart-2.wav 为重新连接',(root/'录音说明.txt').read_text('utf-8-sig'))

    def test_last_app_packet_sets_common_duration(self):
        class LatePipe(io.BytesIO):
            def read1(self, size):
                if not drained.wait(2):
                    raise RuntimeError('Expected the capture helper to stop')
                return super().read1(size)

        class LateProcess(Process):
            def wait(self, timeout=None):
                drained.set()
                return super().wait(timeout)

        drained=threading.Event()
        early,late=a.Source(1,10,'early'),a.Source(2,20,'late')
        processes=[Process(),LateProcess()]
        samples=b'\x00\x20'*200
        processes[1].stdout=LatePipe(samples)
        append=a.append_packet

        def append_late(out,data,elapsed):
            return append(out,data,1 if data==samples else elapsed)

        def denied(*args,**kwargs):
            raise OSError()

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(a,'identify',side_effect=(early,late)), \
                patch.object(a.subprocess,'Popen',side_effect=processes), \
                patch.object(a,'append_packet',side_effect=append_late):
            root=Path(folder)
            a.quick(root,threading.Event(),scan=lambda:[early,late],devices=denied,maximum=.35)
            with wave.open(str(root/'01-early-1.wav')) as first, \
                    wave.open(str(root/'02-late-2.wav')) as second:
                self.assertEqual(first.getnframes(),a.RATE)
                self.assertEqual(second.getnframes(),a.RATE)
                second.setpos(second.getnframes()-100)
                self.assertEqual(second.readframes(100),samples)

    def test_persistent_failure_is_bounded_and_keeps_other_track(self):
        stable=a.Source(1,10,'stable')
        bad=a.Source(2,20,'bad')
        def snapshots(scan,stop,finished,updates):
            for _ in range(6):
                updates.put((stable,bad,bad),timeout=1)
        def denied(*args,**kwargs):
            raise OSError()
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(a,'identify',lambda pid:stable if pid==1 else bad), \
                patch.object(a,'session_updates',snapshots), \
                patch.object(a.subprocess,'Popen',side_effect=[Process(),OSError(),OSError(),OSError()]) as spawn:
            root=Path(folder)
            a.quick(root,threading.Event(),devices=denied,maximum=.6)
            self.assertEqual(spawn.call_count,4)
            self.assertEqual(list(root.glob('*.wav')),[root/'01-stable-1.wav'])
            with wave.open(str(root/'01-stable-1.wav')) as wav:
                self.assertGreaterEqual(wav.getnframes(),a.RATE//2)

    def test_file_collision_releases_helper_without_overwrite(self):
        source=a.Source(1,10,'stable')
        proc=Process()
        with tempfile.TemporaryDirectory() as folder, patch.object(a,'identify',return_value=source), \
                patch.object(a.subprocess,'Popen',return_value=proc):
            path=Path(folder)/'01-stable.wav'
            path.write_bytes(b'original')
            with self.assertRaises(FileExistsError):
                a.record(Path(folder),[source],threading.Event(),maximum=.01)
            self.assertTrue(proc.stdin.closed and proc.stdout.closed)
            self.assertEqual(path.read_bytes(),b'original')

    def test_same_name_different_processes(self):
        sources=[a.Source(i,100+i,'App') for i in (1,2)]
        with tempfile.TemporaryDirectory() as folder, patch.object(a.subprocess,'Popen',Process), \
                patch.object(a,'identify',lambda pid:sources[pid-1]):
            path=Path(folder)
            warnings=a.record(path,sources,threading.Event(),maximum=.03)
            self.assertEqual(len(warnings),2)
            sizes=[]
            for p in path.glob('*.wav'):
                with wave.open(str(p)) as audio:
                    sizes.append(audio.getnframes())
            self.assertEqual(len(sizes),2)
            self.assertEqual(sizes[0],sizes[1])

    def test_no_fallback_on_reused_pid(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(a,'identify',return_value=a.Source(1,101,'App')), \
                patch.object(a.subprocess,'Popen') as spawn:
            with self.assertRaises(RuntimeError):
                a.record(Path(folder),[a.Source(1,100,'App')],threading.Event())
            spawn.assert_not_called()

    def test_unavailable_sources_stop(self):
        def denied(*args,**kwargs):
            raise OSError()
        with tempfile.TemporaryDirectory() as folder:
            code=a.quick(Path(folder),threading.Event(),scan=lambda:[],devices=denied)
            self.assertEqual(code,2)
            self.assertFalse(list(Path(folder).glob('*.wav')))

    def test_no_mix_duplicate(self):
        import video_record
        with self.assertRaises(ValueError):
            video_record.record(None,None,True,False,None,None,app=a.Source(1,100,'App'))
