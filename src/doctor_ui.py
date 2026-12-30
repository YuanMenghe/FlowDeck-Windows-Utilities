"""FlowDeck offline dependency inventory and migration guide. No runtime probes."""
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import sys

READY, PARTIAL, MISSING, AUTH, MANUAL = "已检出", "部分可用", "缺失", "待授权", "待确认"
GUIDE = (
    "旧电脑在迁移设置中导出 JSON，核对动作名称和置顶规则。另行保留原电脑作回退。",
    "在新电脑完整解压便携包，保留 runtime、src 等子目录。不要搬运凭据目录。",
    "便携版自带 Python。使用 Connect 版时请安装带 Tcl/Tk 的 Python 3.13 x64，加入 PATH 后重启 FlowDeck。",
    "新电脑预览导入差异后合并或替换，必要时恢复自动备份。检查置顶规则、飞书通知及副屏状态。",
    "重新授权思源。文档翻译需单独安装 Antigravity CLI 并确认登录账号。先用合成样本验证。",
)
MODULES = {
    "Mistune": ("mistune",),
    "cryptography":("cryptography",),
    "Tk": ("tkinter", "_tkinter"),
    "pywin32": ("win32api", "win32gui", "win32job", "win32con", "win32process", "pythoncom", "win32com"),
    "Pillow": ("PIL",), "PyMuPDF": ("pymupdf",), "lxml": ("lxml",),
    "CTranslate2": ("ctranslate2",), "SentencePiece": ("sentencepiece",),
    "python-docx": ("docx",), "python-pptx": ("pptx",), "openpyxl": ("openpyxl",),
}
HELPERS = ("notes_ui", "siyuan", "portable_ui", "private_history", "visual_transfer", "layout_ui", "tree_ui", "selection",
           "rename_ui", "desktop_ui", "convert_local", "convert_ui", "pdf_local", "scan_local",
           "note_import", "webclip_ui", "note_export", "sharehtml", "harness", "doc_translate",
           "translate_ui", "office_parts", "local_translate", "text_translate", "doctor_ui",
           "note_search", "vdd", "office_pdf", "translation_draft","scan_table","codex_translate","video_record",
           "app_audio","document_handoff","capture_translate","overlay")


def _local(path):
    return path.is_absolute() and not str(path).startswith(("\\\\", "//"))


def _exists(path):
    try:
        return _local(path) and path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ValueError, ImportError, OSError):
        return False


def _office(name):
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, name + r".Application\CLSID"):
            return True
    except OSError:
        return False


def _first(paths):
    return next((path for path in paths if _exists(path)), None)


CPP_FILES = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
PDF_FILES = CPP_FILES + ("pymupdf/__init__.py", "pymupdf/_extra.pyd",
                         "pymupdf/_mupdf.pyd", "pymupdf/mupdfcpp64.dll")
TRANSLATE_FILES = CPP_FILES + ("ctranslate2/__init__.py", "ctranslate2/ctranslate2.dll",
                               "ctranslate2/_ext.cp313-win_amd64.pyd", "ctranslate2/libiomp5md.dll")


INVENTORY="native-files.json"
MODEL_FILES=("model/model.bin","model/config.json","model/shared_vocabulary.json","sentencepiece.model")
OCR_GROUPS={
    "eng":("tessdata/eng.traineddata",),
    "chi_sim":("tessdata/chi_sim.traineddata",),
    "Tesseract":tuple("""tesseract.exe tessdata/configs/tsv
        libarchive-13.dll libb2-1.dll libbrotlicommon.dll libbrotlidec.dll libbz2-1.dll
        libcrypto-3-x64.dll libcurl-4.dll libdeflate.dll libexpat-1.dll libgcc_s_seh-1.dll
        libgif-7.dll libiconv-2.dll libidn2-0.dll libintl-8.dll libjbig-0.dll libjpeg-8.dll
        libleptonica-6.dll libLerc.dll liblz4.dll liblzma-5.dll libopenjp2-7.dll
        libpng16-16.dll libpsl-5.dll libsharpyuv-0.dll libssh2-1.dll libstdc++-6.dll
        libtesseract-5.dll libtiff-6.dll libunistring-5.dll libwebp-7.dll libwebpmux-3.dll
        libwinpthread-1.dll libzstd.dll zlib1.dll""".split()),
}
MODEL_GROUPS={
    "英译中":MODEL_FILES,
    "中译英":tuple("zh-en/"+name for name in MODEL_FILES),
    "SentencePiece":("sentencepiece/__init__.py","sentencepiece/_sentencepiece.cp313-win_amd64.pyd",
                     "sentencepiece.libs/msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll",
                     "sentencepiece.libs/vcomp140-f96f3a14d88d8846f31f3ab38a490304.dll"),
}


