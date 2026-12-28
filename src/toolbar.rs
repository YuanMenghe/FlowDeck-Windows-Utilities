//! Vector drawing for screenshot actions. The host owns hit testing.
use windows_sys::Win32::{Foundation::POINT, Graphics::Gdi::*};

// Action IDs follow their glyphs. Keep the four session controls adjacent.
pub const ORDER: [usize; 19] = [
    0, 1, 2, 3, 11, 15, 8, 7, 9, 16, 17, 10, 5, 6, 4, 14, 18, 12, 13,
];
pub(crate) const PIN_ORDER: [usize; 9] = [0, 1, 2, 3, 11, 15, 7, 6, 19];
pub(crate) const PIN_EDIT_ORDER: [usize; 11] = [0, 1, 2, 3, 11, 15, 4, 14, 18, 12, 13];

const fn color(rgb: u32) -> u32 {
    rgb.swap_bytes() >> 8
}

pub(crate) const INK: u32 = color(0x263e50);
pub(crate) const MUTED: u32 = color(0x87969d);
pub(crate) const ACCENT: u32 = color(0x007764);
pub(crate) const EDGE: u32 = color(0xd2dfe2);
pub(crate) const HOVER: u32 = color(0xecf2f5);
pub(crate) const SELECTED: u32 = color(0xd9f6ef);

unsafe fn pill(dc: HDC, x: i32, y: i32, w: i32, h: i32, r: i32, rgb: u32) {
    SelectObject(dc, GetStockObject(NULL_PEN));
    SelectObject(dc, GetStockObject(DC_BRUSH));
    SetDCBrushColor(dc, color(rgb));
    RoundRect(dc, x, y, x + w + 1, y + h + 1, 2 * r, 2 * r);
}

pub(crate) unsafe fn glyph(dc: HDC, x: i32, y: i32, unit: f32, index: i32, rgb: u32) {
    let u = |n: i32| (unit * n as f32).round() as i32;
    let point = |(a, b): (i32, i32)| POINT {
        x: x + u(a - 12),
        y: y + u(b - 12),
    };
    let pen = CreatePen(PS_SOLID, (unit * 1.9).round().max(1.) as i32, color(rgb));
    if pen.is_null() {
        return;
    }
    let previous = SelectObject(dc, pen);
    let path = |points: &[(i32, i32)], solid: bool| {
        let coords = points.iter().copied().map(point).collect::<Vec<_>>();
        if solid {
            SelectObject(dc, GetStockObject(DC_BRUSH));
            SetDCBrushColor(dc, color(rgb));
            Polygon(dc, coords.as_ptr(), coords.len() as i32);
        } else {
            Polyline(dc, coords.as_ptr(), coords.len() as i32);
        }
    };
    SelectObject(dc, GetStockObject(NULL_BRUSH));
    match index {
        18 => path(&[(15, 4), (7, 12), (15, 20)], false),
        19 => {
            for (y, handle) in [(6, 9), (12, 16), (18, 10)] {
                path(&[(3, y), (handle - 2, y)], false);
                path(&[(handle + 2, y), (21, y)], false);
                let p = point((handle, y));
                Ellipse(dc, p.x - u(2), p.y - u(2), p.x + u(2), p.y + u(2));
            }
        }
        0 => {
            RoundRect(dc, x - u(10), y - u(8), x + u(10), y + u(8), u(4), u(4));
        }
        1 => {
            path(&[(3, 21), (20, 4)], false);
            path(&[(10, 4), (20, 4), (20, 14)], false);
        }
        2 => {
            path(
                &[
                    (3, 21),
                    (4, 15),
                    (16, 3),
                    (18, 3),
                    (21, 6),
                    (21, 8),
                    (9, 20),
                    (3, 21),
                ],
                false,
            );
            path(&[(14, 5), (19, 10)], false);
            path(&[(4, 15), (9, 20)], false);
        }
        3 => {
            for row in 0..3 {
                for col in 0..3 {
                    let tint = if (row + col) % 2 == 0 { rgb } else { 0xa9b9bf };
                    pill(
                        dc,
                        x + u(7 * col - 10),
                        y + u(7 * row - 10),
                        u(6),
                        u(6),
                        u(1),
                        tint,
                    );
                }
            }
        }
        4 | 14 => {
            let coords = |points: &[(i32, i32)]| {
                points
                    .iter()
                    .map(|&(a, b)| point((if index == 14 { 24 - a } else { a }, b)))
                    .collect::<Vec<_>>()
            };
            let tip = coords(&[(9, 3), (3, 9), (9, 15)]);
            Polyline(dc, tip.as_ptr(), tip.len() as i32);
            let controls = coords(&[
                (3, 9),
                (10, 9),
                (11, 9),
                (14, 9),
                (23, 9),
                (23, 20),
                (14, 20),
            ]);
            PolyBezier(dc, controls.as_ptr(), 7);
        }
        5 => {
            path(
                &[
                    (13, 2),
                    (22, 11),
                    (19, 11),
                    (15, 15),
                    (15, 19),
                    (5, 9),
                    (9, 9),
                    (13, 5),
                    (13, 2),
                ],
                false,
            );
            path(&[(3, 21), (10, 14)], false);
        }
        6 => {
            path(&[(12, 2), (12, 15)], false);
            path(&[(6, 9), (12, 15), (18, 9)], false);
            path(
                &[(3, 15), (3, 20), (4, 21), (20, 21), (21, 20), (21, 15)],
                false,
            );
        }
        7 => {
            for corners in [
                &[(3, 8), (3, 3), (8, 3)],
                &[(16, 3), (21, 3), (21, 8)],
                &[(3, 16), (3, 21), (8, 21)],
                &[(16, 21), (21, 21), (21, 16)],
            ] {
                path(corners, false);
            }
            path(&[(8, 8), (16, 8)], false);
            path(&[(12, 8), (12, 17)], false);
        }
        8 => {
            path(
                &[
                    (5, 2),
                    (5, 20),
                    (10, 15),
                    (14, 22),
                    (17, 20),
                    (13, 13),
                    (21, 13),
                    (5, 2),
                ],
                false,
            );
        }
        9 => {
            path(&[(3, 6), (15, 6)], false);
            path(&[(9, 2), (9, 6)], false);
            path(&[(13, 6), (10, 12), (3, 17)], false);
            path(&[(5, 9), (10, 14)], false);
            path(&[(11, 22), (17, 10), (22, 22)], false);
            path(&[(14, 18), (20, 18)], false);
        }
        10 => {
            RoundRect(dc, x - u(10), y - u(7), x + u(5), y + u(7), u(4), u(4));
            path(&[(17, 10), (22, 6), (22, 18), (17, 14)], false);
        }
        15 => {
            Ellipse(dc, x - u(10), y - u(10), x + u(10), y + u(10));
            path(&[(9, 9), (12, 7), (12, 17)], false);
            path(&[(9, 17), (15, 17)], false);
        }
        16 => {
            path(&[(5, 9), (5, 3), (19, 3), (19, 9)], false);
            path(&[(5, 15), (5, 21), (19, 21), (19, 15)], false);
            path(&[(12, 7), (12, 17)], false);
            path(&[(9, 14), (12, 17), (15, 14)], false);
        }
        17 => {
            path(
                &[(4, 20), (5, 15), (17, 3), (21, 7), (9, 19), (4, 20)],
                false,
            );
            path(&[(11, 6), (18, 13)], false);
        }
        11 => {
            path(&[(4, 7), (4, 4), (20, 4), (20, 7)], false);
            path(&[(12, 4), (12, 20)], false);
            path(&[(8, 20), (16, 20)], false);
        }
        12 => {
            path(&[(5, 5), (19, 19)], false);
            path(&[(5, 19), (19, 5)], false);
        }
        _ => {
            path(&[(3, 12), (9, 18), (21, 5)], false);
        }
    }
    SelectObject(dc, previous);
    DeleteObject(pen);
}

