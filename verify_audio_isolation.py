"""Opt-in Windows loopback check. Only two disposable test processes can be targets."""
import argparse
from array import array
from contextlib import ExitStack
import hashlib
import io
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from zipfile import ZipFile

RATE = 44100
FREQ = (620, 1080)
PLAYER = r"""
using System;
using System.IO;
using System.Runtime.InteropServices;
class Probe {
    [DllImport("winmm.dll", EntryPoint="PlaySoundW")]
    static extern bool PlaySound(byte[] wav, IntPtr module, uint flags);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr CreateWindowEx(int exStyle, string windowClass, string title,
        uint style, int x, int y, int width, int height, IntPtr parent,
        IntPtr menu, IntPtr instance, IntPtr param);
    static int Main(string[] args) {
        int hz = int.Parse(args[0]);
        if (args.Length == 2 &&
            CreateWindowEx(0x80,"STATIC",args[1],0x90000000,500,120,120,44,
                IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero)==IntPtr.Zero) return 3;
        const int rate=44100, count=rate*4;
        var data=new MemoryStream();
        var w=new BinaryWriter(data);
        w.Write(0x46464952); w.Write(36+count*2); w.Write(0x45564157);
        w.Write(0x20746d66); w.Write(16); w.Write((short)1); w.Write((short)1);
        w.Write(rate); w.Write(rate*2); w.Write((short)2); w.Write((short)16);
        w.Write(0x61746164); w.Write(count*2);
        for(int i=0;i<count;i++) {
            double fade=Math.Min(1.0,Math.Min(i,count-i)/882.0);
            w.Write((short)(260*fade*Math.Sin(2*Math.PI*hz*i/rate)));
        }
        Console.WriteLine("ready");
        if(Console.ReadLine()!="start") return 1;
        // SND_MEMORY | SND_NODEFAULT, synchronous. Never fall back to a system event.
        if(!PlaySound(data.ToArray(),IntPtr.Zero,6)) return 2;
        Console.WriteLine("finished");
        Console.ReadLine();
        return 0;
    }
}
"""


def magnitude(samples, hz):
    # Goertzel bins over exactly 100 ms. Both frequencies have integral cycles.
    coeff = 2 * math.cos(2 * math.pi * hz / RATE)
    q1 = q2 = 0.
    for sample in samples:
        q1, q2 = sample + coeff*q1 - q2, q1
    return 2 * math.sqrt(max(0, q1*q1 + q2*q2 - coeff*q1*q2)) / len(samples)


def analyze(tracks):
    width = RATE // 10
    if len(tracks) != 2 or len(tracks[0]) != len(tracks[1]):
        raise ValueError('Expected two equal-length stereo tracks')
    overlapping = []
    for start in range(0, len(tracks[0])-2*width+1, 2*width):
        ratios = []
        for index, data in enumerate(tracks):
            for channel in (0, 1):
                window = data[start+channel:start+2*width:2]
                own = magnitude(window, FREQ[index])
                other = magnitude(window, FREQ[1-index])
                if own >= 4:
                    ratios.append(20*math.log10(own/max(.0001, other)))
        if len(ratios) == 4:
            overlapping.append((start, min(ratios)))
    # Partially played edge windows spread even a clean tone across frequency bins.
    # Keep all interior windows and reject gaps instead of cherry-picking clean ones.
    interior = overlapping[1:-1]
    continuous = all(b[0]-a[0] == 2*width for a,b in zip(overlapping, overlapping[1:]))
    minimum = min((ratio for _,ratio in interior), default=None)
    return dict(simultaneous_ms=len(overlapping)*100, analyzed_ms=len(interior)*100,
                separation_db=round(minimum, 2) if minimum is not None else None,
                passed=continuous and len(interior) >= 15 and minimum >= 30)


