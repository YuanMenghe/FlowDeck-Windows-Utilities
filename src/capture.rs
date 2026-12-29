//! Per-session virtual desktop snapshot. Release GDI surfaces as soon as selection ends.
use crate::ink::{apply, crop, Mark, Style, Tool};
use crate::language::{self, text};
use crate::toolbar;
mod caption_bar;
mod editor;
pub(crate) mod picker;
mod tool_options;
use editor::*;
pub(crate) use editor::{caption_fits, read_caption, render_text};
use std::{
    cell::{Cell, RefCell},
    mem::zeroed,
    ptr::null_mut,
};
use windows_sys::{
    w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
    },
};

thread_local! {
 static WINDOW:Cell<HWND>=const{Cell::new(null_mut())};
 static CLOUD_REPLY: RefCell<Option<std::sync::mpsc::Receiver<crate::notes::TranslationResult>>> = const { RefCell::new(None) };
 static SAVING:Cell<bool>=const{Cell::new(false)};
 static REVIEWING:RefCell<Option<std::sync::mpsc::Sender<()>>>=const{RefCell::new(None)};
 static SESSION:RefCell<Option<Session>>=const{RefCell::new(None)};
}
type Point = (i32, i32);
#[derive(Clone, Copy)]
struct Area {
    i: i32,
    j: i32,
    w: i32,
    h: i32,
}
impl Area {
    fn between(a: Point, b: Point) -> Self {
        Self {
            i: a.0.min(b.0),
            j: a.1.min(b.1),
            w: (a.0 - b.0).abs() + 1,
            h: (a.1 - b.1).abs() + 1,
        }
    }
    fn contains(self, p: Point) -> bool {
        p.0 >= self.i && p.0 < self.i + self.w && p.1 >= self.j && p.1 < self.j + self.h
    }
    fn local(self, p: Point) -> Point {
        (
            (p.0 - self.i).clamp(0, self.w - 1),
            (p.1 - self.j).clamp(0, self.h - 1),
        )
    }
    fn rect(self) -> RECT {
        RECT {
            left: self.i,
            top: self.j,
            right: self.i + self.w,
            bottom: self.j + self.h,
        }
    }
    fn handles(self) -> [Point; 8] {
        let (x, y) = (self.i, self.j);
        let (r, b) = (x + self.w - 1, y + self.h - 1);
        let (u, v) = ((x + r) / 2, (y + b) / 2);
        [
            (x, y),
            (u, y),
            (r, y),
            (r, v),
            (r, b),
            (u, b),
            (x, b),
            (x, v),
        ]
    }
    fn resized(self, index: usize, p: Point) -> Self {
        let (mut a, mut b) = ((self.i, self.j), (self.i + self.w - 1, self.j + self.h - 1));
        if matches!(index, 0 | 6 | 7) {
            a.0 = p.0.min(b.0 - 1)
        }
        if matches!(index, 2 | 3 | 4) {
            b.0 = p.0.max(a.0 + 1)
        }
        if matches!(index, 0 | 1 | 2) {
            a.1 = p.1.min(b.1 - 1)
        }
        if matches!(index, 4 | 5 | 6) {
            b.1 = p.1.max(a.1 + 1)
        }
        Self::between(a, b)
    }
}
fn info(w: i32, h: i32) -> BITMAPINFO {
    let mut b: BITMAPINFO = unsafe { zeroed() };
    b.bmiHeader.biSize = 40;
    b.bmiHeader.biWidth = w;
    b.bmiHeader.biHeight = -h;
    b.bmiHeader.biPlanes = 1;
    b.bmiHeader.biBitCount = 32;
    b
}
struct Surface {
    dc: HDC,
    bmp: HBITMAP,
    bits: *mut u8,
    n: usize,
    width: i32,
    height: i32,
}
#[cfg(test)]
pub(crate) unsafe fn preview_overlay(
    width: i32,
    height: i32,
    src: &[u8],
    paint: impl FnOnce(HDC),
) -> Vec<u8> {
    let surface = Surface::new(width, height).unwrap();
    assert_eq!(surface.n, src.len());
    std::ptr::copy_nonoverlapping(src.as_ptr(), surface.bits, src.len());
    paint(surface.dc);
    GdiFlush();
    crate::export::png(width as u32, height as u32, surface.pixels()).unwrap()
}
impl Drop for Surface {
    fn drop(&mut self) {
        unsafe {
            DeleteDC(self.dc);
            DeleteObject(self.bmp);
        }
    }
}
impl Surface {
    unsafe fn new(w: i32, h: i32) -> Option<Self> {
        let dc = CreateCompatibleDC(null_mut());
        if dc.is_null() {
            return None;
        }
        let mut ptr = null_mut();
        let bmp = CreateDIBSection(dc, &info(w, h), DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
        let s = Self {
            dc,
            bmp,
            bits: ptr.cast(),
            n: (w * h * 4) as usize,
            width: w,
            height: h,
        };
        if ptr.is_null() || bmp.is_null() || SelectObject(dc, bmp).is_null() {
            None
        } else {
            Some(s)
        }
    }
    unsafe fn pixels(&self) -> &[u8] {
        std::slice::from_raw_parts(self.bits, self.n)
    }
}
#[derive(Clone, Copy)]
enum Adjustment {
    Handle(usize),
    Move(Point),
}
impl Adjustment {
    fn area(self, a: Area, p: Point, screen: Area) -> Area {
        match self {
            Self::Handle(i) => a.resized(i, p),
            Self::Move(origin) => Area {
                i: (a.i + p.0 - origin.0).clamp(0, screen.w - a.w),
                j: (a.j + p.1 - origin.1).clamp(0, screen.h - a.h),
                ..a
            },
        }
    }
}
struct Selection {
    resize: Option<Adjustment>,
    drawing: bool,
    area: Area,
    data: Vec<u8>,
    log: Vec<Mark>,
    redo: Vec<Vec<Mark>>,
    past: Vec<Vec<Mark>>,
    selected: Option<usize>,
    transform: Option<(usize, Point, bool, Mark)>,
    current: Option<Mark>,
    tool: Tool,
    style: Style,
    numbering: tool_options::Numbering,
    original_layer: Option<Vec<u8>>,
    cloud_compare: bool,
    ocr_open: bool,
    pending: Option<std::sync::mpsc::Receiver<Result<Vec<u8>, &'static str>>>,
    bar: Toolbar,
}
impl Selection {
    fn recording_marks(&self, gif: bool) -> Result<Vec<Mark>, &'static str> {
        crate::motion::check_size(self.area.w, self.area.h, gif)?;
        if !self.ready_for_export() {
            return Err("请先完成当前笔画或调整，等待翻译结束后再录制。");
        }
        if self.original_layer.is_some() {
            return Err("录制会重新采集屏幕，无法保留译文覆盖。请切回原图后再录制。");
        }
        if !gif && !self.log.is_empty() {
            return Err("滚动后批注和马赛克无法跟随内容。未开始长截图，当前批注已保留。请先保存，或重新框选无遮挡需求的区域。");
        }
        Ok(self.log.clone())
    }
    fn ready_for_export(&self) -> bool {
        self.pending.is_none()
            && self.current.is_none()
            && self.transform.is_none()
            && self.resize.is_none()
    }
}
mod ocr_brush;
mod ocr_strip;

struct Session {
    ocr_brush: Option<ocr_brush::Brush>,
    picker: Option<picker::Picker>,
    snap: Option<Area>,
    owner: HWND,
    pin: bool,
    screen: Area,
    source: Surface,
    dim: Surface,
    paint_buffer: RefCell<Option<Surface>>,
    drag: Option<Point>,
    pointer: Point,
    selection: Option<Selection>,
    unit: i32,
    work: Area,
}
const BUTTONS: [&str; crate::toolbar::ORDER.len()] = [
    "矩形  R",
    "箭头  A",
    "画笔  B",
    "框选 M · 涂抹 P",
    "撤销  Ctrl+Z",
    "贴图  Ctrl+T",
    "保存 PNG  Ctrl+S",
    "识别文字 / 翻译",
    "选择标注  V",
    "截图翻译  T",
    "录制 MP4 / GIF",
    "文字  W",
    "取消  Esc",
    "复制  Enter",
    "重做  Ctrl+Y",
    "自动编号  N",
    "长截图  J",
    "取色  C",
    "返回选区",
];
const BUTTONS_EN: [&str; BUTTONS.len()] = [
    "Rectangle  R",
    "Arrow  A",
    "Pen  B",
    "Mosaic: box M · brush P",
    "Undo  Ctrl+Z",
    "Pin  Ctrl+T",
    "Save PNG  Ctrl+S",
    "OCR / Translate",
    "Select annotation  V",
    "Translate screenshot  T",
    "Record MP4 / GIF",
    "Text  W",
    "Cancel  Esc",
    "Copy  Enter",
    "Redo  Ctrl+Y",
    "Number  N",
    "Scroll  J",
    "Pick color  C",
    "Back to selection",
];
fn button_hint(hot: usize, pending: bool, translated: bool) -> &'static str {
    if pending {
        text("本机识别中…", "Reading text locally…")
    } else if translated {
        text("T 原图 / 译图", "T  Switch image")
    } else {
        text(BUTTONS[hot], BUTTONS_EN[hot])
    }
}
const TOOLS: [Tool; 4] = [Tool::Rect, Tool::Arrow, Tool::Pen, Tool::Mosaic];
fn tool_button(tool: Tool) -> usize {
    match tool {
        Tool::Rect | Tool::Oval | Tool::Fill | Tool::Rounded | Tool::Polygon | Tool::Tint => 0,
        Tool::Arrow | Tool::Line | Tool::DoubleArrow | Tool::ReverseArrow => 1,
        Tool::Pen | Tool::Highlight | Tool::Eraser => 2,
        Tool::Mosaic | Tool::Blur | Tool::Brush => 3,
        Tool::Select => 8,
        Tool::Text | Tool::Bubble => 11,
        Tool::Number => 15,
    }
}
const CELLS: i32 = crate::toolbar::ORDER.len() as i32;

#[derive(Clone, Copy)]
struct Toolbar {
    bounds: Area,
    columns: i32,
    cell: i32,
    row_height: i32,
}

impl Toolbar {
    fn hint_top(self, work: Area, unit: i32, screen_height: i32) -> i32 {
        let bottom = (work.j + work.h).min(screen_height);
        let bar_bottom = self.bounds.j + self.bounds.h;
        (if bar_bottom + 4 + unit * 3 / 4 > bottom {
            self.bounds.j - unit * 3 / 4 - 4
        } else {
            bar_bottom + 4
        })
        .max(work.j)
        .max(0)
    }

    fn action_at(self, p: Point) -> Option<usize> {
        if !self.bounds.contains(p) {
            return None;
        }
        let column = (p.0 - self.bounds.i) / self.cell;
        let row = (p.1 - self.bounds.j) / self.row_height;
        crate::toolbar::ORDER
            .get((row * self.columns + column) as usize)
            .copied()
    }

    fn center(self, action: usize) -> Point {
        let slot = button_slot(action);
        (
            self.bounds.i + (slot % self.columns) * self.cell + self.cell / 2,
            self.bounds.j + (slot / self.columns) * self.row_height + self.row_height / 2,
        )
    }
}

fn button_slot(action: usize) -> i32 {
    crate::toolbar::ORDER
        .iter()
        .position(|&id| id == action)
        .unwrap() as i32
}