/// Call on a fully painted DC so the rounded corners retain the desktop behind them.
pub unsafe fn draw(
    dc: HDC,
    x: i32,
    y: i32,
    cell: i32,
    height: i32,
    first_slot: usize,
    actions: &[usize],
    active: i32,
    hover: i32,
    history: (bool, bool),
) {
    if dc.is_null() || cell < 8 || height < 8 || cell > 512 || height > 512 {
        return;
    }
    const S: i32 = 3;
    let w = cell * actions.len() as i32;
    let cw = cell * S;
    let h = height * S;
    let sw = w * S;
    let buf = CreateCompatibleDC(dc);
    if buf.is_null() {
        return;
    }
    let bitmap = CreateCompatibleBitmap(dc, sw, h);
    if bitmap.is_null() {
        DeleteDC(buf);
        return;
    }
    let old = SelectObject(buf, bitmap);
    SetStretchBltMode(buf, COLORONCOLOR);
    StretchBlt(buf, 0, 0, sw, h, dc, x, y, w, height, SRCCOPY);
    let side = h.min(cw);
    let unit = side as f32 / 45.;
    let r = side / 4;
    let margin = side / 20;
    let cy = h / 2 - margin / 2;
    // Two fine bands lend the white surface a low, neutral edge on light desktops.
    pill(buf, 0, margin, sw, h - margin, r, 0x718589);
    pill(buf, 0, 0, sw, h - margin, r, 0xd2dfe2);
    let edge = (side / 54).max(2);
    pill(
        buf,
        edge,
        edge,
        sw - edge * 2,
        h - margin - edge * 2,
        r - edge,
        0xffffff,
    );
    for (slot, &action) in actions.iter().enumerate() {
        let i = action as i32;
        let cx = slot as i32 * cw + cw / 2;
        let selected = active == i;
        let enabled = (i != 4 || history.0) && (i != 14 || history.1);
        let hot = hover == i && enabled;
        let size = side * 3 / 4;
        if selected || hot || i == 13 {
            let fill = match i {
                12 => 0xffe9e7,
                13 if hot => 0x006b62,
                13 => 0x008879,
                _ if selected && hot => 0xbceee3,
                _ if selected => 0xd9f6ef,
                _ => 0xecf2f5,
            };
            pill(
                buf,
                cx - size / 2,
                cy - size / 2,
                size,
                size,
                side / 6,
                fill,
            );
        }
        let fg = match i {
            13 => 0xffffff,
            12 => 0xd94f49,
            9 => 0x7467ba,
            7 => 0x5079bd,
            5 => 0x177baf,
            _ if !enabled => 0xb8c4cc,
            _ if selected => 0x007764,
            _ => 0x263e50,
        };
        glyph(buf, cx, cy, unit, i, fg);
    }
    for boundary in [7, 12, 14] {
        if boundary <= first_slot || boundary >= first_slot + actions.len() {
            continue;
        }
        pill(
            buf,
            cw * (boundary - first_slot) as i32 - edge / 2,
            cy - side / 5,
            edge,
            side * 2 / 5,
            1,
            0xdde6e9,
        );
    }
    let saved = SaveDC(dc);
    if saved != 0 {
        SetStretchBltMode(dc, HALFTONE);
        SetBrushOrgEx(dc, 0, 0, std::ptr::null_mut());
        StretchBlt(dc, x, y, w, height, buf, 0, 0, sw, h, SRCCOPY);
        RestoreDC(dc, saved);
    }
    SelectObject(buf, old);
    DeleteObject(bitmap);
    DeleteDC(buf);
}
