//! The tray and action panel share one HWND on the UI thread.
use super::*;
thread_local! {
    static SCALE: Cell<u32> = const { Cell::new(0) };
    static MOVING: Cell<bool> = const { Cell::new(false) };
}

pub unsafe fn dpi(h: HWND) -> u32 {
    match SCALE.get() {
        0 => GetDpiForWindow(h).max(96),
        d => d,
    }
}

#[derive(Clone, Copy)]
enum Anchor {
    Center,
    Tray,
    Corner,
}

fn place(
    r: RECT,
    p: POINT,
    anchor: Anchor,
    requested: u32,
    logical: (i32, i32),
) -> (u32, i32, i32, i32, i32) {
    // Invert view::px's nearest-pixel rounding, including the last fitting DPI.
    let fit = |space: i32, units: i32| (((space as i64 * 96 + 47) / units as i64).max(1)) as u32;
    let d = requested
        .max(96)
        .min(fit(r.right - r.left, logical.0))
        .min(fit(r.bottom - r.top, logical.1));
    let (w, h) = (view::px(logical.0, d), view::px(logical.1, d));
    let (dx, dy) = match anchor {
        Anchor::Center => (w / 2, h / 2),
        Anchor::Tray => (w - view::px(22, d), h + view::px(8, d)),
        Anchor::Corner => (0, 0),
    };
    let x = p.x.saturating_sub(dx).min(r.right - w).max(r.left);
    let y = p.y.saturating_sub(dy).min(r.bottom - h).max(r.top);
    (d, x, y, w, h)
}

unsafe fn position(h: HWND, monitor: HMONITOR, p: POINT, anchor: Anchor, mut d: u32) {
    let mut info: MONITORINFO = zeroed();
    info.cbSize = size_of::<MONITORINFO>() as u32;
    if GetMonitorInfoW(monitor, &mut info) == 0 {
        return;
    }
    if d == 0 {
        let mut y = 96;
        GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut d, &mut y);
    }
    let (scale, x, y, w, height) = place(info.rcWork, p, anchor, d, view::size(96));
    let show = !matches!(anchor, Anchor::Corner);
    // A cross-monitor SetWindowPos can synchronously dispatch WM_DPICHANGED.
    if MOVING.replace(true) {
        return;
    }
    let old = SCALE.replace(scale);
    let ok = SetWindowPos(
        h,
        HWND_TOPMOST,
        x,
        y,
        w,
        height,
        if show {
            SWP_SHOWWINDOW
        } else {
            SWP_NOZORDER | SWP_NOACTIVATE
        },
    );
    if ok == 0 {
        SCALE.set(old);
    }
    MOVING.set(false);
    if ok != 0 {
        search::resize(scale);
        InvalidateRect(h, null(), 0);
        if show {
            SetForegroundWindow(h);
        }
    }
}

pub unsafe fn show(h: HWND, p: POINT, tray: bool) {
    position(
        h,
        MonitorFromPoint(p, MONITOR_DEFAULTTONEAREST),
        p,
        if tray { Anchor::Tray } else { Anchor::Center },
        0,
    );
}

pub unsafe fn reflow(h: HWND, r: RECT, d: u32) {
    if !MOVING.get() {
        position(
            h,
            MonitorFromRect(&r, MONITOR_DEFAULTTONEAREST),
            POINT {
                x: r.left,
                y: r.top,
            },
            Anchor::Corner,
            d,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fit_both_surfaces_and_preserve_targets() {
        for (left, top, width, height) in [
            (-1366, 0, 1366, 720),
            (56, -1080, 1864, 1080),
            (-640, -480, 640, 432),
            (0, 0, 3840, 2072),
        ] {
            let r = RECT {
                left,
                top,
                right: left + width,
                bottom: top + height,
            };
            for requested in [96, 120, 144, 168, 192, 240, 288] {
                for anchor in [Anchor::Center, Anchor::Tray, Anchor::Corner] {
                    for logical in [(400, 500), (W, H)] {
                        for x in [left - 32, left + width / 2, r.right + 32] {
                            for y in [top - 32, top + height / 2, r.bottom + 32] {
                                let (d, a, b, w, h) =
                                    place(r, POINT { x, y }, anchor, requested, logical);
                                assert!(
                                    a >= left && b >= top && a + w <= r.right && b + h <= r.bottom
                                );
                                assert!(d <= requested);
                                if d < requested {
                                    assert!(
                                        view::px(logical.0, d + 1) > width
                                            || view::px(logical.1, d + 1) > height
                                    );
                                }
                                if logical.0 == 400 && cfg!(feature = "slint-ui") {
                                    for i in 0..28 {
                                        let u = view::px(56 + 96 * (i % 4), d);
                                        let v = view::px(
                                            74 + 60 * (i / 4) + if i >= 12 { 32 } else { 0 },
                                            d,
                                        );
                                        assert_eq!(view::panel_hit(0, false, u, v, d), i);
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    #[test]
    fn negative_origin_and_tray_offset() {
        let r = RECT {
            left: -1920,
            top: -1080,
            right: 0,
            bottom: 0,
        };
        let p = POINT { x: -800, y: -420 };
        assert_eq!(
            place(r, p, Anchor::Center, 144, (400, 500)),
            (144, -1100, -795, 600, 750)
        );
        assert_eq!(
            place(r, p, Anchor::Tray, 96, (458, 440)),
            (96, -1236, -868, 458, 440)
        );
    }
}
