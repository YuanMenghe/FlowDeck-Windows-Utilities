#![windows_subsystem = "windows"]
use std::{
    cell::{Cell, RefCell},
    mem::{size_of, zeroed},
    ptr::{null, null_mut},
};
use windows_sys::Win32::{
    Foundation::*,
    Graphics::Gdi::*,
    System::{DataExchange::*, LibraryLoader::*},
    UI::{Input::KeyboardAndMouse::*, Shell::*, WindowsAndMessaging::*},
};
mod actions;
mod ai_cache;
mod audio_tray;
mod auto_pin;
mod awake;
mod capture;
mod deskpin;
mod export;
mod gif_clip;
mod hotkeys;
mod ink;
mod language;
mod layout;
mod motion;
mod native;
mod notes;
mod ocr;
mod pin;
mod pin_rules;
mod popup;
mod resident;
mod snap;
mod startup;
#[cfg(feature = "slint-ui")]
mod theme;
mod toolbar;
mod tray_recovery;
mod updates;

fn capture_blocks(msg: u32, key: usize) -> bool {
    if !matches!(msg, TOGGLE | TRAY | WM_HOTKEY) {
        return false;
    }
    if CAPTURE_TIMER.get() != 0 {
        return true;
    }
    // Ctrl+Alt+N collects the current annotated selection.
    capture::overlay_visible() && !(msg == WM_HOTKEY && matches!(key, 4 | 6 | 7))
}

unsafe fn request_capture(h: HWND, pin: bool) {
    if motion::active() || CAPTURE_TIMER.get() != 0 || capture::has_pending_edits() {
        return;
    }
    let timer = if pin { 72 } else { 71 };
    CAPTURE_TIMER.set(timer);
    capture::cancel();
    ShowWindow(h, SW_HIDE);
    if SetTimer(h, timer, 130, None) == 0 {
        CAPTURE_TIMER.set(0);
        resident::paste_notice(h, "无法启动截图计时器，请重试");
    }
}
unsafe fn finish_capture(
    owner: HWND,
    w: u32,
    h: u32,
    bgra: Vec<u8>,
    x: i32,
    y: i32,
    sticky: bool,
) -> bool {
    if sticky {
        return pin::show(w, h, bgra, x, y);
    }
    let image = store::Content::Image {
        width: w,
        height: h,
        bgra,
    };
    match clipio::write(owner, &image) {
        Ok(()) => {
            history::record_own(owner, image);
            true
        }
        Err(_) => false,
    }
}
mod bench;
mod clipio;
#[cfg(feature = "d2d")]
mod d2d;
#[cfg(feature = "slint-ui")]
mod dwrite;
mod history;
#[cfg(any(feature = "d2d", feature = "slint-ui"))]
mod icons;
#[allow(dead_code)]
mod paint;
#[cfg(test)]
mod panel_fixture;
mod search;
mod store;
mod suggest;
#[cfg(feature = "slint-ui")]
mod slint_ui {
    include!(concat!(env!("OUT_DIR"), "/ui.rs"));
}
mod view;
use actions::LABELS;
mod folder_tree;
mod page_memory;
mod rename_inventory;
use paint::{H, W};
use windows_sys::Win32::UI::HiDpi::*;
const TOGGLE: u32 = WM_APP + 1;
const TRAY: u32 = WM_APP + 2;
const OUTSIDE_CLICK: u32 = WM_APP + 3;
const NIN_KEYSELECT: u32 = NIN_SELECT + 1;
const RESTORE_IMAGE: u32 = WM_APP + 29;
const MOUSE_CHECK: usize = 0x4d43;
thread_local! {
 static WIN:Cell<HWND>=const{Cell::new(null_mut())};
 static CAPTURE_TIMER:Cell<usize>=const{Cell::new(0)};
 static DOWN:Cell<bool>=const{Cell::new(false)};
 static MIDDLE_PAUSED:Cell<bool>=const{Cell::new(false)};
 static MOUSE_SEEN:Cell<bool>=const{Cell::new(false)};
 static PANEL_OPENING:Cell<usize>=const{Cell::new(0)};
 static WHEEL_REMAINDER:Cell<i32>=const{Cell::new(0)};
 static HISTORY_DOUBLE:Cell<bool>=const{Cell::new(false)};
 static STATE:RefCell<State>=RefCell::new(State{hover:-1,..Default::default()});
}
#[derive(Default)]
struct State {
    page_key: Option<String>,
    page: usize,
    hover: i32,
    hook: HHOOK,
    mouse_health: MouseHealth,
    clip: bool,
    count: u32,
    target: HWND,
    target_pid: u32,
    shell_view: usize,
    pins: Vec<HWND>,
    notice: &'static str,
}
fn main() {
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--apply-update")) {
        std::process::exit(updates::worker());
    }
    if startup::admin::configure_worker() {
        return;
    }
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--rename-inventory")) {
        std::process::exit(rename_inventory::worker());
    }
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--folder-tree")) {
        std::process::exit(folder_tree::worker())
    }
    if let Some(mode @ ("--history-export" | "--history-restore")) =
        std::env::args().nth(1).as_deref()
    {
        std::process::exit(store::transfer(mode == "--history-export"));
    }
    // Transfer workers, snapshots and benchmarks do not own a tray icon.
    let _instance = if std::env::args_os().len() == 1 {
        match startup::instance(r"Local\FlowDeck.Tray") {
            Ok(Some(guard)) => {
                if startup::admin::needs_elevation() {
                    drop(guard);
                    startup::admin::launch();
                    return;
                }
                Some(guard)
            }
            Ok(None) => return,
            Err(()) => unsafe {
                // A higher-integrity tray can deny access to its mutex.
                if !FindWindowW(windows_sys::w!("FlowDeckRustLab"), null()).is_null() {
                    return;
                }
                MessageBoxW(
                    null_mut(),
                    windows_sys::w!("无法检查已有实例，请确认登录会话与权限。"),
                    windows_sys::w!("FlowDeck"),
                    MB_ICONWARNING,
                );
                return;
            },
        }
    } else {
        None
    };
    unsafe { start() }
}

