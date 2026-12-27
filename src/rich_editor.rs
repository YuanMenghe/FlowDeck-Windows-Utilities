use super::*;
use crate::store::rich::{self, Formats};
use std::io::{Read, Write};
use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::mpsc::TryRecvError;

const TIMER: usize = 67;
thread_local! {
    static PENDING: RefCell<Option<Receiver<Option<Vec<u8>>>>> = const { RefCell::new(None) };
}

pub(crate) fn active() -> bool {
    PENDING.with_borrow(Option::is_some)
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

fn run(path: PathBuf, text: String, formats: Formats) -> Option<Vec<u8>> {
    let html = fragment(&formats.html).unwrap_or("");
    let mut child = Command::new(path)
        .arg(std::process::id().to_string())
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
            let _ = tx.send(run(path, text, formats));
        })
        .is_err()
    {
        KillTimer(h, TIMER);
        return false;
    }
    PENDING.replace(Some(rx));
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
    if !super::active() {
        return true;
    }
    ShowWindow(h, SW_SHOW);
    SetForegroundWindow(h);
    SetFocus(search::edit());
    match message {
        Some(Ok(Some(data))) if data.is_empty() => {}
        Some(Ok(Some(data))) => {
            if let Err(error) = apply(h, &data) {
                update(h, |d| d.status = error);
            }
        }
        _ => draft::begin_plain(h),
    }
    true
}

unsafe fn apply(h: HWND, data: &[u8]) -> Result<(), &'static str> {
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
    let seq = GetClipboardSequenceNumber();
    match action {
        "paste" => paste_full(h, item, &formats, seq),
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
fn rich_editor_unicode_roundtrip() {
    let html = "<h1>报告</h1><table><tr><td>示例😀</td></tr></table>";
    let formats = formatted(html);
    assert_eq!(fragment(&formats.html), Some(html));
    assert!(fragment(b"<script>").is_none());
}
