//! The Win32 edit control owns caret, selection, scrolling and IME.
use super::*;
mod programs;
thread_local! {
 static EDIT:Cell<HWND>=const{Cell::new(null_mut())};
 static FONT:Cell<HFONT>=const{Cell::new(null_mut())};
 static RESULTS:RefCell<Option<Vec<&'static str>>>=const{RefCell::new(None)};
 static IME:Cell<bool>=const{Cell::new(false)};
}
pub fn edit() -> HWND {
    EDIT.get()
}
pub fn active() -> bool {
    RESULTS.with_borrow(Option::is_some)
}
pub fn results() -> Vec<&'static str> {
    RESULTS.with_borrow(|r| r.clone().unwrap_or_default())
}
pub fn item(page: usize, i: usize) -> Option<&'static str> {
    if i < 12 {
        return layout::item(i);
    }
    let i = i - 12;
    RESULTS.with_borrow(|r| match r {
        Some(v) => v.get(i).copied(),
        None => {
            if i < 16 && page < layout::count() {
                layout::item(12 + page * 16 + i)
            } else {
                None
            }
        }
    })
}
fn matches(query: &str) -> Option<Vec<&'static str>> {
    let q = query.trim().to_ascii_lowercase();
    if q.is_empty() {
        return None;
    }
    let mut found = Vec::new();
    for name in layout::entries() {
        let child = name == "PDF 工具"
            && native::PDF_COMMANDS
                .iter()
                .chain(native::PDF_EN.iter())
                .any(|s| s.to_ascii_lowercase().contains(&q));
        if (child
            || name.to_ascii_lowercase().contains(&q)
            || language::action(name).to_ascii_lowercase().contains(&q)
            || layout::display(name).0.to_ascii_lowercase().contains(&q))
            && !found.contains(&name)
        {
            found.push(name)
        }
    }
    Some(found)
}
#[test]
fn bilingual_action_lookup() {
    for en in [false, true] {
        language::test_english(en);
        for (query, id) in [
            ("SiYuan", "思源笔记"),
            ("置顶窗口", "置顶窗口"),
            ("BATCH RENAME", "批量重命名"),
            ("folder tree", "文件夹预览"),
            ("合并", "PDF 工具"),
            ("Split PDF", "PDF 工具"),
            ("known password", "PDF 工具"),
        ] {
            assert_eq!(matches(query).unwrap(), vec![id]);
        }
    }
    language::test_english(false);
}
pub unsafe fn refresh(parent: HWND) {
    let mut buf = [0u16; 129];
    let n = GetWindowTextW(edit(), buf.as_mut_ptr(), 129);
    let value = String::from_utf16_lossy(&buf[..n as usize]);
    if crate::history::active() {
        crate::history::filter(parent, value);
        return;
    }
    programs::clear_notice();
    RESULTS.replace(matches(&value));
    InvalidateRect(parent, null(), 0);
}
pub unsafe fn reset() {
    if !edit().is_null() {
        SetWindowTextW(edit(), windows_sys::w!(""));
    }
    IME.set(false);
    RESULTS.replace(None);
}
pub unsafe fn clear(h: HWND) {
    reset();
    SetFocus(h);
}
unsafe extern "system" fn input(
    h: HWND,
    msg: u32,
    w: usize,
    l: isize,
    _id: usize,
    _ctx: usize,
) -> isize {
    match msg {
        WM_IME_STARTCOMPOSITION => IME.set(true),
        WM_IME_ENDCOMPOSITION => IME.set(false),
        WM_MOUSEWHEEL if h == edit() => return SendMessageW(WIN.get(), msg, w, l),
        _ => {}
    }
    DefSubclassProc(h, msg, w, l)
}
/// Passing a long initial caption through CreateWindowExW can truncate it.
pub unsafe fn load_multiline(e: HWND, text: &[u16], capacity: usize) -> bool {
    if e.is_null() || text.last() != Some(&0) || text.len() - 1 > capacity {
        return false;
    }
    SendMessageW(e, 0xc5, capacity, 0);
    SetWindowTextW(e, text.as_ptr()) != 0 && GetWindowTextLengthW(e) as usize == text.len() - 1
}
pub unsafe fn watch_editor(e: HWND) -> bool {
    SetWindowSubclass(e, Some(input), 1, 0) != 0
}
pub unsafe fn create(parent: HWND) {
    let e = CreateWindowExW(
        0,
        windows_sys::w!("EDIT"),
        windows_sys::w!(""),
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL as u32,
        0,
        0,
        1,
        1,
        parent,
        null_mut(),
        GetModuleHandleW(null()),
        null(),
    );
    assert!(!e.is_null());
    EDIT.set(e);
    assert_ne!(SetWindowSubclass(e, Some(input), 1, 0), 0);
    SendMessageW(e, 0xc5, 128, 0); // EM_SETLIMITTEXT
    resize(GetDpiForWindow(parent).max(96));
}
pub unsafe fn resize(dpi: u32) {
    let e = edit();
    if e.is_null() {
        return;
    }
    let px = |n| view::px(n, dpi);
    let font = CreateFontW(
        -px(14),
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
        windows_sys::w!("Microsoft YaHei UI"),
    );
    if !font.is_null() {
        SendMessageW(e, WM_SETFONT, font as usize, 1);
        history::draft::resize(dpi, font);
        let old = FONT.replace(font);
        if !old.is_null() {
            DeleteObject(old);
        }
    }
    let (x, y, width) = edit_position();
    MoveWindow(e, px(x), px(y), px(width), px(20), 1);
}
pub fn edit_position() -> (i32, i32, i32) {
    if history::active() {
        (267, 64, 160)
    } else {
        (235, 14, 140)
    }
}
pub unsafe fn destroy() {
    let e = EDIT.replace(null_mut());
    if IsWindow(e) != 0 {
        SendMessageW(e, WM_SETFONT, 0, 0);
    }
    let f = FONT.replace(null_mut());
    if !f.is_null() {
        DeleteObject(f);
    }
}
pub unsafe fn keys(h: HWND, m: &MSG) -> bool {
    if m.message != WM_KEYDOWN || IME.get() {
        return false;
    }
    let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
    if history::draft::active() {
        return history::draft::key(h, m, ctrl);
    }
    if m.hwnd == edit() && ctrl && m.wParam as u16 == VK_RETURN && !history::active() {
        if m.lParam & (1 << 30) == 0 {
            let mut buf = [0u16; 129];
            let n = GetWindowTextW(edit(), buf.as_mut_ptr(), 129);
            native::everything(h, &String::from_utf16_lossy(&buf[..n as usize]));
        }
        return true;
    }
    // A held key must not dismiss the next layer after leaving the draft,
    // submit another paste, or confirm a destructive shortcut.
    if crate::history::active()
        && (m.lParam & (1 << 30)) != 0
        && (matches!(m.wParam as u16, VK_RETURN | VK_ESCAPE | VK_F3)
            || (ctrl && matches!(m.wParam as u16, VK_DELETE | 80)))
    {
        return true;
    }
    if ctrl && m.wParam == b'F' as usize {
        SetFocus(edit());
        SendMessageW(edit(), 0xb1, 0, -1);
        return true;
    }
    if crate::history::active() && crate::history::key(h, m.wParam as u16, ctrl) {
        return true;
    }
    if m.hwnd != edit() {
        return false;
    }
    match m.wParam as u16 {
        VK_ESCAPE => {
            if GetWindowTextLengthW(edit()) > 0 {
                clear(h)
            } else {
                ShowWindow(h, SW_HIDE);
            }
        }
        VK_RETURN => {
            if active() && !history::active() && m.lParam & (1 << 30) == 0 {
                if GetKeyState(VK_SHIFT as i32) < 0 || results().is_empty() {
                    let mut buf = [0u16; 129];
                    let n = GetWindowTextW(edit(), buf.as_mut_ptr(), 129);
                    programs::choose(h, &String::from_utf16_lossy(&buf[..n as usize]));
                } else if results().len() == 1 {
                    click(h, 12)
                }
            }
        }
        VK_TAB => {
            SetFocus(h);
        }
        65 if ctrl => {
            SendMessageW(edit(), 0xb1, 0, -1);
        }
        _ => return false,
    }
    true
}
#[test]
fn queries() {
    for query in [
        "历史", "剪贴", "截图", "批注", "贴图", "复制", "粘贴", "撤销", "重做", "剪切", "全选",
    ] {
        assert!(matches(query).unwrap().is_empty());
    }
    assert_eq!(matches("火星"), Some(vec![]));
    assert_eq!(matches(" "), None);
    for query in ["pdf", "合并", "拆分", "密码", "转为 PDF"] {
        assert_eq!(matches(query), Some(vec!["PDF 工具"]));
    }
    assert_eq!(matches("everything"), Some(vec!["Everything"]));
    for c in actions::FIXED
        .iter()
        .chain(LABELS.iter().flatten())
        .flat_map(|name| name.chars())
    {
        if c.is_whitespace() {
            continue;
        }
        assert!(matches(&c.to_string()).unwrap().len() <= 16);
    }
}
