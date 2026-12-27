"""Collect Windows release dependency notices offline using Python 3.11+ and Cargo."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import tomllib
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from package import audit_archive

ROOT = Path(__file__).resolve().parent
TARGETS = ("x86_64-pc-windows-gnu","x86_64-pc-windows-msvc")
NAME = "FlowDeck-Rust-notices.zip"
EXTRA = ROOT/"third_party"/"rust"
NOTICE = re.compile(r"^(?:licen[cs]es?|unlicense|copying|copyright|notice)(?:$|[._-])", re.I)


def selected(target=TARGETS[0], *, audio=False):
    tree = subprocess.check_output(
        ["cargo", "tree", "--offline", "--locked", "--target", target,
         "-e", "normal,build", "--prefix", "none", "--format", "{p}"],
        cwd=ROOT/"audio" if audio else ROOT, encoding="utf8")
    lines = tree.splitlines()
    if not lines or not lines[0].startswith("flowdeck-audio v" if audio else "flowdeck-abc v"):
        raise ValueError("Unexpected workspace root")
    result = set()
    for line in lines[1:]:
        match = re.fullmatch(r"([\w-]+) v([\w.+-]+)(?: \(proc-macro\))?(?: \(\*\))?", line)
        if not match:
            raise ValueError("Unexpected dependency source or Cargo format")
        result.add("-".join(match.groups()))
    if not result:
        raise ValueError("Empty dependency tree")
    return result


def put(z, name, data):
    z.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def collect(z, cache, key, checksum):
    for archive in cache.glob("*/"+key+".crate"):
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                continue
            stream.seek(0)
            with tarfile.open(fileobj=stream, mode="r:gz") as crate:
                manifest = crate.extractfile(key+"/Cargo.toml").read().decode("utf8")
                pkg = tomllib.loads(manifest)["package"]
                if pkg["name"]+"-"+pkg["version"] != key:
                    raise ValueError(key)
                files = {}
                for member in crate:
                    if not member.isfile():
                        continue
                    path = PurePosixPath(member.name)
                    if (path.parts[0] != key or ".." in path.parts
                            or any(c in member.name for c in ":\\")):
                        raise ValueError(key)
                    relative = path.relative_to(key).as_posix()
                    if not (NOTICE.match(path.name) or path.name.lower().endswith(".license")
                            or path.parts[1].lower() == "licenses"
                            or relative == pkg.get("license-file")):
                        continue
                    raw = crate.extractfile(member).read()
                    if not raw.strip():
                        raise ValueError(member.name)
                    files[relative] = hashlib.sha256(raw).hexdigest()
                    put(z, member.name, raw)
                vcs=key+"/.cargo_vcs_info.json"
                revision=None
                if vcs in crate.getnames():
                    revision=json.load(crate.extractfile(vcs)).get("git",{}).get("sha1")
                if key=="const-field-offset-macro-0.1.5":
                    header=crate.extractfile(key+"/macro.rs").read().splitlines()[:2]
                    if not header[0].startswith(b"// Copyright") or b"SPDX-" not in header[1]:
                        raise ValueError("Missing source attribution")
                    raw=b"\n".join(header)+b"\n"
                    put(z,key+"/source-credit.txt",raw)
                    files["source-credit.txt"]=hashlib.sha256(raw).hexdigest()
                return dict(crate_sha256=checksum, license=pkg.get("license"), revision=revision,
                            repository=pkg.get("repository"), files_sha256=files)
    raise ValueError("No matching cached Cargo archive for "+key)


def upstream():
    manifest=json.loads((EXTRA/"upstream.json").read_bytes())
    for name,meta in manifest.items():
        if not re.fullmatch(r"[0-9a-f]{40}/[a-zA-Z0-9.-]+",name):
            raise ValueError("Bad notice path")
        revision,filename=name.split("/")
        if filename in (".","..") or not meta["url"].startswith("https://raw.githubusercontent.com/") or (
                "/"+revision+"/" not in meta["url"] or not meta["url"].endswith("/"+filename)):
            raise ValueError(name)
        data=(EXTRA/name).read_bytes()
        if (hashlib.sha256(data).hexdigest()!=meta["sha256"] or
                hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()!=meta["blob"]):
            raise ValueError("Upstream notice changed: "+name)
    return manifest


def dependencies(*locks):
    entries={}
    for lock in locks:
        for p in tomllib.loads(lock.decode("utf8"))["package"]:
            if "source" not in p:
                continue
            key=p["name"]+"-"+p["version"]
            if p["source"]!="registry+https://github.com/rust-lang/crates.io-index":
                raise ValueError("Unsupported source for "+key)
            if entries.setdefault(key,p["checksum"])!=p["checksum"]:
                raise ValueError("Conflicting checksums for "+key)
    return entries


def verify(bundle,lock,targets,*,audio_lock=None):
    with ZipFile(bundle) as z:
        report=json.loads(z.read("index.json"))
        if report["lock_sha256"]!=hashlib.sha256(lock).hexdigest():
            raise ValueError("Rust notices do not match Cargo.lock")
        if not targets or not set(targets)<=set(TARGETS) or set(targets)!=set(report["targets"]):
            raise ValueError("Rust notice targets differ")
        checksums=dependencies(lock)
        if audio_lock is not None:
            if report.get("audio_lock_sha256")!=hashlib.sha256(audio_lock).hexdigest():
                raise ValueError("Rust notices do not match audio/Cargo.lock")
            audio_entries=dependencies(audio_lock)
            checksums=dependencies(lock,audio_lock)
            if set(report.get("audio_targets",{}))!=set(targets):
                raise ValueError("Missing audio targets")
            for target in targets:
                audio=set(report["audio_targets"][target])
                if not audio or not audio<=audio_entries.keys() or not audio<=set(report["targets"][target]):
                    raise ValueError("Incomplete audio dependency coverage")
        expected={"index.json","README.txt"}
        if set(report["packages"])!=set().union(*report["targets"].values()):
            raise ValueError("Incomplete dependency coverage")
        for target in targets:
            if not report["targets"][target]:raise ValueError("Missing dependency tree")
        missing=[]
        origins=upstream()
        for key,item in report["packages"].items():
            if checksums[key]!=item["crate_sha256"]:raise ValueError(key)
            if not item["files_sha256"]:missing.append(key)
            for path,digest in item["files_sha256"].items():
                name=key+"/"+path
                expected.add(name)
                if hashlib.sha256(z.read(name)).hexdigest()!=digest:raise ValueError(name)
                if path.startswith("upstream/"):
                    entry=origins[item["revision"]+"/"+path.split("/")[1]]
                    if item["upstream"][path]!=entry or digest!=entry["sha256"]:raise ValueError(name)
        if sorted(missing)!=sorted(report["no_notice_file_found"]):raise ValueError("Incomplete gap list")
        if sorted(expected)!=sorted(z.namelist()) or z.testzip():raise ValueError("Unexpected notice contents")
        return report


def build(output,targets=TARGETS):
    cache = Path(os.getenv("CARGO_HOME", Path.home()/".cargo"))/"registry"/"cache"
    lock = (ROOT/"Cargo.lock").read_bytes()
    audio_lock=(ROOT/"audio/Cargo.lock").read_bytes()
    audio_trees={target:sorted(selected(target,audio=True)) for target in targets}
    trees={target:sorted(selected(target).union(audio_trees[target])) for target in targets}
    wanted=set().union(*trees.values())
    entries={k:v for k,v in dependencies(lock,audio_lock).items() if k in wanted}
    if wanted != entries.keys():
        raise ValueError("Mismatch between Cargo.lock and cargo tree")
    report = dict(targets=trees, scope="main and audio, default features, normal and build dependencies",
                  audio_targets=audio_trees,audio_lock_sha256=hashlib.sha256(audio_lock).hexdigest(),
                  lock_sha256=hashlib.sha256(lock).hexdigest(), packages={})
    with tempfile.TemporaryDirectory(dir=output) as temp:
        bundle = Path(temp)/NAME
        with ZipFile(bundle, "x") as z:
            for key, checksum in sorted(entries.items()):
                report["packages"][key] = collect(z, cache, key, checksum)
            origins=upstream()
            report["no_standalone_crate_notice"]=[]
            for key,item in report["packages"].items():
                files=item["files_sha256"]
                if set(files)-{"source-credit.txt"}:continue
                report["no_standalone_crate_notice"].append(key)
                item["upstream"]={}
                for name,meta in origins.items():
                    revision,filename=name.split("/")
                    if revision!=item["revision"]:continue
                    dest="upstream/"+filename
                    put(z,key+"/"+dest,(EXTRA/name).read_bytes())
                    files[dest]=meta["sha256"]
                    item["upstream"][dest]=meta
            missing = [k for k, v in report["packages"].items() if not v["files_sha256"]]
            report["no_notice_file_found"] = missing
            put(z, "index.json", json.dumps(report, indent=2).encode())
            put(z, "README.txt", ("FlowDeck Windows x64 构建依赖清单\n"
                "index.json 记录包版本、Cargo 声明、缓存包和原文件的 SHA-256。"
                "范围包含构建工具和依赖包内的附属声明，不能据此判断实际静态链接内容。"
                "upstream 子目录为按发布时提交号补充的上游原文。来源和 Git 对象编号见索引。"
                "主程序和录音助手分别记录锁文件摘要，第三方条款仍需人工核查。\n原始 crate 未附独立声明的包\n"
                + "\n".join(report["no_standalone_crate_notice"])
                + "\n补充后仍未找到声明的包\n"+("\n".join(missing) or "无")).encode("utf-8-sig"))
        audit_archive(bundle)
        verify(bundle,lock,targets,audio_lock=audio_lock)
        with ZipFile(bundle) as z:
            print(len(entries), "packages,", len(z.namelist())-2, "notice files")
        print("Without a standalone file in crate:", report["no_standalone_crate_notice"])
        print("Without collected material:", missing)
        return bundle.replace(output/bundle.name)


if __name__ == "__main__":
    build(ROOT.parent)
