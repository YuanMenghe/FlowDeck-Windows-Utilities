//! Text drafts only replace a history record on explicit save.
use super::*;

thread_local! {
    static EDITOR: Cell<HWND> = const { Cell::new(null_mut()) };
    static ORIGINAL: RefCell<String> = const { RefCell::new(String::new()) };
    static SOURCE: Cell<Option<u64>> = const { Cell::new(None) };
}
const HELP: &str = "纯文本保存将移除格式";

pub fn active() -> bool {
    !EDITOR.get().is_null()
}

pub fn editor() -> HWND {
    EDITOR.get()
}

fn windows_lines(s: &str) -> String {
    s.replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n")
}

pub unsafe fn resize(d: u32, font: HFONT) {
    let e = EDITOR.get();
    if e.is_null() {
        return;
    }
    SendMessageW(e, WM_SETFONT, font as usize, 1);
    let px = |v| view::px(v, d);
    MoveWindow(e, px(26), px(62), px(406), px(252), 1);
}

pub unsafe fn begin(h: HWND) {
    if active() || rich_editor::active() {
        return;
    }
    super::hover::clear(h);
    if GetKeyState(VK_SHIFT as i32) < 0 {
        begin_plain(h);
        return;
    }
    if let Ok((Content::Text(text), formats)) = DATA.with_borrow(|d| d.paste_selection(false)) {
        if rich_editor::begin(h, text, formats) {
            return;
        }
    }
    begin_plain(h);
}

pub(super) unsafe fn begin_plain(h: HWND) {
    if active() {
        return;
    }
    let Some(Content::Text(text)) = DATA.with_borrow(|d| d.db.as_ref()?.read(d.id()?).ok()) else {
        return;
    };
    super::hover::clear(h);
    let text = windows_lines(&text);
    let value: Vec<_> = text.encode_utf16().chain([0]).collect();
    let e = CreateWindowExW(
        0,
        windows_sys::w!("EDIT"),
        windows_sys::w!(""),
        WS_CHILD | WS_VSCROLL | (ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN) as u32,
        0,
        0,
        1,
        1,
        h,
        null_mut(),
        GetModuleHandleW(null()),
        null(),
    );
    if !search::load_multiline(e, &value, 8 << 20) || !search::watch_editor(e) {
        if !e.is_null() {
            DestroyWindow(e);
        }
        update(h, |d| d.status = "无法完整载入文字");
        return;
    }
    ORIGINAL.replace(text);
    SOURCE.set(DATA.with_borrow(|d| d.id()));
    EDITOR.set(e);
    let search = search::edit();
    ShowWindow(search, SW_HIDE);
    resize(
        popup::dpi(h),
        SendMessageW(search, WM_GETFONT, 0, 0) as HFONT,
    );
    ShowWindow(e, SW_SHOW);
    SetFocus(e);
    update(h, |d| d.status = HELP);
}

pub unsafe fn finish() {
    let e = EDITOR.replace(null_mut());
    if !e.is_null() {
        ORIGINAL.take();
        SOURCE.take();
        DestroyWindow(e);
        ShowWindow(search::edit(), SW_SHOWNA);
    }
}

unsafe fn cancel(h: HWND) {
    finish();
    SetFocus(search::edit());
    update(h, |d| d.status = "双击或 Enter 粘贴");
}

unsafe fn read() -> Option<String> {
    let e = EDITOR.get();
    let len = GetWindowTextLengthW(e);
    let mut buf = vec![0; len as usize + 1];
    let n = GetWindowTextW(e, buf.as_mut_ptr(), len + 1);
    if n != len {
        return None;
    }
    String::from_utf16(&buf[..n as usize]).ok()
}

/// Capture the visible edit, never the stored entry behind it.
pub unsafe fn for_collection() -> Result<Content, &'static str> {
    let value = read().ok_or("无法读取编辑中的文字，请重新选择。")?;
    if value.trim().is_empty() {
        return Err("编辑框为空，请先填写要收藏的文字。");
    }
    if value.len() > 1024 * 1024 {
        return Err("收藏正文超过 1 MB，请先精简文字。");
    }
    Ok(Content::Text(value))
}

unsafe fn clean(h: HWND, op: i32) {
    let Some(text) = read() else {
        update(h, |d| d.status = "读取文字失败");
        return;
    };
    let result = match op {
        0 => text
            .split("\r\n")
            .map(str::trim)
            .collect::<Vec<_>>()
            .join("\r\n"),
        1 => text
            .split("\r\n")
            .filter(|s| !s.trim().is_empty())
            .collect::<Vec<_>>()
            .join("\r\n"),
        2 => text
            .split("\r\n")
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()
            .join(" "),
        _ => ORIGINAL.with_borrow(Clone::clone),
    };
    let value: Vec<_> = result.encode_utf16().chain([0]).collect();
    let e = EDITOR.get();
    SendMessageW(e, 0xb1, 0, -1); // EM_SETSEL
    SendMessageW(e, 0xc2, 1, value.as_ptr() as isize); // EM_REPLACESEL with undo
    SendMessageW(e, 0xb1, 0, 0);
    SendMessageW(e, 0xb7, 0, 0);
    SetFocus(e);
    update(h, |d| d.status = HELP);
}

