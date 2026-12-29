//! Edit in source coordinates. Zoom and opacity are presentation-only.
use super::*;
use crate::ink::{apply, Mark, Style, Tool};
#[cfg(test)]
use std::borrow::Cow;

const TOOLS: &[(Tool, &str)] = &[
    (Tool::Arrow, "箭头"),
    (Tool::DoubleArrow, "双向箭头"),
    (Tool::Line, "直线"),
    (Tool::Rect, "矩形"),
    (Tool::Oval, "椭圆"),
    (Tool::Pen, "画笔"),
    (Tool::Highlight, "荧光笔"),
    (Tool::Mosaic, "矩形马赛克"),
    (Tool::Brush, "画笔马赛克"),
    (Tool::Blur, "模糊"),
    (Tool::Text, "文字"),
    (Tool::Number, "自动编号"),
    (Tool::Rounded, "圆角矩形\tQ"),
    (Tool::Bubble, "文字气泡 · 点击指向位置\tK"),
];
const COLORS: [u32; 6] = [0xed3541, 0x2879de, 0x14a78b, 0xffba36, 0x191919, 0xffffff];
const WIDTHS: [u8; 5] = [1, 3, 5, 8, 12];
const SIZES: [u8; 5] = [16, 24, 32, 48, 64];
const BLOCKS: [u8; 5] = [6, 10, 14, 22, 32];
const BRUSHES: [u8; 5] = [16, 24, 38, 60, 96];
const OPACITIES: [u8; 4] = [20, 40, 60, 80];
const TOOL_START: i32 = 20;
const OUTLINE: i32 = 120;
const SOLID: i32 = 121;
const TINTED: i32 = 122;
const CONTINUOUS: i32 = 123;
const DASHED: i32 = 124;

fn shape(tool: Tool) -> bool {
    matches!(tool, Tool::Rect | Tool::Rounded | Tool::Oval)
}

fn tool_command(tool: Tool) -> i32 {
    TOOLS
        .iter()
        .position(|(item, _)| *item == tool)
        .map_or(0, |index| TOOL_START + index as i32)
}

fn relevant(tool: Tool, style: Style, base: i32) -> bool {
    use Tool::*;
    match base {
        50 => !matches!(tool, Brush | Blur | Mosaic),
        60 => {
            matches!(tool, Arrow | DoubleArrow | Line | Pen | Highlight)
                || (shape(tool) && !style.solid)
        }
        70 => matches!(tool, Text | Bubble | Number),
        80 => matches!(tool, Text | Bubble),
        90 => matches!(tool, Brush | Blur | Mosaic),
        100 => tool == Brush,
        110 => tool == Highlight || (shape(tool) && style.solid && style.translucent),
        OUTLINE => shape(tool),
        DASHED => matches!(tool, Arrow | DoubleArrow | Line) || (shape(tool) && !style.solid),
        _ => false,
    }
}

pub(super) struct Draft {
    pixels: Vec<u8>,
    tool: Tool,
    style: Style,
    marks: Vec<Mark>,
    redo: Vec<Mark>,
    stroke: Option<Mark>,
    typing: bool,
}
impl Draft {
    #[cfg(test)]
    pub(super) fn preview(&self, w: u32, h: u32) -> Cow<'_, [u8]> {
        if let Some(m) = &self.stroke {
            let mut data = self.pixels.clone();
            apply(&mut data, w, h, m);
            Cow::Owned(data)
        } else {
            Cow::Borrowed(&self.pixels)
        }
    }
    pub(super) fn display(&mut self, w: u32, h: u32, show: impl FnOnce(&[u8])) {
        if let Some(mark) = &self.stroke {
            crate::ink::with_preview(&mut self.pixels, w, h, mark, show);
        } else {
            show(&self.pixels);
        }
    }
    fn commit(&mut self, w: u32, h: u32) {
        let Some(mut m) = self.stroke.take() else {
            return;
        };
        if !m.finish_path() {
            return;
        }
        if m.points.len() == 1
            && !matches!(
                m.tool,
                Tool::Number
                    | Tool::Text
                    | Tool::Bubble
                    | Tool::Highlight
                    | Tool::Brush
                    | Tool::Pen
            )
        {
            return;
        }
        apply(&mut self.pixels, w, h, &m);
        self.marks.push(m);
        self.redo.clear();
    }
    fn move_to(&mut self, pt: (i32, i32)) {
        let Some(m) = &mut self.stroke else { return };
        m.move_to(pt);
    }
}