def _fingerprint(root, name):
    # Only the fixed file list below is eligible, never a path from JSON.
    path=root/name
    try:
        for part in (path,*path.parents):
            if part.is_symlink() or part.is_junction():
                return None
            if part==root:break
        if not _exists(path) or path.stat().st_size>128*1024*1024:
            return None
        with path.open("rb") as stream:
            return hashlib.file_digest(stream,"sha256").hexdigest()
    except OSError:
        return None


def _inventory(root, names):
    path=root/INVENTORY
    try:
        if root.is_junction() or root.is_symlink() or path.is_symlink() or not _exists(path):
            return None
        with path.open("rb") as stream:
            data=stream.read(8193)
        if len(data)>8192:return None
        entries=json.loads(data.decode("utf8"))
        if type(entries) is not dict or entries.keys()!=set(names):return None
        if all(isinstance(v,str) and len(v)==64 and all(c in "0123456789abcdef" for c in v)
               for v in entries.values()):
            return entries
    except (ValueError,OSError,RecursionError):
        pass
    return None


def _runtime_files(checks, bundled, current):
    # The PDF menu prefers the bundled module, while conversion may run
    # under a different interpreter. Do not load native code during setup.
    root=bundled.parent
    offline=_exists(root/"translation-runtime.txt")
    if _exists(root.parent/"edition.txt") and not _exists(root/"pdf-runtime.txt") and not offline:
        return
    if not (offline or _exists(root/"pdf-runtime.txt") or _exists(root/INVENTORY)):
        return
    checks["便携 PDF 工具"]=True
    checks["便携 PDF 转换"]=current
    checks["便携翻译"]=offline
    names=dict.fromkeys(PDF_FILES+(TRANSLATE_FILES if offline else ()))
    if _exists(root/"system-vc.txt") and not offline:
        for name in CPP_FILES:
            names.pop(name)
            checks["runtime/"+name]=_exists(Path(os.environ["SystemRoot"])/"System32"/name)
    expected=_inventory(root,names)
    checks["runtime/"+INVENTORY]=expected is not None
    for name in names:
        checks["runtime/"+name]=(_fingerprint(root,name)==expected[name]
                                  if expected else _exists(root/name))


def _check_assets(checks,folder,groups):
    names=[name for files in groups.values() for name in files]
    expected=_inventory(folder,names)
    checks[folder.name+"/"+INVENTORY]=expected is not None
    if expected:
        for name in names:
            checks[folder.name+"/"+name]=_fingerprint(folder,name)==expected[name]


def _requirements(checks, deps, *, pdf_menu=False):
    missing=[dep for dep in deps if not checks.get(dep)]
    files=[]
    if "PyMuPDF" in deps and checks.get("便携 PDF 工具" if pdf_menu else "便携 PDF 转换"):
        files.extend(PDF_FILES)
    if "CTranslate2" in deps and checks.get("便携翻译"):
        files.extend(TRANSLATE_FILES)
    if files:files.append(INVENTORY)
    damaged=["runtime/"+name for name in dict.fromkeys(files)
             if checks.get("runtime/"+name) is False]
    for folder,groups in (("ocr",OCR_GROUPS),("translation",MODEL_GROUPS)):
        paths=[folder+"/"+name for label,names in groups.items() if label in deps for name in names]
        if paths:
            paths.append(folder+"/"+INVENTORY)
            damaged.extend(path for path in paths if checks.get(path) is False)
    return missing+damaged, bool(damaged)


