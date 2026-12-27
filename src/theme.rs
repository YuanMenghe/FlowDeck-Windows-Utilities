//! Tray theme preference. Read Windows app colors only when following the system.
use super::*;
use std::{cell::Cell, fs, path::PathBuf};
use windows_sys::Win32::System::Registry::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Mode {
    Light,
    Dark,
    System,
}
impl Mode {
    fn resolve(self, system: impl FnOnce() -> bool) -> bool {
        match self {
            Self::Light => false,
            Self::Dark => true,
            Self::System => system(),
        }
    }
    fn text(self) -> &'static str {
        match self {
            Self::Light => "light",
            Self::Dark => "dark",
            Self::System => "system",
        }
    }
}
fn path() -> Option<PathBuf> {
    let base = PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
    base.is_absolute().then(|| base.join("FlowDeck/theme.txt"))
}
fn read() -> Mode {
    match path().and_then(|p| fs::read_to_string(p).ok()).as_deref() {
        Some("dark") => Mode::Dark,
        Some("system") => Mode::System,
        _ => Mode::Light,
    }
}
fn system_dark() -> bool {
    let mut light = 1u32;
    let mut bytes = 4u32;
    let status = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            windows_sys::w!("Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize"),
            windows_sys::w!("AppsUseLightTheme"),
            RRF_RT_REG_DWORD,
            null_mut(),
            (&mut light as *mut u32).cast(),
            &mut bytes,
        )
    };
    status == 0 && light == 0
}
thread_local! {
    static ACTIVE:Cell<(Mode,bool)>=Cell::new({let mode=read(); (mode,mode.resolve(system_dark))});
}
pub fn dark() -> bool {
    ACTIVE.get().1
}
pub unsafe fn refresh(h: HWND) {
    let mode = ACTIVE.get().0;
    ACTIVE.set((mode, mode.resolve(system_dark)));
    RedrawWindow(h, null(), null_mut(), RDW_INVALIDATE | RDW_ALLCHILDREN);
}
pub unsafe fn append(menu: HMENU) {
    let sub = CreatePopupMenu();
    if sub.is_null() {
        return;
    }
    let active = ACTIVE.get().0;
    for (id, mode, text) in [
        (111, Mode::Light, language::wide!("浅色", "Light")),
        (112, Mode::Dark, language::wide!("深色", "Dark")),
        (
            113,
            Mode::System,
            language::wide!("跟随系统", "Use system setting"),
        ),
    ] {
        AppendMenuW(
            sub,
            MF_STRING | if active == mode { MF_CHECKED } else { 0 },
            id,
            text,
        );
    }
    if AppendMenuW(
        menu,
        MF_POPUP,
        sub as usize,
        language::wide!("动作盘和剪贴板外观", "Action panel and clipboard theme"),
    ) == 0
    {
        DestroyMenu(sub);
    }
}
fn save(mode: Mode) -> std::io::Result<()> {
    use std::io::Write;
    let p = path().ok_or_else(|| std::io::Error::other("profile unavailable"))?;
    fs::create_dir_all(p.parent().unwrap())?;
    let tmp = p.with_extension(format!("{}.tmp", std::process::id()));
    let mut f = fs::File::create_new(&tmp)?;
    let result = (|| {
        f.write_all(mode.text().as_bytes())?;
        f.sync_all()?;
        drop(f);
        fs::rename(&tmp, p)
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}
pub unsafe fn choose(h: HWND, id: i32) {
    let mode = match id {
        111 => Mode::Light,
        112 => Mode::Dark,
        113 => Mode::System,
        _ => return,
    };
    if save(mode).is_err() {
        resident::paste_notice(
            h,
            language::text(
                "无法保存外观设置，已保留原配色。",
                "Could not save the theme. Previous colors kept.",
            ),
        );
        return;
    }
    ACTIVE.set((mode, false));
    refresh(h);
}
pub unsafe fn edit(dc: HDC) -> isize {
    let bg = 0x002c2119;
    SetTextColor(dc, 0x00fbf3ed);
    SetBkColor(dc, bg);
    SetDCBrushColor(dc, bg);
    GetStockObject(DC_BRUSH) as isize
}
#[test]
#[ignore = "run from verify_theme.py with a disposable profile"]
fn render_modes() {
    let base = std::env::current_dir().unwrap();
    assert_eq!(path().unwrap(), base.join("profile/FlowDeck/theme.txt"));
    if std::env::var_os("FD_THEME_RESTART").is_some() {
        assert!(dark());
        return;
    }
    assert_eq!(read(), Mode::Light);
    for mode in [
        Mode::Light,
        Mode::Dark,
        Mode::System,
        Mode::Light,
        Mode::Dark,
    ] {
        save(mode).unwrap();
        assert_eq!(read(), mode);
        ACTIVE.set((mode, mode.resolve(system_dark)));
        unsafe {
            let menu = CreatePopupMenu();
            append(menu);
            let sub = GetSubMenu(menu, 0);
            assert!(!sub.is_null());
            for i in 0..3 {
                assert_eq!(
                    GetMenuState(sub, i, MF_BYPOSITION) & MF_CHECKED != 0,
                    i == mode as u32
                );
            }
            DestroyMenu(menu);
        }
        crate::slint_ui::render_fixture(mode.text(), mode.resolve(system_dark));
    }
    ACTIVE.set((Mode::Light, false));
    language::test_english(true);
    crate::slint_ui::render_fixture("english", false);
    crate::slint_ui::render_fixture("english-files", false);
    language::test_english(false);
    crate::slint_ui::render_fixture("restored", false);
}

#[test]
fn resolve_mode() {
    assert!(!Mode::Light.resolve(|| panic!()));
    assert!(Mode::Dark.resolve(|| panic!()));
    assert!(Mode::System.resolve(|| true));
    assert!(!Mode::System.resolve(|| false));
}
