"""Local document conversion, intended to run on a GUI worker thread."""
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile


def _word_available():
    if sys.platform != "win32" or not importlib.util.find_spec("win32com"):
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"):
            return True
    except OSError:
        return False


# A block inside a merged cell makes Pandoc's GFM writer use its HTML
# fallback for that table alone. Keep the Image nodes in the AST until
# --extract-media has rewritten their paths, including nested tables.
_GFM_TABLES = """function Table(t)
  local function preserve(rows)
    for _, row in ipairs(rows) do
      for _, cell in ipairs(row.cells) do
        if cell.row_span > 1 or cell.col_span > 1 then
          cell.contents = {pandoc.Div(cell.contents)}
          return true
        end
      end
    end
  end
  if preserve(t.head.rows) or preserve(t.foot.rows) then return t end
  for _, body in ipairs(t.bodies) do
    if preserve(body.head) or preserve(body.body) then return t end
  end
end
"""


def _calibre():
    exe = shutil.which("ebook-convert")
    if exe:
        return exe
    for drive in ("ProgramFiles", "ProgramFiles(x86)"):
        if drive in os.environ:
            path = Path(os.environ[drive]) / "Calibre2" / "ebook-convert.exe"
            if path.is_file():
                return str(path)
    return None


def _builtin_mobi():
    return Path(__file__).with_name("epub2mobi.py").is_file()


def _mobi_worker(src, out):
    # Load only the bundled writer, never modules from the input directory.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import epub2mobi, logging, html, re
    logging.disable(logging.CRITICAL)
    # Match the UTF-8 navigation labels, including Chinese titles and authors.
    epub2mobi.MOBI_TEXT_ENCODING_ID=65001
    epub2mobi.MOBI_TEXT_ENCODING_PY=epub2mobi.MOBI_TEXT_ENCODING_NAME="utf-8"
    class Writer(epub2mobi.MobiWriter):
        @staticmethod
        def _safe_chunk_bytes(data,limit):
            if not data:raise SystemExit(22)
            chunks=[]
            start=0
            while start<len(data):
                end=min(start+limit,len(data))
                while end<len(data) and data[end]&0xc0==0x80:
                    end-=1
                if end<=start:raise ValueError("无效的 UTF-8 文本")
                chunks.append(data[start:end])
                start=end
            return chunks
    book=epub2mobi.parse_epub(src)
    if book.omitted_media:
        raise SystemExit(21)
    if not book.image_records and not html.unescape(re.sub("<[^>]+>", "",book.html_content)).strip():
        raise SystemExit(22)
    Writer(book).build(str(out),protected_input=src)


def _check_generated_epub(path,check):
    """Verify generated books before publishing or handing off to MOBI."""
    import posixpath
    from urllib.parse import unquote,urlsplit
    import zlib

    def require(ok):
        if not ok:raise ValueError

    def relative(base,href):
        url=urlsplit(href)
        part=unquote(url.path)
        require(not url.scheme and not url.netloc and part and not part.startswith("/"))
        target=posixpath.normpath(posixpath.join(posixpath.dirname(base),part))
        require(target in members and not target.startswith("../"))
        return target

    check()
    try:
        with zipfile.ZipFile(path) as book:
            names=book.namelist()
            members=set(names)
            require(names and names[0]=="mimetype" and len(names)==len(members))
            require(book.getinfo("mimetype").compress_type==zipfile.ZIP_STORED and
                    book.read("mimetype")==b"application/epub+zip")
            container=ElementTree.fromstring(book.read("META-INF/container.xml"))
            root=container.find("./{*}rootfiles/{*}rootfile")
            require(root is not None)
            opf=root.attrib["full-path"]
            package=ElementTree.fromstring(book.read(opf))
            manifest={}
            pages=set()
            images=set()
            for item in package.findall("./{*}manifest/{*}item"):
                key=item.attrib["id"]
                resource=relative(opf,item.attrib["href"])
                require(key and key not in manifest and book.getinfo(resource).file_size)
                manifest[key]=resource
                mime=item.attrib["media-type"]
                if mime=="application/xhtml+xml":pages.add(resource)
                if mime.startswith("image/"):images.add(resource)
            spine=package.findall("./{*}spine/{*}itemref")
            require(spine and all(manifest[i.attrib["idref"]] in pages for i in spine))
            for name in names:
                check()
                with book.open(name) as stream:
                    if name in pages:
                        page=ElementTree.parse(stream)
                        require(page.find("./{*}body") is not None)
                        for img in page.iterfind(".//{*}img"):
                            if not img.attrib["src"].startswith("data:image/"):
                                require(relative(name,img.attrib["src"]) in images)
                    else:
                        # Stream to EOF to verify CRC without retaining media.
                        while stream.read(256*1024):check()
    except (zipfile.BadZipFile,KeyError,ValueError,ElementTree.ParseError,EOFError,zlib.error,FileNotFoundError):
        raise RuntimeError("EPUB 不完整或章节、图片引用异常，未保存。") from None
    check()


