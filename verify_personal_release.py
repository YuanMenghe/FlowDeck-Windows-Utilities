"""Tie portable checks to one exact archive. Run from the developer workspace."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parent
OUT=ROOT.parent
SUITES={
    "siyuan": ("verify_portable_siyuan.py","--browser-personal"),
    "documents": ("verify_personal_documents.py",),
    "translation": ("verify_office_roundtrip.py","--personal"),
    "window": ("verify_personal_window.py",),
    "audio": ("verify_personal_audio.py",),
    "move": ("verify_personal_move.py",),
    "desktop": ("profile_portable.py","--personal-desktop"),
    "files": ("verify_personal_files.py",),
    "cache": ("verify_cache_sessions.py","--personal"),
    "local-cache": ("verify_cache_sessions.py","--personal","--real-offline"),
    "harness": ("verify_portable_harness.py","Personal"),
    "transfer": ("verify_settings_transfer.py","--personal"),
    "private": ("verify_private_transfer.py",),
}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def evidence(name,expected):
    path=OUT/("FlowDeck-private-transfer.json" if name=="private"
              else "FlowDeck-Personal-"+name+".json" if name else "FlowDeck-Personal.json")
    data=json.loads(path.read_text("utf8"))
    if name in ("private","transfer","siyuan"):
        actual=data["packages"]["Personal"]
    elif name=="cache":
        actual=data["editions"]["Personal"]["sha256"]
    elif name=="documents":
        actual=data["package"]
    else:
        actual=data["sha256"]
    if actual!=expected:
        raise ValueError("report refers to a different package")
    if name=="documents":
        reading={".md",".html",".epub",".mobi"}
        editable={".docx",".pptx",".xlsx"}
        routes={src+" -> "+fmt for src,formats in [
            (".docx",reading),(".png",reading|editable|{".pdf"}),(".pdf",reading|editable)]
            for fmt in formats}
        if set(data["output_bytes"])!=routes or not all(v>0 for v in data["output_bytes"].values()):
            raise ValueError("missing conversion evidence")
    elif name in ("translation","render"):
        if (data["edition"]!="Personal" or set(data["formats"])!={"docx","pptx","xlsx"}
                or data["originals_unchanged"]!=6 or data["comparison_preserved"] is not True
                or data["glossary"]["word_header_and_excel_title"]!="Study report"
                or data["glossary"]["imported_tsv_saved_txt"] is not True):
            raise ValueError("missing same-format translation evidence")
        for direction in ("zh","en"):
            texts=data["translations"][direction]
            if len(texts)!=5 or not all(texts) or texts[2].count("12.5 mg/L")!=1:
                raise ValueError("missing translated text or measurement")
            if name=="render":
                metrics=data["render"][direction]
                for app,count in (("word",6),("excel",4),("slides",1)):
                    item=metrics[app]
                    if item["pages"]!=1 or item["images"]<1 or item["matched"]!=count:
                        raise ValueError("missing Office output")
                extent=metrics["ppt_text_pt"]
                space=metrics["ppt_space_pt"]
                if len(extent)!=2 or len(space)!=2 or any(a>b+1 for a,b in zip(extent,space)):
                    raise ValueError("PowerPoint overflow")
                if direction=="en" and (metrics["excel_narrow"]["clipped"] is not False
                        or metrics["excel_narrow"]["wrapped"] is not True
                        or metrics["comparison"]["full_text"] is not True):
                    raise ValueError("missing narrow cell evidence")
    elif name=="cache":
        cache=data["editions"]["Personal"]
        if (cache["retained_after"],cache["evicted_after"],cache["sequential_hosts"])!=(50,51,2):
            raise ValueError("unexpected cache limits")
    elif name=="files":
        from verify_personal_files import TESTS
        if (data["tests"]!=TESTS or data["copy_modes"]!=3 or not data["synthetic"]
                or data["clipboard"]!="intercepted" or data["snapshots"]!=["original","renamed","restored"]):
            raise ValueError("missing file tool evidence")
    elif name=="desktop":
        desktop=data["editions"]["Personal"]
        if (desktop["sha256"]!=expected or data["export_counts"]!=[205,5,200]
                or desktop["search"]["cycles"]!=50 or desktop["search"]["labels"]<=0):
            raise ValueError("missing desktop interaction evidence")
        for dpi in (96,192):
            for view in ("panel","second","history","draft"):
                key=view+str(dpi)
                from PIL import Image
                frame=desktop["frames"][key]
                with Image.open(OUT/("FlowDeck-Synthetic-"+key+".png")) as image:
                    if list(image.size)!=frame["size"] or hashlib.sha256(image.tobytes()).hexdigest()!=frame["pixels"]:
                        raise ValueError("desktop preview changed")
    elif name=="move":
        runs=data["runs"]
        loaded=data["loaded"]
        required={"vcruntime140.dll","vcruntime140_1.dll","msvcp140.dll","ctranslate2.dll"}
        if (not required.issubset(loaded) or not all(any(name.startswith(prefix) for name in loaded)
                for prefix in ("libscipy_openblas","msvcp140-","vcomp140-"))
                or not all(path.startswith(("runtime/","translation/")) and ".." not in Path(path).parts
                           and Path(path).name==name for name,path in loaded.items())):
            raise ValueError("missing bundled DLL evidence")
        if (set(runs)!={"original","moved","restart"} or data["unchanged"] is not True
                or data["profiles"]!=2 or data["external_cwd"] is not True or data["files"]<=0):
            raise ValueError("missing relocation evidence")
        for run in runs.values():
            if (run["remaining"] or not run["returned_to_main"] or run["processes"]<2
                    or set(run["stages"])!={"cold","warm","post_translation"}):
                raise ValueError("incomplete launch after relocation")
    elif name=="window":
        if data["embedded"] is not True or data["removal_and_recovery"]!=3 or set(data["tests"]) != {
                "window_picker", "follow_window", "reused_handle", "sharing_lock"}:
            raise ValueError("missing window recording coverage")
    elif name=="audio":
        from zipfile import ZipFile
        with ZipFile(OUT/'FlowDeck-Personal.zip') as z:
            helper=hashlib.sha256(z.read('tools/flowdeck-audio.exe')).hexdigest()
        a,b=data["durations"]
        if (data["helper_sha256"]!=helper or data["tests"]<18 or data["stream"]!="mock"
                or data["stop"]!="pipe EOF" or a!=b or not .3<=a<6):
            raise ValueError("missing application audio checks")
    elif name=="local-cache":
        phases={
            "offline-first-fill":[[i,1,0] for i in range(50)],
            "offline-first-read":[[0,0,1],[49,0,1],[50,1,0]],
            "offline-first-evict":[[1,0,1],[50,0,1],[0,1,0],[1,1,0]],
            "offline-first-empty":[[0,1,0]],
            "offline-restart-empty":[[0,1,0]],
        }
        if (data["simulated_model"] is not False or data["phases"]!=phases
                or (data["inference_calls"],data["cache_hits"])!=(55,4)):
            raise ValueError("unexpected offline cache behavior")
    elif name=="harness":
        providers={"OpenCode","DSH","Codex"}
        if (data["consent_and_batch_cancel"]!=7 or set(data["real_cli_with_mock_response"])!=providers
                or set(data["running_cancel"])!=providers):
            raise ValueError("missing provider evidence")
    elif name=="siyuan":
        if set(data["extensions"])!={"web","markdown","consent","zip-default","zip-pdf","changed-pdf","docx"}:
            raise ValueError("missing offline export coverage")
        if data["service"]!="loopback" or set(data["themes"])!={"浅色","暖纸","深色"}:
            raise ValueError("unexpected browser coverage")
    elif name in ("private","transfer"):
        routes={tuple(pair) for pair in data["routes"]}
        required=({("Basic-MSVC","Personal"),("Personal","Basic-MSVC")} if name=="private" else
                  {("Personal","Personal-copy"),("Basic","Personal"),("Personal-copy","Basic")})
        checks=({"200 recent + 4 pinned","select recent text + pinned images","wrong password",
                 "changed preview","nonempty history preserved","reopen","selected screenshots",
                 "pin position, zoom, opacity, lock and pixels"} if name=="private" else
                {"sidecar","manual export","manual import","truncated input rejected","cancel",
                 "decline","clean install","populated install","six sections after restart",
                 "backup restore after restart","private markers excluded"})
        if routes!=required or set(data["checks"])!=checks:
            raise ValueError("missing transfer evidence")
        peer="Basic-MSVC" if name=="private" else "Basic"
        if data["packages"][peer]!=digest(OUT/f"FlowDeck-{peer}.zip"):
            raise ValueError("transfer test used a different peer package")
    elif not name and (data["profile"]["remaining"] or not data["profile"]["returned_to_main"]):
        raise ValueError("unexpected helper lifetime")
    return {"file":path.name,"report_sha256":digest(path)}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--check-office",action="store_true",
                        help="Require matching native render evidence from verify_office_roundtrip.py --personal --office. Does not start Office.")
    parser.add_argument("--run",nargs="+",choices=[*SUITES,"all"],
                        help="Run selected suites before checking every report. Default only checks digests.")
    args=parser.parse_args()
    if not __debug__ or os.getenv("PYTHONOPTIMIZE"):
        raise SystemExit("Assertions required")
    selected=args.run or []
    package=OUT/"FlowDeck-Personal.zip"
    expected=digest(package)
    report={"archive":package.name,"sha256":expected,"build":evidence("",expected),
            "reports":{},"issues":{},"scope":"Local fixtures, isolated profiles, real offline translation, simulated remote AI and SiYuan services"}
    for name,cmd in SUITES.items():
        try:
            if name in selected or "all" in selected:
                print("Running",name,flush=True)
                start=time.monotonic()
                subprocess.run([sys.executable,"-B","-u","-X","utf8",*cmd],cwd=ROOT,check=True,timeout=1000)
                print("Completed",name,round(time.monotonic()-start,1),"s",flush=True)
            report["reports"][name]=evidence(name,expected)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
            report["issues"][name]=type(exc).__name__
            print("CHECK FAILED",name,type(exc).__name__,flush=True)
    if args.check_office:
        try:
            report["office_render"]=evidence("render",expected)
            def translated(name):
                path=OUT/("FlowDeck-Personal-"+name+".json")
                return json.loads(path.read_text("utf8"))["translations"]
            if translated("render")!=translated("translation"):
                raise ValueError("Rendered translations do not match the checked documents")
            print("PASS installed Office render evidence")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            report["issues"]["render"]=type(exc).__name__
            print("CHECK FAILED render",type(exc).__name__,flush=True)
    if digest(package)!=expected:
        raise SystemExit("Package changed during verification")
    target=OUT/"FlowDeck-Personal-checks.json"
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        tmp=Path(folder)/"checks.json"
        tmp.write_text(json.dumps(report,indent=2),"utf8")
        tmp.replace(target)
    if report["issues"]:
        raise SystemExit(1)
    print("PASS",len(SUITES),"report digests match",expected)


if __name__=="__main__":
    main()
