"""Compare cold preview scheduling on synthetic 4K images, without the clipboard."""
import hashlib
import json
import os
from pathlib import Path
from random import Random
from statistics import median
import struct
import subprocess
import sys
import tempfile
import uuid
import zipfile


def worker(name, host, work):
    from verify_panel import verify_desktop

    verify_desktop(name)
    env = dict(os.environ, FD_PANEL_DESKTOP=name, LOCALAPPDATA=str(work / "isolated-profile"),
               APPDATA=str(work / "isolated-profile"))
    rows = {}
    for path in ("sync","background"):
        rows[path] = []
        for _ in range(3):
            env["FD_PREVIEW_PATH"] = path
            run = subprocess.run([host,"--ignored","--exact","history::cold_preview_response",
                                  "--nocapture"], cwd=work, env=env, capture_output=True, timeout=30)
            output = run.stdout.decode("utf-8", "replace") + run.stderr.decode("utf-8", "replace")
            if run.returncode:
                raise RuntimeError(output)
            line = next(line for line in output.splitlines() if "PREVIEW_METRICS " in line)
            fields = dict(item.split("=", 1) for item in line.split("PREVIEW_METRICS ", 1)[1].split())
            rows[path].append({key: float(value) for key,value in fields.items()})
    return {path: {"runs": group, "median": {key: median(row[key] for row in group) for key in group[0]}}
            for path,group in rows.items()}


def run_private(host, work):
    import win32event
    import win32process
    import win32service

    name = "FlowDeck" + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, 0x1ff, None)
    try:
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = name
        args = [sys.executable,"-B",str(Path(__file__).resolve()),"--worker",name,str(host),str(work)]
        proc, thread, _, _ = win32process.CreateProcess(
            sys.executable, subprocess.list2cmdline(args), None, None, False,
            subprocess.CREATE_NO_WINDOW, None, str(work), startup,
        )
        thread.Close()
        try:
            if win32event.WaitForSingleObject(proc, 90000) != 0:
                win32process.TerminateProcess(proc, 1)
                win32event.WaitForSingleObject(proc, 5000)
                raise TimeoutError("Preview probe did not finish")
            if win32process.GetExitCodeProcess(proc):
                raise RuntimeError((work / "error.log").read_text(encoding="utf-8"))
        finally:
            proc.Close()
        return json.loads((work / "metrics.json").read_text(encoding="utf-8"))
    finally:
        desktop.CloseDesktop()


def verify(archive, host, report):
    from verify_memory import setup_4k

    results = {}
    with tempfile.TemporaryDirectory(prefix="fd-preview-response-") as tmp:
        for pattern in ("compressible", "noise"):
            work = Path(tmp) / pattern
            work.mkdir()
            with zipfile.ZipFile(archive) as package:
                exe = Path(package.extract("FlowDeck.exe", work))
            if pattern == "compressible":
                setup_4k(exe)
            else:
                profile = work / "isolated-profile"
                profile.mkdir()
                width,height = 3840,2160
                bgra = bytearray(Random(615).randbytes(width*height*4))
                bgra[3::4] = b"\xff"*(width*height)
                fixture = struct.pack("<IBIII",1,0,width,height,len(bgra))+bgra
                env = dict(os.environ,LOCALAPPDATA=str(profile),APPDATA=str(profile))
                subprocess.run([exe,"--history-restore"],env=env,cwd=work,input=fixture,
                               check=True,timeout=40,capture_output=True)
                data = subprocess.check_output([exe,"--history-export"],env=env,cwd=work,
                                               input=b"\x03",timeout=40)
                assert hashlib.sha256(data).digest()==hashlib.sha256(fixture).digest()
            results[pattern] = run_private(host, work)
    report.write_text(json.dumps(results,indent=2)+"\n",encoding="utf-8")
    for pattern,modes in results.items():
        print(pattern,{label:row["median"] for label,row in modes.items()})


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        import traceback

        work = Path(sys.argv[4])
        try:
            metrics = worker(sys.argv[2], Path(sys.argv[3]), work)
            (work / "metrics.json").write_text(json.dumps(metrics),encoding="utf-8")
        except Exception:
            (work / "error.log").write_text(traceback.format_exc(),encoding="utf-8")
            raise
    else:
        verify(Path(sys.argv[1]),Path(sys.argv[2]).resolve(strict=True),Path(sys.argv[3]))
