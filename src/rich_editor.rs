use super::*;
use crate::store::rich::{self, Formats};
use std::io::{Read, Write};
use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::mpsc::TryRecvError;

const TIMER: usize = 67;
thread_local! {
    static PENDING: RefCell<Option<Receiver<Option<Vec<u8>>>>> = const { RefCell::new(None) };
    static QUICK: Cell<Option<(u32, bool)>> = const { Cell::new(None) };
}

pub(crate) fn active() -> bool {
    PENDING.with_borrow(Option::is_some)
}

pub(crate) fn installed() -> bool {
    std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(|p| p.join("editor")))
        .is_some_and(|dir| {
            dir.join("FlowDeckEditor.exe").is_file() && dir.join("page.html").is_file()
        })
}

fn fragment(html: &[u8]) -> Option<&str> {
    if !rich::html_valid(html) {
        return None;
    }
    let text = std::str::from_utf8(html).ok()?;
    let offset = |key| {
        text.lines()
            .take(24)
            .find_map(|line| line.strip_prefix(key))?
            .trim()
            .parse::<usize>()
            .ok()
    };
    text.get(offset("StartFragment:")?..offset("EndFragment:")?)
}

fn formatted(fragment: &str) -> Formats {
    let prefix = "<html><body><!--StartFragment-->";
    let suffix = "<!--EndFragment--></body></html>";
    let header = |start, first, last, end| {
        format!("Version:1.0\r\nStartHTML:{start:010}\r\nEndHTML:{end:010}\r\nStartFragment:{first:010}\r\nEndFragment:{last:010}\r\n")
    };
    let start = header(0, 0, 0, 0).len();
    let first = start + prefix.len();
    let last = first + fragment.len();
    let html = header(start, first, last, last + suffix.len()) + prefix + fragment + suffix;
    Formats {
        html: html.into_bytes(),
        rtf: vec![],
    }
}

fn run(path: PathBuf, text: String, formats: Formats, quick: bool) -> Option<Vec<u8>> {
    let html = fragment(&formats.html).unwrap_or("");
    let mut child = Command::new(path)
        .arg(std::process::id().to_string())
        .args(quick.then_some("--clean-paste"))
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let mut input = child.stdin.take()?;
    let sent = input
        .write_all(text.as_bytes())
        .and_then(|_| input.write_all(&[0]))
        .and_then(|_| input.write_all(html.as_bytes()));
    drop(input);
    let mut result = vec![];
    let read = child
        .stdout
        .take()?
        .take((12 << 20) + 1)
        .read_to_end(&mut result);
    let status = child.wait().ok()?;
    (sent.is_ok() && read.is_ok() && status.success() && result.len() <= 12 << 20).then_some(result)
}

pub(super) unsafe fn begin(h: HWND, text: String, formats: Formats) -> bool {
    launch(h, text, formats, false)
}

pub(crate) unsafe fn paste_latest(h: HWND) {
    if active() || super::active() || shortcut_pending() || IsWindowVisible(h) != 0 {
        return;
    }
    let target = GetForegroundWindow();
    let mut pid = 0;
    GetWindowThreadProcessId(target, &mut pid);
    let field = focus_of(target);
    if !same_target(h, target, pid) || !visible_target(target, field) {
        resident::paste_notice(h, "请先在文档中点好输入位置");
        return;
    }
    let range = suggest::text::paste_range(target, field);
    let seq = GetClipboardSequenceNumber();
    // Use the current clipboard even when history is paused or a pin is first.
    let (text, formats, private) = match clipio::clean_input(h) {
        Ok(input) => input,
        Err(reason) => {
            resident::paste_notice(h, reason);
            return;
        }
    };
    if seq != GetClipboardSequenceNumber() || GetForegroundWindow() != target {
        return;
    }
    if !launch(h, text, formats, true) {
        resident::paste_notice(h, "无法启动清理，请用 F2 编辑");
        return;
    }
    STATE.with_borrow_mut(|s| {
        s.target = target;
        s.target_pid = pid;
    });
    PASTE_FOCUS.set(field);
    PASTE_RANGE.set(range);
    QUICK.set(Some((seq, private)));
    OPEN.set(true);
}

pub(super) unsafe fn quick_paste(h: HWND) {
    if active() || shortcut_pending() || GetForegroundWindow() != h {
        return;
    }
    let (target, pid) = STATE.with_borrow(|s| (s.target, s.target_pid));
    let selection = DATA.with_borrow(|d| d.paste_selection(false));
    let error = match selection {
        Ok((Content::Text(text), formats)) => {
            if !same_target(h, target, pid) || !visible_target(target, PASTE_FOCUS.get()) {
                "请先在文档中点好输入位置"
            } else if launch(h, text, formats, true) {
                SetForegroundWindow(target);
                return;
            } else {
                "无法启动清理，请用 F2 编辑"
            }
        }
        Ok(_) => "请选择文字记录",
        Err(message) => message,
    };
    update(h, |d| d.status = error);
}

