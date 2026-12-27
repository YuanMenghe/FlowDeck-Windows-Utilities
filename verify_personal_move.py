"""Launch the same extracted app before and after relocation with unrelated cwd and profile."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
import tempfile
from zipfile import ZipFile
from profile_portable import measure, OUT

LOAD_CHECK = r"""
import ctypes,json,sys
from pathlib import Path
base=Path(sys.executable).resolve().parents[1]
sys.path.insert(0,str(base/"translation"))
import numpy as np
import sentencepiece
import ctranslate2
import pymupdf
import _portaudiowpatch
assert np.linalg.norm(np.array([3.,4.])) == 5
assert list(np.fft.fft([1.,0.])) == [1,1]
kernel=ctypes.WinDLL('kernel32')
module=kernel.GetModuleHandleW
module.argtypes=[ctypes.c_wchar_p]
module.restype=ctypes.c_void_p
location=kernel.GetModuleFileNameW
location.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_uint]
names={"vcruntime140.dll","vcruntime140_1.dll","msvcp140.dll","ctranslate2.dll"}
for folder in (base/"runtime/numpy.libs",base/"translation/sentencepiece.libs"):
    names.update(p.name for p in folder.glob("*.dll"))
report={}
for name in sorted(names):
    h=module(name)
    buf=ctypes.create_unicode_buffer(32768)
    if not h or not 0 < location(h,buf,len(buf)) < len(buf):
        raise RuntimeError("Library not loaded: "+name)
    report[name]=Path(buf.value).resolve().relative_to(base).as_posix()
print(json.dumps(report))
"""


def loaded_libraries(location,work):
    env={key:os.environ[key] for key in ("SystemRoot","WINDIR","COMSPEC")}
    profile=str(work/"isolated-profile")
    env.update(PATH=str(Path(env["SystemRoot"])/"System32"),USERPROFILE=profile,
               LOCALAPPDATA=profile,APPDATA=profile,TEMP=str(work),TMP=str(work))
    result=subprocess.check_output([location/"runtime/python.exe","-I","-B","-X","utf8","-c",LOAD_CHECK],
                                  cwd=work,env=env,timeout=90)
    return json.loads(result)


def snapshot(root):
    files = {}
    for path in root.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                files[path.relative_to(root)] = hashlib.file_digest(stream, "sha256").digest()
    return files


def main():
    archive = OUT/"FlowDeck-Personal.zip"
    with tempfile.TemporaryDirectory() as tmp, archive.open("rb") as stream:
        sha = hashlib.file_digest(stream,"sha256").hexdigest()
        if sha != json.loads(archive.with_suffix(".json").read_text("utf8"))["sha256"]:
            raise ValueError("Unexpected build")
        base = Path(tmp)
        first = base/"工具箱 A"
        moved = base/"工作 & 资料 [副本]"/"便携工具 (新版)"
        with ZipFile(stream) as z:
            z.extractall(first)
        original = snapshot(first)
        runs = {}
        for label, location in (("original",first),("moved",moved),("restart",moved)):
            if label=="moved":
                moved.parent.mkdir()
                first.rename(moved)
            if label!="original" and first.exists():
                raise RuntimeError("Original directory still available")
            work = base/("用户 A" if label=="original" else "新用户 B")
            work.mkdir(exist_ok=True)
            print("Checking",label,flush=True)
            runs[label] = measure(location,True,launch_from=work)
            if label=="moved":
                loaded = loaded_libraries(location,work)
            actual = snapshot(location)
            if actual!=original:
                raise RuntimeError("Application folder changed: "+str(
                    [str(p) for p in actual.keys() | original.keys() if actual.get(p)!=original.get(p)][:8]))
        report = dict(sha256=sha,files=len(original),unchanged=True,profiles=2,
                      external_cwd=True,runs=runs,loaded=loaded)
    target = OUT/"FlowDeck-Personal-move.json"
    target.write_text(json.dumps(report,indent=2),"utf8")
    print("PASS relocation",len(original),sha)


if __name__=="__main__":
    main()
