use super::*;
#[cfg(all(feature = "slint-ui", feature = "d2d"))]
compile_error!("Choose only one renderer");

pub fn px(n: i32, dpi: u32) -> i32 {
    (n * dpi as i32 + 48) / 96
}

pub fn logical(pixel: i32, dpi: u32) -> i32 {
    // Largest logical coordinate whose rounded edge is at or before this pixel.
    ((i64::from(pixel) * 96 + 47).div_euclid(i64::from(dpi.max(1)))) as i32
}
pub fn size(dpi: u32) -> (i32, i32) {
    if cfg!(feature = "slint-ui") && !history::active() {
        (px(400, dpi), px(500, dpi))
    } else {
        (px(W, dpi), px(H, dpi))
    }
}
pub fn hit(x: i32, y: i32, dpi: u32) -> i32 {
    if x < 0 || y < 0 {
        return -1;
    }
    paint::hit(logical(x, dpi), logical(y, dpi))
}
pub fn panel_hit(page: usize, searching: bool, x: i32, y: i32, dpi: u32) -> i32 {
    if cfg!(feature = "slint-ui") && x >= 0 && y >= 0 {
        let (a, b) = (logical(x, dpi), logical(y, dpi));
        if !searching
            && (226..254).contains(&b)
            && (128..233).contains(&a)
            && suggest::shortcut(page).is_some()
        {
            return 54;
        }
        if (6..42).contains(&b) && (125..182).contains(&a) {
            return 52;
        }
        if !searching && (224..256).contains(&b) && (235..291).contains(&a) {
            return 53;
        }
        if !searching && layout::count() > 1 && (224..256).contains(&b) && (294..390).contains(&a) {
            return if a < 342 { 50 } else { 51 };
        }
        if !(8..392).contains(&a) {
            return -1;
        }
        let col = (a - 8) / 96;
        return match b {
            44..=223 => (b - 44) / 60 * 4 + col,
            256..=495 => 12 + (b - 256) / 60 * 4 + col,
            _ => -1,
        };
    }
    if !cfg!(feature = "slint-ui") || searching || page >= 3 || x < 0 || y < 0 {
        return hit(x, y, dpi);
    }
    let (u, v) = (logical(x, dpi) - 20, logical(y, dpi) - 99);
    if !(0..270).contains(&v) {
        return hit(x, y, dpi);
    }
    let (cols, dx, width) = (3, 142, 134);
    let (dy, height) = (135, 127);
    if u < 0 || u >= cols * dx || u % dx >= width || v % dy >= height {
        return -1;
    }
    v / dy * cols + u / dx
}
#[test]
fn hits_start_at_the_rounded_button_edge() {
    for dpi in [73, 95, 96, 120, 144, 168, 192, 240] {
        for edge in 8..500 {
            let start = px(edge, dpi);
            assert!(logical(start, dpi) >= edge);
            assert!(logical(start - 1, dpi) < edge);
        }
    }
    if cfg!(feature = "slint-ui") {
        for dpi in [120, 144, 168] {
            let x = px(125, dpi);
            let y = px(25, dpi);
            assert_eq!(panel_hit(0, false, x - 1, y, dpi), -1);
            assert_eq!(panel_hit(0, false, x, y, dpi), 52);
        }
    }
}

#[test]
fn panel_layout() {
    for page in 0..2 {
        for dpi in [96, 120, 144, 168, 192, 240] {
            for i in 0..28 {
                let x = px(56 + 96 * (i % 4), dpi);
                let y = px(74 + 60 * (i / 4) + if i >= 12 { 32 } else { 0 }, dpi);
                assert_eq!(panel_hit(page, false, x, y, dpi), i);
            }
            assert_eq!(panel_hit(page, false, px(315, dpi), px(240, dpi), dpi), 50);
            assert_eq!(panel_hit(page, false, px(365, dpi), px(240, dpi), dpi), 51);
            assert_eq!(panel_hit(page, false, px(50, dpi), px(240, dpi), dpi), -1);
        }
    }
}
pub unsafe fn render(buf: HDC, s: &State, dpi: u32) {
    #[cfg(feature = "d2d")]
    use d2d::draw;
    #[cfg(feature = "slint-ui")]
    use slint_ui::draw;
    #[cfg(any(feature = "slint-ui", feature = "d2d"))]
    draw(
        buf,
        s.page,
        s.hover,
        middle_enabled(s),
        s.clip,
        s.count,
        s.notice,
        dpi,
    );
    #[cfg(not(any(feature = "slint-ui", feature = "d2d")))]
    {
        let save = SaveDC(buf);
        SetMapMode(buf, MM_ANISOTROPIC);
        SetWindowExtEx(buf, 96, 96, null_mut());
        SetViewportExtEx(buf, dpi as i32, dpi as i32, null_mut());
        paint::draw(
            buf,
            s.page,
            s.hover,
            middle_enabled(s),
            s.clip,
            s.count,
            s.notice,
        );
        RestoreDC(buf, save);
    }
}
#[test]
fn scaled_targets() {
    for dpi in [96, 120, 144, 168, 192, 240] {
        for i in 0..12 {
            assert_eq!(
                hit(
                    px(70 + 106 * (i % 4), dpi),
                    px(142 + 90 * (i / 4), dpi),
                    dpi
                ),
                i
            );
        }
        for (x, y, id) in [
            (49, 74, 20),
            (85, 74, 21),
            (129, 74, 22),
            (184, 74, 23),
            (42, 403, 30),
            (183, 403, 31),
            (402, 403, 32),
            (123, 130, -1),
        ] {
            assert_eq!(hit(px(x, dpi), px(y, dpi), dpi), id);
        }
    }
}
