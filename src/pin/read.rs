//! Select on the displayed pin, crop from the original, never sample the desktop.
use super::*;
#[cfg(test)]
#[path = "read_sample.rs"]
mod sample;

#[derive(Clone, Copy, Default)]
pub(super) struct Selection {
    cropping: bool,
    start: Option<(i32, i32)>,
    end: (i32, i32),
}

impl Selection {
    fn rect(self, r: RECT) -> Option<RECT> {
        let (x, y) = self.start?;
        let (u, v) = self.end;
        if r.right <= 0 || r.bottom <= 0 {
            return None;
        }
        let bounds = RECT {
            left: x.min(u).clamp(0, r.right),
            top: y.min(v).clamp(0, r.bottom),
            right: x.max(u).clamp(0, r.right),
            bottom: y.max(v).clamp(0, r.bottom),
        };
        (bounds.right > bounds.left && bounds.bottom > bounds.top).then_some(bounds)
    }
}

fn bounds(image: &Content, display: RECT, area: Option<Selection>) -> Option<(u32, u32, u32, u32)> {
    let Content::Image { width, height, .. } = image else {
        return None;
    };
    let (x, y, w, h) = if let Some(area) = area {
        let r = area.rect(display)?;
        // Round the near edge down and the far edge up to retain thin strokes.
        let span = |lo: i32, hi: i32, len: i32, n: u32| {
            let a = (lo as u64 * n as u64 / len as u64) as u32;
            let b = (hi as u64 * n as u64).div_ceil(len as u64) as u32;
            (a, b - a)
        };
        let (x, w) = span(r.left, r.right, display.right, *width);
        let (y, h) = span(r.top, r.bottom, display.bottom, *height);
        (x, y, w, h)
    } else {
        (0, 0, *width, *height)
    };
    Some((x, y, w, h))
}
fn crop(image: &Content, display: RECT, area: Option<Selection>) -> Option<(u32, u32, Vec<u8>)> {
    let Content::Image {
        width,
        height,
        bgra,
    } = image
    else {
        return None;
    };
    let (x, y, w, h) = bounds(image, display, area)?;
    Some((w, h, crate::ink::crop(bgra, *width, *height, x, y, w, h)?))
}
pub(super) unsafe fn begin_crop(h: HWND, p: &Pin) {
    begin(h, p);
    p.selection.set(Some(Selection {
        cropping: true,
        ..Default::default()
    }));
}

pub(super) unsafe fn begin(h: HWND, p: &Pin) {
    stop_drag(h, p);
    p.selection.set(Some(Selection::default()));
    SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
    InvalidateRect(h, null(), 0);
}

unsafe fn cancel(h: HWND, p: &Pin) {
    p.selection.set(None);
    stop_drag(h, p);
    InvalidateRect(h, null(), 0);
}