pub(super) fn replace(
    h: HWND,
    id: Option<u64>,
    text: String,
    formats: crate::store::rich::Formats,
) -> Result<(), &'static str> {
    let id = id.ok_or("原记录已失效")?;
    let saved = DATA.with_borrow_mut(|d| {
        let db = d.db.as_mut().ok_or("历史库不可用")?;
        if !db.entries.iter().any(|e| e.id == id) {
            return Err("原记录已移除，未替换");
        }
        db.replace_text(id, text, formats)
            .map_err(|_| "未保存，请检查容量或存储")
    })?;
    update(h, |d| {
        d.rebuild(Some(saved));
        if d.id() == Some(saved) {
            d.choose(d.pos);
            d.status = "已替换原记录";
        } else {
            d.status = "已保存，不匹配当前搜索";
        }
    });
    Ok(())
}

unsafe fn save(h: HWND) {
    let result = match read() {
        Some(text) if !text.trim().is_empty() => replace(h, SOURCE.get(), text, Default::default()),
        _ => Err("请输入有效文字"),
    };
    match result {
        Ok(()) => {
            finish();
            SetFocus(search::edit());
        }
        Err(error) => update(h, |d| d.status = error),
    }
}

unsafe fn submit(h: HWND) {
    let seq = GetClipboardSequenceNumber();
    match read() {
        Some(s) if !s.trim().is_empty() => paste_item(h, Content::Text(s), seq),
        _ => update(h, |d| d.status = "请输入有效文字"),
    }
}

pub unsafe fn key(h: HWND, m: &MSG, ctrl: bool) -> bool {
    match m.wParam as u16 {
        VK_ESCAPE => {
            if m.lParam & (1 << 30) == 0 {
                cancel(h)
            }
        }
        VK_F8 => {
            if m.lParam & (1 << 30) == 0 {
                submit(h)
            }
        }
        83 if ctrl => {
            if m.lParam & (1 << 30) == 0 {
                save(h)
            }
        }
        65 if ctrl => {
            SendMessageW(EDITOR.get(), 0xb1, 0, -1);
        }
        _ => return false,
    }
    true
}

pub unsafe fn pointer(h: HWND, x: i32, y: i32) {
    if (334..366).contains(&y) && (16..442).contains(&x) && (x - 16) % 108 < 102 {
        clean(h, (x - 16) / 108);
    } else if (386..424).contains(&y) {
        match x {
            16..128 => cancel(h),
            136..268 => save(h),
            276..442 => submit(h),
            _ => {}
        }
    }
}

#[test]
fn temporary_editor_preserves_store() -> std::io::Result<()> {
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-draft-{}-{:?}",
        std::process::id(),
        std::thread::current().id()
    ));
    std::fs::create_dir(&dir)?;
    let mut db = Store::open(dir.clone())?;
    let original = || Content::Text("  甲 😀 \n \n  B  C \n".into());
    db.insert(original())?;
    DATA.with_borrow_mut(|d| {
        d.db = Some(db);
        d.rebuild(None);
    });
    unsafe {
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            458,
            440,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!h.is_null());
        search::create(h);
        OPEN.set(true);
        DATA.with_borrow_mut(|d| d.choose(0));
        assert!(super::key(h, VK_F2, false));
        assert!(active());
        assert_eq!(read().unwrap(), "  甲 😀 \r\n \r\n  B  C \r\n");
        pointer(h, 40, 350);
        assert_eq!(read().unwrap(), "甲 😀\r\n\r\nB  C\r\n");
        pointer(h, 135, 350);
        assert_eq!(read().unwrap(), "甲 😀\r\nB  C");
        pointer(h, 250, 350);
        assert_eq!(read().unwrap(), "甲 😀 B  C");
        pointer(h, 360, 350);
        assert_eq!(read().unwrap(), "  甲 😀 \r\n \r\n  B  C \r\n");
        SetWindowTextW(EDITOR.get(), windows_sys::w!("自定义文字"));
        assert_eq!(read().unwrap(), "自定义文字");
        let (mode, source, content) =
            crate::notes::collection_request(None, true, true, h).unwrap();
        assert_eq!((mode, source), ("collect", "history"));
        assert_eq!(content, Content::Text("自定义文字".into()));
        SetWindowTextW(EDITOR.get(), windows_sys::w!("  "));
        assert!(crate::notes::collection_request(None, true, true, h).is_err());
        let large: Vec<_> = "甲".repeat(350000).encode_utf16().chain([0]).collect();
        assert_ne!(SetWindowTextW(EDITOR.get(), large.as_ptr()), 0);
        assert!(crate::notes::collection_request(None, true, true, h)
            .unwrap_err()
            .contains("1 MB"));
        assert_eq!(super::selected_content(), Some(original()));
        pointer(h, 65, 400);
        assert!(!active());
        assert_eq!(
            crate::notes::collection_request(None, true, true, h).unwrap(),
            ("quick", "history", original())
        );
        begin(h);
        assert_eq!(read().unwrap(), "  甲 😀 \r\n \r\n  B  C \r\n");
        SetWindowTextW(EDITOR.get(), windows_sys::w!("  "));
        pointer(h, 165, 400);
        assert!(active());
        SetWindowTextW(EDITOR.get(), windows_sys::w!("保存的文字"));
        pointer(h, 165, 400);
        assert!(!active());
        assert_eq!(
            super::selected_content(),
            Some(Content::Text("保存的文字".into()))
        );
        begin_plain(h);
        SetWindowTextW(EDITOR.get(), windows_sys::w!("放弃"));
        hide();
        assert!(!active());
        assert!(ORIGINAL.with_borrow(String::is_empty));
        search::destroy();
        DestroyWindow(h);
    }
    DATA.replace(History::default());
    let db = Store::open(dir.clone())?;
    assert_eq!(db.entries.len(), 1);
    assert_eq!(
        db.read(db.entries[0].id)?,
        Content::Text("保存的文字".into())
    );
    drop(db);
    std::fs::remove_dir_all(dir)
}
