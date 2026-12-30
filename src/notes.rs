use super::*;
use crate::store::Content;
use std::{
    io::Write,
    os::windows::process::CommandExt,
    process::{Command, Stdio},
    sync::atomic::{AtomicBool, Ordering},
};
static BUSY: AtomicBool = AtomicBool::new(false);

use std::sync::{LazyLock, Mutex};
static CACHE: LazyLock<Mutex<ai_cache::AiCache>> = LazyLock::new(Default::default);

pub unsafe fn selection_menu(h: HWND) -> bool {
    let selected = suggest::text::current();
    let office = office_origin().unwrap_or_default();
    let excel = office.starts_with("Excel,");
    let slides = office.starts_with("PowerPoint,");
    let word = selected.is_none() && office.starts_with("Word,");
    let browser = !origin("browser_selection").is_empty();
    if selected.is_none() && !word && !excel && !slides && !browser {
        return false;
    }
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return false;
    }
    let label = if browser {
        windows_sys::w!("翻译网页选中文字…")
    } else if slides {
        windows_sys::w!("翻译或编辑 PowerPoint 文字…")
    } else if excel {
        windows_sys::w!("翻译或编辑 Excel 单元格…")
    } else if word {
        windows_sys::w!("翻译或编辑 Word 正文选区…")
    } else {
        windows_sys::w!("翻译或编辑选中文字…")
    };
    AppendMenuW(menu, MF_STRING, 1, label);
    AppendMenuW(menu, MF_STRING, 2, windows_sys::w!("翻译文档…"));
    let mut pt = zeroed();
    GetCursorPos(&mut pt);
    let id = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, h, null());
    DestroyMenu(menu);
    if id == 2 {
        return false;
    }
    if id == 1 {
        ShowWindow(h, SW_HIDE);
        if browser {
            launch("browser_selection", None);
            return true;
        }
        if slides {
            launch("ppt_selection", None);
            return true;
        }
        if excel {
            launch("excel_selection", None);
            return true;
        }
        let Some(selected) = selected else {
            launch("word_selection", None);
            return true;
        };
        if BUSY.swap(true, Ordering::AcqRel) {
            alert("已有助手窗口打开，请先完成或关闭它。");
        } else {
            std::thread::spawn(move || {
                let result = edit_selected(selected);
                BUSY.store(false, Ordering::Release);
                if let Err(msg) = result {
                    alert(msg);
                }
            });
        }
    }
    true
}

fn edit_selected(selection: suggest::text::Selection) -> Result<(), &'static str> {
    use std::io::Read;
    let err = "选区编辑器未正常完成，未替换原文。";
    let original = selection
        .read()
        .map_err(|_| "请重新选中一段普通文字后再试。")?;
    let mut base = std::env::current_exe().map_err(|_| err)?;
    base.pop();
    let python = startup::helper_python(&base, "translate").ok_or(err)?;
    let mut child = Command::new(python)
        .args([
            "-E",
            "-P",
            "-B",
            "-X",
            "utf8",
            "src/notes_ui.py",
            "edit_selection",
        ])
        .arg(format!("--selection-bytes={}", original.len()))
        .current_dir(base)
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| err)?;
    let mut input = child.stdin.take().ok_or(err)?;
    let mut output = std::io::BufReader::new(child.stdout.take().ok_or(err)?);
    let sent = input
        .write_all(original.as_bytes())
        .and_then(|_| cache_stream(&mut output, &mut input));
    drop(input);
    let mut response = Vec::new();
    let received = output.take(262160).read_to_end(&mut response);
    if received.is_err() || response.len() >= 262160 {
        let _ = child.kill();
    }
    if !child.wait().map_err(|_| err)?.success() || sent.is_err() || received.is_err() {
        return Err(err);
    }
    if response.is_empty() {
        return Ok(());
    }
    let bytes = response.strip_prefix(b"FD-APPLY\n").ok_or(err)?;
    let (length, payload) = bytes.split_at_checked(4).ok_or(err)?;
    if u32::from_le_bytes(length.try_into().unwrap()) as usize != payload.len() {
        return Err(err);
    }
    let text = std::str::from_utf8(payload).map_err(|_| err)?;
    selection.replace(&original, text)
}

