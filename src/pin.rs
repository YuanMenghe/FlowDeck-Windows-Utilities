//! Independent, borderless image windows. All entry points run on the UI thread.
use crate::{clipio, store::Content};
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    ffi::OsString,
    io::{self, Write},
    mem::{size_of, zeroed},
    os::windows::ffi::OsStringExt,
    ptr::{null, null_mut},
    rc::Rc,
    sync::Arc,
};
use windows_sys::{
    w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{Controls::Dialogs::*, Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
    },
};

mod edit;
mod hint;
pub(crate) mod join;
mod read;
mod transform;
struct Pin {
    selection: Cell<Option<read::Selection>>,
    draft: RefCell<Option<edit::Draft>>,
    image: Arc<Content>,
    changes: transform::State,
    zoom: Cell<f64>,
    alpha: Cell<u8>,
    locked: Cell<bool>,
    hover: Cell<Option<HMONITOR>>,
    pressed: Cell<Option<Quick>>,
    drag: Cell<Option<(i32, i32)>>,
}
thread_local! {
    static PINS:RefCell<HashMap<HWND,Rc<Pin>>>=RefCell::new(HashMap::new());
}

pub unsafe fn show(width: u32, height: u32, bgra: Vec<u8>, x: i32, y: i32) -> bool {
    display(width, height, bgra, x, y, 1., 255, false)
}

fn fit(r: RECT, x: i32, y: i32, w: u32, h: u32, z: f64) -> (i32, i32, f64) {
    let z = z
        .min((r.right - r.left) as f64 / w as f64)
        .min((r.bottom - r.top) as f64 / h as f64);
    let width = (w as f64 * z).round().max(1.) as i32;
    let height = (h as f64 * z).round().max(1.) as i32;
    (
        x.clamp(r.left, r.right - width),
        y.clamp(r.top, r.bottom - height),
        z,
    )
}

unsafe fn snapshot(h: HWND, p: &Pin) -> Option<Vec<u8>> {
    let Content::Image {
        width,
        height,
        bgra,
    } = p.image.as_ref()
    else {
        return None;
    };
    let mut r: RECT = zeroed();
    if GetWindowRect(h, &mut r) == 0 || bgra.len() > 64 << 20 {
        return None;
    }
    let mut data = b"FDP1".to_vec();
    data.extend(width.to_le_bytes());
    data.extend(height.to_le_bytes());
    data.extend(r.left.to_le_bytes());
    data.extend(r.top.to_le_bytes());
    data.extend(p.zoom.get().to_le_bytes());
    data.extend([p.alpha.get(), p.locked.get() as u8]);
    data.extend_from_slice(bgra);
    Some(data)
}

#[cfg(test)]
pub(crate) unsafe fn fixture_snapshot(h: HWND) -> Option<Vec<u8>> {
    let pin = PINS.with_borrow(|pins| pins.get(&h).cloned())?;
    snapshot(h, &pin)
}

pub unsafe fn restore_snapshot(mut data: Vec<u8>) -> bool {
    if data.len() < 30 || data.len() > 30 + (64 << 20) || !data.starts_with(b"FDP1") {
        return false;
    }
    let w = u32::from_le_bytes(data[4..8].try_into().unwrap());
    let h = u32::from_le_bytes(data[8..12].try_into().unwrap());
    let x = i32::from_le_bytes(data[12..16].try_into().unwrap());
    let y = i32::from_le_bytes(data[16..20].try_into().unwrap());
    let z = f64::from_le_bytes(data[20..28].try_into().unwrap());
    let (a, lock) = (data[28], data[29]);
    if !(1..=32767).contains(&w)
        || !(1..=32767).contains(&h)
        || data.len() != 30 + w as usize * h as usize * 4
        || !z.is_finite()
        || z <= 0.
        || z > 16.
        || a < 32
        || lock > 1
    {
        return false;
    }
    let monitor = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
    let mut info: MONITORINFO = zeroed();
    info.cbSize = size_of::<MONITORINFO>() as _;
    if GetMonitorInfoW(monitor, &mut info) == 0 {
        return false;
    }
    let r = info.rcWork;
    if r.right <= r.left || r.bottom <= r.top {
        return false;
    }
    let budget = (16777216.0 / (w as f64 * h as f64)).sqrt();
    let (x, y, z) = fit(r, x, y, w, h, z.min(budget));
    data.drain(..30);
    display(w, h, data, x, y, z, a, lock == 1)
}

#[allow(clippy::too_many_arguments)]
unsafe fn display(
    width: u32,
    height: u32,
    mut bgra: Vec<u8>,
    x: i32,
    y: i32,
    z: f64,
    a: u8,
    locked: bool,
) -> bool {
    display_owned(width, height, &mut bgra, x, y, z, a, locked)
}

unsafe fn work_area(x: i32, y: i32) -> Option<RECT> {
    let mut mon: MONITORINFO = zeroed();
    mon.cbSize = size_of::<MONITORINFO>() as u32;
    if GetMonitorInfoW(
        MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST),
        &mut mon,
    ) == 0
    {
        return None;
    }
    let r = mon.rcWork;
    (r.right > r.left && r.bottom > r.top).then_some(r)
}
pub(super) unsafe fn long_image(w: u32, h: u32, data: &mut Vec<u8>, x: i32, y: i32) -> bool {
    let Some(r) = work_area(x, y) else {
        return false;
    };
    fitted_image(w, h, data, x, y, r)
}
unsafe fn fitted_image(w: u32, h: u32, data: &mut Vec<u8>, x: i32, y: i32, r: RECT) -> bool {
    if w == 0 || h == 0 {
        return false;
    }
    let (x, y, z) = fit(r, x, y, w, h, 1.);
    display_owned(w, h, data, x, y, z, 255, false)
}

// Transfer the original pixels only after the window is ready. Callers can
// still save the image if creating a layered window fails.
#[allow(clippy::too_many_arguments)]
unsafe fn display_owned(
    width: u32,
    height: u32,
    bgra: &mut Vec<u8>,
    x: i32,
    y: i32,
    z: f64,
    a: u8,
    locked: bool,
) -> bool {
    if width == 0
        || height == 0
        || width > 32767
        || height > 32767
        || bgra.len() != width as usize * height as usize * 4
    {
        return false;
    }
    let instance = GetModuleHandleW(null());
    let name = w!("FlowDeckHistoryPin");
    let mut class: WNDCLASSW = zeroed();
    class.style = CS_DBLCLKS | CS_HREDRAW | CS_VREDRAW;
    class.hInstance = instance;
    class.hCursor = LoadCursorW(null_mut(), IDC_SIZEALL);
    class.lpfnWndProc = Some(proc);
    class.lpszClassName = name;
    if RegisterClassW(&class) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
        return false;
    }
    let hwnd = CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED,
        name,
        crate::language::wide!("FlowDeck 贴图", "FlowDeck Pin"),
        WS_POPUP,
        x,
        y,
        (width as f64 * z).round().max(1.) as i32,
        (height as f64 * z).round().max(1.) as i32,
        null_mut(),
        null_mut(),
        instance,
        null(),
    );
    if hwnd.is_null() {
        return false;
    }
    if SetLayeredWindowAttributes(hwnd, 0, a, LWA_ALPHA) == 0 {
        DestroyWindow(hwnd);
        return false;
    }
    PINS.with_borrow_mut(|map| {
        map.insert(
            hwnd,
            Rc::new(Pin {
                selection: Cell::new(None),
                draft: RefCell::new(None),
                changes: Default::default(),
                image: Arc::new(Content::Image {
                    width,
                    height,
                    bgra: std::mem::take(bgra),
                }),
                zoom: Cell::new(z),
                alpha: Cell::new(a),
                locked: Cell::new(locked),
                drag: Cell::new(None),
                hover: Cell::new(None),
                pressed: Cell::new(None),
            }),
        )
    });
    ShowWindow(hwnd, SW_SHOWNOACTIVATE);
    UpdateWindow(hwnd);
    true
}
pub(super) fn active() -> bool {
    PINS.with_borrow(|pins| !pins.is_empty())
}
pub unsafe fn close_all() {
    let list = PINS.with_borrow(|m| m.keys().copied().collect::<Vec<_>>());
    for hwnd in list {
        DestroyWindow(hwnd);
    }
}

unsafe fn stop_drag(h: HWND, p: &Pin) {
    p.drag.set(None);
    if GetCapture() == h {
        ReleaseCapture();
    }
}

// All pin windows are layered. WS_EX_TRANSPARENT makes even opaque pixels
// pass mouse events to other processes. Never remove WS_EX_LAYERED itself.
const PASS_MASK: u32 = WS_EX_TRANSPARENT | WS_EX_NOACTIVATE;
unsafe fn pass_through(h: HWND, p: &Pin, enabled: bool) -> bool {
    hint::clear(h);
    stop_drag(h, p);
    if p.hover.take().is_some() {
        InvalidateRect(h, null(), 0);
    }
    let old = GetWindowLongW(h, GWL_EXSTYLE) as u32;
    let new = if enabled {
        old | PASS_MASK
    } else {
        old & !PASS_MASK
    };
    if old != new {
        SetWindowLongW(h, GWL_EXSTYLE, new as i32);
        SetWindowPos(
            h,
            null_mut(),
            0,
            0,
            0,
            0,
            SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        );
    }
    (GetWindowLongW(h, GWL_EXSTYLE) as u32 & PASS_MASK) == (new & PASS_MASK)
}

