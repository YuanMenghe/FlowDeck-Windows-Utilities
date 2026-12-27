//! All points are physical pixel centers relative to a top-down, packed BGRA selection.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Tool {
    Rect,
    Arrow,
    ReverseArrow,
    DoubleArrow,
    Blur,
    Pen,
    Mosaic,
    Brush,
    Oval,
    Rounded,
    Polygon,
    Line,
    Fill,
    Highlight,
    Tint,
    Text,
    Bubble,
    Number,
    Select,
    Eraser,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Style {
    pub width: u8,
    pub rgb: u32,
    pub block: u8,
    pub brush: u8,
    pub font: u8,
    pub size: u8,
    pub opacity: u8,
    pub dashed: bool,
    pub solid: bool,
    pub translucent: bool,
    // Sequence this marker belonged to when it was placed.
    pub number_letter_sequence: bool,
    pub outline: Option<u32>,
}
impl Default for Style {
    fn default() -> Self {
        Self {
            width: 3,
            rgb: 0xed3541,
            block: 14,
            brush: 38,
            font: 0,
            size: 24,
            opacity: 40,
            dashed: false,
            solid: false,
            translucent: false,
            number_letter_sequence: false,
            outline: None,
        }
    }
}

#[derive(Clone, Debug)]
pub struct Mark {
    pub text: String,
    pub style: Style,
    pub tool: Tool,
    pub points: Vec<(i32, i32)>,
}

pub fn corner_radius(w: f64, h: f64) -> f64 {
    (w.min(h) * 0.25).min(24.)
}

impl Mark {
    pub fn bend(&mut self) {
        let n = self.points.len();
        if matches!(self.tool, Tool::Line | Tool::Polygon)
            && n >= 2
            && self.points[n - 2] != self.points[n - 1]
        {
            self.points.push(self.points[n - 1]);
        }
    }
    pub fn move_to(&mut self, q: (i32, i32)) {
        match self.tool {
            Tool::Number | Tool::Text | Tool::Bubble => return,
            Tool::Line | Tool::Polygon if self.points.len() > 1 => {
                *self.points.last_mut().unwrap() = q;
                return;
            }
            Tool::Pen | Tool::Brush | Tool::Highlight => {}
            _ => self.points.truncate(1),
        }
        if self.points.last() != Some(&q) {
            self.points.push(q)
        }
    }
    pub fn finish_path(&mut self) -> bool {
        if matches!(self.tool, Tool::Line | Tool::Polygon) {
            self.points.dedup();
        }
        if self.tool != Tool::Polygon {
            return true;
        }
        if self.points.first() == self.points.last() {
            self.points.pop();
        }
        if self.points.len() < 3 {
            return false;
        }
        let (x, y) = self.points[0];
        let delta = |(u, v): (i32, i32)| (u as i128 - x as i128, v as i128 - y as i128);
        let (a, b) = delta(self.points[1]);
        self.points[2..].iter().any(|&p| {
            let (c, d) = delta(p);
            a * d != b * c
        })
    }
}

fn bytes(w: u32, h: u32) -> Option<usize> {
    (w as usize).checked_mul(h as usize)?.checked_mul(4)
}

struct RasterArea {
    xs: std::ops::Range<usize>,
    ys: std::ops::Range<usize>,
    stride: usize,
}

impl RasterArea {
    fn for_mark(w: u32, h: u32, mark: &Mark) -> Option<Self> {
        let width = i64::from(mark.style.width);
        let pad = match mark.tool {
            // Text and callouts use layout and font metrics.
            Tool::Text | Tool::Number | Tool::Bubble => return None,
            Tool::Arrow | Tool::ReverseArrow | Tool::DoubleArrow => 16 + 4 * width,
            Tool::Brush => i64::from(mark.style.brush) / 2 + i64::from(mark.style.block.max(2)) + 2,
            Tool::Highlight => i64::from(mark.style.width.saturating_mul(4)) + 2,
            _ => width + 2,
        };
        let &(x, y) = mark.points.first()?;
        let (left, top, right, bottom) = mark
            .points
            .iter()
            .fold((x, y, x, y), |(l, t, r, b), &(x, y)| {
                (l.min(x), t.min(y), r.max(x), b.max(y))
            });
        let span = |lo: i32, hi: i32, limit: u32| {
            let limit = i64::from(limit);
            (i64::from(lo) - pad).clamp(0, limit) as usize
                ..(i64::from(hi) + pad + 1).clamp(0, limit) as usize
        };
        Some(Self {
            xs: span(left, right, w),
            ys: span(top, bottom, h),
            stride: bytes(w, 1)?,
        })
    }

