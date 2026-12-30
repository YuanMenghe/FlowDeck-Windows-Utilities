use super::*;

// A private, non-input desktop cannot return either global input value.
thread_local! {
    pub(super) static PASTE_PROBE:RefCell<Option<Vec<store::Content>>>=const{RefCell::new(None)};
    pub(super) static BROWSER:Cell<HWND>=const{Cell::new(null_mut())};
    pub(super) static POINTER:Cell<(i32,i32)>=const{Cell::new((240,240))};
    pub(super) static PASTE_FIELD:Cell<HWND>=const{Cell::new(null_mut())};
    static REMOTE_ACTIVE:Cell<HWND>=const{Cell::new(null_mut())};
}

// A non-input desktop has no global foreground window. Use real thread focus
// for the F3 fixture only. Other tests retain the system foreground checks.
pub(super) unsafe fn fixture_foreground() -> HWND {
    if PASTE_FIELD.get().is_null() {
        GetForegroundWindow()
    } else if !REMOTE_ACTIVE.get().is_null() {
        REMOTE_ACTIVE.get()
    } else {
        GetActiveWindow()
    }
}

pub(super) unsafe fn fixture_activate(target: HWND) {
    let field = PASTE_FIELD.get();
    if field.is_null() {
        SetForegroundWindow(target);
    } else if GetWindowThreadProcessId(target, null_mut())
        != GetWindowThreadProcessId(WIN.get(), null_mut())
    {
        // Simulate foreground activation only. The other process owns real focus.
        REMOTE_ACTIVE.set(target);
    } else {
        SetActiveWindow(target);
        SetFocus(field);
    }
}

unsafe fn plain_history(h: HWND, edit: HWND, click: impl Fn(i32, i32)) {
    let target = CreateWindowExW(
        0,
        windows_sys::w!("STATIC"),
        null(),
        WS_POPUP,
        0,
        0,
        480,
        70,
        null_mut(),
        null_mut(),
        null_mut(),
        null(),
    );
    let field = CreateWindowExW(
        0,
        windows_sys::w!("EDIT"),
        windows_sys::w!("前原文后"),
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL as u32,
        0,
        0,
        460,
        45,
        target,
        null_mut(),
        null_mut(),
        null(),
    );
    assert!(!field.is_null());
    ShowWindow(target, SW_SHOWNOACTIVATE);
    exercise_plain(h, edit, &click, target, field, None);
    DestroyWindow(target);
}

unsafe fn remote_history(h: HWND, edit: HWND, click: impl Fn(i32, i32)) {
    let handle = |key| std::env::var(key).unwrap().parse::<usize>().unwrap() as HWND;
    let target = handle("FD_REMOTE_WINDOW");
    let field = handle("FD_REMOTE_FIRST");
    let second = handle("FD_REMOTE_SECOND");
    for hwnd in [target, field, second] {
        let mut pid = 0;
        assert_ne!(GetWindowThreadProcessId(hwnd, &mut pid), 0);
        assert_eq!(pid.to_string(), std::env::var("FD_REMOTE_PID").unwrap());
        assert_ne!(pid, std::process::id());
        assert_eq!(GetAncestor(hwnd, GA_ROOT), target);
        check_desktop(hwnd);
    }
    assert_eq!(history::focus_of(target), field);
    let mut pid = 0;
    GetWindowThreadProcessId(target, &mut pid);
    for mode in 0..7 {
        ShowWindow(h, SW_HIDE);
        SendMessageW(field, 0xb1, 1, 3);
        PASTE_FIELD.set(field);
        REMOTE_ACTIVE.set(target);
        if mode < 3 {
            BROWSER.set(target);
            middle(h, 240, 240);
            BROWSER.set(null_mut());
            assert!(!history::active() && IsWindowVisible(h) != 0);
            REMOTE_ACTIVE.set(h);
        }
        let delay: u64 = match mode {
            4 => 4_000,
            6 => 12_000,
            _ => 0,
        };
        let now = windows_sys::Win32::System::SystemInformation::GetTickCount64();
        resident::remember_at(resident::TraySurface::Bar, now.saturating_sub(delay));
        if mode == 1 {
            // Tray activation may dismiss the panel before its callback.
            ShowWindow(h, SW_HIDE);
            REMOTE_ACTIVE.set(null_mut());
        }
        if mode == 2 {
            SendMessageW(field, 0xb1, 0, 0);
        }
        if mode >= 3 {
            // Explorer has taken foreground before delivering the icon's callback.
            REMOTE_ACTIVE.set(GetDesktopWindow());
            if mode == 5 {
                resident::remember(resident::TraySurface::Outside);
            }
            if mode >= 4 {
                resident::remember(resident::TraySurface::Overflow);
            }
        }
        if mode >= 3 {
            SendMessageW(h, TRAY, 0, ((1 << 16) | WM_LBUTTONUP) as isize);
            assert!(!history::active());
            SendMessageW(h, TRAY, 0, ((1 << 16) | NIN_SELECT) as isize);
        } else {
            SendMessageW(h, TRAY, 1, WM_LBUTTONUP as isize);
        }
        REMOTE_ACTIVE.set(h);
        assert!(history::active());
        assert_eq!(
            STATE.with_borrow(|s| (s.target, s.target_pid)),
            if mode >= 5 {
                (null_mut(), 0)
            } else {
                (target, pid)
            }
        );
        assert!(!resident::has_tray_press());
        if mode >= 5 {
            PASTE_FIELD.set(null_mut());
            REMOTE_ACTIVE.set(null_mut());
            continue;
        }
        SetWindowTextW(edit, windows_sys::w!("合成记录-198"));
        click(80, 120);
        let mut key: MSG = zeroed();
        key.message = WM_KEYDOWN;
        key.hwnd = edit;
        key.wParam = VK_F3 as usize;
        assert!(search::keys(h, &key));
        let mut buf = [0u16; 64];
        let n = SendMessageW(field, WM_GETTEXT, buf.len(), buf.as_mut_ptr() as isize);
        let expected = if mode == 2 {
            "前原文后"
        } else {
            "前合成记录-198后"
        };
        assert_eq!(String::from_utf16(&buf[..n as usize]).unwrap(), expected);
        if mode != 2 {
            assert_ne!(SendMessageW(field, WM_UNDO, 0, 0), 0);
        }
        PASTE_FIELD.set(null_mut());
        REMOTE_ACTIVE.set(null_mut());
    }
    exercise_plain(h, edit, &click, target, field, Some(second));
}