#[derive(Default)]
struct MouseHealth {
    point: Option<(i32, i32)>,
    missed: bool,
    cooldown: u8,
}
impl MouseHealth {
    fn due(&mut self, point: (i32, i32), seen: bool, missing: bool) -> bool {
        let moved = self.point.replace(point).is_some_and(|old| old != point);
        self.cooldown = self.cooldown.saturating_sub(1);
        let suspect = moved && !seen;
        let repair = missing || (suspect && self.missed);
        self.missed = suspect;
        if repair && self.cooldown == 0 {
            self.cooldown = 12;
            self.missed = false;
            return true;
        }
        false
    }
}

unsafe fn check_mouse(s: &mut State, point: (i32, i32), held: bool) {
    let seen = MOUSE_SEEN.replace(false);
    if MIDDLE_PAUSED.get() || held {
        s.mouse_health.point = None;
        s.mouse_health.missed = false;
        return;
    }
    if !s.mouse_health.due(point, seen, s.hook.is_null()) {
        return;
    }
    // Never drop a potentially working hook on a failed repair.
    let new = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse), GetModuleHandleW(null()), 0);
    if !new.is_null() {
        release_mouse_hook(s);
        s.hook = new;
        if s.notice == "中键注册失败" {
            s.notice = "";
        }
    }
}

#[test]
fn mouse_health_requires_two_unobserved_moves() {
    let mut health = MouseHealth::default();
    for i in 0..50 {
        assert!(!health.due((i, 0), true, false));
    }
    for _ in 0..50 {
        assert!(!health.due((49, 0), false, false));
    }
    assert!(!health.due((50, 0), false, false));
    assert!(!health.due((51, 0), true, false));
    assert!(!health.due((52, 0), false, false));
    assert!(health.due((53, 0), false, false));
    for i in 1..12 {
        assert!(!health.due((53 + i, 0), false, false));
    }
    assert!(health.due((65, 0), false, false));
    assert!(MouseHealth::default().due((0, 0), false, true));
}
fn middle_enabled(s: &State) -> bool {
    !s.hook.is_null() && !MIDDLE_PAUSED.get()
}

unsafe fn release_mouse_hook(s: &mut State) {
    let old = std::mem::replace(&mut s.hook, null_mut());
    if !old.is_null() {
        UnhookWindowsHookEx(old);
    }
    DOWN.set(false);
}

unsafe fn toggle_middle(s: &mut State) {
    s.mouse_health = MouseHealth::default();
    MOUSE_SEEN.set(false);
    if middle_enabled(s) {
        // Left/right clicks still preserve the pre-tray paste target.
        MIDDLE_PAUSED.set(true);
        return;
    }
    // Windows may have removed a slow low-level hook without notification.
    // A non-null handle alone is insufficient when resuming from the tray.
    let pending_release = DOWN.get();
    release_mouse_hook(s);
    s.hook = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse), GetModuleHandleW(null()), 0);
    MIDDLE_PAUSED.set(false);
    if s.hook.is_null() {
        s.notice = "中键注册失败";
    } else {
        DOWN.set(pending_release && GetAsyncKeyState(VK_MBUTTON as i32) < 0);
        if s.notice == "中键注册失败" {
            s.notice = "";
        }
    }
}

