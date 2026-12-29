use super::*;
mod bubble;
pub(super) fn fits_area(m: &Mark, area: Area) -> bool {
    m.tool != Tool::Bubble || bubble::layout(m, area.w, area.h).fits()
}
fn frame_of(m: &Mark, area: Area) -> Area {
    if m.tool == Tool::Bubble {
        bubble::layout(m, area.w, area.h).frame
    } else {
        bounds(m)
    }
}
pub(crate) unsafe fn caption_fits(hwnd: HWND, m: &Mark, w: i32, h: i32) -> bool {
    if m.tool != Tool::Bubble || bubble::layout(m, w, h).fits() {
        return true;
    }
    MessageBoxW(
        hwnd,
        crate::language::wide!(
            "气泡放不下这些文字，请缩短文字或扩大选区。",
            "Text does not fit the callout. Shorten it or enlarge the selection."
        ),
        w!("FlowDeck"),
        MB_OK | MB_ICONINFORMATION,
    );
    false
}
const FACES: [&str; 4] = ["Microsoft YaHei UI", "SimSun", "KaiTi", "Arial"];
unsafe fn font(st: Style) -> HFONT {
    let name: Vec<u16> = FACES[st.font as usize].encode_utf16().chain([0]).collect();
    CreateFontW(
        -(st.size as i32),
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
        4,
        0,
        name.as_ptr(),
    )
}
fn bounds(m: &Mark) -> Area {
    let (x, y) = m.points[0];
    if m.tool == Tool::Number {
        let r = m.style.size as i32 * 3 / 4;
        return Area {
            i: x - r,
            j: y - r,
            w: 2 * r,
            h: 2 * r,
        };
    }
    if m.tool == Tool::Text {
        unsafe {
            let dc = CreateCompatibleDC(null_mut());
            let f = font(m.style);
            let old = SelectObject(dc, f);
            let mut rect = zeroed();
            let mut text: Vec<_> = m.text.encode_utf16().collect();
            DrawTextW(
                dc,
                text.as_mut_ptr(),
                text.len() as i32,
                &mut rect,
                DT_CALCRECT | DT_NOPREFIX,
            );
            SelectObject(dc, old);
            DeleteObject(f);
            DeleteDC(dc);
            return Area {
                i: x,
                j: y,
                w: rect.right.max(1),
                h: rect.bottom.max(1),
            };
        }
    }
    let (mut a, mut b, mut c, mut d) = (x, y, x, y);
    for &(u, v) in &m.points {
        a = a.min(u);
        b = b.min(v);
        c = c.max(u);
        d = d.max(v)
    }
    Area::between((a, b), (c, d))
}
pub(crate) fn render_text(buf: &mut [u8], w: u32, h: u32, m: &Mark) {
    if m.text.is_empty() {
        return;
    }
    unsafe {
        let label = (m.tool == Tool::Bubble).then(|| bubble::layout(m, w as i32, h as i32));
        if label.as_ref().is_some_and(|b| !b.fits()) {
            return;
        }
        let a = label.as_ref().map_or_else(|| bounds(m), |b| b.frame);
        let (x, y) = (a.i.max(0), a.j.max(0));
        let (width, height) = ((a.i + a.w).min(w as i32) - x, (a.j + a.h).min(h as i32) - y);
        if width <= 0 || height <= 0 {
            return;
        }
        let Some(layer) = Surface::new(width, height) else {
            return;
        };
        for j in 0..height {
            let start = 4 * ((j + y) * w as i32 + x) as usize;
            std::ptr::copy_nonoverlapping(
                buf.as_ptr().add(start),
                layer.bits.add((j * width * 4) as usize),
                width as usize * 4,
            );
        }
        let dc = layer.dc;
        let f = font(label.as_ref().map_or(m.style, |b| b.style));
        let old = SelectObject(dc, f);
        SetBkMode(dc, TRANSPARENT as i32);
        let color = m.style.rgb.swap_bytes() >> 8;
        let mut rect = Area {
            i: a.i - x,
            j: a.j - y,
            ..a
        }
        .rect();
        let mut flags = DT_NOPREFIX;
        if let Some(label) = label {
            flags = label.paint(dc, x, y, &mut rect);
        } else if m.tool == Tool::Number {
            SelectObject(dc, GetStockObject(NULL_PEN));
            SelectObject(dc, GetStockObject(DC_BRUSH));
            SetDCBrushColor(dc, color);
            Ellipse(dc, rect.left, rect.top, rect.right, rect.bottom);
            SetTextColor(
                dc,
                if matches!(color, 0xffffff | 0x36baff) {
                    0x201810
                } else {
                    0xffffff
                },
            );
            flags |= DT_CENTER | DT_VCENTER | DT_SINGLELINE;
        } else {
            SetTextColor(dc, color);
        }
        let mut text: Vec<_> = m.text.encode_utf16().collect();
        if let Some(stroke) = m
            .style
            .outline
            .filter(|_| matches!(m.tool, Tool::Text | Tool::Bubble))
        {
            let old_color = SetTextColor(dc, stroke.swap_bytes() >> 8);
            let radius = (i32::from(m.style.size) / 18).clamp(1, 4);
            for dx in -radius..=radius {
                for dy in -radius..=radius {
                    if dx * dx + dy * dy > radius * radius + 1 || (dx == 0 && dy == 0) {
                        continue;
                    }
                    let mut edge = rect;
                    edge.left += dx;
                    edge.right += dx;
                    edge.top += dy;
                    edge.bottom += dy;
                    DrawTextW(dc, text.as_mut_ptr(), text.len() as i32, &mut edge, flags);
                }
            }
            SetTextColor(dc, old_color);
        }
        DrawTextW(dc, text.as_mut_ptr(), text.len() as i32, &mut rect, flags);
        SelectObject(dc, old);
        DeleteObject(f);
        GdiFlush();
        for j in 0..height {
            let start = 4 * ((j + y) * w as i32 + x) as usize;
            let offset = (j * width * 4) as usize;
            let bytes = width as usize * 4;
            let row = &mut buf[start..start + bytes];
            row.copy_from_slice(&layer.pixels()[offset..offset + bytes]);
            for p in row.chunks_exact_mut(4) {
                p[3] = 255
            }
        }
    }
}
fn corner(a: Area) -> Point {
    (a.i + a.w + 4, a.j + a.h + 4)
}
pub(super) unsafe fn draw_box(dc: HDC, m: &Mark, area: Area, r: i32) {
    let a = frame_of(m, area);
    let (x, y) = corner(a);
    let frame = Area {
        i: area.i + a.i - 4,
        j: area.j + a.j - 4,
        w: a.w + 8,
        h: a.h + 8,
    };
    SetDCBrushColor(dc, 0xe57a26);
    FrameRect(dc, &frame.rect(), GetStockObject(DC_BRUSH));
    FillRect(
        dc,
        &Area {
            i: area.i + x - r,
            j: area.j + y - r,
            w: 2 * r + 1,
            h: 2 * r + 1,
        }
        .rect(),
        GetStockObject(DC_BRUSH),
    );
}
pub(super) fn transform(m: &Mark, p: Point, q: Point, scale: bool, area: Area) -> Mark {
    let mut next = m.clone();
    let a = frame_of(m, area);
    let dx = q.0 - p.0;
    let dy = q.1 - p.1;
    if scale {
        let f = if a.w > a.h {
            (a.w + dx) as f64 / a.w as f64
        } else {
            (a.h + dy) as f64 / a.h as f64
        }
        .clamp(0.12, 10.);
        next.style.size = ((m.style.size as f64 * f).round() as u8).clamp(9, 144);
        if m.tool == Tool::Bubble {
            return next;
        }
        for r in &mut next.points {
            r.0 = (a.i + ((r.0 - a.i) as f64 * f).round() as i32).clamp(0, area.w - 1);
            r.1 = (a.j + ((r.1 - a.j) as f64 * f).round() as i32).clamp(0, area.h - 1);
        }
    } else if m.tool == Tool::Bubble {
        let (x, y) = m.points[0];
        next.points[0] = ((x + dx).clamp(0, area.w - 1), (y + dy).clamp(0, area.h - 1));
        if !bubble::layout(&next, area.w, area.h).fits() {
            return m.clone();
        }
    } else {
        let x = dx.clamp(-a.i, (area.w - a.i - a.w).max(-a.i));
        let y = dy.clamp(-a.j, (area.h - a.j - a.h).max(-a.j));
        for r in &mut next.points {
            r.0 += x;
            r.1 += y;
        }
    }
    next
}
#[test]
fn closed_outline_selection() {
    let mut m = Mark {
        style: Style::default(),
        tool: Tool::Polygon,
        points: vec![(0, 0), (100, 0), (100, 100)],
        text: String::new(),
    };
    assert!(stroke_hit(&m, (50, 50)));
    assert!(!stroke_hit(&m, (70, 25)));
    m.tool = Tool::Rounded;
    m.points.remove(1);
    assert!(stroke_hit(&m, (7, 7)));
    assert!(!stroke_hit(&m, (0, 0)));
    assert!(!stroke_hit(&m, (50, 50)));
}

