//! Temporary OCR selection. The screenshot and its annotations remain independent.
use super::*;

pub(super) struct Brush {
    strokes: Vec<Vec<Point>>,
    active: bool,
    radius: i32,
}

impl Brush {
    fn sample(&mut self, point: Point) {
        if let Some(stroke) = self.strokes.last_mut().filter(|_| self.active) {
            if stroke.last() != Some(&point) && stroke.len() < 4096 {
                stroke.push(point);
            }
        }
    }

    fn masked(&self, area: Area, pixels: &[u8]) -> Option<(u32, u32, Vec<u8>)> {
        let r = self.radius;
        let mut points = self.strokes.iter().flatten();
        let &(x, y) = points.next()?;
        let (left, top, right, bottom) = points.fold((x, y, x, y), |(l, t, r, b), &(x, y)| {
            (l.min(x), t.min(y), r.max(x), b.max(y))
        });
        let left = (left - r - 8).max(area.i);
        let top = (top - r - 8).max(area.j);
        let right = (right + r + 9).min(area.i + area.w);
        let bottom = (bottom + r + 9).min(area.j + area.h);
        let (w, h) = (right - left, bottom - top);
        let mut out = vec![255; w as usize * h as usize * 4];
        let mut dab = |(x, y): Point| {
            for iy in (y - r).max(top)..=(y + r).min(bottom - 1) {
                let dy = iy - y;
                let dx = f64::from(r * r - dy * dy).sqrt() as i32;
                let l = (x - dx).max(left);
                let rr = (x + dx).min(right - 1);
                if rr < l {
                    continue;
                }
                let src = ((iy - area.j) as usize * area.w as usize + (l - area.i) as usize) * 4;
                let dst = ((iy - top) as usize * w as usize + (l - left) as usize) * 4;
                let len = (rr - l + 1) as usize * 4;
                out[dst..dst + len].copy_from_slice(&pixels[src..src + len]);
            }
        };
        for stroke in &self.strokes {
            if let Some(&first) = stroke.first() {
                dab(first);
            }
            for p in stroke.windows(2) {
                let (a, b) = (p[0], p[1]);
                let (dx, dy) = (b.0 - a.0, b.1 - a.1);
                let steps = 1 + (dx.abs().max(dy.abs()) / 3);
                for i in 1..=steps {
                    dab((a.0 + dx * i / steps, a.1 + dy * i / steps));
                }
            }
        }
        Some((w as u32, h as u32, out))
    }

    pub(super) unsafe fn paint(&self, dc: HDC, s: &Session) {
        let Some(e) = &s.selection else {
            return;
        };
        let saved = SaveDC(dc);
        if saved == 0 {
            return;
        }
        let a = e.area;
        IntersectClipRect(dc, a.i, a.j, a.i + a.w, a.j + a.h);
        let pen = CreatePen(PS_SOLID, 2, 0xcc7750);
        if !pen.is_null() {
            SelectObject(dc, pen);
            SelectObject(dc, GetStockObject(NULL_BRUSH));
            for stroke in &self.strokes {
                for &(x, y) in stroke.iter().step_by(4) {
                    Ellipse(dc, x - 3, y - 3, x + 4, y + 4);
                }
            }
            let (x, y) = s.pointer;
            let r = self.radius;
            Ellipse(dc, x - r, y - r, x + r + 1, y + r + 1);
        }
        RestoreDC(dc, saved);
        if !pen.is_null() {
            DeleteObject(pen);
        }
        let mut bar = e.bar.bounds.rect();
        FillRect(dc, &bar, GetSysColorBrush(COLOR_WINDOW));
        SetBkMode(dc, TRANSPARENT as i32);
        SetTextColor(dc, 0x49392b);
        DrawTextW(
            dc,
            language::wide!(
                "拖动涂抹文字   ·   Enter 识别   ·   Backspace 撤回一笔   ·   Esc 返回",
                "Brush over text   ·   Enter OCR   ·   Backspace undo stroke   ·   Esc back"
            ),
            -1,
            &mut bar,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
        );
    }
}

