"""Check private backup interoperability with synthetic data and packaged helpers only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

OUTPUT = Path(__file__).resolve().parent.parent
WORKER = r'''
import io, os, struct, sys
from pathlib import Path
from unittest import TestCase
from PIL import Image
sys.path.insert(0,str(Path.cwd()/"src"))
import private_history as history
import visual_transfer as visuals
check = TestCase()
profile = Path(os.environ["LOCALAPPDATA"])
assert profile.parent == Path.cwd().parent and history.EXE.resolve()==Path.cwd()/"FlowDeck.exe"
phase = sys.argv[1]
folder = Path(sys.argv[2])
assert folder.parent==profile.parent
password = "合成样本 local transfer 415"
wrong = "另一组测试口令 local 415"

def record(i, pinned=False):
    data = f"固定与最近记录 {i}".encode() if i%2==0 else bytes([i,100,120,255])*16
    size = 0 if i%2==0 else 4
    return struct.pack("<BIII",pinned,size,size,len(data))+data

def payload(records):
    return struct.pack("<I",len(records))+b"".join(records)

def exported():
    with history.worker(True) as proc:
        raw,_ = proc.communicate(bytes([3]),timeout=30)
        assert proc.returncode==0
        return raw

def snap():
    return {p.relative_to(profile):p.read_bytes() for p in profile.rglob("*") if p.is_file()}

all_items = [record(i,i>=200) for i in range(204)]
selected = [item for i,item in enumerate(all_items) if (i<200 and i%2==0) or (i>=200 and i%2==1)]
full, partial = folder/"全部.fdhist", folder/"部分.fdhist"
shots, pin = folder/"截图.fdshots",folder/"贴图.fdpin"
pin_data=visuals.HEADER.pack(b"FDP1",4,3,-1600,220,1.5,153,1)+bytes(range(48))
def sample(i):
    buf=io.BytesIO()
    Image.new("RGB",(12+i,24),(i*20,122,254)).save(buf,"PNG")
    return buf.getvalue()

if phase=="save":
    initial=profile/"seed.fdhist"
    with initial.open("xb") as f:
        history.seal(io.BytesIO(payload(all_items)),f,password)
    assert history.restore(initial,password)==204
    assert exported()==payload(all_items)
    assert history.backup(full,password,0x1f)==204
    assert history.backup(partial,password,0x19)==102
    files=[]
    for i in range(4):
        p=profile/f"私人图片{i}.png"
        p.write_bytes(sample(i))
        files.append(p)
    assert visuals.export_files(files[:3],shots,password)==3
    visuals.write_package(pin,password,visuals.PIN,pin_data)
    assert exported()==payload(all_items)
elif phase=="receive":
    before=snap()
    for package in (partial,full):
        with check.assertRaises(history.Error):history.preview(package,wrong)
        with check.assertRaises(history.Error):history.restore(package,wrong)
    with check.assertRaises(visuals.Error):visuals.restore_files(shots,profile/"wrong",wrong)
    with check.assertRaises(visuals.Error):visuals.read_package(pin,wrong,visuals.PIN)
    assert snap()==before and not (profile/"wrong").exists()
    preview=history.preview(partial,password)
    assert preview==history.Preview(100,0,0,2,preview.digest)
    with check.assertRaisesRegex(history.Error,"已变化"):history.restore(full,password,preview)
    assert snap()==before
    assert history.restore(partial,password,preview)==102
    assert exported()==payload(selected)
    with check.assertRaisesRegex(history.Error,"已有历史"):history.restore(full,password)
    assert exported()==payload(selected)
    images=visuals.inspect_shots(shots,password)
    assert len(images)==3
    out=profile/"选定"
    assert visuals.restore_selected(images,out,(0,2))==2
    assert sorted(p.name for p in out.iterdir())==["截图-001.png","截图-003.png"]
    assert [p.read_bytes() for p in sorted(out.iterdir())]==[sample(0),sample(2)]
    with check.assertRaises(FileExistsError):visuals.restore_selected(images,out,(1,))
    restored=visuals.read_package(pin,password,visuals.PIN)
    assert restored==pin_data and "已锁定" in visuals.pin_info(restored)
elif phase=="full":
    preview=history.preview(full,password)
    assert preview==history.Preview(100,100,2,2,preview.digest)
    assert history.restore(full,password,preview)==204
    assert exported()==payload(all_items)
elif phase=="reopen":
    assert exported()==payload(selected)
else:
    raise ValueError(phase)
print("PASS",phase)
'''


def main(*, compact=False, packages=OUTPUT,previous=None):
    if previous and (not compact or previous.resolve()==packages.resolve()):
        raise ValueError("Use --compact with a distinct previous release")
    report={"packages":{}, "routes":[]}
    with tempfile.TemporaryDirectory(prefix="flowdeck-private-") as temp:
        root=Path(temp)
        apps={}
        pair=("Compact" if compact else "Basic-MSVC","Previous" if previous else "Personal")
        for name in pair:
            src=packages/f"FlowDeck-{name}.zip"
            if name=="Previous":src=previous/"FlowDeck-Compact.zip"
            with src.open("rb") as f:
                report["packages"][name]=hashlib.file_digest(f,"sha256").hexdigest()
            metadata=src.with_suffix(".json")
            if metadata.is_file() or previous:
                expected_sha=json.loads(metadata.read_text("utf8"))["sha256"]
                if report["packages"][name]!=expected_sha:
                    raise ValueError(f"Unexpected {name} digest")
            app=apps[name]=root/("应用 "+name)
            with ZipFile(src) as archive:
                for script in ("src/private_history.py","src/visual_transfer.py"):
                    actual=archive.read(script)
                    expected=(Path(__file__).parent/script).read_bytes()
                    # Windows source archives and local checkouts can use different EOLs.
                    if name!="Previous" and actual.replace(b'\r\n',b'\n')!=expected.replace(b'\r\n',b'\n'):
                        raise ValueError(f"{name} differs from checkout: {script}")
                archive.extractall(app)
        for a,b in (pair,pair[::-1]):
            exchange=root/("迁移 "+a)
            exchange.mkdir()
            for phase in ("save","receive","reopen","full"):
                app=apps[a if phase=="save" else b]
                profile=root/(a+" "+("receive" if phase=="reopen" else phase))
                profile.mkdir(exist_ok=True)
                env={k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC")}
                env.update(PATH=str(Path(env["SystemRoot"])/"System32"),
                           LOCALAPPDATA=str(profile),APPDATA=str(profile),USERPROFILE=str(profile),
                           TMP=str(profile),TEMP=str(profile))
                subprocess.run([app/"runtime/python.exe","-I","-B","-X","utf8","-c",WORKER,phase,str(exchange)],
                               cwd=app,env=env,check=True,timeout=120)
            report["routes"].append([a,b])
    report["checks"]=["200 recent + 4 pinned","select recent text + pinned images","wrong password",
                      "changed preview","nonempty history preserved","reopen","selected screenshots",
                      "pin position, zoom, opacity, lock and pixels"]
    assert not root.exists()
    report["temp_deleted"]=True
    name="FlowDeck-Compact-private.json" if compact else "FlowDeck-private-transfer.json"
    if previous:name="upgrade-"+name
    (packages/name).write_text(json.dumps(report,indent=2),"utf8")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--compact",action="store_true",
                        help="Test Personal and Compact in both directions")
    parser.add_argument("--packages",type=Path,default=OUTPUT)
    parser.add_argument("--previous",type=Path)
    args=parser.parse_args()
    main(compact=args.compact,packages=args.packages,previous=args.previous)
