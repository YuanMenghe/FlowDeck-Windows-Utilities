"""Exercise only self-created Tk windows in the extracted Personal runtime."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent
CHECK = """
import sys, unittest
from pathlib import Path
base = Path.cwd()
sys.path.insert(0, str(base/'src'))
import test_video_record as t
assert Path(t.video.__file__).resolve().is_relative_to(base)
assert Path(t.video.encoder()).resolve() == base/'tools/ffmpeg.exe'
suite = unittest.TestSuite(t.Video('test_'+name) for name in sys.argv[1:])
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert result.wasSuccessful() and not result.skipped
import doctor_ui, notes_ui, os, gc
os.environ['PATH'] = str(base/'tools')
def check(video, sound):
    gc.collect()
    checks = doctor_ui.probe(base)
    for view in (doctor_ui.tasks, doctor_ui.describe):
        rows = {r['name']: r for r in view(checks)}
        assert rows['MP4 录屏']['missing'] == ([] if video else ['FFmpeg'])
        assert rows['录屏加系统声音或麦克风']['missing'] == (
            ([] if video else ['FFmpeg']) + ([] if sound else ['PyAudioWPatch']))
    ui=notes_ui.Window()
    try:
        ui.root.withdraw()
        ui.start('video=10,10,300,200')
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        buttons=[w for w in widgets(ui.root) if w.winfo_class()=='TCheckbutton'
                 and w.cget('text') in ('系统声音','麦克风')]
        assert len(buttons)==2
        assert ui.buttons[0].instate(['disabled']) == (not video)
        assert all(b.instate(['disabled']) == (not (video and sound)) for b in buttons)
    finally:
        ui.root.destroy()
for part,video,sound in [('tools/ffmpeg.exe',False,True),
                         ('runtime/_portaudiowpatch.cp313-win_amd64.pyd',True,False),
                         ('runtime/pyaudiowpatch/__init__.py',True,False)]:
    path=base/part
    backup=path.with_suffix('.absent')
    path.rename(backup)
    try:
        check(video,sound)
    finally:
        backup.rename(path)
check(True,True)
print('PASS encoder, audio extension and Python module removal and recovery')
"""


def main():
    archive = OUT/'FlowDeck-Personal.zip'
    tests = ['window_picker','follow_window','reused_handle','sharing_lock']
    with tempfile.TemporaryDirectory() as temp, archive.open('rb') as stream:
        sha = hashlib.file_digest(stream, 'sha256').hexdigest()
        if sha != json.loads(archive.with_suffix('.json').read_text('utf8'))['sha256']:
            raise ValueError("Personal archive changed")
        root = Path(temp)
        with zipfile.ZipFile(stream) as z:
            if z.read('src/video_record.py') != (ROOT/'src/video_record.py').read_bytes():
                raise ValueError("Rebuild the archive to test these sources")
            z.extractall(root)
        path = Path('src/test_video_record.py')
        (root/path).write_bytes((ROOT/path).read_bytes())
        env = dict(os.environ, PATH=str(root/'tools')+';'+os.environ['SystemRoot']+'/System32')
        subprocess.run([root/'runtime/python.exe','-I','-B','-X','utf8','-c',CHECK,*tests],
                       env=env, cwd=root, check=True, timeout=90)
    data = dict(sha256=sha, embedded=True, tests=tests, removal_and_recovery=3, source='synthetic Tk window only')
    (OUT/'FlowDeck-Personal-window.json').write_text(json.dumps(data, indent=2),'utf8')
    print("PASS window", sha)


if __name__ == '__main__':
    main()
