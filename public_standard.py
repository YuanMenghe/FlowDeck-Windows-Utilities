"""Assemble the public Standard edition from verified local inputs, without VC DLLs."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED
from build_editions import ROOT, setup, basic, extension
from package import audit_archive

# /ftp/python/3.13.17/amd64/ at www.python.org
INPUTS = {
    "Apache.txt": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",  # https://www.apache.org/licenses/LICENSE-2.0.txt
    "bzip2.txt": "452871c08826ffb38b1a77960f23ef9c4b8b457887c3a6b691b7d42e882426e3",  # https://raw.githubusercontent.com/libarchive/bzip2/master/COPYING
    "Expat.txt": "31b15de82aa19a845156169a17a5488bf597e561b2c318d159ed583139b25e87",  # https://raw.githubusercontent.com/libexpat/libexpat/R_2_7_3/expat/COPYING
    "OpenSSL.txt": "7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a",  # https://raw.githubusercontent.com/openssl/openssl/openssl-3.0/LICENSE.txt
    "PortAudio.txt": "ec52a1952d701f94e5135719a47376da4ee0b4a0201f1cafb49f61db6480ac3d",  # https://raw.githubusercontent.com/PortAudio/portaudio/v19.7.0/LICENSE.txt
    "Tcl.txt": "c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16",  # https://raw.githubusercontent.com/tcltk/tcl/core-8-6-branch/license.terms
    "zlib.txt": "845efc77857d485d91fb3e0b884aaa929368c717ae8186b66fe1ed2495753243",  # https://raw.githubusercontent.com/madler/zlib/v1.3.1/LICENSE
    "core.msi": "592af28b25b8142111b3600c82792f778ffb522b12768170a205fb90e40c72e8",
    "exe.msi": "985e3ce8b3f0a432fdadfa5aacac506635816c5d24a36fd6222b9e390da279d5",
    "lib.msi": "7d047ae8b57857e33c3827fe77b052297e61bdab6b3fd4fecd343c3c30e3a8ff",
    "tcltk.msi": "ae3e5f9dd998b36d14655cd3444d0af906c1849c60aee40994eeb1e460a3cabf",
}
EXCLUDE = {"runtime/"+n for n in ("vcruntime140.dll","vcruntime140_1.dll","msvcp140.dll","NOTICE-MSVCP140.txt")}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def assemble(folder, source):
    inventory=json.loads((ROOT/"compact-dependencies.json").read_bytes())
    base=folder/"FlowDeck-Windows-x64.zip"
    old=folder/"FlowDeck-Standard-x64.zip"
    for path in (base,old):
        if digest(path.read_bytes())!=path.with_suffix(".sha256").read_text().split()[0]:
            raise ValueError(path)
    for name,sha in INPUTS.items():
        path=source/name if name.endswith(".msi") else source/"notices"/name
        if digest(path.read_bytes())!=sha:
            raise ValueError(path)
    with ZipFile(old) as z:
        files={}
        for key,(size,sha) in inventory.items():
            if not basic(key) or key in EXCLUDE or extension(key):
                continue
            b=z.read(key)
            if len(b)!=size or digest(b)!=sha:
                raise ValueError(key)
            name=key[8:]
            if name in ("python.exe","python3.dll","python313.dll","LICENSE.txt") or name.startswith(("Lib/","DLLs/","tcl/")):
                b=(source/"files"/name).read_bytes()
            files[key]=b
    files["runtime/system-vc.txt"]=b"Requires Microsoft Visual C++ x64 (system). https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist\n"
    files["runtime/versions.txt"]=files["runtime/versions.txt"].replace(b"CPython 3.13.1\n",b"CPython 3.13.17\n")
    if files["runtime/versions.txt"].splitlines()[0]!=b"CPython 3.13.17":
        raise ValueError("Unexpected version file")
    files["runtime/versions.txt"]=b"".join(
        line for line in files["runtime/versions.txt"].splitlines(keepends=True)
        if not line.startswith((b"Pillow ",b"Mistune ")) and not extension("runtime/"+line.decode("utf8")))
    native="runtime/native-files.json"
    files[native]=json.dumps({k:v for k,v in json.loads(files[native]).items() if "runtime/"+k not in EXCLUDE}).encode()
    for name in INPUTS:
        if name.endswith(".txt"):
            files["runtime/notices/"+name]=(source/"notices"/name).read_bytes()
    for key in EXCLUDE:
        inventory.pop(key)
    inventory.update({k:[len(v),digest(v)] for k,v in files.items()})
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage=Path(tmp)
        manifest=stage/"inventory.json"
        manifest.write_text(json.dumps(inventory),encoding="utf8")
        helper=stage/"FlowDeckSetup.exe"
        setup(helper,inventory=manifest)
        files["tools/FlowDeckSetup.exe"]=helper.read_bytes()
        files["edition.txt"]=b"Standard"
        dest=folder/"public"
        dest.mkdir(exist_ok=True)
        output=stage/old.name
        with ZipFile(base) as core, ZipFile(output,"w",ZIP_DEFLATED) as z:
            for n in core.namelist():
                if n in files:
                    continue
                if n.startswith("runtime/"):
                    raise ValueError(n)
                if n in ("README.md","README.en.md","BUILD.md","THIRD_PARTY_NOTICES.md","USER_GUIDE.zh-CN.md","src/doctor_ui.py"):
                    z.writestr(n,(ROOT/n).read_bytes())
                else:
                    z.writestr(n,core.read(n))
            for n,b in files.items():
                z.writestr(n,b)
        audit_archive(output)
        with ZipFile(output) as z:
            if z.testzip() or len(set(z.namelist()))!=len(z.namelist()) or EXCLUDE.intersection(z.namelist()):
                raise ValueError("Public ZIP audit")
        sha=digest(output.read_bytes())
        final=dest/output.name
        output.replace(final)
        final.with_suffix(".sha256").write_text(sha+"  "+final.name+"\n",encoding="ascii")
        print(final,sha,final.stat().st_size)

if __name__=="__main__":
    assemble(Path(sys.argv[1]),Path(sys.argv[2]))
