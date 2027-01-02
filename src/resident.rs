//! App entry points. Startup never shows the action panel.
use super::*;
#[cfg(test)]
use crate::panel_fixture::fixture_foreground as GetForegroundWindow;

#[derive(Clone, Copy)]
struct Origin {
    target: HWND,
    pid: u32,
    field: HWND,
    range: Option<suggest::text::Selection>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum TraySurface {
    Outside,
    Bar,
    Overflow,
}

const TRAY_CLICK_MS: u64 = 1500;
const TRAY_OVERFLOW_MS: u64 = 10_000;

#[derive(Clone, Copy)]
struct TrayPress {
    surface: TraySurface,
    when: u64,
    target: HWND,
    pid: u32,
    focus: HWND,
    panel: Option<Origin>,
}

impl TrayPress {
    fn crosses_to_overflow(self, next: TraySurface, foreground_is_shell: bool, now: u64) -> bool {
        self.surface == TraySurface::Bar
            && next == TraySurface::Overflow
            && foreground_is_shell
            && now.saturating_sub(self.when) < TRAY_OVERFLOW_MS
    }
}

thread_local! {
 static PANEL:Cell<Option<Origin>>=const{Cell::new(None)};
 static ICON:Cell<HICON>=const{Cell::new(null_mut())};
 static RESTART:Cell<u32>=const{Cell::new(0)};
 static BEFORE:Cell<Option<TrayPress>>=const{Cell::new(None)};
}
use windows_sys::Win32::System::SystemInformation::GetTickCount64;
pub fn recreated(msg: u32) -> bool {
    msg != 0 && RESTART.get() == msg
}
pub unsafe fn icon() -> HICON {
    if !ICON.get().is_null() {
        return ICON.get();
    }
    let ic = petal_icon(GetSystemMetrics(SM_CXSMICON));
    if ic.is_null() {
        return LoadIconW(null_mut(), IDI_APPLICATION);
    }
    ICON.set(ic);
    ic
}
unsafe fn petal_icon(size: i32) -> HICON {
    let bytes: &[u8] = match size {
        16 => include_bytes!("../icons/petal16.png"),
        20 => include_bytes!("../icons/petal20.png"),
        24 => include_bytes!("../icons/petal24.png"),
        _ => include_bytes!("../icons/petal32.png"),
    };
    CreateIconFromResourceEx(
        bytes.as_ptr(),
        bytes.len() as u32,
        1,
        0x30000,
        size,
        size,
        LR_DEFAULTCOLOR,
    )
}

#[test]
fn tray_sizes() {
    unsafe {
        for size in [16, 20, 24, 32, 40] {
            let icon = petal_icon(size);
            assert!(!icon.is_null());
            DestroyIcon(icon);
        }
    }
}
pub unsafe fn cleanup() {
    let ic = ICON.replace(null_mut());
    if !ic.is_null() {
        DestroyIcon(ic);
    }
}
pub(super) unsafe fn shell(t: HWND) -> bool {
    t.is_null()
        || t == GetDesktopWindow()
        || t == GetShellWindow()
        || shell_class(t, |name| {
            matches!(
                name,
                "Shell_TrayWnd"
                    | "Shell_SecondaryTrayWnd"
                    | "NotifyIconOverflowWindow"
                    | "TopLevelWindowForOverflowXamlIsland"
                    | "Progman"
                    | "WorkerW"
            )
        })
}

unsafe fn shell_class<T>(h: HWND, check: impl FnOnce(&str) -> T) -> T {
    let mut buf = [0u16; 80];
    let n = GetClassNameW(h, buf.as_mut_ptr(), buf.len() as i32);
    check(&String::from_utf16_lossy(&buf[..n as usize]))
}

pub(super) unsafe fn tray_surface(point: POINT) -> TraySurface {
    let root = GetAncestor(WindowFromPoint(point), GA_ROOT);
    shell_class(root, |name| match name {
        "Shell_TrayWnd" | "Shell_SecondaryTrayWnd" => TraySurface::Bar,
        "NotifyIconOverflowWindow" | "TopLevelWindowForOverflowXamlIsland" => TraySurface::Overflow,
        _ => TraySurface::Outside,
    })
}
pub fn forget_panel() {
    PANEL.set(None);
}
pub unsafe fn panel_origin(
    target: HWND,
    pid: u32,
    preview: bool,
) -> Option<suggest::text::Selection> {
    PANEL.set(None);
    BEFORE.set(None);
    if target.is_null() || target != GetForegroundWindow() || shell(target) {
        return None;
    }
    let field = history::focus_of(target);
    if field.is_null() {
        return None;
    }
    let range = suggest::text::panel_range(target, field);
    PANEL.set(Some(Origin {
        target,
        pid,
        field,
        range: range.filter(|_| IsWindowUnicode(field) != 0),
    }));
    range.filter(|r| preview && r.can_preview())
}
#[cfg(test)]
pub(super) fn has_tray_press() -> bool {
    BEFORE.get().is_some()
}

pub(super) unsafe fn remember(surface: TraySurface) {
    remember_at(surface, GetTickCount64());
}

pub(super) unsafe fn remember_at(surface: TraySurface, now: u64) {
    let previous = BEFORE.take();
    if surface == TraySurface::Outside {
        return;
    }
    let t = GetForegroundWindow();
    if let Some(press) = previous.filter(|p| p.crosses_to_overflow(surface, shell(t), now)) {
        // The user may pause to find the icon. The delivery deadline starts at its press.
        BEFORE.set(Some(TrayPress {
            surface,
            when: now,
            ..press
        }));
        return;
    }
    // A tray click can hide the panel before WM_LBUTTONUP is delivered.
    let mut pid = 0;
    GetWindowThreadProcessId(t, &mut pid);
    // Snapshot only handles, before clicking the tray can take focus.
    BEFORE.set(Some(TrayPress {
        surface,
        when: now,
        target: t,
        pid,
        focus: history::focus_of(t),
        panel: if t == WIN.get() { PANEL.get() } else { None },
    }));
}
pub unsafe fn paste_notice(h: HWND, message: &str) {
    let mut data: NOTIFYICONDATAW = zeroed();
    data.cbSize = size_of::<NOTIFYICONDATAW>() as u32;
    data.hWnd = h;
    data.uID = 1;
    data.uFlags = NIF_INFO;
    data.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND;
    for (out, ch) in data.szInfoTitle.iter_mut().zip("FlowDeck".encode_utf16()) {
        *out = ch;
    }
    for (out, ch) in data.szInfo.iter_mut().zip(message.encode_utf16()) {
        *out = ch;
    }
    notify_icon(NIM_MODIFY, &mut data);
}
pub unsafe fn history_popup(h: HWND, tray_click: bool) {
    let press = BEFORE
        .take()
        .filter(|press| tray_click && GetTickCount64().saturating_sub(press.when) < TRAY_CLICK_MS);
    if history::active() && IsWindowVisible(h) != 0 {
        ShowWindow(h, SW_HIDE);
        return;
    }
    // The panel can switch to history without hiding the shared window.
    WHEEL_REMAINDER.set(0);
    let visible = IsWindowVisible(h) != 0;
    let foreground = GetForegroundWindow();
    let mut target = foreground;
    let mut pid = 0;
    GetWindowThreadProcessId(target, &mut pid);
    let mut focus = null_mut();
    if tray_click {
        if let Some(press) = press.filter(|p| shell(foreground) || foreground == p.target) {
            target = press.target;
            pid = press.pid;
            focus = press.focus;
        }
        if focus.is_null() && target == foreground && target != h && !shell(target) {
            focus = history::focus_of(target);
        }
    } else {
        focus = history::focus_of(target);
    }
    let origin = if target == h {
        if visible {
            PANEL.get()
        } else if tray_click {
            press.and_then(|p| p.panel)
        } else {
            None
        }
    } else {
        None
    };
    PANEL.set(None);
    if target == h || shell(target) {
        target = null_mut();
        pid = 0;
    }
    let mut p = zeroed();
    GetCursorPos(&mut p);
    if let Some(saved) = origin.filter(|o| {
        history::same_target(h, o.target, o.pid)
            && IsWindowVisible(o.target) != 0
            && IsIconic(o.target) == 0
            && GetAncestor(o.field, GA_ROOT) == o.target
    }) {
        target = saved.target;
        pid = saved.pid;
        history::open_saved(h, saved.field, saved.range);
    } else {
        history::open(h, if target.is_null() { null_mut() } else { focus });
    }
    popup::show(h, p, tray_click);
    STATE.with_borrow_mut(|s| {
        s.target = target;
        s.target_pid = pid;
        s.hover = -1;
    });
    SetFocus(search::edit());
    InvalidateRect(h, null(), 0);
}
fn center() -> Option<std::process::Command> {
    let base = std::env::current_exe().ok()?.parent()?.to_owned();
    let helper = base.join("tools/FlowDeckSetup.exe");
    if !helper.is_file() {
        return None;
    }
    let mut cmd = std::process::Command::new(helper);
    cmd.current_dir(base);
    if language::english() {
        cmd.arg("--en");
    }
    Some(cmd)
}
pub(super) fn remember_clip(enabled: bool) {
    if let Some(base) = std::env::var_os("LOCALAPPDATA") {
        let dir = std::path::PathBuf::from(base).join("FlowDeck");
        if std::fs::create_dir_all(&dir).is_ok() {
            let _ = std::fs::write(
                dir.join("welcome-v1.txt"),
                if enabled { "on" } else { "off" },
            );
        }
    }
}
unsafe fn welcome(h: HWND) -> bool {
    let Some(base) = std::env::var_os("LOCALAPPDATA") else {
        return true;
    };
    let dir = std::path::PathBuf::from(base).join("FlowDeck");
    if let Ok(v) = std::fs::read_to_string(dir.join("welcome-v1.txt")) {
        return v == "on";
    }
    let Some(mut cmd) = center() else { return true };
    if dir.join("HistoryLab").is_dir() {
        remember_clip(true);
        return true;
    }
    let login = startup::status();
    if login == startup::Login::Disabled {
        cmd.arg("--offer-login");
    }
    let code = cmd.arg("--welcome").status().ok().and_then(|r| r.code());
    let Some(choice @ 10..=13) = code else {
        return false;
    };
    let enabled = choice & 1 != 0;
    remember_clip(enabled);
    if choice & 2 != 0 && login == startup::Login::Disabled {
        startup::toggle(h, login);
    }
    enabled
}
pub unsafe fn watch_taskbar(h: HWND) {
    let msg = RegisterWindowMessageW(windows_sys::w!("TaskbarCreated"));
    RESTART.set(msg);
    // Allow only this payload-free Explorer broadcast into an elevated tray.
    if msg != 0 && startup::admin::elevated() {
        ChangeWindowMessageFilterEx(h, msg, MSGFLT_ALLOW, null_mut());
    }
}
pub unsafe fn start(h: HWND) {
    crate::gif_clip::sweep(h);
    let wants_clip = welcome(h);
    if wants_clip && history::prepare(h) {
        click(h, 41)
    }
    click(h, 30);
    SetTimer(h, MOUSE_CHECK, 5000, None);
    hotkeys::start(h);
    auto_pin::resume();
    if STATE.with_borrow(|s| s.hook.is_null() || (wants_clip && !s.clip)) {
        MessageBoxW(
            h,
            language::wide!("中键或剪贴记录未能开启，请检查是否已运行其他版本。可右键托盘查看状态。","Middle click or clipboard history failed to start. Check for another instance and right-click the tray icon for status."),
            windows_sys::w!("FlowDeck"),
            MB_ICONWARNING,
        );
    }
}
pub unsafe fn menu(h: HWND) {
    let press = BEFORE.take();
    let mut target = GetForegroundWindow();
    if shell(target) || target == h {
        if let Some(press) = press {
            let mut pid = 0;
            if GetTickCount64().saturating_sub(press.when) < TRAY_CLICK_MS
                && !shell(press.target)
                && press.target != h
                && GetWindowThreadProcessId(press.target, &mut pid) != 0
                && pid == press.pid
            {
                target = press.target;
            }
        }
    }
    let mut target_pid = 0;
    GetWindowThreadProcessId(target, &mut target_pid);
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return;
    }
    let login = startup::status();
    let recovery = populate_menu(menu, login);
    show_menu(h, menu, login, target, target_pid, recovery);
}