    fn rows(&self) -> impl Iterator<Item = std::ops::Range<usize>> + '_ {
        self.ys.clone().map(|y| {
            let row = y * self.stride;
            row + self.xs.start * 4..row + self.xs.end * 4
        })
    }

    fn copy_pixels(&self, image: &[u8]) -> Vec<u8> {
        let mut pixels = Vec::with_capacity(self.xs.len() * self.ys.len() * 4);
        for row in self.rows() {
            pixels.extend_from_slice(&image[row]);
        }
        pixels
    }
}

/// Draw one pending stroke without allocating a second copy of the canvas.
pub(crate) fn with_preview(
    image: &mut [u8],
    w: u32,
    h: u32,
    mark: &Mark,
    show: impl FnOnce(&[u8]),
) {
    if bytes(w, h) != Some(image.len()) || mark.points.is_empty() {
        return show(image);
    }
    let Some(area) = RasterArea::for_mark(w, h, mark) else {
        let mut pixels = image.to_vec();
        apply(&mut pixels, w, h, mark);
        return show(&pixels);
    };
    let saved = area.copy_pixels(image);
    apply(image, w, h, mark);
    show(image);
    let mut offset = 0;
    for row in area.rows() {
        let end = offset + row.len();
        image[row].copy_from_slice(&saved[offset..end]);
        offset = end;
    }
}

/// Reject partial or empty selections. GDI screen buffers may have unused alpha.
pub fn crop(
    bgra: &[u8],
    w: u32,
    h: u32,
    x: u32,
    y: u32,
    width: u32,
    height: u32,
) -> Option<Vec<u8>> {
    if width == 0
        || height == 0
        || x.checked_add(width)? > w
        || y.checked_add(height)? > h
        || bgra.len() != bytes(w, h)?
    {
        return None;
    }
    let len = bytes(width, height)?;
    let stride = bytes(w, 1)?;
    let row_len = bytes(width, 1)?;
    let mut result = Vec::new();
    result.try_reserve_exact(len).ok()?;
    for row in y..y + height {
        let start = row as usize * stride + x as usize * 4;
        result.extend_from_slice(&bgra[start..start + row_len]);
    }
    for pixel in result.chunks_exact_mut(4) {
        pixel[3] = 255;
    }
    Some(result)
}

struct Canvas<'a> {
    phase: f64,
    style: Style,
    data: &'a mut [u8],
    w: usize,
    h: usize,
}