// Keep the mapping local to this popup. A nested message loop can close a
// pin and Windows may recycle its handle before the user selects an item.
pub(super) struct RecoveryMenu(Vec<(HWND, std::rc::Weak<Pin>)>);

impl RecoveryMenu {
    pub(super) const FIRST: i32 = 1000;

    pub(super) unsafe fn append(parent: HMENU) -> Self {
        let mut entries = PINS.with_borrow(|pins| {
            pins.iter()
                .filter_map(|(&h, p)| {
                    let mut r: RECT = zeroed();
                    if GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT == 0
                        || GetWindowRect(h, &mut r) == 0
                    {
                        return None;
                    }
                    Some((
                        r.top,
                        r.left,
                        h,
                        r.right - r.left,
                        r.bottom - r.top,
                        Rc::downgrade(p),
                    ))
                })
                .collect::<Vec<_>>()
        });
        let mut result = Self(Vec::new());
        if entries.is_empty() {
            return result;
        }
        entries.sort_by_key(|item| (item.0, item.1, item.2));
        let menu = CreatePopupMenu();
        if menu.is_null() {
            return result;
        }
        for (y, x, h, w, height, pin) in entries {
            let n = result.0.len();
            let text: Vec<u16> = format!("{}  ·  {w} × {height}    ({x}, {y})", n + 1)
                .encode_utf16()
                .chain([0])
                .collect();
            if AppendMenuW(menu, MF_STRING, Self::FIRST as usize + n, text.as_ptr()) != 0 {
                result.0.push((h, pin));
            }
        }
        if result.0.is_empty()
            || AppendMenuW(
                parent,
                MF_POPUP,
                menu as usize,
                crate::language::wide!("取消鼠标穿透", "Turn off click-through"),
            ) == 0
        {
            DestroyMenu(menu);
            result.0.clear();
        }
        result
    }

    pub(super) unsafe fn restore(&self, item: i32) -> bool {
        let Some(&(h, ref weak)) = self.0.get((item - Self::FIRST) as usize) else {
            return false;
        };
        let Some(pin) = weak.upgrade() else {
            return false;
        };
        if !PINS.with_borrow(|pins| pins.get(&h).is_some_and(|p| Rc::ptr_eq(p, &pin))) {
            return false;
        }
        pass_through(h, &pin, false)
    }
}

// Leave intentionally straddling pins alone as long as a usable patch is
// reachable. Oversized images retain their zoom and align to the work area.
fn rescue_position(rect: RECT, work: RECT) -> Option<(i32, i32)> {
    let (w, h) = (rect.right - rect.left, rect.bottom - rect.top);
    if w <= 0 || h <= 0 || work.right <= work.left || work.bottom <= work.top {
        return None;
    }
    let visible_x = rect.right.min(work.right) - rect.left.max(work.left);
    let visible_y = rect.bottom.min(work.bottom) - rect.top.max(work.top);
    if visible_x >= w.min(32) && visible_y >= h.min(32) {
        return None;
    }
    Some((
        rect.left.clamp(work.left, (work.right - w).max(work.left)),
        rect.top.clamp(work.top, (work.bottom - h).max(work.top)),
    ))
}

unsafe fn bring_back(h: HWND, p: &Pin) -> bool {
    let mut rect: RECT = zeroed();
    let mut info: MONITORINFO = zeroed();
    info.cbSize = size_of::<MONITORINFO>() as u32;
    if GetWindowRect(h, &mut rect) == 0
        || GetMonitorInfoW(MonitorFromRect(&rect, MONITOR_DEFAULTTONEAREST), &mut info) == 0
    {
        return false;
    }
    let Some((x, y)) = rescue_position(rect, info.rcWork) else {
        return true;
    };
    stop_drag(h, p);
    SetWindowPos(
        h,
        null_mut(),
        x,
        y,
        0,
        0,
        SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOZORDER,
    ) != 0
}

/// Reset all pins when the user explicitly asks to restore all controls.
pub unsafe fn recover() {
    let list = PINS.with_borrow(|m| {
        m.iter()
            .map(|(&h, p)| (h, Rc::clone(p)))
            .collect::<Vec<_>>()
    });
    let mut failed = false;
    for (h, p) in list {
        failed |= !bring_back(h, &p);
        p.locked.set(false);
        failed |= !pass_through(h, &p, false);
        opacity(h, &p, 255);
        failed |= p.alpha.get() != 255;
    }
    if failed {
        MessageBoxW(
            null_mut(),
            crate::language::wide!(
                "部分贴图恢复失败，请再试一次。",
                "Some pins could not be restored. Please try again."
            ),
            w!("FlowDeck"),
            MB_ICONWARNING,
        );
    }
}

fn anchor(origin: i32, mouse: i32, old: i32, new: i32) -> i32 {
    mouse - ((mouse - origin) as f64 * new as f64 / old.max(1) as f64).round() as i32
}
unsafe fn scale(h: HWND, p: &Pin, x: i32, y: i32, z: f64) {
    if p.locked.get() {
        return;
    }
    let Content::Image { width, height, .. } = p.image.as_ref() else {
        return;
    };
    // Limit the layered surface to about 16 megapixels unless the original is larger.
    let budget = (16_777_216.0 / (*width as f64 * *height as f64))
        .sqrt()
        .max(1.0);
    let z = z
        .clamp(0.05, 16.)
        .min(32767. / (*width).max(*height) as f64)
        .min(budget);
    let mut r: RECT = zeroed();
    if GetWindowRect(h, &mut r) == 0 {
        return;
    }
    let w = (*width as f64 * z).round().max(1.) as i32;
    let t = (*height as f64 * z).round().max(1.) as i32;
    if SetWindowPos(
        h,
        null_mut(),
        anchor(r.left, x, r.right - r.left, w),
        anchor(r.top, y, r.bottom - r.top, t),
        w,
        t,
        SWP_NOACTIVATE | SWP_NOZORDER,
    ) != 0
    {
        p.zoom.set(z);
        InvalidateRect(h, null(), 0);
    }
}
unsafe fn opacity(h: HWND, p: &Pin, a: i32) {
    let a = a.clamp(32, 255) as u8;
    if SetLayeredWindowAttributes(h, 0, a, LWA_ALPHA) != 0 {
        p.alpha.set(a)
    }
}

