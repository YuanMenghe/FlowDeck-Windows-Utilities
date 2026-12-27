import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import note_import as ni

BOOK = "20210101010101-1234567"


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.client = Mock(notebook=BOOK)
        self.client.upload_attachment.side_effect = lambda data, ext: "assets/demo." + ext
        self.client.save.return_value = {"id":"fake"}
        self.md = self.base/"文档.md"
        self.png = self.base/"图"/"test 1.png"
        self.png.parent.mkdir()
        self.png.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")
        self.pdf = self.base/"样本.pdf"
        self.pdf.write_bytes(b"%PDF-1.4\nsynthetic")

    def test_explicit_images(self):
        self.md.write_text("# 标题\n- 内容\n![ok](./图/test%201.png)\n![bad](../secret.png)\n"
                           "![x](https://example.com/x)\n<img src=file:///secret>\n"
                           "![abs](C:/secret)\n![local](unknown.png)\n{{query}}", encoding="utf8")
        files = ni.preview((self.md,self.png,self.pdf))
        original = ni._read
        with patch.object(ni, "_read", wraps=original) as reads:
            result = ni.import_files(self.client, files, agreed=True)
        self.assertEqual([call.args[0] for call in reads.call_args_list], list(files))
        self.assertEqual(result["uploads"], 2)
        self.assertEqual(result["missing"], 5)  # Four unmatched Markdown sources plus one HTML image.
        text = self.client.save.call_args.kwargs["text"]
        self.assertIn("# 标题\n- 内容", text)
        self.assertIn("![图片](assets/demo.png)", text)
        self.assertIn("(assets/demo.pdf)", text)
        for bad in ("https://", "C:/", "unknown.png", "<img", "{{query}}"):
            self.assertNotIn(bad, text)

    def test_ocr_and_fenced_examples_are_text(self):
        example='![示例](图/test%201.png) <img src="images/test.png">'
        self.md.write_text("    "+example+"\n\n~~~md\n"+example+"\n~~~\n\n![原页](图/test%201.png)",encoding="utf8")
        result=ni.import_files(self.client,ni.preview([self.md,self.png]),agreed=True)
        text=self.client.save.call_args.kwargs["text"]
        self.assertEqual(text.count(ni.sy.plain(example)),2)
        self.assertEqual(text.count("![图片](assets/demo.png)"),1)
        self.assertEqual(result["missing"],0)

    def test_indented_measurement_is_not_double_escaped(self):
        import result_note
        example="    Sample 12.5 mg/L"
        for text in (ni._render(None,example,{})[0],result_note.illustrated(example,{})):
            self.assertFalse(text.startswith("    "))
            self.assertEqual(text.strip(),ni.sy.plain(example.strip()))

    def test_no_consent_no_read(self):
        files = ni.preview([self.png])
        with patch.object(ni, "_read") as read, self.assertRaises(ni.sy.Error):
            ni.import_files(self.client, files)
        read.assert_not_called()
        self.client.upload_attachment.assert_not_called()

    def test_changed(self):
        files = ni.preview([self.pdf])
        self.pdf.write_bytes(b"changed")
        with self.assertRaises(ni.sy.Error):
            ni.import_files(self.client, files, agreed=True)
        self.client.upload_attachment.assert_not_called()

    def test_limits(self):
        self.md.write_bytes(b"x"*(256*1024+1))
        for paths in ([self.md], [self.pdf]*2, [self.pdf]*21, [Path("rel.txt")], [], [self.base/".."/"s.txt"]):
            with self.assertRaises(ni.sy.Error):
                ni.preview(paths)

    def test_invalid_no_partial_upload(self):
        self.pdf.write_bytes(b"wrong")
        with self.assertRaises(ni.sy.Error):
            ni.import_files(self.client, ni.preview([self.png,self.pdf]), agreed=True)
        self.client.upload_attachment.assert_not_called()

    def test_failure_no_retry(self):
        self.client.upload_attachment.side_effect = ["assets/1.png",ni.sy.Error("中断")]
        with self.assertRaisesRegex(ni.sy.Error, "已确认上传 1"):
            ni.import_files(self.client, ni.preview([self.png,self.pdf]), agreed=True)
        self.assertEqual(self.client.upload_attachment.call_count,2)
        self.client.save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