pub unsafe fn menu(h: HWND) {
    let m = CreatePopupMenu();
    if m.is_null() {
        return;
    }
    let selected = suggest::text::current();
    if !origin("browserclip").is_empty() {
        AppendMenuW(m, MF_STRING, 9, windows_sys::w!("剪藏当前网页选区…"));
    }
    if selected.is_some() {
        AppendMenuW(m, MF_STRING, 8, windows_sys::w!("收藏选中文字…"));
        AppendMenuW(m, MF_SEPARATOR, 0, null());
    }
    hotkeys::append(m, MF_STRING, 1, "收藏剪贴板内容…", 4);
    hotkeys::append(m, MF_STRING, 2, "导出分享网页…", 5);
    AppendMenuW(m, MF_STRING, 5, windows_sys::w!("导出 Word、PDF 或 ZIP…"));
    AppendMenuW(m, MF_STRING, 7, windows_sys::w!("搜索与最近文档…"));
    AppendMenuW(m, MF_STRING, 6, windows_sys::w!("剪藏已复制的网页选区…"));
    AppendMenuW(m, MF_STRING, 4, windows_sys::w!("导入 Markdown 或附件…"));
    AppendMenuW(m, MF_STRING, 3, windows_sys::w!("连接与读写测试…"));
    let mut pt = zeroed();
    GetCursorPos(&mut pt);
    let id = TrackPopupMenu(m, TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, h, null());
    DestroyMenu(m);
    if id != 0 {
        ShowWindow(h, SW_HIDE);
    }
    match id {
        1 => collect(h, false),
        2 => launch("export", None),
        3 => launch("setup", None),
        4 => launch("import", None),
        5 => launch("more_export", None),
        6 => launch("webclip", None),
        7 => launch("note_search", None),
        9 => launch("browserclip", None),
        8 => {
            if let Some(selection) = selected {
                if BUSY.swap(true, Ordering::AcqRel) {
                    alert("已有助手窗口打开，请先完成或关闭它。");
                    return;
                }
                let h_owner = h as usize;
                std::thread::spawn(move || {
                    let result = selection.read().and_then(|s| {
                        pipe(
                            "collect",
                            vec![],
                            h_owner,
                            "selection",
                            Some(Content::Text(s)),
                            String::new(),
                            false,
                        )
                    });
                    BUSY.store(false, Ordering::Release);
                    if let Err(msg) = result {
                        alert(msg);
                    }
                });
            }
        }
        _ => {}
    }
}
fn cache_stream(reader: impl std::io::BufRead, writer: impl Write) -> std::io::Result<()> {
    cache_frames(reader, writer).map(|_| ())
}

