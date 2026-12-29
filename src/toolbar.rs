//! Vector drawing for screenshot actions. The host owns hit testing.
use windows_sys::Win32::{
    Foundation::{POINT, RECT},
    Graphics::Gdi::*,
};

/// Pixel geometry shared by drawing, hover, and clicks on contextual options.
pub(crate) struct Options {
    pub(crate) bounds: RECT,
    pub(crate) rows: Vec<RECT>,
    pub(crate) cells: Vec<RECT>,
}

impl Options {
    pub(crate) fn fit(
        work: RECT,
        primary: RECT,
        center: i32,
        unit: i32,
        below_first: bool,
        widths: &[i32],
        group_ends: &[usize],
    ) -> Option<Self> {
        let margin = (unit / 6).min((work.right - work.left - 1) / 2).max(0);
        let left = work.left + margin;
        let right = work.right - margin;
        let available = right - left;
        if widths.is_empty() || available < widths.len() as i32 {
            return None;
        }
        // The capture toolbar reserves this gap when it places its controls.
        let gap = 3;
        let above = primary.top - gap - work.top;
        let below = work.bottom - primary.bottom - gap;
        let min_height = (unit * 3 / 4).max(1);
        let total: i32 = widths.iter().sum();
        let split = if total > available && widths.len() > 1 && above.max(below) >= min_height * 2 {
            let row_width = |i: usize| {
                let first: i32 = widths[..i].iter().sum();
                first.max(total - first)
            };
            let best = |indices: &[usize]| {
                indices
                    .iter()
                    .copied()
                    .filter(|&i| i > 0 && i < widths.len())
                    .min_by_key(|&i| row_width(i))
            };
            best(group_ends)
                .filter(|&i| row_width(i) <= available)
                .or_else(|| (1..widths.len()).min_by_key(|&i| row_width(i)))
                .unwrap()
        } else {
            widths.len()
        };
        let ranges = [0..split, split..widths.len()];
        let count = if split < widths.len() { 2 } else { 1 };
        let place_below =
            below >= count * min_height && (below_first || above < count * min_height);
        let room = if place_below { below } else { above };
        if room < count * min_height {
            return None;
        }
        let height = (unit * 7 / 8).max(min_height).min(room / count);
        let top = if place_below {
            primary.bottom + gap
        } else {
            primary.top - gap - height * count
        };
        let widest = ranges[..count as usize]
            .iter()
            .map(|range| widths[range.clone()].iter().sum::<i32>())
            .max()?
            .min(available);
        let origin = (center - widest / 2).clamp(left, right - widest);
        let bounds = RECT {
            left: origin,
            top,
            right: origin + widest,
            bottom: top + height * count,
        };
        let mut rows = Vec::with_capacity(count as usize);
        let mut cells = Vec::with_capacity(widths.len());
        for (row, range) in ranges[..count as usize].iter().enumerate() {
            let sizes = &widths[range.clone()];
            let wanted: i32 = sizes.iter().sum();
            let width = wanted.min(available);
            let left = origin + (widest - width) / 2;
            let top = top + row as i32 * height;
            rows.push(RECT {
                left,
                top,
                right: left + width,
                bottom: top + height,
            });
            let mut offset = 0;
            for &size in sizes {
                let start = left + width * offset / wanted;
                offset += size;
                cells.push(RECT {
                    left: start,
                    top,
                    right: left + width * offset / wanted,
                    bottom: top + height,
                });
            }
        }
        Some(Self {
            bounds,
            rows,
            cells,
        })
    }

    pub(crate) fn hit(&self, x: i32, y: i32) -> Option<usize> {
        self.cells
            .iter()
            .position(|r| x >= r.left && x < r.right && y >= r.top && y < r.bottom)
    }

    pub(crate) unsafe fn paint_backgrounds(&self, dc: HDC) {
        SetDCBrushColor(dc, 0xffffff);
        for row in &self.rows {
            let rounding = ((row.bottom - row.top) / 2).max(2);
            RoundRect(
                dc, row.left, row.top, row.right, row.bottom, rounding, rounding,
            );
        }
    }
}

#[test]
fn contextual_options_anchor_clamp_and_wrap() {
    let work = RECT {
        left: -340,
        top: 0,
        right: 340,
        bottom: 260,
    };
    let primary = RECT {
        left: -320,
        top: 90,
        right: 320,
        bottom: 130,
    };
    let fit = |center| Options::fit(work, primary, center, 40, true, &[48, 48, 48], &[2]).unwrap();
    let center = fit(38);
    assert_eq!((center.bounds.left + center.bounds.right) / 2, 38);
    assert_eq!(center.bounds.right - center.bounds.left, 144);
    assert_eq!(fit(-316).bounds.left, -334);
    assert_eq!(fit(316).bounds.right, 334);
    let small = RECT {
        left: -124,
        right: 124,
        ..work
    };
    let wrapped =
        Options::fit(small, primary, 0, 40, true, &[70, 70, 70, 50, 50, 50], &[3]).unwrap();
    assert_eq!(wrapped.rows.len(), 2);
    assert_eq!(wrapped.cells[2].top, wrapped.rows[0].top);
    assert_eq!(wrapped.cells[3].top, wrapped.rows[1].top);
    assert_eq!(
        wrapped.hit(wrapped.cells[5].left + 1, wrapped.cells[5].top + 1),
        Some(5)
    );
    assert_eq!(
        wrapped.hit(wrapped.bounds.left, wrapped.rows[1].top + 1),
        None
    );
}

pub(crate) fn option_width(label: &str, unit: i32) -> i32 {
    let units = label
        .chars()
        .map(|ch| if ch.is_ascii() { 5 } else { 9 })
        .sum::<i32>();
    ((units + 8).max(17) * unit / 24).max(1)
}

pub(crate) unsafe fn option_font(dc: HDC, unit: i32) -> (HFONT, HGDIOBJ) {
    let font = CreateFontW(
        -(unit * 2 / 5).max(1),
        0,
        0,
        0,
        500,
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
    let previous = if font.is_null() {
        std::ptr::null_mut()
    } else {
        SelectObject(dc, font)
    };
    (font, previous)
}

pub(crate) unsafe fn restore_option_font(dc: HDC, (font, previous): (HFONT, HGDIOBJ)) {
    if !previous.is_null() {
        SelectObject(dc, previous);
    }
    if !font.is_null() {
        DeleteObject(font);
    }
}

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
