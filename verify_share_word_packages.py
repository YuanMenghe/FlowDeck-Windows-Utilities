"""Run synthetic SiYuan PDF round trips in extracted editions using installed Word."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
CASES = ["test_pdf", "test_reviewed_pdf", "test_long_picture_pdf"]
CHECK = """
import shutil, sys, unittest
from pathlib import Path
assert not shutil.which('pandoc')
sys.path.insert(0, str(Path.cwd() / 'src'))
import note_export, test_note_export, pymupdf, mistune, docx
for module in (note_export, pymupdf, mistune, docx):
    assert Path(module.__file__).resolve().is_relative_to(Path.cwd())
suite = unittest.defaultTestLoader.loadTestsFromNames(
    ['Tests.' + name for name in sys.argv[1:]], test_note_export)
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert result.wasSuccessful() and result.testsRun == 3 and not result.skipped
"""


def check(edition):
    archive = ROOT.parent / f"FlowDeck-{edition}.zip"
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as folder:
        root = Path(folder)
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            stream.seek(0)
            with zipfile.ZipFile(stream) as package:
                package.extractall(root)
        for name in ("src/test_note_export.py", "icons/petal32.png"):
            target = root / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes((ROOT / name).read_bytes())
        env = {k: os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","COMSPEC") if k in os.environ}
        env.update(PATH=str(Path(env["SystemRoot"]) / "System32"),
                   LOCALAPPDATA=str(root / "profile"), APPDATA=str(root / "profile"),
                   FLOWDECK_TEST_WORD="1")
        print(edition, flush=True)
        subprocess.run([root / "runtime/python.exe", "-P", "-B", "-X", "utf8", "-c", CHECK, *CASES],
                       cwd=root, env=env, timeout=420, check=True)
        return {"sha256": digest, "passed": CASES, "pandoc": False}


if __name__ == "__main__":
    report = {edition: check(edition) for edition in ("Documents", "Offline")}
    (ROOT.parent / "FlowDeck-word-share.json").write_text(json.dumps(report, indent=2), "utf8")
