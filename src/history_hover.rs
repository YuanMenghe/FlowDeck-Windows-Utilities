use super::*;

const TIMER: usize = 64;
thread_local! {
    static ITEM: Cell<Option<u64>> = const { Cell::new(None) };
    static EDIT: Cell<HWND> = const { Cell::new(null_mut()) };
    static TRACKING: Cell<bool> = const { Cell::new(false) };
}

pub(super) fn item() -> Option<u64> {
    ITEM.get()
}

pub(crate) fn edit() -> HWND {
    EDIT.get()
}

unsafe fn repaint(h: HWND) {
    DATA.with_borrow_mut(|d| d.dirty = true);
    InvalidateRect(h, null(), 0);
}

unsafe fn hide_text() {
    let edit = EDIT.get();
    if IsWindow(edit) != 0 {
        if active() && GetFocus() == edit {
            SetFocus(search::edit());
        }
        ShowWindow(edit, SW_HIDE);
        SetWindowTextW(edit, windows_sys::w!(""));
    }
}

pub(super) unsafe fn clear(h: HWND) {
    if TRACKING.replace(false) && !h.is_null() {
        KillTimer(h, TIMER);
    }
    if ITEM.replace(None).is_some() {
        hide_text();
        if !h.is_null() {
            repaint(h);
        }
    }
}

pub(super) unsafe fn watch(h: HWND, x: i32, y: i32) {
    if !draft::active() && !TRACKING.get() && row_at(x, y).is_some() {
        TRACKING.set(SetTimer(h, TIMER, 140, None) != 0);
    }
}

unsafe fn show_text(h: HWND, text: String) {
    let mut edit = EDIT.get();
    if IsWindow(edit) == 0 || GetParent(edit) != h {
        edit = CreateWindowExW(
            0,
            windows_sys::w!("EDIT"),
            null(),
            WS_CHILD | WS_VSCROLL | (ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL) as u32,
            0,
            0,
            0,
            0,
            h,
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        if edit.is_null() {
            return;
        }
        EDIT.set(edit);
    }
    let text: Vec<u16> = text
        .replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n")
        .replace('\0', "␀")
        .encode_utf16()
        .chain([0])
        .collect();
    if !search::load_multiline(edit, &text, text.len()) {
        SetWindowTextW(edit, windows_sys::w!("无法读取完整文字"));
    }
    layout(h);
    ShowWindow(edit, SW_SHOWNOACTIVATE);
}

pub(crate) unsafe fn layout(h: HWND) {
    let edit = EDIT.get();
    if IsWindow(edit) == 0 || GetParent(edit) != h {
        return;
    }
    let font = SendMessageW(search::edit(), WM_GETFONT, 0, 0);
    SendMessageW(edit, WM_SETFONT, font as usize, 0);
    let dpi = popup::dpi(h);
    let x = view::px(260, dpi);
    let y = view::px(132, dpi);
    SetWindowPos(
        edit,
        null_mut(),
        x,
        y,
        view::px(432, dpi) - x,
        view::px(257, dpi) - y,
        SWP_NOZORDER | SWP_NOACTIVATE,
    );
}

pub(super) unsafe fn timer(h: HWND, timer: usize) -> bool {
    if timer != TIMER {
        return false;
    }
    let mut point = zeroed();
    if !active()
        || draft::active()
        || DRAG.get().is_some()
        || GetCursorPos(&mut point) == 0
        || GetAncestor(WindowFromPoint(point), GA_ROOT) != h
        || ScreenToClient(h, &mut point) == 0
    {
        clear(h);
        return true;
    }
    let dpi = popup::dpi(h);
    let x = view::logical(point.x, dpi);
    let y = view::logical(point.y, dpi);
    show_at(h, x, y);
    true
}

pub(super) unsafe fn show_at(h: HWND, x: i32, y: i32) {
    if (238..442).contains(&x)
        && (101..267).contains(&y)
        && DATA.with_borrow(|d| d.hover_index().is_some())
    {
        return; // Let the pointer enter the preview to scroll long text.
    }
    let Some(row) = row_at(x, y) else {
        clear(h);
        return;
    };
    let id = DATA.with_borrow(|d| {
        d.ids
            .get(d.pos / ROWS_PER_PAGE * ROWS_PER_PAGE + row)
            .copied()
    });
    let Some(id) = id else {
        clear(h);
        return;
    };
    if ITEM.replace(Some(id)) != Some(id) {
        hide_text();
        let text = DATA.with_borrow(|d| {
            let db = d.db.as_ref()?;
            if db
                .entries
                .iter()
                .find(|entry| entry.id == id)?
                .dims
                .is_some()
            {
                return None;
            }
            match db.read(id) {
                Ok(Content::Text(text)) => Some(text),
                _ => None,
            }
        });
        if let Some(text) = text {
            show_text(h, text);
        }
        repaint(h);
    }
}