fn toolbar(a: Area, work: Area, u: i32) -> Toolbar {
    let wrapped = (work.w - 12) / CELLS < u * 3 / 4;
    let rows = if wrapped { 2 } else { 1 };
    let columns = (CELLS + rows - 1) / rows;
    let u = u.min((work.h - 12) / (rows + 1)).max(1);
    let height = u * rows;
    let cell = (u * 21 / 20).min((work.w - 12) / columns).max(1);
    let width = cell * columns;
    let gap = (u / 4).max(8);
    // Reserve space for tool options before choosing a side, so the main
    // buttons stay put when a drawing tool opens.
    let both = height + 3 + u * 7 / 8;
    let below = work.j + work.h - a.j - a.h;
    let above = a.j - work.j;
    let top = if below >= both + gap {
        a.j + a.h + gap
    } else if above >= both + gap {
        a.j - gap - height
    } else if below >= height + 6 + u * 3 / 4 {
        a.j + a.h + 3
    } else if above >= height + 6 + u * 3 / 4 {
        a.j - 3 - height
    } else if a.j + a.h + gap + height <= work.j + work.h {
        a.j + a.h + gap
    } else if a.j - gap - height >= work.j {
        a.j - gap - height
    } else {
        a.j + a.h - height - gap
    };
    let last = (work.j + work.h - height).max(work.j);
    let mut top = top.clamp(work.j, last);
    let room = (u * 3 / 4).max(1) + 3;
    let room_below = last - room;
    let room_above = work.j + room;
    if room_below >= work.j && top > room_below && top < room_above {
        top = if top - room_below <= room_above - top {
            room_below
        } else {
            room_above
        };
    }
    Toolbar {
        bounds: Area {
            i: (a.i + a.w - width).clamp(work.i, (work.i + work.w - width).max(work.i)),
            j: top,
            w: width,
            h: height,
        },
        columns,
        cell,
        row_height: u,
    }
}
impl Session {
    unsafe fn take(owner: HWND, pin: bool) -> Option<Self> {
        #[cfg(test)]
        if std::env::var_os("FD_PRIVATE_REVIEW").is_some() {
            // Never sample the interactive desktop in the hotkey integration test.
            let mut s = synthetic_session();
            s.owner = owner;
            s.pin = pin;
            s.selection = None;
            let data = std::fs::read("review.bgra").ok()?;
            if data.len() != 538 * 241 * 4 {
                return None;
            }
            for (y, row) in data.chunks_exact(538 * 4).enumerate() {
                std::ptr::copy_nonoverlapping(
                    row.as_ptr(),
                    s.source.bits.add(((35 + y) * 640 + 52) * 4),
                    row.len(),
                );
            }
            return Some(s);
        }
        let screen = Area {
            i: GetSystemMetrics(SM_XVIRTUALSCREEN),
            j: GetSystemMetrics(SM_YVIRTUALSCREEN),
            w: GetSystemMetrics(SM_CXVIRTUALSCREEN),
            h: GetSystemMetrics(SM_CYVIRTUALSCREEN),
        };
        let (w, h) = (screen.w, screen.h);
        if w < 1 || h < 1 || w > 32767 || h > 32767 || w * h > 48 * 1024 * 1024 {
            return None;
        }
        let source = Surface::new(w, h)?;
        let dim = Surface::new(w, h)?;
        let desktop = GetDC(null_mut());
        if desktop.is_null() {
            return None;
        }
        let ok = BitBlt(
            source.dc,
            0,
            0,
            w,
            h,
            desktop,
            screen.i,
            screen.j,
            SRCCOPY | CAPTUREBLT,
        );
        ReleaseDC(null_mut(), desktop);
        if ok == 0 {
            return None;
        }
        GdiFlush();
        let full = std::slice::from_raw_parts_mut(source.bits.cast::<u32>(), source.n / 4);
        let darker = std::slice::from_raw_parts_mut(dim.bits.cast::<u32>(), dim.n / 4);
        for (dst, src) in darker.iter_mut().zip(full) {
            *src |= 0xff000000;
            *dst = (*src >> 1) & 0x007f7f7f;
        }
        let mut p = zeroed();
        GetCursorPos(&mut p);
        let mut s = Self {
            picker: None,
            ocr_brush: None,
            owner,
            pin,
            screen,
            source,
            dim,
            paint_buffer: RefCell::new(None),
            drag: None,
            snap: None,
            pointer: (p.x - screen.i, p.y - screen.j),
            selection: None,
            unit: 38,
            work: Area { i: 0, j: 0, w, h },
        };
        s.monitor(s.pointer);
        Some(s)
    }
    unsafe fn monitor(&mut self, p: Point) {
        #[cfg(test)]
        if std::env::var_os("FD_PRIVATE_REVIEW").is_some() {
            // The fixture owns a 640 × 360 surface. Using the real monitor's
            // work area can place a button beyond that surface, where pointer
            // coordinates are clamped to a different button.
            self.work = self.screen;
            self.unit = 38;
            return;
        }
        if let Some((work, unit)) = Self::metrics(self.screen, p) {
            self.work = work;
            self.unit = unit;
        }
    }
    unsafe fn metrics(screen: Area, p: Point) -> Option<(Area, i32)> {
        let mut m: MONITORINFO = zeroed();
        m.cbSize = size_of::<MONITORINFO>() as u32;
        let monitor = MonitorFromPoint(
            POINT {
                x: p.0 + screen.i,
                y: p.1 + screen.j,
            },
            MONITOR_DEFAULTTONEAREST,
        );
        if GetMonitorInfoW(monitor, &mut m) != 0 {
            let r = m.rcMonitor;
            let work = Area {
                i: r.left - screen.i,
                j: r.top - screen.j,
                w: r.right - r.left,
                h: r.bottom - r.top,
            };
            let (mut x, mut y) = (96, 96);
            use windows_sys::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
            let unit = if GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut x, &mut y) >= 0 {
                (44 * x as i32 / 96).clamp(34, 144)
            } else {
                38
            };
            return Some((work, unit));
        }
        None
    }
    fn original(&self, a: Area) -> Option<Vec<u8>> {
        unsafe {
            crop(
                self.source.pixels(),
                self.screen.w as u32,
                self.screen.h as u32,
                a.i as u32,
                a.j as u32,
                a.w as u32,
                a.h as u32,
            )
        }
    }
    fn undo(&mut self) {
        if self
            .selection
            .as_ref()
            .is_some_and(|e| e.pending.is_some() || e.original_layer.is_some())
        {
            return;
        }
        if let Some(mut e) = self.selection.take() {
            if e.current.is_none()
                && e.resize.is_none()
                && e.transform.is_none()
                && !e.past.is_empty()
            {
                if let Some(mut image) = self.original(e.area) {
                    e.redo
                        .push(std::mem::replace(&mut e.log, e.past.pop().unwrap()));
                    e.selected = None;
                    for mark in &e.log {
                        apply(&mut image, e.area.w as u32, e.area.h as u32, mark);
                    }
                    e.data = image;
                }
            }
            self.selection = Some(e);
        }
    }
    fn redo(&mut self) {
        if self
            .selection
            .as_ref()
            .is_some_and(|e| e.pending.is_some() || e.original_layer.is_some())
        {
            return;
        }
        let Some(e) = self.selection.as_mut() else {
            return;
        };
        if e.current.is_some() || e.resize.is_some() {
            return;
        }
        if e.transform.is_none() {
            if let Some(next) = e.redo.pop() {
                e.past.push(std::mem::replace(&mut e.log, next));
                e.selected = None;
                self.rebuild();
            }
        }
    }
    fn down(&mut self, p: Point) -> Action {
        self.pointer = p;
        if let Some(row) = self.ocr_row() {
            let e = self.selection.as_mut().unwrap();
            e.ocr_open = false;
            if let Some(action) = ocr_strip::hit(&row, p) {
                return action;
            }
            if e.bar.action_at(p) == Some(7) {
                return Action::None;
            }
        }
        if let Some(i) = self.caption_hit(p) {
            return Action::CaptionControl(i);
        }
        if let Some(i) = self.options_hit(p) {
            return Action::ToolOption(i);
        }
        let handle = self.handle(p);
        if let Some(e) = self.selection.as_mut() {
            if let Some(button) = e.bar.action_at(p) {
                match button {
                    0..=4 | 8 | 11 | 14 | 15
                        if e.original_layer.is_some() || e.pending.is_some() =>
                    {
                        return Action::None
                    }
                    i @ 0..=3 => {
                        e.selected = None;
                        e.drawing = !e.drawing || e.tool != TOOLS[i];
                        e.tool = TOOLS[i];
                    }
                    4 => self.undo(),
                    14 => self.redo(),
                    5 => return Action::Finish(true),
                    6 => return Action::Save,
                    7 if e.ready_for_export() => e.ocr_open = true,
                    7 => return Action::None,
                    8 => {
                        e.drawing = !e.drawing || e.tool != Tool::Select;
                        e.tool = Tool::Select;
                        e.selected = None;
                    }
                    9 => {
                        return if e.original_layer.is_some() {
                            Action::Translate
                        } else {
                            Action::CloudTranslate
                        }
                    }
                    10 => return Action::More,
                    15 => {
                        e.selected = None;
                        e.drawing = !e.drawing || e.tool != Tool::Number;
                        e.tool = Tool::Number;
                    }
                    16 => return Action::Motion(false),
                    17 => return Action::Pick,
                    18 => {
                        if !self.back_from_caption() {
                            let e = self.selection.as_mut().unwrap();
                            e.drawing = false;
                            e.selected = None;
                        }
                    }
                    11 => {
                        if self.back_from_caption() {
                            return Action::None;
                        }
                        let e = self.selection.as_mut().unwrap();
                        e.tool = Tool::Text;
                        e.drawing = true;
                        e.selected = None;
                    }
                    13 => return Action::Finish(false),
                    _ => return Action::Cancel,
                }
                return Action::None;
            }
            if e.original_layer.is_some() || e.pending.is_some() {
                return Action::None;
            }
            if e.drawing && e.tool == Tool::Eraser {
                self.erase(Some(p));
                return Action::None;
            }
            if e.drawing && e.tool == Tool::Select {
                let q = e.area.local(p);
                let pick = e.pick(q);
                e.selected = pick.map(|v| v.0);
                if let Some((i, scale)) = pick {
                    e.style = e.log[i].style;
                    e.transform = Some((i, q, scale, e.log[i].clone()));
                    return Action::Drag;
                }
                return Action::None;
            }
            if let Some(idx) = handle {
                e.resize = Some(Adjustment::Handle(idx));
                return Action::Drag;
            }
            if e.area.contains(p) {
                if !e.drawing {
                    e.resize = Some(Adjustment::Move(p));
                    return Action::Drag;
                }
                if matches!(e.tool, Tool::Text | Tool::Bubble) {
                    let q = e.area.local(p);
                    if let Some((i, scale)) = e.pick(q) {
                        if matches!(e.log[i].tool, Tool::Text | Tool::Bubble) {
                            e.selected = Some(i);
                            e.style = e.log[i].style;
                            e.transform = Some((i, q, scale, e.log[i].clone()));
                            return Action::Drag;
                        }
                    }
                    return Action::Caption(p);
                }
                let text = if e.tool == Tool::Number {
                    tool_options::number_label(e)
                } else {
                    String::new()
                };
                e.current = Some(Mark {
                    text,
                    style: Style {
                        number_letter_sequence: e.numbering.letters,
                        ..e.style
                    },
                    tool: e.tool,
                    points: vec![e.area.local(p)],
                });
                return Action::Drag;
            }
            return Action::None;
        }
        self.drag = Some(p);
        Action::Drag
    }
    fn handle(&self, p: Point) -> Option<usize> {
        let e = self.selection.as_ref()?;
        let radius = (self.unit / 6).max(5);
        e.area
            .handles()
            .iter()
            .position(|&(x, y)| (p.0 - x).abs() <= radius && (p.1 - y).abs() <= radius)
    }
    fn hovered(&self) -> i32 {
        self.selection
            .as_ref()
            .and_then(|e| e.bar.action_at(self.pointer))
            .map_or(-1, |i| i as i32)
    }

    unsafe fn update_hover(&mut self, hwnd: HWND, point: Point) -> bool {
        let old = self.hovered();
        let strip = self
            .ocr_row()
            .or_else(|| self.caption_row())
            .or_else(|| self.options_row());
        let option_at = |(x, y)| strip.as_ref().and_then(|row| row.hit(x, y));
        let old_option = option_at(self.pointer);
        self.pointer = point;
        let hot = self.hovered();
        let option = option_at(point);
        if let Some(e) = self.selection.as_ref() {
            if old != hot {
                InvalidateRect(hwnd, &e.bar.bounds.rect(), 0);
                if strip.is_none() {
                    // The hint can change width and follow the hovered button.
                    // Repaint its band so the old hint disappears as well.
                    let hint = Area {
                        i: self.work.i,
                        j: e.bar.hint_top(self.work, self.unit, self.screen.h),
                        w: self.work.w,
                        h: self.unit * 3 / 4,
                    };
                    InvalidateRect(hwnd, &hint.rect(), 0);
                }
            }
            if let Some(row) = strip.filter(|_| old_option != option) {
                InvalidateRect(hwnd, &row.bounds, 0);
            }
        }
        hot >= 0 || option.is_some()
    }
    fn moved(&mut self, p: Point) {
        self.pointer = p;
        if let Some(e) = self.selection.as_mut() {
            if let Some((i, origin, scale, ref mark)) = e.transform {
                let q = e.area.local(p);
                e.log[i] = transform(mark, origin, q, scale, e.area);
                self.rebuild();
                return;
            }
            if let Some(mark) = &mut e.current {
                let q = e.area.local(p);
                mark.move_to(q);
            }
        }
    }
    unsafe fn up(&mut self, p: Point) -> Action {
        self.moved(p);
        if let Some(a) = self.drag.take() {
            let mut area = Area::between(a, p);
            if area.w < 4 && area.h < 4 {
                if let Some(snap) = self.snap.take() {
                    area = snap
                }
            }
            if area.w < 2 || area.h < 2 {
                return Action::None;
            }
            self.monitor(p);
            let Some(data) = self.original(area) else {
                return Action::Cancel;
            };
            self.selection = Some(Selection {
                resize: None,
                drawing: false,
                area,
                data,
                log: vec![],
                redo: vec![],
                past: vec![],
                selected: None,
                transform: None,
                current: None,
                tool: Tool::Rect,
                style: Style::default(),
                numbering: tool_options::Numbering::default(),
                original_layer: None,
                cloud_compare: false,
                ocr_open: false,
                pending: None,
                bar: toolbar(area, self.work, self.unit),
            });
            if self.pin {
                return Action::Finish(true);
            }
        } else if let Some(index) = self.selection.as_mut().and_then(|e| e.resize.take()) {
            self.monitor(p);
            let mut e = self.selection.take().unwrap();
            let area = index.area(e.area, p, self.screen);
            if let Some(mut data) = self.original(area) {
                for m in e
                    .log
                    .iter_mut()
                    .chain(e.redo.iter_mut().flatten())
                    .chain(e.past.iter_mut().flatten())
                {
                    for q in &mut m.points {
                        q.0 += e.area.i - area.i;
                        q.1 += e.area.j - area.j;
                    }
                }
                for m in &e.log {
                    apply(&mut data, area.w as u32, area.h as u32, m);
                }
                e.data = data;
                e.area = area;
                e.bar = toolbar(area, self.work, self.unit);
            }
            self.selection = Some(e);
        } else if let Some(e) = self.selection.as_mut() {
            if let Some((idx, _, _, before)) = e.transform.take() {
                if e.log[idx].points != before.points || e.log[idx].style.size != before.style.size
                {
                    e.checkpoint();
                    e.past.last_mut().unwrap()[idx] = before;
                }
                return Action::None;
            }
            if let Some(mut mark) = e.current.take() {
                if !mark.finish_path() {
                    return Action::None;
                }
                if mark.points.len() > 1
                    || matches!(
                        mark.tool,
                        Tool::Pen | Tool::Brush | Tool::Highlight | Tool::Number
                    )
                {
                    e.checkpoint();
                    apply(&mut e.data, e.area.w as u32, e.area.h as u32, &mark);
                    e.log.push(mark);
                    e.redo.clear();
                }
            }
        }
        Action::None
    }
    unsafe fn paint_frame(&self, dc: HDC, clip: RECT) {
        let draw = |target| {
            self.paint(target);
            if let Some(brush) = &self.ocr_brush {
                brush.paint(target, self);
            }
        };
        let w = clip.right - clip.left;
        let h = clip.bottom - clip.top;
        // Hover damage is a narrow strip. Bound the extra allocation, even
        // when the screenshot spans several high-resolution displays.
        if w <= 0 || h <= 0 || i64::from(w) * i64::from(h) > 1_048_576 {
            draw(dc);
            return;
        }
        let mut cached = self.paint_buffer.borrow_mut();
        if !cached
            .as_ref()
            .is_some_and(|s| s.width >= w && s.height >= h)
        {
            *cached = Surface::new(w, h);
        }
        if let Some(buffer) = cached.as_ref() {
            let state = SaveDC(buffer.dc);
            if state != 0 {
                SetViewportOrgEx(buffer.dc, -clip.left, -clip.top, null_mut());
                IntersectClipRect(buffer.dc, clip.left, clip.top, clip.right, clip.bottom);
                draw(buffer.dc);
                RestoreDC(buffer.dc, state);
                if BitBlt(dc, clip.left, clip.top, w, h, buffer.dc, 0, 0, SRCCOPY) != 0 {
                    return;
                }
            }
        }
        draw(dc);
    }

    unsafe fn paint(&self, dc: HDC) {
        if let Some(p) = &self.picker {
            p.paint(dc, self);
            return;
        }
        let saved = SaveDC(dc);
        let (w, h) = (self.screen.w, self.screen.h);
        let area = self
            .selection
            .as_ref()
            .map(|e| {
                e.resize
                    .map_or(e.area, |i| i.area(e.area, self.pointer, self.screen))
            })
            .or_else(|| self.drag.map(|a| Area::between(a, self.pointer)))
            .or(self.snap);
        let clip = SaveDC(dc);
        if let Some(a) = area {
            ExcludeClipRect(dc, a.i, a.j, a.i + a.w, a.j + a.h);
        }
        BitBlt(dc, 0, 0, w, h, self.dim.dc, 0, 0, SRCCOPY);
        RestoreDC(dc, clip);
        if let Some(a) = area {
            if let Some(e) = self.selection.as_ref().filter(|e| e.resize.is_none()) {
                let mut preview;
                let data = if let Some(mark) = &e.current {
                    preview = e.data.clone();
                    apply(&mut preview, a.w as u32, a.h as u32, mark);
                    &preview
                } else {
                    &e.data
                };
                SetDIBitsToDevice(
                    dc,
                    a.i,
                    a.j,
                    a.w as u32,
                    a.h as u32,
                    0,
                    0,
                    0,
                    a.h as u32,
                    data.as_ptr().cast(),
                    &info(a.w, a.h),
                    DIB_RGB_COLORS,
                );
            } else {
                BitBlt(dc, a.i, a.j, a.w, a.h, self.source.dc, a.i, a.j, SRCCOPY);
            }
            SetDCBrushColor(dc, 0x94db18);
            FrameRect(
                dc,
                &Area {
                    i: a.i - 1,
                    j: a.j - 1,
                    w: a.w + 2,
                    h: a.h + 2,
                }
                .rect(),
                GetStockObject(DC_BRUSH),
            );
        }
        let font = CreateFontW(
            -self.unit * 14 / 38,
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
        let fit_width = |value: &str, minimum: i32| {
            let chars: Vec<_> = value.encode_utf16().collect();
            let mut size: SIZE = zeroed();
            GetTextExtentPoint32W(dc, chars.as_ptr(), chars.len() as i32, &mut size);
            (size.cx + self.unit / 2).max(minimum).min(self.work.w)
        };
        let label = |a: Area, text: &str, active: bool| {
            let mut r = a.rect();
            SetDCBrushColor(dc, if active { 0x728000 } else { 0xffffff });
            FillRect(dc, &r, GetStockObject(DC_BRUSH));
            SetTextColor(dc, if active { 0xffffff } else { 0x423422 });
            let mut chars: Vec<_> = text.encode_utf16().collect();
            DrawTextW(
                dc,
                chars.as_mut_ptr(),
                chars.len() as i32,
                &mut r,
                DT_SINGLELINE | DT_CENTER | DT_VCENTER,
            );
        };
        if let Some(e) = &self.selection {
            if e.current.is_none() {
                let a = area.unwrap();
                let r = (self.unit / 11).max(3);
                for (x, y) in a.handles() {
                    SetDCBrushColor(dc, 0xffffff);
                    let shape = Area {
                        i: x - r,
                        j: y - r,
                        w: r * 2 + 1,
                        h: r * 2 + 1,
                    }
                    .rect();
                    FillRect(dc, &shape, GetStockObject(DC_BRUSH));
                    SetDCBrushColor(dc, 0x94a900);
                    FrameRect(dc, &shape, GetStockObject(DC_BRUSH));
                }
                let unit = self.unit;
                let mut size = Area {
                    i: a.i,
                    j: a.j - unit * 3 / 4 - r,
                    w: unit * 3,
                    h: unit * 2 / 3,
                };
                if size.j < 0 {
                    size.j = a.j + r + 1;
                }
                label(size, &format!("{} × {}", a.w, a.h), true);
                if let Some(m) = e.selected.and_then(|i| e.log.get(i)) {
                    draw_box(dc, m, a, r);
                }
                if e.resize.is_none() {
                    let bar = e.bar;
                    let hot = self.hovered();
                    let active = if e.drawing {
                        tool_button(e.tool) as i32
                    } else {
                        -1
                    };
                    for (row, actions) in crate::toolbar::ORDER
                        .chunks(bar.columns as usize)
                        .enumerate()
                    {
                        crate::toolbar::draw(
                            dc,
                            bar.bounds.i,
                            bar.bounds.j + row as i32 * bar.row_height,
                            bar.cell,
                            bar.row_height,
                            row * bar.columns as usize,
                            actions,
                            active,
                            hot,
                            (
                                e.ready_for_export()
                                    && e.original_layer.is_none()
                                    && !e.past.is_empty(),
                                e.ready_for_export()
                                    && e.original_layer.is_none()
                                    && !e.redo.is_empty(),
                            ),
                        );
                    }
                    let hot = if e.pending.is_some() || e.original_layer.is_some() {
                        9
                    } else {
                        hot
                    };
                    let ocr = self.ocr_row();
                    let caption = if ocr.is_none() {
                        self.caption_row()
                    } else {
                        None
                    };
                    let options = if ocr.is_none() && caption.is_none() {
                        self.options_row()
                    } else {
                        None
                    };
                    if ocr.is_some() || caption.is_some() || options.is_some() {
                        let font = toolbar::option_font(dc, bar.row_height);
                        if let Some(row) = ocr {
                            ocr_strip::paint(dc, &row, self.pointer);
                        } else if let Some(row) = caption {
                            caption_bar::paint(dc, &row, e, self.pointer);
                        } else if let Some(row) = options {
                            tool_options::paint(dc, &row, e, self.pointer);
                        }
                        toolbar::restore_option_font(dc, font);
                    } else if hot >= 0 {
                        let hint = button_hint(
                            hot as usize,
                            e.pending.is_some(),
                            e.original_layer.is_some(),
                        );
                        let width = fit_width(
                            hint,
                            if hot == 4 || hot == 3 {
                                unit * 6
                            } else {
                                unit * 4
                            },
                        );
                        let top = bar.hint_top(self.work, unit, h);
                        let left = (bar.center(hot as usize).0 - width / 2)
                            .min(self.work.i + self.work.w - width)
                            .max(self.work.i);
                        label(
                            Area {
                                i: left,
                                j: top,
                                w: width,
                                h: unit * 3 / 4,
                            },
                            hint,
                            true,
                        );
                    }
                }
            }
        } else if let Some(a) = area {
            let hint = if self.drag.is_none() {
                text("   ·   C 取色", "   ·   C Pick color")
            } else {
                ""
            };
            let caption = format!("{} × {}{hint}", a.w, a.h);
            let width = fit_width(
                &caption,
                if hint.is_empty() {
                    4 * self.unit
                } else {
                    6 * self.unit
                },
            );
            label(
                Area {
                    i: a.i.min(w - width).max(0),
                    j: (a.j - self.unit).max(0),
                    w: width,
                    h: self.unit,
                },
                &caption,
                true,
            );
        } else {
            let r = self.work;
            let hint = if self.pin {
                text(
                    "拖动框选并贴图 · C 取色 · Esc 取消",
                    "Drag to pin · C Pick color · Esc Cancel",
                )
            } else {
                text(
                    "单击吸附 · Shift 整窗 · 拖动框选 · C 取色",
                    "Click to snap · Shift Window · Drag region · C Pick color",
                )
            };
            let width = fit_width(hint, self.unit * 10);
            label(
                Area {
                    i: r.i + (r.w - width) / 2,
                    j: r.j + self.unit,
                    w: width,
                    h: self.unit,
                },
                hint,
                true,
            );
        }
        RestoreDC(dc, saved);
        DeleteObject(font);
    }
}
enum Action {
    CaptionControl(usize),
    ToolOption(usize),
    Pick,
    Caption(Point),
    EditCaption(Point, usize),
    More,
    Languages,
    Motion(bool),
    Video,
    Delete,
    Clear,
    Style,
    Translate,
    CloudTranslate,
    Ocr,
    OcrCopy,
    OcrBrush,
    Table,
    Document,
    Save,
    Drag,
    Finish(bool),
    Cancel,
    None,
}

