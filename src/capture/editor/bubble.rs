use super::*;

// Store only the target point. Reflow the caption after resizing or moving it.
pub(super) struct Bubble {
    pub frame: Area,
    pub body: Area,
    pub tail: [Point; 3],
    pub style: Style,
    pad: i32,
}
const WRAP: u32 = DT_NOPREFIX | DT_WORDBREAK | DT_EDITCONTROL;
pub(super) fn layout(m: &Mark, w: i32, h: i32) -> Bubble {
    let (x, y) = m.points[0];
    let mut style = m.style;
    let hidden = || {
        let body = Area {
            i: x,
            j: y,
            w: 1,
            h: 1,
        };
        Bubble {
            frame: body,
            body,
            tail: [(x, y); 3],
            style: m.style,
            pad: 1,
        }
    };
    if x < 0 || y < 0 || x >= w || y >= h {
        return hidden();
    }
    let mut text: Vec<_> = m.text.encode_utf16().collect();
    unsafe {
        let dc = CreateCompatibleDC(null_mut());
        loop {
            let size = style.size as i32;
            let pad = (size / 3).clamp(3, 14);
            let gap = (size * 3 / 4).clamp(8, 32);
            let f = font(style);
            let old = SelectObject(dc, f);
            let mut chosen = None;
            // Prefer above or below. A short, wide crop may only fit a side label.
            for vertical in [true, false] {
                let available = if vertical { w } else { x.max(w - 1 - x) - gap };
                let limit = (available - 2 * pad).clamp(1, size.max(1) * 18);
                let mut rect = RECT {
                    left: 0,
                    top: 0,
                    right: limit,
                    bottom: 0,
                };
                DrawTextW(
                    dc,
                    text.as_mut_ptr(),
                    text.len() as i32,
                    &mut rect,
                    DT_CALCRECT | WRAP,
                );
                let bw = rect.right.max(1) + 2 * pad;
                let bh = rect.bottom.max(1) + 2 * pad;
                let roomy = if vertical {
                    bw <= w && bh + gap <= y.max(h - 1 - y)
                } else {
                    bh <= h && bw <= available
                };
                if !roomy || bw > w || bh > h {
                    continue;
                }
                let mut body = Area {
                    i: (x - bw / 2).clamp(0, w - bw),
                    j: (y - bh / 2).clamp(0, h - bh),
                    w: bw,
                    h: bh,
                };
                let tail = if vertical {
                    let above = y >= bh + gap;
                    body.j = if above { y - gap - bh } else { y + gap };
                    let base = if above { body.j + bh - 2 } else { body.j + 1 };
                    let a = pad.min(bw / 5);
                    let mid = x.clamp(body.i + 2 * a, body.i + bw - 2 * a);
                    [(x, y), (mid - a, base), (mid + a, base)]
                } else {
                    let left = x >= bw + gap;
                    body.i = if left { x - gap - bw } else { x + gap };
                    let base = if left { body.i + bw - 2 } else { body.i + 1 };
                    let a = pad.min(bh / 5);
                    let mid = y.clamp(body.j + 2 * a, body.j + bh - 2 * a);
                    [(x, y), (base, mid - a), (base, mid + a)]
                };
                let frame = Area::between(
                    (body.i.min(x), body.j.min(y)),
                    ((body.i + bw - 1).max(x), (body.j + bh - 1).max(y)),
                );
                chosen = Some(Bubble {
                    frame,
                    body,
                    tail,
                    style,
                    pad,
                });
                break;
            }
            SelectObject(dc, old);
            DeleteObject(f);
            if let Some(v) = chosen {
                DeleteDC(dc);
                return v;
            }
            if size <= 9 {
                DeleteDC(dc);
                return hidden();
            }
            style.size = ((size * 9 / 10).max(9)) as u8;
        }
    }
}

