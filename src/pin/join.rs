//! Join existing pins without reading the desktop, files or clipboard.
use super::*;
use std::sync::Weak;

const W: i32 = 668;
const H: i32 = 462;
const VISIBLE: usize = 6;
const LIMIT: u64 = 16_777_216;

#[derive(Clone)]
struct Row {
    window: HWND,
    image: Weak<Content>,
    checked: bool,
}
impl Row {
    fn current(&self) -> Option<Arc<Content>> {
        let image = self.image.upgrade()?;
        PINS.with_borrow(|pins| {
            let p = pins.get(&self.window)?;
            (Arc::ptr_eq(&p.image, &image) && p.draft.borrow().is_none()).then_some(image)
        })
    }
}

struct Sheet {
    rows: Vec<Row>,
    pos: usize,
    top: usize,
    horizontal: bool,
    gap: u32,
}
struct Layout {
    width: u32,
    height: u32,
    parts: Vec<(u32, u32, Arc<Content>)>,
}
impl Layout {
    fn plan(images: Vec<Arc<Content>>, horizontal: bool, gap: u32) -> Result<Self, &'static str> {
        if images.is_empty() {
            return Err("请勾选需要拼接的贴图");
        }
        let mut along = 0u64;
        let mut across = 0u32;
        let mut parts = Vec::new();
        for image in images {
            let Content::Image {
                width,
                height,
                bgra,
            } = image.as_ref()
            else {
                return Err("图片无效");
            };
            let (w, h) = (*width, *height);
            if w == 0
                || h == 0
                || w > 32767
                || h > 32767
                || bgra.len() != w as usize * h as usize * 4
            {
                return Err("图片尺寸无效");
            }
            if !parts.is_empty() {
                along += gap as u64;
            }
            let (extent, cross) = if horizontal { (w, h) } else { (h, w) };
            let start = along;
            along += extent as u64;
            across = across.max(cross);
            if along > 32767 || along * across as u64 > LIMIT {
                return Err("拼图过大，请减少图片或间距");
            }
            let (x, y) = if horizontal {
                (start as u32, 0)
            } else {
                (0, start as u32)
            };
            parts.push((x, y, image));
        }
        let (width, height) = if horizontal {
            (along as u32, across)
        } else {
            (across, along as u32)
        };
        for (x, y, img) in &mut parts {
            if let Content::Image {
                width: w,
                height: h,
                ..
            } = img.as_ref()
            {
                if horizontal {
                    *y = (height - h) / 2
                } else {
                    *x = (width - w) / 2
                }
            }
        }
        Ok(Self {
            width,
            height,
            parts,
        })
    }

    fn compose(&self) -> Result<Vec<u8>, &'static str> {
        if self.parts.len() < 2 {
            return Err("至少选择两张贴图");
        }
        let len = self.width as usize * self.height as usize * 4;
        let mut data = Vec::new();
        data.try_reserve_exact(len)
            .map_err(|_| "内存不足，请减少图片")?;
        data.resize(len, 255);
        for (x, y, image) in &self.parts {
            let Content::Image { width, bgra, .. } = image.as_ref() else {
                return Err("图片无效");
            };
            for (i, line) in bgra.chunks_exact(*width as usize * 4).enumerate() {
                let start = ((*y as usize + i) * self.width as usize + *x as usize) * 4;
                data[start..start + line.len()].copy_from_slice(line);
            }
        }
        Ok(data)
    }
}

