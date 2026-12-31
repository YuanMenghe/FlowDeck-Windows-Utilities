"""Inventory a Standard ZIP without extracting or executing any packaged code."""
import ast
from collections import defaultdict
from pathlib import PurePosixPath
import sys
from zipfile import ZipFile

GROUPS = {
    "Tk": ("tcl/", "lib/tkinter/", "dlls/tcl", "dlls/tk", "dlls/_tkinter"),
    "Pillow": ("pil/", "pillow-"),
    "Office": ("docx", "openpyxl", "pptx", "python_docx", "python_pptx", "xlsxwriter", "et_xmlfile"),
    "Crypto": ("cryptography", "cffi", "_cffi", "pycparser"),
    "Win32": ("pywin", "win32", "pythoncom"),
    "Audio": ("_portaudio", "pyaudio"),
    "Mistune": ("mistune",),
}


def category(name):
    if name.startswith("src/") and name.endswith(".py"):
        return "Scripts"
    if not name.startswith("runtime/"):
        return "Outside"
    return next((label for label, prefixes in GROUPS.items()
                 if name[8:].lower().startswith(prefixes)), "Base")


def report(z):
    sizes = defaultdict(lambda: [0, 0])
    scripts = {}
    for f in z.infolist():
        label = category(f.filename)
        sizes[label][0] += f.compress_size
        sizes[label][1] += f.file_size
        if label == "Scripts":
            scripts[PurePosixPath(f.filename).stem] = f
    if sum(a for a, _ in sizes.values()) != sum(f.compress_size for f in z.infolist()):
        raise ValueError("Unassigned data")
    print("Payload MiB, compressed / extracted (without ZIP headers)")
    for label, (a, b) in sorted(sizes.items()):
        print(f"{label:12s} {a/2**20:7.3f} {b/2**20:7.3f}")
    print(len(scripts), "scripts. Direct imports only. Optional imports included.")
    for name, info in sorted(scripts.items()):
        imports = set()
        for node in ast.walk(ast.parse(z.read(info), filename=info.filename)):
            if isinstance(node, ast.Import):
                imports.update(n.name.split(".")[0] for n in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
        external = imports - scripts.keys() - sys.stdlib_module_names
        print(name, "external:", " ".join(sorted(external)), "local:", " ".join(sorted(imports & scripts.keys())))


if __name__ == "__main__":
    with ZipFile(sys.argv[1]) as archive:
        report(archive)
