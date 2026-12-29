use super::*;

pub(super) const COLORS: [u32; 6] = [0xed3541, 0x2879de, 0x14a78b, 0xffba36, 0x191919, 0xffffff];
const SIZES: [u8; 8] = [12, 16, 20, 24, 32, 48, 64, 96];
thread_local! {
    pub(super) static DRAFT: Cell<Option<Style>> = const { Cell::new(None) };
}

fn faces() -> [&'static str; 4] {
    [
        text("微软雅黑", "YaHei"),
        text("宋体", "SimSun"),
        text("楷体", "KaiTi"),
        "Arial",
    ]
}
fn slots(draft: bool) -> &'static [usize] {
    if draft {
        &[0, 1, 2, 3, 4, 5, 6, 7, 12, 9, 10]
    } else {
        &[11, 9, 0, 1, 2, 3, 4, 5, 6, 7, 12, 8, 10]
    }
}

fn slot_width(i: usize, unit: i32) -> i32 {
    match i {
        0 => toolbar::option_width(text("微软雅黑 ▾", "SimSun ▾"), unit),
        1 => toolbar::option_width("96 ▾", unit),
        2..=7 => unit * 17 / 24,
        8 => toolbar::option_width(text("删除", "Del"), unit),
        9 => toolbar::option_width(text("气泡", "Callout"), unit),
        10 => toolbar::option_width(text("返回", "Back"), unit),
        11 => toolbar::option_width(text("纯字", "Text"), unit),
        12 => toolbar::option_width(text("描边 ▾", "Edge ▾"), unit) + unit / 4,
        _ => unreachable!(),
    }
    .max(1)
}
impl Session {
    pub(super) fn caption_row(&self) -> Option<toolbar::Options> {
        self.caption_layout(DRAFT.get().is_some())
    }

