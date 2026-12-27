"""Exercise a trusted portable build under a Python socket guard, without user data."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from make_move_check import fixture

GUARD = """
import sys, socket, subprocess
from pathlib import Path
base = Path(sys.executable).resolve().parents[1]
blocked = []
children = []
def guard(event, args):
    if event.startswith('socket.') or event in ('os.system','os.startfile'):
        if event != 'socket.getaddrinfo' or args[0] != 'offline-probe.invalid':
            with (base/'blocked.txt').open('a',encoding='utf8') as stream:
                print(event,file=stream)
        blocked.append(event)
        raise PermissionError(event)
    if event == 'subprocess.Popen':
        children.append(event)
sys.addaudithook(guard)
try:
    socket.getaddrinfo('offline-probe.invalid', 443)
except PermissionError:
    assert blocked == ['socket.getaddrinfo']
    blocked.clear()
else:
    raise AssertionError('socket guard inactive')
class CheckedProcess(subprocess.Popen):
    def __init__(self, argv, *args, **kw):
        exe = Path(kw.get('executable') or argv[0]).resolve()
        if exe == Path(sys.executable).resolve():
            i = next(i for i, a in enumerate(argv) if str(a).endswith('.py'))
            script = Path(argv[i]).resolve()
            assert script.parent == base/'src', script
            argv = [*argv[:i], str(base/'checked_child.py'), *argv[i:]]
        elif exe != base/'ocr/tesseract.exe':
            blocked.append(exe.name)
            raise PermissionError(exe.name)
        with (base/'launches.txt').open('a', encoding='utf8') as log:
            print(exe.name, file=log)
        super().__init__(argv, *args, **kw)
subprocess.Popen = CheckedProcess
"""

MISSING = """
import threading
sys.path.insert(0, str(Path.cwd()/'src'))
import local_translate as lt
for target, text in [('zh','Open the file.'), ('en','请打开文件。')]:
    assert not lt.available(target)
    try:
        lt.translate([{'id':'1','text':text}],target,threading.Event())
    except lt.harness.Failure as exc:
        assert str(exc) == lt.missing_hint(target) and str(exc)
    else:
        raise AssertionError('missing model accepted')
assert not children
print('PASS missing models both directions')
"""


def exercise(root, case):
    profile = root / ('profile-' + case)
    profile.mkdir()
    env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR', 'COMSPEC')}
    env['PATH'] = str(Path(env['SystemRoot']) / 'System32')
    env.update(dict.fromkeys(('TEMP','TMP','APPDATA','LOCALAPPDATA','USERPROFILE'), str(profile)))
    sample = root / 'offline_case.py'
    (root/'checked_child.py').write_text(GUARD + """
import runpy
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name='__main__')
""", encoding='utf8')
    body = fixture('portable_offline.py') if case == 'full' else MISSING
    sample.write_text(GUARD + body + """
assert not blocked, blocked
print('PASS guard active, no Python socket attempts, direct children', len(children))
""", encoding='utf8')
    run = subprocess.run([root/'runtime/python.exe','-I','-B','-X','utf8',sample],
                         cwd=root, env=env, timeout=240, check=True,
                         stdout=subprocess.PIPE, encoding='utf8')
    if 'PASS guard active' not in run.stdout:
        raise RuntimeError('Incomplete check')
    return run.stdout.splitlines()


def verify(archives):
    results = {}
    with tempfile.TemporaryDirectory(prefix='FlowDeck-offline-') as folder:
        root = Path(folder)
        for archive, expected in archives:
            with archive.open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest() != expected:
                    raise ValueError(archive.name)
                with zipfile.ZipFile(stream) as package:
                    package.extractall(root)
        results['full'] = exercise(root, 'full')
        launches = (root/'launches.txt').read_text('utf8').splitlines()
        results['processes'] = {name: launches.count(name) for name in sorted(set(launches))}
        assert 'tesseract.exe' in launches
        for base in (root/'translation', root/'translation/zh-en'):
            (base/'model/model.bin').rename(base/'model/model.off')
        results['missing'] = exercise(root, 'missing')
        assert not (root/'blocked.txt').exists()
    results['sha256'] = {a.name: digest for a, digest in archives}
    results['scope'] = 'Python audit events only. Native code and OCR child sockets not monitored.'
    return results


if __name__ == '__main__':
    out = Path(__file__).resolve().parents[1]
    print(json.dumps(verify([
        (out/'RC455/FlowDeck-Personal.zip','e990219588c47709c3612d3098e83e0a8a21157e2d9da68ada044a44563b0a71'),
        (out/'RC459/FlowDeck-455-to-459.zip','abc237751fe4fb1fdd3d25bb3483d21976a6f8d75dd96ea792dd4a5fc47b4026')
    ]), indent=2))