def _make_mobi(src,out,check):
    exe=_calibre()
    if exe:
        _run([exe,src.name,out.name],out.parent,check,"calibre")
    else:
        _run([sys.executable,"-E","-P","-B",str(Path(__file__).resolve()),"--mobi",src.name,out.name],
             out.parent,check,"内置 MOBI6")
    check()
    if not out.is_file() or not _valid_mobi(out):
        raise RuntimeError("MOBI 文件结构异常，未保存。")


def _valid_mobi(path):
    """Check the Palm database directory and the first record before publication."""
    import struct
    with path.open("rb") as f:
        size=os.fstat(f.fileno()).st_size
        header=f.read(78)
        if len(header)!=78 or header[60:68]!=b"BOOKMOBI":
            return False
        count=int.from_bytes(header[76:78],"big")
        if count<2 or 78+8*count>=size:
            return False
        directory=f.read(8*count)
        if len(directory)!=8*count:
            return False
        previous=77+8*count
        for index,(offset,) in enumerate(struct.iter_unpack(">I4x",directory)):
            if not previous<offset<size:
                return False
            if index==0:first=offset
            if index==1:second=offset
            previous=offset
        f.seek(first)
        record=f.read(24)
        if len(record)!=24 or record[16:20]!=b"MOBI":
            return False
        text_size=int.from_bytes(record[4:8],"big")
        text_count=int.from_bytes(record[8:10],"big")
        header_size=int.from_bytes(record[20:24],"big")
        return text_size>0 and 0<text_count<count and 8<=header_size<=second-first-16


def requirements(ext):
    """Absent key = unsupported route. Empty list = locally available."""
    import scan_local
    import office_pdf
    def office(name,ok):
        if ok:return []
        return [name if importlib.util.find_spec("win32com") else "pywin32"]
    if ext in office_pdf.OFFICE:
        return {".pdf":office(office_pdf.OFFICE[ext],office_pdf.available(ext))}
    calibre=[] if _builtin_mobi() or _calibre() else ["calibre"]
    if ext == ".epub":
        return {".mobi":calibre}
    if ext not in (".pdf",".docx",*scan_local.IMAGES):return {}
    pandoc=[] if shutil.which("pandoc") else ["Pandoc"]
    routes=scan_local.requirements(ext)
    native_reading=routes.get(".md")
    if ext in scan_local.IMAGES:
        routes[".pdf"]=[] if office_pdf.available(ext) else ["Pillow"]
    elif ext==".docx":
        routes[".pdf"]=office("Word",_word_available())
        routes[".md"]=[label for mod,label in (("docx","python-docx"),("PIL","Pillow"))
                       if pandoc and not importlib.util.find_spec(mod)]
    elif _word_available():
        routes[".docx"]=[]
        if not pandoc:routes[".md"]=[]
        elif native_reading and "PyMuPDF" in native_reading:
            # Word can supply a DOCX intermediate for text PDFs. Its output
            # still needs the same local reader dependencies as a DOCX input.
            native_reading=[label for mod,label in (("docx","python-docx"),("PIL","Pillow"))
                            if not importlib.util.find_spec(mod)]
            routes[".md"]=native_reading
    reading=routes.get(".docx",[])+pandoc
    if ext==".docx":
        reading=routes[".md"]
    if pandoc and native_reading is not None:
        reading=native_reading
    routes.update({".html":reading,".epub":reading,".mobi":reading+calibre})
    return routes