unsafe fn exercise_plain(
    h: HWND,
    edit: HWND,
    click: &impl Fn(i32, i32),
    target: HWND,
    field: HWND,
    second: Option<HWND>,
) {
    let mut pid = 0;
    GetWindowThreadProcessId(target, &mut pid);
    let read = |hwnd| {
        let mut buf = [0u16; 128];
        let n = SendMessageW(hwnd, WM_GETTEXT, buf.len(), buf.as_mut_ptr() as isize);
        String::from_utf16(&buf[..n as usize]).unwrap()
    };
    PASTE_FIELD.set(field);
    for case in 0..if second.is_some() { 3 } else { 2 } {
        REMOTE_ACTIVE.set(null_mut());
        SendMessageW(field, 0xb1, 1, 3);
        STATE.with_borrow_mut(|s| {
            s.target = target;
            s.target_pid = pid;
        });
        ShowWindow(h, SW_SHOW);
        SetActiveWindow(h);
        history::open(h, field);
        SetWindowTextW(edit, windows_sys::w!("合成记录-198"));
        click(80, 120);
        assert!(
            matches!(history::selected_content(),Some(store::Content::Text(t)) if t=="合成记录-198")
        );
        let mut key: MSG = zeroed();
        key.message = WM_KEYDOWN;
        key.hwnd = edit;
        key.wParam = VK_F3 as usize;
        key.lParam = 1 << 30;
        assert!(search::keys(h, &key));
        assert_eq!(read(field), "前原文后");
        assert!(history::active());
        if case == 1 {
            SendMessageW(field, 0xb1, 0, 0);
        } else if case == 2 {
            SendMessageW(target, WM_APP + 42, 0, 0);
            assert_eq!(history::focus_of(target), second.unwrap());
        }
        key.lParam = 1;
        assert!(search::keys(h, &key));
        assert_eq!(
            history::focus_of(target),
            if case == 2 { second.unwrap() } else { field }
        );
        if case == 0 {
            assert_eq!(read(field), "前合成记录-198后");
            assert_ne!(SendMessageW(field, WM_UNDO, 0, 0), 0);
        }
        assert_eq!(read(field), "前原文后");
        if let Some(other) = second {
            assert_eq!(read(other), "保持不变");
        }
    }
    REMOTE_ACTIVE.set(null_mut());
    PASTE_FIELD.set(null_mut());
    // The history overlay owns foreground when middle-click switches modes.
    // Use the private desktop's foreground stand-in and real target windows.
    for case in 0..if second.is_none() { 3 } else { 2 } {
        if case == 2 {
            ShowWindow(target, SW_HIDE);
        }
        STATE.with_borrow_mut(|s| {
            s.target = target;
            s.target_pid = if case == 1 { pid.wrapping_add(1) } else { pid };
        });
        ShowWindow(h, SW_SHOW);
        history::open(h, field);
        SetWindowTextW(edit, windows_sys::w!("合成记录-198"));
        BROWSER.set(h);
        middle(h, 240, 240);
        BROWSER.set(null_mut());
        assert!(!history::active() && IsWindowVisible(h) != 0);
        assert!(!search::active());
        let expected = if case == 0 {
            (target, pid)
        } else {
            (null_mut(), 0)
        };
        assert_eq!(STATE.with_borrow(|s| (s.target, s.target_pid)), expected);
        assert_eq!(read(field), "前原文后");
        SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert_eq!(IsWindowVisible(h), 0);
    }
}

pub(crate) unsafe fn check_desktop(h: HWND) {
    #[link(name = "user32")]
    extern "system" {
        fn GetThreadDesktop(id: u32) -> *mut std::ffi::c_void;
        fn GetUserObjectInformationW(
            obj: *mut std::ffi::c_void,
            index: i32,
            data: *mut u16,
            len: u32,
            needed: *mut u32,
        ) -> i32;
    }
    let name = std::env::var("FD_PANEL_DESKTOP").unwrap();
    assert!(name.starts_with("FlowDeck") && name.len() == 40);
    let mut buf = [0u16; 64];
    let mut size = 0;
    let desk = GetThreadDesktop(GetWindowThreadProcessId(h, null_mut()));
    assert!(!desk.is_null());
    assert_ne!(
        GetUserObjectInformationW(desk, 2, buf.as_mut_ptr(), 128, &mut size),
        0
    );
    assert_eq!(
        String::from_utf16(&buf[..size as usize / 2 - 1]).unwrap(),
        name
    );
}

