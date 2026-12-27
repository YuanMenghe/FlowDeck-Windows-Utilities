from pathlib import Path
import tempfile,unittest
from unittest.mock import Mock,patch
import selection as s

class ShellViews(unittest.TestCase):
    def test_overlapping_tab_views(self):
        gui=Mock()
        gui.FindWindowEx.return_value=11
        gui.GetClientRect.return_value=(0,0,900,600)
        gui.IsIconic.return_value=False
        gui.IsWindowVisible.return_value=True
        gui.IsChild.side_effect=lambda tab,child:(tab,child) in ((11,111),(22,222))
        gui.ChildWindowFromPointEx.return_value=11
        self.assertTrue(s.active_tab(gui,10,111))
        self.assertFalse(s.active_tab(gui,10,222))
        gui.ChildWindowFromPointEx.return_value=22
        self.assertFalse(s.active_tab(gui,10,111))
        self.assertFalse(s.active_tab(gui,10,222))
        gui.FindWindowEx.return_value=22
        self.assertTrue(s.active_tab(gui,10,222))
        gui.IsIconic.return_value=True
        self.assertFalse(s.active_tab(gui,10,222))
        gui.FindWindowEx.return_value=0
        self.assertTrue(s.active_tab(gui,10,333))

    def test_tabs(self):
        handles={1:100,2:200,3:300}
        reader=Mock(side_effect=lambda w:[w])
        for target in (1,2,3):
            self.assertEqual(s.exact((7,42,100*target),list(handles),lambda _:True,handles.get,reader),[target])
        for candidates in ([1,1],[2,3],[]):
            reader.reset_mock()
            self.assertFalse(s.exact((7,42,100),candidates,lambda _:True,handles.get,reader))
            reader.assert_not_called()

    def test_race(self):
        origin=(7,42,100)
        self.assertFalse(s.exact(origin,[1],lambda _:True,lambda _:100,Mock(side_effect=[["one"],["two"]])))
        self.assertFalse(s.exact(origin,[1],lambda _:True,Mock(side_effect=[100,200]),lambda _:["one"]))
        self.assertFalse(s.exact(origin,[1],Mock(side_effect=[True,False]),lambda _:100,lambda _:["one"]))

    def test_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a,b,c=[root/x for x in ("甲.pdf","乙.pdf","丙.docx")]
            for p in (a,b,c):p.touch()
            self.assertTrue(s.compatible("tree",[root]))
            self.assertFalse(s.compatible("tree",[a]))
            self.assertTrue(s.compatible("pdf=2",[b,a]))
            self.assertTrue(s.compatible("pdf=6",[b,a]))
            self.assertFalse(s.compatible("pdf=6",[a,c]))
            self.assertFalse(s.compatible("pdf=3",[a,b]))
            self.assertTrue(s.compatible("pdf=2",[a,c]))
            other=root/"不支持.exe"
            other.touch()
            self.assertFalse(s.compatible("pdf=2",[a,other]))
            self.assertFalse(s.compatible("pdf=3",[c]))
            with patch.dict("sys.modules",{"translation_draft":None,"doc_translate":None,"lxml":None}):
                self.assertTrue(s.compatible("translate",[c]))
            self.assertFalse(s.compatible("translate",[a,c]))
            self.assertTrue(s.compatible("rename",[a,c]))
            self.assertFalse(s.compatible("rename",[a,a]))
            self.assertFalse(s.compatible("import",[]))

    def test_timeout_and_bad_handle(self):
        with patch.object(s.subprocess,"run",side_effect=TimeoutError) as call:
            self.assertEqual(s.from_origin("invalid","rename"),[])
            call.assert_not_called()
            self.assertEqual(s.from_origin("1,2,3","rename"),[])
            call.assert_called_once()

    def test_prefill(self):
        import notes_ui
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"临时.docx"
            path.touch()
            with patch.object(s,"from_origin",return_value=[path]),patch.dict(s.os.environ,{"FLOWDECK_SOURCE_VIEW":"1,2,3"}):
                w=notes_ui.Window()
                w.root.withdraw()
                try:
                    editor=w.start("rename")
                    self.assertEqual(editor.files[0].path,path)
                    self.assertTrue(path.exists())
                finally:w.close()
