//! The power request belongs to the window thread. Do not move it to a worker.
use std::cell::Cell;
use windows_sys::Win32::System::Power::{
    SetThreadExecutionState, ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Mode {
    Off,
    Background,
    Display,
}
use Mode::*;
thread_local! { static ACTIVE: Cell<Mode> = const { Cell::new(Off) }; }

fn change(active: &Cell<Mode>, on: Mode, apply: impl FnOnce(u32) -> u32) -> Result<Mode, ()> {
    if active.get() == on {
        return Ok(on);
    }
    let flags = match on {
        Display => ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED,
        Background => ES_CONTINUOUS | ES_SYSTEM_REQUIRED,
        Off => ES_CONTINUOUS,
    };
    if apply(flags) == 0 {
        return Err(());
    }
    active.set(on);
    Ok(on)
}

fn set(on: Mode) -> Result<Mode, ()> {
    ACTIVE.with(|active| {
        change(active, on, |flags| unsafe {
            SetThreadExecutionState(flags)
        })
    })
}

pub unsafe fn menu(h: windows_sys::Win32::Foundation::HWND) {
    use windows_sys::Win32::UI::WindowsAndMessaging::*;
    let english = crate::language::english();
    let options = [
        (
            Background,
            "允许自动关屏，后台继续运行",
            "Keep awake · allow display timeout",
        ),
        (Display, "保持屏幕常亮", "Keep awake · keep display on"),
        (
            Off,
            "关闭防休眠，按系统设置运行",
            "Off · use Windows settings",
        ),
    ];
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return;
    }
    for (i, &(mode, zh, en)) in options.iter().enumerate() {
        let label: Vec<_> = (if english { en } else { zh })
            .encode_utf16()
            .chain([0])
            .collect();
        let flags = if ACTIVE.get() == mode {
            MF_CHECKED
        } else {
            MF_UNCHECKED
        };
        AppendMenuW(menu, flags, i + 1, label.as_ptr());
    }
    let mut p = std::mem::zeroed();
    GetCursorPos(&mut p);
    let selected = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_NONOTIFY,
        p.x,
        p.y,
        0,
        h,
        std::ptr::null(),
    );
    DestroyMenu(menu);
    if selected <= 0 {
        return;
    }
    if let Some(&(mode, zh, en)) = options.get(selected as usize - 1) {
        ShowWindow(h, SW_HIDE);
        let text = match (set(mode), english) {
            (Ok(_), true) => en,
            (Ok(_), false) => zh,
            (Err(_), true) => "Keep awake failed · state unchanged",
            (Err(_), false) => "防休眠切换失败，状态未变",
        };
        crate::resident::paste_notice(h, text);
    }
}

pub fn release() {
    let _ = set(Off);
}

#[cfg(feature = "slint-ui")]
pub fn status() -> &'static str {
    match (ACTIVE.get(), crate::language::english()) {
        (Background, true) => "Background",
        (Display, true) => "Display on",
        (Off, true) => "Off",
        (Background, false) => "后台运行",
        (Display, false) => "屏幕常亮",
        (Off, false) => "已关闭",
    }
}

#[test]
fn failed_requests_do_not_change_status() {
    let state = Cell::new(Off);
    assert_eq!(change(&state, Off, |_| panic!()), Ok(Off));
    assert!(change(&state, Display, |_| 0).is_err());
    assert_eq!(state.get(), Off);
    assert_eq!(
        change(&state, Display, |flags| {
            assert_eq!(
                flags,
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            );
            ES_CONTINUOUS
        }),
        Ok(Display)
    );
    assert!(change(&state, Off, |_| 0).is_err());
    assert_eq!(state.get(), Display);
    assert_eq!(
        change(&state, Background, |flags| {
            assert_eq!(flags, ES_CONTINUOUS | ES_SYSTEM_REQUIRED);
            ES_CONTINUOUS
        }),
        Ok(Background)
    );
}

#[test]
fn real_thread_roundtrip() {
    std::thread::spawn(|| {
        assert_eq!(set(Display), Ok(Display));
        assert_eq!(set(Background), Ok(Background));
        let before = unsafe { SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) };
        assert_eq!(
            before & (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED),
            ES_SYSTEM_REQUIRED
        );
        release();
        assert_eq!(ACTIVE.get(), Off);
        let prior = unsafe { SetThreadExecutionState(ES_CONTINUOUS) };
        assert_ne!(prior, 0);
        assert_eq!(prior & (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED), 0);
    })
    .join()
    .unwrap();
}
