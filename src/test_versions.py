import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
import versions as v

DATA=b"synthetic release"
def release(tag="v0.2.0",**opts):
    return dict(tag_name=tag,prerelease=False,draft=False,assets=[
        dict(state="uploaded",name="FlowDeck-Basic.zip",size=len(DATA),
             digest="sha256:"+hashlib.sha256(DATA).hexdigest(),**opts)])

def response(data,status=200,url=None):
    r=Mock(status=status)
    r.getheader.return_value=url
    r.read.side_effect=[data,b""]
    return r

class Versions(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.original=self.root/"FlowDeck.exe"
        self.original.write_bytes(b"original")
        self.settings=self.root/"settings"
        self.settings.write_bytes(b"mock")
        network=patch.object(v.http.client,"HTTPSConnection")
        self.addCleanup(network.stop)
        self.https=network.start()
        self.conn=self.https.return_value
        self.api=self.conn.getresponse
        self.repo="example/FlowDeck"

    def tearDown(self):
        self.assertEqual(self.original.read_bytes(),b"original")
        self.assertEqual(self.settings.read_bytes(),b"mock")
        self.assertFalse(list(self.root.glob("*.part")))

    def load(self,*rows):
        self.api.return_value=response(json.dumps(rows or [release()]).encode())
        return v.releases("https://github.com/"+self.repo+"/")

    def test_tag_order_and_old_version(self):
        bad=release()
        bad["assets"][0]["name"]="../FlowDeck-Basic.zip"
        old=release("v0.0.9")
        rows=self.load(bad,old,release("v0.10.0"),release(),release("0.1.0"),
                       release("v0.4.0")|{"prerelease":True},release("v0.5.0")|{"draft":True},
                       release("v0.4.0/../x"),release("v0.4.0-beta"))
        self.assertEqual([x.tag for x in rows],["v0.10.0","v0.2.0","0.1.0","v0.0.9"])
        self.assertIn("旧版",rows[-1].label)
        self.assertIn("同版本",rows[-2].label)
        self.assertIn("新版",rows[0].label)
        self.api.side_effect=[response(b"",302,"https://release-assets.githubusercontent.com/asset?x=2"),response(DATA)]
        self.assertEqual(v.download(rows[-1],self.root).read_bytes(),DATA)
        self.assertEqual(self.conn.request.call_args_list[1].args[1],"/example/FlowDeck/releases/download/v0.0.9/FlowDeck-Basic.zip")
        self.assertEqual(self.conn.request.call_args.args[1],"/asset?x=2")

    def test_invalid_source(self):
        for name in ("https://github.com.fake/a/b","evil/..","../repo","a/b?t=secret","https://x@github.com/a/b","a/b#c"):
            with self.assertRaises(ValueError):v.releases(name)
        self.https.assert_not_called()

    def test_reject_unknown_redirect(self):
        item=self.load()[0]
        for url in ("https://github.com@other.invalid/z","http://github.com/abc","https://example.org/abc"):
            self.api.return_value=response(b"",302,url)
            with self.assertRaises(ValueError):v.download(item,self.root)
        self.assertEqual(self.https.call_count,4)

    def test_failure(self):
        item=self.load()[0]
        for reply in [response(b"short"),response(b"X"*len(DATA)),response(DATA+b"x"),response(b"",404)]:
            self.api.return_value=reply
            with self.assertRaises(ValueError):v.download(item,self.root)
        self.api.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):v.download(item,self.root)
        self.assertFalse(list(self.root.glob("*.zip")))

    def test_cancel_after_data(self):
        item=self.load()[0]
        self.api.return_value=response(DATA)
        cancel=v.threading.Event()
        with self.assertRaisesRegex(ValueError,"取消"):
            v.download(item,self.root,cancel,lambda size:cancel.set())
        self.assertFalse(list(self.root.glob("*.zip")))

    def test_panel(self):
        import tkinter as tk
        from tkinter import ttk
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        tabs=ttk.Notebook(root)
        buttons={}
        class UI:
            def button(self,parent,text,cmd,*args):
                buttons[text]=cmd
            def run(self,task,done,*,locked,on_finish=None):
                result=task()
                if on_finish:on_finish()
                done(result)
        ui=UI()
        ui.root=root
        v.panel(ui,tabs)
        tab=tabs.winfo_children()[0]
        fields=tab.winfo_children()
        entry=next(w for w in fields if type(w)==ttk.Entry)
        choices=next(w for w in fields if isinstance(w,ttk.Combobox))
        entry.insert(0,self.repo)
        self.https.assert_not_called()
        self.api.side_effect=[response(json.dumps([release()]).encode()),response(DATA)]
        buttons["检查 GitHub 版本"]()
        self.assertEqual(choices.current(),0)
        with patch("tkinter.messagebox.askyesno",return_value=True),patch("tkinter.filedialog.askdirectory",return_value=str(self.root)):
            buttons["下载所选版本"]()
        self.assertEqual(next(self.root.glob("*.zip")).read_bytes(),DATA)
        entry.delete(0,"end")
        self.assertEqual(choices.current(),-1)

    def test_no_overwrite(self):
        item=self.load()[0]
        path=self.root/(item.tag+"-"+item.name)
        path.write_bytes(b"original")
        with self.assertRaises(FileExistsError):v.download(item,self.root)
        self.assertEqual(path.read_bytes(),b"original")

    def test_missing_checks(self):
        for key,value in [("size",0),("size",3<<30),("digest",None),("digest","sha256:bad"),("state","pending")]:
            row=release()
            row["assets"][0][key]=value
            self.assertEqual(self.load(row),[])

    def test_version_matches_build(self):
        import tomllib
        manifest=Path(__file__).resolve().parents[1]/"Cargo.toml"
        self.assertEqual(tomllib.loads(manifest.read_text("utf8"))["package"]["version"],v.CURRENT)