fn stroke_hit(m: &Mark, p: Point) -> bool {
    let radius = 5.0 + m.style.width as f64 / 2.;
    let distance = |a: Point, b: Point| {
        let (x, y) = ((p.0 - a.0) as f64, (p.1 - a.1) as f64);
        let (dx, dy) = ((b.0 - a.0) as f64, (b.1 - a.1) as f64);
        let t = ((x * dx + y * dy) / (dx * dx + dy * dy).max(1.)).clamp(0., 1.);
        (x - t * dx).hypot(y - t * dy)
    };
    if matches!(
        m.tool,
        Tool::Pen
            | Tool::Highlight
            | Tool::Brush
            | Tool::Line
            | Tool::Polygon
            | Tool::Arrow
            | Tool::DoubleArrow
            | Tool::ReverseArrow
    ) {
        let r = radius
            + match m.tool {
                Tool::Brush | Tool::Highlight => 6.,
                _ => 0.,
            };
        return (m.tool == Tool::Polygon && distance(m.points[0], *m.points.last().unwrap()) <= r)
            || distance(m.points[0], m.points[0]) <= r
            || m.points.windows(2).any(|v| distance(v[0], v[1]) <= r);
    }
    let a = bounds(m);
    let x = ((p.0 - a.i) as f64 - a.w as f64 / 2.).abs();
    let y = ((p.1 - a.j) as f64 - a.h as f64 / 2.).abs();
    let (w, h) = (a.w.max(1) as f64 / 2., a.h.max(1) as f64 / 2.);
    match m.tool {
        Tool::Rect => {
            (m.style.solid && a.contains(p))
                || ((x - w).abs() <= radius && y <= h + radius)
                || ((y - h).abs() <= radius && x <= w + radius)
        }
        Tool::Rounded => {
            let r = crate::ink::corner_radius(2. * w, 2. * h);
            let (dx, dy) = (x - w + r, y - h + r);
            let edge = dx.max(0.).hypot(dy.max(0.)) + dx.max(dy).min(0.) - r;
            edge.abs() <= radius || (m.style.solid && edge <= 0.)
        }
        Tool::Oval => {
            (x / (w + radius)).hypot(y / (h + radius)) <= 1.
                && (m.style.solid
                    || w <= radius
                    || h <= radius
                    || (x / (w - radius)).hypot(y / (h - radius)) >= 1.)
        }
        Tool::Number => x.hypot(y) <= w + radius,
        _ => a.contains(p),
    }
}