pub(super) unsafe fn begin(h: HWND, p: &Pin) {
    let Content::Image { bgra, .. } = p.image.as_ref() else {
        return;
    };
    if p.draft.borrow().is_some() {
        return;
    }
    stop_drag(h, p);
    p.draft.replace(Some(Draft {
        pixels: bgra.clone(),
        tool: Tool::Arrow,
        style: Style::default(),
        marks: vec![],
        redo: vec![],
        stroke: None,
        typing: false,
    }));
    InvalidateRect(h, null(), 0);
}

pub(super) unsafe fn choose_family(h: HWND, p: &Pin, id: usize) {
    let tool = match id {
        0 => Tool::Rect,
        1 => Tool::Arrow,
        2 => Tool::Pen,
        3 => Tool::Mosaic,
        11 => Tool::Text,
        15 => Tool::Number,
        _ => return,
    };
    begin(h, p);
    command(h, p, tool_command(tool));
}

fn family(tool: Tool) -> i32 {
    match tool {
        Tool::Rect | Tool::Rounded | Tool::Oval => 0,
        Tool::Arrow | Tool::DoubleArrow | Tool::Line => 1,
        Tool::Pen | Tool::Highlight => 2,
        Tool::Mosaic | Tool::Brush | Tool::Blur => 3,
        Tool::Text | Tool::Bubble => 11,
        Tool::Number => 15,
        Tool::Select => 8,
        _ => -1,
    }
}

fn strip(draft: &Draft) -> Vec<(i32, &'static str, bool)> {
    let tool = draft.tool;
    let style = draft.style;
    let mode = |t, label| (tool_command(t), label, tool == t);
    let mut options = match family(tool) {
        0 => vec![
            mode(Tool::Rect, "□"),
            mode(Tool::Rounded, "▢"),
            mode(Tool::Oval, "○"),
            (OUTLINE, "空心", !style.solid),
            (SOLID, "实心", style.solid && !style.translucent),
            (TINTED, "半透明", style.solid && style.translucent),
        ],
        1 => vec![
            mode(Tool::Arrow, "→"),
            mode(Tool::DoubleArrow, "↔"),
            mode(Tool::Line, "—"),
        ],
        2 => vec![mode(Tool::Pen, "画笔"), mode(Tool::Highlight, "荧光笔")],
        3 => vec![
            mode(Tool::Mosaic, "矩形"),
            mode(Tool::Brush, "涂抹"),
            mode(Tool::Blur, "模糊"),
        ],
        11 => vec![mode(Tool::Text, "文字"), mode(Tool::Bubble, "气泡")],
        _ => vec![],
    };
    if relevant(tool, style, DASHED) {
        options.extend([
            (CONTINUOUS, "实线", !style.dashed),
            (DASHED, "虚线", style.dashed),
        ]);
    }
    if relevant(tool, style, 60) {
        options.extend([
            (60, "1", style.width == 1),
            (61, "3", style.width == 3),
            (62, "5", style.width == 5),
        ]);
    }
    if matches!(tool, Tool::Text | Tool::Bubble | Tool::Number) {
        options.extend([
            (70, "16", style.size == 16),
            (71, "24", style.size == 24),
            (72, "32", style.size == 32),
        ]);
    }
    if tool != Tool::Select {
        options.push((125, "属性…", false));
    }
    options
}

