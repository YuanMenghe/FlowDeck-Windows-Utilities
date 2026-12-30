use super::{Region, RECT};

pub(super) struct Layout {
    pub bounds: Region,
    pub controls: [Region; 7],
    pub font: i32,
}

impl Region {
    pub(super) fn intersects(self, b: Self) -> bool {
        self.x < b.x + b.w && b.x < self.x + self.w && self.y < b.y + b.h && b.y < self.y + self.h
    }
}

pub(super) fn layout(work: RECT, r: Region, gif: bool, dpi: u32) -> Option<Layout> {
    let width = work.right - work.left;
    let height = work.bottom - work.top;
    let mut dpi = dpi.clamp(96, 768) as i32;
    loop {
        let px = |n: i32| (n * dpi + 48) / 96;
        let gap = px(6);
        let pad = px(4);
        let row = px(34);
        let left = r.x - gap - work.left;
        let right = work.right - (r.x + r.w + gap);
        let mut fallback = None;
        for limit in [width, left.max(right).min(width)] {
            let mut controls = [Region {
                x: 0,
                y: 0,
                w: 0,
                h: 0,
            }; 7];
            let (mut x, mut y, mut w) = (pad, pad, 0);
            for (i, n) in [166, 112, 90, 76, 84, 84, 78]
                .into_iter()
                .take(if gif { 7 } else { 4 })
                .enumerate()
            {
                if x > pad && x + px(n) + pad + 2 > limit {
                    x = pad;
                    y += row + gap;
                }
                controls[i] = Region {
                    x,
                    y,
                    w: px(n),
                    h: row,
                };
                w = w.max(x + px(n) + pad + 2);
                x += px(n) + gap;
            }
            let h = y + row + pad + 2;
            if w > limit || h > height {
                continue;
            }
            let x = r.x.clamp(work.left, work.right - w);
            let y = r.y.clamp(work.top, work.bottom - h);
            let mut bounds = Region { x, y, w, h };
            if r.y - gap - h >= work.top {
                bounds.y = (r.y - gap - h).min(work.bottom - h);
            } else if r.y + r.h + gap + h <= work.bottom {
                bounds.y = (r.y + r.h + gap).max(work.top);
            } else if right >= w {
                bounds.x = (r.x + r.w + gap).max(work.left);
            } else if left >= w {
                bounds.x = (r.x - gap - w).min(work.right - w);
            } else {
                bounds.y = work.top;
            }
            let plan = Layout {
                bounds,
                controls,
                font: px(14),
            };
            if !bounds.intersects(r) {
                return Some(plan);
            }
            fallback.get_or_insert(plan);
        }
        if fallback.is_some() || dpi == 96 {
            return fallback;
        }
        dpi = (dpi - 12).max(96);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scaled_controls_fit_on_portrait_and_negative_displays() {
        for dpi in [96, 120, 144, 192, 288] {
            for gif in [false, true] {
                for width in [320, 720, 1920] {
                    let work = RECT {
                        left: -width,
                        top: -160,
                        right: 0,
                        bottom: 800,
                    };
                    let r = Region {
                        x: -width,
                        y: -160,
                        w: width,
                        h: 960,
                    };
                    let p = layout(work, r, gif, dpi).unwrap();
                    let b = p.bounds;
                    assert!(
                        b.intersects(r)
                            && b.x >= -width
                            && b.x + b.w <= 0
                            && b.y >= -160
                            && b.y + b.h <= 800
                    );
                    for (i, c) in p.controls.iter().take(if gif { 7 } else { 4 }).enumerate() {
                        assert!(
                            c.x > 0
                                && c.y > 0
                                && c.w > 0
                                && c.h > 0
                                && c.x + c.w <= b.w - 2
                                && c.y + c.h <= b.h - 2
                        );
                        assert!(p.controls[..i].iter().all(|v| !v.intersects(*c)));
                    }
                    if width == 1920 {
                        assert_eq!(p.font, (14 * dpi as i32 + 48) / 96);
                    }
                }
            }
        }
    }
    #[test]
    fn prefers_free_space_even_when_side_requires_wrapping() {
        let work = RECT {
            left: -1000,
            top: 0,
            right: 0,
            bottom: 900,
        };
        for (x, y, w, h) in [
            (-1000, 0, 680, 900),
            (-680, 0, 680, 900),
            (-1000, 0, 1000, 500),
            (-1000, 400, 1000, 500),
        ] {
            let r = Region { x, y, w, h };
            let p = layout(work, r, true, 144).unwrap();
            assert!(!p.bounds.intersects(r));
            assert_eq!(p.font, 21);
        }
    }
}
