//! A separate native text control per result. No OCR text in window titles or files.
use super::*;

const EDIT: i32 = 101;
const COPY: i32 = 102;
const CLOSE: i32 = 103;
const MERGE: i32 = 104;
const UNDO: i32 = 105;

unsafe fn text(e: HWND) -> Option<String> {
    let len = GetWindowTextLengthW(e);
    let mut data = vec![0u16; len as usize + 1];
    if len == 0 || GetWindowTextW(e, data.as_mut_ptr(), len + 1) != len {
        return None;
    }
    let (mut a, mut b) = (0u32, 0u32);
    SendMessageW(
        e,
        0xb0,
        &mut a as *mut u32 as usize,
        &mut b as *mut u32 as isize,
    );
    let slice = if a < b {
        data.get(a as usize..b as usize)?
    } else {
        &data[..len as usize]
    };
    String::from_utf16(slice).ok()
}

unsafe fn resize(h: HWND, dpi: u32) {
    let e = GetDlgItem(h, EDIT);
    if e.is_null() {
        return;
    }
    let px = |n| view::px(n, dpi);
    let mut r = zeroed();
    GetClientRect(h, &mut r);
    let compact = r.right < px(438);
    let y = (r.bottom - px(if compact { 90 } else { 48 })).max(px(24));
    MoveWindow(e, px(12), px(12), (r.right - px(24)).max(1), y - px(22), 1);
    let width = (r.right - px(24)).max(4);
    for (i, id) in [MERGE, UNDO, COPY, CLOSE].into_iter().enumerate() {
        let row = if compact { i / 2 } else { 0 };
        let col = if compact { i % 2 } else { i };
        let edges: &[i32] = if compact {
            &[0, 58, 100]
        } else {
            &[0, 25, 43, 78, 100]
        };
        let left = width * edges[col] / 100;
        let right = width * edges[col + 1] / 100;
        MoveWindow(
            GetDlgItem(h, id),
            px(12) + left,
            y + row as i32 * px(42),
            (right - left - px(4)).max(1),
            px(36),
            1,
        );
    }
}

unsafe fn font(h: HWND, dpi: u32) {
    let f = CreateFontW(
        -view::px(15, dpi),
        0,
        0,
        0,
        400,
        0,
        0,
        0,
        1,
        0,
        0,
        5,
        0,
        w!("Microsoft YaHei UI"),
    );
    if f.is_null() {
        return;
    }
    let old = SetWindowLongPtrW(h, GWLP_USERDATA, f as isize);
    for id in [EDIT, COPY, CLOSE, MERGE, UNDO] {
        SendMessageW(GetDlgItem(h, id), WM_SETFONT, f as usize, 1);
    }
    if old != 0 {
        DeleteObject(old as HGDIOBJ);
    }
}

unsafe extern "system" fn input(
    e: HWND,
    m: u32,
    w: usize,
    l: isize,
    _id: usize,
    _ctx: usize,
) -> isize {
    if m == WM_CHAR {
        match w {
            1 => {
                SendMessageW(e, 0xb1, 0, -1);
                return 0;
            }
            27 => {
                PostMessageW(GetParent(e), WM_CLOSE, 0, 0);
                return 0;
            }
            _ => {}
        }
    }
    DefSubclassProc(e, m, w, l)
}