def self_test():
    def signal(hz):
        return array('h', (int(260*math.sin(2*math.pi*hz*(i//2)/RATE))
                           for i in range(RATE//5))) * 20
    x,y = map(signal,FREQ)
    def mixed(leak):
        return array('h', (a+round(b*leak) for a,b in zip(x,y)))
    rows={}
    for label,inputs,expected in [
            ('clean',[x,y],True),('swapped',[y,x],False),('mixed',[mixed(1),y],False),
            ('duplicate',[x,x],False),('silent',[array('h',[0])*len(x),y],False),
            ('one_percent',[mixed(.01),y],True),('five_percent',[mixed(.05),y],False),
            ('too_short',[x[:RATE*2],y[:RATE*2]],False)]:
        rows[label]=analyze(inputs)
        if rows[label]['passed'] != expected:
            raise RuntimeError('Signal classifier regression: '+label)
    try:
        analyze([x,y[:-2]])
    except ValueError:
        pass
    else:
        raise RuntimeError('Unequal duration accepted')
    print('PASS eight classification cases and unequal duration rejection')
    return rows


def compile_player(root):
    from package import csharp_compiler
    src = root/'Probe.cs'
    src.write_text(PLAYER,'ascii')
    first = root/'SourceA.exe'
    subprocess.run([*csharp_compiler(),'/nologo','/out:'+str(first),str(src)],
                   cwd=root,check=True,timeout=30)
    shutil.copyfile(first,root/'SourceB.exe')


def release(child):
    try:
        child.stdin.close()
        child.wait(timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        child.kill()
        child.wait()
    finally:
        child.stdout.close()


def launch(stack,root,*,visible=False):
    players=[]
    ready=queue.Queue()
    def wait_for_player(child):
        try:
            ready.put(child.stdout.readline().strip())
        except (OSError,ValueError):
            ready.put(b'')
    for name,hz in zip(('SourceA','SourceB'),FREQ):
        args=[root/(name+'.exe'),str(hz)]
        if visible:
            args.append(name)
        child=subprocess.Popen(args,cwd=root,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        stack.callback(release,child)
        players.append(child)
        threading.Thread(target=wait_for_player,args=(child,),daemon=True).start()
    for _ in players:
        if ready.get(timeout=8)!=b'ready':
            raise RuntimeError('Test player unavailable')
    return players


def check_cancel(root):
    with ExitStack() as stack:
        players=launch(stack,root)
        # EOF before the start handshake must never reach PlaySound.
    if any(p.returncode!=1 or not p.stdout.closed or not p.stdin.closed for p in players):
        raise RuntimeError('Cancellation failed')
    if list(root.glob('*.wav')):
        raise RuntimeError('Unexpected files after cancellation')


def run(root, audio, discover_sessions=False):
    class SilentEndpoint:
        rate = RATE
        channels = 2
        heard = error = False
        received = overflows = 0

        def __init__(self, stack):
            self.path = root/'synthetic-system.wav'
            self.stream = self
            self.file = stack.enter_context(wave.open(io.BytesIO(),'wb'))
            self.file.setparams((self.channels,2,self.rate,0,'NONE',''))

        def start_stream(self): pass
        def is_active(self): return True
        def finish(self): pass

    def devices(stack, folder, system, mic, **kwargs):
        if system and discover_sessions:
            return [SilentEndpoint(stack)]
        raise OSError('Endpoint capture disabled for this fixture')
    with ExitStack() as stack:
        players=launch(stack,root)
        sources = tuple(audio.identify(p.pid) for p in players)
        if any(Path(s.image).parent!=root for s in sources):
            raise RuntimeError('Unexpected player identity')
        stop = threading.Event()
        def output_for(source):
            return list(root.glob(f'*-{source.name}-{source.pid}.wav'))
        armed = threading.Event()
        def scan():
            if discover_sessions:
                rows = tuple(source for source in audio.active_apps() if source in sources)
                armed.set()
                return rows
            return sources
        statuses = []
        def record():
            statuses.append(audio.quick(root,stop,scan=scan,devices=devices,maximum=12))
        worker = threading.Thread(target=record)
        worker.start()
        try:
            deadline=time.monotonic()+3
            while not (armed.is_set() if discover_sessions else all(map(output_for,sources))):
                if not worker.is_alive() or time.monotonic()>deadline:
                    raise RuntimeError('Process capture did not start')
                time.sleep(.02)
            time.sleep(.55)
            if not worker.is_alive():
                raise RuntimeError('Capture ended early')
            for child in players:
                child.stdin.write(b'start\n')
                child.stdin.flush()
            finished = queue.Queue()
            def wait_for_completion(child):
                finished.put(child.stdout.readline().strip())
            for child in players:
                threading.Thread(target=wait_for_completion,args=(child,),daemon=True).start()
            for _ in players:
                if finished.get(timeout=7)!=b'finished':
                    raise RuntimeError('Test playback failed')
        finally:
            stop.set()
            worker.join()
        paths = [output_for(source) for source in sources]
        if statuses!=[2] or any(len(group)!=1 for group in paths) or len(list(root.glob('*.wav')))!=2:
            raise RuntimeError('Expected exactly two tracks with endpoint capture disabled')
        for child in players:
            child.stdin.close()
            if child.wait(timeout=4)!=0:
                raise RuntimeError('Test player did not exit cleanly')
        tracks=[]
        for (path,) in paths:
            with wave.open(str(path)) as stream:
                if (stream.getframerate(),stream.getnchannels(),stream.getsampwidth())!=(RATE,2,2):
                    raise ValueError('Unexpected PCM format')
                tracks.append(array('h',stream.readframes(stream.getnframes())))
        result=analyze(tracks)
        result.update(seconds=round(len(tracks[0])/(2*RATE),3),mic=False,endpoint=False,
                      source='discovered test sessions' if discover_sessions else 'explicit test processes',
                      frequencies=FREQ)
        return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--play-test-tones',action='store_true',help='Play two quiet test tones')
    parser.add_argument('--discover-sessions',action='store_true',
                        help='Check only the test players through live Windows session discovery')
    parser.add_argument('--archive',type=Path)
    parser.add_argument('--sha256')
    parser.add_argument('--report',type=Path)
    args=parser.parse_args()
    self_test()
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp).resolve()
        compile_player(root)
        check_cancel(root)
        if not args.play_test_tones:
            print('PASS compilation and cancellation of both players. No playback or recording.')
            return
        if not args.archive or not args.sha256 or not args.report or args.report.exists():
            parser.error('Supply a trusted archive, SHA256 and new report path')
        with args.archive.open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=args.sha256:
                raise ValueError('Package digest mismatch')
            with ZipFile(f) as z:
                for n in ('tools/flowdeck-audio.exe','src/app_audio.py','src/video_record.py'):
                    z.extract(n,root)
        sys.path.insert(0,str(root/'src'))
        import app_audio
        if app_audio.HELPER!=root/'tools/flowdeck-audio.exe':
            raise RuntimeError('Wrong helper')
        result=run(root,app_audio,args.discover_sessions)
    result.update(deleted=not root.exists(),sha256=args.sha256)
    with args.report.open('x',encoding='utf8') as out:
        json.dump(result,out,indent=2)
    print(result)
    if not result['passed'] or not result['deleted']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
