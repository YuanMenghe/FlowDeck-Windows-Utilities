//! A frame maps displayed pixels back to a single immutable source image.
use super::*;

#[derive(Clone, Copy, Debug, PartialEq)]
struct Frame {
    // Offset of the frame centre in half-pixels, independent of desktop zoom.
    centre: (i64, i64),
    origin: i64,
    dx: i64,
    dy: i64,
    w: u32,
    h: u32,
    light: i16,
}

#[derive(Clone, Default)]
pub(super) struct State {
    base: Option<Arc<Content>>,
    steps: Vec<Frame>,
}

impl Frame {
    fn initial(w: u32, h: u32) -> Self {
        Self {
            centre: (0, 0),
            origin: 0,
            dx: 1,
            dy: w as i64,
            w,
            h,
            light: 0,
        }
    }
    fn index(self, x: u32, y: u32) -> i64 {
        self.origin + self.dx * x as i64 + self.dy * y as i64
    }
    fn change(mut self, id: i32, area: Option<(u32, u32, u32, u32)>) -> Option<Self> {
        match id {
            20 => {
                let (x, y, w, h) = area?;
                if w == 0 || h == 0 || x.checked_add(w)? > self.w || y.checked_add(h)? > self.h {
                    return None;
                }
                self.origin = self.index(x, y);
                self.centre.0 += 2 * x as i64 + w as i64 - self.w as i64;
                self.centre.1 += 2 * y as i64 + h as i64 - self.h as i64;
                self.w = w;
                self.h = h;
            }
            21 | 22 => {
                if id == 21 {
                    self.origin = self.index(0, self.h - 1);
                    (self.dx, self.dy) = (-self.dy, self.dx);
                } else {
                    self.origin = self.index(self.w - 1, 0);
                    (self.dx, self.dy) = (self.dy, -self.dx);
                }
                std::mem::swap(&mut self.w, &mut self.h);
            }
            23 => {
                self.origin = self.index(self.w - 1, 0);
                self.dx = -self.dx;
            }
            24 => {
                self.origin = self.index(0, self.h - 1);
                self.dy = -self.dy;
            }
            25 => self.light = (self.light + 10).min(100),
            26 => self.light = (self.light - 10).max(-100),
            27 => self.light = 0,
            _ => return None,
        }
        Some(self)
    }
    fn render(self, src: &[u8]) -> Option<Content> {
        let mut out = Vec::new();
        out.try_reserve_exact(self.w as usize * self.h as usize * 4)
            .ok()?;
        let delta = self.light * 255 / 100;
        let mut lut = [0u8; 256];
        for (i, value) in lut.iter_mut().enumerate() {
            *value = (i as i16 + delta).clamp(0, 255) as u8;
        }
        for y in 0..self.h {
            for x in 0..self.w {
                let offset = usize::try_from(self.index(x, y)).ok()?.checked_mul(4)?;
                let pixel = src.get(offset..offset + 4)?;
                out.extend_from_slice(&[
                    lut[pixel[0] as usize],
                    lut[pixel[1] as usize],
                    lut[pixel[2] as usize],
                    pixel[3],
                ]);
            }
        }
        Some(Content::Image {
            width: self.w,
            height: self.h,
            bgra: out,
        })
    }
}

pub(super) unsafe fn menu(parent: HMENU, p: &Pin) {
    let sub = CreatePopupMenu();
    if sub.is_null() {
        return;
    }
    let light = p.changes.steps.last().map_or(0, |f| f.light);
    for (id, caption) in [
        (20, crate::language::text("框选裁剪…\tC", "Crop…\tC")),
        (
            21,
            crate::language::text("顺时针旋转 90°\tR", "Rotate right 90°\tR"),
        ),
        (
            22,
            crate::language::text("逆时针旋转 90°\tShift+R", "Rotate left 90°\tShift+R"),
        ),
        (
            23,
            crate::language::text("左右镜像\tH", "Flip horizontally\tH"),
        ),
        (
            24,
            crate::language::text("上下镜像\tV", "Flip vertically\tV"),
        ),
        (25, crate::language::text("提亮 10%\t+", "Brighten 10%\t+")),
        (26, crate::language::text("调暗 10%\t-", "Darken 10%\t-")),
        (27, crate::language::text("恢复亮度", "Reset brightness")),
        (
            28,
            crate::language::text("撤销调整\tCtrl+Z", "Undo adjustment\tCtrl+Z"),
        ),
        (
            29,
            crate::language::text("还原全部调整", "Reset all adjustments"),
        ),
    ] {
        if matches!(id, 21 | 23 | 25 | 28) {
            AppendMenuW(sub, MF_SEPARATOR, 0, null());
        }
        let disabled = match id {
            25 => light == 100,
            26 => light == -100,
            27 => light == 0,
            28 | 29 => p.changes.steps.is_empty(),
            _ => false,
        };
        let label: Vec<_> = caption.encode_utf16().chain([0]).collect();
        AppendMenuW(
            sub,
            if disabled { MF_GRAYED } else { MF_STRING },
            id,
            label.as_ptr(),
        );
    }
    let title = if p.locked.get() {
        crate::language::text("图像调整 · 请先解锁", "Unlock to adjust image").to_owned()
    } else {
        format!(
            "{} {light:+}%",
            crate::language::text("图像调整   亮度", "Adjust image   Brightness")
        )
    };
    let wide: Vec<u16> = title.encode_utf16().chain([0]).collect();
    if AppendMenuW(
        parent,
        MF_POPUP | if p.locked.get() { MF_GRAYED } else { 0 },
        sub as usize,
        wide.as_ptr(),
    ) == 0
    {
        DestroyMenu(sub);
    }
}