pub(super) unsafe fn begin(hwnd: HWND) {
    SESSION.with_borrow_mut(|session| {
        if let Some(s) = session {
            s.ocr_brush = Some(Brush {
                strokes: Vec::new(),
                active: false,
                radius: (s.unit * 4 / 5).clamp(20, 80),
            });
        }
    });
    InvalidateRect(hwnd, null_mut(), 0);
}

pub(super) unsafe fn input(hwnd: HWND, msg: u32, w: usize, l: isize) -> bool {
    match msg {
        WM_KEYDOWN if w == VK_RETURN as usize => {
            let data = SESSION.with_borrow(|session| {
                let s = session.as_ref()?;
                let e = s.selection.as_ref()?;
                let brush = s.ocr_brush.as_ref()?;
                let (w, h, data) = brush.masked(e.area, &e.data)?;
                Some((s.owner, w, h, data))
            });
            if let Some((owner, w, h, data)) = data {
                if GetCapture() == hwnd {
                    ReleaseCapture();
                }
                cancel();
                crate::ocr::start(owner, w, h, data, false);
            }
        }
        WM_RBUTTONDOWN | WM_KEYDOWN if msg == WM_RBUTTONDOWN || w == VK_ESCAPE as usize => {
            SESSION.with_borrow_mut(|s| {
                if let Some(s) = s {
                    s.ocr_brush = None;
                }
            });
            if GetCapture() == hwnd {
                ReleaseCapture();
            }
        }
        WM_KEYDOWN if w == VK_BACK as usize => {
            SESSION.with_borrow_mut(|s| {
                if let Some(brush) = s.as_mut().and_then(|s| s.ocr_brush.as_mut()) {
                    if !brush.active {
                        brush.strokes.pop();
                    }
                }
            });
        }
        WM_LBUTTONDOWN | WM_LBUTTONDBLCLK | WM_LBUTTONUP | WM_MOUSEMOVE => {
            let p = (l as i16 as i32, (l >> 16) as i16 as i32);
            let capture = SESSION.with_borrow_mut(|s| {
                let s = s.as_mut().unwrap();
                s.pointer = p;
                let area = s.selection.as_ref().unwrap().area;
                let brush = s.ocr_brush.as_mut().unwrap();
                let mut capture = false;
                if matches!(msg, WM_LBUTTONDOWN | WM_LBUTTONDBLCLK)
                    && area.contains(p)
                    && brush.strokes.len() < 128
                {
                    brush.strokes.push(vec![p]);
                    brush.active = true;
                    capture = true;
                }
                if area.contains(p) {
                    brush.sample(p);
                }
                if msg == WM_LBUTTONUP || !area.contains(p) {
                    brush.active = false;
                }
                capture
            });
            SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
            if capture {
                SetCapture(hwnd);
            }
            if msg == WM_LBUTTONUP && GetCapture() == hwnd {
                ReleaseCapture();
            }
        }
        WM_CAPTURECHANGED => {
            SESSION.with_borrow_mut(|s| {
                if let Some(brush) = s.as_mut().and_then(|s| s.ocr_brush.as_mut()) {
                    brush.active = false;
                }
            });
        }
        WM_KEYDOWN | WM_MOUSEWHEEL | WM_CONTEXTMENU => return true,
        _ => return false,
    }
    InvalidateRect(hwnd, null_mut(), 0);
    true
}

#[test]
fn brush_masks_unpainted_pixels_and_keeps_gaps() {
    let area = Area {
        i: 100,
        j: 200,
        w: 90,
        h: 40,
    };
    let pixels = [7, 8, 9, 255].repeat(90 * 40);
    let brush = Brush {
        strokes: vec![vec![(110, 216), (130, 216)], vec![(175, 216)]],
        active: false,
        radius: 4,
    };
    let (w, _, mask) = brush.masked(area, &pixels).unwrap();
    let pixel = |x: usize, y: usize| &mask[(y * w as usize + x) * 4..][..4];
    // Crop origin is (100, 204). The first stroke is continuous.
    assert_eq!(pixel(19, 12), [7, 8, 9, 255]);
    assert_eq!(pixel(75, 12), [7, 8, 9, 255]);
    assert_eq!(pixel(50, 12), [255; 4]);
    assert_eq!(pixel(19, 0), [255; 4]);
}