REPAIR="组件缺失或与清单不符。请从原版压缩包完整解压到新目录，保留所有子目录。"
OPTIONAL="未随包提供"
COMPACT_GUIDE="截图校对可在本机识字并手动修订。可选「核对账号」，确认后仅将列表原文交给 Antigravity。精简版无需安装离线模型。"
CAPTURE_CLOUD="截图翻译 · 硅基流动"
HANDOFF="AI 文档翻译 · Antigravity"
HANDOFF_GUIDE=r"请将 Antigravity CLI 安装到 %LOCALAPPDATA%\agy\bin，核对登录账号和额度。仅安装桌面版可能没有 agy.exe。"


def compact_without_translation(root):
    return (all(_exists(root/name) for name in ("runtime/pdf-runtime.txt","换机说明.txt"))
            and not (root/"translation").exists()
            and not (root/"runtime/translation-runtime.txt").exists())


def recording_components(root, bundled):
    # Video always prefers the bundled interpreter, even if Doctor runs under system Python.
    candidates = [root/"tools"/"ffmpeg.exe"]
    candidates.extend(Path(folder.strip('"'))/"ffmpeg.exe" for folder in os.get_exec_path() if folder)
    ffmpeg = _first(candidates)
    if bundled:
        audio = all(_exists(root/"runtime"/name) for name in (
            "pyaudiowpatch/__init__.py", "_portaudiowpatch.cp313-win_amd64.pyd"))
    else:
        audio = _module("pyaudiowpatch") and _module("_portaudiowpatch")
    return ffmpeg, audio


def missing_application_audio(root):
    files = ("src/app_audio.py", "tools/flowdeck-audio.exe")
    return [Path(name).name for name in files if not _exists(root / name)]