/// True only at an explicit boundary. Screenshot review sends raw pixels next.
pub(crate) fn cache_frames(
    reader: impl std::io::BufRead,
    mut writer: impl Write,
) -> std::io::Result<bool> {
    // A manual clear revokes writes from all existing helper streams.
    // Keep answering frames so in-flight work can finish without a retry.
    let generation = CACHE.lock().unwrap_or_else(|e| e.into_inner()).generation();
    let mut lines = reader.lines();
    while let Some(cmd) = lines.next() {
        let cmd = cmd?;
        if cmd == "FD-END" {
            return Ok(true);
        }
        let Some(Ok(key)) = lines.next() else { break };
        let Some(Ok(value)) = lines.next() else { break };
        let answer = {
            let mut cache = CACHE.lock().unwrap_or_else(|e| e.into_inner());
            let k = cache.key(key.as_bytes(), "flowdeck-doc-v1");
            match cmd.as_str() {
                "GET" => cache.get(&k).unwrap_or("").to_string(),
                "PUT" => {
                    if cache.generation() == generation {
                        cache.record_success(k, &value);
                    }
                    String::new()
                }
                _ => break,
            }
        };
        writeln!(writer, "{answer}")?;
        writer.flush()?;
    }
    Ok(false)
}
pub fn clear_cache() {
    CACHE.lock().unwrap_or_else(|e| e.into_inner()).clear();
}
#[test]
fn cache_pipe() {
    let mut reply = vec![];
    cache_stream(
        &b"GET\nYWJj\n\nPUT\nYWJj\nZGVm\nGET\nYWJj\n\n"[..],
        &mut reply,
    )
    .unwrap();
    assert_eq!(reply, b"\n\nZGVm\n");
    clear_cache();
    // A helper may buffer results until the translated document is saved.
    // Clear between its miss and late PUT, then write the same key from a
    // new session. The late answer must not overwrite the fresh answer.
    #[derive(Default)]
    struct ClearAfterMiss(Vec<u8>);
    impl Write for ClearAfterMiss {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.0.extend_from_slice(buf);
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            if self.0 == b"\n" {
                clear_cache();
                cache_stream(&b"PUT\nYWJj\nbmV3\n"[..], std::io::sink())?;
            }
            Ok(())
        }
    }
    let mut stale = ClearAfterMiss::default();
    let mut frames = &b"GET\nYWJj\n\nPUT\nYWJj\nb2xk\nPUT\nZA==\neA==\nFD-END\npixels"[..];
    assert!(cache_frames(&mut frames, &mut stale).unwrap());
    assert_eq!(frames, b"pixels");
    assert_eq!(stale.0, b"\n\n\n");
    reply.clear();
    cache_stream(&b"GET\nYWJj\n\nGET\nZA==\n\n"[..], &mut reply).unwrap();
    assert_eq!(reply, b"bmV3\n\n");
    clear_cache();
    // Two simultaneously open tools share one FIFO. The oldest entry is
    // deterministic even though the other 49 writes can interleave freely.
    cache_stream(&b"PUT\nfirst\nold\n"[..], std::io::sink()).unwrap();
    let start = std::sync::Barrier::new(2);
    std::thread::scope(|workers| {
        for offset in 0..2 {
            let start = &start;
            workers.spawn(move || {
                let mut input = String::new();
                for i in (offset..49).step_by(2) {
                    input.push_str(&format!("PUT\nkey{i}\nvalue{i}\n"));
                }
                start.wait();
                cache_stream(input.as_bytes(), std::io::sink()).unwrap();
            });
        }
    });
    for i in 0..49 {
        let mut value = vec![];
        cache_stream(format!("GET\nkey{i}\n\n").as_bytes(), &mut value).unwrap();
        assert_eq!(value, format!("value{i}\n").as_bytes());
    }
    reply.clear();
    cache_stream(
        &b"GET\nfirst\n\nPUT\nlast\nnew\nGET\nfirst\n\nGET\nlast\n\n"[..],
        &mut reply,
    )
    .unwrap();
    assert_eq!(reply, b"old\n\n\nnew\n");
    clear_cache();
    if let Some(python) = std::env::var_os("FLOWDECK_TEST_CELL_PYTHON") {
        let png = export::png(64, 32, &vec![255u8; 64 * 32 * 4]).unwrap();
        let mut child=Command::new(python)
            .args(["-E","-P","-B","-X","utf8","-c",r#"
import io,sys,threading
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'src'))
import notes_ui,cell_review as review
from PIL import Image
from unittest.mock import patch
data=notes_ui.read_input('scan_table',sys.argv[1],sys.stdin.buffer)
with Image.open(io.BytesIO(data)) as im:
    assert im.size==(64,32)
    with patch.object(review.harness,'console_call',return_value={'text':'Name','clear':True}) as api:
        for source in ('视觉模型','内存缓存'):
            assert review.external(im,'test','fixture',threading.Event(),agreed=True)==('Name',source)
        api.assert_called_once()
"#])
            .arg(format!("--image-bytes={}",png.len()))
            .stdin(Stdio::piped()).stdout(Stdio::piped())
            .creation_flags(0x08000000).spawn().unwrap();
        let mut input = child.stdin.take().unwrap();
        input.write_all(&png).unwrap();
        cache_stream(std::io::BufReader::new(child.stdout.take().unwrap()), input).unwrap();
        assert!(child.wait().unwrap().success());
        clear_cache();
    }
}

