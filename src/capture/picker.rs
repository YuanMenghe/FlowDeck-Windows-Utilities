//! Read only the frozen desktop, never the dimming, selection handles or annotations.
use super::*;
use crate::store::Content;

// The benchmark uses synthetic colors and a substitute clipboard sink only.
pub(crate) unsafe fn demo(out: &mut std::fs::File) {
    let (w, h) = (720, 420);
    let screen = Area {
        i: -1920,
        j: -180,
        w,
        h,
    };
    let work = Area { i: 0, j: 0, w, h };
    let source = Surface::new(w, h).unwrap();
    let dim = Surface::new(w, h).unwrap();
    let dest = Surface::new(w, h).unwrap();
    let colors = [[0x75, 0x94, 0xff], [0x0a, 0xb3, 0x92], [0xff, 0xc4, 0x68]];
    for (n, pixel) in std::slice::from_raw_parts_mut(source.bits, source.n)
        .chunks_exact_mut(4)
        .enumerate()
    {
        let [r, g, b] = colors[(n % w as usize) / 240];
        pixel.copy_from_slice(&[b, g, r, 255]);
    }
    let mut s = Session {
        picker: None,
        ocr_brush: None,
        owner: null_mut(),
        pin: false,
        screen,
        source,
        dim,
        paint_buffer: RefCell::new(None),
        drag: None,
        snap: None,
        pointer: (240, 100),
        selection: None,
        unit: 44,
        work,
    };
    let mut p = Picker {
        point: s.pointer,
        work,
        unit: 66,
        pressed: false,
        frozen: false,
        as_rgb: false,
        failed: false,
        hover: None,
    };
    for u in [44, 66, 88] {
        p.unit = u;
        for (x, y, expected) in [
            (0, 0, "#7594FF"),
            (240, 100, "#0AB392"),
            (719, 419, "#FFC468"),
        ] {
            p.move_to(screen, local(screen, x + screen.i, y + screen.j));
            let a = p.rect();
            assert!(a.i >= 0 && a.j >= 0 && a.i + a.w <= w && a.j + a.h <= h);
            assert_eq!(
                hex(rgb(s.source.pixels(), screen, p.point).unwrap()),
                expected
            );
            p.paint(dest.dc, &s);
            GdiFlush();
            let actual = rgb(dest.pixels(), screen, (a.i + 3 * u + 5, a.j + u / 2)).unwrap();
            assert_eq!(hex(actual), expected);
        }
    }
    p.unit = 66;
    p.point = (240, 100);
    s.picker = Some(p);
    s.paint(dest.dc);
    GdiFlush();
    crate::pin::bmp(out, w as u32, h as u32, dest.pixels()).unwrap();
    SESSION.replace(Some(s));
    assert!(!copy_with(|_, _| false));
    assert!(SESSION.with_borrow(|s| s.as_ref().unwrap().picker.as_ref().unwrap().failed));
    assert!(copy_with(|_, v| v == Content::Text("#0AB392".into())));
    let mut s = SESSION.take().unwrap();
    assert!(matches!(s.down((30, 30)), Action::Drag));
    s.up((600, 350));
    s.selection.as_mut().unwrap().data.fill(31);
    s.picker = Some(Picker {
        point: (250, 100),
        work,
        unit: 66,
        pressed: false,
        frozen: false,
        as_rgb: false,
        failed: false,
        hover: None,
    });
    SESSION.replace(Some(s));
    let mut copied = false;
    assert!(!copy_with(|_, v| {
        copied = v == Content::Text("#0AB392".into());
        true
    }));
    assert!(copied);
    let s = SESSION.take().unwrap();
    assert!(s.picker.is_none());
    assert!(s.selection.unwrap().data.iter().all(|&b| b == 31));
}

#[test]
fn signed_origin_and_bgra() {
    let area = Area {
        i: -3000,
        j: -100,
        w: 2,
        h: 2,
    };
    let pixels = [
        0x34, 0x12, 0, 0, 11, 12, 13, 0, 2, 3, 4, 255, 0, 0, 255, 255,
    ];
    assert_eq!(
        hex(rgb(&pixels, area, local(area, -3000, -100)).unwrap()),
        "#001234"
    );
    assert_eq!(
        hex(rgb(&pixels, area, local(area, -2999, -99)).unwrap()),
        "#FF0000"
    );
    assert_eq!(rgb(&pixels, area, (-1, 1)), None);
    assert_eq!(rgb(&pixels[..8], area, (1, 1)), None);
    assert_eq!(rgb(&pixels, area, (2, 0)), None);
}

