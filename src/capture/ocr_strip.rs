use super::*;

impl Session {
    pub(super) fn ocr_row(&self) -> Option<toolbar::Options> {
        let e = self.selection.as_ref()?;
        if e.ocr_open && e.ready_for_export() {
            self.option_strip(
                e,
                7,
                &labels().map(|label| toolbar::option_width(label, e.bar.row_height)),
                &[2],
            )
        } else {
            None
        }
    }
}

fn labels() -> [&'static str; 3] {
    [
        text("复制全部文字", "Copy all text"),
        text("涂抹识别", "Brush OCR"),
        text("更多…", "More…"),
    ]
}

pub(super) fn hit(row: &toolbar::Options, p: Point) -> Option<Action> {
    match row.hit(p.0, p.1)? {
        0 => Some(Action::OcrCopy),
        1 => Some(Action::OcrBrush),
        _ => Some(Action::Ocr),
    }
}

pub(super) unsafe fn paint(dc: HDC, row: &toolbar::Options, pointer: Point) {
    use crate::toolbar;
    let old_brush = SelectObject(dc, GetStockObject(DC_BRUSH));
    let old_pen = SelectObject(dc, GetStockObject(NULL_PEN));
    row.paint_backgrounds(dc);
    let current = row.hit(pointer.0, pointer.1);
    for (index, (label, &mut_rect)) in labels().into_iter().zip(&row.cells).enumerate() {
        let mut rect = mut_rect;
        let hot = current == Some(index);
        SetTextColor(dc, if hot { toolbar::ACCENT } else { toolbar::INK });
        if hot {
            SetDCBrushColor(dc, toolbar::HOVER);
            RoundRect(
                dc,
                rect.left + 1,
                rect.top + 3,
                rect.right - 1,
                rect.bottom - 3,
                12,
                12,
            );
        }
        let label: Vec<_> = label.encode_utf16().collect();
        DrawTextW(
            dc,
            label.as_ptr(),
            label.len() as i32,
            &mut rect,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
        );
    }
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
}