unsafe fn check_hook(h: HWND) {
    check_desktop(h);
    let event: MSLLHOOKSTRUCT = zeroed();
    let ptr = &event as *const _ as isize;
    for _ in 0..2 {
        click(h, 30);
        assert!(STATE.with_borrow(middle_enabled));
        middle(h, 20, 30);
        click(h, 30);
        assert!(!STATE.with_borrow(middle_enabled));
        STATE.with_borrow_mut(|s| {
            let hook = s.hook;
            for x in 0..5 {
                check_mouse(s, (x, 0), false);
            }
            assert_eq!(s.hook, hook);
            assert!(!middle_enabled(s));
        });
        assert!(STATE.with_borrow(|s| !s.hook.is_null()));
        mouse(0, WM_MBUTTONDOWN as usize, ptr);
        assert!(!DOWN.get());
        mouse(0, WM_MBUTTONUP as usize, ptr);
        let mut msg = zeroed();
        assert_eq!(PeekMessageW(&mut msg, h, TOGGLE, TOGGLE, PM_REMOVE), 0);
        resident::remember(resident::TraySurface::Bar);
        assert!(resident::has_tray_press());
        for button in [WM_LBUTTONDOWN, WM_RBUTTONDOWN] {
            mouse(0, button as usize, ptr);
            assert!(!resident::has_tray_press());
        }
    }
    click(h, 30);
    assert_eq!(mouse(0, WM_MBUTTONDOWN as usize, ptr), 1);
    click(h, 30);
    assert_eq!(mouse(0, WM_MBUTTONUP as usize, ptr), 1);
    assert!(!DOWN.get());
    let mut msg = zeroed();
    assert_ne!(PeekMessageW(&mut msg, h, TOGGLE, TOGGLE, PM_REMOVE), 0);
    // Simulate removal outside FlowDeck: the cached handle still looks valid.
    assert_ne!(STATE.with_borrow(|s| UnhookWindowsHookEx(s.hook)), 0);
    click(h, 30);
    assert!(STATE.with_borrow(middle_enabled));
    STATE.with_borrow_mut(|s| {
        let stale = s.hook;
        assert_ne!(UnhookWindowsHookEx(stale), 0);
        for x in 0..4 {
            check_mouse(s, (x, 0), true);
        }
        assert_eq!(s.hook, stale);
        for x in 4..7 {
            check_mouse(s, (x, 0), false);
        }
        assert_ne!(
            UnhookWindowsHookEx(s.hook),
            0,
            "self-check did not restore the hook"
        );
        s.hook = null_mut();
        toggle_middle(s);
        assert!(middle_enabled(s));
    });
    // A direct callback cannot establish that Windows has a live hook.
    // Removing the replacement must actually succeed.
    STATE.with_borrow_mut(|s| {
        assert_ne!(
            UnhookWindowsHookEx(s.hook),
            0,
            "resume kept a stale mouse hook"
        );
        s.hook = null_mut();
    });
    click(h, 30);
    assert!(STATE.with_borrow(middle_enabled));
    assert_eq!(mouse(0, WM_MBUTTONDOWN as usize, ptr), 1);
    let installed = STATE.with_borrow(|s| s.hook);
    STATE.with_borrow_mut(|s| release_mouse_hook(s));
    assert_eq!(UnhookWindowsHookEx(installed), 0);
    assert!(!DOWN.get());
    assert!(!STATE.with_borrow(middle_enabled));
    assert_ne!(PeekMessageW(&mut msg, h, TOGGLE, TOGGLE, PM_REMOVE), 0);
    assert_eq!(PeekMessageW(&mut msg, h, TOGGLE, TOGGLE, PM_REMOVE), 0);
    MIDDLE_PAUSED.set(false);
}

unsafe fn middle(h: HWND, x: i32, y: i32) {
    let mut event: MSLLHOOKSTRUCT = zeroed();
    event.pt = POINT { x, y };
    let ptr = &event as *const _ as isize;
    assert_eq!(mouse(0, WM_MBUTTONDOWN as usize, ptr), 1);
    assert_eq!(mouse(0, WM_MBUTTONUP as usize, ptr), 1);
    assert!(!DOWN.get());
    let mut msg = zeroed();
    assert_ne!(PeekMessageW(&mut msg, h, TOGGLE, TOGGLE, PM_REMOVE), 0);
    assert_eq!((msg.wParam as i32, msg.lParam as i32), (x, y));
    DispatchMessageW(&msg);
    assert_eq!(PeekMessageW(&mut msg, h, TOGGLE, TOGGLE, PM_REMOVE), 0);
}