#[test]
fn click_locks_actual_pixel_and_each_code_copies_its_format() {
    unsafe {
        let hwnd = CreateWindowExW(
            0,
            w!("STATIC"),
            w!(""),
            WS_POPUP,
            0,
            0,
            280,
            172,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null_mut()),
            null_mut(),
        );
        assert!(!hwnd.is_null());
        let mut s = synthetic_session();
        s.screen.i = -1920;
        s.screen.j = -180;
        s.work = Area {
            i: 0,
            j: 0,
            w: 280,
            h: 172,
        };
        assert!(s.selection.is_some());
        let point = (180usize, 90usize);
        let offset = (point.1 * s.screen.w as usize + point.0) * 4;
        std::slice::from_raw_parts_mut(s.source.bits.add(offset), 4)
            .copy_from_slice(&[0x92, 0xb3, 0x0a, 255]);
        SESSION.replace(Some(s));
        for (code, expected) in [(false, "#0AB392"), (true, "rgb(10, 179, 146)")] {
            SESSION.with_borrow_mut(|s| {
                let s = s.as_mut().unwrap();
                s.picker = Some(Picker {
                    point: (0, 0),
                    work: s.work,
                    unit: 88,
                    pressed: false,
                    frozen: false,
                    as_rgb: false,
                    failed: false,
                    hover: None,
                });
            });
            let click = |x, y| {
                let pos = (x | y << 16) as isize;
                input_with(hwnd, WM_LBUTTONDOWN, 0, pos, |_, _| unreachable!());
                pos
            };
            let pos = click(point.0, point.1);
            input_with(hwnd, WM_LBUTTONUP, 0, pos, |_, _| unreachable!());
            let (x, y) = SESSION.with_borrow(|s| {
                let p = s.as_ref().unwrap().picker.as_ref().unwrap();
                assert!(p.frozen);
                assert_eq!(p.point, (180, 90));
                let card = p.rect();
                assert!(card.i >= 0 && card.i + card.w <= 280);
                assert!(card.j >= 0 && card.j + card.h <= 172);
                let row = p.code_rows()[usize::from(code)];
                assert_eq!(p.code_at((row.i + row.w, row.j)), None);
                (row.i as usize, row.j as usize)
            });
            let pos = click(x, y);
            input_with(hwnd, WM_LBUTTONUP, 0, pos, |_, content| {
                assert_eq!(content, Content::Text(expected.into()));
                !code
            });
            if code {
                assert!(SESSION.with_borrow(|s| s
                    .as_ref()
                    .unwrap()
                    .picker
                    .as_ref()
                    .unwrap()
                    .failed));
                input_with(hwnd, WM_KEYDOWN, VK_RETURN as usize, 0, |_, content| {
                    assert_eq!(content, Content::Text(expected.into()));
                    true
                });
            }
            assert!(SESSION.with_borrow(|s| s.as_ref().unwrap().picker.is_none()));
        }
        SESSION.take();
        DestroyWindow(hwnd);
    }
}

pub(super) struct Picker {
    point: Point,
    work: Area,
    unit: i32,
    pressed: bool,
    frozen: bool,
    as_rgb: bool,
    failed: bool,
    hover: Option<bool>,
}

fn rgb(bytes: &[u8], screen: Area, p: Point) -> Option<[u8; 3]> {
    if p.0 < 0 || p.1 < 0 || p.0 >= screen.w || p.1 >= screen.h {
        return None;
    }
    let offset = (p.1 as usize * screen.w as usize + p.0 as usize).checked_mul(4)?;
    let bgr = bytes.get(offset..offset + 3)?;
    Some([bgr[2], bgr[1], bgr[0]])
}
fn hex([r, g, b]: [u8; 3]) -> String {
    format!("#{r:02X}{g:02X}{b:02X}")
}
fn local(screen: Area, x: i32, y: i32) -> Point {
    (
        (x - screen.i).clamp(0, screen.w - 1),
        (y - screen.j).clamp(0, screen.h - 1),
    )
}
fn cursor(screen: Area) -> Option<Point> {
    let mut pt = POINT { x: 0, y: 0 };
    (unsafe { GetCursorPos(&mut pt) } != 0).then(|| local(screen, pt.x, pt.y))
}

impl Picker {
    fn fit_unit(&self) -> i32 {
        self.unit.min(self.work.w / 5).min(self.work.h / 4).max(1)
    }

    fn rect(&self) -> Area {
        let u = self.fit_unit();
        let side = |x: i32, start: i32, span: i32, len: i32| {
            let end = start + span - len;
            (if x + u / 2 <= end {
                x + u / 2
            } else {
                x - u / 2 - len
            })
            .clamp(start, end.max(start))
        };
        let (w, h) = (u * 5, u * 4);
        Area {
            i: side(self.point.0, self.work.i, self.work.w, w),
            j: side(self.point.1, self.work.j, self.work.h, h),
            w,
            h,
        }
    }

