"""Check the current Windows MSVC trio offline. No approval to redistribute is implied."""
from pathlib import Path
from zipfile import ZipFile
import argparse
import hashlib
import io
import json

import audit_notices
import verify_distribution

BADGE = "MadeWithSlint-logo-whitebg.png"
CT = "CTranslate2-4.8.2.LICENSE"
CT_SHA = "54aa79d9fe3c09e67a16dcd95b9e88676405a6ec174efda31036983cf7672ecb"
SHARED = {
    BADGE: "6edb9b815f94ff9065edbf062a4d1756d43eb3778f94310315259e413260bab6",
}
MEDIA_NOTICES = {
    "tools/FFmpeg-LICENSE.txt": "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
    "runtime/pyaudiowpatch-0.2.12.9.dist-info/licenses/LICENSE.txt":
        "2b94fbbfe7259b16c5426692398ac816c520b8d0e9d234330df05ac75331f0a6",
}


def check_notices(z, edition, *, source_zip=None):
    required = dict(SHARED)
    if edition in ("Personal", "Compact"):
        required.update(MEDIA_NOTICES)
    if edition == "Personal":
        required["runtime/" + CT] = CT_SHA
        required["translation/SENTENCEPIECE-LICENSE.txt"] = audit_notices.PINNED[audit_notices.OCR]
    if edition == "Connect-source":
        required[CT] = CT_SHA
    for name, expected in required.items():
        if name not in z.namelist() or hashlib.sha256(z.read(name)).hexdigest() != expected:
            raise ValueError(f"{edition}: missing or different {name}")
    if f"![Made with Slint]({BADGE})" not in z.read("README.md").decode("utf8")[:500]:
        raise ValueError(f"{edition}: README badge missing")
    for name in ("LICENSE", "src/epub2mobi.LICENSE"):
        raw = z.read(name)
        expected = source_zip.read(name) if source_zip is not None else (Path(__file__).parent / name).read_bytes()
        if not raw.strip() or raw != expected:
            raise ValueError(f"{edition}: unexpected {name}")
        required[name] = hashlib.sha256(raw).hexdigest()
    return required


def audit(folder, *, include_compact=False):
    manifests = json.loads((folder/"distribution.json").read_text("utf8"))
    packages = verify_distribution.verify(folder, manifests)
    for edition, entry in packages.items():
        with ZipFile(folder/f"FlowDeck-{edition}.zip") as z:
            entry["checked_files"] = check_notices(z, edition)
            if edition == "Connect-source":
                for lock in ("Cargo.lock","audio/Cargo.lock"):
                    if z.read(lock) != (Path(__file__).parent/lock).read_bytes():
                        raise ValueError("Run audit with the matching "+lock)
                with ZipFile(io.BytesIO(z.read("FlowDeck-Rust-notices.zip"))) as rust:
                    rust.read("slint-1.13.1/LICENSES/LicenseRef-Slint-Royalty-free-2.0.md")
            if edition == "Personal":
                # Personal has the Offline stack plus FFmpeg and audio checked above.
                inventory = audit_notices.inventory(z, "Offline", core_msvc=True)
                if inventory["rust_missing"]:
                    raise ValueError("Missing Rust notice material")
                for name in ("translation/MODEL.md", "translation/zh-en/README.md",
                             "tools/FFmpeg-README.txt"):
                    material = z.read(name)
                    if not material.strip():
                        raise ValueError(name)
                    entry["checked_files"][name] = hashlib.sha256(material).hexdigest()
    result = {"packages": packages, "inventory": inventory,
            "scope": "Local file evidence only. Public badge placement, third-party terms, "
                     "source obligations and binary provenance require separate review."}
    if include_compact:
        result["compact_inventory"] = audit_compact(folder, packages)
    return result