unsafe fn style_menu(hwnd: HWND) {
    let Some((tool, style)) = SESSION.with_borrow(|s| {
        let e = s.as_ref()?.selection.as_ref()?;
        (e.pending.is_none()
            && e.original_layer.is_none()
            && e.current.is_none()
            && e.resize.is_none())
        .then_some((e.tool, e.style))
    }) else {
        return;
    };
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return;
    }
    let tools = [
        Tool::Rect,
        Tool::Oval,
        Tool::Fill,
        Tool::Line,
        Tool::Arrow,
        Tool::Pen,
        Tool::Mosaic,
        Tool::Brush,
    ];
    let widths = [1, 3, 5, 8, 12];
    let colors = caption_bar::COLORS;
    let blocks = [6, 10, 14, 22, 32];
    let brushes = [16, 24, 38, 60, 96];
    let add = |m: HMENU, id: usize, label: &str, checked: bool| {
        let title: Vec<u16> = label.encode_utf16().chain([0]).collect();
        AppendMenuW(
            m,
            if checked { MF_CHECKED } else { MF_STRING },
            id,
            title.as_ptr(),
        );
    };
    for (i, name) in [
        text("矩形框\tR", "Rectangle\tR"),
        text("椭圆\tE", "Ellipse\tE"),
        text("实心矩形\tF", "Solid rectangle\tF"),
        text(
            "直线 / 折线 · 拖动时空格转折\tL",
            "Line / polyline · Space adds a bend\tL",
        ),
        text("箭头\tA", "Arrow\tA"),
        text("画笔\tB", "Pen\tB"),
        text("矩形马赛克\tM", "Mosaic rectangle\tM"),
        text("画笔马赛克\tP", "Mosaic brush\tP"),
    ]
    .iter()
    .enumerate()
    {
        add(menu, i + 1, name, tool == tools[i]);
    }
    add(
        menu,
        84,
        text("圆角矩形\tQ", "Rounded rectangle\tQ"),
        tool == Tool::Rounded,
    );
    add(
        menu,
        80,
        text("反向箭头", "Reverse arrow"),
        tool == Tool::ReverseArrow,
    );
    add(
        menu,
        86,
        text(
            "文字气泡 · 点击指向位置\tK",
            "Callout · Click the target\tK",
        ),
        tool == Tool::Bubble,
    );
    add(
        menu,
        81,
        text("双向箭头", "Double arrow"),
        tool == Tool::DoubleArrow,
    );
    add(
        menu,
        82,
        text("矩形模糊", "Blur rectangle"),
        tool == Tool::Blur,
    );
    AppendMenuW(menu, MF_SEPARATOR, 0, null_mut());
    add(menu, 83, text("虚线描边", "Dashed outline"), style.dashed);
    for (i, (name, values, current)) in [
        (text("线宽", "Stroke width"), &widths[..], style.width),
        (
            text("马赛克 / 模糊大小", "Mosaic / blur size"),
            &blocks[..],
            style.block,
        ),
        (
            text("马赛克笔径", "Mosaic brush diameter"),
            &brushes[..],
            style.brush,
        ),
    ]
    .into_iter()
    .enumerate()
    {
        let sub = CreatePopupMenu();
        for (j, &size) in values.iter().enumerate() {
            add(
                sub,
                (i + 1) * 10 + j,
                &format!("{size} px"),
                size == current,
            )
        }
        let title: Vec<_> = format!("{name}   {current} px")
            .encode_utf16()
            .chain([0])
            .collect();
        AppendMenuW(menu, MF_POPUP, sub as usize, title.as_ptr());
    }
    let sub = CreatePopupMenu();
    for (j, name) in ["红", "蓝", "绿", "黄", "黑", "白"].iter().enumerate() {
        add(
            sub,
            40 + j,
            text(
                name,
                ["Red", "Blue", "Green", "Yellow", "Black", "White"][j],
            ),
            style.rgb == colors[j],
        )
    }
    AppendMenuW(
        menu,
        MF_POPUP,
        sub as usize,
        language::wide!("标注颜色", "Annotation color"),
    );
    for (base, title, items) in [
        (
            50,
            language::wide!("字体", "Font"),
            if language::english() {
                &["Microsoft YaHei", "SimSun", "KaiTi", "Arial"][..]
            } else {
                &["微软雅黑", "宋体", "楷体", "Arial"][..]
            },
        ),
        (
            60,
            language::wide!("字号", "Font size"),
            &["12", "16", "20", "24", "32", "48", "64", "96"][..],
        ),
        (
            70,
            language::wide!("荧光笔与填充不透明度", "Highlighter and fill opacity"),
            &["20%", "40%", "60%", "80%"][..],
        ),
    ] {
        let sub = CreatePopupMenu();
        for (j, label) in items.iter().enumerate() {
            let current = match base {
                50 => style.font == j as u8,
                60 => style.size == [12, 16, 20, 24, 32, 48, 64, 96][j],
                _ => style.opacity == 20 * (j as u8 + 1),
            };
            add(sub, base + j, label, current);
        }
        AppendMenuW(menu, MF_POPUP, sub as usize, title);
    }
    let mut pt = zeroed();
    GetCursorPos(&mut pt);
    SAVING.set(true);
    let id = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_RIGHTBUTTON,
        pt.x,
        pt.y,
        0,
        hwnd,
        null_mut(),
    ) as usize;
    DestroyMenu(menu);
    SAVING.set(false);
    SESSION.with_borrow_mut(|s| {
        if let Some(e) = s.as_mut().and_then(|s| s.selection.as_mut()) {
            match id {
                1..=8 => e.tool = tools[id - 1],
                10..=14 => e.style.width = widths[id - 10],
                20..=24 => {
                    e.style.block = blocks[id - 20];
                    if !matches!(e.tool, Tool::Brush | Tool::Blur) {
                        e.tool = Tool::Mosaic
                    }
                }
                30..=34 => {
                    e.style.brush = brushes[id - 30];
                    e.tool = Tool::Brush
                }
                40..=45 => e.style.rgb = colors[id - 40],
                50..=53 => e.style.font = (id - 50) as u8,
                60..=67 => e.style.size = [12, 16, 20, 24, 32, 48, 64, 96][id - 60],
                70..=73 => e.style.opacity = (id - 69) as u8 * 20,
                80 => e.tool = Tool::ReverseArrow,
                81 => e.tool = Tool::DoubleArrow,
                82 => e.tool = Tool::Blur,
                83 => e.style.dashed = !e.style.dashed,
                84 => e.tool = Tool::Rounded,
                86 => e.tool = Tool::Bubble,
                _ => return,
            }
            if id <= 8 || matches!(id, 80..=82 | 84..=86) {
                e.selected = None
            }
            if let Some(i) = e.selected {
                let mut changed = e.log[i].clone();
                changed.style = e.style;
                if !editor::fits_area(&changed, e.area) {
                    e.style = e.log[i].style;
                    e.tool = Tool::Select;
                    return;
                }
                e.checkpoint();
                e.log[i] = changed;
                e.tool = Tool::Select;
            } else if (50..=67).contains(&id) && !matches!(e.tool, Tool::Number | Tool::Bubble) {
                e.tool = Tool::Text
            }
            e.drawing = true;
        }
    });
}
pub(crate) fn translate(png: Vec<u8>, length: usize, mode: usize) -> Result<Vec<u8>, &'static str> {
    translate_worker(png, length, mode, None)
}