unsafe fn monitor_flow(h: HWND) {
    check_desktop(h);
    unsafe extern "system" fn collect(m: HMONITOR, _: HDC, _: *mut RECT, data: isize) -> i32 {
        (*(data as *mut Vec<HMONITOR>)).push(m);
        1
    }
    let mut monitors: Vec<HMONITOR> = Vec::new();
    assert_ne!(
        EnumDisplayMonitors(
            null_mut(),
            null(),
            Some(collect),
            &mut monitors as *mut _ as isize,
        ),
        0
    );
    assert!(!monitors.is_empty());
    assert!(history::prepare(h));
    for &m in &monitors {
        let mut info: MONITORINFO = zeroed();
        info.cbSize = size_of::<MONITORINFO>() as u32;
        assert_ne!(GetMonitorInfoW(m, &mut info), 0);
        let r = info.rcWork;
        let mut dx = 0;
        let mut dy = 0;
        assert_eq!(GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut dx, &mut dy), 0);
        for tray in [false, true] {
            for (x, y) in [
                (r.left, r.top),
                (r.right - 1, r.top),
                (r.left, r.bottom - 1),
                (r.right - 1, r.bottom - 1),
                ((r.right + r.left) / 2, (r.top + r.bottom) / 2),
            ] {
                if tray {
                    history::open(h, null_mut());
                    popup::show(h, POINT { x, y }, true);
                } else {
                    middle(h, x, y);
                }
                UpdateWindow(h);
                assert_ne!(IsWindowVisible(h), 0);
                assert_eq!(history::active(), tray);
                assert_eq!(MonitorFromWindow(h, MONITOR_DEFAULTTONULL), m);
                let mut rect: RECT = zeroed();
                let mut edit: RECT = zeroed();
                assert_ne!(GetWindowRect(h, &mut rect), 0);
                assert_ne!(GetWindowRect(search::edit(), &mut edit), 0);
                assert!(r.left <= rect.left && r.top <= rect.top);
                assert!(rect.right <= r.right && rect.bottom <= r.bottom);
                let scale = popup::dpi(h);
                assert_eq!(
                    (rect.right - rect.left, rect.bottom - rect.top),
                    view::size(scale)
                );
                #[cfg(feature = "slint-ui")]
                {
                    let (showing_history, _, _, _, pixels) = crate::slint_ui::history_frame_state();
                    assert_eq!(showing_history, tray);
                    assert_eq!(
                        pixels,
                        ((rect.right - rect.left) * (rect.bottom - rect.top)) as usize
                    );
                }
                let (a, b, width) = search::edit_position();
                assert_eq!(edit.left - rect.left, view::px(a, scale));
                assert_eq!(edit.top - rect.top, view::px(b, scale));
                assert_eq!(edit.right - edit.left, view::px(width, scale));
                assert!(edit.right <= rect.right && edit.bottom <= rect.bottom);
                if scale < dx {
                    let (w, height) = view::size(scale + 1);
                    assert!(w > r.right - r.left || height > r.bottom - r.top);
                } else {
                    assert_eq!(scale, dx);
                }
                ShowWindow(h, SW_HIDE);
                assert!(!history::active());
            }
        }
        println!(
            "PASS monitor {}x{} origin=({},{}) dpi={} 10 placements",
            r.right - r.left,
            r.bottom - r.top,
            r.left,
            r.top,
            dx
        );
    }
    history::open(h, null_mut());
    popup::show(h, POINT { x: 20, y: 20 }, true);
    let query = windows_sys::w!("合成记录-198");
    assert_ne!(SetWindowTextW(search::edit(), query), 0);
    history::draft::begin(h);
    let editor = history::draft::editor();
    assert!(!editor.is_null());
    let text = "跨屏草稿 😀 12.50%";
    let wide: Vec<_> = text.encode_utf16().chain([0]).collect();
    assert_ne!(SetWindowTextW(editor, wide.as_ptr()), 0);
    SendMessageW(editor, 0xb1, 5, 7); // EM_SETSEL, select the surrogate pair
    for &m in monitors.iter().chain(monitors.iter().rev()) {
        let mut info: MONITORINFO = zeroed();
        info.cbSize = size_of::<MONITORINFO>() as u32;
        assert_ne!(GetMonitorInfoW(m, &mut info), 0);
        let mut dx = 0;
        let mut dy = 0;
        assert_eq!(GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut dx, &mut dy), 0);
        let mut rect = info.rcWork;
        SendMessageW(
            h,
            WM_DPICHANGED,
            (dx | (dy << 16)) as usize,
            &mut rect as *mut _ as isize,
        );
        UpdateWindow(h);
        assert_eq!(MonitorFromWindow(h, MONITOR_DEFAULTTONULL), m);
        assert_eq!(editor, history::draft::editor());
        assert_eq!(GetFocus(), editor);
        assert_eq!(SendMessageW(editor, 0xb0, 0, 0), 5 | (7 << 16));
        let mut buf = [0u16; 64];
        let n = GetWindowTextW(editor, buf.as_mut_ptr(), buf.len() as i32);
        assert_eq!(String::from_utf16(&buf[..n as usize]).unwrap(), text);
        let mut child: RECT = zeroed();
        assert_ne!(GetWindowRect(editor, &mut child), 0);
        assert_ne!(GetWindowRect(h, &mut rect), 0);
        let px = |v| view::px(v, popup::dpi(h));
        assert_eq!(child.left - rect.left, px(26));
        assert_eq!(child.top - rect.top, px(62));
        assert_eq!(child.right - child.left, px(406));
        assert_eq!(child.bottom - child.top, px(252));
        assert!(child.right <= rect.right && child.bottom <= rect.bottom);
    }
    ShowWindow(h, SW_HIDE);
    assert!(!history::draft::active());
    println!("PASS monitor draft: focus, Unicode selection, text and bounds");
}