pub(crate) fn bmp(out: &mut impl Write, width: u32, height: u32, bytes: &[u8]) -> io::Result<()> {
    let len = bytes.len() as u32;
    out.write_all(b"BM")?;
    for v in [
        54 + len,
        0,
        54,
        40,
        width,
        (-(height as i32)) as u32,
        0x200001,
        0,
        len,
        0,
        0,
        0,
        0,
    ] {
        out.write_all(&v.to_le_bytes())?
    }
    out.write_all(bytes)
}
unsafe fn save(h: HWND, image: &Content) {
    let Content::Image {
        width,
        height,
        bgra,
    } = image
    else {
        return;
    };
    let mut path = vec![0u16; 32768];
    let mut opt: OPENFILENAMEW = zeroed();
    opt.lStructSize = size_of::<OPENFILENAMEW>() as u32;
    opt.hwndOwner = h;
    opt.lpstrFilter = crate::language::wide!("位图 (*.bmp)\0*.bmp\0", "Bitmap (*.bmp)\0*.bmp\0");
    opt.nFilterIndex = 1;
    opt.lpstrDefExt = w!("bmp");
    opt.lpstrFile = path.as_mut_ptr();
    opt.nMaxFile = path.len() as u32;
    opt.Flags = OFN_NOCHANGEDIR | OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_DONTADDTORECENT;
    if GetSaveFileNameW(&mut opt) == 0 {
        return;
    }
    let end = path.iter().position(|c| *c == 0).unwrap_or(path.len());
    let file = OsString::from_wide(&path[..end]);
    if std::fs::File::create(file)
        .and_then(|mut f| bmp(&mut f, *width, *height, bgra))
        .is_err()
    {
        MessageBoxW(
            h,
            crate::language::wide!(
                "保存失败，请检查路径或可用空间。",
                "Could not save. Check the path and free space."
            ),
            w!("FlowDeck"),
            MB_ICONWARNING,
        );
    }
}
const OPACITY: [u8; 5] = [255, 204, 153, 102, 51];
fn collection_image(p: &Pin) -> Option<Arc<Content>> {
    (p.draft.borrow().is_none() && p.selection.get().is_none()).then(|| p.image.clone())
}
unsafe fn collect(h: HWND, p: &Pin) {
    if PINS.with_borrow(|m| m.get(&h).is_some_and(|cur| std::ptr::eq(cur.as_ref(), p))) {
        if let Some(image) = collection_image(p) {
            crate::notes::collect_pin(image);
        }
    }
}
unsafe fn fill_menu(m: HMENU, p: &Pin) {
    AppendMenuW(
        m,
        MF_STRING,
        9,
        crate::language::wide!("继续批注…\tE", "Annotate…\tE"),
    );
    transform::menu(m, p);
    AppendMenuW(
        m,
        MF_STRING,
        30,
        crate::language::wide!("多图拼接…\tJ", "Combine pins…\tJ"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        15,
        crate::language::wide!("框选识字 · 本机 OCR\tO", "Local OCR on selection\tO"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        16,
        crate::language::wide!("查看整张贴图文字", "Review text from entire pin"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        18,
        crate::language::wide!(
            "收藏整张贴图到思源…\tCtrl+N",
            "Save entire image to SiYuan…\tCtrl+N"
        ),
    );
    AppendMenuW(
        m,
        MF_STRING,
        1,
        crate::language::wide!("复制图片 · 原始分辨率", "Copy at full resolution"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        5,
        crate::language::wide!("另存为 PNG…", "Save as PNG…"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        2,
        crate::language::wide!("另存为 BMP…", "Save as BMP…"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        8,
        crate::language::wide!("加密迁移这张贴图…", "Export encrypted pin…"),
    );
    AppendMenuW(m, MF_SEPARATOR, 0, null());
    let submenu = CreatePopupMenu();
    if !submenu.is_null() {
        for (index, &alpha) in OPACITY.iter().enumerate() {
            let title: Vec<_> = format!("{}%", u32::from(alpha) * 100 / 255)
                .encode_utf16()
                .chain([0])
                .collect();
            let check = if alpha == p.alpha.get() {
                MF_CHECKED
            } else {
                MF_STRING
            };
            AppendMenuW(submenu, check, 10 + index, title.as_ptr());
        }
        let title: Vec<_> = format!(
            "{}   {}%",
            crate::language::text("不透明度", "Opacity"),
            (u32::from(p.alpha.get()) * 100 + 127) / 255
        )
        .encode_utf16()
        .chain([0])
        .collect();
        if AppendMenuW(m, MF_POPUP, submenu as usize, title.as_ptr()) == 0 {
            DestroyMenu(submenu);
        }
    }
    let flag = if p.locked.get() {
        MF_CHECKED
    } else {
        MF_STRING
    };
    AppendMenuW(
        m,
        flag,
        6,
        crate::language::wide!("锁定位置和尺寸", "Lock position and size"),
    );
    AppendMenuW(
        m,
        MF_STRING,
        7,
        crate::language::wide!(
            "鼠标穿透（右键托盘可恢复）",
            "Click through (restore from tray menu)"
        ),
    );
    let reset = if p.locked.get() { MF_GRAYED } else { MF_STRING };
    AppendMenuW(
        m,
        reset,
        17,
        crate::language::wide!("适应屏幕", "Fit to screen"),
    );
    AppendMenuW(
        m,
        reset,
        3,
        crate::language::wide!(
            "恢复原尺寸和不透明度    双击",
            "Reset size and opacity\tDouble-click"
        ),
    );
    AppendMenuW(m, MF_SEPARATOR, 0, null());
    AppendMenuW(
        m,
        MF_GRAYED,
        0,
        crate::language::wide!(
            "滚轮缩放    Ctrl + 滚轮调透明度",
            "Wheel to zoom · Ctrl + wheel for opacity"
        ),
    );
    AppendMenuW(
        m,
        MF_STRING,
        4,
        crate::language::wide!("关闭贴图    Esc", "Close pin\tEsc"),
    );
}
unsafe fn menu(h: HWND, p: &Pin) {
    let m = CreatePopupMenu();
    if m.is_null() {
        return;
    }
    let mut pt = zeroed();
    GetCursorPos(&mut pt);
    fill_menu(m, p);
    let choice = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, h, null());
    DestroyMenu(m);
    if IsWindow(h) == 0 {
        return;
    }
    match choice {
        17 if !p.locked.get() => {
            if let (Some(r), Content::Image { width, height, .. }) =
                (work_area(pt.x, pt.y), p.image.as_ref())
            {
                let (x, y, z) = fit(r, pt.x, pt.y, *width, *height, 1.);
                let w = (*width as f64 * z).round().max(1.) as i32;
                let t = (*height as f64 * z).round().max(1.) as i32;
                if SetWindowPos(h, null_mut(), x, y, w, t, SWP_NOACTIVATE | SWP_NOZORDER) != 0 {
                    p.zoom.set(z);
                    InvalidateRect(h, null(), 0);
                }
            }
        }
        30 => join::open(h),
        18 => collect(h, p),
        20..=29 => transform::command(h, p, choice),
        15 => read::begin(h, p),
        16 => read::submit(h, p, None),
        9 => {
            edit::begin(h, p);
            PostMessageW(h, WM_RBUTTONUP, 0, 0);
        }
        1 => {
            if clipio::write(h, &p.image).is_err() {
                MessageBoxW(
                    h,
                    crate::language::wide!(
                        "复制失败，请稍后重试。",
                        "Could not copy. Try again later."
                    ),
                    w!("FlowDeck"),
                    MB_ICONWARNING,
                );
            }
        }
        2 => save(h, &p.image),
        8 => {
            if let Some(data) = snapshot(h, p) {
                crate::notes::send_pin(data)
            } else {
                MessageBoxW(
                    h,
                    crate::language::wide!(
                        "无法读取位置或原图超过 64 MiB。",
                        "Could not read the position or the original exceeds 64 MiB."
                    ),
                    w!("FlowDeck"),
                    MB_ICONWARNING,
                );
            }
        }
        6 => {
            stop_drag(h, p);
            p.locked.set(!p.locked.get());
        }
        7 => {
            if !pass_through(h, p, true) {
                MessageBoxW(
                    h,
                    crate::language::wide!("无法开启鼠标穿透。", "Could not enable click-through."),
                    w!("FlowDeck"),
                    MB_ICONWARNING,
                );
            }
        }
        10..=14 => opacity(h, p, OPACITY[choice as usize - 10] as i32),
        5 => save_png(h, p),
        3 => {
            scale(h, p, pt.x, pt.y, 1.);
            opacity(h, p, 255);
        }
        4 => {
            DestroyWindow(h);
        }
        _ => {}
    }
}

unsafe fn save_png(h: HWND, p: &Pin) {
    let Content::Image {
        width,
        height,
        bgra,
    } = p.image.as_ref()
    else {
        return;
    };
    if crate::export::save(h, *width, *height, bgra).is_err() {
        MessageBoxW(
            h,
            crate::language::wide!("保存 PNG 失败", "Could not save PNG."),
            w!("FlowDeck"),
            MB_ICONWARNING,
        );
    }
}

const PIN_LEAVE: u32 = 0x02a3; // WM_MOUSELEAVE

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Quick {
    CopyText,
    Region,
    Edit,
    More,
    Dock(usize),
}

impl Quick {
    fn label(self) -> *const u16 {
        match self {
            Self::CopyText => crate::language::wide!("复制全部文字", "Copy all text"),
            Self::Region => crate::language::wide!("局部识别", "Read area"),
            Self::Edit => crate::language::wide!("批注", "Edit"),
            Self::More => crate::language::wide!("贴图工具", "Pin tools"),
            Self::Dock(id) => match id {
                0 => crate::language::wide!("图形", "Shape"),
                1 => crate::language::wide!("箭头", "Arrow"),
                2 => crate::language::wide!("画笔", "Pen"),
                3 => crate::language::wide!("马赛克", "Mosaic"),
                6 => crate::language::wide!("保存 PNG", "Save PNG"),
                7 => crate::language::wide!("提取文字", "Read text"),
                11 => crate::language::wide!("文字", "Text"),
                12 => crate::language::wide!("取消本轮批注", "Discard this edit"),
                13 => crate::language::wide!("应用到贴图", "Apply to pin"),
                14 => crate::language::wide!("重做", "Redo"),
                15 => crate::language::wide!("自动编号", "Number"),
                18 => crate::language::wide!("退出当前工具", "Exit current tool"),
                19 => crate::language::wide!("贴图设置", "Pin settings"),
                _ => crate::language::wide!("撤销", "Undo"),
            },
        }
    }
}

const PIN_TOOLS: [Quick; 3] = [Quick::CopyText, Quick::Region, Quick::Edit];

// Display-only overlay. The image and OCR input always use the original buffer.
unsafe fn badge_bounds(h: HWND, preferred: HMONITOR) -> (RECT, i32) {
    let mut r: RECT = zeroed();
    GetClientRect(h, &mut r);
    let mut origin: POINT = zeroed();
    let own_dpi = windows_sys::Win32::UI::HiDpi::GetDpiForWindow(h).max(96) as i32;
    if ClientToScreen(h, &mut origin) == 0 {
        return (r, own_dpi);
    }
    let area = |display: HMONITOR| {
        let mut monitor: MONITORINFO = zeroed();
        monitor.cbSize = size_of::<MONITORINFO>() as u32;
        if display.is_null() || GetMonitorInfoW(display, &mut monitor) == 0 {
            return None;
        }
        let area = visible_badge_area(r, monitor.rcWork, origin);
        Some((area, badge_dpi(display, own_dpi)))
    };
    area(preferred)
        .filter(|(bounds, dpi)| quick_layout(*bounds, *dpi).next().is_some())
        .or_else(|| area(MonitorFromWindow(h, MONITOR_DEFAULTTONULL)))
        .unwrap_or((r, own_dpi))
}

unsafe fn badges(h: HWND, p: &Pin) -> impl Iterator<Item = (Quick, RECT)> {
    let Some(preferred) = p.hover.get().filter(|_| {
        p.drag.get().is_none()
            && p.selection.get().is_none()
            && p.draft.borrow().is_none()
            && GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT == 0
    }) else {
        return quick_layout(zeroed(), 96);
    };
    let (bounds, dpi) = badge_bounds(h, preferred);
    quick_layout(bounds, dpi)
}

#[derive(Clone, Copy)]
struct Dock {
    x: i32,
    y: i32,
    cell: i32,
    height: i32,
    actions: &'static [usize],
    work: RECT,
}

impl Dock {
    fn hit(self, x: i32, y: i32) -> Option<(Quick, RECT)> {
        if x < self.x || y < self.y || y >= self.y + self.height {
            return None;
        }
        let slot = (x - self.x) / self.cell;
        let id = *self.actions.get(slot as usize)?;
        let left = self.x + slot * self.cell;
        Some((
            Quick::Dock(id),
            RECT {
                left,
                top: self.y,
                right: left + self.cell,
                bottom: self.y + self.height,
            },
        ))
    }
}

unsafe fn dock(h: HWND, p: &Pin) -> Option<Dock> {
    if p.drag.get().is_some()
        || p.selection.get().is_some()
        || GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT != 0
    {
        return None;
    }
    let editing = p.draft.borrow().is_some();
    let display = p
        .hover
        .get()
        .or_else(|| editing.then(|| MonitorFromWindow(h, MONITOR_DEFAULTTONULL)))?;
    let (bounds, dpi) = badge_bounds(h, display);
    let actions = if editing {
        &crate::toolbar::PIN_EDIT_ORDER[..]
    } else {
        &crate::toolbar::PIN_ORDER[..]
    };
    let height = 30 * dpi / 96;
    let margin = 5 * dpi / 96;
    let available = bounds.right - bounds.left - 2 * margin;
    let cell = height.min(available / actions.len() as i32);
    if cell < 24 * dpi / 96 || bounds.bottom - bounds.top < height * 2 + 4 * margin {
        return None;
    }
    Some(Dock {
        x: bounds.right - margin - cell * actions.len() as i32,
        y: bounds.bottom - margin - height,
        cell,
        height,
        actions,
        work: bounds,
    })
}

unsafe fn badge_dpi(display: HMONITOR, fallback: i32) -> i32 {
    use windows_sys::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
    let (mut x, mut y) = (0, 0);
    if !display.is_null() && GetDpiForMonitor(display, MDT_EFFECTIVE_DPI, &mut x, &mut y) == 0 {
        x.max(96) as i32
    } else {
        fallback
    }
}

fn visible_badge_area(client: RECT, work: RECT, origin: POINT) -> RECT {
    RECT {
        left: client.left.max(work.left - origin.x),
        top: client.top.max(work.top - origin.y),
        right: client.right.min(work.right - origin.x),
        bottom: client.bottom.min(work.bottom - origin.y),
    }
}

fn quick_layout(area: RECT, dpi: i32) -> impl Iterator<Item = (Quick, RECT)> {
    let px = move |n| n * dpi / 96;
    let width = area.right - area.left;
    let height = area.bottom - area.top;
    let wide = [
        (Quick::CopyText, 116),
        (Quick::Region, 100),
        (Quick::Edit, 62),
    ];
    let icons = PIN_TOOLS.map(|tool| (tool, 28));
    let (buttons, count) = if width < px(40) || height < px(40) {
        (icons, 0)
    } else if width >= px(302) {
        (wide, 3)
    } else if width >= px(108) {
        (icons, 3)
    } else {
        ([(Quick::More, 28); 3], 1)
    };
    let mut right = area.right - px(6);
    buttons.into_iter().take(count).map(move |(action, size)| {
        let area = RECT {
            left: right - px(size),
            right,
            top: area.top + px(6),
            bottom: area.top + px(34),
        };
        right = area.left - px(4);
        (action, area)
    })
}

unsafe fn quick_action(h: HWND, p: &Pin, action: Quick) {
    match action {
        Quick::CopyText => read::copy_all(h, p),
        Quick::Region => read::begin(h, p),
        Quick::Edit => edit::begin(h, p),
        Quick::Dock(id) => match id {
            0 | 1 | 2 | 3 | 11 | 15 => edit::choose_family(h, p, id),
            6 => save_png(h, p),
            7 => quick_menu(h, p, &[Quick::CopyText, Quick::Region]),
            19 => menu(h, p),
            _ => {}
        },
        Quick::More => {
            quick_menu(h, p, &PIN_TOOLS);
        }
    }
}

unsafe fn quick_menu(h: HWND, p: &Pin, tools: &[Quick]) {
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return;
    }
    for (i, tool) in tools.iter().enumerate() {
        AppendMenuW(menu, MF_STRING, i + 1, tool.label());
    }
    let mut pt: POINT = zeroed();
    GetCursorPos(&mut pt);
    let choice = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_RIGHTBUTTON,
        pt.x,
        pt.y,
        0,
        h,
        null(),
    );
    DestroyMenu(menu);
    if IsWindow(h) != 0 && choice > 0 {
        if let Some(&tool) = tools.get((choice - 1) as usize) {
            quick_action(h, p, tool);
        }
    }
}
unsafe fn over_badge(h: HWND, p: &Pin, x: i32, y: i32) -> Option<Quick> {
    badge_at(h, p, x, y).map(|(action, _)| action)
}

unsafe fn badge_at(h: HWND, p: &Pin, x: i32, y: i32) -> Option<(Quick, RECT)> {
    if let Some(bar) = dock(h, p) {
        return bar.hit(x, y);
    }
    badges(h, p).find(|(_, r)| x >= r.left && x < r.right && y >= r.top && y < r.bottom)
}

unsafe fn compact_badge_at(h: HWND, p: &Pin, x: i32, y: i32) -> Option<(Quick, RECT)> {
    if p.pressed.get().is_some() {
        return None;
    }
    badge_at(h, p, x, y).filter(|(_, r)| r.right - r.left < 2 * (r.bottom - r.top))
}

unsafe fn paint_badge(dc: HDC, action: Quick, mut r: RECT, pressed: bool) {
    use crate::toolbar;
    let saved = SaveDC(dc);
    if saved == 0 {
        return;
    }
    let height = r.bottom - r.top;
    SelectObject(dc, GetStockObject(DC_BRUSH));
    SelectObject(dc, GetStockObject(DC_PEN));
    SetDCPenColor(dc, toolbar::EDGE);
    SetDCBrushColor(dc, if pressed { toolbar::SELECTED } else { 0xffffff });
    RoundRect(dc, r.left, r.top, r.right, r.bottom, height, height);
    if r.right - r.left < 2 * height {
        if let Some(icon) = match action {
            Quick::CopyText => Some(11),
            Quick::Region => Some(7),
            Quick::Edit => Some(17),
            Quick::More | Quick::Dock(_) => None,
        } {
            toolbar::glyph(
                dc,
                (r.left + r.right) / 2,
                (r.top + r.bottom) / 2,
                height as f32 / 37.,
                icon,
                0x263e50,
            );
            RestoreDC(dc, saved);
            return;
        }
    }
    let font = CreateFontW(
        -height / 2,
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
    if !font.is_null() {
        SelectObject(dc, font);
    }
    SetTextColor(
        dc,
        if pressed {
            toolbar::ACCENT
        } else {
            toolbar::INK
        },
    );
    SetBkMode(dc, TRANSPARENT as i32);
    let label = if action == Quick::More {
        w!("…")
    } else {
        action.label()
    };
    DrawTextW(
        dc,
        label,
        -1,
        &mut r,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE,
    );
    RestoreDC(dc, saved);
    if !font.is_null() {
        DeleteObject(font);
    }
}
unsafe extern "system" fn proc(h: HWND, msg: u32, w: usize, l: isize) -> isize {
    // Do not retain map borrows during calls which may re-enter this procedure.
    let Some(p) = PINS.with_borrow(|m| m.get(&h).cloned()) else {
        return DefWindowProcW(h, msg, w, l);
    };
    let x = l as i16 as i32;
    let y = (l >> 16) as i16 as i32;
    if matches!(
        msg,
        PIN_LEAVE
            | WM_LBUTTONDOWN
            | WM_RBUTTONUP
            | WM_KEYDOWN
            | WM_MOUSEWHEEL
            | WM_MOVE
            | WM_SIZE
            | WM_CANCELMODE
            | WM_NCDESTROY
            | WM_DISPLAYCHANGE
    ) || (msg == WM_SHOWWINDOW && w == 0)
    {
        hint::clear(h);
    }
    if msg == WM_DISPLAYCHANGE || (msg == WM_SETTINGCHANGE && w == SPI_SETWORKAREA as usize) {
        bring_back(h, &p);
        return DefWindowProcW(h, msg, w, l);
    }
    let editing = p.draft.borrow().is_some();
    if editing && msg == WM_MOUSEMOVE && GetCapture() != h {
        hint::watch(h, compact_badge_at(h, &p, x, y).map(|(action, _)| action));
    }
    if editing && edit::handle(h, &p, msg, w, x, y) {
        return 0;
    }
    if p.selection.get().is_some() && read::handle(h, &p, msg, w, x, y) {
        return 0;
    }
    match msg {
        WM_NCHITTEST if GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT != 0 => {
            return HTTRANSPARENT as isize;
        }
        PIN_LEAVE => {
            if p.hover.take().is_some() {
                InvalidateRect(h, null(), 0);
            }
        }
        hint::HOVER => {
            if let Some((action, rect)) = compact_badge_at(h, &p, x, y) {
                hint::show(h, action, rect);
            }
        }
        WM_SETCURSOR if p.hover.get().is_some() || p.locked.get() => {
            let mut pt = zeroed();
            if GetCursorPos(&mut pt) != 0
                && ScreenToClient(h, &mut pt) != 0
                && over_badge(h, &p, pt.x, pt.y).is_some()
            {
                SetCursor(LoadCursorW(null_mut(), IDC_HAND));
                return 1;
            }
            if !p.locked.get() {
                return DefWindowProcW(h, msg, w, l);
            }
            SetCursor(LoadCursorW(null_mut(), IDC_ARROW));
            return 1;
        }
        WM_LBUTTONDBLCLK if p.locked.get() || over_badge(h, &p, x, y).is_some() => return 0,
        WM_PAINT => {
            let mut ps = zeroed();
            let dc = BeginPaint(h, &mut ps);
            if let Content::Image {
                width,
                height,
                bgra,
            } = p.image.as_ref()
            {
                let mut r: RECT = zeroed();
                GetClientRect(h, &mut r);
                let mut info: BITMAPINFO = zeroed();
                info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
                info.bmiHeader.biWidth = *width as i32;
                info.bmiHeader.biHeight = -(*height as i32);
                info.bmiHeader.biPlanes = 1;
                info.bmiHeader.biBitCount = 32;
                SetStretchBltMode(dc, HALFTONE);
                SetBrushOrgEx(dc, 0, 0, null_mut());
                let show = |pixels: &[u8]| {
                    StretchDIBits(
                        dc,
                        0,
                        0,
                        r.right,
                        r.bottom,
                        0,
                        0,
                        *width as i32,
                        *height as i32,
                        pixels.as_ptr().cast(),
                        &info,
                        DIB_RGB_COLORS,
                        SRCCOPY,
                    );
                };
                if let Some(draft) = p.draft.borrow_mut().as_mut() {
                    draft.display(*width, *height, show);
                    SetDCBrushColor(dc, 0xb79518);
                    FrameRect(dc, &r, GetStockObject(DC_BRUSH));
                } else {
                    show(bgra);
                }
                if let Some(selection) = p.selection.get() {
                    read::paint(dc, r, selection);
                }
                if let Some(bar) = dock(h, &p) {
                    edit::paint_dock(h, &p, dc, bar);
                } else {
                    for (action, r) in badges(h, &p) {
                        paint_badge(dc, action, r, p.pressed.get() == Some(action));
                    }
                }
            }
            EndPaint(h, &ps);
        }
        WM_LBUTTONDOWN => {
            if let Some(action) = over_badge(h, &p, x, y) {
                p.pressed.set(Some(action));
                SetCapture(h);
                InvalidateRect(h, null(), 0);
                return 0;
            }
            if p.locked.get() {
                return 0;
            }
            SetCapture(h);
            p.drag.set(Some((x, y)));
            if p.hover.take().is_some() {
                InvalidateRect(h, null(), 0);
            }
        }
        WM_MOUSEMOVE => {
            if p.drag.get().is_none() && p.pressed.get().is_none() {
                let mut point = POINT { x, y };
                let display = if ClientToScreen(h, &mut point) != 0 {
                    MonitorFromPoint(point, MONITOR_DEFAULTTONULL)
                } else {
                    null_mut()
                };
                let previous = p.hover.get();
                if previous != Some(display) {
                    let mut track = TRACKMOUSEEVENT {
                        cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                        dwFlags: TME_LEAVE,
                        hwndTrack: h,
                        dwHoverTime: 0,
                    };
                    if previous.is_some() || TrackMouseEvent(&mut track) != 0 {
                        p.hover.set(Some(display));
                    }
                    hint::clear(h);
                    InvalidateRect(h, null(), 0);
                }
            }
            hint::watch(h, compact_badge_at(h, &p, x, y).map(|(action, _)| action));
            if let Some((dx, dy)) = p.drag.get() {
                let mut pt = zeroed();
                if GetCursorPos(&mut pt) != 0 {
                    SetWindowPos(
                        h,
                        null_mut(),
                        pt.x - dx,
                        pt.y - dy,
                        0,
                        0,
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE,
                    );
                }
            }
        }
        WM_CAPTURECHANGED => {
            p.drag.set(None);
            if p.pressed.take().is_some() {
                InvalidateRect(h, null(), 0);
            }
        }
        WM_LBUTTONUP | WM_CANCELMODE if p.pressed.get().is_some() => {
            let pressed = p.pressed.take();
            stop_drag(h, &p);
            InvalidateRect(h, null(), 0);
            if msg == WM_LBUTTONUP && pressed == over_badge(h, &p, x, y) {
                if let Some(action) = pressed {
                    quick_action(h, &p, action);
                }
            }
        }
        WM_LBUTTONUP | WM_CANCELMODE => stop_drag(h, &p),
        WM_LBUTTONDBLCLK => {
            let mut pt = POINT { x, y };
            ClientToScreen(h, &mut pt);
            scale(h, &p, pt.x, pt.y, 1.);
            opacity(h, &p, 255);
        }
        WM_MOUSEWHEEL => {
            let ticks = (w >> 16) as i16 as f64 / 120.;
            if w & 8 != 0 {
                opacity(h, &p, p.alpha.get() as i32 + (ticks * 20.).round() as i32);
            } else if p.drag.get().is_none() {
                scale(h, &p, x, y, p.zoom.get() * 1.15f64.powf(ticks));
            }
        }
        WM_RBUTTONUP => menu(h, &p),
        WM_KEYDOWN
            if w == 78
                && l & (1 << 30) == 0
                && GetKeyState(VK_CONTROL as i32) < 0
                && GetKeyState(VK_MENU as i32) >= 0 =>
        {
            collect(h, &p)
        }
        WM_KEYDOWN if w == 74 && l & (1 << 30) == 0 && GetKeyState(VK_CONTROL as i32) >= 0 => {
            join::open(h)
        }
        WM_KEYDOWN if transform::shortcut(h, &p, w, l) => {}
        WM_KEYDOWN if w == 79 && GetKeyState(VK_CONTROL as i32) >= 0 => read::begin(h, &p),
        WM_KEYDOWN if w == 69 && GetKeyState(VK_CONTROL as i32) >= 0 => edit::begin(h, &p),
        WM_KEYDOWN
            if w == VK_ESCAPE as usize
                && GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT == 0 =>
        {
            DestroyWindow(h);
        }
        WM_NCDESTROY => {
            PINS.with_borrow_mut(|m| m.remove(&h));
            return DefWindowProcW(h, msg, w, l);
        }
        _ => return DefWindowProcW(h, msg, w, l),
    }
    0
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bubble_input_and_cancel() {
        unsafe {
            let white = vec![255; 320 * 160 * 4];
            assert!(show(320, 160, white.clone(), -28000, -28000));
            let (h, p) = PINS.with_borrow(|pins| {
                let (&h, p) = pins.iter().next().unwrap();
                (h, p.clone())
            });
            SendMessageW(h, WM_KEYDOWN, 69, 0);
            SendMessageW(h, WM_KEYDOWN, 75, 0);
            for key in [VK_ESCAPE, VK_RETURN] {
                let window = h as usize;
                let writer = std::thread::spawn(move || {
                    let h = window as HWND;
                    for _ in 0..150 {
                        let edit = FindWindowExW(h, null_mut(), windows_sys::w!("EDIT"), null());
                        if !edit.is_null() {
                            SetWindowTextW(edit, windows_sys::w!("复核 12.5%"));
                            PostMessageW(edit, WM_KEYDOWN, key as usize, 0);
                            return true;
                        }
                        std::thread::sleep(std::time::Duration::from_millis(10));
                    }
                    PostMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
                    false
                });
                SendMessageW(h, WM_LBUTTONDOWN, 0, 160 | (75 << 16));
                assert!(writer.join().unwrap());
                let pixels = p
                    .draft
                    .borrow()
                    .as_ref()
                    .unwrap()
                    .preview(320, 160)
                    .into_owned();
                assert_eq!(pixels == white, key == VK_ESCAPE);
                if key == VK_RETURN {
                    assert_ne!(pixels[(70 * 320 + 160) * 4], 255);
                    edit::command(h, &p, 3);
                    assert!(
                        p.draft
                            .borrow()
                            .as_ref()
                            .unwrap()
                            .preview(320, 160)
                            .as_ref()
                            == white
                    );
                }
            }
            DestroyWindow(h);
        }
    }
    #[test]
    fn annotate_zoomed_pin() {
        unsafe {
            let white = vec![255; 64 * 48 * 4];
            assert!(show(64, 48, white.clone(), -28000, -28000));
            let h = PINS.with_borrow(|pins| *pins.keys().next().unwrap());
            let current = || PINS.with_borrow(|pins| pins[&h].clone());
            let p = current();
            scale(h, &p, -28000, -28000, 2.);
            opacity(h, &p, 153);
            p.locked.set(true);
            let before = snapshot(h, &p).unwrap();
            SendMessageW(h, WM_KEYDOWN, 69, 0);
            SendMessageW(h, WM_KEYDOWN, 81, 0);
            SendMessageW(h, WM_KEYDOWN, 68, 0);
            SendMessageW(h, WM_LBUTTONDOWN, 0, 16 | (16 << 16));
            SendMessageW(h, WM_MOUSEMOVE, 0, 96 | (80 << 16));
            let preview = || {
                p.draft
                    .borrow()
                    .as_ref()
                    .unwrap()
                    .preview(64, 48)
                    .into_owned()
            };
            let shape = preview();
            SendMessageW(h, WM_LBUTTONUP, 0, 96 | (80 << 16));
            assert!(preview() == shape);
            assert_ne!(shape[4 * (8 * 64 + 28)], 255);
            assert_eq!(shape[4 * (24 * 64 + 28)], 255);
            edit::command(h, &p, 3);
            assert!(preview() == white);
            edit::command(h, &p, 4);
            assert!(preview() == shape);
            SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
            assert!(snapshot(h, &current()).unwrap() == before);
            let draw = || {
                SendMessageW(h, WM_KEYDOWN, 69, 0);
                SendMessageW(h, WM_LBUTTONDOWN, 0, 20 | (20 << 16));
                SendMessageW(h, WM_MOUSEMOVE, 0, 70 | (20 << 16));
                SendMessageW(h, WM_LBUTTONUP, 0, 100 | (20 << 16));
                UpdateWindow(h);
            };
            draw();
            let pixels = p
                .draft
                .borrow()
                .as_ref()
                .unwrap()
                .preview(64, 48)
                .into_owned();
            assert_ne!(pixels[4 * (10 * 64 + 25)], 255);
            assert_eq!(pixels[4 * (20 * 64 + 25)], 255);
            SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
            assert!(snapshot(h, &current()).unwrap() == before);
            draw();
            edit::command(h, &p, 3);
            assert!(p.draft.borrow().as_ref().unwrap().preview(64, 48).as_ref() == white);
            edit::command(h, &p, 4);
            SendMessageW(h, WM_KEYDOWN, VK_RETURN as usize, 0);
            let after = snapshot(h, &current()).unwrap();
            assert_eq!(&before[..30], &after[..30]);
            assert!(&after[30..] == pixels);
            let updated = current();
            let Content::Image {
                width,
                height,
                bgra,
            } = updated.image.as_ref()
            else {
                panic!()
            };
            let png = crate::export::png(*width, *height, bgra).unwrap();
            assert_eq!(&png[16..24], &[0, 0, 0, 64, 0, 0, 0, 48]);
            assert!(updated.locked.get() && updated.zoom.get() == 2. && updated.alpha.get() == 153);
            DestroyWindow(h);
        }
    }
    #[test]
    #[ignore = "run on the disposable desktop via verify_panel.py"]
    fn two_visible_pins() {
        unsafe {
            let receiver = std::fs::read_to_string("ready")
                .unwrap()
                .parse::<usize>()
                .unwrap() as HWND;
            let expected_pid = std::env::var("FD_PIN_PID").unwrap().parse::<u32>().unwrap();
            let hit = |x| WindowFromPoint(POINT { x, y: 150 });
            assert_eq!(hit(200), receiver);
            assert_eq!(hit(500), receiver);
            assert!(show(200, 100, vec![255; 80000], 100, 100));
            let (a, first) = PINS.with_borrow(|m| {
                let (&h, p) = m.iter().next().unwrap();
                (h, Rc::clone(p))
            });
            assert!(show(200, 100, vec![192; 80000], 400, 100));
            let (b, second) = PINS.with_borrow(|m| {
                let (&h, p) = m.iter().find(|entry| *entry.0 != a).unwrap();
                (h, Rc::clone(p))
            });
            let bounds = |h| {
                let mut r: RECT = zeroed();
                assert_ne!(GetWindowRect(h, &mut r), 0);
                (r.left, r.top, r.right - r.left, r.bottom - r.top)
            };
            let center = (150 << 16) | 200;
            let down = (-120i16 as u16 as usize) << 16;
            unsafe extern "system" fn collect(
                _: HMONITOR,
                _: HDC,
                r: *mut RECT,
                data: isize,
            ) -> i32 {
                (*(data as *mut Vec<RECT>)).push(*r);
                1
            }
            let mut screens: Vec<RECT> = Vec::new();
            assert_ne!(
                EnumDisplayMonitors(
                    null_mut(),
                    null(),
                    Some(collect),
                    &mut screens as *mut _ as isize
                ),
                0
            );
            assert!(!screens.is_empty());
            use windows_sys::Win32::UI::HiDpi::{
                SetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
            };
            let previous = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            assert!(!previous.is_null());
            let mut physical: Vec<RECT> = Vec::new();
            assert_ne!(
                EnumDisplayMonitors(
                    null_mut(),
                    null(),
                    Some(collect),
                    &mut physical as *mut _ as isize
                ),
                0
            );
            cross_monitor_badges(&physical);
            SetThreadDpiAwarenessContext(previous);
            let xy = |x: i32, y: i32| ((y as u16 as isize) << 16) | x as u16 as isize;
            SendMessageW(a, WM_MOUSEMOVE, 0, xy(10, 70));
            let (_, icon) = badges(a, &first).next().unwrap();
            assert!(icon.right - icon.left < 2 * (icon.bottom - icon.top));
            let on_icon = xy((icon.left + icon.right) / 2, (icon.top + icon.bottom) / 2);
            SendMessageW(a, WM_MOUSEMOVE, 0, on_icon);
            let foreground = GetForegroundWindow();
            SendMessageW(a, hint::HOVER, 0, on_icon);
            let tip = hint::window();
            assert!(!tip.is_null());
            assert_ne!(IsWindowVisible(tip), 0);
            assert_eq!(GetForegroundWindow(), foreground);
            SendMessageW(a, WM_MOUSEMOVE, 0, xy(10, 70));
            assert!(hint::window().is_null() && IsWindow(tip) == 0);
            SendMessageW(a, hint::HOVER, 0, on_icon);
            assert!(hint::window().is_null(), "old hover reopened the hint");
            SendMessageW(a, WM_MOUSEMOVE, 0, on_icon);
            SendMessageW(a, hint::HOVER, 0, on_icon);
            assert!(!hint::window().is_null());
            SendMessageW(a, WM_LBUTTONDOWN, 0, on_icon);
            assert!(hint::window().is_null());
            SendMessageW(a, WM_MOUSEMOVE, 1, on_icon);
            SendMessageW(a, hint::HOVER, 1, on_icon);
            assert!(hint::window().is_null(), "pressed tool reopened the hint");
            SendMessageW(a, WM_CANCELMODE, 0, 0);
            println!("PIN PASS compact hint, no activation, leave and press cleanup");
            for screen in screens {
                let (x, y) = (screen.left + 100, screen.top + 100);
                let wheel = || SendMessageW(a, WM_MOUSEWHEEL, 120 << 16, xy(x + 100, y + 50));
                assert_ne!(
                    SetWindowPos(
                        a,
                        null_mut(),
                        x,
                        y,
                        0,
                        0,
                        SWP_NOZORDER | SWP_NOSIZE | SWP_NOACTIVATE
                    ),
                    0
                );
                SendMessageW(a, WM_LBUTTONDOWN, 0, xy(20, 20));
                assert_eq!(first.drag.get(), Some((20, 20)));
                wheel();
                assert_eq!(bounds(a), (x, y, 200, 100));
                SendMessageW(a, WM_LBUTTONUP, 0, xy(20, 20));
                wheel();
                let enlarged = (x - 15, y - 8, 230, 115);
                assert_eq!(bounds(a), enlarged);
                for key in [69, 79] {
                    SendMessageW(a, WM_KEYDOWN, key, 0);
                    SendMessageW(a, WM_LBUTTONDOWN, 0, xy(23, 23));
                    wheel();
                    assert_eq!(bounds(a), enlarged);
                    SendMessageW(a, WM_MOUSEMOVE, 0, xy(115, 69));
                    SendMessageW(a, WM_LBUTTONUP, 0, xy(115, 69));
                    if key == 69 {
                        let draft = first.draft.borrow();
                        let pixels = draft.as_ref().unwrap().preview(200, 100);
                        assert_ne!(pixels[4 * (20 * 200 + 20)], 255);
                        drop(pixels);
                        drop(draft);
                        SendMessageW(a, WM_KEYDOWN, VK_ESCAPE as usize, 0);
                    } else {
                        let (width, height, _, destination) = read::SAMPLE.take().unwrap();
                        assert_eq!((width, height), (80, 40));
                        assert_eq!(destination, read::Destination::Review);
                    }
                }
                scale(a, &first, x, y, 1.);
                println!("PIN PASS {x} {y} drag ink crop");
            }
            assert_ne!(
                SetWindowPos(
                    a,
                    null_mut(),
                    100,
                    100,
                    0,
                    0,
                    SWP_NOZORDER | SWP_NOSIZE | SWP_NOACTIVATE
                ),
                0
            );
            SendMessageW(a, WM_MOUSEWHEEL, 120 << 16, center);
            assert_eq!(bounds(a), (85, 92, 230, 115));
            first.locked.set(true);
            SendMessageW(a, WM_MOUSEWHEEL, down, center);
            SendMessageW(a, WM_LBUTTONDOWN, 0, 0);
            assert!(first.drag.get().is_none());
            assert_eq!(bounds(a), (85, 92, 230, 115));
            assert_eq!(bounds(b), (400, 100, 200, 100));
            for (h, p, x) in [(a, &first, 200), (b, &second, 500)] {
                assert_ne!(IsWindowVisible(h), 0);
                assert_eq!(hit(x), h);
                SendMessageW(h, WM_MOUSEWHEEL, down | 8, center);
                assert_eq!(p.alpha.get(), 235);
                assert_eq!(hit(x), h);
                assert!(pass_through(h, p, true));
                let target = hit(x);
                assert_eq!(target, receiver);
                let mut pid = 0;
                assert_ne!(GetWindowThreadProcessId(target, &mut pid), 0);
                assert_eq!(pid, expected_pid);
                let mut pt = POINT { x, y: 150 };
                assert_ne!(ScreenToClient(target, &mut pt), 0);
                let pos = ((pt.y << 16) | pt.x) as isize;
                SendMessageW(target, WM_LBUTTONDOWN, 1, pos);
                SendMessageW(target, WM_LBUTTONUP, 0, pos);
                if h == a {
                    assert_eq!(hit(500), b);
                }
                assert_eq!(
                    SendMessageW(h, WM_NCHITTEST, 0, center),
                    HTTRANSPARENT as isize
                );
                SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
                assert_ne!(IsWindow(h), 0);
            }
            let menu = CreatePopupMenu();
            let choices = crate::resident::populate_menu(menu, crate::startup::Login::Disabled);
            let label = |menu, index| {
                let mut buf = [0u16; 128];
                let len = GetMenuStringW(menu, index, buf.as_mut_ptr(), 128, MF_BYPOSITION);
                String::from_utf16_lossy(&buf[..len as usize])
            };
            let pos = (0..GetMenuItemCount(menu))
                .find(|&i| label(menu, i as u32) == "取消鼠标穿透")
                .unwrap();
            let sub = GetSubMenu(menu, pos);
            assert_eq!(GetMenuItemCount(sub), 2);
            assert!(label(sub, 0).contains("230 × 115    (85, 92)"));
            assert!(label(sub, 1).contains("200 × 100    (400, 100)"));
            let id = GetMenuItemID(sub, 0) as i32;
            DestroyMenu(menu);
            assert!(choices.restore(id));
            assert_eq!(hit(200), a);
            assert_eq!(hit(500), receiver);
            assert!(first.locked.get());
            let single = CreatePopupMenu();
            assert_eq!(RecoveryMenu::append(single).0.len(), 1);
            DestroyMenu(single);
            assert_eq!(first.alpha.get(), 235);
            assert_eq!(second.alpha.get(), 235);
            assert_eq!(bounds(a), (85, 92, 230, 115));
            // Simulate a detached display on the private test desktop.
            second.locked.set(true);
            assert_ne!(
                SetWindowPos(
                    b,
                    null_mut(),
                    -28000,
                    -28000,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                ),
                0
            );
            SendMessageW(b, WM_DISPLAYCHANGE, 32, 0);
            let (x, y, w, height) = bounds(b);
            let area = work_area(x, y).unwrap();
            assert!(
                x >= area.left && y >= area.top && x + w <= area.right && y + height <= area.bottom
            );
            assert_eq!((w, height), (200, 100));
            assert!(second.locked.get());
            assert_eq!(second.alpha.get(), 235);
            assert_ne!(GetWindowLongW(b, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT, 0);
            SendMessageW(a, WM_DISPLAYCHANGE, 32, 0);
            assert_eq!(bounds(a), (85, 92, 230, 115));
            assert_ne!(
                SetWindowPos(
                    b,
                    null_mut(),
                    400,
                    100,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                ),
                0
            );
            recover();
            assert_eq!(hit(200), a);
            assert_eq!(hit(500), b);
            for (h, p) in [(a, &first), (b, &second)] {
                assert!(!p.locked.get());
                assert_eq!(p.alpha.get(), 255);
                assert_eq!(GetWindowLongW(h, GWL_EXSTYLE) as u32 & PASS_MASK, 0);
            }
            SendMessageW(a, WM_LBUTTONDBLCLK, 0, (58 << 16) | 115);
            assert_eq!(bounds(a), (100, 100, 200, 100));
            for h in [a, b] {
                SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
                assert_eq!(IsWindow(h), 0);
            }
            assert!(PINS.with_borrow(|m| m.is_empty()));
            assert!(!choices.restore(id));
            let empty = CreatePopupMenu();
            assert!(RecoveryMenu::append(empty).0.is_empty());
            assert_eq!(GetMenuItemCount(empty), 0);
            DestroyMenu(empty);
        }
    }
    #[test]
    fn recover_after_display_change() {
        let area = RECT {
            left: -3072,
            top: 0,
            right: 0,
            bottom: 1824,
        };
        let rescue = |left, top, right, bottom| {
            rescue_position(
                RECT {
                    left,
                    top,
                    right,
                    bottom,
                },
                area,
            )
        };
        assert_eq!(rescue(100, 100, 300, 200), Some((-200, 100)));
        assert_eq!(rescue(-32, 100, 168, 200), None);
        assert_eq!(rescue(-1, 100, 199, 200), Some((-200, 100)));
        assert_eq!(rescue(-5, 1800, -1, 1804), None);
        assert_eq!(rescue(-200, 1824, -100, 1900), Some((-200, 1748)));
        assert_eq!(rescue(300, 2000, 4300, 6000), Some((-3072, 0)));
    }

    unsafe fn cross_monitor_badges(screens: &[RECT]) {
        let Some((left, right)) = screens.iter().find_map(|left| {
            screens
                .iter()
                .find(|right| {
                    left.right == right.left
                        && left.right - left.left >= 480
                        && right.right - right.left >= 360
                        && left.bottom.min(right.bottom) - left.top.max(right.top) >= 240
                })
                .map(|right| (left, right))
        }) else {
            return;
        };
        let seam = left.right;
        let x = seam - 480;
        let y = left.top.max(right.top) + 40;
        assert!(display(
            840,
            140,
            vec![255; 840 * 140 * 4],
            x,
            y,
            1.,
            255,
            false
        ));
        let (hwnd, pin) = PINS.with_borrow(|pins| {
            pins.iter()
                .find_map(|(&hwnd, pin)| {
                    matches!(pin.image.as_ref(), Content::Image { width: 840, .. })
                        .then(|| (hwnd, Rc::clone(pin)))
                })
                .unwrap()
        });
        let xy = |x: i32, y: i32| ((y as u16 as isize) << 16) | x as u16 as isize;
        let mut buttons = [0; 2];
        for (i, client_x) in [200, 600].into_iter().enumerate() {
            let pointer = POINT {
                x: x + client_x,
                y: y + 100,
            };
            let display = MonitorFromPoint(pointer, MONITOR_DEFAULTTONULL);
            SendMessageW(hwnd, WM_MOUSEMOVE, 0, xy(client_x, 100));
            assert_eq!(pin.hover.get(), Some(display));
            let dock = dock(hwnd, &pin);
            let (action, r) = if let Some(bar) = dock {
                bar.hit(bar.x + bar.cell / 2, bar.y + 1).unwrap()
            } else {
                badges(hwnd, &pin).next().unwrap()
            };
            assert_eq!(
                action,
                if dock.is_some() {
                    Quick::Dock(0)
                } else {
                    Quick::CopyText
                }
            );
            assert_eq!(
                r.bottom - r.top,
                if dock.is_some() { 30 } else { 28 } * badge_dpi(display, 96) / 96
            );
            assert!(if i == 0 {
                r.right <= 480
            } else {
                r.left >= 480
            });
            buttons[i] = xy((r.left + r.right) / 2, (r.top + r.bottom) / 2);
            SendMessageW(hwnd, WM_LBUTTONDOWN, 0, buttons[i]);
            SendMessageW(hwnd, WM_LBUTTONUP, 0, buttons[i]);
            if dock.is_some() {
                assert!(pin.draft.borrow().is_some());
                SendMessageW(hwnd, WM_KEYDOWN, VK_ESCAPE as usize, 0);
            } else {
                assert_eq!(read::SAMPLE.take().unwrap().3, read::Destination::Clipboard);
            }
        }
        SendMessageW(hwnd, WM_LBUTTONDOWN, 0, buttons[1]);
        SendMessageW(hwnd, WM_MOUSEMOVE, 1, buttons[0]);
        SendMessageW(hwnd, WM_LBUTTONUP, 0, buttons[0]);
        assert!(read::SAMPLE.take().is_none());
        assert!(pin.draft.borrow().is_none());
        DestroyWindow(hwnd);
        println!("PIN PASS hover tools and matching hit targets across adjacent displays");
    }

    #[test]
    fn layered_pin_lock_pass_and_restore() {
        unsafe {
            assert!(show(16, 16, vec![255; 16 * 16 * 4], -28000, -28000));
            let (h, p) = PINS.with_borrow(|pins| {
                let (&hwnd, pin) = pins.iter().next().unwrap();
                (hwnd, Rc::clone(pin))
            });
            p.locked.set(true);
            let initial = crate::language::english();
            for en in [false, true, false] {
                crate::language::test_english(en);
                let m = CreatePopupMenu();
                assert!(!m.is_null());
                fill_menu(m, &p);
                for (id, zh, english) in [
                    (6, "锁定位置和尺寸", "Lock position and size"),
                    (
                        18,
                        "收藏整张贴图到思源…\tCtrl+N",
                        "Save entire image to SiYuan…\tCtrl+N",
                    ),
                    (9, "继续批注…\tE", "Annotate…\tE"),
                ] {
                    let mut buf = [0u16; 128];
                    let n = GetMenuStringW(m, id, buf.as_mut_ptr(), 128, MF_BYCOMMAND);
                    assert_eq!(
                        String::from_utf16_lossy(&buf[..n as usize]),
                        if en { english } else { zh }
                    );
                }
                assert_eq!(GetMenuState(m, 6, MF_BYCOMMAND) & MF_CHECKED, MF_CHECKED);
                assert_eq!(GetMenuState(m, 17, MF_BYCOMMAND) & MF_GRAYED, MF_GRAYED);
                DestroyMenu(m);
            }
            crate::language::test_english(initial);
            scale(h, &p, -28000, -28000, 2.);
            assert_eq!(p.zoom.get(), 1.);
            SendMessageW(h, WM_LBUTTONDOWN, 0, 0);
            assert!(p.drag.get().is_none());
            opacity(h, &p, 153);
            assert_eq!(p.alpha.get(), 153);
            assert!(pass_through(h, &p, true));
            assert_eq!(SendMessageW(h, WM_NCHITTEST, 0, 0), HTTRANSPARENT as isize);
            recover();
            assert_eq!(p.alpha.get(), 255);
            assert!(!p.locked.get());
            let styles = GetWindowLongW(h, GWL_EXSTYLE) as u32;
            assert_eq!(styles & PASS_MASK, 0);
            assert_ne!(styles & WS_EX_LAYERED, 0);
            scale(h, &p, -28000, -28000, 2.);
            assert_eq!(p.zoom.get(), 2.);
            DestroyWindow(h);
        }
    }
    #[test]
    fn long_image_full_resolution_edit() {
        long_image_fixture(false);
    }
    #[test]
    #[ignore = "run only in disposable package via verify_pin_collection.py"]
    fn pin_collection_pipe() {
        long_image_fixture(true);
    }
    fn long_image_fixture(pipe: bool) {
        unsafe {
            let r = RECT {
                left: -28000,
                top: -28000,
                right: -27000,
                bottom: -27200,
            };
            let mut pixels: Vec<u8> = (0..400 * 3200)
                .flat_map(|i| [i as u8, 20, 80, 255])
                .collect();
            let ptr = pixels.as_ptr();
            assert!(!fitted_image(400, 3201, &mut pixels, -27200, -27300, r));
            assert_eq!(pixels.len(), 400 * 3200 * 4);
            assert!(fitted_image(400, 3200, &mut pixels, -27200, -27300, r));
            assert!(pixels.is_empty());
            let h = PINS.with_borrow(|pins| *pins.keys().next().unwrap());
            let current = || PINS.with_borrow(|pins| pins[&h].clone());
            let pin = current();
            let Content::Image { bgra, .. } = pin.image.as_ref() else {
                panic!()
            };
            assert_eq!(ptr, bgra.as_ptr());
            let mut rect = zeroed();
            assert_ne!(GetWindowRect(h, &mut rect), 0);
            assert_eq!((rect.right - rect.left, rect.bottom - rect.top), (100, 800));
            assert_eq!(rect.top, r.top);
            edit::begin(h, &pin);
            assert!(collection_image(&pin).is_none());
            edit::command(h, &pin, 29);
            SendMessageW(h, WM_LBUTTONDOWN, 0, 12 | (680 << 16));
            SendMessageW(h, WM_MOUSEMOVE, 0, 75 | (730 << 16));
            SendMessageW(h, WM_LBUTTONUP, 0, 75 | (730 << 16));
            SendMessageW(h, WM_KEYDOWN, VK_RETURN as usize, 0);
            let edited = current();
            let ready = collection_image(&edited).unwrap();
            assert!(Arc::ptr_eq(&ready, &edited.image));
            assert!(!Arc::ptr_eq(&ready, &pin.image));
            let Content::Image {
                width,
                height,
                bgra: result,
            } = edited.image.as_ref()
            else {
                panic!()
            };
            assert_eq!((*width, *height), (400, 3200));
            let row = 400 * 4;
            assert!(bgra[..2600 * row] == result[..2600 * row]);
            assert!(bgra[2750 * row..2850 * row] != result[2750 * row..2850 * row]);
            assert!(bgra[3000 * row..] == result[3000 * row..]);
            if pipe {
                let path = std::env::current_exe()
                    .unwrap()
                    .parent()
                    .unwrap()
                    .to_owned();
                assert!(path.join("pin-test.marker").exists());
                std::fs::write(
                    path.join("expected.png"),
                    crate::export::png(*width, *height, result).unwrap(),
                )
                .unwrap();
                opacity(h, &edited, 102);
                let mut old = [0u8; 256];
                assert_ne!(GetKeyboardState(old.as_mut_ptr()), 0);
                let mut keys = old;
                keys[VK_CONTROL as usize] = 128;
                keys[VK_MENU as usize] = 0;
                assert_ne!(SetKeyboardState(keys.as_ptr()), 0);
                SendMessageW(h, WM_KEYDOWN, 78, 0);
                SetKeyboardState(old.as_ptr());
                let start = std::time::Instant::now();
                while !path.join("finished").exists() && start.elapsed().as_secs() < 40 {
                    std::thread::sleep(std::time::Duration::from_millis(100));
                }
                assert!(path.join("finished").exists());
                assert_ne!(IsWindow(h), 0);
            }
            DestroyWindow(h);
        }
    }
    #[test]
    fn zoom_anchor_on_negative_monitor() {
        assert_eq!(anchor(-1600, -1500, 400, 800), -1700);
        assert_eq!(anchor(-1700, -1500, 800, 400), -1600);
    }
    #[test]
    fn moved_monitor_snapshot() {
        let r = RECT {
            left: -1600,
            top: 0,
            right: 0,
            bottom: 900,
        };
        assert_eq!(fit(r, 2200, 1100, 400, 200, 1.5), (-600, 600, 1.5));
        assert_eq!(fit(r, -1800, -100, 3200, 1800, 1.), (-1600, 0, 0.5));
        unsafe {
            assert!(show(4, 3, vec![127; 48], -26000, -27000));
            let (h, p) = PINS.with_borrow(|pins| {
                let (&hwnd, pin) = pins.iter().next().unwrap();
                (hwnd, Rc::clone(pin))
            });
            opacity(h, &p, 153);
            scale(h, &p, -26000, -27000, 2.);
            p.locked.set(true);
            let data = snapshot(h, &p).unwrap();
            DestroyWindow(h);
            assert!(!restore_snapshot(data[..31].to_vec()));
            assert!(restore_snapshot(data));
            let (h, copy) = PINS.with_borrow(|pins| {
                let (&hwnd, pin) = pins.iter().next().unwrap();
                (hwnd, Rc::clone(pin))
            });
            assert_eq!(copy.image, p.image);
            assert_eq!(copy.zoom.get(), 2.);
            assert_eq!(copy.alpha.get(), 153);
            assert!(copy.locked.get());
            assert!(!MonitorFromWindow(h, MONITOR_DEFAULTTONULL).is_null());
            DestroyWindow(h);
        }
    }
    #[test]
    fn bmp_retains_top_down_pixels() {
        let pixels = [0, 0, 255, 255, 255, 0, 0, 255];
        let mut bytes = Vec::new();
        bmp(&mut bytes, 1, 2, &pixels).unwrap();
        assert_eq!(bytes.len(), 62);
        assert_eq!(&bytes[22..26], &(-2i32).to_le_bytes());
        assert_eq!(&bytes[54..], &pixels);
    }
}
