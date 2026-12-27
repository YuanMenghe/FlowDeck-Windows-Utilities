"""Exercise helper colors without opening files or using the real profile."""
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import notes_ui,ui_theme

class HelperThemes(unittest.TestCase):
    def setUp(self):
        base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(base)))
        self.file=base/"FlowDeck/theme.txt"
        self.file.parent.mkdir()
        self.file.write_bytes(b"dark")
        self.enterContext(patch.object(ui_theme,"DARK",False))

    def window(self):
        ui=notes_ui.Window()
        ui.root.withdraw()
        ui.selected=[]
        self.addCleanup(ui.root.destroy)
        return ui

    def test_modes(self):
        self.file.unlink()
        self.assertFalse(ui_theme.prefers_dark())
        for data,expected in [(b"dark",True),(b"light",False),(b"invalid",False),(b"dark\n",False)]:
            self.file.write_bytes(data)
            self.assertEqual(ui_theme.prefers_dark(),expected)
        self.file.write_bytes(b"system")
        for value in (False,True):
            with patch.object(ui_theme,"system_dark",return_value=value):
                self.assertEqual(ui_theme.prefers_dark(),value)

    def test_close_stops_preview_timer(self):
        import translate_ui,threading
        ui=notes_ui.Window()
        ui.root.withdraw()
        stop=threading.Event()
        translate_ui._reviewer(ui,"fixture",stop)
        ui.root.destroy()
        self.assertTrue(stop.is_set())
        self.assertFalse(ui.root.tk.call("after","info"))

    def test_widgets(self):
        ui=self.window()
        ui.setup()
        style=ttk.Style(ui.root)
        self.assertEqual(ui.root.cget("background"),ui_theme.CANVAS)
        self.assertEqual(str(ui.section.cget("foreground")),ui_theme.MINT)
        for kind in ("TEntry","TCombobox","TSpinbox"):
            self.assertEqual(style.lookup(kind,"fieldbackground",("readonly",)),ui_theme.PANEL)
        self.assertEqual(style.lookup("Treeview","background",("selected",)),ui_theme.SELECT)
        self.assertEqual(style.lookup("Go.TButton","foreground"),"#ffffff")
        self.assertEqual(style.lookup("Go.TButton","foreground",("disabled",)),ui_theme.MUTED)
        self.assertEqual(style.lookup("Go.TButton","background",("disabled",)),ui_theme.PANEL)
        for cls in (tk.Text,tk.Listbox,tk.Entry):
            item=cls(ui.main)
            self.assertEqual(item.cget("background"),ui_theme.PANEL)
            self.assertEqual(item.cget("foreground"),ui_theme.INK)

    def test_tools(self):
        import convert_ui,tree_ui,layout_ui,translate_ui,rename_ui
        ui=self.window()
        editor=rename_ui.Editor(ui)
        self.assertEqual(editor.edit.cget("background"),ui_theme.PANEL)
        self.assertEqual(editor.edit.cget("foreground"),ui_theme.INK)
        self.assertEqual(str(editor.tree.tag_configure("bad","foreground")),"#ffaba2")
        for show in (tree_ui.present,convert_ui.present,translate_ui.present,lambda u:layout_ui.present(u,0)):
            with self.subTest(tool=show):
                app=self.window()
                show(app)
                self.assertTrue(app.main.winfo_children())
                self.assertEqual(app.root.cget("background"),ui_theme.CANVAS)

    def test_model_input_unchanged(self):
        import table_review
        from PIL import Image
        image=Image.new("RGB",(100,60),"white")
        def render(dark):
            with patch.object(ui_theme,"DARK",dark):
                return list(table_review.sheets(image,{"A1":(0,0,90,50)}))
        self.assertEqual(render(False),render(True))

    def test_light(self):
        self.file.write_bytes(b"light")
        ui=self.window()
        self.assertEqual(ui.root.cget("background"),"white")
        self.assertEqual(str(ui.section.cget("foreground")),"#24776b")
        self.assertEqual(ttk.Style(ui.root).lookup("TButton","background"),"#edf3fb")