unsafe fn dismiss_on_outside_press(h: HWND, point: POINT) {
    if h.is_null() || history::active() || native::modal() || IsWindowVisible(h) == 0 {
        return;
    }
    let mut bounds = zeroed();
    if GetWindowRect(h, &mut bounds) != 0
        && !((bounds.left..bounds.right).contains(&point.x)
            && (bounds.top..bounds.bottom).contains(&point.y))
    {
        PostMessageW(h, OUTSIDE_CLICK, PANEL_OPENING.get(), 0);
    }
}

unsafe extern "system" fn mouse(n: i32, w: usize, l: isize) -> isize {
    if n >= 0 {
        MOUSE_SEEN.set(true);
        if matches!(w as u32, WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_XBUTTONDOWN) && l != 0 {
            let point = (*(l as *const MSLLHOOKSTRUCT)).pt;
            if w as u32 != WM_XBUTTONDOWN {
                motion::mouse_down(point);
                resident::remember(resident::tray_surface(point));
            }
            dismiss_on_outside_press(WIN.get(), point);
        }
        if w as u32 == WM_MBUTTONDOWN
            && !MIDDLE_PAUSED.get()
            && l != 0
            && GetAsyncKeyState(VK_SHIFT as i32) >= 0
        {
            let pt = (*(l as *const MSLLHOOKSTRUCT)).pt;
            if !WIN.get().is_null()
                && PostMessageW(WIN.get(), TOGGLE, pt.x as usize, pt.y as isize) != 0
            {
                DOWN.set(true);
                return 1;
            }
        }
        // Swallow only the matching release, even if paused during the press.
        if w as u32 == WM_MBUTTONUP && DOWN.replace(false) {
            return 1;
        }
    }
    CallNextHookEx(null_mut(), n, w, l)
}
unsafe fn tray(h: HWND, op: u32) -> bool {
    tray_icon(h, op, true)
}
unsafe fn tray_icon(h: HWND, op: u32, interactive: bool) -> bool {
    let mut d: NOTIFYICONDATAW = zeroed();
    d.cbSize = size_of::<NOTIFYICONDATAW>() as u32;
    d.hWnd = h;
    d.uID = 1;
    d.uFlags = NIF_ICON | NIF_TIP | if interactive { NIF_MESSAGE } else { 0 };
    d.uCallbackMessage = TRAY;
    d.hIcon = resident::icon();
    for (a, b) in d.szTip.iter_mut().zip(
        if interactive {
            language::text(
                "FlowDeck · 左键剪贴板 · 中键动作盘 · 右键设置快捷键",
                "FlowDeck · Left: clipboard · Middle: actions · Right: settings",
            )
        } else {
            "FlowDeck · 空闲占用测试"
        }
        .encode_utf16(),
    ) {
        *a = b;
    }
    notify_icon(op, &mut d)
}

// Keep these IDs across releases. The numeric ID still identifies callbacks.
const TRAY_GUIDS: [windows_sys::core::GUID; 2] = [
    windows_sys::core::GUID::from_u128(0x1175e817_1f49_42dd_ab14_58b3fd57316e),
    windows_sys::core::GUID::from_u128(0x46af0b7e_1cd2_48ed_93d6_77cd639aa993),
];
thread_local! {
    static TRAY_IDENTITIES: [Cell<Option<bool>>; 2] = const { [Cell::new(None), Cell::new(None)] };
}

fn send_tray(
    op: u32,
    data: &mut NOTIFYICONDATAW,
    identity: &Cell<Option<bool>>,
    mut send: impl FnMut(&NOTIFYICONDATAW) -> bool,
) -> bool {
    let Some(guid) = TRAY_GUIDS.get(data.uID.wrapping_sub(1) as usize) else {
        return false;
    };
    if identity.get() != Some(false) {
        data.guidItem = *guid;
        data.uFlags |= NIF_GUID;
    }
    if !send(data) {
        // Windows can reject an unsigned portable copy at a different path.
        // Never switch identity during a modify, delete or Explorer restart.
        if op != NIM_ADD
            || identity.get().is_some()
            || (data.uID == 1 && tray_recovery::prefer_guid())
        {
            return false;
        }
        data.uFlags &= !NIF_GUID;
        data.guidItem = windows_sys::core::GUID::from_u128(0);
        if !send(data) {
            return false;
        }
    }
    if op == NIM_ADD {
        identity.set(Some(data.uFlags & NIF_GUID != 0));
    }
    true
}