pub(super) unsafe fn shortcut(h: HWND, p: &Pin, key: usize, l: isize) -> bool {
    let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
    let id = match key {
        90 if ctrl => 28,
        _ if ctrl => return false,
        67 => 20,
        82 if GetKeyState(VK_SHIFT as i32) < 0 => 22,
        82 => 21,
        72 => 23,
        86 => 24,
        187 | 107 => 25,
        189 | 109 => 26,
        _ => return false,
    };
    if l & (1 << 30) == 0 {
        command(h, p, id);
    }
    true
}
pub(super) unsafe fn command(h: HWND, p: &Pin, id: i32) {
    if p.locked.get() {
        return;
    }
    if id == 20 {
        read::begin_crop(h, p)
    } else {
        apply(h, p, id, None)
    }
}
pub(super) unsafe fn crop(h: HWND, p: &Pin, area: (u32, u32, u32, u32)) {
    apply(h, p, 20, Some(area));
}
unsafe fn apply(h: HWND, p: &Pin, id: i32, area: Option<(u32, u32, u32, u32)>) {
    if p.locked.get() || p.draft.borrow().is_some() || p.selection.get().is_some() {
        return;
    }
    let mut state = p.changes.clone();
    let base = state.base.clone().unwrap_or_else(|| p.image.clone());
    let Content::Image {
        width,
        height,
        bgra,
    } = base.as_ref()
    else {
        return;
    };
    let initial = Frame::initial(*width, *height);
    let current = state.steps.last().copied().unwrap_or(initial);
    match id {
        28 => {
            state.steps.pop();
        }
        29 => state.steps.clear(),
        _ => {
            let Some(next) = current.change(id, area) else {
                return;
            };
            if next == current {
                return;
            }
            if state.steps.len() >= 32 {
                state.steps.remove(0);
            }
            state.steps.push(next);
        }
    }
    let frame = state.steps.last().copied().unwrap_or(initial);
    if current == frame && id != 29 {
        return;
    }
    let image = if frame == initial {
        base.clone()
    } else {
        let Some(result) = frame.render(bgra) else {
            MessageBoxW(
                h,
                crate::language::wide!(
                    "无法生成调整后的图像，原图已保留。",
                    "Could not apply changes. Original kept."
                ),
                w!("FlowDeck"),
                MB_ICONWARNING,
            );
            return;
        };
        Arc::new(result)
    };
    state.base = (!state.steps.is_empty()).then_some(base);
    let mut rect: RECT = zeroed();
    if GetWindowRect(h, &mut rect) == 0 {
        return;
    }
    let zoom = p.zoom.get().min(32767. / frame.w.max(frame.h) as f64).min(
        (16_777_216.0 / (frame.w as f64 * frame.h as f64))
            .sqrt()
            .max(1.),
    );
    let w = (frame.w as f64 * zoom).round().max(1.) as i32;
    let height = (frame.h as f64 * zoom).round().max(1.) as i32;
    let offset =
        |centre: i64, size: i32, z: f64| ((centre as f64 * z - size as f64) / 2.).round() as i32;
    let x = rect.left + offset(frame.centre.0, w, zoom)
        - offset(current.centre.0, rect.right - rect.left, p.zoom.get());
    let y = rect.top + offset(frame.centre.1, height, zoom)
        - offset(current.centre.1, rect.bottom - rect.top, p.zoom.get());
    stop_drag(h, p);
    let updated = Rc::new(Pin {
        hover: Cell::new(None),
        pressed: Cell::new(None),
        image,
        changes: state,
        selection: Cell::new(None),
        draft: RefCell::new(None),
        zoom: Cell::new(zoom),
        alpha: p.alpha.clone(),
        locked: p.locked.clone(),
        drag: Cell::new(None),
    });
    if SetWindowPos(
        h,
        null_mut(),
        x,
        y,
        w,
        height,
        SWP_NOACTIVATE | SWP_NOZORDER,
    ) == 0
    {
        return;
    }
    PINS.with_borrow_mut(|pins| {
        if let Some(entry) = pins.get_mut(&h).filter(|v| std::ptr::eq(v.as_ref(), p)) {
            *entry = updated;
        }
    });
    InvalidateRect(h, null(), 0);
}

