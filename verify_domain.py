"""Exercise the Rust domain matcher on synthetic pages on a private desktop."""
import subprocess,sys,tempfile,uuid,time,threading,traceback,os
from pathlib import Path
import win32service,win32process,win32event,win32gui
from http.server import BaseHTTPRequestHandler,HTTPServer

class Page(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type','text/html')
        self.end_headers()
        self.wfile.write(b'<title>FlowDeckDomainTest</title><p>synthetic-selection</p>')

def worker(folder,name):
    from verify_panel import verify_desktop
    verify_desktop(name)
    from playwright.sync_api import sync_playwright
    with HTTPServer(('127.0.0.1',0),Page) as server,sync_playwright() as p:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        channel="msedge" if os.environ.get("FD_TEST_EDGE")=="1" else None
        browser=p.chromium.launch(channel=channel,headless=False,chromium_sandbox=True,args=['--disable-background-networking','--disable-sync','--no-first-run'])
        try:
            page=browser.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}/private?q=secret#fragment')
            page.locator('p').evaluate('(e)=>window.getSelection().selectAllChildren(e)')
            time.sleep(.4)
            wins=[]
            def find(h,_):
                if win32gui.IsWindowVisible(h) and 'FlowDeckDomainTest' in win32gui.GetWindowText(h):
                    wins.append(h)
            win32gui.EnumWindows(find,None)
            assert len(wins)==1,wins
            h=wins[0]
            pid=win32process.GetWindowThreadProcessId(h)[1]
            import re
            def run(expected):
                env=dict(os.environ,FD_PID=str(pid),FD_HWND=str(h),FD_EXPECT=str(expected))
                result=subprocess.run([os.environ['FD_TEST_BINARY'],'--exact','suggest::domain::isolated_browser','--ignored','--nocapture'],env=env,capture_output=True,timeout=12)
                print(result.stdout.decode(errors='replace'),result.stderr.decode(errors='replace'),flush=True)
                assert result.returncode==0 and b'1 passed' in result.stdout
                return int(re.search(rb'ms=(\d+)',result.stdout)[1])
            times=[run(1) for _ in range(4)]
            assert len([t for t in times if t<440])>=3,times
            for mode in ('auto','manual','move','early','late','dismiss'):
                page.bring_to_front()
                base=folder/mode
                config=base/'profile'/'FlowDeck'
                config.mkdir(parents=True)
                exe='msedge.exe' if channel else 'chrome.exe'
                (config/'layout.tsv').write_text(f'@app\t{exe}|host:127.0.0.1\tfiles\n',encoding='utf8')
                env=dict(os.environ,FD_PID=str(pid),FD_HWND=str(h),FD_PANEL_DESKTOP=name,
                         FD_DOMAIN_PANEL=mode,LOCALAPPDATA=str(base/'profile'),ProgramW6432=str(base))
                result=subprocess.run([os.environ['FD_TEST_BINARY'],'--exact','panel_fixture::panel_flow','--ignored','--nocapture'],
                                      env=env,cwd=base,capture_output=True,timeout=15)
                print(mode,result.stdout.decode(errors='replace'),result.stderr.decode(errors='replace'),flush=True)
                assert result.returncode==0 and b'1 passed' in result.stdout
            page.goto('data:text/html,<title>FlowDeckDomainTest</title><p>secret</p>')
            time.sleep(.25)
            run(0)
            print('PASS domain matching and panel dispatch')
        finally:
            browser.close()
            server.shutdown()

def main():
    import os
    from verify_panel import test_host
    if not os.environ.get("FD_TEST_BINARY"):os.environ["FD_TEST_BINARY"]=str(test_host())
    name='FlowDeck'+uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        desktop=win32service.CreateDesktop(name,0,0x1ff,None)
        try:
            startup=win32process.STARTUPINFO()
            startup.lpDesktop=name
            cmd=subprocess.list2cmdline([sys.executable,'-B',str(Path(__file__).resolve()),tmp,name])
            proc,thread,_,_=win32process.CreateProcess(sys.executable,cmd,None,None,False,subprocess.CREATE_NO_WINDOW,None,None,startup)
            thread.Close()
            try:
                status=win32event.WaitForSingleObject(proc,90000)
                if status:raise TimeoutError()
                text=(folder/'result.txt').read_text('utf8')
                print(text)
                assert not win32process.GetExitCodeProcess(proc) and 'PASS domain matching and panel dispatch' in text
            finally:proc.Close()
        finally:desktop.CloseDesktop()

if __name__=='__main__':
    if len(sys.argv)==1:main()
    else:
        from contextlib import redirect_stdout,redirect_stderr
        folder=Path(sys.argv[1])
        with open(folder/'result.txt','x',encoding='utf8') as out,redirect_stdout(out),redirect_stderr(out):
            try:worker(folder,sys.argv[2])
            except Exception:
                traceback.print_exc()
                sys.exit(1)
