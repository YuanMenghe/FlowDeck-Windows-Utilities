//! Elevation is opt-in per Windows user and executable. No resident helper.
use super::*;
use std::os::windows::process::CommandExt;
use windows_sys::Win32::UI::Shell::{IsUserAnAdmin, ShellExecuteW};

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Mode {
    Normal,
    Manual,
    Login,
}

pub fn elevated() -> bool {
    unsafe { IsUserAnAdmin() != 0 }
}
fn decode(value: &str, exe: &Path) -> Mode {
    match value.split_once('|') {
        Some((kind, path)) if Path::new(path) == exe => match kind {
            "manual" => Mode::Manual,
            "login" => Mode::Login,
            _ => Mode::Normal,
        },
        _ => Mode::Normal,
    }
}
pub fn mode() -> Mode {
    let Ok(exe) = std::env::current_exe() else {
        return Mode::Normal;
    };
    let mut data = [0u16; 512];
    let mut bytes = size_of_val(&data) as u32;
    let result = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            windows_sys::w!("Software\\FlowDeck"),
            windows_sys::w!("AdminMode"),
            RRF_RT_REG_SZ,
            null_mut(),
            data.as_mut_ptr().cast(),
            &mut bytes,
        )
    };
    if result != ERROR_SUCCESS || bytes < 2 {
        return Mode::Normal;
    }
    decode(
        &String::from_utf16_lossy(&data[..bytes as usize / 2 - 1]),
        &exe,
    )
}
pub fn needs_elevation() -> bool {
    !elevated() && mode() != Mode::Normal
}
fn runas(h: HWND, arg: &str) -> bool {
    let Ok(exe) = std::env::current_exe() else {
        return false;
    };
    unsafe {
        ShellExecuteW(
            h,
            windows_sys::w!("runas"),
            wide(&exe.to_string_lossy()).as_ptr(),
            wide(arg).as_ptr(),
            null(),
            SW_SHOWNORMAL,
        ) as usize
            > 32
    }
}
pub fn launch() {
    if !runas(null_mut(), "") {
        // Cancelling UAC must not silently change the saved preference.
        std::process::exit(1);
    }
}