impl Canvas<'_> {
    /// Round line caps and a one-pixel coverage ramp. Scan only the strip
    /// around the dominant axis, even for diagonals spanning a large monitor.
    fn line(&mut self, a: (f64, f64), b: (f64, f64)) {
        let (dx, dy) = (b.0 - a.0, b.1 - a.1);
        let len_sq = dx * dx + dy * dy;
        let length = len_sq.sqrt();
        let unit = (self.style.width as f64).max(2.);
        let phase = self.phase;
        self.phase = (phase + length) % (6. * unit);
        let swap = dy.abs() > dx.abs();
        let (u, v, du, dv, major, minor) = if swap {
            (a.1, a.0, dy, dx, self.h, self.w)
        } else {
            (a.0, a.1, dx, dy, self.w, self.h)
        };
        let radius = (self.style.width as f64 + 1.) / 2.;
        let first = (u.min(u + du) - radius).floor() as usize;
        let last = ((u.max(u + du) + radius).ceil() as usize).min(major);
        let slope = if du == 0. { 0. } else { dv / du };
        for i in first..last {
            let axis = i as f64 - u;
            let center = v + axis * slope;
            let lo = (center - radius * 1.5).floor() as usize;
            let hi = ((center + radius * 1.5).ceil() as usize).min(minor);
            for j in lo..hi {
                let offset = j as f64 - v;
                let t = if len_sq == 0. {
                    0.
                } else {
                    ((axis * du + offset * dv) / len_sq).clamp(0., 1.)
                };
                let d2 = (axis - t * du).powi(2) + (offset - t * dv).powi(2);
                if d2 >= radius * radius
                    || (self.style.dashed && (phase + t * length) % (6. * unit) > 3.6 * unit)
                {
                    continue;
                }
                let coverage = (radius - d2.sqrt()).min(1.);
                let (x, y) = if swap { (j, i) } else { (i, j) };
                let base = 4 * (y * self.w + x);
                let pixel = &mut self.data[base..base + 4];
                for c in 0..3 {
                    let ink = self.style.rgb.to_le_bytes()[c] as f64;
                    pixel[c] = (pixel[c] as f64 * (1. - coverage) + ink * coverage).round() as u8;
                }
                pixel[3] = 255;
            }
        }
    }

    // Separable moving average. Read only the selected rectangle and reuse
    // one scanline for both passes so a large selection needs no second image.
    fn blur(&mut self, a: (i32, i32), b: (i32, i32)) {
        let span = |u: i32, v: i32, max: usize| {
            (u.min(v).max(0) as usize)..((u.max(v) as i64 + 1).max(0) as usize).min(max)
        };
        let xs = span(a.0, b.0, self.w);
        let ys = span(a.1, b.1, self.h);
        if xs.is_empty() || ys.is_empty() {
            return;
        }
        let radius = (self.style.block as usize / 2).max(1);
        let mut row = vec![[0u8; 3]; xs.len().max(ys.len())];
        let origin = ys.start * self.w + xs.start;
        for (count, len, stride, step) in [
            (ys.len(), xs.len(), self.w, 1),
            (xs.len(), ys.len(), 1, self.w),
        ] {
            for j in 0..count {
                let index = |i: usize| 4 * (origin + j * stride + i * step);
                for i in 0..len {
                    row[i].copy_from_slice(&self.data[index(i)..index(i) + 3]);
                }
                let mut sum = [0u32; 3];
                let mut end = 0;
                for i in 0..len {
                    while end < len && end <= i + radius {
                        for k in 0..3 {
                            sum[k] += row[end][k] as u32;
                        }
                        end += 1;
                    }
                    if i > radius {
                        for k in 0..3 {
                            sum[k] -= row[i - radius - 1][k] as u32;
                        }
                    }
                    let n = (end - i.saturating_sub(radius)) as u32;
                    for k in 0..3 {
                        self.data[index(i) + k] = ((sum[k] + n / 2) / n) as u8;
                    }
                }
            }
        }
    }

    fn mosaic(&mut self, a: (i32, i32), b: (i32, i32)) {
        let bounds = |p: i32, q: i32, limit: usize| {
            let start = p.min(q).max(0) as usize;
            let end = ((i64::from(p.max(q)) + 1).max(0) as usize).min(limit);
            start..end
        };
        let xs = bounds(a.0, b.0, self.w);
        let ys = bounds(a.1, b.1, self.h);
        let side = self.style.block.max(2) as usize;
        for y in ys.clone().step_by(side) {
            for x in xs.clone().step_by(side) {
                let right = (x + side).min(xs.end);
                let bottom = (y + side).min(ys.end);
                let n = ((right - x) * (bottom - y)) as u32;
                let mut sum = [0u32; 3];
                let stride = self.w;
                let row = |j: usize| 4 * (j * stride + x)..4 * (j * stride + right);
                for j in y..bottom {
                    for pixel in self.data[row(j)].chunks_exact(4) {
                        for k in 0..3 {
                            sum[k] += u32::from(pixel[k]);
                        }
                    }
                }
                let [b, g, r] = sum.map(|s| ((s + n / 2) / n) as u8);
                for j in y..bottom {
                    for pixel in self.data[row(j)].chunks_exact_mut(4) {
                        pixel.copy_from_slice(&[b, g, r, 255]);
                    }
                }
            }
        }
    }
}

