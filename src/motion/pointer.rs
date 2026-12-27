//! Optional effects on GIF frames, before redactions. Never install input hooks.
use super::*;
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{VK_LBUTTON, VK_RBUTTON};

#[derive(Default)]
pub(super) struct Pointer {
    halo: bool,
    trail: bool,
    samples: std::collections::VecDeque<(i32, i32)>,
    clicks: [Option<(i32, i32, u64)>; 4],
}
impl Pointer {
    #[cfg(test)]
    pub(super) fn pending_clicks(&self) -> usize {
        self.clicks.iter().flatten().count()
    }
    pub(super) fn clear(&mut self) {
        self.samples.clear();
        self.clicks.fill(None);
    }
    pub(super) fn enabled(&self) -> bool {
        self.halo
    }
    pub(super) fn press(&mut self, r: Region, p: POINT, now: u64) {
        let x = p.x.saturating_sub(r.x);
        let y = p.y.saturating_sub(r.y);
        if !self.halo || !(0..r.w).contains(&x) || !(0..r.h).contains(&y) {
            return;
        }
        self.clicks.rotate_left(1);
        self.clicks[3] = Some((x, y, now));
    }
    fn rings(&mut self, r: Region, pixels: &mut [u8], now: u64) {
        for click in &mut self.clicks {
            let Some((x, y, start)) = *click else {
                continue;
            };
            let age = now.saturating_sub(start);
            if age >= 360 {
                *click = None;
                continue;
            }
            let radius = 10 + (age / 18) as i32;
            let alpha = 230 - (age * 190 / 360) as i32;
            for j in (y - radius).max(0)..=(y + radius).min(r.h - 1) {
                for i in (x - radius).max(0)..=(x + radius).min(r.w - 1) {
                    let d = (i - x).pow(2) + (j - y).pow(2);
                    if d > radius * radius || d < (radius - 3).pow(2) {
                        continue;
                    }
                    let index = 4 * (j * r.w + i) as usize;
                    for (dst, src) in pixels[index..index + 3].iter_mut().zip([72, 111, 250]) {
                        *dst = ((*dst as i32 * (255 - alpha) + src * alpha + 127) / 255) as u8;
                    }
                }
            }
        }
    }
    pub(super) fn toggle(&mut self, id: usize) -> *const u16 {
        if id == 5 {
            self.halo = !self.halo;
            self.clicks.fill(None);
            if self.halo {
                crate::language::wide!("高亮 开", "Halo on")
            } else {
                crate::language::wide!("高亮 关", "Halo off")
            }
        } else {
            self.trail = !self.trail;
            self.samples.clear();
            if self.trail {
                crate::language::wide!("轨迹 开", "Trail on")
            } else {
                crate::language::wide!("轨迹 关", "Trail off")
            }
        }
    }
    pub(super) unsafe fn sample(&mut self, r: Region, pixels: &mut [u8], now: u64) {
        if !self.halo && !self.trail {
            return;
        }
        let mut cursor: CURSORINFO = zeroed();
        cursor.cbSize = size_of::<CURSORINFO>() as u32;
        if GetCursorInfo(&mut cursor) == 0 || cursor.flags != CURSOR_SHOWING {
            self.samples.clear();
            return self.rings(r, pixels, now);
        }
        let p = cursor.ptScreenPos;
        let pressed = self.halo
            && (GetAsyncKeyState(VK_LBUTTON as i32) < 0 || GetAsyncKeyState(VK_RBUTTON as i32) < 0);
        self.render(r, pixels, p.x, p.y, pressed);
        self.rings(r, pixels, now);
    }
    fn render(&mut self, r: Region, pixels: &mut [u8], x: i32, y: i32, pressed: bool) {
        let (x, y) = (x.saturating_sub(r.x), y.saturating_sub(r.y));
        if x < 0 || y < 0 || x >= r.w || y >= r.h {
            return self.samples.clear();
        }
        let mut dot = |cx: i32, cy: i32, radius: i32, color: [u8; 3], alpha: i32, ring: bool| {
            for j in (cy - radius).max(0)..=(cy + radius).min(r.h - 1) {
                for i in (cx - radius).max(0)..=(cx + radius).min(r.w - 1) {
                    let d = (i - cx).pow(2) + (j - cy).pow(2);
                    if d > radius * radius {
                        continue;
                    }
                    let k = if ring && d < (radius - 2).pow(2) {
                        alpha / 5
                    } else {
                        alpha
                    };
                    let start = 4 * (j * r.w + i) as usize;
                    for (dst, src) in pixels[start..start + 3].iter_mut().zip(color) {
                        *dst = ((*dst as i32 * (255 - k) + src as i32 * k + 127) / 255) as u8;
                    }
                }
            }
        };
        if self.trail {
            if self.samples.len() == 7 {
                self.samples.pop_front();
            }
            self.samples.push_back((x, y));
            let mut prev = None;
            for (n, &(a, b)) in self.samples.iter().enumerate() {
                let (u, v) = prev.unwrap_or((a, b));
                let steps = (a - u).abs().max((b - v).abs());
                let count = if steps > 180 { 1 } else { (steps / 3).max(1) };
                for t in 1..=count {
                    dot(
                        u + (a - u) * t / count,
                        v + (b - v) * t / count,
                        3,
                        [230, 148, 58],
                        45 + n as i32 * 28,
                        false,
                    );
                }
                prev = Some((a, b));
            }
        }
        if self.halo {
            dot(
                x,
                y,
                if pressed { 13 } else { 18 },
                if pressed {
                    [72, 111, 250]
                } else {
                    [26, 193, 255]
                },
                226,
                true,
            );
            dot(x, y, 3, [255; 3], 255, false);
            dot(x, y, 2, [74, 58, 40], 255, false);
        }
    }
}