unsafe fn launch(h: HWND, text: String, formats: Formats, quick: bool) -> bool {
    if active() {
        return true;
    }
    let Some(base) = std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(PathBuf::from))
    else {
        return false;
    };
    let path = base.join("editor/FlowDeckEditor.exe");
    if !path.is_file() || text.contains('\0') || SetTimer(h, TIMER, 100, None) == 0 {
        return false;
    }
    let (tx, rx) = mpsc::channel();
    if std::thread::Builder::new()
        .spawn(move || {
            let _ = tx.send(run(path, text, formats, quick));
        })
        .is_err()
    {
        KillTimer(h, TIMER);
        return false;
    }
    PENDING.replace(Some(rx));
    QUICK.set(quick.then(|| (GetClipboardSequenceNumber(), false)));
    ShowWindow(h, SW_HIDE);
    true
}

pub(super) unsafe fn timer(h: HWND, id: usize) -> bool {
    if id != TIMER {
        return false;
    }
    let message = PENDING.with_borrow(|slot| slot.as_ref().map(|rx| rx.try_recv()));
    if matches!(message, Some(Err(TryRecvError::Empty))) {
        return true;
    }
    KillTimer(h, TIMER);
    PENDING.take();
    let quick = QUICK.take();
    if !super::active() {
        return true;
    }
    if let Some((seq, private)) = quick {
        let (target, pid) = STATE.with_borrow(|s| (s.target, s.target_pid));
        let field = PASTE_FOCUS.get();
        let result = match message {
            Some(Ok(Some(data))) if data.starts_with(b"paste\0") => {
                if !same_target(h, target, pid)
                    || GetForegroundWindow() != target
                    || !visible_target(target, field)
                    || focus_of(target) != field
                    || !range_unchanged(target, field, PASTE_RANGE.get())
                    || GetClipboardSequenceNumber() != seq
                {
                    Err("输入位置或剪贴板已变化，已取消清理粘贴")
                } else {
                    apply(h, &data, Some((seq, private)))
                }
            }
            _ => Err("未能清理文字，请用 F2 检查内容"),
        };
        if let Err(error) = result {
            resident::paste_notice(h, error);
        }
        super::hide();
        return true;
    }
    // Paste goes directly back to the saved input. Reopening the history
    // search box here would take focus away from the returning document.
    if let Some(Ok(Some(data))) = &message {
        if data.starts_with(b"paste\0") {
            if let Err(error) = apply(h, data, None) {
                resident::paste_notice(h, error);
            }
            super::hide();
            return true;
        }
    }
    ShowWindow(h, SW_SHOW);
    SetForegroundWindow(h);
    SetFocus(search::edit());
    match message {
        Some(Ok(Some(data))) if data.is_empty() => {}
        Some(Ok(Some(data))) => {
            if let Err(error) = apply(h, &data, None) {
                update(h, |d| d.status = error);
            }
        }
        _ => draft::begin_plain(h),
    }
    true
}

unsafe fn apply(h: HWND, data: &[u8], quick: Option<(u32, bool)>) -> Result<(), &'static str> {
    let invalid = "富文本无效或过大";
    let content = std::str::from_utf8(data).map_err(|_| invalid)?;
    let mut fields = content.split('\0');
    let action = fields.next().ok_or(invalid)?;
    let text = fields.next().ok_or(invalid)?;
    let html = fields.next().ok_or(invalid)?;
    if fields.next().is_some() || text.trim().is_empty() || html.is_empty() {
        return Err(invalid);
    }
    let formats = formatted(html);
    if !rich::html_valid(&formats.html) {
        return Err(invalid);
    }
    let item = Content::Text(text.replace("\r\n", "\n").replace('\n', "\r\n"));
    let (seq, private) = quick.unwrap_or_else(|| (GetClipboardSequenceNumber(), false));
    match action {
        "paste" => paste_to_origin(h, item, &formats, seq, Some(private)),
        "copy" => {
            clipio::write_paste(h, &item, &formats, false, || {
                GetClipboardSequenceNumber() == seq
            })?;
            OWN.set(GetClipboardSequenceNumber());
            update(h, |d| d.status = "已复制富文本");
        }
        _ => return Err(invalid),
    }
    Ok(())
}

#[test]
fn editor_paste_keeps_history_hidden() {
    use crate::panel_fixture::PASTE_PROBE;
    unsafe {
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            100,
            100,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!h.is_null());
        OPEN.set(true);
        PASTE_PROBE.set(Some(Vec::new()));
        let (tx, rx) = mpsc::channel();
        PENDING.set(Some(rx));
        tx.send(Some(b"paste\0edited\0<p>edited</p>".to_vec()))
            .unwrap();
        assert!(timer(h, TIMER));
        assert_eq!(IsWindowVisible(h), 0);
        assert!(!super::active());
        assert!(
            matches!(PASTE_PROBE.take().unwrap().as_slice(), [Content::Text(s)] if s == "edited")
        );
        DestroyWindow(h);
    }
}

#[test]
fn rich_editor_unicode_roundtrip() {
    let html = "<h1>报告</h1><table><tr><td>示例😀</td></tr></table>";
    let formats = formatted(html);
    assert_eq!(fragment(&formats.html), Some(html));
    assert!(fragment(b"<script>").is_none());
}
