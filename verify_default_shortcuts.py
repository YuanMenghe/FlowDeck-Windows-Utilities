"""Probe the default Windows shortcuts before starting FlowDeck. No input injection."""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import re
import sys

user = ctypes.WinDLL("user32", use_last_error=True)
register = user.RegisterHotKey
register.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
register.restype = wintypes.BOOL
release = user.UnregisterHotKey
release.argtypes = [wintypes.HWND, ctypes.c_int]
release.restype = wintypes.BOOL
NOREPEAT = 0x4000


def defaults():
    source = Path(__file__).with_name("src").joinpath("hotkeys.rs").read_text(encoding="utf8")
    keys = source.split("const KEYS:", 1)[1].split("];", 1)[0]
    entries = re.findall(r"""\((\d+), (CTRL_ALT|MOD_NOREPEAT), (VK_SPACE|VK_F1|b'[A-Z]') as u32, "([^"]+)"\)""", keys)
    if len(entries) != 6 or len({entry[0] for entry in entries}) != 6:
        raise ValueError("Review shortcut definitions before probing")
    for identifier, mods, name, title in entries:
        if name.startswith("b'"):
            vk, label = ord(name[2]), name[2]
        else:
            vk, label = {"VK_SPACE": (32, "Space"), "VK_F1": (112, "F1")}[name]
        ctrl_alt = mods == "CTRL_ALT"
        yield int(identifier), title, ("Ctrl+Alt+" if ctrl_alt else "") + label, NOREPEAT | (3 if ctrl_alt else 0), vk


def probe(mods, vk):
    if not register(None, 1703, mods, vk):
        error = ctypes.get_last_error()
        if not error:
            raise RuntimeError("Windows provided no error code")
        return error
    if not release(None, 1703):
        raise ctypes.WinError(ctypes.get_last_error())
    return 0


def check(test_key=probe):
    rows = []
    for identifier, title, chord, mods, vk in defaults():
        error = test_key(mods, vk)
        rows.append(dict(id=identifier, action=title, chord=chord, winerror=error,
                         status={0:"available", 1409:"occupied"}.get(error,"error")))
    available = {r["id"]: r["chord"] for r in rows if not r["winerror"]}
    return dict(scope="default keys only, before launch", keys=rows,
                screenshot=available.get(6) or available.get(4))


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        assert check(lambda m,k: 0)["screenshot"] == "F1"
        assert check(lambda m,k: 1409 if k == 112 else 0)["screenshot"] == "Ctrl+Alt+S"
        assert check(lambda m,k: 1409)["screenshot"] is None
        mods = NOREPEAT | 7
        if not register(None, 1704, mods, 0x87):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            assert probe(mods, 0x87) == 1409
        finally:
            if not release(None, 1704):
                raise ctypes.WinError(ctypes.get_last_error())
        assert probe(mods, 0x87) == probe(mods, 0x87) == 0
    print(json.dumps(check(), ensure_ascii=False, indent=2))
