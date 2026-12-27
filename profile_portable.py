"""Measure packaged Windows resident processes without registering a Shell icon."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import hashlib
import json
import os
import subprocess
import time
import uuid
import win32api
import win32job
from package import audit_archive

OUT=Path(__file__).resolve().parents[1]

def measure(folder,offline,*,launch_from=None):
    work=folder if launch_from is None else launch_from
    env={key:os.environ[key] for key in ("SystemRoot","WINDIR","COMSPEC","TMP","TEMP")}
    env.update(PATH=str(Path(env["SystemRoot"])/"System32"),
               LOCALAPPDATA=str(work/"isolated-profile"),APPDATA=str(work/"isolated-profile"),
               FLOWDECK_PROFILE_NO_TRAY="1")
    if launch_from is not None:
        env.update(USERPROFILE=str(work/"isolated-profile"),TMP=str(work),TEMP=str(work))
    if offline:
        from PIL import Image,ImageDraw,ImageFont
        image=Image.new("RGB",(700,180),"white")
        ImageDraw.Draw(image).text((40,45),"Open the file.",fill="black",font=ImageFont.truetype("arial.ttf",64))
        sample=work/"sample.png"
        image.save(sample)
        env["FLOWDECK_PROFILE_IMAGE"]=str(sample)
    job=win32job.CreateJobObject(None,"FlowDeck-profile-"+uuid.uuid4().hex)
    limits=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job,win32job.JobObjectExtendedLimitInformation,limits)
    log=work/"run.resident"
    stages=["cold","warm"]+(["post_translation"] if offline else [])
    samples={}
    try:
        with subprocess.Popen([folder/"FlowDeck.exe","--benchmark",log],cwd=work,env=env,
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            handle=win32api.OpenProcess(0x101,False,proc.pid)
            try:
                win32job.AssignProcessToJobObject(job,handle)
            finally:
                handle.Close()
            deadline=time.monotonic()+120
            returned_to_main=False
            while proc.poll() is None:
                current=win32job.QueryInformationJobObject(job,win32job.JobObjectBasicAccountingInformation)
                if current["TotalProcesses"]>1 and current["ActiveProcesses"]==1:
                    returned_to_main=True
                if time.monotonic()>deadline:
                    win32job.TerminateJobObject(job,1)
                    raise TimeoutError("tray profile timed out")
                time.sleep(.2)
            if proc.returncode:
                raise RuntimeError(f"Benchmark exited with {proc.returncode}")
        stats=win32job.QueryInformationJobObject(job,win32job.JobObjectBasicAccountingInformation)
        limits=win32job.QueryInformationJobObject(job,win32job.JobObjectExtendedLimitInformation)
        if stats["ActiveProcesses"] or (stats["TotalProcesses"]>1)!=offline or returned_to_main!=offline:
            raise RuntimeError("unexpected helper lifetime")
        for line in log.read_text(encoding="utf8").splitlines():
            fields=dict(pair.split("=",1) for pair in line.split())
            stage=fields.pop("stage")
            samples[stage]={k:float(v) for k,v in fields.items()}
            if samples[stage]["seconds"]<4.9:
                raise RuntimeError("incomplete sample")
        if list(samples)!=stages:
            raise ValueError("missing profile phase")
        return dict(stages=samples,processes=stats["TotalProcesses"],remaining=stats["ActiveProcesses"],returned_to_main=returned_to_main,
                    peak_job_mib=round(limits["PeakJobMemoryUsed"]/1048576,2))
    finally:
        job.Close()

def profile_history(personal=False, *, compact=False, packages=OUT):
    """Measure full history on a private desktop using the release executable."""
    import pywintypes,win32con,win32event,win32file,win32process,win32service
    packages=packages.resolve()
    results={}
    name="FlowDeckHistory"+uuid.uuid4().hex
    desktop=win32service.CreateDesktop(name,0,0x1ff,None)
    try:
        for edition in (("Compact",) if compact else ("Personal",) if personal else ("Basic","Basic-MSVC")):
            archive=packages/f"FlowDeck-{edition}.zip"
            audit_archive(archive)
            with TemporaryDirectory(dir=packages) as temp, ZipFile(archive) as z:
                folder=Path(temp)/"历史 测试"
                z.extractall(folder)
                exe=folder/"FlowDeck.exe"
                log=folder/"run.history"
                env={key:os.environ[key] for key in ("SystemRoot","WINDIR","COMSPEC")}
                env.update(PATH=str(Path(env["SystemRoot"])/"System32"),TEMP=temp,TMP=temp,
                           LOCALAPPDATA=str(folder/"isolated-profile"),APPDATA=str(folder/"isolated-profile"))
                startup=win32process.STARTUPINFO()
                startup.lpDesktop=name
                env["USERPROFILE"]=env["LOCALAPPDATA"]
                def launch(output,dpi=96,page=0):
                    args=[str(exe),"--benchmark",str(output),str(dpi),str(page)]
                    diagnostics=folder/"benchmark.stderr"
                    inheritable=pywintypes.SECURITY_ATTRIBUTES()
                    inheritable.bInheritHandle=True
                    loghandle=win32file.CreateFile(str(diagnostics),win32con.GENERIC_WRITE,
                        win32con.FILE_SHARE_READ,inheritable,win32con.CREATE_ALWAYS,0,None)
                    inputhandle=win32file.CreateFile("NUL",win32con.GENERIC_READ,
                        win32con.FILE_SHARE_READ,inheritable,win32con.OPEN_EXISTING,0,None)
                    try:
                        startup.dwFlags|=win32con.STARTF_USESTDHANDLES
                        startup.hStdInput=inputhandle
                        startup.hStdOutput=startup.hStdError=loghandle
                        proc,thread,_,_=win32process.CreateProcess(str(exe),subprocess.list2cmdline(args),
                            None,None,True,subprocess.CREATE_NO_WINDOW,env,str(folder),startup)
                    finally:
                        inputhandle.Close()
                        loghandle.Close()
                    thread.Close()
                    try:
                        if win32event.WaitForSingleObject(proc,120000)!=0:
                            win32process.TerminateProcess(proc,1)
                            win32event.WaitForSingleObject(proc,5000)
                            raise TimeoutError(edition)
                        code=win32process.GetExitCodeProcess(proc)
                        if code:
                            detail=diagnostics.read_text(encoding="utf8",errors="replace")[-4000:]
                            raise RuntimeError(f"{edition} {output.name} exited with {code}\n{detail}")
                    finally:
                        proc.Close()
                launch(log)
                fields=log.read_text(encoding="utf8").split()
                if not fields or fields.pop()!="PASS":raise ValueError("history checks incomplete")
                metrics={k:float(v) for k,v in (field.split("=",1) for field in fields)}
                if list(Path(temp).glob("flowdeck-synthetic-*")):
                    raise RuntimeError("temporary history was not removed")
                with archive.open("rb") as source:
                    digest=hashlib.file_digest(source,"sha256").hexdigest()
                results[edition]=dict(metrics=metrics,sha256=digest,
                    exe_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
                if personal or compact:
                    results[edition].update(desktop_checks(folder,launch,log,compact=compact,packages=packages))
                print(edition,metrics,flush=True)
    finally:
        desktop.CloseDesktop()
    data=dict(scope="Private desktop, synthetic 100 images + 100 texts + 1 pinned text. No clipboard access. Memory in MiB. Idle measured five seconds after hiding history.",editions=results)
    if personal or compact:
        from verify_history_capacity import verify
        verify(archive)
        with archive.open("rb") as source:
            if hashlib.file_digest(source,"sha256").hexdigest()!=digest:
                raise ValueError("Archive changed during history checks")
        data.update(sha256=digest,export_counts=[205,5,200])
    with TemporaryDirectory(dir=packages) as temp:
        report=Path(temp)/(f"FlowDeck-{edition}-desktop.json" if personal or compact else "FlowDeck-profile-history.json")
        report.write_text(json.dumps(data,indent=2),encoding="utf8")
        report.replace(packages/report.name)

def desktop_checks(folder,launch,log,*,compact=False,packages=OUT):
    from PIL import Image
    search=folder/"actions.search"
    launch(search)
    stats={k:float(v) for k,v in (pair.split("=") for pair in search.read_text().split())}
    if stats["cycles"]!=50 or stats["labels"]<=0:
        raise ValueError("Incomplete search benchmark")
    frames={}
    history_by_dpi={}
    for dpi in (96,120,144,168,192):
        if dpi!=96:
            log=folder/f"large-{dpi}.history"
            launch(log,dpi)
        fields=log.read_text(encoding="utf8").split()
        if not fields or fields.pop()!="PASS":
            raise ValueError(f"History incomplete at {dpi} DPI")
        history_by_dpi[str(dpi)]={k:float(v) for k,v in (field.split("=",1) for field in fields)}
        if list(folder.parent.glob("flowdeck-synthetic-*")):
            raise RuntimeError(f"Temporary history left behind at {dpi} DPI")
        panel=folder/"panel.bmp"
        launch(panel,dpi)
        second=folder/"second.bmp"
        launch(second,dpi,1)
        def px(n):
            return (n*dpi+48)//96
        with Image.open(panel) as a, Image.open(second) as b:
            if a.size!=b.size or a.crop((0,0,a.width,px(220))).tobytes()!=b.crop((0,0,b.width,px(220))).tobytes():
                raise ValueError("Fixed actions changed when switching pages")
            region=(0,px(260),a.width,a.height)
            if a.crop(region).tobytes()==b.crop(region).tobytes():
                raise ValueError("Only page indicator changed")
        for view,path in (("panel",panel),("second",second),("history",Path(str(log)+".bmp")),
                          ("draft",Path(str(log)+".draft.bmp"))):
            with Image.open(path) as image:
                image.load()
                if image.convert("L").getextrema()[0]>200:
                    raise ValueError("Empty "+view)
                if dpi!=96 and list(image.size)!=[px(v) for v in frames[view+"96"]["size"]]:
                    raise ValueError(f"Unexpected {dpi} DPI scaling for {view}: {image.size}")
                key=view+str(dpi)
                frames[key]=dict(size=list(image.size),pixels=hashlib.sha256(image.tobytes()).hexdigest())
                prefix="FlowDeck-Compact-Synthetic-" if compact else "FlowDeck-Synthetic-"
                image.save(packages/(prefix+key+".png"))
        if len({frames[v+str(dpi)]["pixels"] for v in ("panel","second","history","draft")})!=4:
            raise ValueError("Repeated views")
    return dict(search=stats,frames=frames,history_by_dpi=history_by_dpi)


def profile(documents=False, *, portable=False, packages=OUT):
    results={}
    exe_digest=None
    editions=["Personal","Compact"] if portable else ["Basic","OCR","Offline"]
    if documents:editions.insert(2,"Documents")
    with ZipFile(packages/"FlowDeck-Connect.zip") as core:
        common={name:hashlib.sha256(core.read(name)).digest() for name in core.namelist()
                if name=="FlowDeck.exe" or name.startswith("src/") and name.endswith(".py")}
    for edition in editions:
        archive=packages/f"FlowDeck-{edition}.zip"
        audit_archive(archive)
        with TemporaryDirectory(dir=packages) as temp, ZipFile(archive) as z:
            for name,expected in common.items():
                if hashlib.sha256(z.read(name)).digest()!=expected:
                    raise RuntimeError(f"{edition} does not match Connect: {name}")
            folder=Path(temp)/"独立 运行"
            z.extractall(folder)
            digest=hashlib.sha256((folder/"FlowDeck.exe").read_bytes()).hexdigest()
            if exe_digest and exe_digest!=digest:
                raise RuntimeError("candidate executables do not match")
            exe_digest=digest
            result=measure(folder,edition in ("Offline","Personal"))
            result.update(zip_mib=round(archive.stat().st_size/1048576,2),
                          expanded_mib=round(sum(i.file_size for i in z.infolist())/1048576,2))
            with archive.open("rb") as f:
                result["sha256"]=hashlib.file_digest(f,"sha256").hexdigest()
            results[edition]=result
            print(edition,result,flush=True)
    data=dict(exe_sha256=exe_digest,common_files_verified=len(common),scope="Isolated tray, empty history, hooks/hotkeys/listener disabled; CPU percent of one logical core",editions=results)
    with TemporaryDirectory(dir=packages) as temp:
        report=Path(temp)/"FlowDeck-profile.json"
        report.write_text(json.dumps(data,indent=2),encoding="utf8")
        report.replace(packages/report.name)

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--documents",action="store_true",help="Include the Documents candidate")
    mode.add_argument("--history",action="store_true",help="Run only the full history benchmark on GNU and MSVC Basic")
    mode.add_argument("--personal-desktop",action="store_true",help="Verify Personal history and panel views on an isolated desktop")
    mode.add_argument("--compact-desktop",action="store_true",help="Verify Compact history and panel views on an isolated desktop")
    mode.add_argument("--portable-resident",action="store_true",help="Compare Personal and Compact resident memory")
    parser.add_argument("--packages",type=Path,default=OUT)
    args=parser.parse_args()
    if args.personal_desktop or args.compact_desktop or args.history:
        profile_history(args.personal_desktop,compact=args.compact_desktop,packages=args.packages)
    else:
        profile(args.documents,portable=args.portable_resident,packages=args.packages)