def probe(root):
    """Check local files only, without importing native modules or launching programs."""
    paths = [Path(v.strip('"')) for v in os.get_exec_path() if v]
    paths = [p for p in paths if _local(p)]
    pf = [Path(os.environ[k]) for k in ("ProgramFiles","ProgramFiles(x86)") if os.environ.get(k)]
    system = Path(os.environ.get("SystemRoot", ""))
    def cli(name):
        return _first(p/name for p in paths if name != "python.exe" or "WindowsApps" not in str(p))
    try:
        from scan_local import portable_ocr
        packaged = portable_ocr(root) if _local(root) else None
    except ImportError:
        packaged = None
    ocr = packaged/"tesseract.exe" if packaged else cli("tesseract.exe")
    td = None if packaged else os.environ.get("TESSDATA_PREFIX")
    data = Path(td) if td else (ocr.parent/"tessdata" if ocr else None)
    bundled=root/"runtime"/"python.exe"
    bundled_ok=_exists(bundled) and _exists(bundled.parent/"python313._pth")
    python = bundled if bundled==Path(sys.executable) and _exists(bundled) else cli("python.exe")
    checks = {label: all(_module(mod) for mod in mods) for label,mods in MODULES.items()}
    checks["当前环境 PDF"]=checks["PyMuPDF"]
    checks["使用便携助手"]=bundled_ok
    checks["精简版未含翻译"]=bundled_ok and compact_without_translation(root)
    ffmpeg, audio = recording_components(root, bundled_ok)
    checks["FFmpeg"] = bool(ffmpeg)
    checks["PyAudioWPatch"] = audio
    checks["录音组件缺失"] = missing_application_audio(root)
    if bundled_ok:
        _runtime_files(checks,bundled,bundled==Path(sys.executable))
        if _exists(bundled.parent/"office-runtime.txt") or _exists(root/"ocr"/INVENTORY):
            _check_assets(checks,root/"ocr",OCR_GROUPS)
        if _exists(bundled.parent/"translation-runtime.txt") or _exists(root/"translation"/INVENTORY):
            _check_assets(checks,root/"translation",MODEL_GROUPS)
        for label,name in (("Tk","DLLs/_tkinter.pyd"),("Pillow","PIL/Image.py"),("Mistune","mistune/__init__.py")):
            checks["便携 "+label]=_exists(bundled.parent/name)
    if bundled_ok and _exists(bundled.parent/"pymupdf/__init__.py"):
        checks["PyMuPDF"]=True
    checks["便携迁移组件"]=bundled_ok and all(_exists(bundled.parent/path) for path in (
        "cryptography/hazmat/bindings/_rust.pyd","DLLs/_tkinter.pyd","PIL/Image.py"))
    checks.update({k:_office(k) for k in ("Word", "Excel", "PowerPoint")})
    checks.update({
        "Windows x64": sys.platform == "win32" and sys.maxsize > 2**32,
        "Python 解释器": bool(python),
        "Python 同环境": bool(python and python == Path(sys.executable)),
        "Python 3.13": sys.version_info[:2] == (3,13),
        "FlowDeck.exe": _exists(root/"FlowDeck.exe"),
        "Pandoc": bool(cli("pandoc.exe")),
        "calibre": bool(cli("ebook-convert.exe") or _first(p/"Calibre2/ebook-convert.exe" for p in pf)),
        "Everything": bool(_first(p/"Everything/Everything.exe" for p in
            [*pf, Path(os.environ.get("ProgramW6432",""))])),
        "PowerShell": _exists(system/"System32/WindowsPowerShell/v1.0/powershell.exe"),
        "AutoHotkey": any(_exists(Path(os.environ.get("ProgramFiles",""))/"AutoHotkey"/name)
                             for name in ("AutoHotkey.exe","v2/AutoHotkey64.exe")),
        "Claude Code": bool(cli("claude.exe") or _exists(Path(os.environ.get("APPDATA","")) /
                                     "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")),
        "Tesseract": bool(ocr),
        "eng": bool(data and _exists(data/"eng.traineddata")),
        "chi_sim": bool(data and _exists(data/"chi_sim.traineddata")),
    })
    checks["FeishuBanner.exe"]=_exists(root/"FeishuBanner.exe")
    for name in HELPERS:
        checks[name+".py"] = _exists(root/"src"/(name+".py"))
    # Use the same executable discovery as translation. No CLI execution or credentials.
    checks["agy.exe"]=False
    try:
        import document_handoff
        checks["agy.exe"]=bool(document_handoff._exe(exists=_exists))
    except (ImportError,OSError):
        pass
    for name in ("codex","opencode","dsh"):
        checks[name] = False
        try:
            import harness
            if name=="codex":
                import codex_translate
                resolver=codex_translate._exe
            else:
                resolver=harness._oc_exe if name=="opencode" else harness._dsh_command
            try:
                checks[name]=bool(resolver(exists=_exists))
            except harness.Failure:
                pass
        except (ImportError,OSError):
            pass
    model = root/"translation"
    if checks["Python 3.13"] and checks["Windows x64"]:
        checks["SentencePiece"] |= all(_exists(model/"sentencepiece"/part) for part in
                                         ("__init__.py","_sentencepiece.cp313-win_amd64.pyd"))
    for label, folder in (("英译中",model),("中译英",model/"zh-en")):
        checks[label] = all(_exists(folder/part) for part in MODEL_FILES)
    profile=os.environ.get("LOCALAPPDATA")
    checks["思源本机配置"]=bool(profile and _exists(Path(profile)/"FlowDeck"/"siyuan.dpapi"))
    checks["硅基流动本机配置"]=bool(profile and _exists(Path(profile)/"FlowDeck"/"siliconflow.dpapi"))
    return checks


def _siyuan_setup(checks):
    if checks.get("思源本机配置"):
        return "待验证","发现本机配置，尚未核实连接。点「思源连接设置」核对笔记本并验证读写。"
    return AUTH,"未检出本机配置。点「思源连接设置」授权并选择笔记本，再验证读写。"


def _capture_cloud(checks):
    env=checks
    if checks.get("使用便携助手"):
        env=dict(checks,Tk=checks.get("便携 Tk"),Pillow=checks.get("便携 Pillow"))
    missing,damaged=_requirements(env,["FlowDeck.exe","Tk","Pillow","Tesseract","eng","chi_sim",
                                         "notes_ui.py","capture_translate.py","scan_local.py","overlay.py","siyuan.py"])
    if missing:
        status="需补齐"
        guide=REPAIR if damaged else "从同版便携包恢复截图翻译和中英 OCR 组件。"
    elif checks.get("硅基流动本机配置"):
        status="待验证"
        guide="发现本机密钥配置。按 F1 框选后点「翻译」，用合成文字验证连接。自检没有读取密钥或连接服务。"
    else:
        status=AUTH
        guide="按 F1 框选后点「翻译」→「设置密钥」。密钥保存在当前 Windows 账户下，换电脑后重新配置。"
    return dict(name=CAPTURE_CLOUD,status=status,missing=missing,guide=guide)


