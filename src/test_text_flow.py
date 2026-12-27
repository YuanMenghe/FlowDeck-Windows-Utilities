import tempfile
import unittest
import tkinter as tk
from pathlib import Path
from text_flow import Editor, STEPS, load


class Flow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"config"/"flow.json"
        self.source = "  secret%FF  \n  secret%FF  "
        self.out = []
        self.open()
        for key in ["strip", "unique", "url"]:
            self.e.choice.current(tuple(STEPS).index(key))
            self.e.add()
        self.e.move(-1)

    def open(self):
        self.e = Editor(self.root, lambda: self.source, self.out.append, self.path)
        self.e.win.withdraw()
        self.addCleanup(self.cleanup_editor, self.e)

    def cleanup_editor(self, e):
        if e.win.winfo_exists():
            e.close()

    def wait(self):
        self.root.after(900, self.root.quit)
        self.root.mainloop()

    def test_retry(self):
        self.e.persist()
        self.assertEqual(self.path.read_text(), '["strip", "url", "unique"]')
        self.e.close()
        self.open()
        e = self.e
        self.assertEqual(e.steps, ["strip", "url", "unique"])
        e.start()
        self.wait()
        self.assertEqual(e.index, 1)
        self.assertIn("第 2 步", e.status.get())
        self.assertNotIn("secret", e.status.get())
        self.assertTrue(e.apply.instate(["disabled"]))
        e.preview.replace("1.0", "end-1c", " A%20B\n A%20B")
        e.advance(True)
        self.wait()
        self.assertEqual(e.index, 3)
        self.assertFalse(self.out)
        e.apply.invoke()
        self.assertEqual(self.out, [" A B"])

    def test_stop(self):
        e = self.e
        e.start()
        e.stop()
        self.wait()
        self.assertEqual(e.index, 1)
        self.assertIn("已停止", e.status.get())
        e.select(1)
        e.move(0)
        e.advance(False)
        e.advance(False)
        self.source = "changed"
        e.apply.invoke()
        self.assertIn("已更改", e.status.get())
        e.close()
        self.assertFalse(self.out)

    def test_bad_config(self):
        self.e.persist()
        self.e.close()
        self.path.write_text('["shell"]')
        with self.assertRaises(ValueError):
            load(self.path)
        self.open()
        self.e.persist()
        self.assertEqual(self.path.read_text(), '["shell"]')

    def test_stale_editor_after_migration(self):
        self.e.persist()
        self.path.write_text('["upper"]')
        self.e.persist()
        self.assertIn("其他窗口",self.e.status.get())
        self.assertEqual(load(self.path),["upper"])