#[test]
#[ignore = "requires Python with document and image dependencies, run alone"]
fn mixed_cache_sessions() {
    let python = std::env::var_os("FLOWDECK_TEST_CELL_PYTHON").expect("Python executable");
    let run = |phase: &str| {
        let mut child = Command::new(&python)
            .args([
                "-E",
                "-P",
                "-B",
                "-X",
                "utf8",
                "src/cache_fixture.py",
                phase,
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .creation_flags(0x08000000)
            .spawn()
            .unwrap();
        let input = child.stdin.take().unwrap();
        let output = std::io::BufReader::new(child.stdout.take().unwrap());
        cache_stream(output, input).unwrap();
        assert!(child.wait().unwrap().success(), "cache phase {phase}");
    };
    const HOST: &str = "FLOWDECK_CACHE_TEST_HOST";
    match std::env::var(HOST).as_deref() {
        Ok("first") => {
            run("fill");
            run("read");
            run("evict");
            clear_cache();
            run("empty"); // Populate again, then exit without clearing.
        }
        Ok("restart") => run("empty"),
        _ => {
            for phase in ["first", "restart"] {
                let result = Command::new(std::env::current_exe().unwrap())
                    .args(["--ignored", "--exact", "notes::mixed_cache_sessions"])
                    .env(HOST, phase)
                    .output()
                    .unwrap();
                let out = String::from_utf8_lossy(&result.stdout);
                assert!(
                    result.status.success() && out.contains("1 passed"),
                    "{phase}: {out} {}",
                    String::from_utf8_lossy(&result.stderr)
                );
            }
        }
    }
}

fn alert(msg: &str) {
    let wide: Vec<_> = msg.encode_utf16().chain([0]).collect();
    unsafe {
        MessageBoxW(
            null_mut(),
            wide.as_ptr(),
            windows_sys::w!("FlowDeck"),
            MB_ICONINFORMATION,
        );
    }
}

fn content_source(
    capture: Option<Option<Content>>,
    history_open: bool,
    history: impl FnOnce() -> Option<Content>,
    clipboard: impl FnOnce() -> Option<Content>,
) -> Result<(&'static str, Content), &'static str> {
    if let Some(selected) = capture {
        selected
            .map(|item| ("capture", item))
            .ok_or("请先完成截图框选和标注。")
    } else if history_open {
        history()
            .map(|item| ("history", item))
            .ok_or("请先单击一条历史记录，或用方向键选择。")
    } else {
        clipboard()
            .map(|item| ("clipboard", item))
            .ok_or("请先复制文字或图片。")
    }
}

#[cfg(test)]
pub fn helper_busy() -> bool {
    BUSY.load(Ordering::Acquire)
}

pub unsafe fn collect(h: HWND, direct: bool) {
    let capture = capture::notes_selection();
    let visible = history::active() && IsWindowVisible(h) != 0;
    let foreground = GetForegroundWindow();
    let editing = visible && history::draft::active();
    let focused_draft = editing
        && foreground.is_null()
        && GetActiveWindow() == h
        && GetFocus() == history::draft::editor();
    let selected = visible && (foreground == h || focused_draft);
    // Never substitute the clipboard for a visible draft or during a focus transition.
    if capture.is_none() && visible && !selected && (editing || foreground.is_null()) {
        return alert("请先点击剪贴历史窗口，再收藏当前内容。");
    }
    match collection_request(capture, selected, direct, h) {
        Ok((mode, source, item)) => launch_with_source(mode, Some(item), source),
        Err(message) => alert(message),
    }
}

pub(crate) unsafe fn collection_request(
    capture: Option<Option<Content>>,
    history_open: bool,
    direct: bool,
    h: HWND,
) -> Result<(&'static str, &'static str, Content), &'static str> {
    if capture.is_none() && history_open && history::draft::active() {
        return Ok(("collect", "history", history::draft::for_collection()?));
    }
    let (source, item) = content_source(capture, history_open, history::selected_content, || {
        #[cfg(test)]
        if std::env::var_os("FD_NOTE_FIXTURE").is_some() {
            if std::env::var_os("FD_NOTE_IMAGE").is_some() {
                let bgra = (0..73u8)
                    .flat_map(|y| {
                        (0..137u8).flat_map(move |x| [y, x, x ^ y, if x < 30 { 128 } else { 255 }])
                    })
                    .collect();
                return Some(Content::Image {
                    width: 137,
                    height: 73,
                    bgra,
                });
            }
            return Some(Content::Text("快捷键样本 12.5%".to_string()));
        }
        clipio::read(h).ok().flatten()
    })?;
    Ok((if direct { "quick" } else { "collect" }, source, item))
}

#[test]
fn collection_never_falls_back_to_clipboard() {
    let never = || -> Option<Content> { panic!("unexpected read") };
    let sample = || Some(Content::Text("样本".into()));
    assert!(content_source(Some(None), true, never, never).is_err());
    assert!(content_source(None, true, || None, never).is_err());
    assert_eq!(
        content_source(Some(sample()), true, never, never)
            .unwrap()
            .0,
        "capture"
    );
    assert_eq!(
        content_source(None, true, sample, never).unwrap().0,
        "history"
    );
    assert_eq!(
        content_source(None, false, never, sample).unwrap().0,
        "clipboard"
    );
}

pub unsafe fn view_id(root: HWND) -> usize {
    unsafe extern "system" fn find(h: HWND, l: LPARAM) -> i32 {
        let mut name = [0u16; 64];
        let len = GetClassNameW(h, name.as_mut_ptr(), 64) as usize;
        if name[..len]
            .iter()
            .copied()
            .eq("SHELLDLL_DefView".encode_utf16())
            && IsWindowVisible(h) != 0
        {
            let found = &mut *(l as *mut usize);
            if *found != 0 {
                *found = 0;
                return 0;
            }
            *found = h as usize;
        }
        1
    }
    let mut found = 0usize;
    if !root.is_null() {
        // Windows 11 leaves background tab views WS_VISIBLE. Verify which
        // direct tab covers the client area, then enumerate only that tab.
        let tab = FindWindowExW(
            root,
            null_mut(),
            windows_sys::w!("ShellTabWindowClass"),
            null(),
        );
        let scope = if tab.is_null() {
            root
        } else {
            let mut rect = zeroed();
            if GetClientRect(root, &mut rect) == 0
                || rect.right <= 0
                || rect.bottom <= 0
                || IsIconic(root) != 0
                || IsWindowVisible(tab) == 0
                || ChildWindowFromPointEx(
                    root,
                    POINT {
                        x: rect.right / 2,
                        y: rect.bottom / 2,
                    },
                    CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT,
                ) != tab
            {
                return 0;
            }
            tab
        };
        EnumChildWindows(scope, Some(find), &mut found as *mut usize as isize);
    }
    found
}
#[test]
fn fixture_active_view() {
    if let Ok(pair) = std::env::var("FLOWDECK_EXPLORER_FIXTURE") {
        let (root, expected) = pair.split_once(',').unwrap();
        assert_eq!(
            unsafe { view_id(root.parse::<usize>().unwrap() as HWND) },
            expected.parse::<usize>().unwrap()
        );
    }
}
pub fn office_origin() -> Option<String> {
    STATE.with_borrow(|s| unsafe {
        let mut pid = 0;
        if s.target.is_null()
            || IsWindowVisible(s.target) == 0
            || GetWindowThreadProcessId(s.target, &mut pid) == 0
            || pid != s.target_pid
        {
            return None;
        }
        let mut class = [0u16; 64];
        let n = GetClassNameW(s.target, class.as_mut_ptr(), 64) as usize;
        let app = match String::from_utf16_lossy(&class[..n]).as_str() {
            "OpusApp" => "Word",
            "XLMAIN" => "Excel",
            "PPTFrameClass" => "PowerPoint",
            _ => return None,
        };
        Some(format!("{app},{},{pid}", s.target as usize))
    })
}
fn origin(mode: &str) -> String {
    if matches!(mode, "browserclip" | "browser_selection") {
        return STATE.with_borrow(|s| unsafe {
            let mut pid = 0;
            if GetWindowThreadProcessId(s.target, &mut pid) != 0
                && pid == s.target_pid
                && matches!(
                    page_memory::key(s.target).as_deref(),
                    Some("chrome.exe" | "msedge.exe")
                )
            {
                format!("{},{}", s.target as usize, pid)
            } else {
                String::new()
            }
        });
    }
    if matches!(
        mode,
        "office_current" | "word_selection" | "excel_selection" | "ppt_selection"
    ) {
        return office_origin().unwrap_or_default();
    }
    if !matches!(mode, "tree" | "rename" | "convert" | "translate" | "import")
        && !mode.starts_with("pdf=")
    {
        return String::new();
    }
    STATE.with_borrow(|s| unsafe {
        let mut pid = 0;
        if s.shell_view == 0
            || GetWindowThreadProcessId(s.target, &mut pid) == 0
            || pid != s.target_pid
            || view_id(s.target) != s.shell_view
        {
            return String::new();
        }
        format!("{},{},{}", s.target as usize, pid, s.shell_view)
    })
}
const FEISHU_RECENT_TIMER: usize = 65;
const FEISHU_TTL: std::time::Duration = std::time::Duration::from_secs(60);
thread_local! {
    static FEISHU_RECENT: Cell<Option<bool>> = const { Cell::new(None) };
}

pub(super) fn feishu_recent() -> &'static str {
    match FEISHU_RECENT.get() {
        Some(true) => language::text("刚确认·显示", "Recent: shown"),
        Some(false) => language::text("刚确认·隐藏", "Recent: hidden"),
        None => "",
    }
}

fn read_feishu_recent(path: &std::path::Path) -> Option<(bool, u32)> {
    let elapsed = std::fs::metadata(path)
        .ok()?
        .modified()
        .ok()?
        .elapsed()
        .ok()?;
    let remaining = FEISHU_TTL.checked_sub(elapsed)?;
    let active = match std::fs::read(path).ok()?.as_slice() {
        b"show" => true,
        b"hide" => false,
        _ => return None,
    };
    Some((active, remaining.as_millis().max(1) as u32))
}

#[test]
fn feishu_recent_expires_and_rejects_unknown_values() {
    use std::{fs, time::SystemTime};
    let path = std::env::temp_dir().join(format!("fd-feishu-status-{}", std::process::id()));
    fs::write(&path, b"show").unwrap();
    assert_eq!(read_feishu_recent(&path).map(|value| value.0), Some(true));
    fs::write(&path, b"hide").unwrap();
    assert_eq!(read_feishu_recent(&path).map(|value| value.0), Some(false));
    fs::File::options()
        .write(true)
        .open(&path)
        .unwrap()
        .set_times(fs::FileTimes::new().set_modified(SystemTime::now() - FEISHU_TTL * 2))
        .unwrap();
    assert_eq!(read_feishu_recent(&path), None);
    fs::write(&path, b"unknown").unwrap();
    assert_eq!(read_feishu_recent(&path), None);
    fs::remove_file(path).unwrap();
}

pub(super) unsafe fn refresh_feishu(h: HWND) {
    clear_feishu(h);
    let path = std::env::var_os("LOCALAPPDATA")
        .map(std::path::PathBuf::from)
        .map(|base| base.join("FlowDeck/feishu.recent"));
    if let Some((active, timeout)) = path.as_deref().and_then(read_feishu_recent) {
        if SetTimer(h, FEISHU_RECENT_TIMER, timeout, None) != 0 {
            FEISHU_RECENT.set(Some(active));
        }
    }
}

pub(super) unsafe fn clear_feishu(h: HWND) {
    if FEISHU_RECENT.replace(None).is_some() {
        KillTimer(h, FEISHU_RECENT_TIMER);
    }
}

pub(super) unsafe fn feishu_timer(h: HWND, timer: usize) -> bool {
    if timer != FEISHU_RECENT_TIMER {
        return false;
    }
    clear_feishu(h);
    InvalidateRect(h, null(), 0);
    true
}

fn desktop_notice(mode: &str, code: i32) -> Option<&'static str> {
    match (mode, code) {
        ("feishu", 41) => Some("飞书横幅已隐藏消息详情"),
        ("feishu", 42) => Some("飞书横幅已显示消息详情"),
        ("display", 43) => Some("虚拟副屏驱动已禁用"),
        ("display", 44) => Some("虚拟副屏驱动已启用"),
        _ => None,
    }
}
#[test]
fn desktop_results_are_action_specific() {
    for (code, action, label) in [
        (41, "feishu", "隐藏"),
        (42, "feishu", "显示"),
        (43, "display", "禁用"),
        (44, "display", "启用"),
    ] {
        assert!(desktop_notice(action, code).unwrap().contains(label));
        for other in ["feishu", "display", "quick"] {
            if other != action {
                assert!(desktop_notice(other, code).is_none());
            }
        }
    }
    for code in [0, 1, 8, 9, 10, 11, 40, 45] {
        assert!(desktop_notice("feishu", code).is_none());
    }
}
fn pipe(
    mode: &str,
    payload: Vec<u8>,
    owner: usize,
    source: &'static str,
    item: Option<Content>,
    origin: String,
    quick: bool,
) -> Result<Option<Vec<u8>>, &'static str> {
    let mut base = std::env::current_exe().map_err(|_| "无法定位应用目录")?;
    base.pop();
    let script = base.join("src/notes_ui.py");
    if mode == "tree" && base.join("tools/FlowDeckSetup.exe").is_file() {
        let status = std::process::Command::new(base.join("tools/FlowDeckSetup.exe"))
            .current_dir(&base)
            .args(["--tree", &origin])
            .status();
        if matches!(status, Ok(ref code) if code.success()) {
            return Ok(None);
        }
        // Advanced streaming export and legacy shell views retain their previous implementation.
    }
    if !script.is_file() {
        return Err("请保留 FlowDeck.exe 旁的 src 助手目录。");
    }
    let python = startup::helper_python(&base,mode).ok_or(
        "未找到 Python。动作盘、剪贴历史、截图标注和贴图仍可用。\n\n请完整解压便携基础包，或安装含 Tcl/Tk 的 Python 3.13 x64 并加入 PATH。重新打开 FlowDeck 后，右键托盘 → 检查本机依赖。")?;
    let (kind, data) = match item {
        Some(Content::Image {
            width,
            height,
            bgra,
        }) => (
            "image",
            export::png(width, height, &bgra).map_err(|_| "图片编码失败")?,
        ),
        Some(Content::Text(s)) => ("text", s.into_bytes()),
        None => (mode, payload),
    };
    if kind == "image"
        && !matches!(mode, "scan_table" | "capture_doc" | "capture_translate")
        && data.len() > 16 * 1024 * 1024
        || kind == "text" && data.len() > 1024 * 1024
    {
        return Err("单次收藏上限为图片 16 MB 或文字 1 MB。");
    }
    let err = "助手未能启动，请检查 src 目录、Python、Tk 和 Pillow。";
    let shared_cache = matches!(
        mode,
        "translate"
            | "scan_table"
            | "convert"
            | "browser_selection"
            | "word_selection"
            | "excel_selection"
            | "ppt_selection"
    );
    let video_dir = mode
        .starts_with("video=")
        .then(export::recordings_dir)
        .flatten()
        .unwrap_or_default();
    let mut child = Command::new(python)
        .args(["-E", "-P", "-B", "-X", "utf8"])
        .arg(script)
        .arg(
            if matches!(mode, "scan_table" | "capture_doc" | "capture_translate") {
                mode.to_string()
            } else if mode == "quick" {
                format!("quick_{kind}")
            } else {
                kind.to_string()
            },
        )
        .args((mode == "scan_table").then(|| format!("--image-bytes={}", data.len())))
        .current_dir(base)
        .env("FLOWDECK_SOURCE_VIEW", origin)
        .env("FLOWDECK_COLLECTION_SOURCE", source)
        .env("FLOWDECK_RECORDINGS_DIR", video_dir)
        .env("FLOWDECK_QUICK_ACTION", if quick { mode } else { "" })
        .env(
            "FLOWDECK_TRAY_RESULT",
            if quick && owner != 0 { "1" } else { "" },
        )
        .creation_flags(0x08000000)
        .env_remove("OCR_SPACE_API_KEY")
        .stdin(Stdio::piped())
        .stdout(
            if shared_cache || matches!(mode, "visuals" | "capture_translate") {
                Stdio::piped()
            } else {
                Stdio::null()
            },
        )
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| err)?;
    let mut input = child.stdin.take().ok_or(err)?;
    let sent = if shared_cache {
        let initial = if mode == "scan_table" {
            input.write_all(&data)
        } else {
            Ok(())
        };
        drop(data);
        initial.and_then(|_| {
            cache_stream(
                std::io::BufReader::new(child.stdout.take().ok_or(std::io::ErrorKind::BrokenPipe)?),
                &mut input,
            )
        })
    } else {
        input.write_all(&data)
    };
    drop(input);
    let mut restored = Vec::new();
    if matches!(mode, "visuals" | "capture_translate") {
        use std::io::Read;
        child
            .stdout
            .take()
            .ok_or(err)?
            .take((64 << 20) + 33)
            .read_to_end(&mut restored)
            .map_err(|_| err)?;
    }
    let status = child.wait().map_err(|_| err)?;
    if sent.is_ok() && quick && owner != 0 {
        if let Some(message) = status.code().and_then(|code| desktop_notice(mode, code)) {
            unsafe {
                crate::resident::paste_notice(owner as HWND, message);
            }
            return Ok(None);
        }
    }
    if !status.success() || sent.is_err() {
        return Err(err);
    }
    if mode == "capture_translate" && (restored.starts_with(b"FDT1") || restored == b"FDT0") {
        return Ok(Some(restored));
    }
    if !restored.is_empty() {
        let mut pending = RESTORED.lock().unwrap();
        if pending.is_some() {
            return Err("上一张贴图还在恢复。");
        }
        *pending = Some(restored);
        if unsafe { PostMessageW(owner as HWND, RESTORE_IMAGE, 0, 0) } == 0 {
            *pending = None;
            return Err("无法显示贴图，请重新打开程序。");
        }
    }
    Ok(None)
}
static RESTORED: Mutex<Option<Vec<u8>>> = Mutex::new(None);