def recording_rows(checks):
    checks = checks.copy()
    if checks.get("使用便携助手"):
        for key in ("Tk","Pillow"):
            checks[key] = checks.get("便携 "+key,False)
    deps = ["Tk","Pillow","video_record.py","FFmpeg"]
    video = "使用选区工具栏中的 MP4。编码器需支持 libx264。"
    if not checks.get("FFmpeg"):
        video = "将支持 libx264 的 ffmpeg.exe 放入程序的 tools 目录，或完整解压个人整合包。GIF 可单独使用。"
    elif not all(checks.get(dep) for dep in deps):
        video = "请恢复同版 src 和 runtime，使用系统 Python 时需安装 Tk 和 Pillow。"
    sound = "仅检查组件。设备与麦克风权限在开始录制时确认。"
    if not checks.get("PyAudioWPatch"):
        sound = ("请恢复个人整合包的 runtime 录音组件。" if checks.get("使用便携助手")
                 else "请在当前 Python 安装 PyAudioWPatch。")
        if all(checks.get(dep) for dep in deps):
            sound += "可先取消声音选项，录制无声视频。"
    for name, required, guide in (
        ("MP4 录屏", deps, video),
        ("录屏加系统声音或麦克风", deps+["PyAudioWPatch"],
         (video if not all(checks.get(dep) for dep in deps) else "") + sound)):
        missing = [key for key in required if not checks.get(key)]
        yield dict(name=name, missing=missing, guide=guide, status="需补齐" if missing else READY)
    application_missing = checks.get("录音组件缺失", ["app_audio.py", "flowdeck-audio.exe"])
    application_guide = "请恢复同版 src 和 tools 中的录音组件。" if application_missing else ""
    software_missing = [key for key in deps if not checks.get(key)] + application_missing
    yield dict(name="录屏加指定软件声音", missing=software_missing,
               guide=(video if not all(checks.get(dep) for dep in deps) else "") + application_guide
                     or "从录屏的下拉列表选择正在发声的软件。",
               status="需补齐" if software_missing else READY)
    quick_missing = list(application_missing)
    if not checks.get("video_record.py"):
        quick_missing.append("video_record.py")
    if not checks.get("PyAudioWPatch"):
        quick_missing.append("PyAudioWPatch")
    if not (checks.get("使用便携助手") or checks.get("Python 解释器")):
        quick_missing.append("Python 解释器")
    yield dict(name="动作盘录音", missing=quick_missing, status="需补齐" if quick_missing else READY,
               guide=(application_guide + ("请恢复同版 src 中的 video_record.py。" if "video_record.py" in quick_missing else "")
                      + (sound if not checks.get("PyAudioWPatch") else "")
                      + ("请安装 Python 3.13 x64 并加入 PATH。" if "Python 解释器" in quick_missing else ""))
                     or "动作盘选择「录音」，点录音托盘图标保存。")


