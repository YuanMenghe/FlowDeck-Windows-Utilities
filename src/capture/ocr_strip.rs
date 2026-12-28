use super::*;

impl Session {
    pub(super) fn ocr_row(&self) -> Option<Area> {
        let e = self.selection.as_ref()?;
        if e.ocr_open && e.ready_for_export() {
            self.option_strip(e)
        } else {
            None
        }
    }
}

pub(super) fn cell(row: Area, index: usize) -> Area {
    let edges = [0, 4, 8, 11];
    let left = row.w * edges[index] / 11;
    let right = row.w * edges[index + 1] / 11;
    Area {
        i: row.i + left,
        w: right - left,
        ..row
    }
}

pub(super) fn index(row: Area, p: Point) -> Option<usize> {
    (0..3).find(|&i| cell(row, i).contains(p))
}

pub(super) fn hit(row: Area, p: Point) -> Option<Action> {
    match index(row, p)? {
        0 => Some(Action::OcrCopy),
        1 => Some(Action::OcrBrush),
        _ => Some(Action::Ocr),
    }
}

pub(super) unsafe fn paint(dc: HDC, row: Area, pointer: Point) {
    use crate::toolbar;
    let old_brush = SelectObject(dc, GetStockObject(DC_BRUSH));
    let old_pen = SelectObject(dc, GetStockObject(NULL_PEN));
    SetDCBrushColor(dc, 0xffffff);
    RoundRect(dc, row.i, row.j, row.i + row.w, row.j + row.h, 16, 16);
    let labels = [
        language::wide!("复制全部文字", "Copy all text"),
        language::wide!("涂抹识别", "Brush OCR"),
        language::wide!("更多…", "More…"),
    ];
    for (index, label) in labels.into_iter().enumerate() {
        let area = cell(row, index);
        let mut rect = area.rect();
        let hot = area.contains(pointer);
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
        DrawTextW(
            dc,
            label,
            -1,
            &mut rect,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS,
        );
    }
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
}
