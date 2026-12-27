"""Use an isolated Chromium profile and synthetic page. No user tabs."""
import ctypes, secrets, subprocess, sys
import os,time
from unittest.mock import Mock,patch
from pathlib import Path
from playwright.sync_api import sync_playwright

def verify(exe,channel=None):
    title="FD-"+secrets.token_hex(12)
    user=ctypes.WinDLL("user32")
    with sync_playwright() as api:
        browser=api.chromium.launch(headless=False,channel=channel,args=["--window-position=-2800,-2200"])
        try:
            page=browser.new_page()
            html=f'<title>{title}</title><p>前文</p><p id="picked">测试 😀 ABC</p><p>后文</p><input type=password value=fixture>'
            page.route("**/*",lambda route:route.fulfill(body=html,content_type="text/html; charset=utf-8"))
            page.goto("https://example.org/sample?secret=fixture#private")
            page.wait_for_timeout(600)
            matches=[]
            @ctypes.WINFUNCTYPE(ctypes.c_int,ctypes.c_void_p,ctypes.c_ssize_t)
            def visit(hwnd,_):
                name=ctypes.create_unicode_buffer(200)
                user.GetWindowTextW(ctypes.c_void_p(hwnd),name,200)
                if name.value.startswith(title) and user.IsWindowVisible(ctypes.c_void_p(hwnd)):matches.append(hwnd)
                return 1
            user.EnumWindows(visit,0)
            assert len(matches)==1
            hwnd=matches[0]
            pid=ctypes.c_ulong()
            user.GetWindowThreadProcessId(ctypes.c_void_p(hwnd),ctypes.byref(pid))
            def run(delta=0):
                return subprocess.run([str(exe),str(hwnd),str(pid.value+delta)],capture_output=True,timeout=10)
            page.evaluate("window.getSelection().selectAllChildren(document.querySelector('#picked'))")
            page.wait_for_timeout(350)
            result=run()
            assert result.returncode==0,result.returncode
            assert result.stdout.decode()=="https://example.org/sample\n测试 😀 ABC",repr(result.stdout)
            assert run(1).returncode==2
            sys.path.insert(0,str(exe.parent/"src"))
            import notes_ui,webclip_ui
            ui=notes_ui.Window()
            ui.root.withdraw()
            client=Mock()
            try:
                with patch.dict(os.environ,FLOWDECK_SOURCE_VIEW=f"{hwnd},{pid.value}"), \
                     patch.object(notes_ui.sy.Client,"from_config",return_value=client), \
                     patch.object(webclip_ui,"read_html",side_effect=AssertionError):
                    ui.start("browserclip")
                def wait():
                    deadline=time.monotonic()+12
                    while ui.busy and time.monotonic()<deadline:
                        ui.root.update()
                        time.sleep(.02)
                    assert not ui.busy
                wait()
                assert len(ui.buttons)==2,ui.msg.get()
                with patch.object(webclip_ui.messagebox,"askokcancel",return_value=False):
                    ui.buttons[0].invoke()
                assert not client.mock_calls
                with patch.object(webclip_ui.messagebox,"askokcancel",return_value=True):
                    ui.buttons[0].invoke()
                wait()
                client.save.assert_called_once()
                assert client.save.call_args.kwargs["text"]=="测试 😀 ABC\n\n---\n\n[来源网页](https://example.org/sample)"
            finally:
                ui.root.destroy()
                del ui
                import gc
                gc.collect()
            print("PASS preview, cancel, confirmed mock save")
            page.evaluate("""() => {
                const p=document.querySelector('#picked');
                p.textContent='Hello 12.5%';
                window.getSelection().selectAllChildren(p);
            }""")
            page.wait_for_timeout(400)
            ui=notes_ui.Window()
            ui.root.withdraw()
            try:
                with patch.dict(os.environ,FLOWDECK_SOURCE_VIEW=f"{hwnd},{pid.value}"), \
                     patch.object(notes_ui.sy.Client,"from_config",side_effect=AssertionError), \
                     patch.object(ui.root,"clipboard_clear") as clear,patch.object(ui.root,"clipboard_append") as copy:
                    ui.start("browser_selection")
                    wait()
                    fields=[c for c in ui.main.winfo_children() if isinstance(c,notes_ui.tk.Text)]
                    assert len(fields)==2,ui.msg.get()
                    assert fields[0].get("1.0","end-1c")=="Hello 12.5%"
                    buttons={b.cget("text"):b for b in ui.buttons}
                    assert "确认替换" not in buttons
                    if (exe.parent/"translation").is_dir():
                        buttons["译为中文"].invoke()
                        wait()
                        result=fields[1].get("1.0","end-1c")
                        assert "12.5%" in result and any("\u4e00"<=c<="\u9fff" for c in result),ui.msg.get()
                        print("PASS offline browser translation")
                    fields[1].replace("1.0","end-1c","校订 12.5%")
                    clear.assert_not_called()
                    copy.assert_not_called()
                    buttons["复制结果"].invoke()
                    clear.assert_called_once()
                    copy.assert_called_once_with("校订 12.5%")
                    assert page.locator("#picked").text_content()=="Hello 12.5%"
            finally:ui.root.destroy()
            print("PASS plain selection, no source URL, explicit mock copy and unchanged page")
            page.evaluate("window.getSelection().removeAllRanges()")
            page.wait_for_timeout(250)
            empty=run()
            assert empty.returncode==4 and not empty.stdout,empty.returncode
            page.evaluate("document.querySelector('input').select()")
            page.wait_for_timeout(250)
            password=run()
            assert password.returncode in (4,8) and not password.stdout,password.returncode
            page.evaluate("""() => {
                document.querySelector('input').blur();
                const p=document.querySelector('#picked');
                p.textContent='a'.repeat(66000);
                window.getSelection().selectAllChildren(p);
            }""")
            page.wait_for_timeout(400)
            long=run()
            assert long.returncode==10 and not long.stdout,long.returncode
            print("PASS oversized selection rejected")
            page.evaluate("""() => {
                const p=document.querySelector('#picked');
                p.textContent='main';
                window.getSelection().selectAllChildren(p);
                const frame=document.createElement('iframe');
                frame.srcdoc='<p>frame</p>';
                document.body.prepend(frame);
            }""")
            page.wait_for_timeout(650)
            frames=run()
            assert frames.returncode==7 and not frames.stdout,frames.returncode
            print("PASS multiple visible documents rejected")
            print("PASS selection, source, PID mismatch, empty and password")
        finally:
            browser.close()

if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(),sys.argv[2] if len(sys.argv)>2 else None)