def audit_compact(folder, packages):
    from portable_compact import SKIP

    path = folder / "FlowDeck-Compact.zip"
    manifest = json.loads(path.with_suffix(".json").read_text("utf8"))
    with path.open("rb") as stream, ZipFile(folder / "FlowDeck-Connect.zip") as core:
        digest = verify_distribution.digest(stream)
        if (manifest["sha256"] != digest
                or manifest["source_sha256"] != packages["Personal"]["sha256"]):
            raise ValueError("Compact does not match the recorded Personal build")
        stream.seek(0)
        with ZipFile(stream) as z:
            members = verify_distribution.members(z)
            for name, expected in verify_distribution.members(core).items():
                if members.get(name) != expected:
                    raise ValueError(f"Compact differs from Connect: {name}")
            if any(name.startswith(SKIP) for name in members):
                raise ValueError("Compact contains offline translation files")
            # Compact keeps the document runtime, including FFmpeg and PyMuPDF.
            checked = check_notices(z, "Compact")
            inventory = audit_notices.inventory(z, "Documents", core_msvc=True)
            if inventory["rust_missing"]:
                raise ValueError("Compact is missing Rust notice material")
            inventory["binary_sha256"] = {name: members[name] for name in inventory["binary_bytes"]}
    packages["Compact"] = {"sha256": digest, "members": len(members), "checked_files": checked}
    return inventory


def compact_members(personal, entries):
    """Reproduce the allowed file changes in portable_compact, without executing it."""
    from portable_compact import SKIP, NOTICE
    versions = dict(line.split() for line in personal.read("runtime/translation-runtime.txt").decode().splitlines())
    if set(versions) != {"ctranslate2", "PyMuPDF", "numpy", "PyYAML"}:
        raise ValueError("Unknown translation runtime")
    expected = {n: v for n, v in entries.items()
                if not n.startswith(SKIP) and n != "runtime/translation-runtime.txt"}
    native = json.loads(personal.read("runtime/native-files.json"))
    kept = {k:v for k,v in native.items() if not k.startswith("ctranslate2/")}
    note = "换机说明.txt"
    for name, data in {
        note: (NOTICE + personal.read(note).decode("utf-8-sig")).encode("utf-8-sig"),
        "runtime/native-files.json": json.dumps(kept, sort_keys=True).encode(),
        "runtime/pdf-runtime.txt": f"PyMuPDF {versions['PyMuPDF']}\n".encode()
    }.items():
        expected[name] = hashlib.sha256(data).hexdigest()
    return expected