#[test]
#[ignore = "run with verify_panel.py on a private desktop"]
fn panel_flow() {
    let base = std::env::current_dir().unwrap();
    assert_eq!(
        std::env::var_os("LOCALAPPDATA").unwrap(),
        base.join("profile")
    );
    let pointer = std::env::var("FD_HISTORY_PHASE").as_deref() == Ok("pointer");
    let browser = std::env::var("FD_DOMAIN_PANEL").ok();
    if !pointer {
        assert_eq!(std::env::var_os("ProgramW6432").unwrap(), base);
        assert!(browser.is_some() || base.join("Everything/Everything.exe").is_file());
    }
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let mut class: WNDCLASSW = zeroed();
        class.lpfnWndProc = Some(proc);
        class.lpszClassName = windows_sys::w!("FlowDeckPanelFixture");
        class.hInstance = GetModuleHandleW(null());
        assert_ne!(RegisterClassW(&class), 0);
        let h = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            class.lpszClassName,
            null(),
            WS_POPUP | WS_CLIPCHILDREN,
            0,
            0,
            W,
            H,
            null_mut(),
            null_mut(),
            class.hInstance,
            null(),
        );
        assert!(!h.is_null());
        WIN.set(h);
        search::create(h);
        if pointer {
            check_desktop(h);
            let mut target_class: WNDCLASSW = zeroed();
            target_class.lpfnWndProc = Some(DefWindowProcW);
            target_class.lpszClassName = windows_sys::w!("FlowDeckPointerTarget");
            target_class.hInstance = class.hInstance;
            assert_ne!(RegisterClassW(&target_class), 0);
            for (x, y) in [
                (120, 120),
                (
                    GetSystemMetrics(SM_XVIRTUALSCREEN) + 30,
                    GetSystemMetrics(SM_YVIRTUALSCREEN) + 30,
                ),
            ] {
                let target = CreateWindowExW(
                    WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                    target_class.lpszClassName,
                    null(),
                    WS_POPUP,
                    x,
                    y,
                    150,
                    120,
                    null_mut(),
                    null_mut(),
                    class.hInstance,
                    null(),
                );
                assert!(!target.is_null());
                ShowWindow(target, SW_SHOWNOACTIVATE);
                assert_ne!(GetForegroundWindow(), target);
                assert_eq!(
                    WindowFromPoint(POINT {
                        x: x + 10,
                        y: y + 10
                    }),
                    target
                );
                middle(h, x + 10, y + 10);
                assert_ne!(IsWindowVisible(h), 0);
                assert!(STATE.with_borrow(|s| s.target == target));
                middle(h, x + 10, y + 10);
                assert_eq!(IsWindowVisible(h), 0);
                DestroyWindow(target);
            }
            DestroyWindow(h);
            return;
        }
        if std::env::var("FD_HISTORY_PHASE").as_deref() == Ok("monitors") {
            monitor_flow(h);
            DestroyWindow(h);
            return;
        }
        if let Some(mode) = browser {
            check_desktop(h);
            let target = std::env::var("FD_HWND").unwrap().parse::<usize>().unwrap() as HWND;
            let mut pid = 0;
            assert_ne!(GetWindowThreadProcessId(target, &mut pid), 0);
            assert_eq!(pid.to_string(), std::env::var("FD_PID").unwrap());
            BROWSER.set(target);
            if mode == "early" {
                POINTER.set((260, 240));
            }
            middle(h, 240, 240);
            assert!(
                STATE.with_borrow(|s| s.target == target),
                "browser not foreground"
            );
            assert_ne!(IsWindowVisible(h), 0);
            assert_eq!(STATE.with_borrow(|s| s.page), 0);
            if mode == "manual" {
                for expected in [1, 0] {
                    SendMessageW(h, WM_MOUSEWHEEL, (0xff88usize) << 16, 0);
                    assert_eq!(STATE.with_borrow(|s| s.page), expected);
                }
            }
            if mode == "move" {
                POINTER.set((260, 240));
            }
            if mode == "dismiss" {
                middle(h, 240, 240);
                assert_eq!(IsWindowVisible(h), 0);
            }
            let start = std::time::Instant::now();
            let mut msg = zeroed();
            loop {
                if PeekMessageW(&mut msg, h, suggest::READY, suggest::READY, PM_REMOVE) != 0 {
                    break;
                }
                assert!(start.elapsed().as_secs() < 3, "no domain report");
                std::thread::sleep(std::time::Duration::from_millis(2));
            }
            println!(
                "report={} elapsed={}",
                msg.lParam,
                start.elapsed().as_millis()
            );
            assert_eq!(msg.lParam, 14);
            if mode == "late" {
                std::thread::sleep(std::time::Duration::from_millis(460));
            }
            DispatchMessageW(&msg);
            assert_eq!(STATE.with_borrow(|s| s.page), 0);
            assert_eq!(IsWindowVisible(h) != 0, mode != "dismiss");
            if mode != "dismiss" {
                assert_eq!(suggest::shortcut(0), Some(suggest::Shortcut::Page(1)));
                click(h, 54);
                assert_eq!(STATE.with_borrow(|s| s.page), 1);
            }
            BROWSER.set(null_mut());
            ShowWindow(h, SW_HIDE);
            DestroyWindow(h);
            return;
        }
        check_hook(h);
        if let Ok(case) = std::env::var("FD_PROGRAM_CASE") {
            assert!(base.join("FixturePrograms").is_dir());
            middle(h, 240, 240);
            assert_ne!(IsWindowVisible(h), 0);
            let edit = search::edit();
            assert_ne!(SetWindowTextW(edit, windows_sys::w!("  星河FD  ")), 0);
            let mut key: MSG = zeroed();
            key.hwnd = edit;
            key.message = WM_KEYDOWN;
            key.wParam = VK_RETURN as usize;
            key.lParam = 1;
            let mut keys = [0u8; 256];
            if case == "second" {
                keys[VK_SHIFT as usize] = 0x80;
            }
            assert_ne!(SetKeyboardState(keys.as_ptr()), 0);
            assert!(search::keys(h, &key));
            if case == "cancel" {
                assert_ne!(IsWindowVisible(h), 0);
                assert!(search::active());
            } else {
                assert_eq!(IsWindowVisible(h), 0);
                middle(h, 240, 240);
                assert!(!search::active());
                assert_eq!(GetWindowTextLengthW(edit), 0);
            }
            DestroyWindow(h);
            return;
        }
        if std::env::var_os("FD_NOTE_FIXTURE").is_some() {
            use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
                RegisterHotKey, UnregisterHotKey, MOD_NOREPEAT, VK_F1,
            };
            let owns_f1 = RegisterHotKey(h, 901, MOD_NOREPEAT, VK_F1 as u32) != 0;
            hotkeys::start(h);
            assert!(!hotkeys::active(6));
            if owns_f1 {
                UnregisterHotKey(h, 901);
            }
            if std::env::var("FD_NOTE_CASE").as_deref() == Ok("draft") {
                assert!(history::prepare(h));
                SendMessageW(h, TRAY, 1, WM_LBUTTONUP as isize);
                assert!(history::active() && IsWindowVisible(h) != 0);
                UpdateWindow(h);
                let edit = search::edit();
                assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-198")), 0);
                let dpi = popup::dpi(h) as i32;
                history::pointer(
                    h,
                    ((120 * dpi / 96) << 16 | (80 * dpi / 96)) as isize,
                    false,
                );
                assert!(
                    matches!(history::selected_content(),Some(store::Content::Text(t)) if t=="合成记录-198")
                );
                let mut msg: MSG = zeroed();
                msg.hwnd = edit;
                msg.message = WM_KEYDOWN;
                msg.wParam = VK_F2 as usize;
                msg.lParam = 1;
                assert!(search::keys(h, &msg));
                assert!(history::draft::active());
                assert_ne!(
                    SetWindowTextW(
                        history::draft::editor(),
                        windows_sys::w!("临时改稿 😀\r\n复核 12.5%")
                    ),
                    0
                );
                assert_eq!(GetActiveWindow(), h);
                assert_eq!(GetFocus(), history::draft::editor());
            }
            for (id, key) in [(7, b'N'), (8, b'H')] {
                assert!(hotkeys::active(id));
                assert_eq!(hotkeys::dispatch(id), id);
                assert!(!notes::helper_busy());
                let combo = ((key as isize) << 16) | 3;
                assert_ne!(PostMessageW(h, WM_HOTKEY, id, combo), 0);
                let mut msg = zeroed();
                assert_ne!(
                    PeekMessageW(&mut msg, h, WM_HOTKEY, WM_HOTKEY, PM_REMOVE),
                    0
                );
                DispatchMessageW(&msg);
                assert!(notes::helper_busy());
                let deadline = std::time::Instant::now() + std::time::Duration::from_secs(35);
                while notes::helper_busy() {
                    assert!(
                        std::time::Instant::now() < deadline,
                        "note helper timed out"
                    );
                    while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                    std::thread::sleep(std::time::Duration::from_millis(20));
                }
                assert!(base.join(format!("note-{id}.ok")).is_file());
            }
            hotkeys::release(h);
            assert!(!hotkeys::active(7) && !hotkeys::active(8));
            return;
        }
        layout::fixture_default_layout();
        middle(h, 20, 30);
        assert_ne!(IsWindowVisible(h), 0);
        UpdateWindow(h);
        let mut rect = zeroed();
        assert_ne!(GetWindowRect(h, &mut rect), 0);
        assert!(rect.left <= 20 && rect.top <= 30 && rect.right > 20 && rect.bottom > 30);
        let mut outside = zeroed();
        dismiss_on_outside_press(
            h,
            POINT {
                x: rect.left + 5,
                y: rect.top + 5,
            },
        );
        assert_eq!(
            PeekMessageW(&mut outside, h, OUTSIDE_CLICK, OUTSIDE_CLICK, PM_REMOVE),
            0
        );
        dismiss_on_outside_press(
            h,
            POINT {
                x: rect.right + 5,
                y: rect.top + 5,
            },
        );
        assert_ne!(
            PeekMessageW(&mut outside, h, OUTSIDE_CLICK, OUTSIDE_CLICK, PM_REMOVE),
            0
        );
        DispatchMessageW(&outside);
        assert_eq!(IsWindowVisible(h), 0);
        middle(h, 20, 30);
        DispatchMessageW(&outside);
        assert_ne!(IsWindowVisible(h), 0);
        let page = || STATE.with_borrow(|s| s.page);
        let initial = page();
        assert!(layout::count() >= 2);
        let wheel = |delta: i16| {
            SendMessageW(h, WM_MOUSEWHEEL, (delta as u16 as usize) << 16, 0);
            page()
        };
        assert_eq!(wheel(0), initial);
        for _ in 0..3 {
            assert_eq!(wheel(-30), initial);
        }
        assert_eq!(wheel(-30), (initial + 1) % layout::count());
        assert_eq!(wheel(120), initial);
        assert_eq!(wheel(-240), (initial + 2) % layout::count());
        assert_eq!(wheel(240), initial);
        assert_eq!(wheel(-90), initial);
        middle(h, 20, 30);
        middle(h, 20, 30);
        assert_eq!(wheel(-30), initial);
        assert_eq!(wheel(30), initial);
        SendMessageW(h, WM_MOUSEWHEEL, (0xff88usize) << 16, 0);
        assert_eq!(page(), (initial + 1) % layout::count());
        SendMessageW(h, WM_MOUSEWHEEL, 120 << 16, 0);
        assert_eq!(page(), initial);
        middle(h, 20, 30);
        assert_eq!(IsWindowVisible(h), 0);
        middle(h, 240, 240);
        assert_ne!(IsWindowVisible(h), 0);
        let edit = FindWindowExW(h, null_mut(), windows_sys::w!("EDIT"), null());
        assert!(!edit.is_null());
        assert_ne!(
            SetWindowTextW(edit, windows_sys::w!("  FlowDeck 中文  ")),
            0
        );
        assert!(search::active());
        SendMessageW(h, WM_MOUSEWHEEL, (0xff88usize) << 16, 0);
        assert_eq!(page(), initial);
        let mut keys = [0u8; 256];
        keys[VK_CONTROL as usize] = 0x80;
        assert_ne!(SetKeyboardState(keys.as_ptr()), 0);
        let mut key: MSG = zeroed();
        key.hwnd = edit;
        key.message = WM_KEYDOWN;
        key.wParam = VK_RETURN as usize;
        key.lParam = 1 << 30;
        assert!(search::keys(h, &key));
        assert_ne!(IsWindowVisible(h), 0);
        key.lParam = 1;
        assert!(search::keys(h, &key));
        assert_eq!(IsWindowVisible(h), 0);
        middle(h, 240, 240);
        assert!(!search::active());
        assert_eq!(GetWindowTextLengthW(edit), 0);
        SendMessageW(h, WM_KEYDOWN, VK_ESCAPE as usize, 0);
        assert_eq!(IsWindowVisible(h), 0);
        assert!(history::prepare(h));
        let tray_click = || SendMessageW(h, TRAY, 1, WM_LBUTTONUP as isize);
        // Switch directly without a WM_ACTIVATE hide between the two views.
        middle(h, 240, 240);
        assert!(!history::active() && IsWindowVisible(h) != 0);
        wheel(-90);
        assert_eq!(WHEEL_REMAINDER.get(), 90);
        tray_click();
        assert!(history::active() && IsWindowVisible(h) != 0);
        wheel(-30);
        assert_eq!(
            history::fixture_counts(),
            (205, 0, 0),
            "panel wheel leaked into history"
        );
        assert_eq!(WHEEL_REMAINDER.get(), 30);
        assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-198")), 0);
        middle(h, 240, 240);
        assert!(!history::active() && IsWindowVisible(h) != 0);
        assert_eq!(GetWindowTextLengthW(edit), 0);
        assert_eq!(WHEEL_REMAINDER.get(), 0);
        middle(h, 240, 240);
        assert_eq!(IsWindowVisible(h), 0);
        tray_click();
        assert!(history::active() && IsWindowVisible(h) != 0);
        UpdateWindow(h);
        let mouse_at = |msg, x, y| {
            let dpi = popup::dpi(h);
            let pt = view::px(x, dpi) as isize | ((view::px(y, dpi) as isize) << 16);
            SendMessageW(h, msg, 0, pt);
            UpdateWindow(h);
        };
        let click_at = |x, y| {
            mouse_at(WM_LBUTTONDOWN, x, y);
            mouse_at(WM_LBUTTONUP, x, y);
        };
        let double_delete = || {
            click_at(422, 117);
            mouse_at(WM_LBUTTONDBLCLK, 422, 117);
            mouse_at(WM_LBUTTONUP, 422, 117);
        };
        assert_eq!(history::fixture_counts(), (205, 0, 0));
        let phase = std::env::var("FD_HISTORY_PHASE").unwrap();
        if phase == "plain" || phase == "remote" {
            keys[VK_CONTROL as usize] = 0;
            assert_ne!(SetKeyboardState(keys.as_ptr()), 0);
            if phase == "remote" {
                remote_history(h, edit, click_at)
            } else {
                plain_history(h, edit, click_at)
            };
            DestroyWindow(h);
            return;
        }
        if phase == "draft" {
            // Stop at the clipboard boundary even when a regression selects
            // an unexpected row. No system clipboard writes in this fixture.
            PASTE_PROBE.set(Some(Vec::new()));
            history::fixture_pin_drag_and_hover(h);
            assert!(PASTE_PROBE.with_borrow(|p| p.as_ref().unwrap().is_empty()));
            click_at(80, 352);
            assert_eq!(history::fixture_counts().1, 6);
            click_at(163, 404);
            assert_eq!(history::fixture_counts().1, 13);
            click_at(42, 404);
            assert_eq!(history::fixture_counts().1, 6);
            let row_double = || {
                mouse_at(WM_LBUTTONDBLCLK, 80, 120);
                mouse_at(WM_LBUTTONUP, 80, 120);
            };
            let count = || PASTE_PROBE.with_borrow(|p| p.as_ref().unwrap().len());
            SetWindowTextW(edit, windows_sys::w!("合成记录-19"));
            click_at(80, 120);
            history::fixture_swap_first_two(h);
            assert_eq!(history::fixture_counts().1, 1);
            row_double();
            assert_eq!(count(), 0, "pasted after a history reorder");
            assert_eq!(history::fixture_counts().1, 1);
            history::fixture_swap_first_two(h);
            assert_eq!(history::fixture_counts().1, 0);
            SetWindowTextW(edit, windows_sys::w!("合成记录-198"));
            click_at(80, 120);
            SetWindowTextW(edit, windows_sys::w!("合成记录-196"));
            assert_eq!(history::fixture_counts().0, 1);
            row_double();
            assert_eq!(count(), 0, "double click pasted a different record");
            click_at(80, 120);
            row_double();
            assert_eq!(count(), 1);
            row_double();
            assert_eq!(count(), 1, "a second double-click reused an old release");
            SetWindowTextW(edit, windows_sys::w!("合成记录-198"));
            mouse_at(WM_LBUTTONDOWN, 300, 335);
            SetWindowTextW(edit, windows_sys::w!("合成记录-196"));
            mouse_at(WM_LBUTTONUP, 300, 335);
            assert_eq!(
                count(),
                1,
                "paste button used a record selected after the press"
            );
            click_at(300, 335);
            assert_eq!(count(), 2);
            let mut enter: MSG = zeroed();
            enter.hwnd = edit;
            enter.message = WM_KEYDOWN;
            enter.wParam = VK_RETURN as usize;
            enter.lParam = 1 << 30;
            assert!(search::keys(h, &enter));
            assert_eq!(count(), 2);
            enter.lParam = 1;
            assert!(search::keys(h, &enter));
            assert_eq!(count(), 3);
            assert!(PASTE_PROBE
                .take()
                .unwrap()
                .iter()
                .all(|item| matches!(item,store::Content::Text(s) if s=="合成记录-196")));
            click_at(132, 75);
            SetWindowTextW(edit, windows_sys::w!("3x2"));
            click_at(80, 120);
            PASTE_PROBE.set(Some(Vec::new()));
            row_double();
            click_at(320, 180);
            mouse_at(WM_LBUTTONDBLCLK, 320, 180);
            mouse_at(WM_LBUTTONUP, 320, 180);
            click_at(300, 335);
            let images = PASTE_PROBE.take().unwrap();
            assert_eq!(images.len(), 3);
            assert!(images.iter().all(|item| matches!(
                item,
                store::Content::Image {
                    width: 3,
                    height: 2,
                    ..
                }
            )));
            click_at(38, 75);
            SetWindowTextW(edit, windows_sys::w!(""));
            wheel(-60);
            assert_eq!(history::fixture_counts(), (205, 0, 0));
            wheel(-180);
            assert_eq!(history::fixture_counts(), (205, 2, 0));
            wheel(240);
            assert_eq!(history::fixture_counts(), (205, 0, 0));
            keys[VK_CONTROL as usize] = 0;
            assert_ne!(SetKeyboardState(keys.as_ptr()), 0);
            click_at(86, 75);
            assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-198")), 0);
            click_at(80, 120);
            let press = |hwnd, vk: u16, repeat| {
                let mut msg: MSG = zeroed();
                msg.hwnd = hwnd;
                msg.message = WM_KEYDOWN;
                msg.wParam = vk as usize;
                msg.lParam = if repeat { 1 << 30 } else { 1 };
                assert!(search::keys(h, &msg));
            };
            let draft_text = || {
                let mut buf = [0u16; 128];
                let n = GetWindowTextW(history::draft::editor(), buf.as_mut_ptr(), 128);
                String::from_utf16(&buf[..n as usize]).unwrap()
            };
            press(edit, VK_F2, false);
            assert_eq!(draft_text(), "合成记录-198");
            let field = history::draft::editor();
            assert_ne!(
                SetWindowTextW(field, windows_sys::w!("  临时 😀 \r\n  \r\n 测试  ")),
                0
            );
            click_at(250, 350);
            assert_eq!(draft_text(), "临时 😀 测试");
            click_at(360, 350);
            assert_eq!(draft_text(), "合成记录-198");
            assert_ne!(SetWindowTextW(field, windows_sys::w!("未保存")), 0);
            press(field, VK_ESCAPE, false);
            assert!(!history::draft::active());
            press(edit, VK_ESCAPE, true);
            assert_eq!(history::fixture_counts(), (1, 0, 1));
            click_at(320, 180);
            assert!(!history::draft::active());
            click_at(340, 117);
            assert_eq!(draft_text(), "合成记录-198");
            click_at(60, 400);
            assert!(!history::draft::active());
            press(edit, VK_ESCAPE, false);
            press(edit, VK_ESCAPE, true);
            assert_eq!(history::fixture_counts(), (103, 0, 1));
            assert!(history::active());
            press(edit, VK_ESCAPE, false);
            assert!(!history::active());
            DestroyWindow(h);
            return;
        }
        if phase == "unpin" {
            click_at(184, 75);
            assert_eq!(history::fixture_counts(), (7, 0, 3));
            key.wParam = b'P' as usize;
            for (y, remaining) in [(120, 6), (120, 5)] {
                click_at(80, y);
                let item = history::selected_content().unwrap();
                if remaining == 6 {
                    assert!(
                        matches!(item,store::Content::Image{bgra,..} if bgra==[199,22,30,255].repeat(6))
                    );
                } else {
                    assert!(matches!(item,store::Content::Text(t) if t=="合成记录-198"));
                }
                assert_ne!(SetKeyboardState(keys.as_ptr()), 0);
                key.lParam = 1;
                assert!(search::keys(h, &key));
                key.lParam = 1 << 30;
                assert!(search::keys(h, &key));
                assert_eq!(history::fixture_counts(), (remaining, 0, 3));
                assert!(history::selected_content().is_none());
            }
            tray_click();
            DestroyWindow(h);
            return;
        }
        if phase == "delete" {
            click_at(86, 75);
            assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-19")), 0);
            assert_eq!(history::fixture_counts(), (5, 0, 1));
            double_delete();
            assert_eq!(history::fixture_counts(), (4, 0, 1));
            click_at(184, 75);
            assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-204")), 0);
            double_delete();
            assert_eq!(history::fixture_counts(), (1, 0, 3));
            assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-202")), 0);
            click_at(422, 117);
            assert_eq!(history::fixture_counts(), (1, 0, 3));
            click_at(422, 117);
            assert_eq!(history::fixture_counts(), (0, 0, 3));
            tray_click();
            DestroyWindow(h);
            return;
        }
        click_at(86, 75);
        assert_eq!(history::fixture_counts(), (103, 0, 1));
        assert_ne!(SetWindowTextW(edit, windows_sys::w!("合成记录-198")), 0);
        assert_eq!(history::fixture_counts(), (1, 0, 1));
        click_at(80, 120);
        assert!(
            matches!(history::selected_content(),Some(store::Content::Text(t)) if t=="合成记录-198")
        );
        click_at(389, 117);
        assert_ne!(SetWindowTextW(edit, windows_sys::w!("")), 0);
        click_at(132, 75);
        assert_ne!(SetWindowTextW(edit, windows_sys::w!("3x2")), 0);
        assert_eq!(history::fixture_counts(), (102, 0, 2));
        click_at(158, 405);
        assert_eq!(history::fixture_counts(), (102, 7, 2));
        click_at(41, 405);
        click_at(80, 197);
        assert!(
            matches!(history::selected_content(),Some(store::Content::Image {width:3,height:2,bgra}) if bgra==[199,22,30,255].repeat(6))
        );
        click_at(389, 117);
        click_at(184, 75);
        assert_eq!(history::fixture_counts(), (3, 0, 3));
        assert_ne!(SetWindowTextW(edit, windows_sys::w!("")), 0);
        assert_eq!(history::fixture_counts(), (7, 0, 3));
        assert_ne!(SetWindowTextW(edit, windows_sys::w!("历史测试")), 0);
        middle(h, 240, 240);
        assert!(!history::active() && IsWindowVisible(h) != 0);
        assert_eq!(GetWindowTextLengthW(edit), 0);
        tray_click();
        assert!(history::active() && IsWindowVisible(h) != 0);
        tray_click();
        assert!(!history::active() && IsWindowVisible(h) == 0);
        DestroyWindow(h);
    }
}