pub fn apply(bgra: &mut [u8], w: u32, h: u32, mark: &Mark) {
    if w == 0 || h == 0 || bytes(w, h) != Some(bgra.len()) {
        return;
    }
    let (Some(&first), Some(&last)) = (mark.points.first(), mark.points.last()) else {
        return;
    };
    if matches!(mark.tool, Tool::Text | Tool::Bubble | Tool::Number) {
        crate::capture::render_text(bgra, w, h, mark);
        return;
    }
    if matches!(mark.tool, Tool::Highlight | Tool::Tint) {
        let Some(area) = RasterArea::for_mark(w, h, mark) else {
            return;
        };
        let saved = area.copy_pixels(bgra);
        let mut opaque = mark.clone();
        opaque.tool = if mark.tool == Tool::Highlight {
            Tool::Pen
        } else {
            Tool::Fill
        };
        if mark.tool == Tool::Highlight {
            opaque.style.dashed = false;
            opaque.style.width = opaque.style.width.saturating_mul(4);
        }
        apply(bgra, w, h, &opaque);
        let weight = mark.style.opacity.min(100) as u32;
        let mut offset = 0;
        for row in area.rows() {
            let end = offset + row.len();
            for (painted, &original) in bgra[row].iter_mut().zip(&saved[offset..end]) {
                *painted =
                    ((u32::from(original) * (100 - weight) + u32::from(*painted) * weight + 50)
                        / 100) as u8;
            }
            offset = end;
        }
        return;
    }
    let mut canvas = Canvas {
        phase: 0.,
        style: mark.style,
        data: bgra,
        w: w as usize,
        h: h as usize,
    };
    let pt = |p: (i32, i32)| (f64::from(p.0), f64::from(p.1));
    let (a, b) = (pt(first), pt(last));
    if mark.tool == Tool::Fill
        || (mark.style.solid && matches!(mark.tool, Tool::Rect | Tool::Rounded | Tool::Oval))
    {
        let (left, right) = (a.0.min(b.0), a.0.max(b.0));
        let (top, bottom) = (a.1.min(b.1), a.1.max(b.1));
        let (rx, ry) = ((right - left) / 2., (bottom - top) / 2.);
        let radius = corner_radius(right - left, bottom - top);
        let color = (mark.style.rgb | 0xff000000).to_le_bytes();
        for y in (top as i32).max(0)..=(bottom as i32).min(h as i32 - 1) {
            let dy = (f64::from(y) - top - ry).abs();
            let inset = match mark.tool {
                Tool::Oval if ry > 0. => rx * (1. - (1. - (dy / ry).powi(2)).max(0.).sqrt()),
                Tool::Rounded => {
                    radius
                        - (radius.powi(2) - (dy - ry + radius).max(0.).powi(2))
                            .max(0.)
                            .sqrt()
                }
                _ => 0.,
            };
            for x in ((left + inset).ceil() as i32).max(0)
                ..=((right - inset).floor() as i32).min(w as i32 - 1)
            {
                let k = (y as usize * canvas.w + x as usize) * 4;
                if mark.style.translucent && mark.tool != Tool::Fill {
                    let weight = u32::from(mark.style.opacity.min(100));
                    for (dst, src) in canvas.data[k..k + 3].iter_mut().zip(color) {
                        *dst = ((u32::from(*dst) * (100 - weight) + u32::from(src) * weight + 50)
                            / 100) as u8;
                    }
                } else {
                    canvas.data[k..k + 4].copy_from_slice(&color);
                }
            }
        }
        return;
    }
    match mark.tool {
        Tool::Text
        | Tool::Bubble
        | Tool::Number
        | Tool::Highlight
        | Tool::Tint
        | Tool::Fill
        | Tool::Select
        | Tool::Eraser => {}
        Tool::Blur => canvas.blur(first, last),
        Tool::Oval => {
            let (rx, ry) = ((b.0 - a.0) / 2., (b.1 - a.1) / 2.);
            let n = ((rx.abs().max(ry.abs()).sqrt() * 9.) as usize).clamp(24, 1024);
            let mut prev = (b.0, a.1 + ry);
            for i in 1..=n {
                let (s, c) = (std::f64::consts::TAU * i as f64 / n as f64).sin_cos();
                let next = (a.0 + rx + rx * c, a.1 + ry + ry * s);
                canvas.line(prev, next);
                prev = next;
            }
        }
        Tool::Brush => {
            let size = mark.style.block.max(2) as i32;
            let radius = mark.style.brush as f64 / 2.;
            let mut seen = std::collections::HashSet::new();
            let mut prev = a;
            for &point in &mark.points {
                let next = pt(point);
                let (dx, dy) = (next.0 - prev.0, next.1 - prev.1);
                let n = (dx.hypot(dy) / (size as f64 * 0.45))
                    .ceil()
                    .clamp(1., 65536.) as usize;
                for j in 0..=n {
                    let t = j as f64 / n as f64;
                    let x = prev.0 + t * dx;
                    let y = prev.1 + t * dy;
                    let cells = |p: f64, lim: u32| {
                        (((p - radius).max(0.) as i32) / size)
                            ..=(((p + radius).min(lim as f64 - 1.) as i32) / size)
                    };
                    for row in cells(y, h) {
                        for col in cells(x, w) {
                            let (u, v) = (col * size, row * size);
                            let dist = |p: f64, c: i32| {
                                (p - p.clamp(c as f64, c as f64 + size as f64)).abs()
                            };
                            if dist(x, u).hypot(dist(y, v)) <= radius && seen.insert((u, v)) {
                                canvas.mosaic((u, v), (u + size - 1, v + size - 1));
                            }
                        }
                    }
                }
                prev = next;
            }
        }
        Tool::Rounded => {
            let (x, y, u, v) = (a.0.min(b.0), a.1.min(b.1), a.0.max(b.0), a.1.max(b.1));
            let r = corner_radius(u - x, v - y);
            let mut prev = (x + r, y);
            for (k, (cx, cy)) in [
                (u - r, y + r),
                (u - r, v - r),
                (x + r, v - r),
                (x + r, y + r),
            ]
            .into_iter()
            .enumerate()
            {
                for j in 0..=10 {
                    let angle = (k as f64 - 1. + j as f64 / 10.) * std::f64::consts::FRAC_PI_2;
                    let (s, c) = angle.sin_cos();
                    let next = (cx + r * c, cy + r * s);
                    canvas.line(prev, next);
                    prev = next;
                }
            }
        }
        Tool::Rect => {
            let c = (a.0, b.1);
            let d = (b.0, a.1);
            canvas.line(a, c);
            canvas.line(c, b);
            canvas.line(b, d);
            canvas.line(d, a);
        }
        Tool::Arrow | Tool::ReverseArrow | Tool::DoubleArrow => {
            canvas.line(a, b);
            canvas.style.dashed = false;
            for (a, b, draw) in [
                (a, b, mark.tool != Tool::ReverseArrow),
                (b, a, mark.tool != Tool::Arrow),
            ] {
                if !draw {
                    continue;
                }
                let (dx, dy) = (b.0 - a.0, b.1 - a.1);
                let len = dx.hypot(dy);
                if len > 0. {
                    let scale = (len * 0.38).min(12. + 2. * mark.style.width as f64) / len;
                    for sign in [-0.48, 0.48] {
                        let x = b.0 - (dx + sign * dy) * scale;
                        let y = b.1 - (dy - sign * dx) * scale;
                        canvas.line(b, (x, y));
                    }
                }
            }
        }
        Tool::Pen | Tool::Line | Tool::Polygon => {
            if mark.points.len() == 1 {
                canvas.line(a, a);
            }
            for pair in mark.points.windows(2) {
                canvas.line(pt(pair[0]), pt(pair[1]));
            }
            if mark.tool == Tool::Polygon && mark.points.len() >= 3 && first != last {
                canvas.line(b, a);
            }
        }
        Tool::Mosaic => canvas.mosaic(first, last),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn full_canvas_preview(image: &[u8], w: u32, h: u32, mark: &Mark) -> Vec<u8> {
        let mut pixels = image.to_vec();
        if matches!(mark.tool, Tool::Highlight | Tool::Tint) {
            let mut opaque = mark.clone();
            opaque.tool = if mark.tool == Tool::Highlight {
                Tool::Pen
            } else {
                Tool::Fill
            };
            if mark.tool == Tool::Highlight {
                opaque.style.dashed = false;
                opaque.style.width = opaque.style.width.saturating_mul(4);
            }
            let mut rendered = pixels.clone();
            apply(&mut rendered, w, h, &opaque);
            let weight = u32::from(mark.style.opacity.min(100));
            for (original, painted) in pixels.iter_mut().zip(rendered) {
                *original =
                    ((u32::from(*original) * (100 - weight) + u32::from(painted) * weight + 50)
                        / 100) as u8;
            }
        } else {
            apply(&mut pixels, w, h, mark);
        }
        pixels
    }

    #[test]
    fn pending_strokes_match_full_canvas_and_restore_the_draft() {
        let (w, h) = (640u32, 360u32);
        let mut image: Vec<u8> = (0..w * h * 4)
            .map(|n| (n.wrapping_mul(3571) ^ (n >> 3)) as u8)
            .collect();
        let original = image.clone();
        for tool in [
            Tool::Arrow,
            Tool::ReverseArrow,
            Tool::DoubleArrow,
            Tool::Line,
            Tool::Pen,
            Tool::Rect,
            Tool::Rounded,
            Tool::Oval,
            Tool::Polygon,
            Tool::Brush,
            Tool::Mosaic,
            Tool::Blur,
            Tool::Highlight,
            Tool::Tint,
            Tool::Text,
            Tool::Number,
            Tool::Bubble,
        ] {
            for points in [
                vec![(10, 22)],
                vec![(3, 29), (96, 54), (16, 48)],
                vec![(615, 339), (639, 359)],
                vec![(220, 170), (405, 201)],
                vec![(-8, 2), (33, 28), (9, -14)],
            ] {
                let mark = Mark {
                    tool,
                    points,
                    text: "1".into(),
                    style: Style {
                        width: 12,
                        block: 14,
                        brush: 96,
                        opacity: 60,
                        dashed: true,
                        ..Style::default()
                    },
                };
                let expected = full_canvas_preview(&original, w, h, &mark);
                with_preview(&mut image, w, h, &mark, |pending| {
                    assert!(pending == expected, "{mark:?}")
                });
                assert!(image == original, "draft changed after painting {mark:?}");
            }
        }
    }

    #[test]
    #[ignore = "synthetic 4K pending stroke timing"]
    fn pending_stroke_4k_profile() {
        use std::{hint::black_box, time::Instant};
        let (w, h) = (3840, 2160);
        let mut base = vec![173; w as usize * h as usize * 4];
        for tool in [Tool::Pen, Tool::Highlight] {
            let mark = Mark {
                tool,
                points: vec![(1480, 1000), (1530, 1008), (1575, 1036)],
                text: String::new(),
                style: Style {
                    width: 8,
                    ..Style::default()
                },
            };
            let expected = full_canvas_preview(&base, w, h, &mark);
            with_preview(&mut base, w, h, &mark, |pixels| {
                assert_eq!(pixels, expected)
            });
            let scratch = RasterArea::for_mark(w, h, &mark)
                .unwrap()
                .copy_pixels(&base)
                .len();
            let mut old = Vec::new();
            let mut new = Vec::new();
            for _ in 0..15 {
                let clock = Instant::now();
                let result = full_canvas_preview(&base, w, h, &mark);
                black_box(result.as_slice());
                old.push(clock.elapsed().as_secs_f64() * 1e3);
                drop(result);
                let clock = Instant::now();
                with_preview(&mut base, w, h, &mark, |result| {
                    black_box(result);
                });
                new.push(clock.elapsed().as_secs_f64() * 1e3);
            }
            old.sort_by(f64::total_cmp);
            new.sort_by(f64::total_cmp);
            println!(
                "{tool:?}: old {:.3} ms, new {:.3} ms, original canvas {} bytes, rows {} bytes",
                old[7],
                new[7],
                base.len(),
                scratch
            );
        }
    }

    #[test]
    fn arrows_and_bent_dashes() {
        let pts = [(5, 30), (55, 30)];
        let both = render(Tool::DoubleArrow, &pts);
        let rev = render(Tool::ReverseArrow, &pts);
        assert_eq!(rev, render(Tool::Arrow, &[pts[1], pts[0]]));
        assert!(blue(&both, 17, 36) < 255 && blue(&both, 43, 36) < 255);
        let mut img = vec![255; 64 * 64 * 4];
        apply(
            &mut img,
            64,
            64,
            &Mark {
                tool: Tool::Line,
                points: vec![(5, 5), (15, 5), (15, 45)],
                text: String::new(),
                style: Style {
                    dashed: true,
                    ..Default::default()
                },
            },
        );
        assert!(blue(&img, 10, 5) < 255);
        assert_eq!(blue(&img, 15, 9), 255);
        assert!(blue(&img, 15, 16) < 255);
        assert_eq!(blue(&img, 10, 25), 255);
    }
    #[test]
    fn blur_clips_and_preserves_alpha() {
        let mut img = vec![255; 64 * 64 * 4];
        img[4 * (32 * 64 + 32)] = 0;
        apply(
            &mut img,
            64,
            64,
            &Mark {
                tool: Tool::Blur,
                points: vec![(33, 33), (31, 31)],
                text: String::new(),
                style: Style::default(),
            },
        );
        for y in 0..64 {
            for x in 0..64 {
                assert_eq!(
                    blue(&img, x, y),
                    if (31..=33).contains(&x) && (31..=33).contains(&y) {
                        227
                    } else {
                        255
                    }
                );
                assert_eq!(img[(y * 64 + x) * 4 + 3], 255);
            }
        }
    }

    fn render(tool: Tool, points: &[(i32, i32)]) -> Vec<u8> {
        let mut img = vec![255; 64 * 64 * 4];
        apply(
            &mut img,
            64,
            64,
            &Mark {
                text: String::new(),
                style: Style::default(),
                tool,
                points: points.to_vec(),
            },
        );
        img
    }
    fn blue(img: &[u8], x: usize, y: usize) -> u8 {
        img[(y * 64 + x) * 4]
    }

    #[test]
    fn closed_shapes() {
        let rect = render(Tool::Rounded, &[(8, 8), (56, 56)]);
        assert_eq!(rect, render(Tool::Rounded, &[(56, 56), (8, 8)]));
        assert_eq!(blue(&rect, 8, 8), 255);
        assert_eq!(blue(&rect, 32, 32), 255);
        for (x, y) in [(8, 32), (32, 8), (56, 32), (32, 56), (12, 12)] {
            assert!(blue(&rect, x, y) < 255);
        }
        let mut m = Mark {
            style: Style::default(),
            tool: Tool::Polygon,
            points: vec![(8, 8)],
            text: String::new(),
        };
        m.move_to((56, 8));
        m.bend();
        m.bend();
        m.move_to((56, 56));
        m.bend();
        m.move_to((8, 8));
        assert!(m.finish_path());
        assert_eq!(m.points, vec![(8, 8), (56, 8), (56, 56)]);
        let out = render(m.tool, &m.points);
        assert!(blue(&out, 32, 32) < 255);
        assert_eq!(blue(&out, 40, 24), 255);
        m.points = vec![(8, 8), (12, 12), (30, 30)];
        assert!(!m.finish_path());
        m.points.truncate(2);
        assert!(!m.finish_path());
    }

    #[test]
    fn crop_rows_and_alpha() {
        let mut img = Vec::new();
        for n in 0..12 {
            img.extend([n, 1, 2, 0]);
        }
        let out = crop(&img, 4, 3, 2, 1, 2, 2).unwrap();
        assert_eq!(
            out,
            [6, 1, 2, 255, 7, 1, 2, 255, 10, 1, 2, 255, 11, 1, 2, 255]
        );
        assert_eq!(img[3], 0);
        assert!(crop(&img, 4, 3, 0, 0, 0, 2).is_none());
        assert!(crop(&img, 4, 3, 3, 0, 2, 2).is_none());
        assert!(crop(&img, 4, 3, u32::MAX, 0, 2, 2).is_none());
        assert!(crop(&img[..47], 4, 3, 0, 0, 1, 1).is_none());
        assert!(crop(&[], u32::MAX, u32::MAX, 0, 0, 1, 1).is_none());
    }
    #[test]
    fn style_and_shapes() {
        let mut data = vec![255; 64 * 64 * 4];
        let mark = Mark {
            text: String::new(),
            style: Style {
                width: 9,
                rgb: 0x1256de,
                ..Default::default()
            },
            tool: Tool::Line,
            points: vec![(4, 16), (60, 16)],
        };
        apply(&mut data, 64, 64, &mark);
        let i = (20 * 64 + 12) * 4;
        assert_eq!(&data[i..i + 4], &[0xde, 0x56, 0x12, 255]);
        assert_eq!(blue(&data, 12, 22), 255);
        let oval = render(Tool::Oval, &[(8, 12), (56, 52)]);
        assert!(blue(&oval, 8, 32) < 255);
        assert_eq!(blue(&oval, 32, 32), 255);
        assert_eq!(blue(&render(Tool::Fill, &[(55, 55), (4, 4)]), 20, 20), 65);
    }
    #[test]
    fn brush_is_continuous_not_a_rectangle() {
        let mut data: Vec<_> = (0..64 * 64)
            .flat_map(|i| [(i % 64) as u8, 0, 0, 255])
            .collect();
        let mark = Mark {
            text: String::new(),
            style: Style {
                block: 6,
                brush: 8,
                ..Default::default()
            },
            tool: Tool::Brush,
            points: vec![(0, 0), (60, 60)],
        };
        apply(&mut data, 64, 64, &mark);
        for i in (0..60).step_by(6) {
            assert_ne!(blue(&data, i, i), i as u8);
        }
        assert_eq!(blue(&data, 0, 58), 0);
        assert_eq!(blue(&data, 55, 2), 55);
    }
    #[test]
    fn reversed_rectangle_has_clear_center() {
        let normal = render(Tool::Rect, &[(4, 6), (40, 44)]);
        let reverse = render(Tool::Rect, &[(40, 44), (0, 0), (4, 6)]);
        assert_eq!(normal, reverse);
        assert_eq!(blue(&normal, 4, 20), 65);
        assert_eq!(blue(&normal, 22, 6), 65);
        assert_eq!(blue(&normal, 22, 20), 255);
    }
    #[test]
    fn arrow_head_and_anti_alias() {
        let img = render(Tool::Arrow, &[(4, 30), (54, 30)]);
        for y in [21, 30, 39] {
            assert!(blue(&img, 36, y) < 255);
        }
        assert_eq!(blue(&img, 22, 24), 255);
        let line = render(Tool::Pen, &[(3, 3), (40, 40)]);
        assert!((66..255).contains(&blue(&line, 20, 22)));
    }
    #[test]
    fn pen_segments_and_single_tap() {
        let img = render(Tool::Pen, &[(0, 0), (0, 34), (29, 34)]);
        assert_eq!(blue(&img, 0, 15), 65);
        assert_eq!(blue(&img, 20, 34), 65);
        assert_eq!(blue(&img, 15, 15), 255);
        assert_eq!(blue(&render(Tool::Pen, &[(63, 63)]), 63, 63), 65);
    }
    #[test]
    fn mosaic_partial_blocks_and_clipping() {
        let mut img = Vec::new();
        for _ in 0..2 {
            for n in 0..18 {
                img.extend([n * 2, 100, 10, 255]);
            }
        }
        apply(
            &mut img,
            18,
            2,
            &Mark {
                text: String::new(),
                style: Style::default(),
                tool: Tool::Mosaic,
                points: vec![(16, 0), (-10, -4)],
            },
        );
        assert_eq!(img[0], 13);
        assert_eq!(img[13 * 4], 13);
        assert_eq!(img[14 * 4], 30);
        assert_eq!(img[17 * 4], 34);
        assert_eq!(img[18 * 4], 0);
    }
    #[test]
    fn invalid_buffers_empty_marks_and_extreme_coordinates() {
        for tool in [Tool::Rect, Tool::Pen, Tool::Arrow, Tool::Mosaic] {
            let mut buf = [1; 12];
            let points = [(i32::MIN, i32::MIN), (i32::MAX, i32::MAX)];
            apply(
                &mut buf,
                3,
                3,
                &Mark {
                    text: String::new(),
                    style: Style::default(),
                    tool,
                    points: points.to_vec(),
                },
            );
            assert_eq!(buf, [1; 12]);
            assert!(render(tool, &[]).iter().all(|&v| v == 255));
            let _ = render(tool, &points);
        }
    }
}
