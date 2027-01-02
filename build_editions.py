"""Build user-facing editions from a verified editor ZIP and pinned components."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile
import package
from portable_compact import component_files

ROOT = Path(__file__).resolve().parent

def setup(dest, *, test=False, inventory=ROOT/"compact-dependencies.json"):
    import os
    refs = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    names = ("System.Web.Extensions", "System.Windows.Forms", "System.Drawing", "Microsoft.CSharp",
             "System.IO.Compression", "System.IO.Compression.FileSystem")
    subprocess.run([*package.csharp_compiler(), "/nologo", "/target:exe" if test else "/target:winexe", "/platform:x64",
                    "/optimize+", "/utf8output", "/codepage:65001", "/out:"+str(dest.resolve()),
                    "/resource:"+str(inventory)+",inventory",
                    "/resource:"+str(ROOT/"optional-wheels.json")+",wheels",
                    *["/r:"+str(refs/(name+".dll")) for name in names],
                    str(ROOT/"src/FlowDeckSetup.cs"),
                    str(ROOT/"src/Updates.cs"),
                    str(ROOT/"src/FolderPreview.cs"),
                    *(["/main:Probe",str(ROOT/"src/SetupTests.cs")] if test else [])], check=True)

def basic(name):
    return name.startswith("runtime/") and not name.startswith(("runtime/pymupdf", "runtime/pdf-runtime", "runtime/numpy-", "runtime/CTranslate2-"))

def extension(name):
    if not name.startswith("runtime/"):
        return None
    part=name[8:].lower()
    if part.startswith("pil/"):
        return "image"
    if part.startswith("mistune/"):
        return "siyuan"
    if part.startswith(("cryptography","cffi","_cffi","pycparser")):
        return "private"
    if part.startswith(("docx","openpyxl","pptx","python_docx","python_pptx","xlsxwriter","et_xmlfile")):
        return "office"
    if part.startswith("lxml"):
        return "xml"
    return None

def build(folder, components):
    base=folder/"FlowDeck-Windows-x64.zip"
    checksum=base.with_suffix(".sha256").read_text("ascii").split()[0]
    if hashlib.sha256(base.read_bytes()).hexdigest()!=checksum:
        raise ValueError("Editor ZIP checksum mismatch")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        for edition in ("Standard", "Full"):
            output=Path(temp)/("FlowDeck-"+edition+"-x64.zip")
            with ZipFile(base) as src,ZipFile(output,"w",ZIP_DEFLATED,compresslevel=6) as dst:
                if "tools/FlowDeckSetup.exe" not in src.namelist():
                    raise ValueError("Rebuild the editor package with setup")
                for n in src.namelist():
                    dst.writestr(n,src.read(n))
                dst.writestr("edition.txt", edition)
                for n,data in component_files(components):
                    if (basic(n) and not extension(n)) or edition=="Full":
                        dst.writestr(n,data)
            package.audit_archive(output)
            with ZipFile(output) as z:
                if z.testzip():raise ValueError("Bad ZIP")
                print(edition,output.stat().st_size,sum(i.file_size for i in z.infolist()))
            checksum=hashlib.sha256(output.read_bytes()).hexdigest()
            final=folder/output.name
            output.replace(final)
            final.with_suffix(".sha256").write_text(checksum+"  "+final.name+"\n",encoding="ascii")

def check(inputs):
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        (root / "test.marker").touch()
        (root / "tools").mkdir()
        exe = root / "tools/probe.exe"
        setup(exe, test=True)
        args=[f if f in ("--tree-worker","--extensions","--online-extensions","--stage-package") else Path(f).resolve() for f in inputs]
        subprocess.run([exe, *args], cwd=root, check=True, timeout=120)

if __name__=="__main__":
    if sys.argv[1]=="--test":
        check(sys.argv[2:])
    else:
        build(Path(sys.argv[1]),Path(sys.argv[2]))