impl Selection {
    pub(super) fn bend(&mut self) {
        if let Some(m) = &mut self.current {
            m.bend();
        }
    }
    pub(super) fn constrained(&self, p: Point) -> Point {
        let Some(m) = &self.current else { return p };
        if !matches!(
            m.tool,
            Tool::Line | Tool::Polygon | Tool::Arrow | Tool::DoubleArrow | Tool::ReverseArrow
        ) {
            return p;
        }
        let a = self.area;
        let (x, y) = m.points[m.points.len().saturating_sub(2)];
        let (u, v) = a.local(p);
        let (dx, dy) = (u - x, v - y);
        let (w, h) = (dx.abs(), dy.abs());
        let threshold = std::f64::consts::SQRT_2 - 1.;
        let (i, j) = if h as f64 <= w as f64 * threshold {
            (u, y)
        } else if w as f64 <= h as f64 * threshold {
            (x, v)
        } else {
            let limit_x = if dx > 0 { a.w - 1 - x } else { x };
            let limit_y = if dy > 0 { a.h - 1 - y } else { y };
            let n = ((w + h + 1) / 2).min(limit_x).min(limit_y);
            (x + n * dx.signum(), y + n * dy.signum())
        };
        (a.i + i, a.j + j)
    }
    pub(super) fn checkpoint(&mut self) {
        if self.past.len() >= 32 {
            self.past.remove(0);
        }
        self.past.push(self.log.clone());
        self.redo.clear();
    }
    pub(super) fn pick(&self, p: Point) -> Option<(usize, bool)> {
        if let Some(i) = self.selected {
            let q = corner(frame_of(self.log.get(i)?, self.area));
            if (p.0 - q.0).abs() < 10 && (p.1 - q.1).abs() < 10 {
                return Some((i, true));
            }
        }
        // A hollow outline or a long diagonal must not hide marks inside its
        // bounding box. Keep the box as a fallback for easy dragging.
        let mut fallback = None;
        for (i, m) in self.log.iter().enumerate().rev() {
            let a = frame_of(m, self.area);
            let d = 6 + m.style.width as i32 / 2;
            if (Area {
                i: a.i - d,
                j: a.j - d,
                w: a.w + 2 * d,
                h: a.h + 2 * d,
            }
            .contains(p))
            {
                if m.tool == Tool::Bubble || stroke_hit(m, p) {
                    return Some((i, false));
                }
                fallback.get_or_insert((i, false));
            }
        }
        fallback
    }
}
impl Session {
    pub(super) fn erase(&mut self, point: Option<Point>) {
        let Some(e) = self.selection.as_mut() else {
            return;
        };
        if e.pending.is_some()
            || e.original_layer.is_some()
            || e.transform.is_some()
            || e.resize.is_some()
            || e.current.is_some()
            || e.log.is_empty()
        {
            return;
        }
        if let Some(p) = point {
            if !e.area.contains(p) {
                return;
            }
            let Some(i) = e.log.iter().rposition(|m| {
                if m.tool == Tool::Bubble {
                    frame_of(m, e.area).contains(e.area.local(p))
                } else {
                    stroke_hit(m, e.area.local(p))
                }
            }) else {
                return;
            };
            e.checkpoint();
            e.log.remove(i);
        } else {
            e.checkpoint();
            e.log.clear();
        }
        e.selected = None;
        self.rebuild();
    }
    pub(super) fn rebuild(&mut self) {
        if let Some(e) = self.selection.as_ref() {
            if let Some(mut image) = self.original(e.area) {
                for m in &e.log {
                    apply(&mut image, e.area.w as u32, e.area.h as u32, m)
                }
                self.selection.as_mut().unwrap().data = image;
            }
        }
    }
}
pub(super) fn remove() {
    SESSION.with_borrow_mut(|s| {
        let Some(s) = s.as_mut() else { return };
        let Some(e) = s.selection.as_mut() else {
            return;
        };
        if e.pending.is_some() || e.original_layer.is_some() || e.transform.is_some() {
            return;
        }
        if let Some(i) = e.selected.take() {
            e.checkpoint();
            e.log.remove(i);
            s.rebuild()
        }
    })
}
pub(super) unsafe fn caption(hwnd: HWND, p: Point, index: Option<usize>) {
    let Some((mark, work, area)) = SESSION.with_borrow(|s| {
        let s = s.as_ref()?;
        let e = s.selection.as_ref()?;
        let mark = match index {
            Some(i) => e.log.get(i)?.clone(),
            None => Mark {
                tool: e.tool,
                style: e.style,
                text: String::new(),
                points: vec![e.area.local(p)],
            },
        };
        Some((mark, s.work, e.area))
    }) else {
        return;
    };
    let mut style = mark.style;
    let text = edit_caption(
        hwnd,
        p,
        &mut style,
        work.rect(),
        InputKind::Inline,
        &mark.text,
    );
    if !text.trim().is_empty() {
        if index.is_some() && text == mark.text && style == mark.style {
            return;
        }
        let m = Mark {
            style,
            text,
            ..mark
        };
        if !caption_fits(hwnd, &m, area.w, area.h) {
            return;
        }
        SESSION.with_borrow_mut(|s| {
            let Some(s) = s.as_mut() else { return };
            let Some(e) = s.selection.as_mut() else {
                return;
            };
            if let Some(i) = index {
                if i >= e.log.len() {
                    return;
                }
                e.checkpoint();
                e.log[i] = m;
                e.style = style;
                e.selected = Some(i);
                s.rebuild();
            } else {
                e.checkpoint();
                apply(&mut e.data, e.area.w as u32, e.area.h as u32, &m);
                e.log.push(m);
                e.style = style;
                e.selected = Some(e.log.len() - 1);
            }
        })
    }
}
pub(crate) unsafe fn read_caption(hwnd: HWND, p: Point, style: Style, r: RECT) -> String {
    edit_caption(hwnd, p, &mut { style }, r, InputKind::Caption, "")
}

