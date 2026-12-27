//! Stateless GDI rendering. Coordinates and hit testing use the same logical units.
use windows_sys::Win32::{
    Foundation::{POINT, RECT},
    Graphics::Gdi::*,
};

pub const W: i32 = 458;
pub const H: i32 = 440;

#[derive(Clone, Copy)]
struct Box2(i32, i32, i32, i32);

impl Box2 {
    fn contains(self, x: i32, y: i32) -> bool {
        x >= self.0 && x < self.0 + self.2 && y >= self.1 && y < self.1 + self.3
    }
}

fn tile(i: i32) -> Box2 {
    Box2(20 + (i % 4) * 106, 99 + (i / 4) * 90, 100, 86)
}
fn tab(i: i32) -> Box2 {
    Box2(20 + i * 44, 59, if i == 3 { 64 } else { 42 }, 30)
}
const FOOT: [Box2; 3] = [
    Box2(16, 390, 110, 34),
    Box2(132, 390, 220, 34),
    Box2(376, 390, 66, 34),
];

pub fn hit(x: i32, y: i32) -> i32 {
    for i in 0..12 {
        if tile(i).contains(x, y) {
            return i;
        }
    }
    for i in 0..4 {
        if tab(i).contains(x, y) {
            return 20 + i;
        }
        if i < 3 && FOOT[i as usize].contains(x, y) {
            return 30 + i;
        }
    }
    -1
}

pub(crate) const INK: u32 = 0x182532;
pub(crate) const MUTED: u32 = 0x5C6E80;
pub(crate) const TEAL: u32 = 0x007F73;
pub(crate) const MINT: u32 = 0xDDF6F0;
pub(crate) const FOG: u32 = 0xF2F6F8;
pub(crate) const PALETTE: [(u32, u32); 5] = [
    (MINT, TEAL),
    (0xE8EFFF, 0x3263D5),
    (0xF0EBFE, 0x7651BD),
    (0xFFF2DA, 0xAC6007),
    (0xEBF0F4, 0x465969),
];

fn color(rgb: u32) -> u32 {
    rgb.swap_bytes() >> 8
}

// Stock brushes stay owned by Windows. The caller restores the DC after drawing.
unsafe fn pill(dc: HDC, b: Box2, radius: i32, rgb: u32) {
    SetDCBrushColor(dc, color(rgb));
    RoundRect(dc, b.0, b.1, b.0 + b.2, b.1 + b.3, radius * 2, radius * 2);
}

pub(crate) struct Font(pub(crate) HFONT);
impl Font {
    pub(crate) unsafe fn new(family: &str, height: i32, weight: i32) -> Self {
        let name: Vec<u16> = family.encode_utf16().chain([0]).collect();
        Self(CreateFontW(
            -height,
            0,
            0,
            0,
            weight,
            0,
            0,
            0,
            1,
            0,
            0,
            5,
            0,
            name.as_ptr(),
        ))
    }
    unsafe fn text(&self, dc: HDC, b: Box2, value: &str, rgb: u32, align: u32) {
        let mut rect = RECT {
            left: b.0,
            top: b.1,
            right: b.0 + b.2,
            bottom: b.1 + b.3,
        };
        let mut s: Vec<u16> = value.encode_utf16().collect();
        let old = SelectObject(dc, self.0);
        SetTextColor(dc, color(rgb));
        DrawTextW(
            dc,
            s.as_mut_ptr(),
            s.len() as i32,
            &mut rect,
            DT_SINGLELINE | DT_NOPREFIX | DT_VCENTER | DT_END_ELLIPSIS | align,
        );
        SelectObject(dc, old);
    }
}
impl Drop for Font {
    fn drop(&mut self) {
        unsafe {
            DeleteObject(self.0);
        }
    }
}

unsafe fn logo(dc: HDC) {
    for (y, rgb) in [(35, 0x3F82EE), (30, 0x1BB7A2), (25, TEAL)] {
        let points = [(22, y), (35, y - 6), (48, y), (35, y + 6)].map(|(x, y)| POINT { x, y });
        let offset = points.map(|p| POINT { x: p.x, y: p.y + 2 });
        SetDCBrushColor(dc, color(0xFFFFFF));
        Polygon(dc, offset.as_ptr(), 4);
        SetDCBrushColor(dc, color(rgb));
        Polygon(dc, points.as_ptr(), 4);
    }
}

// Segoe MDL2 Assets is part of Windows 10/11.
pub(crate) fn icon(label: &str) -> (&'static str, usize) {
    match label {
        "截图批注" => ("", 1),
        "截图贴图" => ("", 2),
        "置顶窗口" => ("\u{E718}", 3),
        "复制" => ("\u{E8C8}", 0),
        "粘贴" => ("\u{E77F}", 1),
        "撤销" => ("\u{E7A7}", 4),
        "全选" => ("\u{E8B3}", 1),
        "查找" => ("\u{E721}", 2),
        "保存" => ("\u{E74E}", 0),
        "重做" => ("\u{E7A6}", 4),
        "记事本" => ("\u{E70B}", 1),
        "计算器" => ("\u{E8EF}", 2),
        "资源管理器" => ("\u{E8B7}", 3),
        "设置" | "系统设置" => ("\u{E713}", 4),
        "剪切" => ("\u{E8C6}", 3),
        "新建" => ("\u{E710}", 0),
        "打开" => ("\u{E8E5}", 3),
        "打印" => ("\u{E749}", 4),
        "替换" => ("\u{E8AB}", 2),
        "删除" => ("\u{E74D}", 3),
        "放大" => ("\u{E8A3}", 1),
        "缩小" => ("\u{E71F}", 2),
        "刷新" => ("\u{E72C}", 0),
        "任务管理器" => ("\u{E9D9}", 1),
        "画图" => ("\u{E790}", 2),
        "控制面板" => ("\u{E9E9}", 0),
        "字符映射" => ("\u{E8D2}", 3),
        "放大镜" => ("\u{E8A3}", 0),
        "屏幕键盘" => ("\u{E765}", 4),
        "截图工具" => ("\u{E722}", 1),
        "批量重命名" | "Everything" | "虚拟副屏开关" => ("\u{E8A7}", 0),
        "PDF 工具" | "转为 PDF" => ("\u{E8A7}", 2),
        "文件夹预览" | "显隐扩展名" => ("\u{E8B7}", 3),
        "飞书消息切换" | "Word 去密码" => ("\u{E8A7}", 1),
        _ => ("\u{E8A7}", 4),
    }
}