unsafe extern "system" fn proc(h: HWND, m: u32, w: usize, l: isize) -> isize {
    match m {
        WM_SIZE => resize(h, GetDpiForWindow(h).max(96)),
        WM_DPICHANGED if l != 0 => {
            let pos = *(l as *const RECT);
            let dpi = w as u16 as u32;
            font(h, dpi);
            SetWindowPos(
                h,
                null_mut(),
                pos.left,
                pos.top,
                pos.right - pos.left,
                pos.bottom - pos.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
            resize(h, dpi);
        }
        WM_SETFOCUS => {
            SetFocus(GetDlgItem(h, EDIT));
        }
        WM_COMMAND if w == CLOSE as usize => {
            DestroyWindow(h);
        }
        WM_COMMAND if w == MERGE as usize => {
            let e = GetDlgItem(h, EDIT);
            if let Some(current) = text(e) {
                let joined = lines::merge(&current);
                if joined != current {
                    let mut a = 0u32;
                    let mut b = 0u32;
                    SendMessageW(
                        e,
                        0xb0,
                        &mut a as *mut u32 as usize,
                        &mut b as *mut u32 as isize,
                    );
                    let selected = a != b;
                    if !selected {
                        a = 0;
                        SendMessageW(e, 0xb1, 0, -1);
                    }
                    let value: Vec<_> = joined.encode_utf16().chain([0]).collect();
                    SendMessageW(e, 0xc2, 1, value.as_ptr() as isize);
                    let end = if selected {
                        a as usize + value.len() - 1
                    } else {
                        0
                    };
                    SendMessageW(e, 0xb1, a as usize, end as isize);
                    SendMessageW(e, 0xb7, 0, 0);
                }
            }
            SetFocus(e);
        }
        WM_COMMAND if w == UNDO as usize => {
            let e = GetDlgItem(h, EDIT);
            SendMessageW(e, WM_UNDO, 0, 0);
            SetFocus(e);
        }
        WM_COMMAND if w == COPY as usize => {
            let Some(s) = text(GetDlgItem(h, EDIT)) else {
                MessageBoxW(h, w!("请先输入或选中文字。"), w!("识别文字"), MB_OK);
                return 0;
            };
            let owner = crate::WIN.get();
            let item = store::Content::Text(s);
            match clipio::write(owner, &item) {
                Ok(()) => {
                    history::record_own(owner, item);
                    DestroyWindow(h);
                }
                Err(err) => {
                    let msg: Vec<_> = err.encode_utf16().chain([0]).collect();
                    MessageBoxW(h, msg.as_ptr(), w!("复制失败"), MB_ICONWARNING);
                }
            }
        }
        WM_NCDESTROY => {
            let old = SetWindowLongPtrW(h, GWLP_USERDATA, 0);
            if old != 0 {
                DeleteObject(old as HGDIOBJ);
            }
            return DefWindowProcW(h, m, w, l);
        }
        _ => return DefWindowProcW(h, m, w, l),
    }
    0
}

pub(super) unsafe fn open(s: &str, show: bool) -> Option<HWND> {
    let instance = GetModuleHandleW(null());
    let name = w!("FlowDeckOcrReview");
    let mut class: WNDCLASSW = zeroed();
    class.hInstance = instance;
    class.lpfnWndProc = Some(proc);
    class.lpszClassName = name;
    class.hCursor = LoadCursorW(null_mut(), IDC_ARROW);
    class.hbrBackground = GetStockObject(WHITE_BRUSH);
    if RegisterClassW(&class) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
        return None;
    }
    let mut mouse = zeroed();
    GetCursorPos(&mut mouse);
    let monitor = MonitorFromPoint(mouse, MONITOR_DEFAULTTONEAREST);
    let mut info: MONITORINFO = zeroed();
    info.cbSize = size_of::<MONITORINFO>() as _;
    if GetMonitorInfoW(monitor, &mut info) == 0 {
        return None;
    }
    let r = info.rcWork;
    let (mut d, mut y) = (96, 96);
    GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut d, &mut y);
    let width = view::px(520, d).min(r.right - r.left);
    let height = view::px(360, d).min(r.bottom - r.top);
    let h = CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
        name,
        w!("FlowDeck · 识别文字    可直接校对，选中文字后按 Ctrl+C"),
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
        r.left + (r.right - r.left - width) / 2,
        r.top + (r.bottom - r.top - height) / 2,
        width,
        height,
        null_mut(),
        null_mut(),
        instance,
        null(),
    );
    if h.is_null() {
        return None;
    }
    let child = |kind, caption, style, id: i32| {
        CreateWindowExW(
            0,
            kind,
            caption,
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | style,
            0,
            0,
            1,
            1,
            h,
            id as usize as HMENU,
            instance,
            null(),
        )
    };
    let data: Vec<_> = s
        .replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n")
        .encode_utf16()
        .chain([0])
        .collect();
    let e = child(
        w!("EDIT"),
        w!(""),
        WS_VSCROLL | (ES_AUTOVSCROLL | ES_MULTILINE | ES_WANTRETURN) as u32,
        EDIT,
    );
    if !search::load_multiline(e, &data, 4 << 20)
        || SetWindowSubclass(e, Some(input), 1, 0) == 0
        || child(w!("BUTTON"), w!("复制选区或全文"), 0, COPY).is_null()
        || child(w!("BUTTON"), w!("合并断行"), 0, MERGE).is_null()
        || child(w!("BUTTON"), w!("撤销"), 0, UNDO).is_null()
        || child(w!("BUTTON"), w!("关闭  Esc"), 0, CLOSE).is_null()
    {
        DestroyWindow(h);
        return None;
    }
    font(h, d);
    resize(h, d);
    if show {
        ShowWindow(h, SW_SHOW);
        SetForegroundWindow(h);
        SetFocus(e);
    }
    Some(h)
}

#[test]
fn selection_merge_and_undo() {
    unsafe {
        let original = "第一\r\n段落\r\n\r\nlast\r\nline";
        let h = open(original, false).unwrap();
        let e = GetDlgItem(h, EDIT);
        SendMessageW(e, 0xb1, 0, 6);
        SendMessageW(h, WM_COMMAND, MERGE as usize, 0);
        assert_eq!(text(e).unwrap(), "第一段落");
        SendMessageW(e, 0xb1, 0, 0);
        assert_eq!(text(e).unwrap(), "第一段落\r\n\r\nlast\r\nline");
        SendMessageW(h, WM_COMMAND, UNDO as usize, 0);
        SendMessageW(e, 0xb1, 0, 0);
        assert_eq!(text(e).unwrap(), original);
        SendMessageW(h, WM_COMMAND, MERGE as usize, 0);
        assert_eq!(text(e).unwrap(), "第一段落\r\n\r\nlast line");
        DestroyWindow(h);
    }
}

#[test]
fn editable_result() {
    unsafe {
        let s = "长文本".repeat(30000) + "\n校对😀";
        let h = open(&s, false).unwrap();
        let e = GetDlgItem(h, EDIT);
        assert_eq!(text(e).unwrap(), s.replace('\n', "\r\n"));
        SendMessageW(e, 0xb1, 90002, 90006);
        assert_eq!(text(e).unwrap(), "校对😀");
        SendMessageW(e, 0xc2, 1, w!("已改") as isize);
        assert!(text(e).unwrap().ends_with("已改"));
        DestroyWindow(h);
    }
}
