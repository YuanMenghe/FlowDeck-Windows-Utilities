"""Compare trusted Windows portable builds using FlowDeck's embedded native probes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import zipfile

OUTPUT = Path(__file__).resolve().parent.parent
EDITIONS = ("Basic", "Basic-MSVC")


def parse_report(report, mode):
    if mode == "history":
        if not report.rstrip().endswith(" PASS"):
            raise ValueError("history exercise incomplete")
        report = report.rstrip()[:-5]
    expected = {
        "history": {"history"},
        "preview4k": {"preview4k"},
        "full4k": {"full4k"},
        "resident": {"cold", "warm"},
        "turn": {"turn"},
        "search": {"search"},
        "idle": {"idle"},
    }
    rows = {}
    for line in report.splitlines():
        fields = dict(item.split("=", 1) for item in line.split())
        stage = fields.pop("stage", mode)
        if stage in rows:
            raise ValueError("repeated measurement")
        rows[stage] = {k: float(v) for k, v in fields.items()}
    if rows.keys() != expected[mode]:
        raise ValueError("incomplete measurement")
    return rows


def history_exercise(exe, report, env):
    # Keep the synthetic tray clicks and hotkey test off the input desktop.
    import uuid
    import win32api
    import win32event
    import win32process
    import win32service
    name = "FlowDeckMemory" + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, 0x1ff, None)
    try:
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = name
        args = subprocess.list2cmdline([str(exe), "--benchmark", str(report)])
        process, thread, _, _ = win32process.CreateProcess(
            str(exe), args, None, None, False, subprocess.CREATE_NO_WINDOW,
            env, str(exe.parent), startup)
        thread.Close()
        try:
            if win32event.WaitForSingleObject(process, 120000) != 0:
                win32api.TerminateProcess(process, 1)
                win32event.WaitForSingleObject(process, 5000)
                raise TimeoutError("history exercise timed out")
            if win32process.GetExitCodeProcess(process):
                raise RuntimeError("history exercise failed")
        finally:
            process.Close()
    finally:
        desktop.CloseDesktop()


def populated_resident(exe, report, env):
    import struct
    from verify_history_capacity import record, stream
    def transfer(mode, data):
        return subprocess.run([exe, "--history-" + mode], input=data, stdout=subprocess.PIPE,
                              cwd=exe.parent, env=env, timeout=90, check=True).stdout
    if transfer("export", bytes([3])) != stream([]):
        raise ValueError("the benchmark requires an empty isolated profile")
    def sample(i):
        if not i % 2:
            return record(i, i >= 200)
        pixels = bytes((i, 22, 30, 255)) * (320 * 180)
        return struct.pack("<BIII", i >= 200, 320, 180, len(pixels)) + pixels
    fixture = stream([sample(i) for i in range(205)])
    expected = hashlib.sha256(fixture).digest()
    transfer("restore", fixture)
    del fixture
    subprocess.run([exe, "--benchmark", report], cwd=exe.parent, env=env,
                   check=True, timeout=90)
    if hashlib.sha256(transfer("export", bytes([3]))).digest() != expected:
        raise ValueError("history contents changed")


def setup_4k(exe):
    import struct
    profile = exe.parent / "isolated-profile"
    profile.mkdir()
    env = dict(os.environ, LOCALAPPDATA=str(profile), APPDATA=str(profile))
    def transfer(mode, data):
        return subprocess.run([exe, "--history-" + mode], input=data, stdout=subprocess.PIPE,
                              cwd=exe.parent, env=env, timeout=90, check=True).stdout
    width, height = 3840, 2160
    raw = b"".join(bytes((x%256, y%256, (x+y)%256, 255))*64
                   for y in range(height) for x in range(width//64))
    fixture = struct.pack("<IBIII", 1, 0, width, height, len(raw)) + raw
    transfer("restore", fixture)
    expected = hashlib.sha256(fixture).digest()
    if hashlib.sha256(transfer("export", bytes([3]))).digest() != expected:
        raise ValueError("4K image changed on restore")
    return expected.hex()


def probe(exe, mode, populated=False):
    folder = exe.parent
    profile = folder / "isolated-profile"
    profile.mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("FLOWDECK_", "FD_"))}
    env.update(LOCALAPPDATA=str(profile), APPDATA=str(profile))
    report = folder / ("metrics." + mode)
    report.unlink(missing_ok=True)
    if mode == "history":
        env.update(TMP=str(folder), TEMP=str(folder))
        history_exercise(exe, report, env)
    elif populated:
        populated_resident(exe, report, env)
    else:
        subprocess.run([exe, "--benchmark", report], cwd=folder, env=env,
                       check=True, timeout=90)
    return parse_report(report.read_text("ascii"), mode)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--rounds", type=int, default=3)
    workload = parser.add_mutually_exclusive_group()
    workload.add_argument("--history", action="store_true")
    workload.add_argument("--image4k", action="store_true")
    parser.add_argument("--builds", nargs=2, type=Path, metavar=("GNU", "MSVC"))
    args = parser.parse_args()
    if not 1 <= args.rounds <= 10:
        parser.error("use 1 to 10 rounds")
    data = {}
    with tempfile.TemporaryDirectory(prefix="FlowDeck-perf-") as tmp:
        for index, edition in enumerate(EDITIONS):
            if args.builds:
                image = args.builds[index].read_bytes()
            else:
                with zipfile.ZipFile(OUTPUT / f"FlowDeck-{edition}.zip") as archive:
                    image = archive.read("FlowDeck.exe")
            exe = Path(tmp) / edition / "FlowDeck.exe"
            exe.parent.mkdir()
            exe.write_bytes(image)
            data[edition] = dict(exe_bytes=len(image), sha256=hashlib.sha256(image).hexdigest(), runs=[])
            if args.image4k:
                data[edition]["fixture_sha256"] = setup_4k(exe)
            if args.history:
                data[edition]["fixtures"] = {
                    "resident": "200 recent + 5 pinned, 102 solid 320x180 images, 103 text",
                    "history": "200 recent + 1 pinned, 100 synthetic 640x360 images, 101 text",
                }
        for i in range(args.rounds):
            for edition in (EDITIONS[::-1] if i % 2 else EDITIONS):
                exe = Path(tmp) / edition / "FlowDeck.exe"
                run = {}
                modes = ("resident", "history") if args.history else ("resident", "turn", "search", "idle")
                if args.image4k:
                    modes = ("preview4k", "full4k") if i % 2 == 0 else ("full4k", "preview4k")
                for mode in modes:
                    if args.history and mode == "resident":
                        folder = exe.parent / str(i)
                        folder.mkdir()
                        instance = folder / exe.name
                        instance.write_bytes(exe.read_bytes())
                        rows = probe(instance, mode, populated=True)
                    else:
                        rows = probe(exe, mode)
                    run.update(rows)
                    print(i+1, edition, rows, flush=True)
                # The difference must be computed within each process, before aggregation.
                for mode, key in [("turn", "warm"), ("search", "start")]:
                    if mode not in run:
                        continue
                    row = run[mode]
                    row["delta_mib"] = round(row["final"]-row[key], 3)
                data[edition]["runs"].append(run)
    for edition, entry in data.items():
        samples = entry["runs"]
        entry["median"] = {
            stage: {key: round(median(run[stage][key] for run in samples), 4)
                    for key in row} for stage, row in samples[0].items()}
        print(edition, entry["median"])
    with args.report.open("x", encoding="utf8") as out:
        json.dump(data, out, indent=2)


if __name__ == "__main__":
    main()