impl Sheet {
    unsafe fn collect(first: HWND) -> Self {
        let mut rows = PINS.with_borrow(|pins| {
            pins.iter()
                .filter(|(_, p)| p.draft.borrow().is_none())
                .map(|(&window, p)| Row {
                    window,
                    image: Arc::downgrade(&p.image),
                    checked: window == first,
                })
                .collect::<Vec<_>>()
        });
        rows.sort_by_cached_key(|r| {
            let mut rect = zeroed();
            GetWindowRect(r.window, &mut rect);
            (r.window != first, rect.top, rect.left, r.window as usize)
        });
        Self {
            rows,
            pos: 0,
            top: 0,
            horizontal: false,
            gap: 0,
        }
    }
    fn layout(&self) -> Result<Layout, &'static str> {
        let sources = self
            .rows
            .iter()
            .filter(|r| r.checked)
            .map(Row::current)
            .collect::<Option<Vec<_>>>()
            .ok_or("贴图已关闭或修改，请重新选择")?;
        Layout::plan(sources, self.horizontal, self.gap)
    }
    fn step(&mut self, delta: isize, reorder: bool) {
        if self.rows.is_empty() {
            return;
        }
        let new = self
            .pos
            .saturating_add_signed(delta)
            .min(self.rows.len() - 1);
        if reorder {
            self.rows.swap(self.pos, new);
        }
        self.pos = new;
        self.top = self.top.min(new).max((new + 1).saturating_sub(VISIBLE));
    }
    fn click(&mut self, x: i32, y: i32) -> i32 {
        if (18..272).contains(&x) && (62..362).contains(&y) {
            let n = self.top + ((y - 62) / 50) as usize;
            if let Some(r) = self.rows.get_mut(n) {
                self.pos = n;
                r.checked = !r.checked;
            }
        }
        for (i, &(a, b, w, _)) in BUTTONS.iter().enumerate() {
            if (a..a + w).contains(&x) && (b..b + 34).contains(&y) {
                match i {
                    0 => self.step(-1, true),
                    1 => self.step(1, true),
                    2 => {
                        let all = self
                            .rows
                            .iter()
                            .filter(|r| r.current().is_some())
                            .all(|r| r.checked);
                        for row in &mut self.rows {
                            row.checked = !all && row.current().is_some();
                        }
                    }
                    3 => self.horizontal = false,
                    4 => self.horizontal = true,
                    5 => {
                        self.gap = match self.gap {
                            0 => 8,
                            8 => 16,
                            16 => 32,
                            _ => 0,
                        }
                    }
                    6 => return -1,
                    7 => return 1,
                    _ => {}
                }
            }
        }
        0
    }
}

const BUTTONS: [(i32, i32, i32, &str); 8] = [
    (18, 369, 74, "上移"),
    (98, 369, 74, "下移"),
    (178, 369, 94, "全选"),
    (298, 369, 84, "纵向"),
    (388, 369, 84, "横向"),
    (478, 369, 170, ""),
    (432, 414, 82, "取消"),
    (522, 414, 126, "生成新贴图"),
];

thread_local! {static SHEETS:RefCell<HashMap<HWND,Sheet>>=RefCell::new(HashMap::new());}