/// Draw to the caller's valid device context without retaining any handles.
pub unsafe fn draw(
    dc: HDC,
    page: usize,
    hover: i32,
    middle: bool,
    clip: bool,
    count: u32,
    notice: &str,
) {
    let state = SaveDC(dc);
    if state == 0 {
        return;
    }
    SelectObject(dc, GetStockObject(DC_BRUSH));
    SelectObject(dc, GetStockObject(NULL_PEN));
    SetBkMode(dc, TRANSPARENT as i32);
    pill(dc, Box2(0, 0, W, H), 0, 0xFFFFFF);
    logo(dc);
    let title = Font::new("Segoe UI", 21, 700);
    let normal = Font::new("Microsoft YaHei UI", 14, 400);
    let bold = Font::new("Microsoft YaHei UI", 14, 700);
    let small = Font::new("Microsoft YaHei UI", 13, 400);
    let glyph = Font::new("Segoe MDL2 Assets", 21, 400);
    title.text(dc, Box2(57, 11, 118, 37), "FlowDeck", INK, DT_LEFT);
    if notice.is_empty() {
        small.text(
            dc,
            Box2(175, 12, 261, 36),
            "滚轮翻页   ·   Esc 收起",
            MUTED,
            DT_RIGHT,
        );
    } else {
        small.text(dc, Box2(175, 12, 261, 36), notice, 0xA54B0C, DT_RIGHT);
    }
    for (i, name) in ["常用", "编辑", "工具", "动作"].iter().enumerate() {
        let b = tab(i as i32);
        if i == page {
            pill(dc, b, 10, MINT);
            bold.text(dc, b, name, TEAL, DT_CENTER);
        } else {
            if hover == 20 + i as i32 {
                pill(dc, b, 10, FOG);
            }
            normal.text(dc, b, name, MUTED, DT_CENTER);
        }
    }
    small.text(
        dc,
        Box2(322, 59, 114, 30),
        &format!("0{}  /  03", page + 1),
        MUTED,
        DT_RIGHT,
    );
    for (i, &name) in crate::LABELS[page].iter().enumerate() {
        let b = tile(i as i32);
        if hover == i as i32 {
            pill(dc, b, 14, FOG);
        }
        let (symbol, k) = icon(name);
        let (bg, fg) = PALETTE[k];
        let chip = Box2(b.0 + 27, b.1 + 8, 46, 43);
        pill(dc, chip, 14, bg);
        glyph.text(dc, chip, symbol, fg, DT_CENTER);
        normal.text(dc, Box2(b.0, b.1 + 54, b.2, 25), name, INK, DT_CENTER);
    }
    pill(dc, Box2(20, 377, W - 40, 1), 0, 0xE2E9ED);
    for (i, b) in FOOT.iter().copied().enumerate() {
        if hover == 30 + i as i32 {
            pill(dc, b, 9, FOG);
        }
        if i == 2 {
            small.text(dc, b, "退出", MUTED, DT_CENTER);
            continue;
        }
        let on = if i == 0 { middle } else { clip };
        pill(
            dc,
            Box2(b.0 + 6, 399, 30, 16),
            8,
            if on { TEAL } else { 0xC3CFDA },
        );
        pill(
            dc,
            Box2(b.0 + if on { 22 } else { 8 }, 401, 12, 12),
            6,
            0xFFFFFF,
        );
        let text = match i {
            0 => "中键".to_owned(),
            _ if clip => format!("剪贴监听  ·  {count} 次"),
            _ => "剪贴监听".to_owned(),
        };
        small.text(
            dc,
            Box2(b.0 + 44, b.1, b.2 - 44, b.3),
            &text,
            if on { TEAL } else { MUTED },
            DT_LEFT,
        );
    }
    RestoreDC(dc, state);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn boundaries_and_gutters() {
        for i in 0..12 {
            let Box2(x, y, w, h) = tile(i);
            assert_eq!(hit(x, y), i);
            assert_eq!(hit(x + w - 1, y + h - 1), i);
            assert_eq!(hit(x + w, y), -1);
            assert_eq!(hit(x, y + h), -1);
        }
        for i in 0..3 {
            let Box2(x, y, w, h) = tab(i);
            assert_eq!(hit(x + w / 2, y + h / 2), 20 + i);
            let Box2(x, y, w, h) = FOOT[i as usize];
            assert_eq!(hit(x + w / 2, y + h / 2), 30 + i);
        }
        assert_eq!(hit(-1, -1), -1);
        assert_eq!(hit(W, H), -1);
    }
}