def tasks(checks):
    rows=[]
    def task(name,deps,guide,success=READY,env=None,*,pdf_menu=False):
        missing,damaged=_requirements(env or checks,deps,pdf_menu=pdf_menu)
        if damaged:guide=REPAIR
        rows.append(dict(name=name,status="需补齐" if missing else success,
                         missing=missing,guide=guide))
    core=["Windows x64","FlowDeck.exe"]
    local=checks.copy()
    if checks.get("使用便携助手"):
        for key in ("Tk","Pillow","Mistune"):
            local[key]=checks.get("便携 "+key,False)
    conversion=dict(checks,PyMuPDF=checks.get("当前环境 PDF",checks.get("PyMuPDF")))
    ocr=["Pillow","Tesseract","eng","chi_sim","scan_local.py"]
    model=["CTranslate2","SentencePiece","FlowDeck.exe","scan_local.py"]
    task("动作盘、历史、截图与贴图",core,"完整解压任一版本，启动 FlowDeck.exe。全局快捷键请在托盘菜单单独核对。")
    rows.extend(recording_rows(checks))
    rows.append(_capture_cloud(checks))
    task(HANDOFF,["Tk","document_handoff.py","agy.exe"],HANDOFF_GUIDE,MANUAL,local)
    task("批量重命名与文件夹预览",["Tk","rename_ui.py","tree_ui.py"],"轻量版已包含。恢复同版 runtime 和 src 目录。",env=local)
    state,guide=_siyuan_setup(checks)
    task("思源收藏与离线网页",["Tk","notes_ui.py","siyuan.py","sharehtml.py","Pillow",
         "Mistune" if local.get("Mistune") or not local.get("Pandoc") else "Pandoc"],"轻量版已包含所需组件。"+guide,state,local)
    task("图片表格转 Excel",[*ocr,"scan_table.py","openpyxl"],"使用 OCR 版、文档版或完整版。图片无需 PDF 组件。")
    task("扫描 PDF 表格转 Excel",[*ocr,"PyMuPDF","scan_table.py","openpyxl"],"使用文档版或完整版。扫描数字仍需对照原页。系统 Python 优先时需在该环境补齐组件。",env=conversion)
    task("扫描 PDF 转 Word",[*ocr,"PyMuPDF","python-docx"],"使用文档版或完整版。本机 OCR 生成 DOCX，无需安装 Word。系统 Python 优先时需在该环境补齐组件。",env=conversion)
    task("合并与拆分 PDF",["PyMuPDF","pdf_local.py"],"使用文档版或完整版。",pdf_menu=True)
    for name in ("Word","Excel","PowerPoint"):
        task(name+" 转 PDF",[name,"pywin32","convert_local.py"]+([] if name=="Word" else ["office_pdf.py"]),
             f"需要本机安装并激活桌面 {name}。这里只检查注册信息，未启动应用。")
    if checks.get("精简版未含翻译"):
        review=["FlowDeck.exe","Tk","Pillow","Tesseract","eng","scan_local.py","translate_ui.py",
                "local_translate.py","harness.py","document_handoff.py"]
        task("截图校对 · 英文原图",review,COMPACT_GUIDE,env=local)
        task("截图校对 · 中文原图",[*review,"chi_sim"],COMPACT_GUIDE,env=local)
        task("截图翻译 · Antigravity",[*review,"agy.exe"],
             "先检查对应原图的校对功能。"+HANDOFF_GUIDE+"确认后只交接文字列表。",MANUAL,local)
        return rows
    for label,langs in (("英译中",["eng"]),("中译英",["eng","chi_sim"])):
        task("离线截图"+label,[*model,label,"Pillow","Tesseract",*langs],
             "完整版提供本地模型。请完整保留 translation、ocr 和 runtime 目录。")
    return rows


