use super::*;

#[test]
fn sequence_and_modes() {
    use Control::*;
    unsafe {
        let mut s = synthetic_session();
        s.work = s.screen;
        let e = s.selection.as_mut().unwrap();
        e.bar = toolbar(e.area, s.work, 34);
        let bar = e.bar;
        let button = |id| bar.center(id);
        e.drawing = false;
        s.down(button(15));
        apply_option(&mut s, Letters, 0);
        apply_option(&mut s, Higher, 0);
        for x in [120, 190] {
            s.down((x, 130));
            s.up((x, 130));
        }
        let e = s.selection.as_mut().unwrap();
        assert_eq!(e.log[0].text, "B");
        assert_eq!(e.log[1].text, "C");
        assert_eq!(label_value(27, true), "AA");
        e.selected = Some(0);
        apply_option(&mut s, Lower, 0);
        let e = s.selection.as_mut().unwrap();
        assert_eq!(e.log[0].text, "A");
        assert_eq!(e.log[1].text, "C");
        e.selected = None;
        set_number(&mut s, 1, true);
        assert_eq!(number_label(s.selection.as_ref().unwrap()), "A");
        assert!(matches!(s.down(button(16)), Action::Motion(false)));
        assert!(matches!(s.down(button(17)), Action::Pick));
    }
}

#[test]
fn custom_start_and_relabelling_keep_independent_sequences() {
    use Control::*;
    assert_eq!(parse_number(" 0098 "), Some((98, false)));
    assert_eq!(parse_number("aa"), Some((27, true)));
    for invalid in ["", "0", "-2", "A1", "10000", "ZZZZZZ"] {
        assert_eq!(parse_number(invalid), None, "{invalid}");
    }
    unsafe {
        let mut s = synthetic_session();
        let e = s.selection.as_mut().unwrap();
        e.drawing = true;
        e.tool = Tool::Number;
        set_number(&mut s, 98, false);
        for x in [120, 180, 240] {
            s.down((x, 130));
            s.up((x, 130));
        }
        let labels = |s: &Session| {
            s.selection
                .as_ref()
                .unwrap()
                .log
                .iter()
                .map(|mark| mark.text.clone())
                .collect::<Vec<_>>()
        };
        assert_eq!(labels(&s), ["98", "99", "100"]);
        s.selection.as_mut().unwrap().selected = Some(1);
        set_number(&mut s, 27, true);
        assert_eq!(labels(&s), ["98", "AA", "100"]);
        s.undo();
        assert_eq!(labels(&s), ["98", "99", "100"]);
        s.redo();
        assert_eq!(labels(&s), ["98", "AA", "100"]);
        assert_eq!(number_label(s.selection.as_ref().unwrap()), "101");
        apply_option(&mut s, Letters, 0);
        assert_eq!(number_label(s.selection.as_ref().unwrap()), "A");
        set_number(&mut s, 52, true);
        s.down((300, 130));
        s.up((300, 130));
        assert_eq!(labels(&s), ["98", "AA", "100", "AZ"]);
        assert_eq!(number_label(s.selection.as_ref().unwrap()), "BA");
        apply_option(&mut s, Digits, 0);
        assert_eq!(number_label(s.selection.as_ref().unwrap()), "101");
    }
}

