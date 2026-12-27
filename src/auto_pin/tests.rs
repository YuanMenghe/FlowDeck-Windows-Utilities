use super::*;
use std::{
    io::{BufRead, BufReader, Write},
    process::{Child, Command, Stdio},
};

#[test]
fn child_window() {
    if std::env::var_os("FLOWDECK_AUTO_PIN_FIXTURE").is_none() {
        return;
    }
    unsafe {
        let caption: Vec<u16> = std::env::var("FLOWDECK_FIXTURE_TITLE")
            .unwrap_or_default()
            .encode_utf16()
            .chain([0])
            .collect();
        let position = std::env::var("FLOWDECK_FIXTURE_POSITION").unwrap_or_default();
        let (x, y) = position
            .split_once(',')
            .and_then(|(x, y)| Some((x.parse().ok()?, y.parse().ok()?)))
            .unwrap_or((-30000, -30000));
        let t = CreateWindowExW(
            if std::env::var_os("FLOWDECK_FIXTURE_TOP").is_some() {
                WS_EX_TOPMOST
            } else {
                0
            },
            windows_sys::w!("STATIC"),
            caption.as_ptr(),
            WS_POPUP,
            x,
            y,
            2,
            2,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!t.is_null());
        ShowWindow(t, SW_SHOWNOACTIVATE);
        println!("\nTEST_HWND={}", t as usize);
        std::io::stdout().flush().unwrap();
        SetTimer(t, 1, 20000, None);
        let mut msg = zeroed();
        while IsWindow(t) != 0 && GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            if msg.message == WM_TIMER {
                break;
            }
            DispatchMessageW(&msg);
        }
    }
}
struct Window(Child, HWND);
impl Window {
    fn spawn() -> Self {
        Self::create(false)
    }
    fn create(top: bool) -> Self {
        Self::named(top, "")
    }
    fn named(top: bool, title: &str) -> Self {
        Self::create_at(top, title, None)
    }
    fn create_at(top: bool, title: &str, position: Option<(i32, i32)>) -> Self {
        let mut command = Command::new(std::env::current_exe().unwrap());
        command.env("FLOWDECK_FIXTURE_TITLE", title);
        command.env_remove("FLOWDECK_FIXTURE_POSITION");
        if let Some((x, y)) = position {
            command.env("FLOWDECK_FIXTURE_POSITION", format!("{x},{y}"));
        }
        command.env_remove("FLOWDECK_FIXTURE_TOP");
        if top {
            command.env("FLOWDECK_FIXTURE_TOP", "1");
        }
        let mut child = command
            .args(["--exact", "auto_pin::tests::child_window", "--nocapture"])
            .env("FLOWDECK_AUTO_PIN_FIXTURE", "1")
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let t = BufReader::new(child.stdout.as_mut().unwrap())
            .lines()
            .map_while(Result::ok)
            .find_map(|s| s.strip_prefix("TEST_HWND=")?.parse::<usize>().ok())
            .unwrap() as HWND;
        unsafe {
            let mut pid = 0;
            GetWindowThreadProcessId(t, &mut pid);
            assert_eq!(pid, child.id());
        }
        Self(child, t)
    }
    #[track_caller]
    fn check_top(&self, expected: bool) {
        // Exercise the same first refresh and timer tick as the tray process.
        if expected {
            unsafe {
                if GetPropW(self.1, actions::MARK) as usize == 2 {
                    assert!(deskpin::refresh_pin(self.1));
                }
                if GetPropW(self.1, actions::MARK) as usize == 3 {
                    std::thread::sleep(std::time::Duration::from_millis(250));
                    assert!(deskpin::refresh_pin(self.1));
                }
            }
        }
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
        loop {
            let top = unsafe { GetWindowLongW(self.1, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST != 0 };
            if top == expected {
                return;
            }
            assert!(
                std::time::Instant::now() < deadline,
                "child {} did not reach topmost={expected}",
                self.0.id()
            );
            std::thread::sleep(std::time::Duration::from_millis(5));
        }
    }
}
impl Drop for Window {
    fn drop(&mut self) {
        unsafe {
            PostMessageW(self.1, WM_CLOSE, 0, 0);
        }
        let _ = self.0.wait();
    }
}

#[test]
#[ignore = "isolated desktop fixture"]
fn picker_uses_release_event_coordinates() {
    unsafe {
        let owner = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            2,
            2,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!owner.is_null());
        let saved = WIN.replace(owner);
        let coordinates = [
            (123, 105),
            (
                GetSystemMetrics(SM_XVIRTUALSCREEN) + 21,
                GetSystemMetrics(SM_YVIRTUALSCREEN) + 25,
            ),
        ];
        for (x, y) in coordinates {
            let target = Window::create_at(false, "FlowDeck release target", Some((x, y)));
            assert_eq!(WindowFromPoint(POINT { x, y }), target.1);
            deskpin::choose(owner);
            let picker = FindWindowW(windows_sys::w!("FlowDeck.WindowPins"), null());
            assert!(!picker.is_null());
            let mut pid = 0;
            GetWindowThreadProcessId(picker, &mut pid);
            assert_eq!(pid, std::process::id());
            let mut pt = POINT { x, y };
            assert_ne!(ScreenToClient(picker, &mut pt), 0);
            let point = (pt.x as u16 as isize) | ((pt.y as u16 as isize) << 16);
            SendMessageW(picker, WM_LBUTTONUP, 0, point);
            assert_eq!(IsWindow(picker), 0);
            assert!(deskpin::badge_for(target.1).is_some());
            deskpin::sync(owner);
            target.check_top(true);
            deskpin::clear(owner);
            target.check_top(false);
        }
        WIN.set(saved);
        DestroyWindow(owner);
    }
}