    fn code_rows(&self) -> [Area; 2] {
        let card = self.rect();
        let u = self.fit_unit();
        [card.j + 13 * u / 10, card.j + 2 * u].map(|j| Area {
            i: card.i + 3 * u,
            j,
            w: 7 * u / 4,
            h: 7 * u / 10,
        })
    }

    fn code_at(&self, point: Point) -> Option<bool> {
        self.code_rows()
            .into_iter()
            .position(|row| row.contains(point))
            .map(|index| index == 1)
    }

    unsafe fn move_to(&mut self, screen: Area, p: Point) {
        self.point = (p.0.clamp(0, screen.w - 1), p.1.clamp(0, screen.h - 1));
        if !self.work.contains(self.point) {
            if let Some((area, unit)) = Session::metrics(screen, self.point) {
                self.work = area;
                self.unit = unit;
            }
        }
    }

    pub(super) unsafe fn paint(&self, dc: HDC, s: &Session) {
        let saved = SaveDC(dc);
        let card = self.rect();
        let (x, y, u) = (card.i, card.j, self.fit_unit());
        let (px, py) = self.point;
        let [r, g, b] = rgb(s.source.pixels(), s.screen, self.point).unwrap_or_default();
        BitBlt(dc, 0, 0, s.screen.w, s.screen.h, s.source.dc, 0, 0, SRCCOPY);
        let brush = GetStockObject(DC_BRUSH);
        let fill = |a: Area, color: u32| {
            SetDCBrushColor(dc, color);
            FillRect(dc, &a.rect(), brush);
        };
        fill(card, 0x352c22);
        let cell = (u / 4).max(4);
        let cx = x + u * 3 / 2 - cell / 2;
        let cy = y + u * 3 / 2 - cell / 2;
        let left = px.min(5);
        let top = py.min(5);
        let w = left + 1 + (s.screen.w - 1 - px).min(5);
        let h = top + 1 + (s.screen.h - 1 - py).min(5);
        SetStretchBltMode(dc, COLORONCOLOR);
        StretchBlt(
            dc,
            cx - left * cell,
            cy - top * cell,
            w * cell,
            h * cell,
            s.source.dc,
            px - left,
            py - top,
            w,
            h,
            SRCCOPY,
        );
        for (pad, color) in [(2, 0), (1, 0xffffff)] {
            SetDCBrushColor(dc, color);
            FrameRect(
                dc,
                &Area {
                    i: cx - pad,
                    j: cy - pad,
                    w: cell + pad * 2,
                    h: cell + pad * 2,
                }
                .rect(),
                brush,
            );
        }
        fill(
            Area {
                i: x + 3 * u,
                j: y + u / 5,
                w: 7 * u / 4,
                h: u,
            },
            u32::from_le_bytes([r, g, b, 0]),
        );
        let font = CreateFontW(
            -u * 13 / 44,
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
            w!("Microsoft YaHei UI"),
        );
        SelectObject(dc, font);
        SetBkMode(dc, TRANSPARENT as i32);
        let text = |a: Area, t: &str, ink: u32| {
            let label: Vec<u16> = t.encode_utf16().collect();
            SetTextColor(dc, ink);
            DrawTextW(
                dc,
                label.as_ptr(),
                label.len() as i32,
                &mut a.rect(),
                DT_CENTER | DT_VCENTER | DT_SINGLELINE,
            );
        };
        for (index, (area, label)) in self
            .code_rows()
            .into_iter()
            .zip([hex([r, g, b]), format!("{r} {g} {b}")])
            .enumerate()
        {
            let hot = self.frozen && self.hover == Some(index == 1);
            if hot {
                fill(area, 0x695747);
            }
            text(
                area,
                &label,
                if hot || index == 0 {
                    0xffffff
                } else {
                    0xeee1d5
                },
            );
        }
        text(
            Area {
                i: x,
                j: y + 3 * u,
                w: 5 * u,
                h: u,
            },
            if self.failed {
                crate::language::text("剪贴板被占用 · 回车重试", "Clipboard busy · Enter retries")
            } else if self.frozen {
                crate::language::text(
                    "点色码复制 · 点外部重取",
                    "Pick HEX or RGB · Click away to reset",
                )
            } else {
                crate::language::text(
                    "单击定色 · 回车复制 HEX",
                    "Click to lock · Enter copies HEX",
                )
            },
            0xe5f3b3,
        );
        RestoreDC(dc, saved);
        DeleteObject(font);
    }
}