unsafe fn notify_icon(op: u32, data: &mut NOTIFYICONDATAW) -> bool {
    if data.uFlags & NIF_TIP != 0 {
        data.uFlags |= NIF_SHOWTIP;
    }
    // Benchmark and worker processes must not claim a real tray identity.
    let ok = if std::env::args_os().len() != 1 || cfg!(test) {
        Shell_NotifyIconW(op, data) != 0
    } else {
        TRAY_IDENTITIES.with(|ids| {
            ids.get(data.uID.wrapping_sub(1) as usize)
                .is_some_and(|id| send_tray(op, data, id, |icon| Shell_NotifyIconW(op, icon) != 0))
        })
    };
    if !ok {
        return false;
    }
    if op == NIM_ADD && data.uFlags & NIF_MESSAGE != 0 {
        data.Anonymous.uVersion = NOTIFYICON_VERSION_4;
        // Older shells may reject the version change yet accept NIM_ADD.
        Shell_NotifyIconW(NIM_SETVERSION, data);
    }
    true
}

#[test]
fn tray_identity_survives_updates_and_explorer_restart() {
    assert_ne!(TRAY_GUIDS[0].data1, TRAY_GUIDS[1].data1);
    for uid in [1, 2] {
        let identity = Cell::new(None);
        for op in [NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_ADD] {
            let mut data: NOTIFYICONDATAW = unsafe { zeroed() };
            data.uID = uid;
            data.uFlags = NIF_INFO;
            assert!(send_tray(op, &mut data, &identity, |icon| {
                let guid = icon.guidItem;
                icon.uFlags == NIF_INFO | NIF_GUID
                    && guid.data1 == TRAY_GUIDS[uid as usize - 1].data1
            }));
        }
        let mut calls = 0;
        let mut data: NOTIFYICONDATAW = unsafe { zeroed() };
        data.uID = uid;
        assert!(!send_tray(NIM_ADD, &mut data, &identity, |_| {
            calls += 1;
            false
        }));
        assert_eq!(calls, 1);
    }
}

#[test]
fn portable_fallback_keeps_the_same_identity() {
    let id = Cell::new(None);
    for op in [NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_ADD] {
        let mut data: NOTIFYICONDATAW = unsafe { zeroed() };
        data.uID = 2;
        let mut calls = 0;
        let first = id.get().is_none();
        assert!(send_tray(op, &mut data, &id, |d| {
            calls += 1;
            d.uFlags & NIF_GUID == 0
        }));
        assert_eq!(calls, if first { 2 } else { 1 });
    }
}

#[derive(Debug, PartialEq, Eq)]
enum TrayGesture {
    Activate,
    Menu,
    Other,
}

fn tray_gesture(icon: u16, w: usize, l: isize) -> Option<TrayGesture> {
    let event = l as u16 as u32;
    let id = (l as u32 >> 16) as u16;
    let gesture = match (id, event) {
        (0, _) if w != usize::from(icon) => return None,
        (0, WM_LBUTTONUP) => TrayGesture::Activate,
        (0, WM_RBUTTONUP) => TrayGesture::Menu,
        (0, _) => TrayGesture::Other,
        _ if id != icon => return None,
        (_, NIN_SELECT | NIN_KEYSELECT) => TrayGesture::Activate,
        (_, WM_CONTEXTMENU) => TrayGesture::Menu,
        // Version 4 also emits mouse button messages for the same action.
        _ => TrayGesture::Other,
    };
    Some(gesture)
}

