"""Inventory actual candidate files. Presence checks do not grant redistribution rights."""
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import re

OUT = Path(__file__).resolve().parent.parent
EDITIONS = ("Basic", "Basic-MSVC", "OCR", "Documents", "Offline")
OCR = "ocr/doc/LICENSE"
PDF = "runtime/pymupdf-1.27.2.3.dist-info/COPYING"
PINNED = {
    OCR: "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    PDF: "40e60697600535eabfb5ae05f72829d88cfe8d02dd4792f5a754f6f51dabe55b",
}


def inventory(z, edition, *, core_msvc=False, source_zip=None):
    import io,rust_notices
    rust=z.read(rust_notices.NAME)
    with ZipFile(io.BytesIO(rust)) as bundle:
        targets=json.loads(bundle.read("index.json"))["targets"]
    target="x86_64-pc-windows-"+("msvc" if core_msvc or edition=="Basic-MSVC" else "gnu")
    if not targets.get(target):
        raise ValueError(f"{edition} missing Rust notices for {target}")
    def lock(path):
        return source_zip.read(path) if source_zip is not None else (rust_notices.ROOT/path).read_bytes()
    audio_lock=lock("audio/Cargo.lock") if "tools/flowdeck-audio.exe" in z.namelist() else None
    report=rust_notices.verify(io.BytesIO(rust),lock("Cargo.lock"),targets,audio_lock=audio_lock)
    names = z.namelist()
    if len(names)!=len({name.casefold() for name in names}):
        raise ValueError(f"{edition} duplicate member on Windows")
    required = {"runtime/LICENSE.txt", "runtime/Pillow-LICENSE.txt",
                "runtime/Mistune-LICENSE.txt", "src/epub2mobi.LICENSE",
                "runtime/tcl/tk8.6/license.terms"}
    manifests = {"runtime/versions.txt"}
    if edition not in ("Basic","Basic-MSVC"):
        required.add(OCR)
        manifests.add("runtime/office-runtime.txt")
    if edition in ("Documents", "Offline"):
        from portable_offline import CRT_SHA256
        required.add("runtime/NOTICE-MSVCP140.txt")
        if sha256(z.read("runtime/msvcp140.dll")).hexdigest()!=CRT_SHA256:
            raise ValueError(f"{edition} unexpected Microsoft C++ runtime")
        required.add(PDF)
        manifests.add("runtime/pdf-runtime.txt" if edition == "Documents"
                      else "runtime/translation-runtime.txt")
    if edition == "Offline":
        required.update(("translation/NOTICE.md", "translation/SENTENCEPIECE-LICENSE.txt",
                         "translation/zh-en/README.md", "translation/MODEL.md"))
    records = {n: z.read(n).decode("utf-8-sig").splitlines() for n in sorted(manifests)}
    notices = {rust_notices.NAME:sha256(rust).hexdigest()}
    for n in sorted(names):
        if n in required or re.search(r"licen[sc]e|/copying|/notice", n, re.I):
            raw = z.read(n)
            digest = sha256(raw).hexdigest()
            if not raw.strip() or (n in PINNED and PINNED[n] != digest):
                raise ValueError(f"{edition} unexpected notice: {n}")
            notices[n] = digest
    missing = required - notices.keys()
    if missing:
        raise ValueError(f"{edition} missing: {sorted(missing)}")
    for lines in records.values():
        for line in lines:
            if line.endswith(".whl"):
                name, version = line.split("-")[:2]
            elif re.fullmatch(r"[\w-]+ [\d.]+", line):
                name, version = line.split()
                if name in ("CPython", "Pillow", "Mistune", "ctranslate2"):
                    continue  # Top-level files or documented unresolved component.
            else:
                continue
            prefix = f"runtime/{name.replace('-', '_')}-{version}.dist-info/".lower()
            if not any(n.lower().startswith(prefix) for n in notices):
                raise ValueError(f"{edition} no notice for {name} {version}")
    binaries = {i.filename: i.file_size for i in z.infolist()
                if i.filename.lower().endswith((".exe", ".dll", ".pyd", ".traineddata"))}
    return dict(manifests=records, notices_sha256=notices, binary_bytes=binaries,
                exe_sha256=sha256(z.read("FlowDeck.exe")).hexdigest(),
                rust_targets={target:len(keys) for target,keys in targets.items()},
                rust_missing=report["no_notice_file_found"])


def verify_profile(edition,digest,exe,profile,history):
    checks=[]
    if edition!="Basic-MSVC":
        checks.append(("tray",profile["editions"].get(edition),profile["exe_sha256"]))
    if edition in ("Basic","Basic-MSVC"):
        row=history["editions"].get(edition)
        checks.append(("history",row,row and row["exe_sha256"]))
    for phase,row,expected in checks:
        if not row or digest!=row["sha256"] or exe!=expected:
            raise ValueError(f"{edition} missing or changed since {phase} profiling. "
                             "Run audit_notices.py --refresh-profiles")
    return [phase for phase,_,_ in checks]


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--refresh-profiles",action="store_true",
                        help="Run empty tray and isolated synthetic history benchmarks first")
    if parser.parse_args().refresh_profiles:
        import profile_portable
        profile_portable.profile(documents=True)
        profile_portable.profile_history()
    profile = json.loads((OUT/"FlowDeck-profile.json").read_text(encoding="utf8"))
    history = json.loads((OUT/"FlowDeck-profile-history.json").read_text(encoding="utf8"))
    report = {"待核对": ["Rust 依赖和本机运行库", "MSVCP140.dll 再分发条件", "OCR 动态库与中英语言包",
                       "PyMuPDF 全文与源码交付", "CTranslate2、cuDNN、OpenMP 及模型"],
              "editions": {}}
    for edition in EDITIONS:
        archive = OUT/f"FlowDeck-{edition}.zip"
        with archive.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
            stream.seek(0)
            with ZipFile(stream) as z:
                entry = inventory(z, edition)
        phases=verify_profile(edition,digest,entry["exe_sha256"],profile,history)
        report["editions"][edition] = dict(sha256=digest, verified_profiles=phases, **entry)
        print(edition, len(entry["notices_sha256"]), len(entry["binary_bytes"]))
    with TemporaryDirectory(dir=OUT) as temp:
        path = Path(temp)/"FlowDeck-notices.json"
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
        path.replace(OUT/path.name)


if __name__ == "__main__":
    main()