def audit_pair(folder):
    """Read the actual source + two portable ZIPs. No extraction or execution."""
    from contextlib import ExitStack
    from package import runtime
    editions = ("Connect-source", "Personal", "Compact")
    manifest = json.loads((folder / "distribution.json").read_text("utf8"))
    if set(manifest) != set(editions):
        raise ValueError("Expected exactly the source, Personal and Compact archives")
    reports, files, archives, inventories = {}, {}, {}, {}
    with ExitStack() as stack:
        for edition in editions:
            path = folder / f"FlowDeck-{edition}.zip"
            stream = stack.enter_context(path.open("rb"))
            sha = verify_distribution.digest(stream)
            stream.seek(0)
            if sha != manifest[edition]["sha256"]:
                raise ValueError("Digest mismatch: " + edition)
            z = stack.enter_context(ZipFile(stream))
            entries = verify_distribution.members(z)
            report = dict(sha256=sha, members=len(entries), bytes=path.stat().st_size)
            if report != manifest[edition]:
                raise ValueError("Manifest mismatch: " + edition)
            reports[edition], files[edition], archives[edition] = report, entries, z

        src, full, compact = (files[e] for e in editions)
        source_zip = archives["Connect-source"]
        if any(n.lower().endswith((".exe", ".dll", ".pyd")) for n in src):
            raise ValueError("Executable in source archive")
        # Checkout and embedded Python source may have different line endings.
        # Package-to-package and notice-to-lock comparisons use exact bytes.
        for name in ("LICENSE", "src/epub2mobi.LICENSE", "Cargo.lock", "audio/Cargo.lock"):
            local = (Path(__file__).parent / name).read_bytes()
            if source_zip.read(name).replace(b"\r\n", b"\n") != local.replace(b"\r\n", b"\n"):
                raise ValueError("Checkout mismatch: " + name)
        for name in ("src/main.rs", "audio/src/main.rs", "audio/Cargo.toml", "Cargo.toml",
                     ".github/workflows/windows.yml", "ci.ps1", "requirements-ci.txt"):
            if name not in src or not source_zip.read(name).strip():
                raise ValueError("Missing source input: " + name)
        for module in runtime:
            if f"src/{module}.py" not in full:
                raise ValueError("Missing runtime module: " + module)
        for name in ("FlowDeck.exe", "FeishuBanner.exe", "WebSelection.exe", "tools/flowdeck-audio.exe",
                     "tools/ffmpeg.exe", "ocr/tesseract.exe", "runtime/python.exe",
                     "translation/model/model.bin", "translation/zh-en/model/model.bin"):
            if name not in full:
                raise ValueError("Missing portable component: " + name)
        overlay = source_zip.read("src/overlay.py").replace(b"\r\n", b"\n")
        binary = archives["Personal"].read("FlowDeck.exe")
        if not overlay.strip() or (overlay not in binary and overlay.replace(b"\n", b"\r\n") not in binary):
            raise ValueError("Embedded overlay.py differs from source")
        for name, digest in full.items():
            if name.startswith("src/") or name in ("FlowDeck-Rust-notices.zip", "README.md", BADGE):
                if src.get(name) != digest:
                    raise ValueError("Source mismatch: " + name)
        expected = compact_members(archives["Personal"], full)
        if compact != expected:
            changed = sorted(n for n in expected.keys() | compact.keys() if compact.get(n) != expected.get(n))
            raise ValueError("Unexpected Compact changes: " + ", ".join(changed[:5]))
        for edition in editions:
            z = archives[edition]
            reports[edition]["checked_files"] = check_notices(z, edition, source_zip=source_zip)
            if edition == "Connect-source":
                with ZipFile(io.BytesIO(z.read("FlowDeck-Rust-notices.zip"))) as rust:
                    rust.read("slint-1.13.1/LICENSES/LicenseRef-Slint-Royalty-free-2.0.md")
                continue
            kind = "Offline" if edition == "Personal" else "Documents"
            inventory = audit_notices.inventory(z, kind, core_msvc=True, source_zip=source_zip)
            if inventory["rust_missing"]:
                raise ValueError("Missing Rust notice material")
            native = json.loads(z.read("runtime/native-files.json"))
            required = {"vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll",
                        "pymupdf/__init__.py", "pymupdf/_extra.pyd", "pymupdf/_mupdf.pyd",
                        "pymupdf/mupdfcpp64.dll"}
            if edition == "Personal":
                required.update(("ctranslate2/__init__.py", "ctranslate2/ctranslate2.dll",
                                 "ctranslate2/libiomp5md.dll", "ctranslate2/_ext.cp313-win_amd64.pyd"))
            if not required.issubset(native):
                raise ValueError("Incomplete native manifest: " + edition)
            for name, digest in native.items():
                if files[edition].get("runtime/" + name) != digest:
                    raise ValueError("Native component mismatch: " + name)
            if not z.read("tools/FFmpeg-README.txt").strip():
                raise ValueError("Missing FFmpeg documentation")
            inventory["binary_sha256"] = {n:files[edition][n] for n in inventory["binary_bytes"]}
            inventories[edition] = inventory
    return {"packages":reports, "inventories":inventories,
            "scope":"Offline archive consistency and notice material only. No redistribution clearance or proof of binary origin."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--include-compact", action="store_true")
    mode.add_argument("--portable-pair", action="store_true", help="Check source + Personal + Compact without Connect")
    parser.add_argument("--report", type=Path, help="Write to a new report path")
    args = parser.parse_args()
    result = audit_pair(args.folder) if args.portable_pair else audit(args.folder, include_compact=args.include_compact)
    with (args.report or args.folder/"notices.json").open("x", encoding="utf8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
    inventory = result["inventories"]["Personal"] if args.portable_pair else result["inventory"]
    print("Checked", len(result["packages"]), "packages", inventory["rust_targets"])
