//! Non-activating HWND hit testing behind the capture surface. The UI thread
//! is per-monitor DPI aware; all bounds outside child_at() are screen pixels.
//! Do not send WM_NCHITTEST or invoke remote UI Automation providers here.
use std::{
    ffi::c_void,
    mem::{size_of, zeroed},
    ptr::null_mut,
};
use windows_sys::Win32::{
    Foundation::*, Graphics::Gdi::ScreenToClient, UI::WindowsAndMessaging::*,
};

#[link(name = "dwmapi", kind = "raw-dylib")]
extern "system" {
    fn DwmGetWindowAttribute(hwnd: HWND, attribute: u32, out: *mut c_void, bytes: u32) -> i32;
}
const EXTENDED_FRAME_BOUNDS: u32 = 9;
const CLOAKED: u32 = 14;

fn contains(r: &RECT, p: POINT) -> bool {
    r.left <= p.x && p.x < r.right && r.top <= p.y && p.y < r.bottom
}

fn clip(r: RECT, parent: RECT, p: POINT) -> Option<RECT> {
    let visible = RECT {
        left: r.left.max(parent.left),
        top: r.top.max(parent.top),
        right: r.right.min(parent.right),
        bottom: r.bottom.min(parent.bottom),
    };
    (contains(&visible, p)
        && visible.right.saturating_sub(visible.left) >= 2
        && visible.bottom.saturating_sub(visible.top) >= 2)
        .then_some(visible)
}

unsafe fn frame(h: HWND, p: POINT) -> Option<RECT> {
    let mut raw: RECT = zeroed();
    if GetWindowRect(h, &mut raw) == 0
        || !contains(&raw, p)
        || IsWindowVisible(h) == 0
        || IsIconic(h) != 0
    {
        return None;
    }
    let style = GetWindowLongW(h, GWL_EXSTYLE) as u32;
    if style & WS_EX_TRANSPARENT != 0 {
        return None;
    }
    if style & WS_EX_LAYERED != 0 {
        let mut alpha = 255;
        let mut flags = 0;
        if GetLayeredWindowAttributes(h, null_mut(), &mut alpha, &mut flags) != 0
            && flags & LWA_ALPHA != 0
            && alpha == 0
        {
            return None;
        }
    }
    let mut hidden = 0u32;
    if DwmGetWindowAttribute(
        h,
        CLOAKED,
        (&mut hidden as *mut u32).cast(),
        size_of::<u32>() as u32,
    ) >= 0
        && hidden != 0
    {
        return None;
    }
    // GetWindowRect includes invisible sizing borders of ordinary Win32 windows.
    let mut bounds: RECT = zeroed();
    if DwmGetWindowAttribute(
        h,
        EXTENDED_FRAME_BOUNDS,
        (&mut bounds as *mut RECT).cast(),
        size_of::<RECT>() as u32,
    ) >= 0
        && bounds.right > bounds.left
        && bounds.bottom > bounds.top
    {
        return clip(bounds, raw, p);
    }
    clip(raw, raw, p)
}

unsafe fn child_at(parent: HWND, p: POINT, limit: RECT) -> Option<(HWND, RECT)> {
    let mut client: RECT = zeroed();
    let mut point = p;
    if GetClientRect(parent, &mut client) == 0
        || ScreenToClient(parent, &mut point) == 0
        || !contains(&client, point)
    {
        return None;
    }
    let child = ChildWindowFromPointEx(parent, point, CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT);
    if child.is_null() || child == parent || IsChild(parent, child) == 0 {
        return None;
    }
    let mut r: RECT = zeroed();
    if GetWindowRect(child, &mut r) == 0 {
        return None;
    }
    // Clip scrolling descendants to the visible area of every ancestor.
    let dx = p.x.saturating_sub(point.x);
    let dy = p.y.saturating_sub(point.y);
    let client_screen = RECT {
        left: dx,
        top: dy,
        right: dx.saturating_add(client.right),
        bottom: dy.saturating_add(client.bottom),
    };
    let area = clip(client_screen, limit, p)?;
    Some((child, clip(r, area, p)?))
}

/// Find the frontmost visible window beneath the overlay. When requested,
/// descend through native children; custom-drawn surfaces fall back to their HWND.
pub unsafe fn find(overlay: HWND, pt: POINT, whole: bool) -> Option<RECT> {
    let mut h = GetTopWindow(null_mut());
    let desktop = GetDesktopWindow();
    // Bounds protect the capture loop against concurrent window reordering.
    for _ in 0..512 {
        if h.is_null() {
            break;
        }
        if h != overlay && h != desktop {
            if let Some(mut r) = frame(h, pt) {
                if !whole {
                    for _ in 0..32 {
                        let Some((child, v)) = child_at(h, pt, r) else {
                            break;
                        };
                        h = child;
                        r = v;
                    }
                }
                return Some(r);
            }
        }
        h = GetWindow(h, GW_HWNDNEXT);
    }
    None
}