def supported_targets(source: Path) -> list[str]:
    return [fmt for fmt,missing in requirements(Path(source).suffix.lower()).items() if not missing]


def _job(pid):
    """Closing the last handle stops only processes in this private job."""
    import win32api, win32con, win32job
    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, kind, info)
    process = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid)
    win32job.AssignProcessToJobObject(job, process)
    return job


def _office_cancelled(*, isolated=False):
    # Only the worker launched in our per-conversion staging directory participates.
    stage = os.environ.get("FLOWDECK_OFFICE_STAGE")
    if not stage or not os.path.samefile(stage, "."):
        return False
    if Path(".office-cancel").exists():
        return True
    if isolated:
        Path(".office-ready").touch()
    return False


def _word_worker(source, dest, password=None):
    # This runs only in the child interpreter. Identify an independent instance
    # before applying options, opening input, assigning a job or calling Quit.
    from win32com.client import DispatchEx
    from win32process import EnumProcesses, GetWindowThreadProcessId
    existing = set(EnumProcesses())
    if _office_cancelled():
        return
    app = DispatchEx("Word.Application")
    if app.Documents.Count or app.Visible:
        raise RuntimeError("未获得独立 Word 实例")
    blank = app.Documents.Add(Visible=False)
    try:
        pid = GetWindowThreadProcessId(blank.Windows(1).Hwnd)[1]
    finally:
        blank.Close(0)
    if not pid or pid in existing:
        raise RuntimeError("Word 实例无法隔离")
    job = None
    try:
        job = _job(pid)
        if _office_cancelled(isolated=True):
            return
        app.AutomationSecurity = 3
        app.DisplayAlerts = 0
        opts = app.Options
        original = opts.UpdateLinksAtOpen
        try:
            opts.UpdateLinksAtOpen = False
            options={} if password is None else dict(PasswordDocument=password)
            try:
                doc = app.Documents.Open(str(source), ReadOnly=True, AddToRecentFiles=False,
                                         Visible=False, ConfirmConversions=False, **options)
            except Exception:
                if password is not None:raise SystemExit(31) from None
                raise
            if doc is None:
                raise SystemExit(34)
            try:
                if password is not None:
                    if (not doc.HasPassword or doc.HasVBProject or doc.Signatures.Count
                            or doc.WriteReserved or doc.ProtectionType!=-1):
                        raise SystemExit(32)
                    if _office_cancelled(isolated=True):return
                    doc.Password=""
                    doc.SaveAs2(str(dest),16,False,"",False)
                elif dest.suffix == ".pdf":
                    doc.ExportAsFixedFormat(str(dest), 17)
                else:
                    doc.SaveAs2(str(dest), FileFormat=16, AddToRecentFiles=False)
            finally:
                doc.Close(0)
        finally:
            opts.UpdateLinksAtOpen = original
    finally:
        try:
            app.Quit(0)
        finally:
            if job:
                job.Close()


