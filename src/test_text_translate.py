from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from doc_translate import translate_file, Error


class Test(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.seen=[]

    def fake(self,blocks):
        self.seen.extend(blocks)
        return [dict(b,text=b['text'].replace('Label','标签').replace('Data','数据')) for b in blocks]

    def run_file(self,ext,source,dual=False):
        path=self.folder/('source'+ext)
        path.write_bytes(source.encode('utf8'))
        target=self.folder/('out'+ext)
        result=translate_file(path,target,self.fake,bilingual=dual)
        self.assertGreater(result['blocks'],0)
        self.assertEqual(path.read_bytes(),source.encode('utf8'))
        self.assertNotIn('SECRET',str(self.seen))
        return target.read_bytes().decode('utf8')

    def test_markdown(self):
        text=('\ufeff---\r\ntitle: SECRET\r\n---\r\n# Label {{SECRET}}\r\n'
              '- [x] **Label 12.5%** [Data](https://example.org/SECRET_a(b) "SECRET")\r\n'
              '![SECRET](assets/SECRET.png)\r\n'
              '| Data | Label |\r\n|---|---|\r\n'
              '~~~python\r\nfoo("SECRET")\r\n~~~\r\n'
              'Label \x60SECRET\x60 $SECRET$ https://example.org/SECRET_Y\r\n'
              '[SECRET]: /asset/SECRET\r\n'
              '<script>SECRET</script>\r\nLabel')
        self.assertEqual(self.run_file('.md',text),text.replace('Label','标签').replace('Data','数据'))

    def test_html(self):
        text='''<!DOCTYPE html><html lang="en"><head><style>.SECRET{color:red}</style></head>
<body><h1>Label 9</h1><!--SECRET--><a href="/SECRET">Data</a>
<img alt="SECRET" src="SECRET.jpg"><pre>SECRET</pre><code>SECRET</code>
<span hidden>SECRET</span><script>window.SECRET=1</script>
<p>Label &amp; Data</p><p>{{SECRET}} Label</p></body></html>'''
        self.assertEqual(self.run_file('.html',text),text.replace('Label','标签').replace('Data','数据'))

    def test_styled_units(self):
        for ext,text in [
            (".md","Label **12.5** mg/kg/day Data"),
            (".html","<p>Label <strong>12.5</strong>&nbsp;mg/kg/day Data</p>"),
            (".html","<p>Label <b>12.5</b> <span class='unit'>mg</span>/kg/day Data</p>"),
            (".md","Label **12.5** mg/kg/day Data\n"+"Label\n"*32),
            (".html","<p>"+"<b>Label</b> "*32+"<b>12.5</b> mg/kg/day Data</p>")
        ]:
            src=self.folder/("source"+ext)
            src.write_text(text,encoding="utf8")
            dest=self.folder/("target"+ext)
            def change(batch):
                self.assertNotIn("12.5",str(batch))
                return [dict(b,text=b["text"].replace("day","week")) for b in batch]
            for dual in (False,True):
                with self.assertRaisesRegex(Error,"单位"):
                    translate_file(src,dest,change,bilingual=dual)
                self.assertFalse(dest.exists())
            translate_file(src,dest,self.fake)
            self.assertEqual(dest.read_text(encoding="utf8"),text.replace("Label","标签").replace("Data","数据"))
            dest.unlink()

    def test_do_not_join_cells(self):
        for ext,source in ((".html","<td>5</td><td>mg Data</td>"),(".md","| 5 | mg Data |")):
            src=self.folder/("source"+ext)
            src.write_text(source,encoding="utf8")
            dest=self.folder/("target"+ext)
            translate_file(src,dest,lambda batch:[dict(batch[0],text="毫克 数据")])
            self.assertIn("毫克 数据",dest.read_text(encoding="utf8"))

    def test_dual(self):
        self.assertEqual(self.run_file('.markdown','- **Label**',True),'- **Label / 标签**')
        self.assertEqual(self.run_file('.htm','<p>Data</p>',True),'<p>Data / 数据</p>')

    def test_bad_translation(self):
        src=self.folder/'x.md'
        src.write_text('Label 12.5% 15')
        out=self.folder/'other.md'
        for value in ('标签 13% 15','标签 15 12.5%','标签\n12.5% 15'):
            with self.assertRaises(Error):
                translate_file(src,out,lambda b:[dict(b[0],text=value)])
            self.assertFalse(out.exists())
        with self.assertRaises(Error):
            translate_file(src,src,self.fake)

    def test_generated_markup(self):
        src=self.folder/'x.html'
        src.write_text('Label')
        target=self.folder/'result.html'
        translate_file(src,target,lambda b:[dict(b[0],text='Smith & Jones < 目标')])
        self.assertEqual(target.read_text('utf8'),'Smith &amp; Jones &lt; 目标')

    def test_batch_fail(self):
        src=self.folder/'x.md'
        src.write_text('Label\n'*34)
        out=self.folder/'out.md'
        with self.assertRaises(Error):
            translate_file(src,out,lambda b:self.fake(b) if len(b)==32 else [])
        self.assertEqual(len(self.seen),32)
        self.assertFalse(out.exists())


if __name__=='__main__':
    unittest.main()