/// Refine a large native surface using only frozen BGRA pixels. All coordinates
/// are capture-relative. Require four long, continuous edges, not just a color
/// change under the cursor (which could be a letter or part of a photo).
pub fn visual(data: &[u8], width: i32, height: i32, limit: RECT, pt: POINT) -> Option<RECT> {
    if width <= 0
        || height <= 0
        || limit.left < 0
        || limit.top < 0
        || limit.right > width
        || limit.bottom > height
        || !contains(&limit, pt)
        || limit.right - limit.left < 64
        || limit.bottom - limit.top < 40
        || (width as usize)
            .checked_mul(height as usize)?
            .checked_mul(4)?
            != data.len()
    {
        return None;
    }
    let offset = |x: i32, y: i32| (y as usize * width as usize + x as usize) * 4;
    let difference = |a: usize, b: usize| {
        data[a]
            .abs_diff(data[b])
            .max(data[a + 1].abs_diff(data[b + 1]))
            .max(data[a + 2].abs_diff(data[b + 2]))
    };
    // A boundary k falls between pixels k-1 and k. A coherent straight line
    // has similar colors on at least one side across its entire length.
    let edge = |vertical: bool, k: i32, lo: i32, hi: i32| {
        let step = if vertical { 4 } else { width as usize * 4 };
        let index = |i| if vertical { offset(k, i) } else { offset(i, k) };
        let center = index(lo + (hi - lo) / 2);
        // Faint outlines need two stable colors across the edge. Ignore
        // both endpoints where rounded corners blend into the background.
        let strength = difference(center, center - step);
        // A translucent control can inherit a linear background on both sides.
        // Sample the interior of the edge, not the rounded corners. Test both
        // sides independently so a repeated texture cannot mimic a color ramp.
        let ramp = || {
            if strength < 8 || hi - lo < 10 {
                return false;
            }
            let start = lo + (hi - lo) / 10;
            let end = hi - 1 - (hi - lo) / 10;
            let first = index(start);
            let last = index(end);
            if difference(first, last).max(difference(first - step, last - step)) <= 3 {
                return false;
            }
            let length = (end - start) as i64;
            let mid = (start + end) / 2;
            for y in (0..=10)
                .map(|j| start + (end - start) * j / 10)
                .chain([mid - 1, mid + 1])
            {
                let p = index(y);
                if difference(p, p - step) < 8 {
                    return false;
                }
                for side in [0, step] {
                    for ch in 0..3 {
                        let a = i64::from(data[first - side + ch]);
                        let b = i64::from(data[last - side + ch]);
                        let v = i64::from(data[p - side + ch]);
                        if ((v - a) * length - (b - a) * i64::from(y - start)).abs() > 3 * length {
                            return false;
                        }
                    }
                }
            }
            true
        };
        if (7..24).contains(&strength) {
            // Check neighboring pixels too so regular stripes cannot align
            // with every evenly spaced probe.
            let mid = lo + (hi - lo) / 2;
            // Sample every interior pixel on short sides to avoid aliasing
            // with the browser's repeating dither pattern.
            let n = (hi - lo - 1).clamp(1, 32);
            let probes = (1..n).map(|i| lo + (hi - lo - 1) * i / n);
            // Dithering can lower individual samples by one level. Keep the
            // minimum mean contrast at eight, including the center.
            let mut total = 0;
            let mut count = 0;
            for y in probes.chain([mid - 1, mid, mid + 1]) {
                if y < lo + (hi - lo) / 10 || y >= hi - (hi - lo) / 10 {
                    continue;
                }
                let pos = index(y);
                let contrast = difference(pos, pos - step);
                if difference(pos, center) > 3
                    || difference(pos - step, center - step) > 3
                    || contrast < 7
                {
                    return ramp();
                }
                total += u32::from(contrast);
                count += 1;
            }
            return count > 0 && total >= count * 8;
        }
        let mut left = 0;
        let mut right = 0;
        for i in 0..11 {
            if left.max(right) + 11 - i < 9 {
                return ramp();
            }
            let pos = index(lo + (hi - lo - 1) * i / 10);
            if difference(pos, pos - step) >= 24 {
                left += i32::from(difference(pos - step, center - step) < 24);
                right += i32::from(difference(pos, center) < 24);
            }
        }
        left.max(right) >= 9 || ramp()
    };
    let candidates = |vertical: bool, forward: bool| {
        let (x, y, min, max, low, high) = if vertical {
            (pt.x, pt.y, limit.left, limit.right, limit.top, limit.bottom)
        } else {
            (pt.y, pt.x, limit.top, limit.bottom, limit.left, limit.right)
        };
        let mut values = [0; 4];
        let mut count = 0;
        let mut k = if forward { x + 1 } else { x };
        let delta = if forward { 1 } else { -1 };
        let distance = if vertical { 1200 } else { 800 };
        while k > min && k < max && (k - x).abs() <= distance {
            let lo = (y - 15).max(low);
            let hi = (y + 16).min(high);
            // Near a rounded corner the centered probe straddles two colors.
            // Probe inward too, then verify all four sides before snapping.
            if edge(vertical, k, lo, hi)
                || (vertical
                    && y - low >= 9
                    && high - y >= 10
                    && difference(offset(k, y), offset(k - 1, y)) >= 8
                    && edge(true, k, y - 9, y + 10))
                || (y - low >= 26 && edge(vertical, k, y - 26, y - 5))
                || (high - y >= 27 && edge(vertical, k, y + 6, y + 27))
            {
                // An outlined control has two transitions a few pixels apart.
                // Prefer the outer one so the selection includes the border.
                if count > 0 && (k - values[count - 1]).abs() <= 3 {
                    values[count - 1] = k;
                } else if count < values.len() {
                    values[count] = k;
                    count += 1;
                } else {
                    break;
                }
            }
            k += delta;
        }
        values
    };
    let left = candidates(true, false);
    if left[0] == 0 {
        return None;
    }
    let right = candidates(true, true);
    if right[0] == 0 {
        return None;
    }
    let top = candidates(false, false);
    if top[0] == 0 {
        return None;
    }
    let bottom = candidates(false, true);
    for l in left.into_iter().take_while(|&k| k != 0) {
        for r in right.into_iter().take_while(|&k| k != 0) {
            if r - l < 28 {
                continue;
            }
            let dx = ((r - l) / 6).min(18);
            for t in top.into_iter().take_while(|&k| k != 0) {
                if !edge(false, t, l + dx, r - dx) {
                    continue;
                }
                for b in bottom.into_iter().take_while(|&k| k != 0) {
                    if b - t < 22 || !edge(false, b, l + dx, r - dx) {
                        continue;
                    }
                    let dy = ((b - t) / 4).min(14);
                    if edge(true, l, t + dy, b - dy) && edge(true, r, t + dy, b - dy) {
                        return Some(RECT {
                            left: l,
                            top: t,
                            right: r,
                            bottom: b,
                        });
                    }
                }
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn custom_controls() {
        let limit = RECT {
            left: 0,
            top: 0,
            right: 480,
            bottom: 300,
        };
        let p = POINT { x: 180, y: 120 };
        let mut bg = vec![255u8; 480 * 300 * 4];
        let hit = |data: &[u8]| {
            visual(data, 480, 300, limit, p).map(|r| (r.left, r.top, r.right, r.bottom))
        };
        assert!(hit(&bg).is_none());
        assert!(hit(&bg[4..]).is_none());
        for y in 90..150 {
            for x in 60..300 {
                if x == 60 || x == 299 || y == 90 || y == 149 {
                    bg[4 * (y * 480 + x)] = 90;
                }
            }
        }
        assert_eq!(hit(&bg), Some((60, 90, 300, 150)));
        for y in 90..150 {
            bg[4 * (y * 480 + 60)] = 255;
        }
        assert!(hit(&bg).is_none());
        if let Some(path) = std::env::var_os("FLOWDECK_WEB_CONTROL_FIXTURE") {
            let page = std::fs::read(path).unwrap();
            assert_eq!(hit(&page), Some((60, 90, 300, 150)));
            for (x, y) in [(80, 95), (290, 140), (65, 120), (180, 146)] {
                let r = visual(&page, 480, 300, limit, POINT { x, y }).unwrap();
                assert_eq!((r.left, r.top, r.right, r.bottom), (60, 90, 300, 150));
            }
            let second = visual(&page, 480, 300, limit, POINT { x: 190, y: 220 }).unwrap();
            assert_eq!(
                (second.left, second.top, second.right, second.bottom),
                (80, 195, 320, 245)
            );
            assert!(visual(&page, 480, 300, limit, POINT { x: 430, y: 260 }).is_none());
            for (x, y, l, r) in [
                (100, 37, 20, 180),
                (35, 22, 20, 180),
                (310, 37, 210, 410),
                (235, 35, 210, 410),
            ] {
                let found = visual(&page, 480, 300, limit, POINT { x, y });
                assert_eq!(
                    found.map(|v| (v.left, v.top, v.right, v.bottom)),
                    Some((l, 15, r, 59)),
                    "quiet control at {x},{y}"
                );
            }
            assert!(visual(&page, 480, 300, limit, POINT { x: 195, y: 37 }).is_none());
            let now = std::time::Instant::now();
            for i in 0..1000 {
                std::hint::black_box(visual(
                    &page,
                    480,
                    300,
                    limit,
                    POINT {
                        x: i % 480,
                        y: i % 300,
                    },
                ));
            }
            println!("1000 web hit tests: {:?}", now.elapsed());
        }
    }
    #[test]
    fn faint_edges_need_consistent_colors_and_all_four_sides() {
        let limit = RECT {
            left: 0,
            top: 0,
            right: 160,
            bottom: 100,
        };
        for (base, fill) in [(255, 247), (28, 38)] {
            let mut bg = vec![base; 160 * 100 * 4];
            let hit = |data: &[u8]| {
                visual(data, 160, 100, limit, POINT { x: 72, y: 50 })
                    .map(|r| (r.left, r.top, r.right, r.bottom))
            };
            for y in 20..80 {
                bg[(y * 160 + 20) * 4..(y * 160 + 130) * 4].fill(fill);
            }
            assert_eq!(hit(&bg), Some((20, 20, 130, 80)));
            for y in 20..80 {
                bg[(y * 160 + 19) * 4] = if y % 3 == 0 { base } else { base - 6 };
            }
            assert_eq!(hit(&bg), None);
            for y in 20..80 {
                bg[y * 160 * 4..(y * 160 + 20) * 4].fill(fill);
            }
            assert_eq!(hit(&bg), None);
        }
    }
    #[test]
    fn transparent_controls_on_gradients() {
        for (num, den) in [(1, 1), (5, 4), (3, 2), (2, 1)] {
            let px = |v: i32| v * num / den;
            let (w, h) = (px(400), px(240));
            let limit = RECT {
                left: 0,
                top: 0,
                right: w,
                bottom: h,
            };
            let mut data = vec![255; (w * h * 4) as usize];
            let hit = |buf: &[u8], x, y| {
                visual(buf, w, h, limit, POINT { x: px(x), y: px(y) })
                    .map(|r| (r.left, r.top, r.right, r.bottom))
            };
            for contrast in [0, 5, 14, 52] {
                for y in 0..h {
                    for x in 0..w {
                        let base = 30 + 120 * x / w + 40 * y / h;
                        let inside = x >= px(80) && x < px(320) && y >= px(80) && y < px(160);
                        let i = ((y * w + x) * 4) as usize;
                        data[i..i + 3].fill((base + if inside { contrast } else { 0 }) as u8);
                    }
                }
                let expected = (contrast >= 8).then_some((px(80), px(80), px(320), px(160)));
                for (x, y) in [(200, 120), (92, 92), (316, 132)] {
                    assert_eq!(hit(&data, x, y), expected);
                }
                assert_eq!(hit(&data, 60, 120), None);
            }
            // Replace the top with a striped edge. Three good sides are insufficient.
            for x in px(80)..px(320) {
                let i = ((px(80) * w + x) * 4) as usize;
                data[i..i + 3].fill(if x % 2 == 0 { 0 } else { 255 });
            }
            assert_eq!(hit(&data, 200, 120), None);
        }
    }
    #[test]
    fn clips_partly_scrolled_child_on_left_display() {
        let outer = RECT {
            left: -1200,
            top: -50,
            right: -100,
            bottom: 600,
        };
        let content = RECT {
            left: -1280,
            top: 10,
            right: -300,
            bottom: 800,
        };
        let v = clip(content, outer, POINT { x: -1000, y: 100 }).unwrap();
        assert_eq!((v.left, v.top, v.right, v.bottom), (-1200, 10, -300, 600));
        assert!(clip(content, outer, POINT { x: -300, y: 100 }).is_none());
        assert!(clip(content, outer, POINT { x: -301, y: 600 }).is_none());
        assert!(clip(content, outer, POINT { x: -1201, y: 55 }).is_none());
    }
}