fn transition(mode: Mode, login: Login, toggle_login: bool) -> Option<&'static str> {
    match (mode, login, toggle_login) {
        (Mode::Normal, Login::Disabled, false) => Some("enable"),
        (Mode::Normal, Login::Enabled, false) => Some("upgrade"),
        (Mode::Manual, Login::Disabled, false) => Some("disable"),
        (Mode::Login, Login::Enabled, false) => Some("downgrade"),
        (Mode::Manual, Login::Disabled, true) => Some("start"),
        (Mode::Login, Login::Enabled, true) => Some("stop"),
        _ => None,
    }
}
fn message(h: HWND, body: &str, flags: u32) -> i32 {
    unsafe { MessageBoxW(h, wide(body).as_ptr(), windows_sys::w!("FlowDeck"), flags) }
}
pub fn change(h: HWND, toggle_login: bool, login: Login) {
    let mode = mode();
    let Some(action) = transition(mode, login, toggle_login) else {
        message(
            h,
            language::text(
                "启动项冲突或不可访问，请先检查原启动项。",
                "Check for conflicting or inaccessible startup entries.",
            ),
            MB_ICONWARNING,
        );
        return;
    };
    let prompt = match action {
        "stop" => language::text("关闭登录启动，保留手动启动时的管理员模式？","Stop launching at sign-in and keep administrator mode?"),
        "disable" | "downgrade" => language::text("关闭管理员模式？原登录启动偏好保留，下次启动使用普通权限。","Disable administrator mode on next launch? Your sign-in preference will be kept."),
        "enable" => language::text("下次启动时请求管理员权限？工具和子进程也可能获得高权限，请仅使用可信组件。","Request elevation on next launch? Use only trusted tools and components as they may inherit elevation."),
        _ => language::text("以管理员身份登录启动？将创建当前用户的交互式计划任务。工具和子进程也可能获得高权限。须安装到 Program Files\\FlowDeck。","Launch elevated at sign-in via a task for this user? Helpers may inherit elevation. Requires Program Files\\FlowDeck."),
    };
    if message(h, prompt, MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION) != IDYES {
        return;
    }
    if elevated() {
        apply(h, action);
    } else if !runas(h, &format!("--admin-config {action}")) {
        message(
            h,
            language::text(
                "未获得授权，设置未更改。",
                "Elevation cancelled. Settings unchanged.",
            ),
            MB_ICONINFORMATION,
        );
    }
}
pub fn configure_worker() -> bool {
    if std::env::args_os().nth(1).as_deref() != Some(std::ffi::OsStr::new("--admin-config")) {
        return false;
    }
    if elevated() {
        if let Some(action) = std::env::args().nth(2) {
            apply(null_mut(), &action);
        }
    }
    true
}
fn apply(h: HWND, action: &str) {
    let mode = mode();
    let login = status();
    if ![false, true]
        .into_iter()
        .any(|toggle| transition(mode, login, toggle) == Some(action))
    {
        return;
    }
    if configure(action) {
        message(
            h,
            language::text(
                "设置已保存。权限变化在下次启动时生效。",
                "Saved. Permission changes take effect on next launch.",
            ),
            MB_ICONINFORMATION,
        );
    } else {
        message(h, language::text("设置未通过验证。请检查安装位置、同名任务和登录启动项。管理员自启需要 Program Files\\FlowDeck\\FlowDeck.exe。","Could not verify settings. Check task conflicts and startup entries. Elevated sign-in requires Program Files\\FlowDeck\\FlowDeck.exe."), MB_ICONWARNING);
    }
}
fn configure(action: &str) -> bool {
    let mut buf = [0u16; 512];
    let n = unsafe {
        windows_sys::Win32::System::SystemInformation::GetSystemDirectoryW(
            buf.as_mut_ptr(),
            buf.len() as u32,
        )
    } as usize;
    if n == 0 || n >= buf.len() {
        return false;
    }
    let system = PathBuf::from(String::from_utf16_lossy(&buf[..n]));
    let Ok(exe) = std::env::current_exe() else {
        return false;
    };
    std::process::Command::new(system.join(r"WindowsPowerShell\v1.0\powershell.exe"))
        .current_dir(&system)
        .args([
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            include_str!("admin.ps1"),
        ])
        .env("FD_ADMIN_EXE", exe)
        .env("FD_ADMIN_ACTION", action)
        .creation_flags(0x08000000)
        .status()
        .is_ok_and(|s| s.success())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn preference_is_install_specific() {
        let exe = Path::new(r"C:\FlowDeck.exe");
        assert_eq!(decode(r"login|C:\FlowDeck.exe", exe), Mode::Login);
        assert_eq!(decode(r"manual|C:\FlowDeck.exe", exe), Mode::Manual);
        for bad in ["", "login", r"login|D:\FlowDeck.exe", r"x|C:\FlowDeck.exe"] {
            assert_eq!(decode(bad, exe), Mode::Normal);
        }
    }
    #[test]
    fn preserve_login_and_reject_foreign_entries() {
        use Login::*;
        assert_eq!(transition(Mode::Normal, Enabled, false), Some("upgrade"));
        assert_eq!(transition(Mode::Login, Enabled, false), Some("downgrade"));
        assert_eq!(transition(Mode::Manual, Disabled, true), Some("start"));
        assert_eq!(transition(Mode::Login, Enabled, true), Some("stop"));
        assert_eq!(transition(Mode::Manual, Disabled, false), Some("disable"));
        assert_eq!(transition(Mode::Normal, Disabled, false), Some("enable"));
        for mode in [Mode::Normal, Mode::Login, Mode::Manual] {
            for bad in [Other, Unavailable] {
                assert_eq!(transition(mode, bad, false), None);
                assert_eq!(transition(mode, bad, true), None);
            }
        }
    }
}