#[test]
fn manual_actions_track_badges_and_cleanup() {
    unsafe {
        let owner = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            2,
            2,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!owner.is_null());
        let a = Window::spawn();
        let b = Window::spawn();
        let other = Window::create(true);

        assert!(deskpin::toggle(owner, a.1));
        assert!(deskpin::toggle(owner, b.1));
        assert!(!deskpin::toggle(owner, other.1));
        assert!(deskpin::badge_for(a.1).is_some());
        assert!(deskpin::badge_for(b.1).is_some());
        assert!(deskpin::badge_for(other.1).is_none());
        a.check_top(true);
        b.check_top(true);
        other.check_top(true);

        assert!(deskpin::toggle(owner, a.1));
        a.check_top(false);
        b.check_top(true);
        assert!(deskpin::badge_for(a.1).is_none());
        assert!(deskpin::toggle(owner, a.1));
        let closed = b.1;
        drop(b);
        deskpin::sync(owner);
        assert!(deskpin::badge_for(closed).is_none());
        deskpin::clear(owner);
        a.check_top(false);
        other.check_top(true);
        assert!(deskpin::badge_for(a.1).is_none());
        DestroyWindow(owner);
    }
}

#[test]
fn relaunch_and_manual_override() {
    unsafe {
        let a = Window::spawn();
        let rule = rules::identify(a.1).unwrap();
        let set = Rules::from([rule.clone()]);
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("fd-autopin-{}-{nonce}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("pins.tsv");
        let opt = dir.join("auto-pin.local");
        rules::store(&path, &set).unwrap();
        assert!(approved(&path).is_none());
        rules::store(&opt, &set).unwrap();
        assert!(start(approved(&path).unwrap()));
        assert!(apply(a.1));
        a.check_top(true);
        assert!(!apply(a.1));
        assert!(STATE.with_borrow_mut(|s| actions::pin(a.1, &mut s.pins)));
        a.check_top(false);
        assert!(!apply(a.1));
        drop(a);
        let b = Window::spawn();
        assert!(apply(b.1));
        b.check_top(true);
        let manual = Window::spawn();
        assert_ne!(SetPropW(manual.1, actions::MARK, 2usize as _), 0);
        assert!(!apply(manual.1));
        manual.check_top(false);
        RemovePropW(manual.1, actions::MARK);
        assert!(STATE.with_borrow_mut(|s| actions::pin(manual.1, &mut s.pins)));
        assert!(!apply(manual.1));
        manual.check_top(true);
        let other = Window::create(true);
        other.check_top(true);
        assert!(!apply(other.1));
        assert!(valid(&path));
        let different = Rules::from([Rule(rule.0, "OtherClass".into())]);
        rules::store(&path, &different).unwrap();
        assert!(!valid(&path));
        shutdown();
        assert!(!enabled());
        b.check_top(false);
        assert!(!apply(b.1));
        manual.check_top(true);
        other.check_top(true);
        actions::restore(&[manual.1]);
        manual.check_top(false);
        other.check_top(true);
        assert!(approved(&path).is_none());
        assert!(start(different));
        assert!(!apply(b.1));
        shutdown();
        drop(b);
        drop(other);
        drop(manual);
        let title = "工作样本 甲 📎 — Word";
        let first = Window::named(false, title);
        let second = Window::named(false, "工作样本 乙 📎 — Word");
        let base = rules::identify(first.1).unwrap();
        assert_eq!(rules::identify(second.1), Some(base.clone()));
        let key = rules::title_key(first.1, &base).unwrap();
        assert_eq!(
            key.1,
            format!(
                "@fd1:e10c8511d23654b6be077c6a6aeb746e6e0ac431d43c1a2f404a113c831f3872:{}",
                base.1
            )
        );
        let precise = Rules::from([key.clone()]);
        assert!(rules::matching(second.1, base.clone(), &precise).is_none());
        assert!(!key.description().contains("工作样本"));
        rules::store(&path, &precise).unwrap();
        assert!(!std::fs::read_to_string(&path).unwrap().contains("工作样本"));
        assert!(approved(&path).is_none());
        rules::store(&opt, &precise).unwrap();
        drop(first);
        let reopened = Window::named(false, title);
        assert_eq!(
            rules::matching(reopened.1, base.clone(), &precise),
            Some(key)
        );
        assert!(start(approved(&path).unwrap()));
        assert!(!apply(second.1));
        assert!(apply(reopened.1));
        reopened.check_top(true);
        second.check_top(false);
        shutdown();
        reopened.check_top(false);
        std::fs::remove_file(path).unwrap();
        std::fs::remove_file(opt).unwrap();
        std::fs::remove_dir(dir).unwrap();
    }
}