fn translate_worker(
    png: Vec<u8>,
    length: usize,
    mode: usize,
    cancel: Option<std::sync::mpsc::Receiver<()>>,
) -> Result<Vec<u8>, &'static str> {
    use std::{
        io::Write,
        os::windows::process::CommandExt,
        process::{Command, Stdio},
    };
    #[cfg(not(test))]
    let dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.join("translation")))
        .ok_or("无法定位翻译组件")?;
    #[cfg(test)]
    let dir = std::env::current_dir().unwrap().join("translation");
    let review = mode >= 4;
    let mode = mode % 4;
    let model_dir = if mode >= 2 {
        dir.join("zh-en")
    } else {
        dir.clone()
    };
    if !review && !model_dir.join("model/model.bin").is_file() {
        return Err("未找到离线模型，请使用截图校对入口。");
    }
    let python = crate::startup::helper_python(dir.parent().ok_or("无法定位翻译组件")?, "overlay")
        .ok_or("未找到 Python，请查看翻译安装说明。")?;
    let mut child = Command::new(python)
        .args(["-P", "-B", "-c", include_str!("overlay.py")])
        .arg(dir)
        .arg(if mode >= 2 { "zh-en" } else { "en-zh" })
        .arg(if mode % 2 == 1 { "compare" } else { "replace" })
        .arg(if review && cancel.is_some() {
            format!("review-cache:{}", png.len())
        } else if review {
            "review".into()
        } else {
            "direct".into()
        })
        .creation_flags(0x08000000)
        .env_remove("OCR_SPACE_API_KEY")
        .env_remove("PYTHONPATH")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "无法启动本机翻译")?;
    let (ok, status, pixels) = if let Some(cancel) = cancel {
        // Drain both pipes off the waiting thread. Escape must also work while OCR
        // loads or the child has not started reading a large screenshot yet.
        let mut input = child.stdin.take().unwrap();
        let mut output = std::io::BufReader::new(child.stdout.take().unwrap());
        std::thread::scope(|scope| {
            use std::{io::Read, sync::mpsc::RecvTimeoutError, time::Duration};
            let io = scope.spawn(move || {
                let ok = input.write_all(&png).is_ok();
                drop(png);
                // The helper reads exactly the announced PNG length. Keep stdin
                // open for cache replies and preserve buffered pixels after FD-END.
                let complete = ok && crate::notes::cache_frames(&mut output, &mut input)?;
                drop(input);
                let mut pixels = Vec::new();
                output
                    .take(length as u64 + 1)
                    .read_to_end(&mut pixels)
                    .map(|_| (complete, pixels))
            });
            loop {
                if cancel.recv_timeout(Duration::from_millis(80)) != Err(RecvTimeoutError::Timeout)
                {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Ok((false, Some(7), Vec::new()));
                }
                match child.try_wait() {
                    Ok(Some(status)) => {
                        let (ok, pixels) = io
                            .join()
                            .map_err(|_| "翻译进程中断")?
                            .map_err(|_| "无法读取译图")?;
                        return Ok((ok, status.code(), pixels));
                    }
                    Ok(None) => {}
                    Err(_) => {
                        let _ = child.kill();
                        let _ = child.wait();
                        return Err("翻译进程中断");
                    }
                }
            }
        })?
    } else {
        let ok = child.stdin.take().unwrap().write_all(&png).is_ok();
        let out = child.wait_with_output().map_err(|_| "翻译进程中断")?;
        (ok, out.status.code(), out.stdout)
    };
    match status {
        Some(0) if ok && pixels.len() == length => Ok(pixels),
        Some(7) if review => Ok(Vec::new()),
        Some(3) => Err("未识别到所选语言的文字，请重新框选或检查语言方向。"),
        Some(5) => Err("缺少对应语言模型，请解压完整翻译包。"),
        Some(4) => Err("选区文字过多，请分段框选。"),
        _ => Err("本机翻译失败，请检查 Tesseract 英文包、Python 和模型。"),
    }
}
#[test]
fn offline_translation() {
    if let Ok(path) = std::env::var("FLOWDECK_TRANSLATION_SAMPLE") {
        let data = translate(std::fs::read(path).unwrap(), 700 * 180 * 4, 0).unwrap();
        assert!(data.chunks_exact(4).all(|p| p[3] == 255));
        assert!(data.chunks_exact(4).any(|p| p[0] < 100));
    }
}
unsafe fn toggle_translation(hwnd: HWND, mode: usize) {
    // The compact build uses local OCR and an explicit text review first.
    #[cfg(test)]
    let base = std::env::current_dir().unwrap();
    #[cfg(not(test))]
    let base = std::env::current_exe()
        .unwrap_or_default()
        .parent()
        .unwrap_or(std::path::Path::new(""))
        .to_path_buf();
    let root = base.join(if mode % 4 >= 2 {
        "translation/zh-en"
    } else {
        "translation"
    });
    let mode = if mode < 4
        && (!root.join("model/model.bin").is_file() || !root.join("sentencepiece.model").is_file())
    {
        mode + 4
    } else {
        mode
    };
    SESSION.with_borrow_mut(|s| {
        let Some(e) = s.as_mut().and_then(|s| s.selection.as_mut()) else {
            return;
        };
        if e.pending.is_some() || e.current.is_some() || e.resize.is_some() {
            return;
        }
        if let Some(orig) = e.original_layer.take() {
            if e.cloud_compare {
                e.original_layer = Some(std::mem::replace(&mut e.data, orig));
            } else {
                e.data = orig;
            }
            return;
        }
        e.selected = None;
        let (tx, rx) = std::sync::mpsc::channel();
        let (w, h) = (e.area.w as u32, e.area.h as u32);
        let data = e.data.clone();
        e.pending = Some(rx);
        let cancel = (mode >= 4).then(|| {
            let (stop, rx) = std::sync::mpsc::channel();
            REVIEWING.replace(Some(stop));
            rx
        });
        std::thread::spawn(move || {
            let r = crate::export::png(w, h, &data)
                .map_err(|_| "图片编码失败")
                .and_then(|png| translate_worker(png, data.len(), mode, cancel));
            let _ = tx.send(r);
        });
        SetTimer(hwnd, 93, 100, None);
    });
}
unsafe fn poll_translation(hwnd: HWND) {
    use std::sync::mpsc::TryRecvError;
    let error = SESSION.with_borrow_mut(|s| {
        let e = s.as_mut()?.selection.as_mut()?;
        let result = match e.pending.as_ref()?.try_recv() {
            Err(TryRecvError::Empty) => return None,
            Err(_) => Err("翻译已中断"),
            Ok(v) => v,
        };
        KillTimer(hwnd, 93);
        e.pending = None;
        REVIEWING.take();
        match result {
            Ok(bytes) if bytes.is_empty() => None,
            Ok(bytes) => {
                e.original_layer = Some(std::mem::replace(&mut e.data, bytes));
                None
            }
            Err(msg) => Some(msg),
        }
    });
    if let Some(msg) = error {
        #[cfg(test)]
        if std::env::var_os("FD_REVIEW_NO_MODEL").is_some() {
            std::fs::write("translation-warning.txt", msg).unwrap();
            return;
        }
        let text: Vec<u16> = capture_message(msg).encode_utf16().chain([0]).collect();
        SAVING.set(true);
        MessageBoxW(
            hwnd,
            text.as_ptr(),
            language::wide!("FlowDeck · 截图翻译", "FlowDeck · Translate screenshot"),
            MB_OK | MB_ICONINFORMATION,
        );
        SAVING.set(false);
    }
}

fn install_cloud_overlay(e: &mut Selection, mut raw: Vec<u8>) -> bool {
    let mut header = [0u8; 12];
    header[..4].copy_from_slice(b"FDT1");
    header[4..8].copy_from_slice(&(e.area.w as u32).to_le_bytes());
    header[8..12].copy_from_slice(&(e.area.h as u32).to_le_bytes());
    if !raw.starts_with(&header) || raw.len() - header.len() != e.data.len() {
        return false;
    }
    raw.drain(..header.len());
    e.original_layer = Some(std::mem::replace(&mut e.data, raw));
    e.selected = None;
    e.drawing = false;
    e.cloud_compare = true;
    true
}

#[test]
fn cloud_overlay_checks_dimensions_and_toggles_both_ways() {
    unsafe {
        let mut session = synthetic_session();
        let e = session.selection.as_mut().unwrap();
        let original = e.data.clone();
        let mut raw = b"FDT1".to_vec();
        raw.extend_from_slice(&(e.area.w as u32).to_le_bytes());
        raw.extend_from_slice(&(e.area.h as u32).to_le_bytes());
        assert!(!install_cloud_overlay(e, raw.clone()));
        raw.extend(std::iter::repeat_n(42, e.data.len()));
        assert!(install_cloud_overlay(e, raw));
        assert!(e.data.iter().all(|&value| value == 42));
        SESSION.replace(Some(session));
        toggle_translation(null_mut(), 0);
        SESSION.with_borrow(|s| {
            assert_eq!(
                s.as_ref().unwrap().selection.as_ref().unwrap().data,
                original
            )
        });
        toggle_translation(null_mut(), 0);
        let s = SESSION.take().unwrap();
        let e = s.selection.unwrap();
        assert!(e.data.iter().all(|&value| value == 42));
    }
}