#[test]
fn short_click_between_frames() {
    let r = Region {
        x: -500,
        y: -100,
        w: 192,
        h: 96,
    };
    let p = POINT { x: -460, y: -60 };
    let mut movie = Movie::new(192, 96).unwrap();
    let effect = &mut movie.pointer;
    let blank = vec![255; 192 * 96 * 4];
    let mut frame = blank.clone();
    effect.press(r, p, 20);
    effect.toggle(5);
    effect.press(r, POINT { x: -501, y: -60 }, 30);
    effect.rings(r, &mut frame, 100);
    assert_eq!(frame, blank);
    effect.press(r, p, 133);
    // By the next tick the mouse was released and already moved outside.
    effect.render(r, &mut frame, 0, 0, false);
    effect.rings(r, &mut frame, 200);
    let pixel = |x: usize, y: usize| 4 * (192 * y + x);
    assert_ne!(frame[pixel(53, 40)], 255);
    assert_eq!(frame[pixel(40, 40)], 255);
    assert_eq!(frame[pixel(128, 40)], 255);
    frame.fill(255);
    effect.rings(r, &mut frame, 493);
    assert_eq!(frame, blank);
    for i in 0..8 {
        effect.press(r, p, 500 + i);
    }
    assert_eq!(effect.clicks.iter().flatten().count(), 4);
    effect.toggle(6);
    assert_eq!(effect.clicks.iter().flatten().count(), 4);
    effect.toggle(5);
    assert!(effect.clicks.iter().all(Option::is_none));
    effect.toggle(5);
    effect.press(r, p, 600);
    assert!(movie.toggle(650));
    assert!(movie.pointer.clicks.iter().all(Option::is_none));
}

#[test]
fn gif_pointer_frames() {
    let r = Region {
        x: -640,
        y: -120,
        w: 256,
        h: 96,
    };
    let blank = vec![255; 256 * 96 * 4];
    let mut m = Movie::new(256, 96).unwrap();
    let frame = |m: &mut Movie, x: i32, y: i32, down: bool| {
        let mut pixels = blank.clone();
        m.pointer.render(r, &mut pixels, r.x + x, r.y + y, down);
        pixels
    };
    assert_eq!(frame(&mut m, 40, 40, false), blank);
    m.pointer.toggle(5);
    let normal = frame(&mut m, 40, 40, false);
    assert_ne!(normal, blank);
    assert_ne!(frame(&mut m, 40, 40, true), normal);
    for (x, y) in [(0, 0), (255, 0), (255, 95), (0, 95)] {
        assert_ne!(frame(&mut m, x, y, true), blank);
    }
    m.pointer.toggle(5);
    m.pointer.toggle(6);
    for i in 0..12 {
        frame(&mut m, 10 + i * 20, 48, false);
    }
    assert_eq!(m.pointer.samples.len(), 7);
    assert_eq!(frame(&mut m, 256, 48, false), blank);
    assert!(m.pointer.samples.is_empty());
    frame(&mut m, 130, 60, false);
    assert!(m.toggle(10));
    assert!(m.pointer.samples.is_empty());
    assert!(!m.toggle(110));
    m.pointer.toggle(6);
    assert_eq!(frame(&mut m, 110, 42, false), blank);
    m.pointer.toggle(5);
    m.pointer.toggle(6);
    let mut expected = vec![];
    for i in 0..24 {
        if i == 6 || i == 8 {
            m.pointer.press(
                r,
                POINT {
                    x: r.x + 75,
                    y: r.y + 58,
                },
                i as u64 * 100 - 50,
            );
        }
        if i == 21 {
            m.pointer.toggle(5);
            m.pointer.toggle(6);
        }
        let mut raw = frame(
            &mut m,
            24 + i * 10,
            48 + (i - 10).abs() * 2,
            (9..12).contains(&i),
        );
        m.pointer.rings(r, &mut raw, i as u64 * 100);
        m.capture(&mut raw, 200 + i as u64 * 100).unwrap();
        if expected.last() != Some(&m.pending) {
            expected.push(m.pending.clone());
        }
    }
    let bytes = m.finish(2600).unwrap();
    let mut decoder = gif::Decoder::new(&bytes[..]).unwrap();
    let mut canvas = vec![0; 256 * 96];
    for pixels in expected {
        let patch = decoder.read_next_frame().unwrap().unwrap();
        for (j, row) in patch.buffer.chunks_exact(patch.width as usize).enumerate() {
            let start = (patch.top as usize + j) * 256 + patch.left as usize;
            canvas[start..start + row.len()].copy_from_slice(row);
        }
        assert!(canvas == pixels);
    }
    assert!(decoder.read_next_frame().unwrap().is_none());
    assert!(canvas.iter().all(|&p| p == 255));
    if let Some(dest) = std::env::var_os("FD_POINTER_PREVIEW") {
        let mut f = std::fs::File::create_new(dest).unwrap();
        std::io::Write::write_all(&mut f, &bytes).unwrap();
    }
}
