"""Check the Rust test host against packaged Python runtimes."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent


def test_host():
    result = subprocess.run(["cargo","test","--release","--offline","--no-run","--message-format=json"],
                            cwd=ROOT, capture_output=True, check=True)
    hosts = [event["executable"] for event in map(json.loads,result.stdout.splitlines())
             if event.get("reason")=="compiler-artifact" and event.get("executable")
             and event["profile"]["test"] and "bin" in event["target"]["kind"]]
    assert len(hosts) == 1
    return hosts[0]


def check(exe, edition, *, offline=False, packages=ROOT.parent):
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as folder:
        root = Path(folder)
        path=packages/f"FlowDeck-{edition}.zip"
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream,"sha256").hexdigest()
            if edition in ("Personal","Compact"):
                assert digest==json.loads(path.with_suffix(".json").read_text("utf8"))["sha256"]
            stream.seek(0)
            with zipfile.ZipFile(stream) as z:
                z.extractall(root)
        fixture = root / "src/cache_fixture.py"
        assert not fixture.exists()
        fixture.write_bytes((ROOT/"src/cache_fixture.py").read_bytes())
        profile, scratch = root/"profile", root/"scratch"
        profile.mkdir()
        scratch.mkdir()
        env = {k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),
                   LOCALAPPDATA=str(profile),APPDATA=str(profile),USERPROFILE=str(profile),
                   TEMP=str(scratch),TMP=str(scratch),
                   FLOWDECK_TEST_CELL_PYTHON=str(root/"runtime/python.exe"))
        if offline:
            env["FLOWDECK_REAL_OFFLINE_CACHE"]="1"
        print(edition, flush=True)
        result = subprocess.run([exe, "--ignored", "--exact", "notes::mixed_cache_sessions"],
                                env=env, cwd=root, timeout=360 if offline else 100, stdout=subprocess.PIPE)
        if result.returncode or b"1 passed" not in result.stdout:
            raise RuntimeError(result.stdout.decode("utf8",errors="replace"))
        if any(profile.rglob("*")) or any(scratch.rglob("*")):
            raise RuntimeError("Cache fixture left files in its user profile or temporary directory")
        with Path(exe).open("rb") as stream:
            host_sha = hashlib.file_digest(stream,"sha256").hexdigest()
        checked = dict(sha256=digest, host_sha256=host_sha, profile_and_scratch_empty=True)
        if offline:
            phases={p.stem:json.loads(p.read_text("utf8")) for p in root.glob("offline-*.json")}
            assert len(phases)==5
            return dict(**checked,simulated_model=False,phases=phases,
                        inference_calls=sum(r[1] for rows in phases.values() for r in rows),
                        cache_hits=sum(r[2] for rows in phases.values() for r in rows))
        return dict(**checked, sequential_hosts=2, helpers=5,
                    document_context=["provider","model","target","glossary","prompt_version"],
                    retained_after=50,evicted_after=51,cancelled_before_dispatch=True)


if __name__ == "__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--personal",action="store_true")
    parser.add_argument("--real-offline",action="store_true")
    parser.add_argument("--packages",type=Path,default=ROOT.parent)
    parser.add_argument("--edition",choices=("Basic","Basic-MSVC","OCR","Documents","Offline","Personal","Compact"))
    args=parser.parse_args()
    personal=args.personal
    if args.real_offline and args.edition not in (None,"Personal","Offline"):
        parser.error("Real offline inference requires Personal or Offline")
    host = test_host()
    if args.real_offline:
        edition=args.edition or ("Personal" if personal else "Offline")
        result=check(host,edition,offline=True,packages=args.packages)
        (args.packages/f"FlowDeck-{edition}-local-cache.json").write_text(json.dumps(result,indent=2),"utf8")
        print("PASS real inference",result["inference_calls"],"hits",result["cache_hits"])
        raise SystemExit(0)
    editions=("Personal",) if personal else ("Basic","Basic-MSVC","OCR","Documents","Offline")
    if args.edition:
        editions=(args.edition,)
    report = {v:check(host,v,packages=args.packages) for v in editions}
    filename=f"FlowDeck-{editions[0]}-cache.json" if len(editions)==1 else "FlowDeck-cache-sessions.json"
    (args.packages/filename).write_text(
        json.dumps(dict(simulated_model=True,rust_test_host=True,editions=report),indent=2),"utf8")