#[test]
#[ignore = "run with verify_pin_restore.py on an isolated desktop"]
fn visuals_restore_window() {
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::GetCapture;
    unsafe {
        let owner = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            1,
            1,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!owner.is_null());
        for should_open in [false, true] {
            pipe(
                "visuals",
                vec![],
                owner as usize,
                "fixture",
                None,
                String::new(),
                false,
            )
            .unwrap();
            let mut message: MSG = zeroed();
            let posted =
                PeekMessageW(&mut message, owner, RESTORE_IMAGE, RESTORE_IMAGE, PM_REMOVE) != 0;
            assert_eq!(posted, should_open);
            if posted {
                receive_pin(owner);
            }
        }

        let pin = FindWindowW(windows_sys::w!("FlowDeckHistoryPin"), null());
        assert!(!pin.is_null() && IsWindowVisible(pin) != 0);
        let mut rect: RECT = zeroed();
        assert_ne!(GetWindowRect(pin, &mut rect), 0);
        assert_eq!((rect.right - rect.left, rect.bottom - rect.top), (72, 48));
        let styles = GetWindowLongW(pin, GWL_EXSTYLE) as u32;
        assert_ne!(styles & WS_EX_TOPMOST, 0);
        assert_eq!(styles & WS_EX_TRANSPARENT, 0);
        let (mut alpha, mut flags) = (0, 0);
        assert_ne!(
            GetLayeredWindowAttributes(pin, null_mut(), &mut alpha, &mut flags),
            0
        );
        assert_eq!((alpha, flags), (153, LWA_ALPHA));
        SendMessageW(pin, WM_LBUTTONDOWN, 0, 0x00030003);
        assert_ne!(GetCapture(), pin);
        DestroyWindow(pin);
        DestroyWindow(owner);
        println!("PASS canceled preview and restored layered 72x48 locked pin");
    }
}