#[test]
fn transforms_preserve_channels() {
    let src: Vec<u8> = (1..=6).flat_map(|n| [n, 250, 0, n * 10]).collect();
    let initial = Frame::initial(3, 2);
    let data = |frame: Frame| {
        let Content::Image { bgra, .. } = frame.render(&src).unwrap() else {
            panic!()
        };
        bgra
    };
    for (id, expected) in [
        (21, [4, 1, 5, 2, 6, 3]),
        (22, [3, 6, 2, 5, 1, 4]),
        (23, [3, 2, 1, 6, 5, 4]),
        (24, [4, 5, 6, 1, 2, 3]),
    ] {
        let frame = initial.change(id, None).unwrap();
        let bytes = data(frame);
        assert_eq!(
            bytes.chunks_exact(4).map(|p| p[0]).collect::<Vec<_>>(),
            expected
        );
        assert!(bytes.chunks_exact(4).all(|p| p[3] == p[0] * 10));
        assert_eq!(
            frame.change(
                if id == 21 {
                    22
                } else if id == 22 {
                    21
                } else {
                    id
                },
                None
            ),
            Some(initial)
        );
    }
    let up = initial.change(25, None).unwrap();
    assert_eq!(&data(up)[..4], &[26, 255, 25, 10]);
    assert_eq!(data(up.change(26, None).unwrap()), src);
    assert_eq!(data(up.change(27, None).unwrap()), src);
    assert!(initial.change(20, Some((2, 1, 2, 1))).is_none());
}

#[test]
fn transformed_pin_roundtrip() {
    unsafe {
        let src: Vec<u8> = (0..80 * 60)
            .flat_map(|i| [(i % 80) as u8, (i / 80) as u8, 240, 255])
            .collect();
        assert!(display(
            80,
            60,
            src.clone(),
            -28000,
            -28000,
            1.5,
            153,
            false
        ));
        let h = PINS.with_borrow(|pins| *pins.keys().next().unwrap());
        let pin = || PINS.with_borrow(|pins| pins[&h].clone());
        let snap = || snapshot(h, &pin()).unwrap();
        let original = snap();
        let key = |k| {
            SendMessageW(h, WM_KEYDOWN, k, 0);
        };
        let drag = || {
            SendMessageW(h, WM_LBUTTONDOWN, 0, 61 | (46 << 16));
            SendMessageW(h, WM_MOUSEMOVE, 0, 15 | (9 << 16));
            SendMessageW(h, WM_LBUTTONUP, 0, 15 | (9 << 16));
        };
        key(67);
        key(VK_ESCAPE as usize);
        assert_eq!(snap(), original);
        key(67);
        drag();
        let cropped = snap();
        assert_eq!(&cropped[4..12], &[31, 0, 0, 0, 25, 0, 0, 0]);
        assert_eq!(&cropped[30..34], &[10, 6, 240, 255]);
        assert_eq!(&cropped[cropped.len() - 4..], &[40, 30, 240, 255]);
        command(h, &pin(), 28);
        assert_eq!(snap(), original);
        key(67);
        drag();
        command(h, &pin(), 21);
        key(72);
        key(187);
        let changed = snap();
        assert_eq!(&changed[4..12], &[25, 0, 0, 0, 31, 0, 0, 0]);
        assert_eq!(&changed[30..34], &[35, 31, 255, 255]);
        assert_eq!(pin().zoom.get(), 1.5);
        assert_eq!(pin().alpha.get(), 153);
        let png = crate::export::png(25, 31, &changed[30..]).unwrap();
        assert_eq!(&png[16..24], &[0, 0, 0, 25, 0, 0, 0, 31]);
        pin().locked.set(true);
        let locked = snap();
        assert_eq!(locked[29], 1);
        key(86);
        assert!(snap() == locked);
        pin().locked.set(false);
        assert!(snap() == changed);
        command(h, &pin(), 29);
        assert!(snap() == original);
        for _ in 0..4 {
            command(h, &pin(), 21);
        }
        assert!(snap() == original);
        for _ in 0..40 {
            command(h, &pin(), 23);
        }
        assert_eq!(pin().changes.steps.len(), 32);
        assert!(snap() == original);
        command(h, &pin(), 29);
        assert!(pin().changes.base.is_none());
        DestroyWindow(h);
    }
}
