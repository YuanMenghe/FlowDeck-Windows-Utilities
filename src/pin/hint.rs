//! One transient, non-activating hint for the pin button under the pointer.
use super::*;

#[derive(Clone, Copy)]
struct Hint {
    pin: HWND,
    action: Quick,
    window: HWND,
}

thread_local! {
    static HINT: Cell<Option<Hint>> = const { Cell::new(None) };
}

pub(super) const HOVER: u32 = 0x02a1; // WM_MOUSEHOVER

unsafe fn tracking(pin: HWND, flags: u32) -> bool {
    let mut event = TRACKMOUSEEVENT {
        cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
        dwFlags: flags,
        hwndTrack: pin,
        dwHoverTime: 380,
    };
    TrackMouseEvent(&mut event) != 0
}

pub(super) unsafe fn clear(pin: HWND) {
    if let Some(hint) = HINT.get().filter(|hint| hint.pin == pin) {
        HINT.set(None);
        InvalidateRect(pin, null(), 0);
        tracking(pin, TME_CANCEL | TME_HOVER);
        if !hint.window.is_null() {
            DestroyWindow(hint.window);
        }
    }
}

pub(super) unsafe fn watch(pin: HWND, action: Option<Quick>) {
    if let Some(hint) = HINT.get() {
        if hint.pin == pin && Some(hint.action) == action {
            return;
        }
        clear(hint.pin);
    }
    if let Some(action) = action {
        if tracking(pin, TME_HOVER) {
            HINT.set(Some(Hint {
                pin,
                action,
                window: null_mut(),
            }));
            InvalidateRect(pin, null(), 0);
        }
    }
}

pub(super) unsafe fn show(pin: HWND, action: Quick, rect: RECT) {
    let Some(mut hint) = HINT
        .get()
        .filter(|hint| hint.pin == pin && hint.action == action && hint.window.is_null())
    else {
        return;
    };
    let mut origin: POINT = zeroed();
    if ClientToScreen(pin, &mut origin) == 0 {
        return;
    }
    let anchor = RECT {
        left: origin.x + rect.left,
        right: origin.x + rect.right,
        top: origin.y + rect.top,
        bottom: origin.y + rect.bottom,
    };
    let Some(work) = work_area(anchor.left, anchor.top) else {
        return;
    };
    let dc = GetDC(pin);
    if dc.is_null() {
        return;
    }
    let display = MonitorFromPoint(
        POINT {
            x: anchor.left,
            y: anchor.top,
        },
        MONITOR_DEFAULTTONULL,
    );
    let dpi = badge_dpi(
        display,
        windows_sys::Win32::UI::HiDpi::GetDpiForWindow(pin).max(96) as i32,
    );
    let font = hint_font(dpi);
    let prior = if !font.is_null() {
        SelectObject(dc, font)
    } else {
        null_mut()
    };
    let mut text: RECT = zeroed();
    DrawTextW(
        dc,
        action.label(),
        -1,
        &mut text,
        DT_CALCRECT | DT_NOPREFIX | DT_SINGLELINE,
    );
    if !prior.is_null() {
        SelectObject(dc, prior);
    }
    if !font.is_null() {
        DeleteObject(font);
    }
    ReleaseDC(pin, dc);
    let width = (text.right + 14 * dpi / 96).min(work.right - work.left);
    let height = (text.bottom + 8 * dpi / 96).min(work.bottom - work.top);
    if width <= 0 || height <= 0 {
        return;
    }
    let (x, y) = place(anchor, work, width, height);
    let mut class: WNDCLASSW = zeroed();
    class.lpfnWndProc = Some(paint_window);
    class.lpszClassName = w!("FlowDeckPinHint");
    class.hInstance = GetModuleHandleW(null());
    if RegisterClassW(&class) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
        return;
    }
    let tip = CreateWindowExW(
        WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
        class.lpszClassName,
        action.label(),
        WS_POPUP,
        x,
        y,
        width,
        height,
        pin,
        null_mut(),
        class.hInstance,
        null(),
    );
    if tip.is_null() {
        return;
    }
    hint.window = tip;
    HINT.set(Some(hint));
    ShowWindow(tip, SW_SHOWNOACTIVATE);
}

unsafe fn hint_font(dpi: i32) -> HFONT {
    CreateFontW(
        -13 * dpi / 96,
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
    )
}

unsafe extern "system" fn paint_window(h: HWND, msg: u32, w: usize, l: isize) -> isize {
    match msg {
        WM_NCHITTEST => return HTTRANSPARENT as isize,
        WM_PAINT => {
            let mut paint: PAINTSTRUCT = zeroed();
            let dc = BeginPaint(h, &mut paint);
            let mut rect: RECT = zeroed();
            GetClientRect(h, &mut rect);
            let mut title = [0u16; 80];
            let len = GetWindowTextW(h, title.as_mut_ptr(), title.len() as i32);
            let dpi = windows_sys::Win32::UI::HiDpi::GetDpiForWindow(h).max(96) as i32;
            let font = hint_font(dpi);
            let saved = SaveDC(dc);
            if saved != 0 {
                SelectObject(dc, GetStockObject(DC_BRUSH));
                SetDCBrushColor(dc, 0xffffff);
                FillRect(dc, &rect, GetStockObject(DC_BRUSH));
                SetDCBrushColor(dc, crate::toolbar::EDGE);
                FrameRect(dc, &rect, GetStockObject(DC_BRUSH));
                if !font.is_null() {
                    SelectObject(dc, font);
                }
                SetBkMode(dc, TRANSPARENT as i32);
                SetTextColor(dc, crate::toolbar::INK);
                DrawTextW(
                    dc,
                    title.as_ptr(),
                    len,
                    &mut rect,
                    DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX,
                );
                RestoreDC(dc, saved);
            }
            if !font.is_null() {
                DeleteObject(font);
            }
            EndPaint(h, &paint);
        }
        _ => return DefWindowProcW(h, msg, w, l),
    }
    0
}

fn place(button: RECT, work: RECT, width: i32, height: i32) -> (i32, i32) {
    let below = button.bottom + 4;
    let y = if below + height <= work.bottom {
        below
    } else {
        button.top - height - 4
    };
    (
        button
            .left
            .clamp(work.left, (work.right - width).max(work.left)),
        y.clamp(work.top, (work.bottom - height).max(work.top)),
    )
}

#[cfg(test)]
pub(super) fn window() -> HWND {
    HINT.get().map_or(null_mut(), |hint| hint.window)
}

#[test]
fn hint_placement_at_monitor_edges() {
    let work = RECT {
        left: -600,
        top: 0,
        right: 0,
        bottom: 480,
    };
    assert_eq!(
        place(
            RECT {
                left: -18,
                top: 447,
                right: 0,
                bottom: 475
            },
            work,
            92,
            24
        ),
        (-92, 419)
    );
    assert_eq!(
        place(
            RECT {
                left: -600,
                top: 8,
                right: -572,
                bottom: 36
            },
            work,
            84,
            24
        ),
        (-600, 40)
    );
}