#[test]
fn tray_protocol_activates_once_and_checks_icon() {
    use TrayGesture::*;
    let event = |id: u32, event: u32| ((id << 16) | event) as isize;
    assert_eq!(tray_gesture(1, 1, WM_LBUTTONUP as isize), Some(Activate));
    assert_eq!(tray_gesture(1, 1, WM_RBUTTONUP as isize), Some(Menu));
    assert_eq!(tray_gesture(1, 0, event(1, WM_LBUTTONUP)), Some(Other));
    assert_eq!(tray_gesture(1, 0, event(1, NIN_SELECT)), Some(Activate));
    assert_eq!(tray_gesture(1, 0, event(1, NIN_KEYSELECT)), Some(Activate));
    assert_eq!(tray_gesture(1, 0, event(1, WM_CONTEXTMENU)), Some(Menu));
    assert_eq!(tray_gesture(2, 1, WM_LBUTTONUP as isize), None);
    assert_eq!(tray_gesture(2, 0, event(1, NIN_SELECT)), None);
}
unsafe fn toggle(h: HWND) {
    toggle_for(h, GetForegroundWindow())
}
unsafe fn toggle_for(h: HWND, t: HWND) {
    let mut p = zeroed();
    GetCursorPos(&mut p);
    toggle_at(h, t, p)
}
unsafe fn middle_target(point: POINT) -> HWND {
    #[cfg(test)]
    if !panel_fixture::BROWSER.get().is_null() {
        return panel_fixture::BROWSER.get();
    }
    let target = GetAncestor(WindowFromPoint(point), GA_ROOT);
    if resident::shell(target) {
        GetForegroundWindow()
    } else {
        target
    }
}
unsafe fn toggle_at(h: HWND, t: HWND, p: POINT) {
    #[cfg(feature = "slint-ui")]
    if layout::refresh() {
        slint_ui::reload();
    }
    if motion::active() {
        return;
    }
    // History and the action panel share one HWND. When the overlay owns
    // focus, carry over the original application, never the overlay itself.
    let original =
        (history::active() && t == h).then(|| STATE.with_borrow(|s| (s.target, s.target_pid)));
    if history::active() {
        history::hide();
        search::clear(h);
        ShowWindow(h, SW_HIDE);
    }
    if IsWindowVisible(h) != 0 {
        ShowWindow(h, SW_HIDE);
        return;
    }
    let t = match original {
        Some((target, pid))
            if history::same_target(h, target, pid)
                && IsWindowVisible(target) != 0
                && IsIconic(target) == 0 =>
        {
            target
        }
        Some(_) => null_mut(),
        None => t,
    };
    let scene = actions::context(t);
    let shell_view = if scene == 1 { notes::view_id(t) } else { 0 };
    let (saved, key) = layout::window_page(page_memory::key(t), t);
    let mut pid = 0;
    GetWindowThreadProcessId(t, &mut pid);
    STATE.with_borrow_mut(|s| {
        s.target = t;
        s.shell_view = shell_view;
        s.page = layout::resolve(saved.as_deref());
        s.page_key = key;
        s.target_pid = pid;
        s.hover = -1;
    });
    let selected = resident::panel_origin(t, pid, scene != 1);
    notes::refresh_feishu(h);
    PANEL_OPENING.set(PANEL_OPENING.get().wrapping_add(1));
    popup::show(h, p, false);
    suggest::start(h, t, shell_view);
    suggest::text::offer(selected);
    InvalidateRect(h, null(), 0);
}
unsafe fn click(h: HWND, i: i32) {
    if matches!(i, 52 | 53) {
        let n = if i == 52 {
            -1
        } else {
            -2 - STATE.with_borrow(|s| s.page as i32)
        };
        ShowWindow(h, SW_HIDE);
        notes::launch(&format!("layout={n}"), None);
        return;
    }
    if (50..=51).contains(&i) {
        search::clear(h);
    }
    match i {
        0..=27 | 54 => {
            let Some(chosen) = (if i == 54 {
                let page = STATE.with_borrow(|s| s.page);
                match suggest::shortcut(page) {
                    Some(suggest::Shortcut::Action(name)) => Some(name),
                    Some(suggest::Shortcut::Page(page)) => {
                        select_page(page);
                        InvalidateRect(h, null(), 0);
                        return;
                    }
                    None => None,
                }
            } else {
                STATE.with_borrow(|s| search::item(s.page, i as usize))
            }) else {
                return;
            };
            if chosen == "置顶窗口" {
                deskpin::choose(h);
                return;
            }
            if chosen == "防休眠" {
                awake::menu(h);
                return;
            }
            if chosen == "录音" {
                ShowWindow(h, SW_HIDE);
                audio_tray::toggle(h);
                return;
            }
            if chosen == "思源笔记" {
                notes::menu(h);
                return;
            }
            if chosen == "AI 文档翻译" && notes::selection_menu(h) {
                return;
            }
            if let Some(mode) = match chosen {
                "批量重命名" => Some("rename"),
                "文件夹预览" => Some("tree"),
                "飞书消息切换" => Some("feishu"),
                "虚拟副屏" => Some("display"),
                "文档转换" => Some("convert"),
                "AI 文档翻译" => Some("translate"),
                _ => None,
            } {
                ShowWindow(h, SW_HIDE);
                notes::launch(mode, None);
                return;
            }
            if matches!(chosen, "显隐扩展名" | "Everything" | "PDF 工具") {
                native::run(h, chosen);
                return;
            }
            let (label, t, mut pins) =
                STATE.with_borrow_mut(|s| (chosen, s.target, std::mem::take(&mut s.pins)));
            ShowWindow(h, SW_HIDE);
            let ok = actions::run(label, t, &mut pins);
            STATE.with_borrow_mut(|s| {
                s.pins = pins;
                s.notice = if ok {
                    ""
                } else {
                    if label.starts_with('@') {
                        "打开失败，请右键重新指定目标"
                    } else {
                        "动作失败，请检查目标窗口和权限"
                    }
                }
            });
            if !ok {
                toggle(h)
            }
        }
        50..=51 => {
            let n = layout::count();
            if n > 2 {
                turn(if i == 50 { n - 1 } else { 1 })
            } else {
                select_page((i as usize - 50).min(n - 1))
            }
        }
        30 => STATE.with_borrow_mut(|s| toggle_middle(s)),
        41 => STATE.with_borrow_mut(|s| {
            if (if s.clip {
                RemoveClipboardFormatListener(h)
            } else {
                AddClipboardFormatListener(h)
            }) != 0
            {
                s.clip = !s.clip;
                if std::env::args_os().len() == 1 && !cfg!(test) {
                    resident::remember_clip(s.clip);
                }
            } else {
                s.notice = "剪贴板监听切换失败"
            }
        }),
        32 => {
            ShowWindow(h, SW_HIDE);
            return;
        }
        _ => return,
    }
    InvalidateRect(h, null(), 0);
}
fn turn(delta: usize) {
    if search::active() {
        return;
    }
    select_page(STATE.with_borrow(|s| (s.page + delta) % layout::count()));
}
fn select_page(page: usize) {
    let key = STATE.with_borrow_mut(|s| {
        s.page = page;
        s.hover = -1;
        s.page_key.clone()
    });
    if let Some(key) = key {
        page_memory::remember(&key, &layout::page(page).0);
    }
}
unsafe extern "system" fn proc(h: HWND, msg: u32, w: usize, l: isize) -> isize {
    if msg == updates::FINISHED {
        updates::finish(h);
        return 0;
    }
    #[cfg(feature = "slint-ui")]
    match msg {
        WM_SETTINGCHANGE | WM_THEMECHANGED => theme::refresh(h),
        WM_CTLCOLOREDIT if theme::dark() => return theme::edit(w as HDC),
        WM_CTLCOLORSTATIC if theme::dark() && l != 0 && l as HWND == history::hover::edit() => {
            return theme::edit(w as HDC);
        }
        _ => {}
    }
    if resident::recreated(msg) {
        tray_recovery::begin(h);
        return 0;
    }
    if msg == WM_TIMER && w == tray_recovery::TIMER {
        tray_recovery::tick(h);
        return 0;
    }
    if audio_tray::handle(h, msg, w, l) {
        return 0;
    }
    if (native::modal() || history::rich_editor::active())
        && matches!(msg, WM_HOTKEY | TOGGLE | TRAY | WM_ACTIVATE)
    {
        return 0;
    }
    let w = if msg == WM_HOTKEY {
        hotkeys::dispatch(w)
    } else {
        w
    };
    // The panel must stay hidden until the screen has been captured.
    // Opening it over the overlay can also dismiss an unfinished selection.
    if capture_blocks(msg, w) {
        return 0;
    }
    match msg {
        history::PREVIEW_READY => history::preview_ready(h),
        #[cfg(any(feature = "slint-ui", feature = "d2d"))]
        history::word_paste::FAILED => history::word_paste_failed(h, w as u32),
        auto_pin::WAKE => auto_pin::activate(h),
        suggest::READY => suggest::accept(h, w, l as usize),
        auto_pin::RELOAD => {
            auto_pin::reconcile(h);
        }
        RESTORE_IMAGE => notes::receive_pin(h),
        ocr::READY => {
            ocr::result(h);
            return 0;
        }
        WM_TIMER if w == MOUSE_CHECK => {
            let mut pt = zeroed();
            if GetCursorPos(&mut pt) != 0 {
                let held = GetAsyncKeyState(VK_MBUTTON as i32) < 0;
                // A nested message loop can run during another UI operation.
                // Skip a busy tick instead of re-entering the mutable state.
                STATE.with(|state| {
                    if let Ok(mut s) = state.try_borrow_mut() {
                        check_mouse(&mut s, (pt.x, pt.y), held);
                    }
                });
            }
            return 0;
        }
        WM_TIMER if w == hotkeys::PRIMARY_RETRY => {
            hotkeys::recover_primary(h);
            return 0;
        }
        WM_TIMER if w == deskpin::TIMER => {
            deskpin::sync(h);
            return 0;
        }
        WM_TIMER if matches!(w, 71 | 72) => {
            if CAPTURE_TIMER.get() != w {
                return 0;
            }
            KillTimer(h, w);
            let started = capture::start(h, w == 72);
            CAPTURE_TIMER.set(0);
            if !started {
                STATE.with_borrow_mut(|s| s.notice = "截图启动失败，请检查显示器和权限");
                if IsWindowVisible(h) == 0 {
                    toggle(h)
                }
            }
        }
        WM_TIMER if history::timer(h, w) => {}
        WM_TIMER if notes::feishu_timer(h, w) => {}
        // Windows sends DOWN, UP, DBLCLK, UP. The final release must not
        // trigger a second button action on the newly selected history row.
        WM_LBUTTONDOWN if history::active() => {
            HISTORY_DOUBLE.set(false);
            history::pointer_down(h, l);
        }
        WM_LBUTTONUP if HISTORY_DOUBLE.replace(false) => return 0,
        WM_LBUTTONDBLCLK if history::active() => {
            HISTORY_DOUBLE.set(true);
            history::pointer(h, l, true);
        }
        WM_COMMAND if l != 0 && l as HWND == search::edit() && (w >> 16) as u32 == EN_CHANGE => {
            search::refresh(h);
        }
        WM_DPICHANGED if l != 0 => {
            popup::reflow(h, *(l as *const RECT), w as u16 as u32);
            history::hover::layout(h);
        }
        WM_DISPLAYCHANGE | WM_SETTINGCHANGE if IsWindowVisible(h) != 0 => {
            let mut rect = zeroed();
            if GetWindowRect(h, &mut rect) != 0 {
                popup::reflow(h, rect, 0);
            }
        }
        WM_PAINT => {
            let mut ps = zeroed();
            let dc = BeginPaint(h, &mut ps);
            let buf = CreateCompatibleDC(dc);
            let dpi = popup::dpi(h);
            let (width, height) = view::size(dpi);
            let bitmap = CreateCompatibleBitmap(dc, width, height);
            let old = SelectObject(buf, bitmap);
            STATE.with_borrow(|s| view::render(buf, s, dpi));
            BitBlt(dc, 0, 0, width, height, buf, 0, 0, SRCCOPY);
            SelectObject(buf, old);
            DeleteObject(bitmap);
            DeleteDC(buf);
            EndPaint(h, &ps);
        }
        WM_LBUTTONDOWN | WM_RBUTTONDOWN if !history::active() => {
            HISTORY_DOUBLE.set(false);
        }
        WM_RBUTTONUP if history::active() => history::right_click(h, l),
        WM_CAPTURECHANGED | WM_CANCELMODE if history::active() => history::cancel_drag(h),
        WM_RBUTTONUP => {
            let page = STATE.with_borrow(|s| s.page);
            let i = view::panel_hit(
                page,
                search::active(),
                l as i16 as i32,
                (l >> 16) as i16 as i32,
                popup::dpi(h),
            );
            if (0..28).contains(&i) {
                let slot = if search::active() {
                    search::item(page, i as usize).and_then(layout::slot)
                } else {
                    Some(i as usize + if i >= 12 { 16 * page } else { 0 })
                };
                if let Some(slot) = slot {
                    ShowWindow(h, SW_HIDE);
                    let action = layout::item(slot).unwrap_or_default();
                    let local = layout::link(action);
                    let action = local.as_deref().unwrap_or(action);
                    notes::launch(&format!("layout={slot}:{action}"), None);
                }
            }
        }
        WM_MOUSEMOVE | WM_LBUTTONUP => {
            if history::active() {
                if msg == WM_LBUTTONUP {
                    history::pointer(h, l, false);
                } else {
                    history::pointer_move(h, l);
                }
                return 0;
            }
            let i = view::panel_hit(
                STATE.with_borrow(|s| s.page),
                search::active(),
                l as i16 as i32,
                (l >> 16) as i16 as i32,
                popup::dpi(h),
            );
            if msg == WM_LBUTTONUP {
                click(h, i)
            } else if STATE.with_borrow_mut(|s| std::mem::replace(&mut s.hover, i)) != i {
                InvalidateRect(h, null(), 0);
            }
        }
        WM_MOUSEWHEEL | WM_KEYDOWN => {
            let wheel = if msg == WM_MOUSEWHEEL {
                let delta = (w >> 16) as i16 as i32;
                let ignore = if history::active() {
                    history::draft::active()
                } else {
                    search::active()
                };
                let sum = if ignore {
                    0
                } else {
                    WHEEL_REMAINDER.get() - delta
                };
                WHEEL_REMAINDER.set(sum % 120);
                let steps = sum / 120;
                if steps == 0 {
                    return 0;
                }
                steps
            } else {
                0
            };
            if history::active() {
                if msg == WM_MOUSEWHEEL {
                    history::step(h, wheel as isize)
                } else if w as u16 == VK_ESCAPE {
                    history::close(h)
                }
                return 0;
            }
            let dir = if msg == WM_MOUSEWHEEL {
                wheel.rem_euclid(layout::count() as i32) as usize
            } else {
                match w as u16 {
                    VK_ESCAPE => {
                        ShowWindow(h, SW_HIDE);
                        return 0;
                    }
                    VK_LEFT | VK_PRIOR => layout::count() - 1,
                    VK_RIGHT | VK_NEXT => 1,
                    _ => return DefWindowProcW(h, msg, w, l),
                }
            };
            turn(dir);
            InvalidateRect(h, null(), 0);
        }
        WM_CLIPBOARDUPDATE => {
            if STATE.with_borrow(|s| s.clip) {
                history::notify(h);
            }
        }
        WM_HOTKEY if !hotkeys::active(w) => return 0,
        WM_HOTKEY if matches!(w, 4 | 6) => request_capture(h, false),
        WM_HOTKEY if w == 7 => notes::collect(h, true),
        WM_HOTKEY if w == 8 => notes::launch("export", None),
        WM_HOTKEY if w == 9 => history::rich_editor::paste_latest(h),
        WM_HOTKEY if w == 2 => {
            if GetForegroundWindow() == h {
                let t = STATE.with_borrow(|s| s.target);
                ShowWindow(h, SW_HIDE);
                deskpin::toggle(h, t);
            } else {
                let t = GetForegroundWindow();
                if !deskpin::toggle(h, t) {
                    STATE.with_borrow_mut(|s| s.notice = "置顶失败，请检查窗口权限");
                    toggle(h);
                }
            }
        }
        WM_HOTKEY => toggle(h),
        TOGGLE => {
            let point = POINT {
                x: w as i32,
                y: l as i32,
            };
            toggle_at(h, middle_target(point), point);
        }
        TRAY => match tray_gesture(1, w, l) {
            Some(TrayGesture::Activate) => resident::history_popup(h, true),
            Some(TrayGesture::Menu) => resident::menu(h),
            _ => {}
        },
        OUTSIDE_CLICK if w == PANEL_OPENING.get() && !native::modal() && !history::active() => {
            ShowWindow(h, SW_HIDE);
        }
        WM_ACTIVATE if w as u16 == 0 => {
            if !history::shortcut_pending() {
                ShowWindow(h, SW_HIDE);
            }
        }
        WM_SHOWWINDOW if w == 0 && history::rich_editor::active() => return 0,
        WM_SHOWWINDOW if w == 0 => {
            notes::clear_feishu(h);
            resident::forget_panel();
            WHEEL_REMAINDER.set(0);
            suggest::reset();
            STATE.with_borrow_mut(|s| {
                s.page_key = None;
                s.notice = "";
            });
            history::hide();
            search::reset();
            #[cfg(feature = "slint-ui")]
            slint_ui::release_frame();
        }
        WM_DESTROY => {
            tray_recovery::cancel(h);
            awake::release();
            KillTimer(h, MOUSE_CHECK);
            audio_tray::shutdown(h);
            let timer = CAPTURE_TIMER.replace(0);
            if timer != 0 {
                KillTimer(h, timer);
            }
            auto_pin::shutdown();
            motion::cancel();
            deskpin::clear(h);
            capture::cancel();
            pin::close_all();
            hotkeys::release(h);
            dwrite::shutdown();
            search::destroy();
            #[cfg(feature = "d2d")]
            d2d::shutdown();
            tray(h, NIM_DELETE);
            resident::cleanup();
            STATE.with_borrow_mut(|s| release_mouse_hook(s));
            STATE.with_borrow(|s| {
                if s.clip {
                    RemoveClipboardFormatListener(h);
                }
                actions::restore(&s.pins);
            });
            PostQuitMessage(0);
        }
        _ => return DefWindowProcW(h, msg, w, l),
    }
    0
}
unsafe fn start() {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    let instance = GetModuleHandleW(null());
    let name = windows_sys::w!("FlowDeckRustLab");
    let mut c: WNDCLASSW = zeroed();
    c.style = CS_DBLCLKS;
    c.lpfnWndProc = Some(proc);
    c.lpszClassName = name;
    c.hInstance = instance;
    c.hCursor = LoadCursorW(null_mut(), IDC_ARROW);
    assert_ne!(RegisterClassW(&c), 0);
    let h = CreateWindowExW(
        WS_EX_TOOLWINDOW,
        name,
        windows_sys::w!("FlowDeck Rust"),
        WS_POPUP | WS_CLIPCHILDREN,
        0,
        0,
        W,
        H,
        null_mut(),
        null_mut(),
        instance,
        null(),
    );
    assert!(!h.is_null());
    WIN.set(h);
    search::create(h);
    let (width, height) = view::size(GetDpiForWindow(h).max(96));
    SetWindowPos(
        h,
        null_mut(),
        0,
        0,
        width,
        height,
        SWP_NOZORDER | SWP_NOACTIVATE,
    );
    if let Some(arg) = std::env::args().nth(1) {
        bench::run(h, &arg);
        DestroyWindow(h);
        return;
    }
    resident::watch_taskbar(h);
    tray_recovery::begin(h);
    let mut msg = zeroed();
    while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
        if search::keys(h, &msg) {
            continue;
        }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
}
