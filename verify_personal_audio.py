"""Check packaged audio files and stop handling without opening real streams."""
import argparse
import hashlib
import shutil
import sys
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import wave
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent

WORKER = """
import sys, unittest
from pathlib import Path
root=Path.cwd()
sys.path.insert(0,str(root/'src'))
import app_audio as a, test_app_audio as tests, video_record as video
assert a.HELPER.samefile(root/'tools/flowdeck-audio.exe')
assert Path(video.__file__).parent.samefile(root/'src')
suite=unittest.defaultTestLoader.loadTestsFromModule(tests)
result=unittest.TextTestRunner().run(suite)
assert result.wasSuccessful() and not result.skipped and result.testsRun>=18
class Stream:
    def start_stream(self): pass
    def stop_stream(self): pass
    def is_active(self): return True
    def close(self): pass
class Device:
    def open(self,**kwargs): return Stream()
class Format:
    paInt16=8
def fake(stack,folder,system,mic,*,names,limit):
    info=dict(defaultSampleRate=44100,maxInputChannels=2,index=0)
    return [video.Track(stack,Device(),info,folder/(names[0]+'.wav'),Format,limit)]
original=a.quick
def run(folder,stop):
    def empty():
        Path('ready').write_text(str(result.testsRun))
        return []
    return original(folder,stop,scan=empty,devices=fake,maximum=12)
a.quick=run
a.save_recording=lambda *_: False
raise SystemExit(a.tray_record(root=root/'FlowDeck/Recordings'))
"""


def tray_check(root,env,host,*,worker=WORKER):
    # Keep regression coverage of the legacy screen-recording adapters, but
    # launch the actual tray test with neither PATH Python nor the src scripts.
    python=root/'runtime/python.exe'
    if not python.is_file():python=Path(sys.executable)
    tests=worker.split("class Stream:",1)[0]+"\nprint(result.testsRun)\n"
    result=subprocess.run([python,'-I','-B','-X','utf8','-c',tests],cwd=root,env=env,
                          stdout=subprocess.PIPE,check=True,timeout=45)
    count=int(result.stdout.strip().splitlines()[-1])
    # A clean sibling test installation avoids moving any live interpreter DLLs.
    helper=root/'tools/flowdeck-audio.exe'
    root=root/'native-only'
    root.mkdir()
    (root/'tools').mkdir()
    shutil.copyfile(helper,root/'tools/flowdeck-audio.exe')
    target=root/'tray-test.exe'
    shutil.copyfile(host,target)
    env=dict(env,PATH=str(Path(env['SystemRoot'])/'System32'),LOCALAPPDATA=str(root),
             APPDATA=str(root),USERPROFILE=str(root),TEMP=str(root),TMP=str(root))
    (root/'native-test.marker').touch(exist_ok=False)
    subprocess.run([root/'tools/flowdeck-audio.exe','--synthetic-check'],cwd=root,env=env,check=True,timeout=15)
    try:
        subprocess.run([target,'--exact','audio_tray::tests::isolated_tray_capture',
                        '--ignored','--nocapture'],cwd=root,env=env,check=True,timeout=45)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        log=root/'silent-worker.stderr'
        if log.is_file():
            with log.open('rb') as stream:
                stream.seek(max(0,log.stat().st_size-8192))
                detail=stream.read().decode('utf8','replace').strip()
            if detail:
                raise RuntimeError(f'Isolated recorder failed:\n{detail}') from exc
        raise
    ready=root/'ready'
    if not ready.exists() or count<18:
        raise RuntimeError('Tray test did not run the silent worker')
    folders=list((root/'FlowDeck/Recordings').iterdir())
    if len(folders)!=1 or not (folders[0]/'录音说明.txt').is_file():
        raise ValueError('Expected one completed recording')
    report=(folders[0]/'录音说明.txt').read_text('utf-8-sig')
    if report.count('    静音')!=2 or '麦克风未检测到有效声音' not in report:
        raise ValueError('Missing no-input diagnostics for simulated devices')
    samples=[]
    for path in folders[0].glob('*.wav'):
        with wave.open(str(path)) as wav:
            frames=wav.getnframes()
            if wav.readframes(frames)!=bytes(frames*wav.getsampwidth()*wav.getnchannels()):
                raise ValueError('Expected complete silent tracks')
            samples.append(frames/wav.getframerate())
    if len(samples)!=2 or samples[0]!=samples[1] or not .3<=samples[0]<6:
        raise ValueError(samples)
    return dict(durations=samples,tests=count,stream='native-synthetic',
                host_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                desktop='isolated',shell='mock',stop='WM_LBUTTONUP x2',cleanup='WM_TIMER')