pub unsafe fn receive_pin(h: HWND) {
    let data = RESTORED.lock().unwrap().take();
    if let Some(data) = data {
        if !pin::restore_snapshot(data) {
            MessageBoxW(
                h,
                windows_sys::w!("贴图无法恢复，请检查迁移包或显示器。"),
                windows_sys::w!("FlowDeck"),
                MB_ICONWARNING,
            );
        }
    }
}
pub fn send_pin(data: Vec<u8>) {
    start_helper("save_pin", None, "", data);
}
pub fn collect_pin(image: std::sync::Arc<Content>) {
    if BUSY.swap(true, Ordering::AcqRel) {
        alert("已有助手窗口打开，请先完成或关闭它。");
        return;
    }
    let owner = WIN.get() as usize;
    std::thread::spawn(move || {
        let encoded = match image.as_ref() {
            Content::Image {
                width,
                height,
                bgra,
            } => export::png(*width, *height, bgra).map_err(|_| "贴图编码失败，请检查图片尺寸。"),
            _ => Err("没有可收藏的贴图。"),
        };
        drop(image);
        let result = encoded
            .and_then(|bytes| pipe("image", bytes, owner, "pin", None, String::new(), false));
        BUSY.store(false, Ordering::Release);
        if let Err(msg) = result {
            alert(msg)
        }
    });
}
pub fn send_scan(width: u32, height: u32, bgra: &[u8], mode: &'static str) -> bool {
    if BUSY.load(Ordering::Acquire) || u64::from(width) * u64::from(height) > 16_000_000 {
        return false;
    }
    start_helper(
        mode,
        Some(Content::Image {
            width,
            height,
            bgra: bgra.to_vec(),
        }),
        "capture",
        vec![],
    );
    true
}

