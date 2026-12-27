//! Two real Windows processes, no SendInput, clipboard reads or production profile.
use super::*;
use std::io::{BufRead, Write};
use std::process::{Command, Stdio};

#[test]
fn screenshot_keys_recover_independently() {
    let _keys = SCREENSHOT_TEST_KEYS.lock().unwrap();
    let mods = CTRL_ALT | MOD_SHIFT;
    let mut cfg = defaults().map(|(k, _)| (k, false));
    cfg[2] = ((mods, VK_F9 as u32), true);
    cfg[3] = ((mods, VK_F10 as u32), true);
    CONFIG.set(cfg);
    STATE_KEYS.set(cfg.map(|(_, on)| if on { Status::Pending } else { Status::Off }));
    unsafe {
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            0,
            0,
            0,
            0,
            0,
            HWND_MESSAGE,
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!h.is_null());
        assert_ne!(RegisterHotKey(h, 910, mods, VK_F9 as u32), 0);
        assert_ne!(RegisterHotKey(h, 911, mods, VK_F10 as u32), 0);
        retry(h, false);
        assert!(!active(4) && !active(6));
        assert_ne!(UnregisterHotKey(h, 910), 0);
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(10);
        while !active(4) {
            assert!(std::time::Instant::now() < deadline);
            let mut msg: MSG = std::mem::zeroed();
            if PeekMessageW(&mut msg, h, WM_TIMER, WM_TIMER, PM_REMOVE) != 0
                && msg.wParam == PRIMARY_RETRY
            {
                recover_primary(h);
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        assert!(!active(6) && screenshot_label().contains("Ctrl+Alt+Shift+F9"));
        assert_ne!(UnregisterHotKey(h, 911), 0);
        recover_primary(h);
        assert!(active(6) && active(4));
        assert_eq!(KillTimer(h, PRIMARY_RETRY), 0);
        assert_eq!(CONFIG.get(), cfg);
        release(h);
        // Only the backup is enabled. A stale timer must not acquire the primary.
        let mut states = [Status::Off; 6];
        states[2] = Status::Pending;
        STATE_KEYS.set(states);
        assert!(schedule_capture(h));
        recover_primary(h);
        assert!(active(4) && !active(6));
        assert_eq!(KillTimer(h, PRIMARY_RETRY), 0);
        release(h);
        recover_primary(h);
        assert!(!active(4) && !active(6));
        assert_ne!(DestroyWindow(h), 0);
        CONFIG.set(defaults());
    }
}

unsafe fn verify_menu(pending: bool) {
    let menu = CreatePopupMenu();
    assert!(!menu.is_null());
    submenu(menu);
    let sub = GetSubMenu(menu, 0);
    assert!(!sub.is_null());
    let item = |id| {
        let mut buf = [0u16; 128];
        let n = GetMenuStringW(sub, id, buf.as_mut_ptr(), 128, MF_BYCOMMAND);
        assert!(n > 0);
        String::from_utf16(&buf[..n as usize]).unwrap()
    };
    let expected = if pending { "未注册" } else { "已注册" };
    assert_eq!(
        item(104),
        format!("思源收藏    Ctrl+Alt+Shift+F6\t{expected}")
    );
    assert_eq!(item(105), "思源分享    Ctrl+Alt+Shift+F7\t已注册");
    assert!(item(103).ends_with("已关闭"));
    assert_eq!(item(18), "重试未注册项");
    assert_eq!(
        GetMenuState(sub, 18, MF_BYCOMMAND) & MF_GRAYED == 0,
        pending
    );
    assert_ne!(DestroyMenu(menu), 0);
}

#[test]
fn cross_process_notes_keys() {
    const OWNER: &str = "FLOWDECK_TEST_NOTE_KEY_OWNER";
    let mods = CTRL_ALT | MOD_SHIFT;
    let first = VK_F6 as u32;
    let second = VK_F7 as u32;
    if std::env::var_os(OWNER).is_some() {
        unsafe {
            assert_ne!(RegisterHotKey(null_mut(), 901, mods, first), 0);
            println!("registered-test-key");
            std::io::stdout().flush().unwrap();
            let mut line = String::new();
            std::io::stdin().read_line(&mut line).unwrap();
            assert_ne!(UnregisterHotKey(null_mut(), 901), 0);
        }
        return;
    }
    let mut owner = Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            "hotkeys::integration::cross_process_notes_keys",
            "--nocapture",
        ])
        .env(OWNER, "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut output = std::io::BufReader::new(owner.stdout.take().unwrap());
    let mut line = String::new();
    while !line.contains("registered-test-key") {
        line.clear();
        assert_ne!(
            output.read_line(&mut line).unwrap(),
            0,
            "owner failed to register"
        );
    }
    let mut cfg = defaults().map(|(k, _)| (k, false));
    cfg[4] = ((mods, first), true);
    cfg[5] = ((mods, second), true);
    CONFIG.set(cfg);
    let mut states = cfg.map(|(_, on)| if on { Status::Pending } else { Status::Off });
    unsafe {
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            0,
            0,
            0,
            0,
            0,
            HWND_MESSAGE,
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!h.is_null());
        register(&mut states, None, |id, m, k| {
            RegisterHotKey(h, id as i32, m, k) != 0
        });
        STATE_KEYS.set(states);
        assert!(!active(7) && active(8));
        verify_menu(true);
        drop(owner.stdin.take());
        assert!(owner.wait().unwrap().success());
        retry(h, false);
        assert!(active(7) && active(8));
        verify_menu(false);
        for (id, key) in [(7, first), (8, second)] {
            assert_eq!(RegisterHotKey(null_mut(), 902, mods, key), 0);
            let data = ((key << 16) | (mods & !MOD_NOREPEAT)) as isize;
            assert_ne!(PostMessageW(h, WM_HOTKEY, id, data), 0);
            let mut msg: MSG = std::mem::zeroed();
            assert_ne!(
                PeekMessageW(&mut msg, h, WM_HOTKEY, WM_HOTKEY, PM_REMOVE),
                0
            );
            assert_eq!(dispatch(msg.wParam), id);
            assert_eq!(msg.lParam, data);
        }
        release(h);
        assert_ne!(DestroyWindow(h), 0);
        for key in [first, second] {
            assert_ne!(RegisterHotKey(null_mut(), 902, mods, key), 0);
            assert_ne!(UnregisterHotKey(null_mut(), 902), 0);
        }
    }
    CONFIG.set(defaults());
}
