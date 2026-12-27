"""Render isolated browser viewports and independent full-height references."""
import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright


def capture(page, path):
    page.evaluate("""async () => {
        await document.fonts.ready
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    }""")
    with Image.open(io.BytesIO(page.screenshot())) as im:
        path.write_bytes(im.convert("RGBA").tobytes("raw", "BGRA"))
        return im.width, im.height


def render(browser, folder, scale, tall=False):
    width, height = 560, 480
    context = browser.new_context(viewport=dict(width=width,height=height),
                                  device_scale_factor=scale, offline=True, service_workers="block")
    page = context.new_page()
    requests = []
    page.on("request",lambda request: requests.append(request.url))
    rows = "".join(f'<div>第 {i:02d} 项　记录 {i*i+3}　<b>{i*1.25:.2f}%</b></div>' for i in range(1,40))
    html = """<!doctype html><meta charset=utf-8><style>
    *{box-sizing:border-box}::-webkit-scrollbar{display:none}
    body{padding:48px 0 32px;margin:0;color:#16476a;font:16px Arial}
    header,footer{position:fixed;left:0;right:0;padding-left:30px;background:#d6efeb}
    header{top:0;line-height:48px}footer{bottom:0;line-height:32px}
    div{height:44px;line-height:44px;padding-left:40px;border-bottom:1px solid #a8bddd}
    div:nth-child(odd){background:#f4f7fc}b{float:right;margin-right:60px}
    </style><header>合成数据 · 测试页</header>"""+rows+"<footer>仅供核对</footer>"
    header = 176 if tall else 48
    if tall:
        html = html.replace("48px", "176px")
    page.set_content(html)
    total = page.evaluate("document.documentElement.scrollHeight")
    assert total == 39*44+header+32
    offsets = []
    page.mouse.move(width//2,height//2)
    deltas = (0, 132, 176, 148, 132, 176, 148, 132, 176, 148, 132, 132) if tall else (
        0, 208, 176, 200, 228, 228, 200, 360, 200)
    for n, delta in enumerate(deltas):
        if n == 1:
            page.evaluate("""() => {
                const panel = document.createElement('aside')
                panel.id = 'loading'
                panel.style.cssText = 'position:fixed;inset:0;background:#edf2fc;z-index:9;padding:100px'
                panel.textContent = '正在加载下一段'
                document.body.appendChild(panel)
            }""")
            capture(page,folder/"loading.raw")
            page.evaluate("document.querySelector('#loading').remove()")
        if delta:
            previous=page.evaluate("window.scrollY")
            page.mouse.wheel(0,delta)
            expected=min(previous+delta,total-height)
            page.wait_for_function("y=>Math.abs(window.scrollY-y)<1",arg=expected,timeout=4000)
        offsets.append(round(page.evaluate("window.scrollY")*scale))
        size = capture(page,folder/f"{n}.raw")
        assert size == (int(width*scale), int(height*scale))
        page.evaluate("""() => {
            const mark = document.createElement('aside');
            mark.id = 'scroll-indicator';
            mark.style.cssText = 'position:fixed;right:0;top:30%;height:72px;width:8px;background:#8c92b8;z-index:10';
            document.body.appendChild(mark);
        }""")
        assert capture(page,folder/f"edge-{n}.raw") == size
        page.evaluate("document.querySelector('#scroll-indicator').remove()")
    assert offsets[-1] == offsets[-2] == round((total-height)*scale)
    # Render a separate page at full height, without recycling scrolled layers.
    reference = context.new_page()
    reference.on("request",lambda request: requests.append(request.url))
    reference.set_viewport_size(dict(width=width,height=total))
    reference.set_content(html)
    assert reference.evaluate("window.scrollY") == 0
    assert capture(reference,folder/"reference.raw") == (size[0],round(total*scale))
    assert not requests
    (folder/"frames.txt").write_text(" ".join(map(str,(*size,*offsets))),"ascii")
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=pw.chromium.executable_path,headless=True,
                                   args=["--disable-background-networking","--disable-component-update"])
        try:
            for factor in (100,125,150):
                folder=Path(sys.argv[1])/str(factor)
                folder.mkdir()
                render(browser,folder,factor/100)
                folder=Path(sys.argv[1])/f"tall-{factor}"
                folder.mkdir()
                render(browser,folder,factor/100,tall=True)
        finally:
            browser.close()