pub(crate) type TranslationResult = Result<Option<Vec<u8>>, &'static str>;

pub(crate) fn send_translation(
    width: u32,
    height: u32,
    bgra: &[u8],
) -> Option<std::sync::mpsc::Receiver<TranslationResult>> {
    if u64::from(width) * u64::from(height) > 16_000_000 || BUSY.swap(true, Ordering::AcqRel) {
        return None;
    }
    let owner = WIN.get() as usize;
    let item = Content::Image {
        width,
        height,
        bgra: bgra.to_vec(),
    };
    let (send, receive) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let result = pipe(
            "capture_translate",
            vec![],
            owner,
            "capture",
            Some(item),
            String::new(),
            false,
        );
        BUSY.store(false, Ordering::Release);
        let _ = send.send(result);
    });
    Some(receive)
}
#[cfg(test)]
thread_local! {pub static EDIT_REQUEST:std::cell::RefCell<Option<String>>=const{std::cell::RefCell::new(None)};}
pub fn launch(mode: &str, item: Option<Content>) {
    #[cfg(test)]
    if let (Some(path), Some(_)) = (
        mode.strip_prefix("recorded="),
        std::env::var_os("FD_GIF_SAVE_DIR"),
    ) {
        std::fs::write("gif-receipt-path.txt", path).unwrap();
        return;
    }
    #[cfg(test)]
    if mode.starts_with("layout=") {
        EDIT_REQUEST.replace(Some(mode.to_owned()));
        return;
    }
    launch_with_source(mode, item, "");
}
fn launch_with_source(mode: &str, item: Option<Content>, source: &'static str) {
    start_helper(mode, item, source, vec![])
}
fn start_helper(mode: &str, item: Option<Content>, source: &'static str, payload: Vec<u8>) {
    let owner = WIN.get() as usize;
    let quick = matches!(mode, "feishu" | "display")
        && unsafe { windows_sys::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState(0x10) >= 0 };
    let origin = origin(mode);
    let mode = mode.to_string();
    if BUSY.swap(true, Ordering::AcqRel) {
        alert("已有助手窗口打开，请先完成或关闭它。");
        return;
    }
    std::thread::spawn(move || {
        let result = pipe(&mode, payload, owner, source, item, origin, quick);
        if mode == "portable" && owner != 0 {
            unsafe {
                windows_sys::Win32::UI::WindowsAndMessaging::PostMessageW(
                    owner as _,
                    crate::auto_pin::RELOAD,
                    0,
                    0,
                );
            }
        }
        BUSY.store(false, Ordering::Release);
        if let Err(e) = result {
            alert(e)
        }
    });
}