#[cfg(test)]
thread_local! {
    pub(super) static SAMPLE: RefCell<Option<(u32,u32,Vec<u8>,Destination)>>=const{RefCell::new(None)};
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Destination {
    Review,
    Clipboard,
}

pub(super) unsafe fn submit(h: HWND, p: &Pin, area: Option<Selection>) {
    recognize(h, p, area, Destination::Review);
}

pub(super) unsafe fn copy_all(h: HWND, p: &Pin) {
    recognize(h, p, None, Destination::Clipboard);
}

unsafe fn recognize(h: HWND, p: &Pin, area: Option<Selection>, destination: Destination) {
    let mut display = zeroed();
    GetClientRect(h, &mut display);
    cancel(h, p);
    if let Some((w, height, pixels)) = crop(&p.image, display, area) {
        #[cfg(test)]
        if crate::WIN.get().is_null() {
            SAMPLE.set(Some((w, height, pixels, destination)));
            return;
        }
        let owner = crate::WIN.get();
        match destination {
            Destination::Review => crate::ocr::start(owner, w, height, pixels, false),
            Destination::Clipboard => crate::ocr::start_copy(owner, w, height, pixels),
        }
    } else {
        MessageBoxW(
            h,
            w!("无法读取选区，请重新框选。"),
            w!("本机识字"),
            MB_ICONWARNING,
        );
    }
}

pub(super) unsafe fn paint(dc: HDC, r: RECT, s: Selection) {
    SetDCBrushColor(dc, 0xa98900);
    FrameRect(dc, &r, GetStockObject(DC_BRUSH));
    if let Some(mut area) = s.rect(r) {
        SetDCBrushColor(dc, 0xffffff);
        FrameRect(dc, &area, GetStockObject(DC_BRUSH));
        InflateRect(&mut area, -1, -1);
        SetDCBrushColor(dc, 0xe88228);
        FrameRect(dc, &area, GetStockObject(DC_BRUSH));
    } else if r.right >= 220 && r.bottom >= 36 {
        let mut hint = RECT {
            left: 4,
            top: 4,
            right: r.right.min(290) - 4,
            bottom: 30,
        };
        SetDCBrushColor(dc, 0x554026);
        FillRect(dc, &hint, GetStockObject(DC_BRUSH));
        SetBkMode(dc, TRANSPARENT as i32);
        SetTextColor(dc, 0xffffff);
        DrawTextW(
            dc,
            if s.cropping {
                w!("拖动裁剪 · 松开应用 · Esc 取消")
            } else {
                w!("拖动框选 · Enter 整图 · Esc 取消")
            },
            -1,
            &mut hint,
            DT_SINGLELINE | DT_CENTER | DT_VCENTER,
        );
    }
}

pub(super) unsafe fn handle(h: HWND, p: &Pin, msg: u32, w: usize, x: i32, y: i32) -> bool {
    let Some(mut state) = p.selection.get() else {
        return false;
    };
    match msg {
        WM_SETCURSOR => {
            SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
        }
        WM_LBUTTONDOWN | WM_LBUTTONDBLCLK => {
            state.start = Some((x, y));
            state.end = (x, y);
            p.selection.set(Some(state));
            SetCapture(h);
            InvalidateRect(h, null(), 0);
        }
        WM_MOUSEMOVE if state.start.is_some() => {
            state.end = (x, y);
            p.selection.set(Some(state));
            InvalidateRect(h, null(), 0);
        }
        WM_LBUTTONUP if state.start.is_some() => {
            state.end = (x, y);
            let mut r = zeroed();
            GetClientRect(h, &mut r);
            if state.cropping {
                cancel(h, p);
                if let Some(rect) = bounds(&p.image, r, Some(state)) {
                    transform::crop(h, p, rect);
                }
            } else if state.rect(r).is_some() {
                submit(h, p, Some(state));
            } else {
                cancel(h, p);
            }
        }
        WM_CAPTURECHANGED | WM_CANCELMODE | WM_RBUTTONUP => cancel(h, p),
        WM_ACTIVATE if w as u16 == 0 => {
            cancel(h, p);
            return false;
        }
        WM_KEYDOWN if w == VK_ESCAPE as usize => cancel(h, p),
        WM_KEYDOWN if w == VK_RETURN as usize && state.start.is_none() && !state.cropping => {
            submit(h, p, None)
        }
        WM_KEYDOWN | WM_MOUSEWHEEL | WM_MOUSEMOVE | WM_LBUTTONUP => {}
        _ => return false,
    }
    true
}

#[test]
fn quick_actions() {
    for dpi in [96, 120, 144, 168, 192, 288] {
        let px = |n| n * dpi / 96;
        let client = |w, h| RECT {
            left: 0,
            top: 0,
            right: px(w),
            bottom: px(h),
        };
        let actions = |w, h| {
            quick_layout(client(w, h), dpi)
                .map(|(action, _)| action)
                .collect::<Vec<_>>()
        };
        assert!(actions(34, 80).is_empty());
        assert_eq!(actions(60, 80), vec![Quick::More]);
        assert_eq!(actions(120, 45), PIN_TOOLS);
        assert_eq!(actions(400, 62), PIN_TOOLS);
        let exposed = visible_badge_area(
            client(400, 120),
            RECT {
                left: -px(240),
                top: 0,
                right: 0,
                bottom: px(200),
            },
            POINT {
                x: -px(160),
                y: -px(30),
            },
        );
        let mut right = exposed.right;
        for (_, r) in quick_layout(exposed, dpi) {
            assert!(r.left > exposed.left && r.right < right);
            assert!(r.top > exposed.top && r.bottom < exposed.bottom);
            right = r.left;
        }
    }
    unsafe {
        let crate::store::Content::Image { bgra, .. } = crate::history::experiment::art(152) else {
            unreachable!()
        };
        assert!(display(640, 360, bgra, -28000, -28000, 1., 255, false));
        let (h, p) = PINS.with_borrow(|m| {
            let (&k, v) = m.iter().next().unwrap();
            (k, v.clone())
        });
        let before = snapshot(h, &p).unwrap();
        let send = |msg, pos| SendMessageW(h, msg, 0, pos);
        send(WM_MOUSEMOVE, 10 | (60 << 16));
        assert_eq!(badges(h, &p).count(), 3);
        let at = |action| {
            let (_, r) = badges(h, &p).find(|(a, _)| *a == action).unwrap();
            (((r.left + r.right) / 2) | (((r.top + r.bottom) / 2) << 16)) as isize
        };
        let bar = dock(h, &p).unwrap();
        let center = |slot| {
            (bar.x + slot * bar.cell + bar.cell / 2 | ((bar.y + bar.height / 2) << 16)) as isize
        };
        let first_tool = center(0);
        let another_tool = center(1);
        if let Some(dir) = std::env::var_os("FLOWDECK_TOOLBAR_PREVIEW") {
            let Content::Image { bgra, .. } = p.image.as_ref() else {
                unreachable!()
            };
            let png = crate::capture::preview_overlay(640, 360, bgra, |dc| {
                edit::paint_dock(h, &p, dc, bar);
            });
            std::fs::write(std::path::PathBuf::from(dir).join("hover.png"), png).unwrap();
        }
        UpdateWindow(h);
        send(WM_LBUTTONDOWN, first_tool);
        send(WM_LBUTTONUP, another_tool);
        assert!(p.draft.borrow().is_none());
        send(WM_LBUTTONDOWN, first_tool);
        send(WM_CANCELMODE, 0);
        assert!(p.pressed.get().is_none() && p.draft.borrow().is_none());
        quick_action(h, &p, Quick::Region);
        assert!(p.selection.get().is_some() && badges(h, &p).count() == 0);
        send(WM_LBUTTONDOWN, 40 | (80 << 16));
        send(WM_LBUTTONUP, 140 | (160 << 16));
        let (w, height, _, destination) = SAMPLE.take().unwrap();
        assert_eq!(destination, Destination::Review);
        assert_eq!((w, height), (100, 80));
        send(WM_MOUSEMOVE, first_tool);
        send(WM_LBUTTONDOWN, first_tool);
        send(WM_LBUTTONUP, first_tool);
        assert!(p.draft.borrow().is_some() && badges(h, &p).count() == 0);
        send(WM_LBUTTONDOWN, 120 | (150 << 16));
        send(WM_LBUTTONUP, 280 | (200 << 16));
        SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert!(p.draft.borrow().is_none() && GetCapture() != h);
        assert_eq!(before, snapshot(h, &p).unwrap());
        let dpi = windows_sys::Win32::UI::HiDpi::GetDpiForWindow(h).max(96) as i32;
        let resize = |width: i32| {
            assert_ne!(
                SetWindowPos(
                    h,
                    null_mut(),
                    0,
                    0,
                    width * dpi / 96,
                    86 * dpi / 96,
                    SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOZORDER
                ),
                0
            );
            send(WM_MOUSEMOVE, 8 | (55 << 16));
        };
        resize(124);
        for action in PIN_TOOLS {
            let point = at(action);
            send(WM_LBUTTONDOWN, point);
            send(WM_LBUTTONUP, point);
            match action {
                Quick::CopyText => assert_eq!(SAMPLE.take().unwrap().3, Destination::Clipboard),
                Quick::Region => assert!(p.selection.get().is_some()),
                Quick::Edit => assert!(p.draft.borrow().is_some()),
                Quick::More | Quick::Dock(_) => unreachable!(),
            }
            if action != Quick::CopyText {
                SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
                send(WM_MOUSEMOVE, 8 | (55 << 16));
            }
        }
        resize(62);
        assert_eq!(
            badges(h, &p).map(|(action, _)| action).collect::<Vec<_>>(),
            vec![Quick::More]
        );
        assert!(pass_through(h, &p, true));
        assert_eq!(badges(h, &p).count(), 0);
        DestroyWindow(h);
    }
}

#[test]
fn zoomed_local_selection() {
    unsafe {
        let mut data = vec![255; 64 * 48 * 4];
        for n in 0..64 * 48 {
            data[n * 4] = (n % 64) as u8;
            data[n * 4 + 1] = (n / 64) as u8;
        }
        assert!(display(64, 48, data, -28000, -28000, 2., 128, true));
        let (h, p) = PINS.with_borrow(|m| {
            let (k, v) = m.iter().next().unwrap();
            (*k, v.clone())
        });
        let before = snapshot(h, &p).unwrap();
        SendMessageW(h, WM_MOUSEMOVE, 0, 30 | (20 << 16));
        let (_, r) = badges(h, &p).next().unwrap();
        let hit = (r.left + 5) as isize | (((r.top + 5) as isize) << 16);
        UpdateWindow(h);
        SendMessageW(h, WM_LBUTTONDOWN, 1, hit);
        SendMessageW(h, WM_LBUTTONUP, 0, 0);
        assert!(SAMPLE.take().is_none());
        SendMessageW(h, WM_LBUTTONDOWN, 1, hit);
        SendMessageW(h, WM_LBUTTONUP, 0, hit);
        let (w, height, px, destination) = SAMPLE.take().unwrap();
        assert_eq!(destination, Destination::Clipboard);
        assert_eq!((w, height), (64, 48));
        assert_eq!(&px[..2], &[0, 0]);
        SendMessageW(h, PIN_LEAVE, 0, 0);
        assert!(badges(h, &p).next().is_none() && GetCapture() != h);
        let key = |k: u16| SendMessageW(h, WM_KEYDOWN, k as usize, 0);
        key(79);
        UpdateWindow(h);
        SendMessageW(h, WM_LBUTTONDOWN, 0, 101 | (61 << 16));
        SendMessageW(h, WM_MOUSEMOVE, 0, 23 | (15 << 16));
        UpdateWindow(h);
        SendMessageW(h, WM_LBUTTONUP, 0, 21 | (13 << 16));
        let (w, height, pixels, destination) = SAMPLE.take().unwrap();
        assert_eq!(destination, Destination::Review);
        assert_eq!((w, height), (41, 25));
        assert_eq!(&pixels[..2], &[10, 6]);
        assert_eq!(&pixels[pixels.len() - 4..], &[50, 30, 255, 255]);
        assert!(p.selection.get().is_none());
        key(79);
        SendMessageW(h, WM_LBUTTONDOWN, 0, 5);
        key(VK_ESCAPE);
        assert!(SAMPLE.take().is_none() && p.selection.get().is_none() && GetCapture() != h);
        key(79);
        key(VK_RETURN);
        assert_eq!(SAMPLE.take().unwrap().2.len(), 64 * 48 * 4);
        assert_eq!(snapshot(h, &p).unwrap(), before);
        DestroyWindow(h);
    }
}