    pub(super) fn caption_layout(&self, draft: bool) -> Option<toolbar::Options> {
        let e = self.selection.as_ref()?;
        let selected = e.selected.and_then(|i| e.log.get(i));
        if !e.drawing
            || !matches!(
                selected.map_or(e.tool, |m| m.tool),
                Tool::Text | Tool::Bubble
            )
            || !e.ready_for_export()
            || e.original_layer.is_some()
            || e.pending.is_some()
        {
            return None;
        }
        let widths: Vec<_> = slots(draft)
            .iter()
            .map(|&i| slot_width(i, e.bar.row_height))
            .collect();
        let groups = if draft { [2, 9] } else { [4, 11] };
        self.option_strip(e, tool_button(e.tool), &widths, &groups)
    }
    pub(super) fn option_strip(
        &self,
        e: &Selection,
        action: usize,
        widths: &[i32],
        groups: &[usize],
    ) -> Option<toolbar::Options> {
        let b = e.bar.bounds;
        let work = RECT {
            left: self.work.i.max(0),
            top: self.work.j.max(0),
            right: (self.work.i + self.work.w).min(self.screen.w),
            bottom: (self.work.j + self.work.h).min(self.screen.h),
        };
        toolbar::Options::fit(
            work,
            b.rect(),
            e.bar.center(action).0,
            e.bar.row_height,
            b.j >= e.area.j,
            widths,
            groups,
        )
    }
    pub(super) fn caption_hit(&self, p: Point) -> Option<usize> {
        let row = self.caption_row()?;
        caption_slot(&row, p)
    }
    pub(super) fn back_from_caption(&mut self) -> bool {
        if self.caption_row().is_none() {
            return false;
        }
        let e = self.selection.as_mut().unwrap();
        e.drawing = false;
        e.selected = None;
        true
    }
    fn restyle(&mut self, style: Style) {
        let Some(e) = self.selection.as_mut() else {
            return;
        };
        if let Some(i) = e.selected {
            let mut m = e.log[i].clone();
            if m.style == style {
                return;
            }
            m.style = style;
            if !editor::fits_area(&m, e.area) {
                return;
            }
            e.checkpoint();
            e.log[i] = m;
        }
        e.style = style;
        if e.selected.is_some() {
            self.rebuild();
        }
    }
}
pub(super) fn caption_slot(row: &toolbar::Options, p: Point) -> Option<usize> {
    row.hit(p.0, p.1).map(|i| slots(DRAFT.get().is_some())[i])
}
pub(super) fn back() -> Action {
    if SESSION.with_borrow_mut(|s| s.as_mut().is_some_and(Session::back_from_caption)) {
        Action::None
    } else {
        Action::Cancel
    }
}
pub(super) unsafe fn changed(hwnd: HWND, mut st: Style, i: usize) -> Style {
    match i {
        0 => {
            if let Some(n) = popup_choice(hwnd, &faces(), Some(st.font as usize)).checked_sub(1) {
                st.font = n as u8;
            }
        }
        1 => {
            let selected = SIZES.iter().position(|size| *size == st.size);
            if let Some(n) = popup_choice(
                hwnd,
                &["12", "16", "20", "24", "32", "48", "64", "96"],
                selected,
            )
            .checked_sub(1)
            {
                st.size = SIZES[n];
            }
        }
        2..=7 => st.rgb = COLORS[i - 2],
        12 => {
            let labels = if language::english() {
                ["None", "Red", "Blue", "Green", "Gold", "Black", "White"]
            } else {
                ["无描边", "红色", "蓝色", "绿色", "黄色", "黑色", "白色"]
            };
            let selected = match st.outline {
                None => Some(0),
                Some(color) => COLORS.iter().position(|c| *c == color).map(|i| i + 1),
            };
            match popup_choice(hwnd, &labels, selected) {
                1 => st.outline = None,
                i @ 2..=7 => st.outline = Some(COLORS[i - 2]),
                _ => {}
            }
        }
        _ => {}
    }
    st
}
pub(super) unsafe fn control(hwnd: HWND, i: usize) {
    if i == 8 {
        remove();
        return;
    }
    if i == 10 {
        back();
        return;
    }
    if i == 9 || i == 11 {
        let mode = if i == 9 { Tool::Bubble } else { Tool::Text };
        SESSION.with_borrow_mut(|s| {
            let Some(s) = s else { return };
            let Some(e) = s.selection.as_mut() else {
                return;
            };
            if let Some(index) = e.selected {
                let mut mark = e.log[index].clone();
                if mark.tool == mode {
                    return;
                }
                mark.tool = mode;
                if !editor::fits_area(&mark, e.area) {
                    return;
                }
                e.checkpoint();
                e.log[index] = mark;
                s.rebuild();
            } else {
                e.tool = mode;
            }
        });
        return;
    }
    let Some(st) = SESSION.with_borrow(|s| Some(s.as_ref()?.selection.as_ref()?.style)) else {
        return;
    };
    let new = changed(hwnd, st, i);
    SESSION.with_borrow_mut(|s| {
        if let Some(s) = s {
            s.restyle(new)
        }
    });
}
fn bgr(rgb: u32) -> u32 {
    rgb.swap_bytes() >> 8
}
pub(super) unsafe fn edit_color(dc: HDC) -> isize {
    let color = DRAFT.get().unwrap().rgb;
    let bg = if matches!(color, 0xffffff | 0xffba36) {
        0x38291e
    } else {
        0xffffff
    };
    SetTextColor(dc, bgr(color));
    SetBkColor(dc, bg);
    SetDCBrushColor(dc, bg);
    GetStockObject(DC_BRUSH) as isize
}
pub(super) unsafe fn paint(dc: HDC, row: &toolbar::Options, e: &Selection, p: Point) {
    use crate::toolbar;
    let draft = DRAFT.get();
    let st = draft.unwrap_or(e.style);
    let size = format!("{} ▾", st.size);
    let face = format!("{} ▾", faces()[st.font as usize]);
    let brush = GetStockObject(DC_BRUSH);
    let old = SelectObject(dc, brush);
    let pen = SelectObject(dc, GetStockObject(NULL_PEN));
    row.paint_backgrounds(dc);
    let actual = e
        .selected
        .and_then(|i| e.log.get(i))
        .map_or(e.tool, |m| m.tool);
    let hot_slot = row.hit(p.0, p.1);
    for (slot, (&i, &a)) in slots(draft.is_some()).iter().zip(&row.cells).enumerate() {
        let hot = hot_slot == Some(slot);
        let disabled = i == 8 && (draft.is_some() || e.selected.is_none());
        let mut r = a;
        let selected = i == 10
            || (draft.is_none()
                && ((i == 9 && actual == Tool::Bubble) || (i == 11 && actual == Tool::Text)))
            || (i == 12 && st.outline.is_some());
        if selected || (hot && !disabled) {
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
        let label = match i {
            0 => face.as_str(),
            1 => size.as_str(),
            8 if draft.is_some() => "",
            8 => text("删除", "Del"),
            9 if draft.is_some() => text("取消", "Cancel"),
            9 => text("气泡", "Callout"),
            11 if draft.is_some() => "",
            11 => text("纯字", "Text"),
            12 => {
                if let Some(rgb) = st.outline.filter(|_| a.right - a.left >= 28) {
                    let diameter = ((a.bottom - a.top) / 3).clamp(5, 12);
                    let right = r.right - 3;
                    let top = (a.top + a.bottom - diameter) / 2;
                    SetDCBrushColor(dc, toolbar::EDGE);
                    Ellipse(
                        dc,
                        right - diameter - 1,
                        top - 1,
                        right + 1,
                        top + diameter + 1,
                    );
                    SetDCBrushColor(dc, bgr(rgb));
                    Ellipse(dc, right - diameter, top, right, top + diameter);
                    r.right = right - diameter - 2;
                    text("描边", "Edge")
                } else {
                    text("描边 ▾", "Edge ▾")
                }
            }
            10 if draft.is_some() => text("完成", "Done"),
            10 => text("返回", "Back"),
            _ => {
                let rgb = COLORS[i - 2];
                let x = (a.left + a.right) / 2;
                let y = (a.top + a.bottom) / 2;
                let radius = (a.right - a.left).min(a.bottom - a.top) * 3 / 10;
                let ring = if rgb == st.rgb { 3 } else { 1 };
                for (d, c) in [
                    (
                        radius + ring,
                        if rgb == st.rgb {
                            toolbar::ACCENT
                        } else {
                            toolbar::EDGE
                        },
                    ),
                    (radius + ring - 1, 0xffffff),
                    (radius, bgr(rgb)),
                ] {
                    SetDCBrushColor(dc, c);
                    Ellipse(dc, x - d, y - d, x + d + 1, y + d + 1);
                }
                continue;
            }
        };
        let mut chars: Vec<_> = label.encode_utf16().collect();
        SetTextColor(
            dc,
            if disabled {
                toolbar::MUTED
            } else if selected {
                toolbar::ACCENT
            } else {
                toolbar::INK
            },
        );
        DrawTextW(
            dc,
            chars.as_mut_ptr(),
            chars.len() as i32,
            &mut r,
            DT_SINGLELINE | DT_CENTER | DT_VCENTER | DT_END_ELLIPSIS,
        );
    }
    SelectObject(dc, pen);
    SelectObject(dc, old);
}

#[test]
fn text_strip_stays_on_screen_and_shows_outline_color() {
    let mut s = unsafe { synthetic_session() };
    s.screen.i = -1920;
    s.screen.j = -96;
    s.work = Area {
        i: 60,
        j: 20,
        w: 500,
        h: 310,
    };
    s.unit = 52;
    let e = s.selection.as_mut().unwrap();
    e.bar = toolbar(e.area, s.work, s.unit);
    e.drawing = true;
    e.tool = Tool::Text;
    e.style.rgb = COLORS[1];
    e.style.outline = Some(COLORS[0]);
    let row = s.caption_row().unwrap();
    assert!(row.bounds.left >= s.work.i && row.bounds.right <= s.work.i + s.work.w);
    assert!(row.bounds.top >= s.work.j && row.bounds.bottom <= s.work.j + s.work.h);
    for (&i, a) in slots(false).iter().zip(&row.cells) {
        assert_eq!(
            s.caption_hit(((a.left + a.right) / 2, (a.top + a.bottom) / 2)),
            Some(i)
        );
    }
    unsafe {
        let dest = Surface::new(s.screen.w, s.screen.h).unwrap();
        paint(dest.dc, &row, s.selection.as_ref().unwrap(), (-1, -1));
        GdiFlush();
        let a = row.cells[slots(false).iter().position(|i| *i == 12).unwrap()];
        let diameter = ((a.bottom - a.top) / 3).clamp(5, 12);
        assert_eq!(
            GetPixel(dest.dc, a.right - 3 - diameter / 2, (a.top + a.bottom) / 2),
            bgr(COLORS[0])
        );
    }
}

#[test]
fn caption_workflow() {
    let mut s = unsafe { synthetic_session() };
    let e = s.selection.as_mut().unwrap();
    e.drawing = true;
    e.tool = Tool::Rect;
    s.down((72, 50));
    unsafe {
        s.up((158, 117));
    }
    let _ = with_test_caption(s);
}

#[cfg(test)]
pub(super) fn with_test_caption(mut s: Session) -> Session {
    thread_local! {
        static SEEDED: Cell<bool> = const { Cell::new(false) };
    }
    unsafe extern "system" fn type_text(h: HWND, msg: u32, w: usize, l: isize) -> isize {
        if msg != WM_APP {
            return DefWindowProcW(h, msg, w, l);
        }
        let child = FindWindowExW(h, null_mut(), w!("EDIT"), null_mut());
        if !child.is_null() {
            if w == 1 {
                let mut current = [0u16; 32];
                let n = GetWindowTextW(child, current.as_mut_ptr(), 32);
                SEEDED.set(&current[..n as usize] == "重点内容".encode_utf16().collect::<Vec<_>>());
                SetWindowTextW(child, w!("修改后的文字"));
            } else {
                SetWindowTextW(child, w!("重点内容"));
            }
        }
        0
    }
    unsafe {
        let hwnd = CreateWindowExW(
            0,
            w!("STATIC"),
            w!(""),
            WS_POPUP,
            0,
            0,
            640,
            360,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null_mut()),
            null_mut(),
        );
        assert!(!hwnd.is_null());
        let old = SetWindowLongPtrW(hwnd, GWLP_WNDPROC, type_text as *const () as isize);
        assert_ne!(old, 0);
        s.work = s.screen;
        s.unit = 36;
        let e = s.selection.as_mut().unwrap();
        e.bar = toolbar(e.area, s.work, s.unit);
        e.drawing = true;
        let index = e.log.len();
        let original = s.selection.as_ref().unwrap().data.clone();
        let e = s.selection.as_mut().unwrap();
        e.tool = Tool::Text;
        let row = s.caption_layout(true).unwrap();
        let draft_slots = slots(true);
        assert!(row.bounds.top >= 0 && row.bounds.bottom <= s.screen.h);
        let click = |i| {
            let a = row.cells[draft_slots.iter().position(|&slot| slot == i).unwrap()];
            let p = ((a.left + a.right) / 2, (a.top + a.bottom) / 2);
            assert_ne!(
                PostMessageW(hwnd, WM_LBUTTONDOWN, 0, ((p.1 << 16) | p.0) as isize),
                0
            );
        };
        SESSION.replace(Some(s));
        for done in [false, true] {
            assert_ne!(PostMessageW(hwnd, WM_APP, 0, 0), 0);
            click(3);
            click(if done { 10 } else { 9 });
            caption(hwnd, (200, 90), None);
            assert!(DRAFT.get().is_none());
            SESSION.with_borrow(|s| {
                let s = s.as_ref().unwrap();
                let e = s.selection.as_ref().unwrap();
                assert_eq!(e.log.len(), index + usize::from(done));
                if done {
                    assert_eq!(e.log[index].text, "重点内容");
                    assert_eq!(e.log[index].style.rgb, COLORS[1]);
                    assert_eq!(e.selected, Some(index));
                    assert!(e.data != original);
                    let dest = Surface::new(640, 360).unwrap();
                    s.paint(dest.dc);
                    GdiFlush();
                    if let Some(file) = std::env::var_os("FD_CAPTION_PREVIEW") {
                        let mut pixels = dest.pixels().to_vec();
                        for px in pixels.chunks_exact_mut(4) {
                            px[3] = 255;
                        }
                        std::fs::write(file, crate::export::png(640, 360, &pixels).unwrap())
                            .unwrap();
                    }
                } else {
                    assert!(e.data == original);
                }
            });
        }
        for done in [false, true] {
            SEEDED.set(false);
            assert_ne!(PostMessageW(hwnd, WM_APP, 1, 0), 0);
            click(if done { 10 } else { 9 });
            proc(hwnd, WM_LBUTTONDBLCLK, 0, (102 << 16) | 220);
            assert!(SEEDED.get());
            SESSION.with_borrow(|s| {
                let e = s.as_ref().unwrap().selection.as_ref().unwrap();
                assert_eq!(e.log.len(), index + 1);
                assert_eq!(
                    e.log[index].text,
                    if done {
                        "修改后的文字"
                    } else {
                        "重点内容"
                    }
                );
                assert_eq!(e.log[index].style.rgb, COLORS[1]);
            });
        }
        let undo = || {
            SESSION.with_borrow_mut(|s| {
                let s = s.as_mut().unwrap();
                let bar = s.selection.as_ref().unwrap().bar;
                s.down(bar.center(4));
            })
        };
        undo();
        SESSION.with_borrow(|s| {
            let e = s.as_ref().unwrap().selection.as_ref().unwrap();
            assert_eq!(e.log[index].text, "重点内容");
        });
        SESSION.with_borrow_mut(|s| {
            let s = s.as_mut().unwrap();
            s.selection.as_mut().unwrap().selected = None;
            assert!(matches!(s.down((220, 102)), Action::Drag));
            s.up((220, 102));
            assert_eq!(s.selection.as_ref().unwrap().selected, Some(index));
        });
        control(hwnd, 4);
        SESSION.with_borrow(|s| {
            assert_eq!(
                s.as_ref().unwrap().selection.as_ref().unwrap().log[index]
                    .style
                    .rgb,
                COLORS[2]
            )
        });
        control(hwnd, 8);
        SESSION.with_borrow(|s| {
            assert!(s.as_ref().unwrap().selection.as_ref().unwrap().data == original)
        });
        undo();
        control(hwnd, 10);
        let s = SESSION.take().unwrap();
        assert!(s.caption_row().is_none());
        let e = s.selection.as_ref().unwrap();
        assert_eq!(e.log.len(), index + 1);
        assert!(e.data != original);
        SetWindowLongPtrW(hwnd, GWLP_WNDPROC, old);
        DestroyWindow(hwnd);
        s
    }
}
