"""Render an offline test page without opening a desktop window."""
from io import BytesIO
from pathlib import Path
import sys
import os
import subprocess
import tempfile
from PIL import Image
from playwright.sync_api import sync_playwright


def render(path, test_exe=None):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            page=browser.new_page(viewport={"width":480,"height":300},offline=True)
            page.set_content("""<!doctype html><meta charset="utf-8">
                <style>
                button,input{position:absolute;box-sizing:border-box;font:16px Arial}
                button{left:60px;top:90px;width:240px;height:60px;border:0;
                        border-radius:12px;background:#4285eb;color:white}
                input{left:80px;top:195px;width:240px;height:50px;
                      border:2px solid #78879b;border-radius:7px;padding:6px}
                #pale{left:20px;top:15px;width:160px;height:44px;background:#f4f6fb;color:#334}
                #quiet{left:210px;top:15px;width:200px;height:44px;border:1px solid #f5f5f5}
                </style><button>Save document</button><input value="Test text">
                <button id="pale">Cancel</button><input id="quiet" value="Search">""")
            with Image.open(BytesIO(page.screenshot())) as image:
                path.write_bytes(image.convert("RGBA").tobytes("raw","BGRA"))
            if test_exe:
                with tempfile.TemporaryDirectory() as tmp:
                    sample=Path(tmp)/"gray.bgra"
                    for ground in (30,255):
                        for delta in (7,8,12,23,24):
                            value=ground+delta if ground==30 else ground-delta
                            style=page.add_style_tag(content=f"""
                                body{{background:rgb({ground},{ground},{ground})}}
                                #pale{{background:rgb({value},{value},{value})}}
                                #quiet{{background:transparent;border-color:rgb({value},{value},{value})}}
                            """)
                            with Image.open(BytesIO(page.screenshot())) as image:
                                assert image.getpixel((40,37))[0]==value
                                sample.write_bytes(image.convert("RGBA").tobytes("raw","BGRA"))
                            style.evaluate("s=>s.remove()")
                            result=subprocess.run([test_exe,"--exact","snap::tests::custom_controls"],
                                env=dict(os.environ,FLOWDECK_WEB_CONTROL_FIXTURE=str(sample)),
                                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=10)
                            if delta==7:
                                assert result.returncode and b"left: None" in result.stdout and b"quiet control at 100,37" in result.stdout
                            else:
                                assert result.returncode==0,result.stdout
                            print("PASS",ground,delta)
                    for direction in ("90deg","135deg","270deg"):
                        style=page.add_style_tag(content=f"""
                            html{{background:linear-gradient({direction},#222,#999);min-height:100%}}
                            button{{background:linear-gradient(90deg,#00acee,#2152ff)}}
                            #pale{{background:rgba(255,255,255,.09)}}
                            #quiet{{background:transparent;border-color:rgba(255,255,255,.09)}}
                        """)
                        with Image.open(BytesIO(page.screenshot())) as image:
                            sample.write_bytes(image.convert("RGBA").tobytes("raw","BGRA"))
                        style.evaluate("s=>s.remove()")
                        result=subprocess.run([test_exe,"--exact","snap::tests::custom_controls"],
                            env=dict(os.environ,FLOWDECK_WEB_CONTROL_FIXTURE=str(sample)),
                            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
                        assert result.returncode==0,(direction,result.stdout)
                        print("PASS gradient",direction)
        finally:
            browser.close()


if __name__=="__main__":
    render(Path(sys.argv[1]),*sys.argv[2:])