unsafe fn draw_image(dc: HDC, image: &Content, r: RECT) {
    let Content::Image {
        width,
        height,
        bgra,
    } = image
    else {
        return;
    };
    let mut info: BITMAPINFO = zeroed();
    info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
    info.bmiHeader.biWidth = *width as i32;
    info.bmiHeader.biHeight = -(*height as i32);
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    StretchDIBits(
        dc,
        r.left,
        r.top,
        (r.right - r.left).max(1),
        (r.bottom - r.top).max(1),
        0,
        0,
        *width as i32,
        *height as i32,
        bgra.as_ptr().cast(),
        &info,
        DIB_RGB_COLORS,
        SRCCOPY,
    );
}
fn fitted(r: RECT, w: u32, h: u32) -> (i32, i32, f64) {
    let z = ((r.right - r.left) as f64 / w as f64).min((r.bottom - r.top) as f64 / h as f64);
    (
        (r.left + r.right - (w as f64 * z).round() as i32) / 2,
        (r.top + r.bottom - (h as f64 * z).round() as i32) / 2,
        z,
    )
}
unsafe fn paint(dc: HDC, r: RECT, s: &Sheet) {
    let saved = SaveDC(dc);
    let sx = |x: i32| x * r.right / W;
    let sy = |y: i32| y * r.bottom / H;
    let rect = |x, y, w, h| RECT {
        left: sx(x),
        right: sx(x + w),
        top: sy(y),
        bottom: sy(y + h),
    };
    let fill = |a: RECT, color: u32| {
        SetDCBrushColor(dc, color);
        FillRect(dc, &a, GetStockObject(DC_BRUSH));
    };
    let font = CreateFontW(
        -sy(14).max(10),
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
    SetStretchBltMode(dc, HALFTONE);
    SetBrushOrgEx(dc, 0, 0, null_mut());
    let label = |mut a: RECT, text: &str, color: u32| {
        let wide: Vec<u16> = text.encode_utf16().collect();
        SetTextColor(dc, color);
        DrawTextW(
            dc,
            wide.as_ptr(),
            wide.len() as i32,
            &mut a,
            DT_VCENTER | DT_CENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS,
        );
    };
    let (ink, accent, muted) = (0x483321, 0x716411, 0x806854);
    fill(r, 0xffffff);
    let count = s.rows.iter().filter(|r| r.checked).count();
    label(
        rect(18, 12, 254, 40),
        &format!("已选 {count} / {} 张   ·   点击勾选或移除", s.rows.len()),
        ink,
    );
    for (i, row) in s.rows.iter().skip(s.top).take(VISIBLE).enumerate() {
        let y = 62 + i as i32 * 50;
        let selected = i + s.top == s.pos;
        fill(
            rect(18, y, 254, 46),
            if selected { 0xf0f7e6 } else { 0xfaf8f6 },
        );
        if selected {
            fill(rect(18, y, 3, 46), accent);
        }
        let Some(pic) = row.current() else {
            label(
                rect(22, y, 244, 46),
                if row.checked {
                    "内容已变化 · 请取消勾选"
                } else {
                    "已失效"
                },
                muted,
            );
            continue;
        };
        if let Content::Image { width, height, .. } = pic.as_ref() {
            let (x, t, z) = fitted(rect(62, y + 4, 58, 38), *width, *height);
            draw_image(
                dc,
                &pic,
                RECT {
                    left: x,
                    top: t,
                    right: x + (*width as f64 * z).round() as i32,
                    bottom: t + (*height as f64 * z).round() as i32,
                },
            );
            label(rect(124, y, 144, 46), &format!("{width} × {height}"), ink);
        }
        label(
            rect(22, y, 38, 46),
            if row.checked { "☑" } else { "☐" },
            accent,
        );
    }
    fill(rect(298, 62, 350, 296), 0xf7f5f3);
    let layout = s.layout();
    match &layout {
        Ok(plan) => {
            label(
                rect(298, 12, 350, 40),
                &format!("预览    {} × {} px", plan.width, plan.height),
                ink,
            );
            let (x, y, z) = fitted(rect(310, 74, 326, 272), plan.width, plan.height);
            let xx = |a: u32| x + (a as f64 * z).round() as i32;
            let yy = |a: u32| y + (a as f64 * z).round() as i32;
            fill(
                RECT {
                    left: x,
                    top: y,
                    right: xx(plan.width),
                    bottom: yy(plan.height),
                },
                0xffffff,
            );
            for (a, b, img) in &plan.parts {
                if let Content::Image { width, height, .. } = img.as_ref() {
                    draw_image(
                        dc,
                        img,
                        RECT {
                            left: xx(*a),
                            top: yy(*b),
                            right: xx(*a + width),
                            bottom: yy(*b + height),
                        },
                    );
                }
            }
        }
        Err(msg) => label(rect(302, 180, 342, 60), msg, muted),
    }
    for (i, &(x, y, w, caption)) in BUTTONS.iter().enumerate() {
        let a = rect(x, y, w, 34);
        let active = (i == 3 && !s.horizontal) || (i == 4 && s.horizontal) || i == 7;
        let disabled = i == 7 && (count < 2 || layout.is_err());
        let text = match i {
            2 if count == s.rows.len() => "取消全选".into(),
            5 => format!("间距   {} px  ↻", s.gap),
            _ => caption.to_owned(),
        };
        fill(
            a,
            if active && !disabled {
                accent
            } else {
                0xf7f5f3
            },
        );
        label(
            a,
            &text,
            if disabled {
                0xa69d92
            } else if active {
                0xffffff
            } else {
                ink
            },
        );
    }
    label(
        rect(12, 414, 412, 34),
        if s.rows.len() > VISIBLE {
            "滚轮浏览 · 空格选择 · Ctrl + ↑↓ 排序"
        } else {
            "勾选至少两张，按列表顺序拼接，原图保留"
        },
        muted,
    );
    RestoreDC(dc, saved);
    DeleteObject(font);
}
unsafe fn work(h: HWND) -> Option<RECT> {
    let mut info: MONITORINFO = zeroed();
    info.cbSize = size_of::<MONITORINFO>() as u32;
    (GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mut info) != 0)
        .then_some(info.rcWork)
        .filter(|r| r.right > r.left && r.bottom > r.top)
}
unsafe fn finish(h: HWND) -> Result<(), &'static str> {
    let layout = SHEETS.with_borrow(|s| s.get(&h).ok_or("拼接窗口已关闭")?.layout())?;
    let area = work(h).ok_or("无法取得屏幕范围")?;
    let pixels = layout.compose()?;
    let (mut x, mut y, scale) = fitted(area, layout.width, layout.height);
    let z = scale.min(1.);
    if scale > 1. {
        x = (area.left + area.right - layout.width as i32) / 2;
        y = (area.top + area.bottom - layout.height as i32) / 2;
    }
    #[cfg(test)]
    let (x, y) = (x - 28000, y - 28000);
    if !display(layout.width, layout.height, pixels, x, y, z, 255, false) {
        return Err("无法创建新贴图");
    }
    Ok(())
}
unsafe extern "system" fn proc(h: HWND, msg: u32, w: usize, l: isize) -> isize {
    match msg {
        WM_NCDESTROY => {
            SHEETS.with_borrow_mut(|s| s.remove(&h));
            return DefWindowProcW(h, msg, w, l);
        }
        WM_ERASEBKGND => return 1,
        WM_ACTIVATE => {
            InvalidateRect(h, null(), 0);
            return DefWindowProcW(h, msg, w, l);
        }
        WM_PAINT => {
            let mut ps = zeroed();
            let dc = BeginPaint(h, &mut ps);
            let mut r = zeroed();
            GetClientRect(h, &mut r);
            SHEETS.with_borrow(|map| {
                if let Some(s) = map.get(&h) {
                    paint(dc, r, s)
                }
            });
            EndPaint(h, &ps);
        }
        WM_DPICHANGED if l != 0 => {
            let rect = *(l as *const RECT);
            SetWindowPos(
                h,
                null_mut(),
                rect.left,
                rect.top,
                rect.right - rect.left,
                rect.bottom - rect.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
        }
        WM_KEYDOWN | WM_MOUSEWHEEL | WM_LBUTTONUP => {
            let mut r = zeroed();
            GetClientRect(h, &mut r);
            let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
            let action = SHEETS.with_borrow_mut(|s| {
                let Some(s) = s.get_mut(&h) else { return 0 };
                if msg == WM_LBUTTONUP {
                    return s.click(
                        l as i16 as i32 * W / r.right.max(1),
                        (l >> 16) as i16 as i32 * H / r.bottom.max(1),
                    );
                }
                if msg == WM_MOUSEWHEEL {
                    s.step(if (w >> 16) as i16 > 0 { -1 } else { 1 }, false);
                    return 0;
                }
                match w as u16 {
                    VK_ESCAPE => return -1,
                    VK_RETURN if l & (1 << 30) == 0 => return 1,
                    VK_UP => s.step(-1, ctrl),
                    VK_DOWN => s.step(1, ctrl),
                    VK_SPACE if l & (1 << 30) == 0 => {
                        if let Some(row) = s.rows.get_mut(s.pos) {
                            row.checked = !row.checked
                        }
                    }
                    _ => {}
                }
                0
            });
            if action == 1 {
                if let Err(msg) = finish(h) {
                    let text: Vec<_> = msg.encode_utf16().chain([0]).collect();
                    MessageBoxW(
                        h,
                        text.as_ptr(),
                        w!("FlowDeck · 多图拼接"),
                        MB_ICONINFORMATION,
                    );
                    return 0;
                }
            }
            if action != 0 {
                DestroyWindow(h);
            } else {
                InvalidateRect(h, null(), 0);
            }
        }
        _ => return DefWindowProcW(h, msg, w, l),
    }
    0
}

unsafe fn create(owner: HWND, sheet: Sheet) -> HWND {
    let name = w!("FlowDeckPinJoin");
    let mut class: WNDCLASSW = zeroed();
    class.lpfnWndProc = Some(proc);
    class.hInstance = GetModuleHandleW(null());
    class.hCursor = LoadCursorW(null_mut(), IDC_ARROW);
    class.lpszClassName = name;
    class.style = CS_HREDRAW | CS_VREDRAW;
    if RegisterClassW(&class) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
        return null_mut();
    }
    let Some(area) = work(owner) else {
        return null_mut();
    };
    let dpi = crate::popup::dpi(owner);
    let z = (dpi as f64 / 96.)
        .min((area.right - area.left - 20).max(1) as f64 / W as f64)
        .min((area.bottom - area.top - 60).max(1) as f64 / H as f64);
    let style = WS_CAPTION | WS_SYSMENU | WS_POPUP;
    let ex = WS_EX_TOPMOST | WS_EX_TOOLWINDOW;
    let mut r = RECT {
        left: 0,
        top: 0,
        right: (W as f64 * z) as i32,
        bottom: (H as f64 * z) as i32,
    };
    windows_sys::Win32::UI::HiDpi::AdjustWindowRectExForDpi(&mut r, style, 0, ex, dpi);
    let (width, height) = (r.right - r.left, r.bottom - r.top);
    let h = CreateWindowExW(
        ex,
        name,
        w!("FlowDeck   ·   多图拼接"),
        style,
        (area.left + area.right - width) / 2,
        (area.top + area.bottom - height) / 2,
        width,
        height,
        owner,
        null_mut(),
        class.hInstance,
        null(),
    );
    if !h.is_null() {
        SHEETS.with_borrow_mut(|m| m.insert(h, sheet));
    }
    h
}

