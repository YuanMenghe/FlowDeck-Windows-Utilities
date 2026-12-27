import os,tempfile,unittest
from unittest.mock import patch,Mock
import desktop_ui as d

class Desktop(unittest.TestCase):
    def test_tray_success_process(self):
        import subprocess,sys
        from pathlib import Path
        # Replace the entire execution boundary before starting the real Tk
        # event loop. No Feishu, UAC, PnP or real user preferences.
        code="""
import sys,runpy,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import desktop_ui as d
action,message=sys.argv[2:]
d.remember(action,True)
def execute(kind,change):
    assert change and kind==action
    print('called',flush=True)
    return message
d.execute=execute
sys.argv=['notes_ui.py',action]
runpy.run_path(str(Path(d.__file__).with_name('notes_ui.py')),run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as folder:
            for (action,message),expected in d.TRAY_RESULTS.items():
                env=dict(os.environ,LOCALAPPDATA=folder,FLOWDECK_QUICK_ACTION=action,
                         FLOWDECK_TRAY_RESULT="1",FLOWDECK_SOURCE_VIEW="")
                result=subprocess.run([sys.executable,"-B","-X","utf8","-c",code,str(Path(d.__file__).parent),action,message],
                                      cwd=folder,env=env,timeout=15,capture_output=True)
                self.assertEqual(result.returncode,expected,result.stderr)
                self.assertEqual(result.stdout.strip(),b"called")

    def test_tray_unconfirmed_stays_open(self):
        import notes_ui,time
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,LOCALAPPDATA=folder):
            d.remember("display",True)
            for result in (d.Error("未能确认"),RuntimeError("sensitive"),"未确认"):
                ui=notes_ui.Window()
                ui.root.withdraw()
                try:
                    with patch.dict(os.environ,FLOWDECK_QUICK_ACTION="display",FLOWDECK_TRAY_RESULT="1"),\
                         patch.object(d,"execute",side_effect=[result]) as task,patch.object(ui.root,"deiconify") as show:
                        ui.start("display")
                        deadline=time.monotonic()+5
                        while ui.busy and time.monotonic()<deadline:
                            ui.root.update()
                            time.sleep(.01)
                        self.assertFalse(ui.busy)
                        show.assert_called_once()
                        self.assertFalse(hasattr(ui,"desktop_exit"))
                        self.assertIn("确认",ui.msg.get())
                        self.assertNotIn("sensitive",ui.msg.get())
                        task.assert_called_once_with("display",True)
                finally:ui.root.destroy()

    def test_local_opt_in(self):
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,LOCALAPPDATA=root):
            self.assertFalse(d.quick("display"))
            d.remember("display",True)
            self.assertTrue(d.quick("display"))
            self.assertFalse(d.quick("feishu"))
            d.remember("display",False)
            self.assertFalse(d.quick("display"))
    @patch("desktop_ui.Path.is_file",return_value=True)
    @patch("desktop_ui.subprocess.run")
    def test_banner(self,run,_):
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,LOCALAPPDATA=root):
            recent=d.preference("feishu").with_suffix(".recent")
            for code,label,value in [(11,"显示",b"show"),(10,"隐藏",b"hide")]:
                run.return_value=Mock(returncode=code)
                self.assertIn(label,d.execute("feishu",False))
                self.assertEqual(run.call_args.args[0][-1],"--read")
                self.assertEqual(recent.read_bytes(),value)
                self.assertIn("核验",d.execute("feishu",True))
                self.assertEqual(run.call_args.args[0][-1],"--toggle")
            for code in [1,2,3,4,5,6,7,8,9]:
                run.return_value=Mock(returncode=code)
                self.assertRaises(d.Error,d.banner,True)
                self.assertFalse(recent.exists())
    def test_no_automatic_change(self):
        import notes_ui
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,LOCALAPPDATA=root),patch.object(d,"execute") as task:
            for opt,mode,expected in [(False,"display",0),(True,"",0),(True,"feishu",0),(True,"display",1)]:
                d.remember("display",opt)
                os.environ["FLOWDECK_QUICK_ACTION"]=mode
                ui=notes_ui.Window()
                ui.root.withdraw()
                ui.run=lambda fn,callback:fn()
                ui.start("display")
                ui.close()
                self.assertEqual(task.call_count,expected)
            task.assert_called_once_with("display",True)
