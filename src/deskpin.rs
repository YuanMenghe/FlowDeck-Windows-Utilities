use super::*;
use windows_sys::w;
pub const TIMER: usize = 94;
thread_local! {
 static BADGES:RefCell<Vec<(HWND,HWND)>>=const{RefCell::new(Vec::new())};
 static PICK:Cell<HWND>=const{Cell::new(null_mut())};
}
#[cfg(test)]
pub(super) fn badge_for(target: HWND) -> Option<HWND> {
    BADGES.with_borrow(|badges| badges.iter().find(|p| p.0 == target).map(|p| p.1))
}

pub unsafe fn toggle(h: HWND, t: HWND) -> bool {
    let mut pid = 0;
    GetWindowThreadProcessId(t, &mut pid);
    let mut pins = STATE.with_borrow_mut(|s| std::mem::take(&mut s.pins));
    let mut buf = [0u16; 128];
    let len = GetClassNameW(t, buf.as_mut_ptr(), 128);
    let class = String::from_utf16_lossy(&buf[..len as usize]);
    let ok = pid != 0
        && pid != std::process::id()
        && !matches!(
            class.as_str(),
            "WorkerW" | "Progman" | "Shell_TrayWnd" | "Shell_SecondaryTrayWnd" | "#32768"
        )
        && actions::pin(t, &mut pins);
    STATE.with_borrow_mut(|s| s.pins = pins);
    if ok {
        SetTimer(h, TIMER, 250, None);
        sync(h);
    }
    ok
}
unsafe fn toggle_one(t: HWND) {
    let h = WIN.get();
    if !toggle(h, t) {
        MessageBoxW(
            h,
            w!("无法更改该窗口。请选择普通应用窗口，已由其他程序置顶的窗口会保持原状。"),
            w!("FlowDeck · 置顶"),
            MB_OK | MB_ICONINFORMATION,
        );
    }
}
unsafe extern "system" fn proc(h: HWND, m: u32, w: usize, l: isize) -> isize {
    let picker = PICK.get() == h;
    match m {
        WM_SETCURSOR => {
            SetCursor(LoadCursorW(
                null_mut(),
                if picker { IDC_CROSS } else { IDC_HAND },
            ));
            return 1;
        }
        WM_LBUTTONUP if picker => {
            // Use the release event, even when the cursor moved while queued.
            let mut pt = POINT {
                x: l as i16 as i32,
                y: (l >> 16) as i16 as i32,
            };
            let mapped = ClientToScreen(h, &mut pt) != 0;
            PICK.set(null_mut());
            DestroyWindow(h);
            if !mapped {
                sync(WIN.get());
                return 0;
            }
            let target = GetAncestor(WindowFromPoint(pt), GA_ROOT);
            let real = BADGES.with_borrow(|v| {
                v.iter()
                    .find(|(_, b)| *b == target)
                    .map(|p| p.0)
                    .unwrap_or(target)
            });
            toggle_one(real);
            return 0;
        }
        WM_LBUTTONUP if !picker => {
            let target = BADGES.with_borrow(|v| v.iter().find(|(_, b)| *b == h).map(|p| p.0));
            if let Some(t) = target {
                toggle_one(t)
            }
            return 0;
        }
        WM_RBUTTONDOWN | WM_CANCELMODE | WM_CLOSE if picker => {
            PICK.set(null_mut());
            DestroyWindow(h);
            return 0;
        }
        WM_KEYDOWN if picker && w == VK_ESCAPE as usize => {
            PICK.set(null_mut());
            DestroyWindow(h);
            return 0;
        }
        WM_ACTIVATE if picker && w as u16 == 0 => {
            PostMessageW(h, WM_CLOSE, 0, 0);
            return 0;
        }
        WM_PAINT => {
            let mut ps = zeroed();
            let dc = BeginPaint(h, &mut ps);
            let mut rect = zeroed();
            GetClientRect(h, &mut rect);
            FillRect(dc, &rect, GetStockObject(WHITE_BRUSH) as HBRUSH);
            if !picker {
                let ink = CreateSolidBrush(0x007263d8);
                let old = SelectObject(dc, ink);
                let pen = SelectObject(dc, GetStockObject(NULL_PEN));
                let points = [
                    (6, 3),
                    (16, 3),
                    (14, 6),
                    (14, 10),
                    (18, 13),
                    (12, 13),
                    (11, 20),
                    (10, 13),
                    (4, 13),
                    (8, 10),
                    (8, 6),
                ]
                .map(|(x, y)| POINT {
                    x: x * rect.right / 22,
                    y: y * rect.bottom / 22,
                });
                Polygon(dc, points.as_ptr(), points.len() as i32);
                SelectObject(dc, pen);
                SelectObject(dc, old);
                DeleteObject(ink);
            }
            EndPaint(h, &ps);
            return 0;
        }
        _ => {}
    }
    DefWindowProcW(h, m, w, l)
}
unsafe fn create(pick: bool) -> HWND {
    let class = w!("FlowDeck.WindowPins");
    let instance = GetModuleHandleW(null());
    let mut wc: WNDCLASSW = zeroed();
    wc.hInstance = instance;
    wc.lpszClassName = class;
    wc.lpfnWndProc = Some(proc);
    RegisterClassW(&wc);
    CreateWindowExW(
        WS_EX_TOOLWINDOW
            | WS_EX_TOPMOST
            | if pick {
                WS_EX_LAYERED
            } else {
                WS_EX_NOACTIVATE
            },
        class,
        w!("FlowDeck"),
        WS_POPUP,
        0,
        0,
        22,
        22,
        null_mut(),
        null_mut(),
        instance,
        null(),
    )
}
pub unsafe fn choose(owner: HWND) {
    if !PICK.get().is_null() {
        return;
    }
    ShowWindow(owner, SW_HIDE);
    let p = create(true);
    if p.is_null() {
        return;
    }
    PICK.set(p);
    if SetLayeredWindowAttributes(p, 0, 12, LWA_ALPHA) == 0 {
        PICK.set(null_mut());
        DestroyWindow(p);
        return;
    }
    SetWindowPos(
        p,
        HWND_TOPMOST,
        GetSystemMetrics(SM_XVIRTUALSCREEN),
        GetSystemMetrics(SM_YVIRTUALSCREEN),
        GetSystemMetrics(SM_CXVIRTUALSCREEN),
        GetSystemMetrics(SM_CYVIRTUALSCREEN),
        SWP_SHOWWINDOW,
    );
    SetForegroundWindow(p);
    SetFocus(p);
    SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
}
// A newly shown foreign window can accept SetWindowPos without becoming topmost.
// Retry once on the next badge tick, only for a pending, still marked window.
pub(super) unsafe fn refresh_pin(t: HWND) -> bool {
    let mark = GetPropW(t, actions::MARK) as usize;
    if mark == 0 {
        return false;
    }
    let top = GetWindowLongW(t, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST != 0;
    if top {
        if mark != 1 {
            SetPropW(t, actions::MARK, 1usize as _);
        }
        return true;
    }
    if mark == 2 && SetPropW(t, actions::MARK, 3usize as _) != 0 {
        return true;
    }
    if mark == 3
        && IsWindowVisible(t) != 0
        && SetPropW(t, actions::MARK, 1usize as _) != 0
        // Repeating TOPMOST alone can keep the window in the ordinary band.
        // Reset only this unconfirmed request before reapplying it.
        && SetWindowPos(t,HWND_NOTOPMOST,0,0,0,0,SWP_NOACTIVATE|SWP_NOSIZE|SWP_NOMOVE|SWP_ASYNCWINDOWPOS)!=0
        && SetWindowPos(
            t,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOMOVE | SWP_ASYNCWINDOWPOS,
        ) != 0
    {
        return true;
    }
    RemovePropW(t, actions::MARK);
    false
}
pub unsafe fn sync(h: HWND) {
    let pins = STATE.with_borrow_mut(|s| {
        s.pins.retain(|&t| refresh_pin(t));
        s.pins.clone()
    });
    if pins.is_empty() {
        KillTimer(h, TIMER);
    }
    BADGES.with_borrow_mut(|v| {
        v.retain(|&(t, b)| {
            if pins.contains(&t) {
                true
            } else {
                DestroyWindow(b);
                false
            }
        });
        for t in pins {
            let b = if let Some(pair) = v.iter().find(|p| p.0 == t) {
                pair.1
            } else {
                let b = create(false);
                if b.is_null() {
                    continue;
                }
                v.push((t, b));
                b
            };
            let mut r = zeroed();
            if IsWindowVisible(t) == 0
                || IsIconic(t) != 0
                || GetWindowRect(t, &mut r) == 0
                || !PICK.get().is_null()
            {
                ShowWindow(b, SW_HIDE);
                continue;
            }
            let dpi = GetDpiForWindow(t).max(96) as i32;
            let size = 22 * dpi / 96;
            let x = (r.right - 174 * dpi / 96).max(r.left + size);
            let y = r.top + 6 * dpi / 96 + if IsZoomed(t) != 0 { 8 * dpi / 96 } else { 0 };
            let under = WindowFromPoint(POINT {
                x: x + size / 2,
                y: y + size / 2,
            });
            if under != b && GetAncestor(under, GA_ROOT) != t {
                ShowWindow(b, SW_HIDE);
                continue;
            }
            SetWindowPos(
                b,
                HWND_TOPMOST,
                x,
                y,
                size,
                size,
                SWP_SHOWWINDOW | SWP_NOACTIVATE,
            );
        }
    });
}
pub unsafe fn clear(h: HWND) {
    let p = PICK.replace(null_mut());
    if !p.is_null() {
        DestroyWindow(p);
    }
    let pins = STATE.with_borrow_mut(|s| std::mem::take(&mut s.pins));
    actions::restore(&pins);
    sync(h)
}