pub(super) unsafe fn open(owner: HWND) {
    let existing = SHEETS.with_borrow(|m| m.keys().next().copied());
    if let Some(h) = existing {
        SetForegroundWindow(h);
        return;
    }
    let sheet = Sheet::collect(owner);
    if sheet.rows.len() < 2 {
        MessageBoxW(
            owner,
            w!("请先贴出至少两张图片，完成正在编辑的批注后再拼接。"),
            w!("FlowDeck · 多图拼接"),
            MB_ICONINFORMATION,
        );
        return;
    }
    let h = create(owner, sheet);
    if h.is_null() {
        MessageBoxW(
            owner,
            w!("无法打开拼接窗口。"),
            w!("FlowDeck"),
            MB_ICONWARNING,
        );
    } else {
        ShowWindow(h, SW_SHOW);
        UpdateWindow(h);
    }
}

unsafe fn samples() -> HWND {
    for (i, (w, h)) in [(620, 220), (500, 300), (560, 240)].into_iter().enumerate() {
        let Content::Image { bgra, .. } = crate::history::experiment::art(180 + i as u32 * 380)
        else {
            unreachable!()
        };
        let image = crate::ink::crop(&bgra, 640, 360, 0, 360 - h, w, h).unwrap();
        assert!(display(
            w,
            h,
            image,
            -28000,
            -28000 + i as i32 * 200,
            0.5,
            160,
            false
        ));
    }
    PINS.with_borrow(|pins| {
        *pins
            .keys()
            .min_by_key(|&&h| {
                let mut r = zeroed();
                GetWindowRect(h, &mut r);
                r.top
            })
            .unwrap()
    })
}
pub(crate) unsafe fn demo(file: &mut std::fs::File) {
    let owner = samples();
    let mut sheet = Sheet::collect(owner);
    sheet.click(200, 380);
    sheet.click(500, 380);
    sheet.step(1, true);
    let plan = sheet.layout().unwrap();
    assert_eq!((plan.width, plan.height), (620, 776));
    let pixels = plan.compose().unwrap();
    assert_eq!(pixels.len(), 620 * 776 * 4);
    let dc = CreateCompatibleDC(null_mut());
    let mut info: BITMAPINFO = zeroed();
    info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
    info.bmiHeader.biWidth = W;
    info.bmiHeader.biHeight = -H;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    let mut ptr = null_mut();
    let bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
    assert!(!ptr.is_null());
    let old = SelectObject(dc, bitmap);
    paint(
        dc,
        RECT {
            left: 0,
            top: 0,
            right: W,
            bottom: H,
        },
        &sheet,
    );
    GdiFlush();
    bmp(
        file,
        W as u32,
        H as u32,
        std::slice::from_raw_parts(ptr.cast(), (W * H * 4) as usize),
    )
    .unwrap();
    SelectObject(dc, old);
    DeleteObject(bitmap);
    DeleteDC(dc);
    close_all();
}