impl Bubble {
    pub(super) fn fits(&self) -> bool {
        self.tail[0] != self.tail[1]
    }
    pub(super) unsafe fn paint(&self, dc: HDC, x: i32, y: i32, rect: &mut RECT) -> u32 {
        let color = self.style.rgb.swap_bytes() >> 8;
        SelectObject(dc, GetStockObject(NULL_PEN));
        SelectObject(dc, GetStockObject(DC_BRUSH));
        SetDCBrushColor(dc, color);
        let points = self.tail.map(|(i, j)| POINT { x: i - x, y: j - y });
        Polygon(dc, points.as_ptr(), 3);
        *rect = Area {
            i: self.body.i - x,
            j: self.body.j - y,
            ..self.body
        }
        .rect();
        RoundRect(
            dc,
            rect.left,
            rect.top,
            rect.right,
            rect.bottom,
            self.pad * 2,
            self.pad * 2,
        );
        let rgb = self.style.rgb;
        let brightness = (rgb >> 16) * 299 + ((rgb >> 8) & 255) * 587 + (rgb & 255) * 114;
        SetTextColor(
            dc,
            if brightness >= 148000 {
                0x201810
            } else {
                0xffffff
            },
        );
        rect.left += self.pad;
        rect.top += self.pad;
        rect.right -= self.pad;
        rect.bottom -= self.pad;
        WRAP | DT_END_ELLIPSIS
    }
}

#[test]
fn edge_labels_and_scaling() {
    let (w, h) = (720, 360);
    let area = Area { i: 0, j: 0, w, h };
    let mut pixels = vec![248; w as usize * h as usize * 4];
    for p in pixels.chunks_exact_mut(4) {
        p[3] = 255;
    }
    for (point, rgb, text) in [
        ((0, 0), 0x2879de, "重点 01"),
        ((719, 0), 0x14a78b, "复核数值 12.5%"),
        ((0, 359), 0xffba36, "下一步\r\n查看原文"),
        ((719, 359), 0x191919, "Note & review"),
        ((360, 180), 0xed3541, "点击这里核对结果"),
    ] {
        let m = Mark {
            tool: Tool::Bubble,
            style: Style {
                rgb,
                ..Default::default()
            },
            points: vec![point],
            text: text.into(),
        };
        let b = layout(&m, w, h);
        assert!(b.fits() && b.frame.contains(point) && !b.body.contains(point));
        assert!(
            b.frame.i >= 0
                && b.frame.j >= 0
                && b.frame.i + b.frame.w <= w
                && b.frame.j + b.frame.h <= h
        );
        let before = pixels.clone();
        apply(&mut pixels, w as u32, h as u32, &m);
        let mut changed = 0;
        for (i, (old, new)) in before
            .chunks_exact(4)
            .zip(pixels.chunks_exact(4))
            .enumerate()
        {
            if old != new {
                assert!(b.frame.contains((i as i32 % w, i as i32 / w)));
                changed += 1;
            }
        }
        assert!(changed > 100);
        let larger = transform(&m, (0, 0), (40, 40), true, area);
        assert_eq!(larger.points, m.points);
        assert!(larger.style.size > m.style.size);
        let moved = transform(&m, point, (360, 180), false, area);
        assert_eq!(moved.points, vec![(360, 180)]);
    }
    if let Some(path) = std::env::var_os("FLOWDECK_BUBBLE_SAMPLE") {
        std::fs::write(
            path,
            crate::export::png(w as u32, h as u32, &pixels).unwrap(),
        )
        .unwrap();
    }
    let mut m = Mark {
        tool: Tool::Bubble,
        style: Style::default(),
        points: vec![(12, 26)],
        text: "Note".into(),
    };
    let side = layout(&m, 500, 52);
    assert!(side.fits() && side.body.i > 12);
    m.text = "数据与文字测试".repeat(4);
    m.points = vec![(1, 1)];
    let small = layout(&m, 160, 100);
    assert!(small.fits() && small.style.size < m.style.size);
    assert!(!layout(&m, 8, 8).fits());
}
