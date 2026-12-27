import base64
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from doc_translate import Error, translate_docx


def fake(blocks):
    return [dict(id=b['id'], text=b['text'].replace('Title','标题').replace('Label','标签')
                 .replace('See','参见').replace('Note','说明').replace('Link','链接'))
            for b in blocks]


class DocTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src = Path(folder.name)/'原件.docx'
        self.dest = Path(folder.name)/'译文.docx'
        doc = Document()
        p = doc.add_heading('Title ', 1)
        p.add_run('Label 12.5% ').bold=True
        p.add_run('Note {{NAME}}').italic=True
        p = doc.add_paragraph('See ')
        link = OxmlElement('w:hyperlink')
        link.set(qn('r:id'),doc.part.relate_to('https://example.org',RT.HYPERLINK,is_external=True))
        link.append(p.add_run('Link')._r)
        p._p.append(link)
        p.add_run('HIDDEN').font.hidden=True
        p = doc.add_paragraph()
        for op in ('begin','separate','end'):
            field = OxmlElement('w:fldChar')
            field.set(qn('w:fldCharType'), op)
            p.add_run()._r.append(field)
            if op=='begin':
                ins = OxmlElement('w:instrText')
                ins.text='DATE'
                p.add_run()._r.append(ins)
            if op=='separate':
                p.add_run('September')
        doc.sections[0].header.paragraphs[0].text='Label'
        doc.sections[0].footer.paragraphs[0].text='Note'
        doc.add_table(rows=1,cols=1).cell(0,0).text='Label 0.034'
        doc.add_picture(BytesIO(base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')))
        doc.save(self.src)
        self.original=self.src.read_bytes()

    def test_roundtrip(self):
        seen=[]
        def callback(blocks):
            seen.extend(blocks)
            return fake(blocks)
        result=translate_docx(self.src,self.dest,callback)
        self.assertEqual(result['blocks'],5)
        self.assertEqual(result['batches'],1)
        for hidden in ('example.org','September','DATE','HIDDEN'):
            self.assertNotIn(hidden,str(seen))
        self.assertEqual(self.src.read_bytes(),self.original)
        new=Document(self.dest)
        title=new.paragraphs[0]
        self.assertEqual(title.text,'标题 标签 12.5% 说明 {{NAME}}')
        self.assertTrue(title.runs[1].bold)
        self.assertTrue(title.runs[2].italic)
        self.assertIn('链接',new.paragraphs[1]._p.xml)
        self.assertIn('DATE',new.paragraphs[2]._p.xml)
        self.assertIn('September',new.paragraphs[2].text)
        self.assertEqual(new.tables[0].cell(0,0).text,'标签 0.034')
        self.assertEqual(new.sections[0].header.paragraphs[0].text,'标签')
        self.assertEqual(new.sections[0].footer.paragraphs[0].text,'说明')
        self.assertEqual(len(new.inline_shapes),1)
        with ZipFile(self.src) as s, ZipFile(self.dest) as d:
            self.assertEqual(s.namelist(),d.namelist())
            for name in s.namelist():
                if name not in ('word/document.xml','word/header1.xml','word/footer1.xml'):
                    self.assertEqual(s.read(name),d.read(name))

    def test_unsafe_changes(self):
        for old,new in [('12.5%','12%'),('{{NAME}}',''),('[[FD1]]',''),('[[FD1]]','[[FD2]]')]:
            def broken(blocks):
                blocks[0]['text']=blocks[0]['text'].replace(old,new)
                return blocks
            with self.assertRaises(Error):
                translate_docx(self.src,self.dest,broken)
            self.assertFalse(self.dest.exists())
        for callback in [lambda b:b[::-1], lambda b:b[:-1], lambda b:None]:
            with self.assertRaises(Error):
                translate_docx(self.src,self.dest,callback)
            self.assertFalse(self.dest.exists())

    def test_batches_fail_closed(self):
        doc = Document(self.src)
        for _ in range(34):
            doc.add_paragraph('Label')
        doc.save(self.src)
        calls=[]
        def fail(blocks):
            calls.append(len(blocks))
            if len(calls)>1:
                raise RuntimeError('stop')
            return fake(blocks)
        with self.assertRaises(Error):
            translate_docx(self.src,self.dest,fail)
        self.assertEqual(calls,[32,7])
        self.assertFalse(self.dest.exists())

    def test_no_overwrite(self):
        with self.assertRaises(Error):
            translate_docx(self.src,self.src,fake)
        def race(blocks):
            self.dest.write_bytes(b'other')
            return fake(blocks)
        with self.assertRaises(Error):
            translate_docx(self.src,self.dest,race)
        self.assertEqual(self.dest.read_bytes(),b'other')
        self.assertEqual(self.src.read_bytes(),self.original)


if __name__ == '__main__':
    unittest.main()
