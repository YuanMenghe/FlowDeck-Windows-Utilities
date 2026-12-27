"""Read-only verification of a local release. Never extract or execute ZIP contents."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


def digest(stream):
    return hashlib.file_digest(stream,"sha256").hexdigest()


def members(archive):
    result={}
    seen=set()
    for item in archive.infolist():
        name=item.filename
        if (name.casefold() in seen or "\\" in name or ":" in name or
                any(part in ("",".","..") for part in name.split("/"))):
            raise ValueError("Invalid or duplicate member in "+Path(archive.filename).name)
        seen.add(name.casefold())
        with archive.open(item) as data:
            result[name]=digest(data)
    return result


def compact_inventory(folder,source,core,portable):
    """Bind independently assembled dependencies to the reviewed source lock."""
    lock_name="compact-dependencies.json"
    with ZipFile(folder/"FlowDeck-Connect-source.zip") as archive:
        raw=archive.read(lock_name)
    if raw!=Path(__file__).with_name(lock_name).read_bytes():
        raise ValueError("Run verification with the matching Compact dependency lock")
    metadata=json.loads((folder/"FlowDeck-Compact.json").read_text("utf8"))
    if metadata.get("inventory_sha256")!=source[lock_name]:
        raise ValueError("Compact was built with a different dependency lock")
    lock=json.loads(raw)
    if set(portable)-set(core)!=set(lock)|{"换机说明.txt"}:
        raise ValueError("Unexpected or missing Compact dependency")
    if portable["换机说明.txt"]!=source["compact-instructions.txt"]:
        raise ValueError("Compact instructions differ from source")
    with ZipFile(folder/"FlowDeck-Compact.zip") as archive:
        for name,(length,sha) in lock.items():
            if portable[name]!=sha or archive.getinfo(name).file_size!=length:
                raise ValueError("Compact dependency mismatch: "+name)


def verify(folder,expected=None,*,compact=False):
    reports={}
    contents={}
    portable="Compact" if compact else "Personal"
    editions=("Connect-source","Connect",portable)
    for edition in editions:
        path=folder/f"FlowDeck-{edition}.zip"
        with path.open("rb") as stream:
            sha=digest(stream)
            if expected is not None and expected[edition]["sha256"]!=sha:
                raise ValueError("Archive digest mismatch: "+edition)
            stream.seek(0)
            with ZipFile(stream) as archive:
                entries=members(archive)
        reports[edition]={"sha256":sha,"members":len(entries)}
        contents[edition]=entries
    source,core,personal=(contents[k] for k in editions)
    binaries={"FlowDeck.exe","FeishuBanner.exe","WebSelection.exe","tools/flowdeck-audio.exe"}
    if any(name.lower().endswith((".exe",".dll",".pyd")) for name in source):
        raise ValueError("Unexpected executable in source archive")
    for name in ("audio/Cargo.toml","audio/Cargo.lock","audio/src/main.rs"):
        if name not in source:
            raise ValueError("Missing audio source: "+name)
    for name in ("LICENSE","src/epub2mobi.LICENSE","FlowDeck-Rust-notices.zip",
                 "src/app_audio.py",*binaries):
        if name not in core:
            raise ValueError("Missing core member: "+name)
    for name,sha in core.items():
        if personal.get(name)!=sha:
            raise ValueError(portable+" differs from Connect: "+name)
        if name not in binaries and source.get(name)!=sha:
            raise ValueError("Source differs from Connect: "+name)
    if "src/overlay.py" in core:
        with ZipFile(folder/"FlowDeck-Connect.zip") as archive:
            overlay=archive.read("src/overlay.py")
            if not overlay or overlay not in archive.read("FlowDeck.exe"):
                raise ValueError("Embedded overlay differs from the packaged module")
    for name in personal.keys()-core.keys():
        if not name.startswith(("tools/","runtime/","translation/","ocr/")) and name!="换机说明.txt":
            raise ValueError("Unexpected personal component: "+name)
    required=["runtime/python.exe","tools/ffmpeg.exe","ocr/tesseract.exe"]
    if compact:
        if "compact-dependencies.json" in source:
            compact_inventory(folder,source,core,personal)
            build=json.loads((folder/"FlowDeck-Compact.json").read_text("utf8"))
            if (build["connect_sha256"]!=reports["Connect"]["sha256"]
                    or build["sha256"]!=reports["Compact"]["sha256"]):
                raise ValueError("Compact build report mismatch")
        required.extend(["换机说明.txt","runtime/pdf-runtime.txt","ocr/tessdata/eng.traineddata",
                         "ocr/tessdata/chi_sim.traineddata","tools/FFmpeg-LICENSE.txt",
                         "src/document_handoff.py","src/translate_ui.py","src/doctor_ui.py"])
        for name in personal:
            if name.casefold().startswith(("translation/","runtime/ctranslate2/","runtime/translation-runtime.txt",
                                           "runtime/numpy/","runtime/numpy.libs/")):
                raise ValueError("Unexpected offline asset: "+name)
        manifest=json.loads((folder/"packages.json").read_text("utf8"))
        for edition in editions:
            filename=f"FlowDeck-{edition}.zip"
            info=manifest[filename]
            if info["sha256"]!=reports[edition]["sha256"] or info["bytes"]!=(folder/filename).stat().st_size:
                raise ValueError("Release manifest mismatch: "+filename)
    else:
        required.extend(["translation/model/model.bin","translation/zh-en/model/model.bin"])
    for name in required:
        if name not in personal:
            raise ValueError("Missing personal component: "+name)
    if expected is not None and reports!=expected:
        raise ValueError("Inventory changed")
    return reports


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--compact",action="store_true",help="Check the model-free Compact release against packages.json")
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check",type=Path)
    action.add_argument("--create",type=Path)
    args=parser.parse_args()
    expected=json.loads(args.check.read_text("utf8")) if args.check else None
    if args.check and not isinstance(expected,dict):
        parser.error("Expected a JSON object")
    report=verify(args.folder,expected,compact=args.compact)
    if args.create:
        with args.create.open("x",encoding="utf8") as out:
            json.dump(report,out,indent=2)
    print(json.dumps(report,indent=2))