#[test]
fn restyle_overlapping_marks() {
    use Control::*;
    unsafe {
        let mut s = synthetic_session();
        s.work = s.screen;
        let e = s.selection.as_mut().unwrap();
        e.bar = toolbar(e.area, s.work, 34);
        e.drawing = true;
        e.tool = Tool::Arrow;
        s.down((130, 120));
        s.up((270, 120));
        s.selection.as_mut().unwrap().tool = Tool::Rect;
        s.down((90, 80));
        s.up((320, 190));
        let e = s.selection.as_mut().unwrap();
        let original = e.data.clone();
        e.tool = Tool::Select;
        s.down((170, 120));
        s.up((170, 120));
        let e = s.selection.as_ref().unwrap();
        assert_eq!(e.selected, Some(0));
        let row = controls(e);
        assert!(row.contains(&Dashed) && row.contains(&Width) && !row.contains(&Solid));
        let strip = s.options_row().unwrap();
        let (i, (_, a)) = row
            .iter()
            .copied()
            .zip(&strip.cells)
            .enumerate()
            .find(|(_, (c, _))| *c == Color(caption_bar::COLORS[1]))
            .unwrap();
        assert!(
            matches!(s.down(((a.left+a.right)/2,(a.top+a.bottom)/2)),Action::ToolOption(n) if n==i)
        );
        SESSION.replace(Some(s));
        control(null_mut(), i);
        let mut s = SESSION.take().unwrap();
        let e = s.selection.as_ref().unwrap();
        assert_eq!(e.log[0].style.rgb, caption_bar::COLORS[1]);
        assert_ne!(e.log[1].style.rgb, e.log[0].style.rgb);
        assert!(e.data != original);
        let n = e.past.len();
        apply_option(&mut s, Color(caption_bar::COLORS[1]), 0);
        assert_eq!(s.selection.as_ref().unwrap().past.len(), n);
        apply_option(&mut s, Width, 8);
        apply_option(&mut s, Dashed, 0);
        let e = s.selection.as_ref().unwrap();
        assert!(e.log[0].style.dashed && e.log[0].style.width == 8);
        let restyled = e.data.clone();
        if let Some(dir) = std::env::var_os("FLOWDECK_TOOLBAR_PREVIEW") {
            let dest = Surface::new(640, 360).unwrap();
            s.paint(dest.dc);
            GdiFlush();
            std::fs::write(
                std::path::PathBuf::from(dir).join("selected.png"),
                crate::export::png(640, 360, dest.pixels()).unwrap(),
            )
            .unwrap();
        }
        s.down((90, 140));
        s.up((90, 140));
        assert_eq!(s.selection.as_ref().unwrap().selected, Some(1));
        apply_option(&mut s, Solid, 0);
        let e = s.selection.as_ref().unwrap();
        assert!(e.log[1].style.solid && !controls(e).contains(&Width));
        assert_eq!(e.pick(e.area.local((170, 120))), Some((1, false)));
        let solid = e.data.clone();
        assert!(restyled != solid);
        s.undo();
        assert!(s.selection.as_ref().unwrap().data == restyled);
        s.redo();
        assert!(s.selection.as_ref().unwrap().data == solid);
        for _ in 0..4 {
            s.undo();
        }
        assert!(s.selection.as_ref().unwrap().data == original);
        let e = s.selection.as_mut().unwrap();
        e.tool = Tool::Brush;
        s.down((350, 145));
        s.up((450, 190));
        s.selection.as_mut().unwrap().tool = Tool::Select;
        s.down((400, 168));
        s.up((400, 168));
        assert_eq!(
            controls(s.selection.as_ref().unwrap()),
            vec![Block, Brush, Delete]
        );
        let previous = s.selection.as_ref().unwrap().data.clone();
        apply_option(&mut s, Brush, 60);
        apply_option(&mut s, Block, 22);
        assert!(s.selection.as_ref().unwrap().data != previous);
        s.undo();
        s.undo();
        assert!(s.selection.as_ref().unwrap().data == previous);
    }
}