def describe(checks):
    rows = []
    def add(name, deps, guide, success=READY, *, pdf_menu=False):
        if checks.get("精简版未含翻译") and name in ("翻译运行库","本地模型","截图双语翻译"):
            rows.append(dict(name=name,status=OPTIONAL,missing=[],guide=COMPACT_GUIDE))
            return
        missing,damaged=_requirements(checks,deps,pdf_menu=pdf_menu)
        status = success if not missing else MISSING if len(missing)==len(deps) else PARTIAL
        if damaged:status,guide=MISSING,REPAIR
        rows.append(dict(name=name, status=status, missing=missing, guide=guide))

    add("核心程序", ["Windows x64","FlowDeck.exe"], "Windows x64 运行完整便携包。动作盘、历史、截图标注、贴图和 GIF 不需要 Python。")
    rows.extend(recording_rows(checks))
    add(HANDOFF,["document_handoff.py","agy.exe"],HANDOFF_GUIDE,MANUAL)
    add("助手目录", [s+".py" for s in HELPERS], "从同版压缩包恢复 src，不要混用旧版脚本。")
    private=["便携迁移组件"] if checks.get("便携迁移组件") else ["Tk","cryptography"]
    add("私人剪贴历史迁移",[*private,"private_history.py","FlowDeck.exe"],
        "可选安装 python -m pip install cryptography。恢复前退出托盘，目标历史必须为空。")
    add("截图与贴图迁移",[*private,"visual_transfer.py","private_history.py","FlowDeck.exe"],
        "安装 cryptography，文件截图另需 Pillow。请在正在运行的托盘中恢复贴图。")
    add("Python 与 Tk", ["Python 解释器","Python 同环境","Python 3.13","Tk"],
        "建议 Python 3.13 x64，勾选 Tcl/Tk 和 PATH。检测以当前解释器为准，若不一致请在程序目录使用 PATH 首个 python.exe 复查。")
    add("布局、迁移与重命名", ["Tk","layout_ui.py","portable_ui.py","tree_ui.py","rename_ui.py"],
        "保留助手目录与 Tcl/Tk。配置迁移不包含个人历史及脚本绑定。")
    add("资源管理器选区", ["pywin32"], "python -m pip install pywin32。缺失时手动选择文件。")
    add("Everything", ["Everything"], "安装在 Program Files 下的 Everything 目录，完成索引后测试搜索。")
    add("飞书及副屏", ["desktop_ui.py","vdd.py","FeishuBanner.exe"], "在各自动作中查看状态。飞书需完整解压助手，虚拟副屏需要原版驱动。", MANUAL)
    add("脚本运行器（可选）", ["PowerShell","AutoHotkey"], "按脚本后缀安装。PS1 使用系统 Windows PowerShell，AHK 使用 Program Files 下的 AutoHotkey。")
    add("Word 注册", ["Word"], "修复或安装桌面 Word。注册仅代表 COM 入口存在，需另用副本验证许可和转换。")
    add("Excel 注册", ["Excel"], "仅核对 COM 注册。生成基础 XLSX 用 openpyxl，无需启动 Excel。")
    add("PowerPoint 注册", ["PowerPoint"], "仅核对 COM 注册。生成基础 PPTX 用 python-pptx，无需启动 PowerPoint。")
    add("Word 与 PDF 互转", ["Word","pywin32"], "需要桌面 Word 和 pywin32。复杂 PDF 建议逐页检查。")
    add("PDF 工具", ["PyMuPDF"], "Documents 和 Offline 版自带 PDF 组件。使用系统 Python 时可运行 python -m pip install PyMuPDF。",pdf_menu=True)
    add("Word 转 HTML、EPUB、带图 Markdown", ["Pandoc"] if checks.get("Pandoc") else ["python-docx","Pillow"], "优先用 Pandoc，也可以用便携包的内置阅读排版。")
    from convert_local import _builtin_mobi
    add("EPUB 转 MOBI", [] if _builtin_mobi() else ["calibre"], "恢复内置 MOBI6 组件或安装 calibre。")
    add("中英文 OCR", ["Tesseract","eng","chi_sim"], "安装 Tesseract 并加入 PATH。将 eng.traineddata 和 chi_sim.traineddata 放入其 tessdata 目录，检查 TESSDATA_PREFIX。")
    add("云端识字（可选）", ["PowerShell"], "按需配置 OCR_SPACE_API_KEY 后重新启动。本检查不读取密钥，不测试额度。", AUTH)
    rows.append(_capture_cloud(checks))
    add("扫描件输入", ["Pillow","PyMuPDF","Tesseract","eng","chi_sim"], "python -m pip install Pillow PyMuPDF。纯图片不需要 PyMuPDF，带文本层的 PDF 可不使用 OCR。")
    add("扫描件输出", ["python-docx","python-pptx","openpyxl"], "python -m pip install python-docx python-pptx openpyxl。可按目标格式选装，不影响 Markdown 输出。")
    add("翻译运行库", ["CTranslate2","SentencePiece"], "python -m pip install ctranslate2 sentencepiece。完整包内置的 SentencePiece 限 Python 3.13 x64。")
    add("本地模型", ["英译中","中译英"], "复制完整版 translation 和其下的 zh-en 目录。自检不启动翻译。")
    add("截图双语翻译", ["Pillow","Tesseract","eng","chi_sim","CTranslate2","SentencePiece","英译中","中译英"],
        "补齐 OCR、翻译运行库和对应方向模型。英译中只需要 eng 语言包。")
    add("文档结构解析", ["lxml"], "python -m pip install lxml。文档翻译入口单独使用 Antigravity CLI。")
    add("Claude Code 翻译", ["Claude Code"], "安装支持安全模式的 Claude Code，在客户端登录或按需配置 API。请先核对账户及费用。未检查登录状态。", AUTH)
    add("Codex CLI 翻译", ["codex","codex_translate.py","harness.py"], "旧版实验组件，需要单独 API 授权。文档翻译不调用 Codex。", AUTH)
    add("OpenCode Go 翻译", ["opencode","harness.py"], "检查 PATH 下的 OpenCode v2 原生程序。还需兼容版本和独立授权，未测试额度。", AUTH)
    add("DSH 翻译", ["dsh","harness.py"], "检查 DeepSeek Harness 桌面版及其 CLI 目录。需单独的 API Key，未检查登录或费用。", AUTH)
    state,guide=_siyuan_setup(checks)
    add("思源读写", ["siyuan.py","notes_ui.py"], guide+"自检不会读取凭据或连接 NAS。",state)
    add("思源图文与分享", ["siyuan.py","notes_ui.py","sharehtml.py","Pillow","Mistune" if checks.get("Mistune") or not checks.get("Pandoc") else "Pandoc"], "需要 Pillow 和 Pandoc 或 Mistune 3。"+guide+"导出后断网验证图片。",state)
    return rows