pub(super) unsafe fn begin(hwnd: HWND) {
    if GetCapture() == hwnd {
        return;
    }
    GdiFlush();
    SESSION.with_borrow_mut(|session| {
        let Some(s) = session else { return };
        if s.drag.is_some()
            || s.selection.as_ref().is_some_and(|e| {
                e.pending.is_some()
                    || e.current.is_some()
                    || e.transform.is_some()
                    || e.resize.is_some()
            })
        {
            return;
        }
        let point = cursor(s.screen).unwrap_or(s.pointer);
        let mut picker = Picker {
            point,
            work: s.work,
            unit: s.unit,
            pressed: false,
            frozen: false,
            as_rgb: false,
            failed: false,
            hover: None,
        };
        picker.move_to(s.screen, point);
        s.picker = Some(picker);
    });
    SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
}

unsafe fn copy_with(write: impl FnOnce(HWND, Content) -> bool) -> bool {
    let sample = SESSION.with_borrow(|session| {
        let s = session.as_ref()?;
        let picker = s.picker.as_ref()?;
        let color = rgb(s.source.pixels(), s.screen, picker.point)?;
        let [r, g, b] = color;
        Some((
            s.owner,
            Content::Text(if picker.as_rgb {
                format!("rgb({r}, {g}, {b})")
            } else {
                hex(color)
            }),
        ))
    });
    let Some((owner, content)) = sample else {
        return false;
    };
    let ok = write(owner, content);
    SESSION.with_borrow_mut(|session| {
        let Some(s) = session else { return false };
        if !ok {
            if let Some(p) = &mut s.picker {
                p.failed = true;
            }
            return false;
        }
        s.picker = None;
        s.selection.is_none()
    })
}

pub(super) unsafe fn input(hwnd: HWND, msg: u32, w: usize, l: isize) {
    input_with(hwnd, msg, w, l, |owner, content| {
        if crate::clipio::write(owner, &content).is_err() {
            return false;
        }
        crate::history::record_own(owner, content);
        true
    });
}

unsafe fn input_with(
    hwnd: HWND,
    msg: u32,
    w: usize,
    l: isize,
    write: impl FnOnce(HWND, Content) -> bool,
) {
    if msg == WM_KEYDOWN
        && (l & (1 << 30)) != 0
        && !matches!(w as u16, VK_LEFT | VK_RIGHT | VK_UP | VK_DOWN)
    {
        return;
    }
    let mut copy = false;
    let mut damage = None;
    SESSION.with_borrow_mut(|session| {
        let Some(s) = session else { return };
        let Some(p) = &mut s.picker else { return };
        let key = w as u16;
        if msg == WM_RBUTTONDOWN || (msg == WM_KEYDOWN && key == VK_ESCAPE) {
            s.picker = None;
            return;
        }
        let old = p.rect().rect();
        let pos = (l as i16 as i32, (l >> 16) as i16 as i32);
        match msg {
            WM_MOUSEMOVE if p.frozen => {
                p.hover = p.code_at(pos);
                SetCursor(LoadCursorW(
                    null_mut(),
                    if p.hover.is_some() {
                        IDC_HAND
                    } else {
                        IDC_CROSS
                    },
                ));
            }
            WM_MOUSEMOVE => {
                let pt = cursor(s.screen).unwrap_or((l as i16 as i32, (l >> 16) as i16 as i32));
                if p.point != pt {
                    p.failed = false;
                }
                p.move_to(s.screen, pt);
                SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
            }
            WM_LBUTTONDOWN => p.pressed = true,
            WM_LBUTTONUP if std::mem::take(&mut p.pressed) => {
                if !p.frozen {
                    p.move_to(s.screen, pos);
                    p.frozen = true;
                    p.as_rgb = false;
                    p.failed = false;
                } else if let Some(rgb) = p.code_at(pos) {
                    p.as_rgb = rgb;
                    copy = true;
                } else {
                    p.frozen = false;
                    p.as_rgb = false;
                    p.hover = None;
                    p.failed = false;
                    p.move_to(s.screen, pos);
                }
            }
            WM_KEYDOWN => {
                let (x, y) = p.point;
                let target = match key {
                    VK_LEFT => (x - 1, y),
                    VK_RIGHT => (x + 1, y),
                    VK_UP => (x, y - 1),
                    VK_DOWN => (x, y + 1),
                    VK_RETURN | 67 => {
                        copy = true;
                        return;
                    }
                    _ => return,
                };
                p.frozen = false;
                p.as_rgb = false;
                p.hover = None;
                p.failed = false;
                p.move_to(s.screen, target);
            }
            _ => return,
        }
        damage = Some((old, p.rect().rect()));
    });
    if copy {
        if copy_with(write) {
            cancel();
            return;
        }
        damage = None;
    }
    if let Some((a, b)) = damage {
        InvalidateRect(hwnd, &a, 0);
        InvalidateRect(hwnd, &b, 0);
    } else {
        InvalidateRect(hwnd, null_mut(), 0);
    }
}