pub(super) unsafe fn populate_menu(menu: HMENU, login: startup::Login) -> pin::RecoveryMenu {
    let flag = |on| if on { MF_CHECKED } else { MF_UNCHECKED };
    let (middle, clip) = STATE.with_borrow(|s| (middle_enabled(s), s.clip));
    AppendMenuW(
        menu,
        flag(clip),
        3,
        language::wide!("记录新复制的图文", "Save new clipboard text and images"),
    );
    AppendMenuW(
        menu,
        flag(middle),
        4,
        language::wide!("中键唤起动作盘", "Middle click opens actions"),
    );
    #[cfg(feature = "slint-ui")]
    theme::append(menu);
    language::append(menu);
    hotkeys::append_screenshot(menu);
    hotkeys::submenu(menu);
    let recovery = pin::RecoveryMenu::append(menu);
    AppendMenuW(
        menu,
        MF_STRING,
        9,
        language::wide!("恢复所有贴图操作", "Restore pinned image controls"),
    );
    AppendMenuW(menu, MF_SEPARATOR, 0, null());
    hotkeys::append(
        menu,
        MF_STRING,
        10,
        language::text("收藏到思源", "Save to SiYuan"),
        4,
    );
    hotkeys::append(
        menu,
        MF_STRING,
        11,
        language::text("思源导出 HTML…", "Export SiYuan to HTML…"),
        5,
    );
    AppendMenuW(
        menu,
        MF_STRING,
        12,
        language::wide!(
            "思源连接与读写测试…",
            "SiYuan connection and read/write test…"
        ),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        13,
        language::wide!("清空 AI 内存缓存", "Clear AI cache"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        14,
        language::wide!("迁移配置…", "Transfer settings…"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        21,
        language::wide!(
            "迁移截图 / 恢复贴图…",
            "Transfer screenshots or restore pins…"
        ),
    );
    if center().is_some() {
        AppendMenuW(
            menu,
            MF_STRING,
            26,
            language::wide!("组件与更新…", "Components and updates…"),
        );
    }
    AppendMenuW(
        menu,
        MF_STRING,
        17,
        language::wide!("检查本机依赖…", "Check local dependencies…"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        25,
        language::wide!("录音保存位置…", "Recording save location…"),
    );
    AppendMenuW(menu, MF_SEPARATOR, 0, null());
    AppendMenuW(
        menu,
        MF_STRING,
        7,
        language::wide!("选择窗口置顶…", "Pick a window to keep on top…"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        15,
        language::wide!("记住当前置顶规则…", "Save current always-on-top rule…"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        24,
        language::wide!(
            "记住置顶规则（精确到标题）…",
            "Save rule for this exact window title…"
        ),
    );
    AppendMenuW(
        menu,
        MF_STRING | if auto_pin::enabled() { MF_CHECKED } else { 0 },
        23,
        language::wide!("按已保存规则自动置顶", "Automatically apply saved rules"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        16,
        language::wide!("应用已保存的置顶规则…", "Apply saved rules now…"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        8,
        language::wide!("取消 FlowDeck 的全部置顶", "Unpin all FlowDeck windows"),
    );
    AppendMenuW(menu, MF_SEPARATOR, 0, null());
    AppendMenuW(
        menu,
        flag(startup::admin::mode() != startup::admin::Mode::Normal),
        80,
        if startup::admin::elevated() {
            language::wide!(
                "管理员模式 · 当前为管理员…",
                "Administrator mode · Running elevated…"
            )
        } else {
            language::wide!(
                "管理员模式 · 当前为普通权限…",
                "Administrator mode · Running normally…"
            )
        },
    );
    AppendMenuW(
        menu,
        flag(login == startup::Login::Enabled),
        22,
        if login == startup::Login::Other {
            language::wide!("登录启动 · 其他路径…", "Start at sign-in · Other path…")
        } else {
            language::wide!("登录 Windows 时启动…", "Start at Windows sign-in…")
        },
    );
    AppendMenuW(
        menu,
        MF_STRING,
        6,
        language::wide!("退出 FlowDeck", "Quit FlowDeck"),
    );
    recovery
}

unsafe fn show_menu(
    h: HWND,
    menu: HMENU,
    login: startup::Login,
    mut target: HWND,
    target_pid: u32,
    recovery: pin::RecoveryMenu,
) {
    let mut p = zeroed();
    GetCursorPos(&mut p);
    SetForegroundWindow(h);
    let item = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
        p.x,
        p.y,
        0,
        h,
        null(),
    );
    DestroyMenu(menu);
    PostMessageW(h, WM_NULL, 0, 0);
    match item {
        pin::RecoveryMenu::FIRST.. => {
            if !recovery.restore(item) {
                paste_notice(
                    h,
                    language::text(
                        "贴图已关闭或无法恢复，请重新选择。",
                        "Pin closed or unavailable. Choose again.",
                    ),
                );
            }
        }
        3 => {
            if history::prepare(h) {
                click(h, 41)
            }
        }
        4 => {
            click(h, 30);
            if STATE.with_borrow(|s| s.hook.is_null()) {
                paste_notice(h, language::text(
                    "中键未能启用。请重新勾选“中键唤起动作盘”，也可从快捷键状态打开动作盘。",
                    "Middle click unavailable. Try enabling it again or open actions from Shortcuts.",
                ));
            }
        }
        5 => hotkeys::edit(h, 3, true),
        100..=106 => hotkeys::edit(h, item as usize - 100, false),
        18 => hotkeys::retry(h, true),
        #[cfg(feature = "slint-ui")]
        111..=113 => theme::choose(h, item as i32),
        114..=115 => language::choose(h, item as i32),
        22 => startup::toggle(h, login),
        80 => startup::admin::change(h, false, login),
        19 => request_capture(h, false),
        20 => {
            let mut current = 0;
            if GetWindowThreadProcessId(target, &mut current) == 0
                || current != target_pid
                || target == h
            {
                target = null_mut();
            }
            toggle_for(h, target);
        }
        9 => pin::recover(),
        10 => notes::collect(h, false),
        11 => notes::launch("export", None),
        12 => notes::launch("setup", None),
        13 => notes::clear_cache(),
        14 => notes::launch("portable", None),
        21 => notes::launch("visuals", None),
        26 => {
            if center().and_then(|mut c| c.spawn().ok()).is_none() {
                paste_notice(
                    h,
                    language::text(
                        "请重新完整解压 FlowDeck",
                        "Please extract all FlowDeck files.",
                    ),
                );
            }
        }
        17 => notes::launch("doctor", None),
        25 => audio_tray::choose_directory(h),
        7 => deskpin::choose(h),
        15 | 16 | 24 => pin_rules::run(h, item != 16, item == 24),
        23 => auto_pin::toggle(h),
        8 => {
            if auto_pin::enabled() {
                auto_pin::disable(h);
            }
            deskpin::clear(h)
        }
        6 => {
            DestroyWindow(h);
        }
        _ => {}
    }
}