def report():
    checks=probe(Path(__file__).resolve().parents[1])
    return {"checks": describe(checks), "tasks": tasks(checks), "migration": GUIDE}


def present(ui):
    from tkinter import ttk
    ui.root.title("FlowDeck   ·   换机自检")
    ui.frame.winfo_children()[0].configure(text="FLOWDECK    /    本机环境")
    ui.page("换机自检")
    ui.label("常规自检不启动 Office 或 AI。手动检查 Antigravity 时只查询版本和帮助，不提交文档。")
    tabs = ttk.Notebook(ui.main)
    tabs.pack(fill="both", expand=True)
    listing, guide = ttk.Frame(tabs, padding=8), ttk.Frame(tabs, padding=8)
    tabs.add(listing, text="本机能力")
    tabs.add(guide, text="换机步骤")
    import versions
    versions.panel(ui,tabs)
    for i, line in enumerate(GUIDE, 1):
        ttk.Label(guide, text=f"{i}.  {line}", wraplength=540).pack(anchor="w", pady=7)
    scope=ttk.Combobox(listing,values=("常用任务","仅看需补齐的任务","全部组件与 AI 工具"),state="readonly",width=24)
    scope.current(0)
    scope.pack(anchor="w",pady=(0,6))
    table = ttk.Treeview(listing, columns=("name","status","missing"), show="headings", height=10)
    for name, title, width in [("name","功能",210),("status","静态检查",100),("missing","未检出或不匹配",270)]:
        table.heading(name,text=title)
        table.column(name,width=width)
    scroll=ttk.Scrollbar(listing, command=table.yview)
    scroll.pack(side="right",fill="y")
    table.configure(yscrollcommand=scroll.set)
    table.pack(fill="both",expand=True)
    rows = []
    def details(*_):
        selected = table.selection()
        if selected and rows:
            row = rows[int(selected[0])]
            prefix = ("需核对 " + "、".join(row["missing"]) + "。") if row["missing"] else ""
            ui.msg.set(prefix + row["guide"])
    latest={}
    def display(data):
        latest.update(data)
        refresh()
    def refresh(*_):
        if not latest:return
        table.delete(*table.get_children())
        rows[:] = latest["checks"] if scope.current()==2 else [
            row for row in latest["tasks"] if scope.current()==0 or row["missing"]]
        for i, row in enumerate(rows):
            table.insert("", "end", iid=str(i), values=(row["name"], row["status"], "、".join(row["missing"]) or "—"))
        ui.msg.set("选择任一行，查看对应的处理方法。" if rows else "常用任务组件已检出。授权、许可及实际运行仍需单独验证。")
    scope.bind("<<ComboboxSelected>>",refresh)
    table.bind("<<TreeviewSelect>>", details)
    bar=ui.row()
    ui.button(bar,"重新检查",lambda:ui.run(report,display),True)
    def cli_help():
        from document_handoff import inspect_cli
        ui.run(inspect_cli,ui.msg.set)
    ui.button(bar,"检查 Antigravity CLI",cli_help)
    ui.button(bar,"思源连接设置",ui.setup)
    ui.button(bar,"关闭",ui.close)
    ui.run(report,display)


if __name__ == "__main__":
    # The embedded Python ._pth excludes the script directory.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    if sys.argv[1:] != ["--check"]:
        sys.exit("python -B src/doctor_ui.py --check")
    sys.stdout.buffer.write((json.dumps(report(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
