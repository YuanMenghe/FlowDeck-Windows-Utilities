"""Verify a portable EXE across restarts using synthetic data only."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile


def record(n, pinned):
    if n % 2:
        width, height = 3, 2
        data = bytes([n, 22, 30, 255]) * 6
    else:
        width, height = 0, 0
        data = f"合成记录-{n}".encode()
    return struct.pack("<BIII", pinned, width, height, len(data)) + data


def stream(rows):
    return struct.pack("<I", len(rows)) + b"".join(rows)


def verify(archive):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        with zipfile.ZipFile(archive) as z:
            exe = z.extract("FlowDeck.exe", folder)
        env = dict(os.environ, LOCALAPPDATA=str(folder))

        def call(cmd, data):
            return subprocess.run([exe, "--history-" + cmd], input=data, stdout=subprocess.PIPE,
                                  env=env, cwd=folder, timeout=60, check=True,
                                  creationflags=subprocess.CREATE_NO_WINDOW).stdout

        recent = [record(i, False) for i in range(200)]
        pins = [record(i, True) for i in range(200, 205)]
        call("restore", stream(recent + pins))
        for mask, expected in [(3, recent + pins), (2, pins), (1, recent)]:
            if call("export", bytes([mask])) != stream(expected):
                raise ValueError(f"History mismatch for mask {mask}")
            print("PASS", mask, len(expected), "entries in order")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parent.parent / "FlowDeck-Basic.zip")
