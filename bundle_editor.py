"""Assemble the public x64 preview from the tested Connect archive and editor."""
import hashlib
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from package import audit_archive

EDITOR = (
    "FlowDeckEditor.exe", "Microsoft.Web.WebView2.Core.dll",
    "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll", "page.html",
    "DOMPurify-LICENSE.txt", "Marked-LICENSE.md", "WebView2-LICENSE.txt",
)

def bundle(folder, editor):
    base = folder / "FlowDeck-Connect.zip"
    final = folder / "FlowDeck-Windows-x64.zip"
    hashes = dict(line.split()[::-1] for line in
                  (folder / "SHA256SUMS.txt").read_text("ascii").splitlines() if line.strip())
    if hashes.get(base.name) != hashlib.sha256(base.read_bytes()).hexdigest():
        raise ValueError("Connect checksum mismatch")
    temp = final.with_suffix(".partial")
    shutil.copyfile(base, temp)
    with zipfile.ZipFile(temp, "a", zipfile.ZIP_DEFLATED) as z:
        from build_editions import setup
        with tempfile.TemporaryDirectory() as stage:
            helper = Path(stage) / "FlowDeckSetup.exe"
            setup(helper)
            z.write(helper, "tools/FlowDeckSetup.exe")
        for path in ("docs/edit.gif", "BUILD.md", "CONTRIBUTING.md"):
            z.write(Path(__file__).resolve().parent / path, path)
        for name in EDITOR:
            z.write(editor / name, "editor/" + name)
    audit_archive(temp)
    with zipfile.ZipFile(temp) as z:
        if z.testzip():
            raise ValueError("Archive integrity check failed")
    temp.replace(final)
    check = hashlib.sha256(final.read_bytes()).hexdigest() + "  " + final.name
    (folder / "FlowDeck-Windows-x64.sha256").write_text(check + "\n", encoding="ascii")
    print(check)

if __name__ == "__main__":
    bundle(Path(sys.argv[1]), Path(sys.argv[2]))