#[test]
fn joins_both_directions() {
    let image = |w: u32, h: u32, tag: u8| {
        Arc::new(Content::Image {
            width: w,
            height: h,
            bgra: (0..w * h).flat_map(|n| [tag, n as u8, 3, 255]).collect(),
        })
    };
    let source = vec![image(2, 3, 10), image(4, 1, 20), image(1, 2, 30)];
    for horizontal in [false, true] {
        let plan = Layout::plan(source.clone(), horizontal, 2).unwrap();
        let pixels = plan.compose().unwrap();
        assert_eq!(
            (plan.width, plan.height),
            if horizontal { (11, 3) } else { (4, 10) }
        );
        let mut expected = vec![255; pixels.len()];
        let coords = if horizontal {
            [(0, 0), (4, 1), (10, 0)]
        } else {
            [(1, 0), (0, 5), (1, 8)]
        };
        for (img, (x, y)) in source.iter().zip(coords) {
            let Content::Image { width, bgra, .. } = img.as_ref() else {
                unreachable!()
            };
            for (n, pixel) in bgra.chunks_exact(4).enumerate() {
                let i = ((y + n as u32 / width) * plan.width + x + n as u32 % width) as usize * 4;
                expected[i..i + 4].copy_from_slice(pixel);
            }
        }
        assert_eq!(pixels, expected);
    }
    assert!(Layout::plan(vec![image(32767, 1, 1), image(1, 32767, 2)], true, 0).is_err());
    assert!(Layout::plan(vec![image(4000, 1, 1), image(1, 5000, 2)], false, 0).is_err());
}