#[test]
#[ignore = "run from verify_translate_overlay.py on an isolated desktop"]
fn cloud_overlay_helper_round_trip() {
    use std::ptr::null;
    use std::time::{Duration, Instant};
    assert_eq!(std::env::var("FD_TRANSLATE_FIXTURE").as_deref(), Ok("1"));
    assert_eq!(
        std::env::var_os("LOCALAPPDATA").unwrap(),
        std::env::current_dir().unwrap().join("隔离数据")
    );
    unsafe {
        let pump_until = |ready: &mut dyn FnMut() -> bool| {
            let start = Instant::now();
            let mut message: MSG = zeroed();
            while !ready() && start.elapsed() < Duration::from_secs(15) {
                while PeekMessageW(&mut message, null_mut(), 0, 0, PM_REMOVE) != 0 {
                    if message.message == crate::RESTORE_IMAGE && message.hwnd == crate::WIN.get() {
                        crate::notes::receive_pin(message.hwnd);
                    } else {
                        TranslateMessage(&message);
                        DispatchMessageW(&message);
                    }
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            assert!(ready(), "Timed out waiting for the translation window");
        };
        let session = synthetic_session();
        let original = session.selection.as_ref().unwrap().data.clone();
        assert!(show_session(session));
        let hwnd = WINDOW.get();
        let mut before: RECT = zeroed();
        std::fs::write("fixture-stage.txt", "native overlay shown").unwrap();
        assert_ne!(GetWindowRect(hwnd, &mut before), 0);
        SendMessageW(hwnd, WM_KEYDOWN, 84, 0);
        std::fs::write("fixture-stage.txt", "first helper started").unwrap();
        assert_eq!(IsWindowVisible(hwnd), 0);
        assert!(CLOUD_REPLY.with_borrow(|reply| reply.is_some()));
        assert!(!overlay_visible());
        assert!(has_pending_edits());
        assert!(matches!(notes_selection(), Some(None)));
        pump_until(&mut || IsWindowVisible(hwnd) != 0);
        std::fs::write("fixture-stage.txt", "first helper returned").unwrap();
        assert_eq!(WINDOW.get(), hwnd);
        let mut after: RECT = zeroed();
        assert_ne!(GetWindowRect(hwnd, &mut after), 0);
        assert_eq!(
            (before.left, before.top, before.right, before.bottom),
            (after.left, after.top, after.right, after.bottom)
        );
        let displayed = || {
            SESSION.with_borrow(|s| s.as_ref().unwrap().selection.as_ref().unwrap().data.clone())
        };
        let translated = displayed();
        assert_ne!(translated, original);
        SendMessageW(hwnd, WM_KEYDOWN, 84, 0);
        assert_eq!(displayed(), original);
        SendMessageW(hwnd, WM_KEYDOWN, 84, 0);
        assert_eq!(displayed(), translated);
        cancel();
        assert!(WINDOW.get().is_null());

        // Explicitly returning after a failed translation retains the selection.
        assert!(show_session(synthetic_session()));
        let hwnd = WINDOW.get();
        SendMessageW(hwnd, WM_KEYDOWN, 84, 0);
        assert_eq!(IsWindowVisible(hwnd), 0);
        pump_until(&mut || IsWindowVisible(hwnd) != 0);
        assert_eq!(WINDOW.get(), hwnd);
        assert_eq!(displayed(), original);
        assert!(CLOUD_REPLY.with_borrow(|reply| reply.is_none()));
        SendMessageW(hwnd, WM_KEYDOWN, 84, 0);
        assert_eq!(IsWindowVisible(hwnd), 0);

        // Closing with the window frame still ends capture.
        pump_until(&mut || WINDOW.get().is_null());
        assert!(CLOUD_REPLY.with_borrow(|reply| reply.is_none()));

        let owner = CreateWindowExW(
            0,
            w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            1,
            1,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!owner.is_null());
        crate::WIN.set(owner);
        assert!(show_session(synthetic_session()));
        SendMessageW(WINDOW.get(), WM_KEYDOWN, 84, 0);
        let pin_window = || FindWindowW(w!("FlowDeckHistoryPin"), null());
        pump_until(&mut || WINDOW.get().is_null() && !pin_window().is_null());
        let hwnd = pin_window();
        assert_ne!(IsWindowVisible(hwnd), 0);
        assert_ne!(GetWindowLongW(hwnd, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
        let expected = std::fs::read("fixture-pin-expected.bgra").unwrap();
        let before = crate::pin::fixture_snapshot(hwnd).unwrap();
        assert_eq!(&before[30..], expected.as_slice());
        let mut rect = zeroed();
        assert_ne!(GetWindowRect(hwnd, &mut rect), 0);
        let x = ((rect.left + rect.right) / 2) as u16 as isize;
        let y = ((rect.top + rect.bottom) / 2) as u16 as isize;
        let center = (y << 16) | x;
        SendMessageW(hwnd, WM_MOUSEWHEEL, 120 << 16, center);
        let after = crate::pin::fixture_snapshot(hwnd).unwrap();
        assert_ne!(&before[20..28], &after[20..28]);
        assert_eq!(&after[30..], expected.as_slice());
        DestroyWindow(hwnd);
        DestroyWindow(owner);
        crate::WIN.set(null_mut());
    }
}

unsafe fn poll_cloud(hwnd: HWND) {
    use std::sync::mpsc::TryRecvError;
    let reply = CLOUD_REPLY.with_borrow(|rx| rx.as_ref().map(|rx| rx.try_recv()));
    let result = match reply {
        None | Some(Err(TryRecvError::Empty)) => return,
        Some(Err(TryRecvError::Disconnected)) => Err("翻译助手已中断。"),
        Some(Ok(result)) => result,
    };
    KillTimer(hwnd, 94);
    CLOUD_REPLY.take();
    let error = match result {
        Ok(Some(raw)) if raw == b"FDT0" => None,
        Ok(Some(raw)) => {
            let applied = SESSION.with_borrow_mut(|s| {
                s.as_mut()
                    .and_then(|s| s.selection.as_mut())
                    .is_some_and(|e| install_cloud_overlay(e, raw))
            });
            if applied {
                ShowWindow(hwnd, SW_SHOW);
                SetForegroundWindow(hwnd);
                InvalidateRect(hwnd, null_mut(), 0);
                return;
            }
            Some("译图尺寸与选区不符。")
        }
        Ok(None) => {
            cancel();
            return;
        }
        Err(msg) => Some(msg),
    };
    SAVING.set(true);
    ShowWindow(hwnd, SW_SHOW);
    SetForegroundWindow(hwnd);
    InvalidateRect(hwnd, null_mut(), 0);
    if let Some(msg) = error {
        #[cfg(test)]
        if std::env::var_os("FD_TRANSLATE_FIXTURE").is_some() {
            std::fs::write("native-translation-error.txt", msg).unwrap();
            SAVING.set(false);
            return;
        }
        let text: Vec<_> = msg.encode_utf16().chain([0]).collect();
        MessageBoxW(
            hwnd,
            text.as_ptr(),
            w!("FlowDeck · 截图翻译"),
            MB_ICONWARNING,
        );
    }
    SAVING.set(false);
}
fn choose_tool(tool: Tool) {
    SESSION.with_borrow_mut(|s| {
        if let Some(e) = s.as_mut().and_then(|s| s.selection.as_mut()) {
            if e.original_layer.is_some() || e.pending.is_some() || e.transform.is_some() {
                return;
            }
            e.selected = None;
            e.drawing = true;
            e.tool = tool;
            if tool == Tool::Highlight {
                e.style.rgb = 0xffdf24;
                e.style.width = 5;
            }
        }
    })
}
unsafe fn popup(h: HWND, labels: &[&str]) -> usize {
    popup_choice(h, labels, None)
}

unsafe fn popup_choice(h: HWND, labels: &[&str], selected: Option<usize>) -> usize {
    let m = CreatePopupMenu();
    if m.is_null() {
        return 0;
    }
    for (i, t) in labels.iter().enumerate() {
        let v: Vec<_> = t.encode_utf16().chain([0]).collect();
        AppendMenuW(
            m,
            if selected == Some(i) {
                MF_CHECKED
            } else {
                MF_STRING
            },
            i + 1,
            v.as_ptr(),
        );
    }
    let mut pt = zeroed();
    GetCursorPos(&mut pt);
    SAVING.set(true);
    let id = TrackPopupMenu(
        m,
        TPM_RETURNCMD | TPM_RIGHTBUTTON,
        pt.x,
        pt.y,
        0,
        h,
        null_mut(),
    );
    SAVING.set(false);
    DestroyMenu(m);
    id as usize
}
unsafe fn more(hwnd: HWND) -> Action {
    match popup(
        hwnd,
        &[
            text("录制 MP4 · 选择声音…", "Record MP4 · Choose audio…"),
            text("录制 GIF…\tG", "Record GIF…\tG"),
        ],
    ) {
        1 => Action::Video,
        2 => Action::Motion(true),
        _ => Action::None,
    }
}
unsafe fn snap_area(hwnd: HWND, session: &Session, p: Point) -> Option<Area> {
    let screen = session.screen;
    let whole = GetKeyState(VK_SHIFT as i32) < 0;
    let r = crate::snap::find(
        hwnd,
        POINT {
            x: p.0 + screen.i,
            y: p.1 + screen.j,
        },
        whole,
    )?;
    let (x, y) = ((r.left - screen.i).max(0), (r.top - screen.j).max(0));
    let (w, h) = (
        (r.right - screen.i).min(screen.w) - x,
        (r.bottom - screen.j).min(screen.h) - y,
    );
    if !whole && w >= 240 && h >= 140 {
        let limit = RECT {
            left: x,
            top: y,
            right: x + w,
            bottom: y + h,
        };
        if let Some(v) = crate::snap::visual(
            session.source.pixels(),
            screen.w,
            screen.h,
            limit,
            POINT { x: p.0, y: p.1 },
        ) {
            return Some(Area {
                i: v.left,
                j: v.top,
                w: v.right - v.left,
                h: v.bottom - v.top,
            });
        }
    }
    (w >= 2 && h >= 2).then_some(Area { i: x, j: y, w, h })
}
unsafe extern "system" fn proc(hwnd: HWND, msg: u32, w: usize, l: isize) -> isize {
    if msg == WM_CTLCOLOREDIT && caption_bar::DRAFT.get().is_some() {
        return caption_bar::edit_color(w as HDC);
    }
    if matches!(
        msg,
        WM_MOUSEMOVE
            | WM_LBUTTONDOWN
            | WM_LBUTTONUP
            | WM_LBUTTONDBLCLK
            | WM_RBUTTONDOWN
            | WM_KEYDOWN
    ) && SESSION.with_borrow(|s| s.as_ref().is_some_and(|s| s.picker.is_some()))
    {
        picker::input(hwnd, msg, w, l);
        return 0;
    }
    if SESSION.with_borrow(|s| s.as_ref().is_some_and(|s| s.ocr_brush.is_some()))
        && ocr_brush::input(hwnd, msg, w, l)
    {
        return 0;
    }
    let action = match msg {
        WM_PAINT => {
            let mut ps = zeroed();
            let dc = BeginPaint(hwnd, &mut ps);
            SESSION.with_borrow(|s| {
                if let Some(s) = s {
                    s.paint_frame(dc, ps.rcPaint);
                }
            });
            EndPaint(hwnd, &ps);
            return 0;
        }
        WM_ERASEBKGND => return 1,
        WM_CANCELMODE | WM_ACTIVATE if CLOUD_REPLY.with_borrow(|reply| reply.is_some()) => {
            return 0
        }
        WM_CANCELMODE | WM_ACTIVATE | WM_CLOSE if SAVING.get() => return 0,
        WM_KEYDOWN if w == VK_ESCAPE as usize && REVIEWING.with_borrow(|tx| tx.is_some()) => {
            if l & (1 << 30) == 0 {
                REVIEWING.with_borrow(|tx| {
                    if let Some(tx) = tx {
                        let _ = tx.send(());
                    }
                });
            }
            return 0;
        }
        WM_CANCELMODE | WM_ACTIVATE | WM_LBUTTONDOWN | WM_LBUTTONUP | WM_LBUTTONDBLCLK
        | WM_RBUTTONDOWN | WM_KEYDOWN | WM_MOUSEMOVE | WM_MOUSEWHEEL
            if REVIEWING.with_borrow(|tx| tx.is_some()) =>
        {
            return 0
        }
        WM_LBUTTONDBLCLK => {
            let p = (l as i16 as i32, (l >> 16) as i16 as i32);
            SESSION.with_borrow(|s| {
                let Some(e) = s.as_ref().and_then(|s| s.selection.as_ref()) else {
                    return Action::None;
                };
                if !e.area.contains(p) || e.bar.bounds.contains(p) {
                    return Action::None;
                }
                if !e.drawing {
                    return Action::Finish(false);
                }
                if e.original_layer.is_some()
                    || !matches!(e.tool, Tool::Text | Tool::Bubble | Tool::Select)
                    || !e.ready_for_export()
                {
                    return Action::None;
                }
                match e.pick(e.area.local(p)) {
                    Some((i, _)) if matches!(e.log[i].tool, Tool::Text | Tool::Bubble) => {
                        Action::EditCaption(p, i)
                    }
                    _ => Action::None,
                }
            })
        }
        WM_TIMER if w == 93 => {
            poll_translation(hwnd);
            Action::None
        }
        WM_TIMER if w == 94 => {
            poll_cloud(hwnd);
            return 0;
        }
        WM_RBUTTONDOWN
            if SESSION
                .with_borrow(|s| s.as_ref().is_some_and(|s| (0..=3).contains(&s.hovered()))) =>
        {
            Action::Style
        }
        WM_RBUTTONDOWN => caption_bar::back(),
        WM_CLOSE | WM_CANCELMODE => Action::Cancel,
        WM_ACTIVATE if w as u16 == 0 => {
            PostMessageW(hwnd, WM_CLOSE, 0, 0);
            return 0;
        }
        WM_KEYDOWN => match w as u16 {
            VK_RETURN | VK_ESCAPE | 67 if l & (1 << 30) != 0 => return 0,
            VK_SPACE => {
                if l & (1 << 30) == 0 {
                    SESSION.with_borrow_mut(|s| {
                        if let Some(e) = s.as_mut().and_then(|s| s.selection.as_mut()) {
                            e.bend()
                        }
                    });
                }
                Action::None
            }
            VK_DELETE if GetKeyState(VK_CONTROL as i32) < 0 => Action::Clear,
            VK_DELETE => Action::Delete,
            88 if GetKeyState(VK_CONTROL as i32) >= 0 => {
                choose_tool(Tool::Eraser);
                Action::None
            }
            71 if l & (1 << 30) == 0 => Action::Motion(true),
            74 if l & (1 << 30) == 0 => Action::Motion(false),
            87 | 78 | 72 | 85 | 86 | 75 => {
                choose_tool(match w {
                    75 => Tool::Bubble,
                    87 => Tool::Text,
                    78 => Tool::Number,
                    72 => Tool::Highlight,
                    85 => Tool::Tint,
                    _ => Tool::Select,
                });
                Action::None
            }
            69 if GetKeyState(VK_CONTROL as i32) < 0 => Action::Table,
            68 if GetKeyState(VK_CONTROL as i32) < 0 && l & (1 << 30) == 0 => Action::Document,
            79 => Action::Ocr,
            84 if GetKeyState(VK_CONTROL as i32) < 0 => Action::Finish(true),
            84 if GetKeyState(VK_SHIFT as i32) < 0 => Action::Languages,
            83 if GetKeyState(VK_CONTROL as i32) < 0 => Action::Save,
            83 => Action::Style,
            84 => {
                if SESSION.with_borrow(|s| {
                    s.as_ref()
                        .and_then(|s| s.selection.as_ref())
                        .is_some_and(|e| e.original_layer.is_some())
                }) {
                    Action::Translate
                } else {
                    Action::CloudTranslate
                }
            }
            67 if GetKeyState(VK_CONTROL as i32) < 0 => Action::Finish(false),
            67 if l & (1 << 30) == 0 => Action::Pick,
            k @ (82 | 65 | 66 | 77 | 80 | 69 | 76 | 70 | 81 | 68)
                if GetKeyState(VK_CONTROL as i32) >= 0 =>
            {
                SESSION.with_borrow_mut(|s| {
                    if let Some(e) = s.as_mut().and_then(|s| s.selection.as_mut()) {
                        e.drawing = true;
                        e.selected = None;
                        e.tool = match k {
                            82 => Tool::Rect,
                            65 => Tool::Arrow,
                            66 => Tool::Pen,
                            80 => Tool::Brush,
                            69 => Tool::Oval,
                            81 => Tool::Rounded,
                            76 => Tool::Line,
                            70 => Tool::Fill,
                            _ => Tool::Mosaic,
                        };
                    }
                });
                Action::None
            }
            VK_ESCAPE => {
                let closed = SESSION.with_borrow_mut(|s| {
                    s.as_mut()
                        .and_then(|s| s.selection.as_mut())
                        .is_some_and(|e| std::mem::take(&mut e.ocr_open))
                });
                if closed {
                    Action::None
                } else {
                    caption_bar::back()
                }
            }
            VK_RETURN => Action::Finish(SESSION.with_borrow(|s| s.as_ref().is_some_and(|s| s.pin))),
            89 | 90 if GetKeyState(VK_CONTROL as i32) < 0 => {
                SESSION.with_borrow_mut(|s| {
                    if let Some(s) = s {
                        if w == 89 || GetKeyState(VK_SHIFT as i32) < 0 {
                            s.redo()
                        } else {
                            s.undo()
                        }
                    }
                });
                Action::None
            }
            _ => return 0,
        },
        WM_LBUTTONDOWN | WM_MOUSEMOVE | WM_LBUTTONUP => {
            if msg == WM_MOUSEMOVE && GetCapture() != hwnd {
                let p = (l as i16 as i32, (l >> 16) as i16 as i32);
                SESSION.with_borrow_mut(|s| {
                    if let Some(s) = s {
                        if s.selection.is_none() && s.drag.is_none() {
                            s.snap = if GetKeyState(VK_MENU as i32) < 0 {
                                None
                            } else {
                                snap_area(hwnd, s, p)
                            };
                            InvalidateRect(hwnd, null_mut(), 0);
                        }
                        let cursor = if s.update_hover(hwnd, p) {
                            IDC_HAND
                        } else {
                            match s.handle(p) {
                                Some(0 | 4) => IDC_SIZENWSE,
                                Some(2 | 6) => IDC_SIZENESW,
                                Some(1 | 5) => IDC_SIZENS,
                                Some(_) => IDC_SIZEWE,
                                None if s
                                    .selection
                                    .as_ref()
                                    .is_some_and(|e| !e.drawing && e.area.contains(p)) =>
                                {
                                    IDC_SIZEALL
                                }
                                None => IDC_CROSS,
                            }
                        };
                        SetCursor(LoadCursorW(null_mut(), cursor));
                    }
                });
                return 0;
            }
            let a = SESSION.with_borrow_mut(|s| {
                let Some(s) = s else { return Action::None };
                let p = (
                    (l as i16 as i32).clamp(0, s.screen.w - 1),
                    ((l >> 16) as i16 as i32).clamp(0, s.screen.h - 1),
                );
                let p = if msg != WM_LBUTTONDOWN && GetKeyState(VK_SHIFT as i32) < 0 {
                    s.selection.as_ref().map_or(p, |e| e.constrained(p))
                } else {
                    p
                };
                match msg {
                    WM_LBUTTONDOWN => {
                        if s.selection.is_none() {
                            s.snap = if GetKeyState(VK_MENU as i32) < 0 {
                                None
                            } else {
                                snap_area(hwnd, s, p)
                            };
                        }
                        s.down(p)
                    }
                    WM_LBUTTONUP => s.up(p),
                    _ => {
                        s.moved(p);
                        Action::None
                    }
                }
            });
            if msg == WM_LBUTTONUP && GetCapture() == hwnd {
                ReleaseCapture();
            }
            a
        }
        WM_DESTROY => {
            REVIEWING.take();
            CLOUD_REPLY.take();
            WINDOW.set(null_mut());
            SESSION.take();
            return 0;
        }
        _ => return DefWindowProcW(hwnd, msg, w, l),
    };
    let action = if matches!(action, Action::More) {
        more(hwnd)
    } else {
        action
    };
    if matches!(
        action,
        Action::Save
            | Action::Finish(_)
            | Action::Ocr
            | Action::OcrCopy
            | Action::OcrBrush
            | Action::Table
            | Action::Document
            | Action::Translate
            | Action::CloudTranslate
    ) && !SESSION.with_borrow(|s| {
        s.as_ref()
            .and_then(|s| s.selection.as_ref())
            .is_some_and(Selection::ready_for_export)
    }) {
        return 0;
    }
    match action {
        Action::CaptionControl(i) => caption_bar::control(hwnd, i),
        Action::ToolOption(i) => tool_options::control(hwnd, i),
        Action::Pick => picker::begin(hwnd),
        Action::Style => {
            if !SESSION.with_borrow(|s| {
                s.as_ref()
                    .and_then(|s| s.selection.as_ref())
                    .is_some_and(|e| {
                        e.original_layer.is_none()
                            && e.pending.is_none()
                            && e.transform.is_none()
                            && e.current.is_none()
                    })
            }) {
                return 0;
            }
            style_menu(hwnd);
            SESSION.with_borrow_mut(|s| {
                if let Some(s) = s {
                    if s.selection.as_ref().is_some_and(|e| e.selected.is_some()) {
                        s.rebuild()
                    }
                }
            })
        }
        Action::More => {}
        Action::Caption(p) => caption(hwnd, p, None),
        Action::EditCaption(p, i) => caption(hwnd, p, Some(i)),
        Action::Delete => remove(),
        Action::Clear => SESSION.with_borrow_mut(|s| {
            if let Some(s) = s {
                s.erase(None)
            }
        }),
        Action::Video => {
            let region = SESSION.with_borrow(|s| {
                let s = s.as_ref()?;
                let e = s.selection.as_ref()?;
                if !e.ready_for_export() || !e.recording_marks(true).ok()?.is_empty() {
                    return None;
                }
                let a = e.area;
                Some(format!(
                    "video={},{},{},{}",
                    s.screen.i + a.i,
                    s.screen.j + a.j,
                    a.w,
                    a.h
                ))
            });
            if let Some(mode) = region {
                cancel();
                crate::notes::launch(&mode, None);
            } else {
                SAVING.set(true);
                MessageBoxW(
                    hwnd,
                    language::wide!(
                        "请先框选未标注区域。MP4 不保留批注和马赛克。",
                        "Select an unmarked area. MP4 omits annotations and mosaics."
                    ),
                    w!("FlowDeck"),
                    MB_OK | MB_ICONWARNING,
                );
                SAVING.set(false);
            }
        }
        Action::Motion(gif) => {
            let area = SESSION.with_borrow(|s| {
                let s = s.as_ref()?;
                let e = s.selection.as_ref()?;
                if !e.ready_for_export() {
                    return None;
                }
                let a = e.area;
                Some((
                    s.owner,
                    s.screen.i + a.i,
                    s.screen.j + a.j,
                    a.w,
                    a.h,
                    e.recording_marks(gif),
                ))
            });
            if let Some((owner, x, y, w, h, marks)) = area {
                let marks = match marks {
                    Ok(marks) => marks,
                    Err(msg) => {
                        SAVING.set(true);
                        let text: Vec<_> = capture_message(msg).encode_utf16().chain([0]).collect();
                        MessageBoxW(
                            hwnd,
                            text.as_ptr(),
                            w!("FlowDeck"),
                            MB_OK | MB_ICONINFORMATION,
                        );
                        SAVING.set(false);
                        return 0;
                    }
                };
                let mode = if gif {
                    SAVING.set(true);
                    let choice = MessageBoxW(hwnd,
                        language::wide!("窗口移动时自动暂停录制？\n\n是　选区须在同一窗口内。检测到移动、缩放或采样点被遮挡时暂停。\n否　持续录制固定区域，切换窗口也会录入。\n\n批注和马赛克位置固定。滚动内容或局部遮挡仍可能露出隐私。\n最多 120 秒或约 64 MB，无声音。",
                        "Pause when the window moves?\n\nYes: Select within one window. Pause on movement, resizing or obstruction at sample points.\nNo: Keep recording this area even when switching windows.\n\nAnnotations and mosaics stay fixed. Scrolling or partial obstruction can expose private content.\nUp to 120 seconds or about 64 MB. No audio."),
                        language::wide!("录制 GIF","Record GIF"), MB_YESNOCANCEL | MB_ICONWARNING);
                    SAVING.set(false);
                    match choice {
                        IDYES => crate::motion::Mode::Guarded,
                        IDNO => crate::motion::Mode::Fixed,
                        _ => return 0,
                    }
                } else {
                    crate::motion::Mode::Scroll
                };
                cancel();
                crate::motion::start(owner, x, y, w, h, mode, marks);
                return 0;
            }
        }
        Action::Languages => {
            if SESSION.with_borrow(|s| {
                s.as_ref()
                    .and_then(|s| s.selection.as_ref())
                    .is_some_and(|e| e.original_layer.is_some())
            }) {
                toggle_translation(hwnd, 0)
            } else {
                let mode = popup(
                    hwnd,
                    &[
                        text("英文 → 中文 · 覆盖", "English → Chinese · Overlay"),
                        text("英文 → 中文 · 对照", "English → Chinese · Compare"),
                        text("中文 → 英文 · 覆盖", "Chinese → English · Overlay"),
                        text("中文 → 英文 · 对照", "Chinese → English · Compare"),
                        text(
                            "英文 → 中文 · 校对后覆盖",
                            "English → Chinese · Review then overlay",
                        ),
                        text(
                            "英文 → 中文 · 校对后对照",
                            "English → Chinese · Review then compare",
                        ),
                        text(
                            "中文 → 英文 · 校对后覆盖",
                            "Chinese → English · Review then overlay",
                        ),
                        text(
                            "中文 → 英文 · 校对后对照",
                            "Chinese → English · Review then compare",
                        ),
                    ],
                );
                if mode > 0 {
                    toggle_translation(hwnd, mode - 1)
                }
            }
        }
        Action::Translate => toggle_translation(hwnd, 0),
        Action::Ocr
        | Action::OcrCopy
        | Action::OcrBrush
        | Action::Table
        | Action::Document
        | Action::CloudTranslate => {
            let Some((owner, w, h)) = SESSION.with_borrow(|s| {
                let s = s.as_ref()?;
                let a = s.selection.as_ref()?.area;
                Some((s.owner, a.w as u32, a.h as u32))
            }) else {
                return 0;
            };
            SAVING.set(true);
            use crate::ocr::Choice;
            let engine = if matches!(action, Action::CloudTranslate) {
                Some(Choice::Translate)
            } else if matches!(action, Action::Table) {
                Some(Choice::Table)
            } else if matches!(action, Action::Document) {
                Some(Choice::Document)
            } else if matches!(action, Action::OcrCopy) {
                Some(Choice::Local)
            } else if matches!(action, Action::OcrBrush) {
                Some(Choice::Brush)
            } else {
                crate::ocr::choose(hwnd, msg == WM_KEYDOWN)
            };
            SAVING.set(false);
            if matches!(engine, Some(Choice::Brush)) {
                ocr_brush::begin(hwnd);
                return 0;
            }
            if matches!(engine, Some(Choice::Translate)) {
                if SetTimer(hwnd, 94, 60, None) != 0 {
                    let receive = SESSION.with_borrow(|s| {
                        let e = s.as_ref()?.selection.as_ref()?;
                        crate::notes::send_translation(w, h, &e.data)
                    });
                    if let Some(receive) = receive {
                        CLOUD_REPLY.replace(Some(receive));
                        ShowWindow(hwnd, SW_HIDE);
                        return 0;
                    }
                    KillTimer(hwnd, 94);
                }
                SAVING.set(true);
                MessageBoxW(
                    hwnd,
                    language::wide!(
                        "助手窗口正忙或选区过大。",
                        "The assistant is busy or the selection is too large."
                    ),
                    language::wide!("截图翻译", "Screenshot translation"),
                    MB_ICONWARNING,
                );
                SAVING.set(false);
                return 0;
            }
            if let Some(Choice::Table | Choice::Document) = engine {
                let sent = SESSION.with_borrow(|s| {
                    let e = s.as_ref()?.selection.as_ref()?;
                    Some(crate::notes::send_scan(
                        w,
                        h,
                        &e.data,
                        match engine {
                            Some(Choice::Document) => "capture_doc",
                            _ => "scan_table",
                        },
                    ))
                });
                if matches!(sent, Some(true)) {
                    cancel();
                    return 0;
                }
                SAVING.set(true);
                MessageBoxW(
                    hwnd,
                    language::wide!("助手窗口正忙或选区超过 1600 万像素，请关闭助手或缩小选区。","The assistant is busy or the selection exceeds 16 megapixels. Close the assistant or select a smaller area."),
                    language::wide!("截图识别","Screenshot OCR"),
                    MB_ICONWARNING,
                );
                SAVING.set(false);
            } else if let Some(choice) = engine {
                if let Some(e) = SESSION.with_borrow_mut(|s| s.as_mut()?.selection.take()) {
                    cancel();
                    if matches!(action, Action::OcrCopy) {
                        crate::ocr::start_copy(owner, w, h, e.data);
                    } else {
                        crate::ocr::start(owner, w, h, e.data, matches!(choice, Choice::Cloud));
                    }
                }
                return 0;
            }
        }
        Action::Save => {
            let Some((w, h, bytes)) = SESSION.with_borrow(|s| {
                let e = s.as_ref()?.selection.as_ref()?;
                Some((e.area.w as u32, e.area.h as u32, e.data.clone()))
            }) else {
                return 0;
            };
            SAVING.set(true);
            let result = crate::export::save(hwnd, w, h, &bytes);
            if result.is_err() {
                MessageBoxW(
                    hwnd,
                    language::wide!(
                        "文件保存失败，请检查目录和权限",
                        "Could not save. Check the folder and permissions."
                    ),
                    w!("FlowDeck"),
                    MB_ICONWARNING,
                );
            }
            SAVING.set(false);
            if matches!(result, Ok(true)) {
                cancel();
                return 0;
            }
        }
        Action::Drag => {
            SetCapture(hwnd);
        }
        Action::Cancel => {
            cancel();
            return 0;
        }
        Action::Finish(pin) => {
            let result = SESSION.with_borrow_mut(|s| {
                let s = s.as_mut()?;
                let e = s.selection.take()?;
                Some((
                    s.owner,
                    e.area.w as u32,
                    e.area.h as u32,
                    e.data,
                    s.screen.i + e.area.i,
                    s.screen.j + e.area.j,
                ))
            });
            if let Some((owner, w, h, data, x, y)) = result {
                cancel();
                if !crate::finish_capture(owner, w, h, data, x, y, pin) {
                    MessageBoxW(
                        null_mut(),
                        language::wide!(
                            "操作未完成，请检查截图大小或剪贴板是否被占用。",
                            "Check the capture size and whether the clipboard is busy."
                        ),
                        w!("FlowDeck"),
                        MB_ICONWARNING,
                    );
                }
                return 0;
            }
        }
        Action::None => {}
    }
    InvalidateRect(hwnd, null_mut(), 0);
    0
}
pub fn notes_selection() -> Option<Option<crate::store::Content>> {
    if CLOUD_REPLY.with_borrow(|reply| reply.is_some()) {
        return Some(None);
    }
    SESSION.with_borrow(|s| {
        s.as_ref().map(|s| {
            let e = s.selection.as_ref()?;
            if !e.ready_for_export() {
                return None;
            }
            Some(crate::store::Content::Image {
                width: e.area.w as u32,
                height: e.area.h as u32,
                bgra: e.data.clone(),
            })
        })
    })
}
pub(crate) fn overlay_visible() -> bool {
    !WINDOW.get().is_null() && !CLOUD_REPLY.with_borrow(|reply| reply.is_some())
}
pub(crate) fn has_pending_edits() -> bool {
    SAVING.get()
        || CLOUD_REPLY.with_borrow(|reply| reply.is_some())
        || SESSION.with_borrow(|s| {
            s.as_ref()
                .and_then(|s| s.selection.as_ref())
                .is_some_and(|e| {
                    e.pending.is_some()
                        || e.original_layer.is_some()
                        || e.current.is_some()
                        || !e.redo.is_empty()
                        || !e.log.is_empty()
                })
        })
}

pub unsafe fn cancel() {
    let h = WINDOW.get();
    if !h.is_null() {
        DestroyWindow(h);
    }
}
unsafe fn synthetic_session() -> Session {
    let crate::store::Content::Image { bgra, .. } = crate::history::experiment::art(152) else {
        unreachable!()
    };
    let screen = Area {
        i: 0,
        j: 0,
        w: 640,
        h: 360,
    };
    let source = Surface::new(640, 360).unwrap();
    let dim = Surface::new(640, 360).unwrap();
    std::ptr::copy_nonoverlapping(bgra.as_ptr(), source.bits, bgra.len());
    for (d, v) in std::slice::from_raw_parts_mut(dim.bits, bgra.len())
        .iter_mut()
        .zip(&bgra)
    {
        *d = *v >> 1;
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
        pointer: (0, 0),
        selection: None,
        unit: 38,
        work: screen,
    };
    assert!(matches!(s.down((52, 35)), Action::Drag));
    s.up((589, 275));
    s
}

#[test]
fn toolbar_hover_composites_the_updated_strip() {
    unsafe {
        let mut session = synthetic_session();
        let bar = session.selection.as_ref().unwrap().bar;
        let direct = Surface::new(session.screen.w, session.screen.h).unwrap();
        let displayed = Surface::new(session.screen.w, session.screen.h).unwrap();
        session.paint(displayed.dc);
        let clip = bar.bounds.rect();
        let pixel = |surface: &Surface, (x, y): Point| {
            let offset = ((y * surface.width + x) * 4) as usize;
            let data = &surface.pixels()[offset..offset + 3];
            [data[0], data[1], data[2]]
        };
        let first = bar.center(0);
        let second = bar.center(1);
        let probe = |(x, y): Point| (x - bar.cell / 4, y);
        let before = pixel(&displayed, probe(first));
        let outside = pixel(&displayed, (0, 0));
        for point in [first, second] {
            session.pointer = point;
            session.paint(direct.dc);
            session.paint_frame(displayed.dc, clip);
            GdiFlush();
            assert!(session.paint_buffer.borrow().is_some());
            for point in [first, second] {
                assert_eq!(
                    pixel(&displayed, probe(point)),
                    pixel(&direct, probe(point))
                );
            }
            assert_eq!(pixel(&displayed, (0, 0)), outside);
            if point == first {
                assert_ne!(pixel(&displayed, probe(first)), before);
            } else {
                assert_eq!(pixel(&displayed, probe(first)), before);
            }
        }
    }
}

#[test]
#[ignore = "requires verify_capture_review.py and private desktop"]
fn review_session() {
    use std::{
        fs,
        time::{Duration, Instant},
    };
    assert_eq!(std::env::var("FD_PRIVATE_REVIEW").as_deref(), Ok("1"));
    std::panic::set_hook(Box::new(|info| {
        let _ = std::fs::write("review-error.txt", format!("{info}"));
    }));
    let original = fs::read("review.bgra").unwrap();
    unsafe {
        let mut class: WNDCLASSW = zeroed();
        class.lpfnWndProc = Some(crate::proc);
        class.lpszClassName = w!("FlowDeckReviewHost");
        class.hInstance = GetModuleHandleW(std::ptr::null());
        assert_ne!(RegisterClassW(&class), 0);
        let owner = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            class.lpszClassName,
            std::ptr::null(),
            WS_POPUP,
            0,
            0,
            320,
            300,
            null_mut(),
            null_mut(),
            class.hInstance,
            std::ptr::null(),
        );
        assert!(!owner.is_null());
        crate::WIN.set(owner);
        crate::search::create(owner);
        crate::hotkeys::start(owner);
        let backup_key = crate::hotkeys::review_backup(owner);
        let mut f1 = (VK_F1 as isize) << 16;
        let open = |id, combo| {
            assert_ne!(PostMessageW(owner, WM_HOTKEY, id, combo), 0);
            let mut hotkey: MSG = zeroed();
            assert_ne!(
                PeekMessageW(&mut hotkey, owner, WM_HOTKEY, WM_HOTKEY, PM_REMOVE),
                0
            );
            DispatchMessageW(&hotkey);
            assert!(crate::capture_blocks(WM_HOTKEY, 7));
            assert_eq!(IsWindowVisible(owner), 0);
            assert!(!crate::history::active());
            SendMessageW(owner, crate::TOGGLE, 100, 100);
            assert_eq!(IsWindowVisible(owner), 0, "panel during capture delay");
            SendMessageW(owner, crate::TRAY, 1, WM_LBUTTONUP as isize);
            assert!(!crate::history::active(), "history during capture delay");
            let start = Instant::now();
            while WINDOW.get().is_null() {
                assert!(start.elapsed() < Duration::from_secs(5));
                let mut msg: MSG = zeroed();
                while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            let h = WINDOW.get();
            assert_ne!(IsWindowVisible(h), 0);
            SendMessageW(owner, crate::TOGGLE, 100, 100);
            assert_eq!(IsWindowVisible(owner), 0, "panel over capture");
            assert!(!crate::capture_blocks(WM_HOTKEY, 7));
            assert!(crate::capture_blocks(WM_HOTKEY, 1));
            SendMessageW(owner, crate::TRAY, 1, WM_LBUTTONUP as isize);
            assert!(!crate::history::active(), "history over capture");
            assert_eq!(IsWindowVisible(owner), 0);
            SendMessageW(h, WM_LBUTTONDOWN, 1, 52 | (35 << 16));
            SendMessageW(h, WM_MOUSEMOVE, 1, 589 | (275 << 16));
            SendMessageW(h, WM_LBUTTONUP, 0, 589 | (275 << 16));
            assert!(SESSION
                .with_borrow(|s| s.as_ref().unwrap().selection.as_ref().unwrap().data == original));
            h
        };
        SendMessageW(owner, crate::TOGGLE, 100, 100);
        assert_ne!(IsWindowVisible(owner), 0);
        let backup = open(4, backup_key);
        let tool = SESSION.with_borrow(|s| {
            let bar = s.as_ref().unwrap().selection.as_ref().unwrap().bar;
            let (x, y) = bar.center(0);
            (x | (y << 16)) as isize
        });
        SendMessageW(backup, WM_LBUTTONDOWN, 1, tool);
        SendMessageW(backup, WM_LBUTTONUP, 0, tool);
        assert!(!has_pending_edits());
        SendMessageW(backup, WM_LBUTTONDOWN, 1, 120 | (75 << 16));
        SendMessageW(backup, WM_MOUSEMOVE, 1, 235 | (151 << 16));
        SendMessageW(backup, WM_LBUTTONUP, 0, 235 | (151 << 16));
        assert!(has_pending_edits());
        assert!(
            SESSION.with_borrow(|s| s.as_ref().unwrap().selection.as_ref().unwrap().log.len() == 1)
        );
        SendMessageW(owner, WM_HOTKEY, 4, backup_key);
        assert_eq!(WINDOW.get(), backup);
        // Exercise window-level hit testing and routing, including the
        // contextual row, without sending input to the user's desktop.
        let pixels = || {
            SESSION.with_borrow(|s| s.as_ref().unwrap().selection.as_ref().unwrap().data.clone())
        };
        let click = |action| {
            let at = SESSION.with_borrow(|s| {
                let bar = s.as_ref().unwrap().selection.as_ref().unwrap().bar;
                let (x, y) = bar.center(action);
                (x | (y << 16)) as isize
            });
            SendMessageW(backup, WM_LBUTTONDOWN, 1, at);
            SendMessageW(backup, WM_LBUTTONUP, 0, at);
            assert_eq!(WINDOW.get(), backup);
        };
        let rectangle = pixels();
        assert!(rectangle != original);
        click(4);
        assert!(pixels() == original);
        click(14);
        assert!(pixels() == rectangle);
        click(11);
        assert!(SESSION.with_borrow(|s| s.as_ref().unwrap().caption_row().is_some()));
        click(11);
        assert!(SESSION.with_borrow(|s| s.as_ref().unwrap().caption_row().is_none()));
        assert!(pixels() == rectangle);
        click(3);
        assert!(SESSION.with_borrow(|s| s.as_ref().unwrap().options_row().is_some()));
        SendMessageW(backup, WM_LBUTTONDOWN, 1, 78 | (110 << 16));
        SendMessageW(backup, WM_MOUSEMOVE, 1, 430 | (192 << 16));
        SendMessageW(backup, WM_LBUTTONUP, 0, 430 | (192 << 16));
        let mosaic = pixels();
        assert!(mosaic != rectangle);
        click(4);
        assert!(pixels() == rectangle);
        click(14);
        assert!(pixels() == mosaic);
        click(4);
        click(4);
        assert!(pixels() == original);
        fs::write("edits.checked", "ok").unwrap();
        SendMessageW(backup, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert!(WINDOW.get().is_null());
        if !crate::hotkeys::active(6) {
            SendMessageW(owner, WM_HOTKEY, 6, f1);
            assert_eq!(KillTimer(owner, 71), 0);
            crate::hotkeys::release(owner);
            crate::hotkeys::benchmark_capture(owner);
            f1 = ((VK_F24 as isize) << 16) | 7;
            fs::write("f1.conflict", "tested with Ctrl+Alt+Shift+F24").unwrap();
        }
        SendMessageW(owner, crate::TRAY, 1, WM_LBUTTONUP as isize);
        assert!(crate::history::active() && IsWindowVisible(owner) != 0);
        let first = open(6, f1);
        SendMessageW(first, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert!(WINDOW.get().is_null());
        SendMessageW(owner, WM_TIMER, 71, 0);
        assert!(WINDOW.get().is_null(), "stale capture timer after Escape");
        SendMessageW(owner, crate::TOGGLE, 100, 100);
        assert_ne!(IsWindowVisible(owner), 0);
        SendMessageW(owner, crate::TOGGLE, 100, 100);
        assert_eq!(IsWindowVisible(owner), 0);
        let restored = crate::hotkeys::exercise_screenshot_retry(owner);
        let retry = open(6, restored);
        SendMessageW(retry, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert!(WINDOW.get().is_null());
        let h = open(4, backup_key);
        fs::write("retry.checked", "ok").unwrap();
        fs::write("hotkeys.checked", "ok").unwrap();

        for phase in ["escape", "cancel", "apply", "close"] {
            fs::write("phase", phase).unwrap();
            toggle_translation(
                h,
                if std::env::var_os("FD_REVIEW_NO_MODEL").is_some() {
                    0
                } else {
                    4
                },
            );
            assert!(REVIEWING.with_borrow(|tx| tx.is_some()));
            SendMessageW(owner, WM_HOTKEY, 6, f1);
            assert_eq!(WINDOW.get(), h);
            assert_eq!(KillTimer(owner, 71), 0);
            SendMessageW(h, WM_ACTIVATE, 0, 0);
            let start = Instant::now();
            let mut interrupted = false;
            while REVIEWING.with_borrow(|tx| tx.is_some()) {
                assert!(start.elapsed() < Duration::from_secs(75), "{phase}");
                let mut msg: MSG = zeroed();
                while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                if !interrupted && std::path::Path::new(&format!("{phase}.ready")).exists() {
                    interrupted = true;
                    if phase == "escape" {
                        SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
                    } else if phase == "close" {
                        SendMessageW(h, WM_CLOSE, 0, 0);
                    }
                }
                std::thread::sleep(Duration::from_millis(15));
            }
            assert!(interrupted);
            if phase == "close" {
                assert!(WINDOW.get().is_null());
                break;
            }
            assert_eq!(WINDOW.get(), h);
            SESSION.with_borrow(|s| {
                let e = s.as_ref().unwrap().selection.as_ref().unwrap();
                assert!(e.pending.is_none());
                if phase == "apply" {
                    assert_ne!(e.data, original);
                    assert!(e.original_layer.as_ref() == Some(&original));
                } else {
                    assert!(e.data == original && e.original_layer.is_none());
                }
            });
            if phase == "apply" {
                SendMessageW(owner, WM_HOTKEY, 6, f1);
                assert_eq!(WINDOW.get(), h);
                toggle_translation(h, 0);
                assert!(SESSION.with_borrow(|s| s
                    .as_ref()
                    .unwrap()
                    .selection
                    .as_ref()
                    .unwrap()
                    .data
                    == original));
            }
        }
        crate::hotkeys::release(owner);
        DestroyWindow(owner);
        std::thread::sleep(Duration::from_millis(600));
        fs::write("verified", "ok").unwrap();
    }
}

#[test]
fn recording_guard() {
    let mut s = unsafe { synthetic_session() };
    let e = s.selection.as_mut().unwrap();
    assert!(e.recording_marks(false).unwrap().is_empty());
    e.tool = Tool::Mosaic;
    e.drawing = true;
    s.down((190, 98));
    s.moved((348, 182));
    assert!(s.selection.as_ref().unwrap().recording_marks(true).is_err());
    unsafe {
        s.up((348, 182));
    }
    let e = s.selection.as_mut().unwrap();
    assert!(e.recording_marks(false).is_err());
    assert_eq!(e.recording_marks(true).unwrap()[0].tool, Tool::Mosaic);
    e.original_layer = Some(e.data.clone());
    assert!(e.recording_marks(true).is_err());
    e.original_layer = None;
    s.undo();
    assert!(s
        .selection
        .as_ref()
        .unwrap()
        .recording_marks(false)
        .unwrap()
        .is_empty());
}
#[test]
#[ignore = "run inside isolated OCR package via verify_capture_doc.py"]
fn export_annotated_selection() {
    unsafe {
        let mut s = synthetic_session();
        let raw = s.selection.as_ref().unwrap().data.clone();
        for tool in [Tool::Mosaic, Tool::Rect] {
            let e = s.selection.as_mut().unwrap();
            e.drawing = true;
            e.tool = tool;
            let before = e.data.clone();
            s.down((190, 98));
            s.moved((348, 182));
            assert!(!s.selection.as_ref().unwrap().ready_for_export());
            s.up((348, 182));
            assert!(before != s.selection.as_ref().unwrap().data);
        }
        let s = caption_bar::with_test_caption(s);
        let e = s.selection.as_ref().unwrap();
        assert!(e.ready_for_export() && e.data != raw);
        let path = std::env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .to_path_buf();
        assert!(path.join("capture-test.marker").is_file());
        std::fs::write(
            path.join("expected.png"),
            crate::export::png(e.area.w as u32, e.area.h as u32, &e.data).unwrap(),
        )
        .unwrap();
        SESSION.replace(Some(s));
        let mut old = [0u8; 256];
        assert_ne!(GetKeyboardState(old.as_mut_ptr()), 0);
        let mut ctrl = old;
        ctrl[VK_CONTROL as usize] = 128;
        assert_ne!(SetKeyboardState(ctrl.as_ptr()), 0);
        proc(null_mut(), WM_KEYDOWN, 68, 0);
        SetKeyboardState(old.as_ptr());
        SESSION.take();
        let start = std::time::Instant::now();
        while !path.join("finished").exists() && start.elapsed().as_secs() < 60 {
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        assert!(path.join("finished").exists());
    }
}
#[test]
#[ignore = "requires disposable portable copy and loopback fixture via verify_capture_collection.py"]
fn collect_annotated_selection() {
    unsafe {
        let dir = std::env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .to_owned();
        assert!(dir.join("capture-test.marker").is_file());
        assert!(std::env::var_os("FD_NOTE_FIXTURE").is_some());
        let mut s = synthetic_session();
        for (tool, a, b) in [
            (Tool::Mosaic, (190, 98), (348, 182)),
            (Tool::Brush, (80, 75), (139, 143)),
            (Tool::Fill, (375, 80), (450, 125)),
            (Tool::Arrow, (417, 190), (470, 165)),
        ] {
            let e = s.selection.as_mut().unwrap();
            e.drawing = true;
            e.tool = tool;
            e.style.rgb = 0x183458;
            let before = e.data.clone();
            s.down(a);
            s.moved(b);
            SESSION.replace(Some(s));
            assert!(matches!(notes_selection(), Some(None)));
            s = SESSION.take().unwrap();
            s.up(b);
            assert!(before != s.selection.as_ref().unwrap().data);
        }
        let s = caption_bar::with_test_caption(s);
        let e = s.selection.as_ref().unwrap();
        let index = ((100 - e.area.j) * e.area.w + 400 - e.area.i) as usize * 4;
        assert_eq!(&e.data[index..index + 4], &[0x58, 0x34, 0x18, 255]);
        std::fs::write(
            dir.join("expected.png"),
            crate::export::png(e.area.w as u32, e.area.h as u32, &e.data).unwrap(),
        )
        .unwrap();
        SESSION.replace(Some(s));
        crate::notes::collect(null_mut(), true);
        SESSION.take();
        let start = std::time::Instant::now();
        while !dir.join("finished").exists() && start.elapsed().as_secs() < 35 {
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        assert!(dir.join("finished").exists());
    }
}
fn capture_message(msg: &str) -> &str {
    if !language::english() {
        return msg;
    }
    match msg{
        "请先完成当前笔画或调整，等待翻译结束后再录制。"=>"Finish editing and wait for translation before recording.",
        "录制会重新采集屏幕，无法保留译文覆盖。请切回原图后再录制。"=>"Recording captures the live screen. Switch back to the original first.",
        "滚动后批注和马赛克无法跟随内容。未开始长截图，当前批注已保留。请先保存，或重新框选无遮挡需求的区域。"=>"Annotations and mosaics cannot follow scrolling content. Your marks are intact. Save first or select an area that needs no redaction.",
        "无法定位翻译组件"=>"Cannot locate translation components.",
        "未找到离线模型，请使用截图校对入口。"=>"No offline model. Use screenshot review.",
        "未找到 Python，请查看翻译安装说明。"=>"Python not found. Check the translation setup instructions.",
        "无法启动本机翻译"=>"Cannot start local translation.",
        "翻译进程中断"|"翻译已中断"=>"Translation interrupted.",
        "无法读取译图"=>"Cannot read the translated image.",
        "未识别到所选语言的文字，请重新框选或检查语言方向。"=>"No text detected in the selected language. Check the translation direction or select another area.",
        "缺少对应语言模型，请解压完整翻译包。"=>"Missing language model. Extract the complete translation package.",
        "选区文字过多，请分段框选。"=>"Too much text. Select a smaller section.",
        "本机翻译失败，请检查 Tesseract 英文包、Python 和模型。"=>"Local translation failed. Check the Tesseract English pack, Python and language models.",
        "图片编码失败"=>"Could not encode the image.",
        _=>msg,
    }
}

#[test]
fn wrapped_capture_toolbar_hit_targets_and_options() {
    unsafe {
        let mut session = synthetic_session();
        session.work = Area {
            i: 32,
            j: 16,
            w: 456,
            h: 332,
        };
        session.unit = 76;
        let e = session.selection.as_mut().unwrap();
        e.bar = toolbar(e.area, session.work, session.unit);
        let bar = e.bar;
        assert_eq!(bar.columns, 10);
        assert!(bar.cell > (session.work.w - 12) / CELLS);
        assert!(bar.bounds.i >= session.work.i);
        assert!(bar.bounds.i + bar.bounds.w <= session.work.i + session.work.w);
        assert!(bar.bounds.j >= session.work.j);
        assert!(bar.bounds.j + bar.bounds.h <= session.work.j + session.work.h);
        for &action in &crate::toolbar::ORDER {
            assert_eq!(bar.action_at(bar.center(action)), Some(action));
        }
        assert_eq!(bar.center(4).1, bar.center(13).1);
        let surface = Surface::new(640, 360).unwrap();
        for action in [1, 15, 7] {
            session.down(bar.center(action));
            let options = if action == 7 {
                session.ocr_row()
            } else {
                session.options_row()
            }
            .unwrap()
            .bounds;
            assert!(options.top >= session.work.j);
            assert!(options.bottom <= session.work.j + session.work.h);
            assert!(options.bottom <= bar.bounds.j || options.top >= bar.bounds.j + bar.bounds.h);
            session.paint(surface.dc);
        }
    }
}

#[test]
fn wrapped_capture_reserves_an_option_row_when_space_is_split() {
    for (work_height, selection_top, selection_height) in [(300, 10, 240), (180, 150, 26)] {
        let mut session = unsafe { synthetic_session() };
        session.work = Area {
            i: 32,
            j: 16,
            w: 456,
            h: work_height,
        };
        session.unit = 88;
        let selection = session.selection.as_mut().unwrap();
        selection.area = Area {
            i: 40,
            j: session.work.j + selection_top,
            w: 400,
            h: selection_height,
        };
        selection.bar = toolbar(selection.area, session.work, session.unit);
        let bar = selection.bar;
        assert_eq!(bar.columns, 10);
        for &action in &crate::toolbar::ORDER {
            assert_eq!(bar.action_at(bar.center(action)), Some(action));
        }
        for action in [0, 11, 7] {
            session.down(bar.center(action));
            let options = match action {
                7 => session.ocr_row(),
                11 => session.caption_row(),
                _ => session.options_row(),
            }
            .expect("the active tool needs space for its options")
            .bounds;
            assert!(options.bottom - options.top >= bar.row_height * 3 / 4);
            assert!(options.top >= session.work.j);
            assert!(options.bottom <= session.work.j + session.work.h);
            assert!(options.bottom <= bar.bounds.j || options.top >= bar.bounds.j + bar.bounds.h);
        }
    }
}

#[test]
fn capture_bilingual_toolbar() {
    unsafe {
        let mut s = synthetic_session();
        let dest = Surface::new(640, 360).unwrap();
        let initial = s.selection.as_ref().unwrap().data.clone();
        for en in [false, true, false] {
            language::test_english(en);
            let bar = s.selection.as_ref().unwrap().bar;
            assert!(crate::toolbar::ORDER.ends_with(&[4, 14, 18, 12, 13]));
            for &i in &crate::toolbar::ORDER {
                s.pointer = bar.center(i);
                assert_eq!(s.hovered(), i as i32);
                let hint = button_hint(i as usize, false, false);
                assert_eq!(
                    hint.is_ascii() || !hint.chars().any(|c| ('一'..='龥').contains(&c)),
                    en
                );
                s.paint(dest.dc);
                GdiFlush();
                assert_eq!(s.selection.as_ref().unwrap().data, initial);
            }
            assert_eq!(capture_message("翻译已中断").is_ascii(), en);
        }
    }
}

/// Simulate the real toolbar on synthetic pixels, without a desktop DC or live clipboard.
pub unsafe fn demo(file: &mut std::fs::File) {
    let mut s = synthetic_session();
    let screen = s.screen;
    s.work = screen;
    s.unit = 44;
    let e = s.selection.as_mut().unwrap();
    e.bar = toolbar(e.area, screen, 44);
    let rect_button = e.bar.center(0);
    s.down(rect_button);
    s.down((384, 48));
    s.up((524, 172));
    let after_rect = s.selection.as_ref().unwrap().data.clone();
    s.down((100, 62));
    s.up((267, 154));
    let two_rects = s.selection.as_ref().unwrap().data.clone();
    s.undo();
    assert!(after_rect == s.selection.as_ref().unwrap().data);
    s.undo();
    s.undo();
    s.redo();
    assert!(after_rect == s.selection.as_ref().unwrap().data);
    s.redo();
    s.redo();
    assert!(two_rects == s.selection.as_ref().unwrap().data);
    s.selection.as_mut().unwrap().tool = Tool::Eraser;
    s.down((162, 110));
    assert_eq!(s.selection.as_ref().unwrap().log.len(), 2);
    s.down((100, 100));
    assert_eq!(s.selection.as_ref().unwrap().data, after_rect);
    s.undo();
    s.erase(None);
    assert!(s.selection.as_ref().unwrap().log.is_empty());
    s.undo();
    assert_eq!(s.selection.as_ref().unwrap().data, two_rects);
    s.redo();
    assert!(s.selection.as_ref().unwrap().log.is_empty());
    s.undo();
    for tool in [
        Tool::Line,
        Tool::Arrow,
        Tool::DoubleArrow,
        Tool::ReverseArrow,
    ] {
        s.selection.as_mut().unwrap().tool = tool;
        s.down((200, 130));
        let e = s.selection.as_mut().unwrap();
        assert_eq!(e.constrained((318, 146)), (318, 130));
        assert_eq!(e.constrained((180, 42)), (200, 42));
        assert_eq!(e.constrained((130, 180)), (140, 190));
        assert_eq!(e.constrained((80, 5)), (105, 35));
        e.current = None;
    }
    for tool in [
        Tool::DoubleArrow,
        Tool::ReverseArrow,
        Tool::Blur,
        Tool::Rect,
        Tool::Oval,
        Tool::Rounded,
        Tool::Polygon,
        Tool::Line,
    ] {
        let e = s.selection.as_mut().unwrap();
        e.tool = tool;
        e.style.dashed = true;
        s.down((90, 53));
        if matches!(tool, Tool::Line | Tool::Polygon) {
            s.moved((190, 53));
            s.selection.as_mut().unwrap().bend();
        }
        s.moved((285, 170));
        let e = s.selection.as_ref().unwrap();
        let (w, h) = (e.area.w as u32, e.area.h as u32);
        let mut preview = e.data.clone();
        apply(&mut preview, w, h, e.current.as_ref().unwrap());
        assert!(preview != two_rects);
        s.up((285, 170));
        let committed = &s.selection.as_ref().unwrap().data;
        assert!(preview == *committed);
        assert!(
            crate::export::png(w, h, &preview).unwrap()
                == crate::export::png(w, h, committed).unwrap()
        );
        s.undo();
        assert!(s.selection.as_ref().unwrap().data == two_rects);
    }
    s.selection.as_mut().unwrap().style.dashed = false;
    s.selection.as_mut().unwrap().tool = Tool::Line;
    s.down((130, 105));
    s.moved((190, 105));
    s.selection.as_mut().unwrap().bend();
    let end = s.selection.as_ref().unwrap().constrained((194, 155));
    assert_eq!(end, (190, 155));
    s.up(end);
    assert_eq!(
        s.selection
            .as_ref()
            .unwrap()
            .log
            .last()
            .unwrap()
            .points
            .len(),
        3
    );
    s.undo();
    s.selection.as_mut().unwrap().tool = Tool::Rect;
    assert!(two_rects == s.selection.as_ref().unwrap().data);
    s.undo();
    let bar = s.selection.as_ref().unwrap().bar;
    let button = |i: usize| bar.center(i);
    s.down(button(1));
    s.down((197, 180));
    s.up((372, 114));
    assert!(s.selection.as_ref().unwrap().redo.is_empty());
    assert_ne!(after_rect, s.selection.as_ref().unwrap().data);
    let dest = Surface::new(640, 360).unwrap();
    let before = s.selection.as_ref().unwrap().data.clone();
    {
        let e = s.selection.as_mut().unwrap();
        e.tool = Tool::Brush;
        e.style.block = 10;
        e.style.brush = 26;
    }
    s.down((85, 148));
    s.moved((127, 159));
    assert!(SESSION.replace(Some(s)).is_none());
    assert!(matches!(notes_selection(), Some(None)));
    let mut s = SESSION.take().unwrap();
    s.up((152, 149));
    let brushed = s.selection.as_ref().unwrap().data.clone();
    assert_ne!(before, brushed);
    s.undo();
    assert_eq!(before, s.selection.as_ref().unwrap().data);
    s.redo();
    assert_eq!(brushed, s.selection.as_ref().unwrap().data);
    {
        let e = s.selection.as_mut().unwrap();
        e.tool = Tool::Oval;
        e.style.rgb = 0x2879de;
        e.style.width = 5;
    }
    s.down((102, 79));
    s.up((256, 132));
    for (tool, p, q, rgb) in [
        (Tool::Tint, (389, 54), (518, 165), 0x4285f4),
        (Tool::Highlight, (115, 214), (281, 214), 0xffdf24),
        (Tool::Number, (89, 214), (89, 214), 0x245eb8),
        (Tool::Number, (363, 61), (363, 61), 0x245eb8),
    ] {
        let e = s.selection.as_mut().unwrap();
        e.tool = tool;
        e.style.rgb = rgb;
        e.style.size = 20;
        let old = e.data.clone();
        s.down(p);
        s.up(q);
        assert!(s.selection.as_ref().unwrap().data != old);
    }
    let e = s.selection.as_mut().unwrap();
    assert_eq!(e.log.last().unwrap().text, "2");
    e.checkpoint();
    let old = e.data.clone();
    e.log.push(Mark {
        tool: Tool::Text,
        points: vec![e.area.local((118, 199))],
        text: "重点区域 · 示例".into(),
        style: e.style,
    });
    s.rebuild();
    assert!(s.selection.as_ref().unwrap().data != old);
    assert!(SESSION.replace(Some(s)).is_none());
    let Some(Some(crate::store::Content::Image {
        width,
        height,
        bgra,
    })) = notes_selection()
    else {
        panic!("missing annotated capture")
    };
    let mut s = SESSION.take().unwrap();
    let selection = s.selection.as_ref().unwrap();
    assert_eq!(
        (width, height),
        (selection.area.w as u32, selection.area.h as u32)
    );
    assert_eq!(bgra, selection.data);
    // Selection events consult the host monitor. Use the synthetic work
    // area for painting so the tooltip must fit in the test bitmap.
    s.work = screen;
    s.pointer = button(3);
    s.paint(dest.dc);
    s.selection.as_mut().unwrap().tool = Tool::Select;
    s.down((89, 214));
    s.up((99, 219));
    let e = s.selection.as_ref().unwrap();
    assert_eq!(
        e.log[e.selected.unwrap()].points[0],
        e.area.local((99, 219))
    );
    s.down((118, 238));
    s.up((133, 253));
    let e = s.selection.as_ref().unwrap();
    assert!(e.log[e.selected.unwrap()].style.size > 20);
    let n = e.log.len();
    SESSION.replace(Some(s));
    remove();
    let mut s = SESSION.take().unwrap();
    assert_eq!(s.selection.as_ref().unwrap().log.len(), n - 1);
    for _ in 0..8 {
        s.undo();
    }
    s.undo();
    s.undo();
    s.selection.as_mut().unwrap().tool = Tool::Arrow;
    GdiFlush();
    crate::pin::bmp(file, 640, 360, dest.pixels()).unwrap();
    // Feed a completed synthetic translation into the real overlay and toggle it off.
    let saved = s.selection.as_ref().unwrap().data.clone();
    let (tx, rx) = std::sync::mpsc::channel();
    s.selection.as_mut().unwrap().pending = Some(rx);
    tx.send(Ok(vec![42; saved.len()])).unwrap();
    SESSION.replace(Some(s));
    poll_translation(null_mut());
    SESSION
        .with_borrow(|s| assert_eq!(s.as_ref().unwrap().selection.as_ref().unwrap().data[0], 42));
    toggle_translation(null_mut(), 0);
    let mut s = SESSION.take().unwrap();
    assert_eq!(s.selection.as_ref().unwrap().data, saved);
    assert!(matches!(s.down(button(13)), Action::Finish(false)));
    assert!(matches!(s.down(button(9)), Action::CloudTranslate));
    assert!(matches!(s.down(button(8)), Action::None));
    assert!(s.selection.as_ref().unwrap().tool == Tool::Select);
    s.down(button(8));
    assert!(matches!(s.down(button(5)), Action::Finish(true)));
    assert!(matches!(s.down(button(6)), Action::Save));
    for (index, expected) in [Action::OcrCopy, Action::OcrBrush, Action::Ocr]
        .into_iter()
        .enumerate()
    {
        assert!(matches!(s.down(button(7)), Action::None));
        let p = s.ocr_row().unwrap().cells[index];
        assert_eq!(
            std::mem::discriminant(&s.down(((p.left + p.right) / 2, p.top + 1))),
            std::mem::discriminant(&expected)
        );
        assert!(s.ocr_row().is_none());
    }
    s.down(button(7));
    assert!(matches!(s.down(button(7)), Action::None));
    assert!(s.ocr_row().is_none());
    assert!(matches!(s.down(button(12)), Action::Cancel));
    s.undo();
    assert!(matches!(s.down((52, 35)), Action::Drag));
    s.up((33, 22));
    s.redo();
    assert_eq!(
        s.selection.as_ref().unwrap().log[1].points[0],
        (197 - 33, 180 - 22)
    );
    let changed = s.selection.as_ref().unwrap();
    assert_eq!(changed.area.i, 33);
    assert_eq!(changed.log.len(), 2);
    assert_eq!(changed.log[0].points[0], (384 - 33, 48 - 22));
    assert!(!changed.drawing);
    s.down((180, 140));
    s.up((170, 145));
    let moved = s.selection.as_ref().unwrap();
    assert_eq!((moved.area.i, moved.area.j), (23, 27));
    assert_eq!(moved.log[0].points[0], (384 - 23, 48 - 27));
    s.pin = true;
    s.selection = None;
    s.down((500, 249));
    assert!(matches!(s.up((78, 70)), Action::Finish(true)));
}
pub unsafe fn start(owner: HWND, auto_pin: bool) -> bool {
    if !WINDOW.get().is_null() {
        return false;
    }
    let Some(s) = Session::take(owner, auto_pin) else {
        return false;
    };
    show_session(s)
}

unsafe fn show_session(s: Session) -> bool {
    let a = s.screen;
    let mut c: WNDCLASSW = zeroed();
    c.lpszClassName = w!("FlowDeckCaptureOverlay");
    c.style = CS_DBLCLKS;
    c.lpfnWndProc = Some(proc);
    c.hCursor = LoadCursorW(null_mut(), IDC_CROSS);
    c.hInstance = GetModuleHandleW(std::ptr::null());
    if RegisterClassW(&c) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
        return false;
    }
    let h = CreateWindowExW(
        WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
        c.lpszClassName,
        language::wide!("FlowDeck · 截图", "FlowDeck · Capture"),
        WS_POPUP | WS_CLIPCHILDREN,
        a.i,
        a.j,
        a.w,
        a.h,
        null_mut(),
        null_mut(),
        c.hInstance,
        null_mut(),
    );
    if h.is_null() {
        return false;
    }
    WINDOW.set(h);
    SESSION.set(Some(s));
    ShowWindow(h, SW_SHOW);
    SetForegroundWindow(h);
    UpdateWindow(h);
    true
}