fn option_layout(
    bar: Dock,
    tool: Tool,
    options: &[(i32, &'static str, bool)],
) -> Option<crate::toolbar::Options> {
    let slot = bar
        .actions
        .iter()
        .position(|&id| id as i32 == family(tool))?;
    let primary = RECT {
        left: bar.x,
        top: bar.y,
        right: bar.x + bar.cell * bar.actions.len() as i32,
        bottom: bar.y + bar.height,
    };
    let widths: Vec<_> = options
        .iter()
        .map(|(_, label, _)| crate::toolbar::option_width(label, bar.height))
        .collect();
    let group = |id| match id {
        TOOL_START..=49 => 0,
        OUTLINE..=DASHED => 1,
        60..=74 => 2,
        _ => 3,
    };
    let groups: Vec<_> = options
        .windows(2)
        .enumerate()
        .filter_map(|(i, pair)| (group(pair[0].0) != group(pair[1].0)).then_some(i + 1))
        .collect();
    crate::toolbar::Options::fit(
        bar.work,
        primary,
        bar.x + slot as i32 * bar.cell + bar.cell / 2,
        bar.height,
        false,
        &widths,
        &groups,
    )
}

#[test]
fn pin_options_follow_the_active_tool() {
    let bar = Dock {
        x: 150,
        y: 200,
        cell: 30,
        height: 30,
        actions: &crate::toolbar::PIN_EDIT_ORDER,
        work: RECT {
            left: 0,
            top: 0,
            right: 690,
            bottom: 260,
        },
    };
    let mut draft = Draft {
        tool: Tool::Arrow,
        style: Style::default(),
        pixels: vec![],
        marks: vec![],
        redo: vec![],
        stroke: None,
        typing: false,
    };
    let options = strip(&draft);
    let arrows = option_layout(bar, draft.tool, &options).unwrap();
    assert_eq!((arrows.bounds.left + arrows.bounds.right) / 2, 195);
    let double = arrows.cells[1];
    assert_eq!(arrows.hit(double.left + 1, double.top + 1), Some(1));
    assert_eq!(options[1].0, tool_command(Tool::DoubleArrow));
    draft.tool = Tool::Mosaic;
    let mosaic = option_layout(bar, draft.tool, &strip(&draft)).unwrap();
    assert_eq!((mosaic.bounds.left + mosaic.bounds.right) / 2, 255);
    assert!(mosaic.bounds.right - mosaic.bounds.left < arrows.bounds.right - arrows.bounds.left);
    assert!(mosaic.bounds.bottom < bar.y);
}

pub(super) unsafe fn paint_dock(h: HWND, p: &Pin, dc: HDC, bar: Dock) {
    let mut mouse: POINT = zeroed();
    let hot = if GetCursorPos(&mut mouse) != 0 && ScreenToClient(h, &mut mouse) != 0 {
        bar.hit(mouse.x, mouse.y)
            .and_then(|(action, _)| {
                if let Quick::Dock(id) = action {
                    Some(id as i32)
                } else {
                    None
                }
            })
            .unwrap_or(-1)
    } else {
        -1
    };
    let state = p.draft.borrow();
    let draft = state.as_ref();
    crate::toolbar::draw(
        dc,
        bar.x,
        bar.y,
        bar.cell,
        bar.height,
        0,
        bar.actions,
        draft.map_or(-1, |d| family(d.tool)),
        hot,
        draft.map_or((false, false), |d| {
            (!d.marks.is_empty(), !d.redo.is_empty())
        }),
    );
    let Some(draft) = draft else { return };
    let options = strip(draft);
    let Some(layout) = option_layout(bar, draft.tool, &options) else {
        return;
    };
    let saved = SaveDC(dc);
    if saved == 0 {
        return;
    }
    SelectObject(dc, GetStockObject(DC_BRUSH));
    SelectObject(dc, GetStockObject(NULL_PEN));
    SetBkMode(dc, TRANSPARENT as i32);
    let font = crate::toolbar::option_font(dc, bar.height);
    layout.paint_backgrounds(dc);
    for ((_, label, checked), &area) in options.iter().zip(&layout.cells) {
        let mut area = area;
        if *checked {
            SetDCBrushColor(dc, crate::toolbar::SELECTED);
            RoundRect(
                dc,
                area.left + 1,
                area.top + 2,
                area.right - 1,
                area.bottom - 2,
                8,
                8,
            );
        }
        SetTextColor(
            dc,
            if *checked {
                crate::toolbar::ACCENT
            } else {
                crate::toolbar::INK
            },
        );
        let label: Vec<_> = label.encode_utf16().collect();
        DrawTextW(
            dc,
            label.as_ptr(),
            label.len() as i32,
            &mut area,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
        );
    }
    crate::toolbar::restore_option_font(dc, font);
    RestoreDC(dc, saved);
}

unsafe fn dock_command(h: HWND, p: &Pin, bar: Dock, x: i32, y: i32) -> bool {
    if let Some((Quick::Dock(id), _)) = bar.hit(x, y) {
        match id {
            4 => command(h, p, 3),
            18 => command(h, p, 126),
            12 => command(h, p, 2),
            13 => command(h, p, 1),
            14 => command(h, p, 4),
            _ => choose_family(h, p, id),
        }
        return true;
    }
    let id = (|| {
        let state = p.draft.borrow();
        let draft = state.as_ref()?;
        let options = strip(draft);
        let index = option_layout(bar, draft.tool, &options)?.hit(x, y)?;
        Some(options[index].0)
    })();
    if let Some(id) = id {
        let id = if id == 125 { menu(h, p) } else { id };
        if id != 0 && IsWindow(h) != 0 {
            command(h, p, id);
        }
        return true;
    }
    false
}

fn coordinate(value: i32, display: i32, original: u32) -> i32 {
    if display <= 1 {
        return 0;
    }
    let denom = (display - 1) as i64;
    ((value.clamp(0, display - 1) as i64 * (original - 1) as i64 + denom / 2) / denom) as i32
}

#[test]
fn contextual_settings() {
    let select = |tool, style| {
        [50, 60, 70, 80, 90, 100, 110, OUTLINE, DASHED]
            .into_iter()
            .filter(|id| relevant(tool, style, *id))
            .collect::<Vec<_>>()
    };
    let mut style = Style::default();
    assert_eq!(select(Tool::Text, style), [50, 70, 80]);
    assert_eq!(select(Tool::Arrow, style), [50, 60, DASHED]);
    assert_eq!(select(Tool::Highlight, style), [50, 60, 110]);
    assert_eq!(select(Tool::Mosaic, style), [90]);
    assert_eq!(select(Tool::Brush, style), [90, 100]);
    assert_eq!(select(Tool::Rect, style), [50, 60, OUTLINE, DASHED]);
    style.solid = true;
    assert_eq!(select(Tool::Oval, style), [50, OUTLINE]);
    style.translucent = true;
    assert_eq!(select(Tool::Rounded, style), [50, 110, OUTLINE]);
    assert_eq!(tool_command(Tool::Polygon), 0);
}

#[test]
fn annotation_fill_modes_and_numbering() {
    unsafe {
        assert!(show(96, 72, vec![255; 96 * 72 * 4], -28000, -28000));
        let pin = PINS.with_borrow(|pins| {
            let (&h, p) = pins.iter().next().unwrap();
            (h, p.clone())
        });
        let (h, p) = pin;
        let drag = || {
            SendMessageW(h, WM_LBUTTONDOWN, 0, 10 | (10 << 16));
            SendMessageW(h, WM_MOUSEMOVE, 0, 70 | (58 << 16));
            SendMessageW(h, WM_LBUTTONUP, 0, 70 | (58 << 16));
        };
        let center = || {
            let draft = p.draft.borrow();
            let preview = draft.as_ref().unwrap().preview(96, 72);
            preview[(34 * 96 + 40) * 4]
        };
        begin(h, &p);
        command(h, &p, tool_command(Tool::Rect));
        command(h, &p, OUTLINE);
        drag();
        assert_eq!(center(), 255);
        command(h, &p, SOLID);
        drag();
        let solid = center();
        assert!(solid < 255);
        command(h, &p, 3);
        command(h, &p, TINTED);
        drag();
        let tinted = center();
        assert!(solid < tinted && tinted < 255);
        command(h, &p, 3);
        assert_eq!(center(), 255);
        command(h, &p, 4);
        assert_eq!(center(), tinted);

        command(h, &p, tool_command(Tool::Number));
        for x in [32, 64] {
            SendMessageW(h, WM_LBUTTONDOWN, 0, x | (34 << 16));
            SendMessageW(h, WM_LBUTTONUP, 0, x | (34 << 16));
        }
        let labels = || {
            p.draft
                .borrow()
                .as_ref()
                .unwrap()
                .marks
                .iter()
                .filter(|mark| mark.tool == Tool::Number)
                .map(|mark| mark.text.clone())
                .collect::<Vec<_>>()
        };
        assert_eq!(labels(), ["1", "2"]);
        command(h, &p, 3);
        assert_eq!(labels(), ["1"]);
        command(h, &p, 4);
        assert_eq!(labels(), ["1", "2"]);
        DestroyWindow(h);
    }
}

#[test]
fn point_mapping() {
    for size in [2, 13, 64, 128, 717] {
        assert_eq!(coordinate(-1, size, 64), 0);
        assert_eq!(coordinate(size - 1, size, 64), 63);
        assert_eq!(coordinate(size + 30, size, 64), 63);
    }
    assert_eq!(coordinate(0, 1, 64), 0);
    assert_eq!(coordinate(12, 25, 49), 24);
}

unsafe fn menu(h: HWND, p: &Pin) -> i32 {
    let root = CreatePopupMenu();
    if root.is_null() {
        return 0;
    }
    let add = |menu: HMENU, id: i32, label: &str, checked: bool| {
        let text: Vec<u16> = label.encode_utf16().chain([0]).collect();
        AppendMenuW(
            menu,
            if checked { MF_CHECKED } else { MF_STRING },
            id as usize,
            text.as_ptr(),
        );
    };
    let (tool, style, undo, redo) = {
        let d = p.draft.borrow();
        let d = d.as_ref().unwrap();
        (d.tool, d.style, !d.marks.is_empty(), !d.redo.is_empty())
    };
    AppendMenuW(root, MF_STRING, 1, w!("应用到贴图\tEnter"));
    AppendMenuW(root, MF_STRING, 2, w!("放弃本轮批注\tEsc"));
    AppendMenuW(
        root,
        if undo { MF_STRING } else { MF_GRAYED },
        3,
        w!("撤销\tCtrl+Z"),
    );
    AppendMenuW(
        root,
        if redo { MF_STRING } else { MF_GRAYED },
        4,
        w!("重做\tCtrl+Y"),
    );
    AppendMenuW(root, MF_SEPARATOR, 0, null());
    let list = CreatePopupMenu();
    if !list.is_null() {
        for (index, (t, label)) in TOOLS.iter().enumerate() {
            add(list, TOOL_START + index as i32, label, *t == tool);
        }
        let label = TOOLS
            .iter()
            .find(|(t, _)| *t == tool)
            .map_or("批注", |(_, s)| s.split('\t').next().unwrap());
        let title: Vec<u16> = format!("工具 · {label}")
            .encode_utf16()
            .chain([0])
            .collect();
        if AppendMenuW(root, MF_POPUP, list as usize, title.as_ptr()) == 0 {
            DestroyMenu(list);
        }
    }
    if relevant(tool, style, OUTLINE) {
        add(root, OUTLINE, "空心", !style.solid);
        add(root, SOLID, "实心", style.solid && !style.translucent);
        add(root, TINTED, "半透明", style.solid && style.translucent);
    }
    if relevant(tool, style, DASHED) {
        add(root, CONTINUOUS, "实线", !style.dashed);
        add(root, DASHED, "虚线", style.dashed);
    }
    for (base, title, labels, index) in [
        (
            50,
            w!("颜色"),
            &["红", "蓝", "绿", "黄", "黑", "白"][..],
            COLORS.iter().position(|c| *c == style.rgb),
        ),
        (
            60,
            w!("线宽"),
            &["1", "3", "5", "8", "12"][..],
            WIDTHS.iter().position(|n| *n == style.width),
        ),
        (
            70,
            w!("字号"),
            &["16", "24", "32", "48", "64"][..],
            SIZES.iter().position(|n| *n == style.size),
        ),
        (
            80,
            w!("字体"),
            &["微软雅黑", "宋体", "楷体", "Arial"][..],
            Some(style.font as usize),
        ),
        (
            90,
            w!("块大小"),
            &["6", "10", "14", "22", "32"][..],
            BLOCKS.iter().position(|v| *v == style.block),
        ),
        (
            100,
            w!("笔径"),
            &["16", "24", "38", "60", "96"][..],
            BRUSHES.iter().position(|v| *v == style.brush),
        ),
        (
            110,
            w!("不透明度"),
            &["20%", "40%", "60%", "80%"][..],
            OPACITIES.iter().position(|v| *v == style.opacity),
        ),
    ] {
        if !relevant(tool, style, base) {
            continue;
        }
        let sub = CreatePopupMenu();
        if sub.is_null() {
            continue;
        }
        for (i, name) in labels.iter().enumerate() {
            add(sub, base + i as i32, name, index == Some(i))
        }
        if AppendMenuW(root, MF_POPUP, sub as usize, title) == 0 {
            DestroyMenu(sub);
        }
    }
    let mut pt = zeroed();
    GetCursorPos(&mut pt);
    let choice = TrackPopupMenu(
        root,
        TPM_RETURNCMD | TPM_RIGHTBUTTON,
        pt.x,
        pt.y,
        0,
        h,
        null(),
    );
    DestroyMenu(root);
    choice
}

pub(super) unsafe fn command(h: HWND, p: &Pin, id: i32) {
    let Content::Image {
        width,
        height,
        bgra,
    } = p.image.as_ref()
    else {
        return;
    };
    let mut state = p.draft.borrow_mut();
    let Some(d) = state.as_mut() else { return };
    match id {
        1 | 2 => {
            let draft = state.take().unwrap();
            if id == 1 && !draft.marks.is_empty() {
                PINS.with_borrow_mut(|pins| {
                    if let Some(pin) = pins.get_mut(&h).filter(|v| std::ptr::eq(v.as_ref(), p)) {
                        *pin = Rc::new(Pin {
                            hover: Cell::new(None),
                            pressed: Cell::new(None),
                            selection: Cell::new(None),
                            changes: Default::default(),
                            image: Arc::new(Content::Image {
                                width: *width,
                                height: *height,
                                bgra: draft.pixels,
                            }),
                            zoom: p.zoom.clone(),
                            alpha: p.alpha.clone(),
                            locked: p.locked.clone(),
                            drag: Cell::new(None),
                            draft: RefCell::new(None),
                        });
                    }
                });
            }
        }
        3 => {
            if let Some(mark) = d.marks.pop() {
                d.redo.push(mark);
                d.pixels.copy_from_slice(bgra);
                for mark in &d.marks {
                    apply(&mut d.pixels, *width, *height, mark)
                }
            }
        }
        4 => {
            if let Some(mark) = d.redo.pop() {
                apply(&mut d.pixels, *width, *height, &mark);
                d.marks.push(mark)
            }
        }
        id if (TOOL_START..TOOL_START + TOOLS.len() as i32).contains(&id) => {
            d.tool = TOOLS[(id - TOOL_START) as usize].0;
            if !(shape(d.tool) || relevant(d.tool, d.style, DASHED)) {
                d.style.dashed = false;
            }
        }
        50..=55 => d.style.rgb = COLORS[id as usize - 50],
        60..=64 => d.style.width = WIDTHS[id as usize - 60],
        70..=74 => d.style.size = SIZES[id as usize - 70],
        80..=83 => d.style.font = (id - 80) as u8,
        90..=94 => d.style.block = BLOCKS[id as usize - 90],
        100..=104 => d.style.brush = BRUSHES[id as usize - 100],
        110..=113 => d.style.opacity = OPACITIES[id as usize - 110],
        OUTLINE | SOLID | TINTED if shape(d.tool) => {
            d.style.solid = id != OUTLINE;
            d.style.translucent = id == TINTED;
        }
        CONTINUOUS | DASHED if relevant(d.tool, d.style, DASHED) => {
            d.style.dashed = id == DASHED;
        }
        126 => d.tool = Tool::Select,
        _ => {}
    }
    drop(state);
    if GetCapture() == h {
        ReleaseCapture();
    }
    InvalidateRect(h, null(), 0);
}

pub(super) unsafe fn handle(h: HWND, p: &Pin, msg: u32, w: usize, x: i32, y: i32) -> bool {
    let Content::Image { width, height, .. } = p.image.as_ref() else {
        return false;
    };
    // Keep source coordinates stable until the stroke or caption is finished.
    if msg == WM_MOUSEWHEEL && w & 8 == 0 {
        return p
            .draft
            .borrow()
            .as_ref()
            .is_some_and(|d| d.typing || d.stroke.is_some());
    }
    if p.draft.borrow().as_ref().is_some_and(|d| d.typing) {
        return matches!(
            msg,
            WM_LBUTTONDOWN | WM_RBUTTONUP | WM_KEYDOWN | WM_LBUTTONDBLCLK
        );
    }
    if matches!(msg, WM_LBUTTONDOWN | WM_LBUTTONDBLCLK) && IsWindowVisible(h) != 0 {
        if let Some(bar) = dock(h, p) {
            if dock_command(h, p, bar, x, y) {
                return true;
            }
        }
    }
    match msg {
        WM_SETCURSOR => {
            SetCursor(LoadCursorW(null_mut(), IDC_CROSS));
            true
        }
        WM_RBUTTONUP | WM_KEYDOWN => {
            let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
            let id = if msg == WM_RBUTTONUP {
                menu(h, p)
            } else {
                match w as u16 {
                    VK_RETURN => 1,
                    VK_ESCAPE => 2,
                    90 if ctrl => 3,
                    89 if ctrl => 4,
                    81 if !ctrl => tool_command(Tool::Rounded),
                    75 if !ctrl => tool_command(Tool::Bubble),
                    VK_SPACE if !ctrl => {
                        if let Some(m) = p
                            .draft
                            .borrow_mut()
                            .as_mut()
                            .and_then(|d| d.stroke.as_mut())
                        {
                            m.bend();
                        }
                        0
                    }
                    _ => 0,
                }
            };
            if id != 0 && IsWindow(h) != 0 {
                command(h, p, id)
            }
            true
        }
        WM_CAPTURECHANGED | WM_CANCELMODE => {
            if let Some(d) = p.draft.borrow_mut().as_mut() {
                d.stroke = None;
            }
            if msg == WM_CANCELMODE && GetCapture() == h {
                ReleaseCapture();
            }
            InvalidateRect(h, null(), 0);
            true
        }
        WM_LBUTTONDOWN | WM_LBUTTONDBLCLK | WM_MOUSEMOVE | WM_LBUTTONUP => {
            let mut r: RECT = zeroed();
            if GetClientRect(h, &mut r) == 0 {
                return true;
            }
            let pt = (
                coordinate(x, r.right, *width),
                coordinate(y, r.bottom, *height),
            );
            let mut state = p.draft.borrow_mut();
            let Some(d) = state.as_mut() else { return true };
            if matches!(msg, WM_LBUTTONDOWN | WM_LBUTTONDBLCLK) {
                if d.tool == Tool::Select {
                    return true;
                }
                let mut mark = Mark {
                    tool: d.tool,
                    style: d.style,
                    points: vec![pt],
                    text: String::new(),
                };
                if matches!(d.tool, Tool::Text | Tool::Bubble) {
                    d.typing = true;
                    drop(state);
                    mark.text = crate::capture::read_caption(h, (x, y), mark.style, r);
                    let valid = !mark.text.trim().is_empty()
                        && crate::capture::caption_fits(h, &mark, *width as i32, *height as i32);
                    if let Some(d) = p.draft.borrow_mut().as_mut() {
                        d.typing = false;
                        if valid {
                            d.stroke = Some(mark);
                            d.commit(*width, *height);
                        }
                    }
                    InvalidateRect(h, null(), 0);
                    return true;
                }
                if d.tool == Tool::Number {
                    mark.text =
                        (1 + d.marks.iter().filter(|m| m.tool == Tool::Number).count()).to_string();
                }
                d.stroke = Some(mark);
                drop(state);
                SetCapture(h);
            } else {
                if d.stroke.is_none() {
                    return true;
                }
                d.move_to(pt);
                if msg == WM_LBUTTONUP {
                    d.commit(*width, *height);
                }
                drop(state);
                if msg == WM_LBUTTONUP && GetCapture() == h {
                    ReleaseCapture();
                }
            }
            InvalidateRect(h, null(), 0);
            true
        }
        _ => false,
    }
}