def _check_docx(path):
    """Refuse active and externally loaded content before invoking converters."""
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 512 * 1024**2:
                raise ValueError("解压后文档超过 512 MB，请拆分后转换")
            for name in archive.namelist():
                key = name.lower()
                if ".." in Path(name).parts or Path(name).anchor or "\\" in name:
                    raise ValueError("文档包内路径异常")
                if key.endswith("vbaproject.bin") or "/activex/" in key:
                    raise ValueError("不支持宏或活动控件")
                if key.endswith(".rels"):
                    for rel in ElementTree.fromstring(archive.read(name)):
                        if rel.get("TargetMode") == "External" and not rel.get("Type","").endswith("/hyperlink"):
                            raise ValueError("检测到外部加载项，请先将链接资源嵌入文档")
    except (zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise ValueError("无法读取 DOCX，请检查加密或损坏情况") from exc


def _check_word_text(path):
    with zipfile.ZipFile(path) as archive:
        body=ElementTree.fromstring(archive.read("word/document.xml"))
    if not any((t.text or "").strip() for t in body.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")):
        raise ValueError("Word 未提取到可编辑文字，请改用含 PDF 识别组件的离线整合版。")


def _wait_office_startup(proc, cwd, grace=45):
    # COM may start Office outside the worker job. Give the worker a bounded
    # chance to identify its new instance and close it before terminating it.
    try:
        (cwd / ".office-cancel").touch()
    except OSError:
        pass
    deadline = time.monotonic() + grace
    while proc.poll() is None and time.monotonic() < deadline:
        if (cwd / ".office-ready").exists():
            break
        time.sleep(.05)


def _run(args, cwd, check, name, *, office=False, secret=None):
    check()
    env = dict(os.environ, FLOWDECK_OFFICE_STAGE=str(Path(cwd).absolute())) if office else None
    proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE if secret is not None else subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    job = None
    try:
        if sys.platform == "win32" and importlib.util.find_spec("win32job"):
            try:
                job = _job(proc.pid)
            except Exception:
                # e.g. an enclosing job disallows nesting. Word must still
                # acquire its own separate job before opening any input.
                pass
        if secret is not None:
            with proc.stdin as pipe:
                pipe.write(secret.encode("utf-8"))
        while proc.poll() is None:
            check()
            time.sleep(.08)
        if proc.returncode:
            if office and proc.returncode==34:
                raise RuntimeError("Word 未能打开文档。请在 Word 中检查文档、加载项和当前用户配置。")
            if secret is not None:
                if proc.returncode==31:raise RuntimeError("Word 无法打开文档，请核对打开密码和文件。")
                if proc.returncode==32:raise RuntimeError("仅支持有打开密码且无宏、签名及额外权限限制的 DOCX。")
            if len(args)>5 and args[5]=="--mobi":
                if proc.returncode==21:raise RuntimeError("MOBI6 无法保留部分媒体，请改选 EPUB 或安装 calibre。")
                if proc.returncode==22:raise RuntimeError("没有可转换的阅读内容。")
                raise RuntimeError("内置 MOBI6 无法读取此 EPUB，请检查文档或改用 calibre。")
            if len(args)>4 and Path(args[4]).name=="scan_local.py" and proc.returncode==33:
                raise RuntimeError("另起表页码超出文档范围，请修改「续表设置」后重试。")
            if len(args)>4 and Path(args[4]).name=="office_pdf.py":
                from office_pdf import FAILURES
                if proc.returncode in FAILURES:raise RuntimeError(FAILURES[proc.returncode])
            raise RuntimeError(f"{name} 转换失败（退出码 {proc.returncode}），请检查安装、文档格式及权限")
    finally:
        cancelled=proc.poll() is None
        if cancelled and office:
            _wait_office_startup(proc, Path(cwd))
            cancelled=proc.poll() is None
        if job:
            job.Close()
        if cancelled:
            # Closing a job starts asynchronous termination. Wait for the child
            # and the OS to release its current directory before removing staging.
            if not job:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if os.name=="nt":
                time.sleep(.15)


def check_generated_pdf(path, check):
    """Check staged local output only, before making it visible to the user."""
    import re
    check()
    message="PDF 输出不完整或无法回读，未保存。请重新导出。"
    with path.open("rb") as f:
        if not re.match(rb"%PDF-\d\.\d[\r\n]",f.read(12)):
            raise RuntimeError(message)
        end=f.seek(0,os.SEEK_END)
        start=max(0,end-4096)
        f.seek(start)
        tail=f.read(4096)
        marker=re.search(rb"(?:^|[\r\n])startxref\s+(\d{1,20})\s+%%EOF\s*\Z",tail)
        if not marker:
            raise RuntimeError(message)
        offset=int(marker[1])
        if not 0<offset<start+marker.start():
            raise RuntimeError(message)
        f.seek(offset)
        header=f.read(4096)
        def stream_index(block):
            return (re.match(rb"\d+\s+\d+\s+obj\s*<<",block)
                    and re.search(rb"/Type\s*/XRef\b",block.split(b"stream",1)[0]))
        table=re.match(rb"xref\s+\d+\s+(\d{1,20})\s+",header)
        if table:
            trailer=tail[:marker.start()].rpartition(b"trailer")[2]
            if not re.search(rb"/Size\s+[1-9]\d*\b",trailer):
                raise RuntimeError(message)
            # Word can finish with an empty incremental table backed by an
            # earlier index and a compressed cross-reference stream.
            if int(table[1])==0:
                prev=re.search(rb"/Prev\s+(\d{1,20})\b",trailer)
                if not prev or not 0<int(prev[1])<offset:
                    raise RuntimeError(message)
                f.seek(int(prev[1]))
                prior=f.read(4096)
                if not (prior.startswith(b"xref") or stream_index(prior)):
                    raise RuntimeError(message)
            hybrid=re.search(rb"/XRefStm\s+(\d{1,20})\b",trailer)
            if hybrid:
                if not 0<int(hybrid[1])<offset:
                    raise RuntimeError(message)
                f.seek(int(hybrid[1]))
                if not stream_index(f.read(4096)):
                    raise RuntimeError(message)
        elif not stream_index(header):
            raise RuntimeError(message)
    # Basic and OCR packages do not ship a PDF reader.
    if importlib.util.find_spec("pymupdf"):
        try:
            import pymupdf
            with pymupdf.open(path) as doc:
                if not doc.is_pdf or doc.needs_pass or doc.is_repaired or doc.page_count<1:
                    raise RuntimeError(message)
                for i in range(doc.page_count):
                    check()
                    page=doc.load_page(i)
                    if page.rect.is_empty or doc.is_repaired:
                        raise RuntimeError(message)
        except (InterruptedError,TimeoutError):
            raise
        except Exception:
            raise RuntimeError(message) from None
    check()


def source_version(path):
    try:
        info=Path(path).stat()
    except (OSError,ValueError,TypeError):
        return None
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)


def check_version(path, expected):
    if source_version(path)!=expected:
        raise ValueError("源文件已变化或无法访问，未输出。请核对原件后重试。")


def _publish(src, dst):
    if os.name == "nt":
        src.rename(dst)  # Windows rename never replaces an existing file.
    else:
        os.link(src, dst)


def convert(source: Path, target: Path, cancel=None, timeout=300, *,layout=None,capture_png=None,new_tables=(),on_ready=None,review_pages=None) -> Path:
    """Return a new path, optionally collecting page numbers after publication."""
    source, target = Path(source).absolute(), Path(target).absolute()
    end = time.monotonic() + timeout

    def check():
        if cancel is not None and cancel.is_set():
            raise InterruptedError("已取消转换")
        if time.monotonic() >= end:
            raise TimeoutError("转换超时，请检查文件大小或 Office 是否需要首次启动确认")

    check()
    if capture_png is not None and source.suffix.lower()!=".png":
        raise ValueError("截图输入必须是 PNG")
    if capture_png is None and not source.is_file():
        raise FileNotFoundError("找不到源文档")
    version=source_version(source) if capture_png is None else None
    if capture_png is None and version is None:
        raise FileNotFoundError("无法读取源文档信息")
    def before_output():
        if version is not None:
            check_version(source,version)
        check()
    def publish():
        # The temp file and destination are on the same volume. Record its
        # identity before the final name becomes visible to other programs.
        pages=[]
        report=work/"ocr-review.json"
        if review_pages is not None and report.is_file():
            import json
            with report.open("rb") as stream:
                pages=json.loads(stream.read(2048))
            if (not isinstance(pages,list) or any(type(page) is not int or not 1<=page<=150 for page in pages)
                    or sorted(set(pages))!=pages):
                raise ValueError("无法核对 OCR 页码，请重新转换。")
        if on_ready is not None:
            on_ready(source_version(out))
        _publish(out,target)
        if review_pages is not None:
            review_pages.extend(pages)
    if not target.parent.is_dir():
        raise FileNotFoundError("目标文件夹不存在")
    ext, fmt = source.suffix.lower(), target.suffix.lower()
    media = target.with_name(target.stem + "_assets")
    if os.path.lexists(target) or (fmt == ".md" and os.path.lexists(media)):
        raise FileExistsError("目标文件或配套图片目录已存在，请换一个名称")
    missing=requirements(ext).get(fmt)
    if missing is None:raise ValueError(f"不支持从 {ext} 转为 {fmt}")
    if missing:raise ValueError("未检测到 "+"、".join(missing))
    # No document paths are interpreted as commands or Pandoc flags.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".flowdeck-") as tmp:
        work = Path(tmp)
        src = work / ("source" + ext)
        out = work / ("result" + fmt)
        import io
        with (source.open("rb") if capture_png is None else io.BytesIO(capture_png)) as inp, src.open("xb") as dst:
            while chunk := inp.read(1024*1024):
                check()
                dst.write(chunk)
        before_output()
        if ext == ".docx":
            _check_docx(src)
        import scan_local
        import office_pdf
        starts=scan_local.table_pages(new_tables)
        if starts!=() and fmt!=".xlsx":
            raise ValueError("续表设置仅用于 Excel 输出。")
        if layout is not None:
            import json,word_layout
            if fmt!=".docx" or fmt not in scan_local.available(ext):
                raise ValueError("排版模板仅支持图片或 PDF 转 Word，PDF 请使用离线整合版。")
            (work/"layout.json").write_text(json.dumps(word_layout.validate(layout)),encoding="utf-8")
        if fmt==".pdf" and ext!=".docx":
            if ext in office_pdf.OFFICE:
                office_pdf.check_office(src)
            tool=office_pdf.OFFICE.get(ext,"图片")
            if tool=="PowerPoint":
                tool+="（如已有窗口，可能无法独立启动）"
            _run([sys.executable,"-E","-P","-B",str(Path(office_pdf.__file__).resolve()),str(src),str(out)],
                 work,check,tool,office=ext in office_pdf.OFFICE)
            check_generated_pdf(out,check)
            before_output()
            publish()
            return target
        scanned = False
        # Reading formats need an editable intermediate. Route scans through OCR
        # before Pandoc even when Word is installed, or a PDF can become image-only.
        reading=fmt in (".html",".epub",".mobi")
        word_only=ext==".pdf" and not importlib.util.find_spec("pymupdf")
        # Preserve both rowspan and colspan. A DOCX round trip through Pandoc
        # can silently reduce a rectangular merged region to a single column.
        if reading and ext in scan_local.SCANS and not word_only:
            dest=work/"stage.epub" if fmt==".mobi" else out
            _run([sys.executable,"-E","-P","-B",str(Path(scan_local.__file__).resolve()),
                  str(src),str(dest),"scan"],work,check,"本机图文排版（请检查原文件与 OCR 语言包）")
            if dest.suffix==".epub":_check_generated_epub(dest,check)
            if fmt==".mobi":
                _make_mobi(dest,out,check)
            check()
            if not out.is_file() or not out.stat().st_size:
                raise RuntimeError("未生成有效的阅读文件")
            before_output()
            publish()
            return target
        intermediate=".docx" if reading else fmt
        if intermediate in scan_local.available(ext):
            extracted=work/"draft.docx" if reading else out
            prefer = ext == ".pdf" and _word_available() and (intermediate==".docx" or (fmt==".md" and shutil.which("pandoc")))
            mode=["layout" if layout is not None else "word" if prefer else "scan"]
            if starts!=():
                import json
                mode=["tables",json.dumps(starts)]
            _run([sys.executable, "-E", "-P", "-B", str(Path(scan_local.__file__).resolve()),
                  str(src), str(extracted), *mode],work,check,
                 "本地提取（请检查 PDF 权限、页数及 Tesseract 中英文语言包）")
            scanned = not (work/"word.flag").exists()
            if not scanned:
                (work/"images").rmdir()
            elif reading:
                src=extracted
                _check_docx(src)
        if not scanned and (ext == ".pdf" or fmt == ".pdf"):
            dest = out if fmt in (".docx", ".pdf") else work / "stage.docx"
            _run([sys.executable, "-E", "-P", "-B", str(Path(__file__).resolve()), "--word",
                  str(src), str(dest)], work, check, "Word", office=True)
            src = dest
            if ext == ".pdf":
                _check_docx(src)
                if word_only:_check_word_text(src)
        if (not scanned or reading) and fmt not in (".docx", ".pdf") and ext != ".epub":
            dest = work / "stage.epub" if fmt == ".mobi" else out
            pandoc=shutil.which("pandoc")
            if not pandoc:
                _run([sys.executable,"-E","-P","-B",str(Path(__file__).with_name("word_reader.py").resolve()),
                      str(src),str(dest)],work,check,"Word 图文提取")
            else:
                args = [pandoc, src.name, "-o", dest.name, "--metadata", "title=" + source.stem]
            if pandoc and fmt == ".md":
                with (work/"tables.lua").open("x",encoding="utf8") as script:
                    script.write(_GFM_TABLES)
                args.extend(["-t", "gfm", "--extract-media=images", "--wrap=none","--lua-filter=tables.lua"])
            elif pandoc and fmt == ".html":
                args.extend(["--standalone", "--embed-resources"])
            if pandoc:
                _run(args, work, check, "Pandoc")
            if dest.suffix==".epub":_check_generated_epub(dest,check)
            src = dest
        if fmt == ".mobi":
            _make_mobi(src,out,check)
        check()
        if not out.is_file() or not out.stat().st_size:
            raise RuntimeError("未生成有效的输出文件")
        if fmt==".pdf":
            check_generated_pdf(out,check)
        assets = work / "images"
        if fmt == ".md" and assets.is_dir():
            text = out.read_text(encoding="utf-8")
            prefix = quote(media.name, safe="") + "/"
            if scanned:
                # scan_local indents the recognized text and emits only its
                # own page references at column zero. Never rewrite examples.
                text = text.replace("\n![原页](images/", "\n![原页](" + prefix)
            else:
                text = text.replace("](images/", "](" + prefix).replace('src="images/', 'src="' + prefix)
            out.write_text(text, encoding="utf-8")
            before_output()
            assets.rename(media)
            try:
                publish()
            except Exception:
                media.rename(assets)
                raise
        else:
            before_output()
            publish()
        return target


def word_copy(source,target,password,cancel,timeout=90):
    source,target=Path(source).absolute(),Path(target).absolute()
    if source.suffix.lower()!=".docx" or target.suffix.lower()!=".docx":
        raise ValueError("请选择 DOCX 文档和新的 DOCX 文件名。")
    if not password or "\0" in password or len(password)>255:
        raise ValueError("请填写有效的打开密码。")
    if os.path.lexists(target):raise FileExistsError(target)
    if not _word_available():raise RuntimeError("需要本机安装桌面版 Microsoft Word 和 pywin32。")
    deadline=time.monotonic()+timeout
    def check():
        if cancel.is_set():raise InterruptedError("已取消，未输出副本。")
        if time.monotonic()>deadline:raise TimeoutError("Word 处理超时，未输出副本。")
    check()
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        work=Path(tmp)
        src=work/"input.docx"
        out=work/"copy.docx"
        with source.open("rb") as f,src.open("xb") as stage:
            header=f.read(8)
            if header!=bytes.fromhex("D0CF11E0A1B11AE1"):
                raise ValueError("请选择设置了打开密码的 DOCX。")
            stage.write(header)
            while chunk:=f.read(1024*1024):
                check()
                stage.write(chunk)
        _run([sys.executable,"-E","-P","-B",str(Path(__file__).resolve()),"--word-copy",
              str(src),str(out)],work,check,"Word",office=True,secret=password)
        check()
        _check_docx(out)
        with zipfile.ZipFile(out) as archive:
            if archive.testzip() or "word/document.xml" not in archive.namelist():
                raise ValueError("Word 副本复核失败。")
            ElementTree.fromstring(archive.read("word/document.xml"))
        check()
        _publish(out,target)
    return target


if __name__ == "__main__" and len(sys.argv) == 4:
    if sys.argv[1]=="--word-copy":
        import pythoncom
        storage=pythoncom.StgOpenStorage(sys.argv[2],None,0x10)
        streams={item[0] for item in storage.EnumElements() if item[1]==2}
        del storage
        if streams!={"EncryptionInfo","EncryptedPackage"}:raise SystemExit(32)
        _word_worker(Path(sys.argv[2]),Path(sys.argv[3]),sys.stdin.buffer.read().decode("utf-8"))
    if sys.argv[1]=="--word":
        _word_worker(Path(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1]=="--mobi":
        _mobi_worker(Path(sys.argv[2]), Path(sys.argv[3]))