pub(super) unsafe fn read_number(
    hwnd: HWND,
    p: Point,
    work: RECT,
    initial: &str,
) -> Option<(u16, bool)> {
    let style = Style {
        size: 18,
        ..Style::default()
    };
    let value = edit_caption(hwnd, p, &mut { style }, work, InputKind::Number, initial);
    tool_options::parse_number(&value)
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum InputKind {
    Caption,
    Inline,
    Number,
}

unsafe fn edit_caption(
    hwnd: HWND,
    p: Point,
    style: &mut Style,
    r: RECT,
    kind: InputKind,
    initial: &str,
) -> String {
    let inline = kind == InputKind::Inline;
    let number = kind == InputKind::Number;
    let work = Area {
        i: r.left,
        j: r.top,
        w: r.right - r.left,
        h: r.bottom - r.top,
    };
    let width = work.w.min(if number { 130 } else { 410 });
    let mut height = work.h.min(if number {
        30
    } else {
        48 + style.size as i32 * 2
    });
    let left = p.0.clamp(work.i, work.i + work.w - width);
    let mut top = p.1.clamp(work.j, work.j + work.h - height);
    if inline {
        // The draft removes some options and can fit on a different side of
        // the main toolbar. Avoid the controls that will actually be drawn.
        let blocked = SESSION.with_borrow(|s| {
            let session = s.as_ref()?;
            let draft = session.caption_layout(true)?;
            let primary = session.selection.as_ref()?.bar.bounds.rect();
            draft
                .rows
                .into_iter()
                .chain([primary])
                .filter(|row| left < row.right && left + width > row.left)
                .map(|row| (row.top, row.bottom))
                .reduce(|a, b| (a.0.min(b.0), a.1.max(b.1)))
        });
        if let Some((bar_top, bar_bottom)) = blocked {
            if top < bar_bottom && top + height > bar_top {
                let above = (bar_top - work.j).max(0);
                let below = (work.j + work.h - bar_bottom).max(0);
                let room = above.max(below);
                if room > 0 {
                    height = height.min(room);
                    top = if above >= below {
                        (bar_top - height).max(work.j)
                    } else {
                        bar_bottom
                    };
                }
            }
        }
    }
    let initial: Vec<u16> = initial.encode_utf16().chain([0]).collect();
    let edit = CreateWindowExW(
        WS_EX_CLIENTEDGE,
        w!("EDIT"),
        initial.as_ptr(),
        WS_CHILD
            | WS_VISIBLE
            | if number {
                ES_AUTOHSCROLL as u32
            } else {
                WS_VSCROLL | ES_MULTILINE as u32 | ES_AUTOVSCROLL as u32
            },
        left,
        top,
        width,
        height,
        hwnd,
        null_mut(),
        GetModuleHandleW(null_mut()),
        null_mut(),
    );
    if edit.is_null() {
        return String::new();
    }
    if inline {
        caption_bar::DRAFT.set(Some(*style));
        InvalidateRect(hwnd, null_mut(), 0);
    }
    let mut face = font(*style);
    SendMessageW(edit, WM_SETFONT, face as usize, 1);
    SendMessageW(edit, 0xc5, if number { 12 } else { 1024 }, 0); // EM_LIMITTEXT
    let end = initial.len() - 1;
    SendMessageW(edit, 0xb1, if number { 0 } else { end }, end as isize); // EM_SETSEL
    SetFocus(edit);
    let mut msg = zeroed();
    let mut ok = false;
    while IsWindow(edit) != 0 {
        let result = GetMessageW(&mut msg, null_mut(), 0, 0);
        if result <= 0 {
            if result == 0 {
                PostQuitMessage(msg.wParam as i32)
            }
            break;
        }
        if msg.message == WM_KEYDOWN {
            if msg.wParam == VK_ESCAPE as usize {
                break;
            }
            if msg.wParam == VK_RETURN as usize && (number || GetKeyState(VK_SHIFT as i32) >= 0) {
                if number {
                    let mut buf = [0u16; 13];
                    let count = GetWindowTextW(edit, buf.as_mut_ptr(), buf.len() as i32);
                    if tool_options::parse_number(&String::from_utf16_lossy(&buf[..count as usize]))
                        .is_none()
                    {
                        SendMessageW(edit, 0xb1, 0, -1);
                        continue;
                    }
                }
                ok = true;
                break;
            }
        }
        if (inline || number) && msg.hwnd == hwnd && msg.message == WM_RBUTTONDOWN {
            break;
        }
        if msg.message == WM_LBUTTONDOWN && msg.hwnd == hwnd {
            if inline {
                let q = (msg.lParam as i16 as i32, (msg.lParam >> 16) as i16 as i32);
                if let Some(i) = SESSION.with_borrow(|s| s.as_ref()?.caption_hit(q)) {
                    match i {
                        9 => break,
                        10 => {
                            ok = true;
                            break;
                        }
                        _ => {
                            *style = caption_bar::changed(hwnd, *style, i);
                            if IsWindow(edit) == 0 {
                                break;
                            }
                            caption_bar::DRAFT.set(Some(*style));
                            let next = font(*style);
                            SendMessageW(edit, WM_SETFONT, next as usize, 1);
                            DeleteObject(face);
                            face = next;
                            SetFocus(edit);
                            InvalidateRect(hwnd, null_mut(), 0);
                            InvalidateRect(edit, null_mut(), 1);
                            continue;
                        }
                    }
                }
            }
            ok = !number;
            break;
        }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if inline {
        caption_bar::DRAFT.set(None);
    }
    let mut buf = [0u16; 1025];
    let count = GetWindowTextW(edit, buf.as_mut_ptr(), 1025);
    DestroyWindow(edit);
    DeleteObject(face);
    if IsWindow(hwnd) == 0 {
        return String::new();
    }
    SetFocus(hwnd);
    let text = String::from_utf16_lossy(&buf[..count as usize]);
    if ok {
        text
    } else {
        String::new()
    }
}

#[test]
fn inline_caption_does_not_cover_the_draft_controls() {
    use std::ptr::null;
    thread_local! { static OVERLAPS: Cell<Option<bool>> = const { Cell::new(None) }; }
    unsafe extern "system" fn inspect(owner: HWND, msg: u32, w: usize, l: isize) -> isize {
        if msg != WM_APP {
            return DefWindowProcW(owner, msg, w, l);
        }
        let edit = FindWindowExW(owner, null_mut(), w!("EDIT"), null());
        let options = SESSION.with_borrow(|s| s.as_ref()?.caption_row());
        if let (Some(options), false) = (options, edit.is_null()) {
            let mut rect: RECT = zeroed();
            let mut origin: POINT = zeroed();
            if GetWindowRect(edit, &mut rect) != 0 && ClientToScreen(owner, &mut origin) != 0 {
                let touches = options.rows.iter().any(|r| {
                    rect.left - origin.x < r.right
                        && rect.right - origin.x > r.left
                        && rect.top - origin.y < r.bottom
                        && rect.bottom - origin.y > r.top
                });
                OVERLAPS.set(Some(touches));
            }
        }
        0
    }
    unsafe {
        language::test_english(false);
        let mut session = synthetic_session();
        session.work = Area {
            i: 0,
            j: 0,
            w: 485,
            h: 218,
        };
        let work = session.work;
        let selection = session.selection.as_mut().unwrap();
        selection.drawing = true;
        selection.tool = Tool::Text;
        selection.bar = Toolbar {
            bounds: Area {
                i: 32,
                j: 100,
                w: 440,
                h: 76,
            },
            columns: 10,
            cell: 44,
            row_height: 38,
        };
        assert!(session.caption_row().unwrap().bounds.bottom <= 100);
        let draft = session.caption_layout(true).unwrap();
        assert!(draft.bounds.top >= 176);
        SESSION.replace(Some(session));
        let owner = CreateWindowExW(
            0,
            w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            work.w,
            work.h,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!owner.is_null());
        assert_ne!(
            SetWindowLongPtrW(owner, GWLP_WNDPROC, inspect as *const () as isize),
            0
        );
        OVERLAPS.set(None);
        assert_ne!(PostMessageW(owner, WM_APP, 0, 0), 0);
        assert_ne!(PostMessageW(owner, WM_KEYDOWN, VK_ESCAPE as usize, 0), 0);
        let result = edit_caption(
            owner,
            (60, 145),
            &mut Style::default(),
            work.rect(),
            InputKind::Inline,
            "",
        );
        DestroyWindow(owner);
        SESSION.take();
        assert!(result.is_empty());
        assert_eq!(OVERLAPS.get(), Some(false));
    }
}

#[test]
fn number_entry_rejects_invalid_input_without_closing() {
    use std::cell::Cell;
    use std::ptr::null;
    thread_local! { static STAGE: Cell<u8> = const { Cell::new(0) }; }
    unsafe extern "system" fn type_number(owner: HWND, _: u32, timer: usize, _: u32) {
        let field = FindWindowExW(owner, null_mut(), w!("EDIT"), null());
        if field.is_null() {
            return;
        }
        match STAGE.get() {
            0 => {
                STAGE.set(1);
                SetWindowTextW(field, w!("10000"));
                PostMessageW(field, WM_KEYDOWN, VK_RETURN as usize, 1);
            }
            _ => {
                STAGE.set(2);
                KillTimer(owner, timer);
                SetWindowTextW(field, w!("aa"));
                PostMessageW(field, WM_KEYDOWN, VK_RETURN as usize, 1);
            }
        }
    }
    unsafe {
        let owner = CreateWindowExW(
            0,
            w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            320,
            140,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!owner.is_null());
        let timer = SetTimer(owner, 112, 30, Some(type_number));
        assert_ne!(timer, 0);
        let value = read_number(
            owner,
            (30, 30),
            RECT {
                left: 0,
                top: 0,
                right: 320,
                bottom: 140,
            },
            "5",
        );
        KillTimer(owner, timer);
        DestroyWindow(owner);
        assert_eq!(STAGE.get(), 2);
        assert_eq!(value, Some((27, true)));
    }
}