#[test]
fn window_reorder_and_cancel() {
    unsafe {
        let owner = samples();
        let originals = PINS.with_borrow(|pins| {
            pins.iter()
                .map(|(&h, p)| (h, snapshot(h, p).unwrap()))
                .collect::<Vec<_>>()
        });
        let s = Sheet::collect(owner);
        assert_eq!(s.layout().unwrap().parts.len(), 1);
        let h = create(owner, s);
        assert!(!h.is_null());
        let mut r = zeroed();
        GetClientRect(h, &mut r);
        let click = |x: i32, y: i32| {
            let l = (x * r.right / W) | ((y * r.bottom / H) << 16);
            SendMessageW(h, WM_LBUTTONUP, 0, l as isize);
        };
        click(190, 380);
        click(123, 380);
        click(410, 380);
        click(500, 380);
        let plan = SHEETS.with_borrow(|m| m[&h].layout().unwrap());
        assert_eq!((plan.width, plan.height), (1696, 300));
        assert!(Arc::ptr_eq(
            &plan.parts[1].2,
            &PINS.with_borrow(|m| m[&owner].image.clone())
        ));
        let expected = plan.compose().unwrap();
        click(550, 430);
        assert_eq!(IsWindow(h), 0);
        let new = PINS.with_borrow(|pins| {
            assert_eq!(pins.len(), 4);
            for (k, snap) in &originals {
                assert!(snapshot(*k, &pins[k]).unwrap() == *snap);
            }
            *pins
                .keys()
                .find(|&&k| !originals.iter().any(|e| e.0 == k))
                .unwrap()
        });
        let result = PINS.with_borrow(|pins| snapshot(new, &pins[&new]).unwrap());
        assert!(result[30..] == expected);
        let h = create(owner, Sheet::collect(owner));
        SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert_eq!(PINS.with_borrow(|pins| pins.len()), 4);
        let mut stale = Sheet::collect(new);
        stale.click(200, 380);
        DestroyWindow(new);
        assert!(stale.layout().is_err());
        close_all();
        assert!(PINS.with_borrow(|pins| pins.is_empty()));
        assert!(SHEETS.with_borrow(|s| s.is_empty()));
    }
}
