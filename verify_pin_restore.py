"""Exercise the bundled pin-restore UI and native IPC on a private desktop."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
from zipfile import ZipFile

import win32api
import win32event
import win32process
import win32service


DRIVER = r'''
    from tkinter import filedialog
    from visual_transfer import HEADER, PIN, write_package
    assert mode == "visuals" and not data
    ui.root.withdraw()
    def restore_fixture():
        package = Path("synthetic.fdpin").resolve()
        accept = Path("preview-canceled").exists()
        password = "FlowDeck synthetic pin fixture"
        if not accept:
            pixels = bytes((27, 116, 208, 255)) * (48 * 32)
            header = HEADER.pack(b"FDP1", 48, 32, -100000, -100000, 1.5, 153, 1)
            write_package(package, password, PIN, header + pixels)
        entry = next(w for w in ui.main.winfo_children() if isinstance(w, ttk.Entry))
        entry.insert(0, password)
        filedialog.askopenfilename = lambda **kwargs: str(package)
        def confirm(title, info, **kwargs):
            assert title == "显示贴图"
            assert all(s in info for s in ("48 × 32", "150%", "60%", "已锁定"))
            Path("preview-accepted" if accept else "preview-canceled").touch()
            if not accept:
                ui.root.after_idle(ui.close)
            return accept
        messagebox.askokcancel = confirm
        next(b for b in ui.buttons if b.cget("text") == "恢复贴图").invoke()
    def fail(kind, error, tb):
        import traceback
        Path("restore-failure.txt").write_text(
            "".join(traceback.format_exception(kind, error, tb)), encoding="utf8")
        ui.root.destroy()
        sys.exit(1)
    ui.root.report_callback_exception = fail
    ui.root.after(20, restore_fixture)
    ui.root.after(10000, lambda: fail(TimeoutError, TimeoutError("Pin preview"), None))
'''


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run(root, host, desktop_name):
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC")}
    profile = str(root / "隔离用户")
    Path(profile).mkdir()
    env.update(PATH=str(Path(env["SystemRoot"]) / "System32"), LOCALAPPDATA=profile,
               APPDATA=profile, USERPROFILE=profile, TEMP=profile, TMP=profile)
    args = [str(host), "--ignored", "--exact", "notes::visuals_restore_window"]
    startup = win32process.STARTUPINFO()
    startup.lpDesktop = desktop_name
    process, thread, _, _ = win32process.CreateProcess(
        str(host), subprocess.list2cmdline(args), None, None, False,
        subprocess.CREATE_NO_WINDOW, env, str(root), startup)
    thread.Close()
    try:
        if win32event.WaitForSingleObject(process, 45000) != 0:
            win32api.TerminateProcess(process, 1)
            win32event.WaitForSingleObject(process, 5000)
            raise TimeoutError("Pin restore integration test")
        failure = root / "restore-failure.txt"
        if failure.exists():
            raise RuntimeError(failure.read_text("utf8"))
        if win32process.GetExitCodeProcess(process):
            raise RuntimeError("Native pin restore assertions failed")
        assert all((root / f"preview-{choice}").is_file() for choice in ("canceled", "accepted"))
    finally:
        process.Close()


def main(packages, test_host, *, compact_only=False):
    results = {"host_sha256": digest(test_host), "editions": {}}
    name = "FlowDeck" + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, 0x1ff, None)
    try:
        with tempfile.TemporaryDirectory(prefix="FlowDeck-pin-") as temp:
            for edition in (("Compact",) if compact_only else ("Compact", "Personal")):
                root = Path(temp, edition)
                archive = packages / f"FlowDeck-{edition}.zip"
                sha = digest(archive)
                if compact_only:
                    expected=json.loads((packages/"packages.json").read_text("utf8"))[archive.name]
                    if expected["bytes"] != archive.stat().st_size:
                        raise ValueError("Archive size mismatch")
                else:
                    expected=json.loads(archive.with_suffix(".json").read_text("utf8"))
                if sha != expected["sha256"]:
                    raise ValueError("Archive hash mismatch")
                with ZipFile(archive) as z:
                    z.extractall(root, [n for n in z.namelist() if n.startswith(("src/", "runtime/"))])
                script = root / "src/notes_ui.py"
                original = script.read_text("utf8")
                checkout = Path(__file__).resolve().parent / "src/notes_ui.py"
                assert original == checkout.read_text("utf8")
                anchor = '    del data\n    ui.root.mainloop()'
                assert original.count(anchor) == 1
                script.write_text(original.replace(anchor, DRIVER + "\n" + anchor), encoding="utf8")
                host = root / "PinFixture.exe"
                shutil.copyfile(test_host, host)
                run(root, host, name)
                results["editions"][edition] = {"sha256": sha, "cancel_and_restore": True}
                print("PASS", edition, flush=True)
        results["temp_deleted"] = not Path(temp).exists()
    finally:
        desktop.CloseDesktop()
    results["checks"] = ["cancel without native message", "restore via native IPC",
                         "visible 72 x 48 layered window", "alpha 153", "topmost",
                         "locked against drag", "mouse passthrough disabled"]
    (packages / "pin-window-restore.json").write_text(json.dumps(results, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("packages", type=Path)
    parser.add_argument("test_host", type=Path)
    parser.add_argument("--compact-only", action="store_true", help="Use the standalone Compact ZIP and packages.json")
    args = parser.parse_args()
    main(args.packages.resolve(), args.test_host.resolve(), compact_only=args.compact_only)
