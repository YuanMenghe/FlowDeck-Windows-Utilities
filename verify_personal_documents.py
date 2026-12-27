"""Run the personal package's local conversion routes on generated samples."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import tempfile
from zipfile import ZipFile

OUT=Path(__file__).resolve().parents[1]
TEST=r'''
from pathlib import Path
from zipfile import ZipFile
import json, os, sys, shutil, re, threading, io
from urllib.parse import unquote
from unittest import TestCase
from unittest.mock import patch
from PIL import Image, ImageDraw, ImageFont
import pymupdf
from docx import Document
from pptx import Presentation
import openpyxl
root=Path.cwd()
sys.path.insert(0,str(root/'src'))
import convert_local as converter
import scan_local

assert not any(shutil.which(x) for x in ('pandoc','ebook-convert','tesseract'))
assert scan_local.ocr_command()[1]==root/'ocr'
assert converter._calibre() is None
sample=root/'本地 转换 #1'
sample.mkdir()
font=ImageFont.truetype(str(Path(os.environ['WINDIR'])/'Fonts/arial.ttf'),54)
def picture(text):
    image=Image.new('RGB',(1000,240),'white')
    ImageDraw.Draw(image).text((50,80),text,fill='black',font=font)
    return image
png=sample/'原始图片.png'
picture('Project 12345').save(png)
pdf=sample/'混合三页样本.pdf'
with pymupdf.open() as doc:
    doc.new_page(width=500,height=120).insert_text((30,70),'Report 45678',fontsize=28)
    doc.new_page(width=500,height=120)
    buf=io.BytesIO()
    picture('Project 12345').save(buf,'PNG')
    page=doc.new_page(width=500,height=120)
    page.insert_image(page.rect,stream=buf.getvalue())
    doc.save(pdf)
word=sample/'中文图文.docx'
doc=Document()
doc.add_paragraph("结果 12.5%")
doc.add_picture(str(png))
table=doc.add_table(rows=2,cols=2)
for cell,text in zip(table._cells,['组别','指标','A','0.034']):cell.text=text
doc.save(word)
check=TestCase()
report={}
def read(path):
    fmt=path.suffix
    if fmt=='.md':
        text=path.read_text('utf8')
        links=re.findall(r'!\[[^]]*\]\(([^)]+)\)',text)
        assert len(links)==(3 if source==pdf else 1),text[:200]
        for link in links:
            file=path.parent/unquote(link)
            assert file.resolve().is_relative_to(path.parent) and file.is_file(),link
            with Image.open(file) as image:image.verify()
        return text
    if fmt=='.pdf':
        with pymupdf.open(path) as doc:
            assert len(doc)==1 and doc[0].get_images()
            assert doc[0].get_pixmap().width>100
        return None
    if fmt=='.html':
        text=path.read_text('utf8')
        assert 'data:image/' in text
        return text
    if fmt=='.mobi':
        assert converter._valid_mobi(path)
        return path.read_bytes().decode('utf8','ignore')
    if fmt=='.epub':
        with ZipFile(path) as z:
            assert z.testzip() is None
            assert any(x.lower().endswith(('.png','.jpeg','.jpg')) for x in z.namelist())
            return ''.join(z.read(x).decode() for x in z.namelist() if x.endswith('.xhtml'))
    if fmt=='.docx':
        document=Document(path)
        assert len(document.inline_shapes)==(3 if source==pdf else 1)
        return ' '.join(p.text for p in document.paragraphs)
    if fmt=='.xlsx':
        book=openpyxl.load_workbook(path,read_only=True)
        assert len(book.worksheets)==(3 if source==pdf else 1)
        try:return ' '.join(str(c.value) for s in book for row in s for c in row)
        finally:book.close()
    if fmt=='.pptx':
        ppt=Presentation(path)
        assert len(ppt.slides)==(3 if source==pdf else 1),len(ppt.slides)
        assert all(any(hasattr(s,'image') for s in slide.shapes) for slide in ppt.slides)
        return ' '.join(getattr(shape,'text','') for slide in ppt.slides for shape in slide.shapes)
    raise ValueError(fmt)

failures=[]
with patch.object(converter,'_word_available',return_value=False):
    for source in (word,png,pdf):
        expected={'.md','.html','.epub','.mobi'}
        if source!=word:expected.update(('.xlsx','.pptx','.docx'))
        if source==png:expected.add('.pdf')
        assert set(converter.supported_targets(source))==expected,converter.requirements(source.suffix)
        original=source.read_bytes()
        for suffix in sorted(expected):
            route=source.suffix+' -> '+suffix
            target=sample/('结果 # '+source.stem+suffix)
            try:
                cancelled=threading.Event()
                cancelled.set()
                with check.assertRaises(InterruptedError):converter.convert(source,target,cancelled)
                assert not target.exists()
                converter.convert(source,target)
                text=read(target)
                if text is not None:
                    required=['结果','12.5%','0.034'] if source==word else ['12345']
                    if source==pdf:required.append('45678')
                    for marker in required:
                        assert marker in text,(marker,text[:230])
                    if source==pdf:
                        assert text.index('45678') < text.index('12345')
                        if suffix in ('.md','.docx','.pptx','.xlsx'):
                            assert text.index('45678') < text.index('未识别出文字') < text.index('12345')
                before=target.read_bytes()
                with check.assertRaises(FileExistsError):converter.convert(source,target)
                assert target.read_bytes()==before and source.read_bytes()==original
                assert not list(sample.glob('.flowdeck-*'))
                report[route]=len(before)
                print('PASS',route,flush=True)
            except Exception as error:
                failures.append(route)
                print('FAIL',route,repr(error),flush=True)
if failures:raise RuntimeError(failures)
(root/'routes.json').write_text(json.dumps(report),'utf8')
'''

def main(directory=None):
    edition='Compact' if directory else 'Personal'
    archive=(directory or OUT)/f'FlowDeck-{edition}.zip'
    with archive.open('rb') as src:
        digest=hashlib.file_digest(src,'sha256').hexdigest()
    if digest!=json.loads(archive.with_suffix('.json').read_text('utf8'))['sha256']:
        raise ValueError("Archive checksum mismatch")
    with tempfile.TemporaryDirectory(prefix='flowdeck-docs-') as temp:
        folder=Path(temp)/'便携 目录'
        with ZipFile(archive) as z:z.extractall(folder)
        profile=Path(temp)/'profile'
        profile.mkdir()
        env={k:os.environ[k] for k in ('WINDIR','SystemRoot','COMSPEC')}
        env.update(PATH=str(Path(env['WINDIR'])/'System32'),APPDATA=str(profile),
                   LOCALAPPDATA=str(profile),USERPROFILE=str(profile),TEMP=str(profile),TMP=str(profile))
        process=subprocess.run([folder/'runtime/python.exe','-I','-B','-X','utf8','-c',TEST],
                               cwd=folder,env=env,timeout=720)
        if process.returncode:raise SystemExit(process.returncode)
        results=json.loads((folder/'routes.json').read_text('utf8'))
    report={'package':digest,'word_detection':'disabled for this test',
            'pdf_pages':['native text','blank','scanned image'],'output_bytes':results}
    (archive.parent/f'FlowDeck-{edition}-documents.json').write_text(json.dumps(report,indent=2),'utf8')

if __name__=='__main__':
    import argparse
    if not __debug__:raise SystemExit("Assertions required")
    parser=argparse.ArgumentParser()
    parser.add_argument("--compact",type=Path)
    main(parser.parse_args().compact)