def connect_check(archive,host):
    # Run Python adapter tests first. The actual isolated tray check hides both
    # the scripts and the bundled runtime and uses only synthetic native PCM.
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        with ZipFile(archive) as z:
            if any(n.startswith('runtime/') for n in z.namelist()):
                raise ValueError('Expected Connect without an embedded interpreter')
            for name in ('src/app_audio.py','src/video_record.py'):
                if z.read(name)!=(ROOT/name).read_bytes():
                    raise ValueError(name)
            z.extractall(root)
        test=Path('src/test_app_audio.py')
        (root/test).write_bytes((ROOT/test).read_bytes())
        env={key:os.environ[key] for key in ('SystemRoot','WINDIR','COMSPEC')}
        env.update(PATH=os.pathsep.join([str(Path(sys.executable).parent),str(Path(env['SystemRoot'])/'System32')]),
                   LOCALAPPDATA=tmp,APPDATA=tmp,USERPROFILE=tmp,TMP=tmp,TEMP=tmp)
        report=tray_check(root,env,host)
        report.update(sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),interpreter='none')
    archive.with_name('FlowDeck-Connect-tray.json').write_text(json.dumps(report,indent=2),'utf8')
    print('PASS Connect tray',report)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--tray-host',type=Path,help='Rust cargo test executable for the isolated tray check')
    parser.add_argument('--connect',type=Path,help='Test the Connect ZIP and isolated native recorder')
    args=parser.parse_args()
    if args.connect:
        if not args.tray_host:
            parser.error('--connect requires --tray-host')
        return connect_check(args.connect.resolve(),args.tray_host.resolve())
    archive=OUT/'FlowDeck-Personal.zip'
    with tempfile.TemporaryDirectory() as tmp, archive.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
        if digest!=json.loads(archive.with_suffix('.json').read_text('utf8'))['sha256']:
            raise ValueError('Unexpected archive')
        root=Path(tmp)
        with ZipFile(stream) as z:
            for name in ('src/app_audio.py','src/video_record.py'):
                if z.read(name)!=(ROOT/name).read_bytes():
                    raise ValueError(name)
            for name in z.namelist():
                if name.startswith(('src/','runtime/')) or name=='tools/flowdeck-audio.exe':
                    z.extract(name,root)
        test=Path('src/test_app_audio.py')
        (root/test).write_bytes((ROOT/test).read_bytes())
        env={key:os.environ[key] for key in ('SystemRoot','WINDIR','COMSPEC')}
        env.update(PATH=str(Path(env['SystemRoot'])/'System32'),LOCALAPPDATA=tmp,
                   APPDATA=tmp,USERPROFILE=tmp,TMP=tmp,TEMP=tmp)
        helper=root/'tools/flowdeck-audio.exe'
        subprocess.run([helper,'--probe-self'],cwd=root,env=env,check=True,timeout=15)
        if args.tray_host:
            report=tray_check(root,env,args.tray_host.resolve())
            report.update(sha256=digest,helper_sha256=hashlib.sha256(helper.read_bytes()).hexdigest())
            (OUT/'FlowDeck-Personal-tray.json').write_text(json.dumps(report,indent=2),'utf8')
            print('PASS tray',report)
            return
        with subprocess.Popen([root/'runtime/python.exe','-I','-B','-X','utf8','-c',WORKER],
                              stdin=subprocess.PIPE,cwd=root,env=env) as proc:
            try:
                ready=root/'ready'
                deadline=time.monotonic()+30
                while not ready.exists():
                    if proc.poll() is not None or time.monotonic()>deadline:
                        raise RuntimeError('Synthetic recorder did not start')
                    time.sleep(.05)
                time.sleep(.5)
                proc.stdin.close()
                if proc.wait(timeout=6)!=2:
                    raise RuntimeError('Expected saved-with-warning status for no microphone input')
            finally:
                if proc.poll() is None:
                    proc.kill()
        [summary]=(root/'FlowDeck/Recordings').glob('*/录音说明.txt')
        if '麦克风未检测到有效声音' not in summary.read_text('utf-8-sig'):
            raise ValueError('Missing microphone warning')
        durations=[]
        for path in (root/'FlowDeck/Recordings').glob('*/*.wav'):
            with wave.open(str(path)) as wav:
                durations.append(wav.getnframes()/wav.getframerate())
        if len(durations)!=2 or not .3<=durations[0]<6 or durations[0]!=durations[1]:
            raise ValueError(durations)
        report=dict(sha256=digest,tests=int(ready.read_text()),durations=durations,
                    stream='mock',stop='pipe EOF',helper_sha256=hashlib.sha256(helper.read_bytes()).hexdigest())
    (OUT/'FlowDeck-Personal-audio.json').write_text(json.dumps(report,indent=2),'utf8')
    print('PASS audio',report)


if __name__=='__main__':
    main()