#[test]
fn contextual_rows_and_history() {
    unsafe {
        let mut s = synthetic_session();
        s.work = s.screen;
        let e = s.selection.as_mut().unwrap();
        e.bar = toolbar(e.area, s.work, 34);
        let bar = e.bar;
        let button = |id| bar.center(id);
        e.drawing = false;
        assert!(s.options_row().is_none());
        s.down(button(0));
        let row = s.options_row().unwrap();
        let choices = controls(s.selection.as_ref().unwrap());
        let (index, (_, cell)) = choices
            .iter()
            .copied()
            .zip(&row.cells)
            .enumerate()
            .find(|(_, (c, _))| *c == Control::Solid)
            .unwrap();
        let pos = ((cell.left + cell.right) / 2, (cell.top + cell.bottom) / 2);
        assert!(matches!(s.down(pos), Action::ToolOption(i) if i==index));
        SESSION.replace(Some(s));
        control(null_mut(), index);
        let mut s = SESSION.take().unwrap();
        let e = s.selection.as_ref().unwrap();
        assert!(e.style.solid && !controls(e).iter().any(|c| matches!(c, Control::Width)));
        let before = e.data.clone();
        s.down((72, 50));
        s.up((158, 117));
        let filled = s.selection.as_ref().unwrap().data.clone();
        assert!(filled != before);
        s.down(button(4));
        assert!(s.selection.as_ref().unwrap().data == before);
        s.down(button(14));
        assert!(s.selection.as_ref().unwrap().data == filled);
        for (tool, name) in [
            (Tool::Rect, "shape"),
            (Tool::Text, "text"),
            (Tool::Brush, "mosaic"),
            (Tool::Highlight, "highlight"),
        ] {
            let e = s.selection.as_mut().unwrap();
            e.selected = None;
            e.tool = tool;
            s.pointer = (0, 0);
            assert_eq!(s.caption_row().is_some(), tool == Tool::Text);
            assert_eq!(s.options_row().is_some(), tool != Tool::Text);
            let dest = Surface::new(640, 360).unwrap();
            s.paint(dest.dc);
            GdiFlush();
            if let Some(dir) = std::env::var_os("FLOWDECK_TOOLBAR_PREVIEW") {
                let mut file = std::fs::File::create(
                    std::path::PathBuf::from(dir).join(format!("{name}.bmp")),
                )
                .unwrap();
                crate::pin::bmp(&mut file, 640, 360, dest.pixels()).unwrap();
            }
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Control {
    Mode(Tool),
    Outline,
    Tinted,
    Continuous,
    Digits,
    Letters,
    Lower,
    Higher,
    Counter,
    Solid,
    Width,
    Opacity,
    Block,
    Brush,
    Dashed,
    Delete,
    Clear,
    Color(u32),
}

fn target(e: &Selection) -> Tool {
    e.selected
        .and_then(|i| e.log.get(i))
        .map_or(e.tool, |m| m.tool)
}

pub(super) struct Numbering {
    pub(super) letters: bool,
    offsets: [i32; 2],
}

impl Default for Numbering {
    fn default() -> Self {
        Self {
            letters: false,
            offsets: [1; 2],
        }
    }
}

pub(super) fn parse_number(label: &str) -> Option<(u16, bool)> {
    let label = label.trim();
    if label.is_empty() {
        return None;
    }
    let (value, letters) = if label.bytes().all(|c| c.is_ascii_alphabetic()) {
        let value = label.bytes().try_fold(0u16, |n, c| {
            n.checked_mul(26)?
                .checked_add(u16::from(c.to_ascii_uppercase() - b'A' + 1))
        })?;
        (value, true)
    } else if label.bytes().all(|c| c.is_ascii_digit()) {
        (label.parse().ok()?, false)
    } else {
        return None;
    };
    (1..=9999).contains(&value).then_some((value, letters))
}

fn sequence_count(e: &Selection, letters: bool) -> i32 {
    e.log
        .iter()
        .filter(|m| m.tool == Tool::Number && m.style.number_letter_sequence == letters)
        .count()
        .min(9999) as i32
}

fn number_value(e: &Selection) -> (u16, bool) {
    if let Some(m) = e
        .selected
        .and_then(|i| e.log.get(i))
        .filter(|m| m.tool == Tool::Number)
    {
        if let Some(value) = parse_number(&m.text) {
            return value;
        }
    }
    let letters = e.numbering.letters;
    let ordinal = e.numbering.offsets[usize::from(letters)] + sequence_count(e, letters);
    (ordinal.clamp(1, 9999) as u16, letters)
}

fn set_number(s: &mut Session, value: u16, letters: bool) {
    let Some(e) = &mut s.selection else { return };
    if !e.ready_for_export() || e.original_layer.is_some() || target(e) != Tool::Number {
        return;
    }
    if let Some(i) = e.selected {
        let label = label_value(value, letters);
        if e.log[i].text != label {
            e.checkpoint();
            // Relabelling an existing dot does not move it between sequences.
            e.log[i].text = label;
            s.rebuild();
        }
    } else {
        e.numbering.letters = letters;
        e.numbering.offsets[usize::from(letters)] = i32::from(value) - sequence_count(e, letters);
    }
}

fn label_value(mut n: u16, letters: bool) -> String {
    if !letters {
        return n.to_string();
    }
    let mut s = String::new();
    while n > 0 {
        n -= 1;
        s.insert(0, (b'A' + (n % 26) as u8) as char);
        n /= 26;
    }
    s
}

pub(super) fn number_label(e: &Selection) -> String {
    let (ordinal, letters) = number_value(e);
    label_value(ordinal, letters)
}

fn controls(e: &Selection) -> Vec<Control> {
    use Control::*;
    let tool = target(e);
    let mut row = match tool {
        Tool::Rect | Tool::Oval | Tool::Rounded | Tool::Fill | Tool::Polygon | Tool::Tint => {
            let mut shape = vec![
                Mode(Tool::Rect),
                Mode(Tool::Rounded),
                Mode(Tool::Oval),
                Outline,
                Solid,
                Tinted,
            ];
            if tool == Tool::Tint || (e.style.solid && e.style.translucent && tool != Tool::Fill) {
                shape.push(Opacity);
            } else if tool != Tool::Fill && (tool == Tool::Polygon || !e.style.solid) {
                shape.extend([Width, Continuous, Dashed]);
            }
            shape
        }
        Tool::Line | Tool::Arrow | Tool::DoubleArrow | Tool::ReverseArrow => {
            vec![
                Mode(Tool::Arrow),
                Mode(Tool::DoubleArrow),
                Mode(Tool::Line),
                Width,
                Continuous,
                Dashed,
            ]
        }
        Tool::Pen => vec![
            Mode(Tool::Pen),
            Mode(Tool::Highlight),
            Mode(Tool::Eraser),
            Width,
        ],
        Tool::Highlight => vec![
            Mode(Tool::Pen),
            Mode(Tool::Highlight),
            Mode(Tool::Eraser),
            Width,
            Opacity,
        ],
        Tool::Number => vec![Digits, Letters, Lower, Counter, Higher],
        Tool::Eraser => return vec![Mode(Tool::Pen), Mode(Tool::Highlight), Mode(Tool::Eraser)],
        Tool::Brush => vec![
            Mode(Tool::Mosaic),
            Mode(Tool::Brush),
            Mode(Tool::Blur),
            Block,
            Brush,
        ],
        Tool::Blur | Tool::Mosaic => vec![
            Mode(Tool::Mosaic),
            Mode(Tool::Brush),
            Mode(Tool::Blur),
            Block,
        ],
        Tool::Select => return vec![Delete, Clear],
        Tool::Text | Tool::Bubble => return vec![],
    };
    if !matches!(tool, Tool::Brush | Tool::Blur | Tool::Mosaic) {
        row.extend(caption_bar::COLORS.map(Color));
    }
    if e.selected.is_some() {
        row.retain(|c| !matches!(c, Mode(_)));
        row.push(Delete);
    }
    row
}

impl Session {
    pub(super) fn options_row(&self) -> Option<toolbar::Options> {
        let e = self.selection.as_ref()?;
        if !e.drawing
            || matches!(e.tool, Tool::Text | Tool::Bubble)
            || !e.ready_for_export()
            || e.original_layer.is_some()
            || self.caption_row().is_some()
        {
            return None;
        }
        let controls = controls(e);
        let widths: Vec<_> = controls.iter().map(|c| c.width(e)).collect();
        let groups: Vec<_> = controls
            .windows(2)
            .enumerate()
            .filter_map(|(i, pair)| (pair[0].group() != pair[1].group()).then_some(i + 1))
            .collect();
        self.option_strip(e, tool_button(e.tool), &widths, &groups)
    }

    pub(super) fn options_hit(&self, p: Point) -> Option<usize> {
        self.options_row()?.hit(p.0, p.1)
    }
}

impl Control {
    fn width(self, e: &Selection) -> i32 {
        let unit = e.bar.row_height;
        let sample = match self {
            Self::Color(_) => return (unit * 17 / 24).max(1),
            Self::Counter => "9999…",
            Self::Width => "12 ▾",
            Self::Opacity => text("不透明度 80% ▾", "Opacity 80% ▾"),
            Self::Block => text("块大小 32 ▾", "Block 32 ▾"),
            Self::Brush => text("笔径 96 ▾", "Brush 96 ▾"),
            _ => return toolbar::option_width(&self.label(e), unit),
        };
        toolbar::option_width(sample, unit)
    }

    fn group(self) -> u8 {
        match self {
            Self::Mode(_) => 0,
            Self::Color(_) => 2,
            Self::Delete | Self::Clear => 3,
            _ => 1,
        }
    }

    fn active(self, e: &Selection) -> bool {
        use Control::*;
        let tool = target(e);
        let tint =
            tool == Tool::Tint || (tool != Tool::Fill && e.style.solid && e.style.translucent);
        let fill = tool == Tool::Fill || e.style.solid;
        match self {
            Mode(t) => t == tool || (t == Tool::Rect && matches!(tool, Tool::Fill | Tool::Tint)),
            Outline => !fill && !tint,
            Solid => fill && !tint,
            Tinted => tint,
            Continuous => !e.style.dashed,
            Dashed => e.style.dashed,
            Letters => number_value(e).1,
            Digits => !number_value(e).1,
            _ => false,
        }
    }
    fn enabled(self, e: &Selection) -> bool {
        match self {
            Self::Delete => e.selected.is_some(),
            Self::Clear => !e.log.is_empty(),
            _ => true,
        }
    }

    fn label(self, e: &Selection) -> String {
        use Control::*;
        let label = match self {
            Mode(t) => match t {
                Tool::Rect => "□",
                Tool::Rounded => "▢",
                Tool::Oval => "○",
                Tool::Arrow => "→",
                Tool::DoubleArrow => "↔",
                Tool::Line => "─",
                Tool::Pen => text("画笔", "Pen"),
                Tool::Highlight => text("荧光笔", "Highlight"),
                Tool::Eraser => text("橡皮", "Erase"),
                Tool::Brush => text("涂抹", "Brush"),
                Tool::Blur => text("局部模糊", "Blur"),
                Tool::Mosaic => text("矩形", "Box"),
                _ => "",
            },
            Outline => text("空心", "Hollow"),
            Solid => text("实心", "Solid"),
            Tinted => text("半透明", "Tint"),
            Dashed => "┄┄",
            Continuous => "━━",
            Digits => "123",
            Letters => "ABC",
            Lower => "−",
            Higher => "+",
            Counter => return format!("{}…", number_label(e)),
            Width => return format!("{} ▾", e.style.width),
            Opacity => return format!("{} {}% ▾", text("不透明度", "Opacity"), e.style.opacity),
            Block => return format!("{} {} ▾", text("块大小", "Block"), e.style.block),
            Brush => return format!("{} {} ▾", text("笔径", "Brush"), e.style.brush),
            Delete if e.selected.is_none() => text("点击标注以编辑", "Select a mark to edit"),
            Delete => text("删除选中", "Delete selected"),
            Clear => text("清空标注", "Clear annotations"),
            Color(_) => "",
        };
        label.into()
    }
}

pub(super) unsafe fn paint(dc: HDC, row: &toolbar::Options, e: &Selection, pointer: Point) {
    use crate::toolbar;
    let brush = GetStockObject(DC_BRUSH);
    let old = SelectObject(dc, brush);
    let pen = SelectObject(dc, GetStockObject(NULL_PEN));
    row.paint_backgrounds(dc);
    let hot = row.hit(pointer.0, pointer.1);
    for (index, (control, &a)) in controls(e).into_iter().zip(&row.cells).enumerate() {
        let mut r = a;
        let enabled = control.enabled(e);
        let selected = control.active(e);
        if selected || (enabled && hot == Some(index)) {
            SetDCBrushColor(
                dc,
                if selected {
                    toolbar::SELECTED
                } else {
                    toolbar::HOVER
                },
            );
            RoundRect(dc, r.left + 1, r.top + 3, r.right - 1, r.bottom - 3, 12, 12);
        }
        if let Control::Color(rgb) = control {
            let (x, y) = ((a.left + a.right) / 2, (a.top + a.bottom) / 2);
            let radius = (a.right - a.left).min(a.bottom - a.top) * 3 / 10;
            let ring = if rgb == e.style.rgb { 3 } else { 1 };
            for (d, color) in [
                (
                    radius + ring,
                    if rgb == e.style.rgb {
                        toolbar::ACCENT
                    } else {
                        toolbar::EDGE
                    },
                ),
                (radius + ring - 1, 0xffffff),
                (radius, rgb.swap_bytes() >> 8),
            ] {
                SetDCBrushColor(dc, color);
                Ellipse(dc, x - d, y - d, x + d + 1, y + d + 1);
            }
        } else {
            let mut label: Vec<u16> = control.label(e).encode_utf16().collect();
            SetTextColor(
                dc,
                if !enabled {
                    toolbar::MUTED
                } else if selected {
                    toolbar::ACCENT
                } else {
                    toolbar::INK
                },
            );
            DrawTextW(
                dc,
                label.as_mut_ptr(),
                label.len() as i32,
                &mut r,
                DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
            );
        }
    }
    SelectObject(dc, pen);
    SelectObject(dc, old);
}

pub(super) unsafe fn control(hwnd: HWND, i: usize) {
    use Control::*;
    let Some(control) = SESSION.with_borrow(|s| {
        let e = s.as_ref()?.selection.as_ref()?;
        controls(e).get(i).copied().filter(|c| c.enabled(e))
    }) else {
        return;
    };
    if let Mode(tool) = control {
        choose_tool(tool);
        return;
    }
    if matches!(control, Delete) {
        remove();
        return;
    }
    if control == Counter {
        let Some((anchor, work, label)) = SESSION.with_borrow(|s| {
            let session = s.as_ref()?;
            let e = session.selection.as_ref()?;
            let area = *session.options_row()?.cells.get(i)?;
            Some((
                (area.left, area.bottom + 3),
                session.work.rect(),
                number_label(e),
            ))
        }) else {
            return;
        };
        if let Some((value, letters)) = editor::read_number(hwnd, anchor, work, &label) {
            SESSION.with_borrow_mut(|s| {
                if let Some(s) = s {
                    set_number(s, value, letters);
                }
            });
        }
        return;
    }
    let values: &[u8] = match control {
        Width => &[1, 3, 5, 8, 12],
        Opacity => &[20, 40, 60, 80],
        Block => &[6, 10, 14, 22, 32],
        Brush => &[16, 24, 38, 60, 96],
        _ => &[],
    };
    let value = if values.is_empty() {
        0
    } else {
        let suffix = if matches!(control, Opacity) {
            "%"
        } else {
            " px"
        };
        let labels: Vec<_> = values.iter().map(|n| format!("{n}{suffix}")).collect();
        let refs: Vec<_> = labels.iter().map(String::as_str).collect();
        let Some(index) = popup(hwnd, &refs).checked_sub(1) else {
            return;
        };
        values[index]
    };
    SESSION.with_borrow_mut(|s| {
        let Some(s) = s else { return };
        apply_option(s, control, value);
    });
}

fn apply_option(s: &mut Session, control: Control, value: u8) {
    use Control::*;
    let Some(e) = s.selection.as_mut() else {
        return;
    };
    if !e.ready_for_export() || e.original_layer.is_some() || !controls(e).contains(&control) {
        return;
    }
    let mut tool = target(e);
    let mut style = e.style;
    match control {
        Clear => return s.erase(None),
        Outline | Solid | Tinted => {
            if matches!(tool, Tool::Fill | Tool::Tint) {
                tool = Tool::Rect;
            }
            style.solid = control != Outline;
            style.translucent = control == Tinted;
        }
        Continuous | Dashed => style.dashed = control == Dashed,
        Digits | Letters | Lower | Higher => {
            let (n, letters) = number_value(e);
            match control {
                Digits | Letters if e.selected.is_none() => {
                    e.numbering.letters = control == Letters
                }
                Digits | Letters => set_number(s, n, control == Letters),
                Lower => set_number(s, n.saturating_sub(1).max(1), letters),
                Higher => set_number(s, n.saturating_add(1).min(9999), letters),
                _ => {}
            }
            return;
        }
        Width => style.width = value,
        Opacity => style.opacity = value,
        Block => style.block = value,
        Brush => style.brush = value,
        Color(rgb) => style.rgb = rgb,
        _ => return,
    }
    if let Some(i) = e.selected {
        if (e.log[i].tool, e.log[i].style) == (tool, style) {
            return;
        }
        e.checkpoint();
        e.log[i].tool = tool;
        e.log[i].style = style;
        e.style = style;
        s.rebuild();
    } else {
        e.tool = tool;
        e.style = style;
    }
}
