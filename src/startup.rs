//! Optional per-user login launch and one tray owner per Windows session.
use super::*;
use std::path::{Path, PathBuf};
pub mod admin;

pub fn python(base: &Path) -> Option<PathBuf> {
    python_from(
        base,
        std::env::split_paths(&std::env::var_os("PATH").unwrap_or_default()),
    )
}
fn bundled(base: &Path) -> Option<PathBuf> {
    let path = base.join("runtime/python.exe");
    (path.is_file() && base.join("runtime/python313._pth").is_file()).then_some(path)
}
pub fn helper_python(base: &Path, mode: &str) -> Option<PathBuf> {
    // The pinned runtime ships the complete dependencies for these tools.
    // Advanced document and translation tools can use extra system packages.
    if (matches!(mode, "translate" | "overlay" | "doctor" | "convert")
        && base.join("runtime/translation-runtime.txt").is_file())
        || (mode.starts_with("pdf=")
            && (base.join("edition.txt").is_file()
                || base.join("runtime/pymupdf/__init__.py").is_file()))
        || (matches!(mode, "scan_table" | "capture_doc")
            && (base.join("edition.txt").is_file()
                || base.join("runtime/openpyxl/__init__.py").is_file()))
        || matches!(
            mode,
            "portable"
                | "capture_translate"
                | "audio"
                | "feishu"
                | "display"
                | "office_current"
                | "word_selection"
                | "excel_selection"
                | "ppt_selection"
                | "browser_selection"
                | "save_pin"
                | "visuals"
                | "setup"
                | "quick"
                | "collect"
                | "image"
                | "export"
                | "note_search"
                | "tree"
                | "rename"
        )
        || mode.starts_with("layout=")
        || mode.starts_with("video=")
        || mode.starts_with("recorded=")
        || mode.starts_with("recorded_audio=")
    {
        if let Some(path) = bundled(base) {
            return Some(path);
        }
    }
    python(base)
}
fn python_from(base: &Path, paths: impl Iterator<Item = PathBuf>) -> Option<PathBuf> {
    paths
        .filter(|p| p.is_absolute() && !p.to_string_lossy().starts_with(r"\\"))
        .filter(|p| {
            !p.components()
                .any(|v| v.as_os_str().eq_ignore_ascii_case("WindowsApps"))
        })
        .map(|p| p.join("python.exe"))
        .find(|p| p.is_file())
        .or_else(|| bundled(base))
}
use windows_sys::Win32::System::{Registry::*, Threading::CreateMutexW};

pub struct Instance(HANDLE);
impl Drop for Instance {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
pub fn instance(name: &str) -> Result<Option<Instance>, ()> {
    let name = wide(name);
    unsafe {
        let handle = CreateMutexW(null(), 0, name.as_ptr());
        let last = GetLastError();
        if handle.is_null() {
            return Err(());
        }
        let guard = Instance(handle);
        Ok((last != ERROR_ALREADY_EXISTS).then_some(guard))
    }
}

const RUN: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const VALUE: *const u16 = windows_sys::w!("FlowDeck");
#[derive(PartialEq, Eq, Debug, Clone, Copy)]
pub enum Login {
    Enabled,
    Disabled,
    Other,
    Unavailable,
}

struct Key(HKEY);
impl Drop for Key {
    fn drop(&mut self) {
        unsafe {
            RegCloseKey(self.0);
        }
    }
}
fn open(path: &str, write: bool) -> Result<Key, u32> {
    let mut k = null_mut();
    let access = KEY_QUERY_VALUE | if write { KEY_SET_VALUE } else { 0 };
    let code = unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, wide(path).as_ptr(), 0, access, &mut k) };
    if code == ERROR_SUCCESS {
        Ok(Key(k))
    } else {
        Err(code)
    }
}
fn command() -> Result<Vec<u16>, ()> {
    let path = std::env::current_exe().map_err(|_| ())?;
    let text = path.to_str().ok_or(())?;
    let line = wide(&format!("\"{text}\""));
    if line.len() > 260 || text.contains('"') || !path.is_absolute() {
        return Err(());
    }
    Ok(line)
}
fn read(k: &Key, expected: &[u16]) -> Login {
    let mut kind = 0;
    let mut buf = [0u16; 261];
    let mut bytes = size_of_val(&buf) as u32;
    let code = unsafe {
        RegQueryValueExW(
            k.0,
            VALUE,
            null(),
            &mut kind,
            buf.as_mut_ptr().cast(),
            &mut bytes,
        )
    };
    match code {
        ERROR_FILE_NOT_FOUND => Login::Disabled,
        ERROR_SUCCESS
            if kind == REG_SZ
                && bytes as usize == size_of_val(expected)
                && buf[..expected.len()] == *expected =>
        {
            Login::Enabled
        }
        ERROR_SUCCESS | ERROR_MORE_DATA => Login::Other,
        _ => Login::Unavailable,
    }
}
pub fn status() -> Login {
    if admin::mode() == admin::Mode::Login {
        return Login::Enabled;
    }
    run_status()
}
fn run_status() -> Login {
    match (open(RUN, false), command()) {
        (Ok(key), Ok(cmd)) => read(&key, &cmd),
        (Err(ERROR_FILE_NOT_FOUND), Ok(_)) => Login::Disabled,
        _ => Login::Unavailable,
    }
}
fn update(k: &Key, cmd: &[u16], was: Login) -> bool {
    if read(k, cmd) != was {
        return false;
    }
    let (result, want) = unsafe {
        match was {
            Login::Disabled => (
                RegSetValueExW(
                    k.0,
                    VALUE,
                    0,
                    REG_SZ,
                    cmd.as_ptr().cast(),
                    size_of_val(cmd) as u32,
                ),
                Login::Enabled,
            ),
            Login::Enabled => (RegDeleteValueW(k.0, VALUE), Login::Disabled),
            _ => return false,
        }
    };
    result == ERROR_SUCCESS && read(k, cmd) == want
}
pub unsafe fn toggle(h: HWND, was: Login) {
    if admin::mode() != admin::Mode::Normal {
        admin::change(h, true, was);
        return;
    }
    let title = windows_sys::w!("FlowDeck · 登录启动");
    let show = |msg: &str| MessageBoxW(h, wide(msg).as_ptr(), title, MB_ICONINFORMATION);
    if was == Login::Other {
        show("同名启动项指向其他位置，已保留原设置。请在旧版中关闭登录启动再切换。");
        return;
    }
    let Ok(cmd) = command() else {
        show("程序路径过长或无法读取，请移动到较短的固定目录再试。");
        return;
    };
    if was == Login::Unavailable {
        show("无法访问当前用户的启动设置。");
        return;
    }
    let action = if was == Login::Disabled {
        "启用"
    } else {
        "关闭"
    };
    let msg = format!(
        "为当前 Windows 用户{action}登录启动？\n\n{}\n\n仅影响本机。移动或删除程序前请先关闭此项。",
        String::from_utf16_lossy(&cmd[..cmd.len() - 1])
    );
    if MessageBoxW(
        h,
        wide(&msg).as_ptr(),
        title,
        MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
    ) != IDYES
    {
        return;
    }
    if !open(RUN, true).is_ok_and(|key| update(&key, &cmd, was)) {
        show("修改未确认。请检查权限或启动项是否已变化。");
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn portable_runtime_without_path() {
        let root = std::env::temp_dir().join(format!(
            "FlowDeck-Python-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir(&root).unwrap();
        for name in ["runtime", "WindowsApps", "系统环境"] {
            std::fs::create_dir(root.join(name)).unwrap();
            std::fs::write(root.join(name).join("python.exe"), []).unwrap();
        }
        let search = || [PathBuf::from("."), root.join("WindowsApps")].into_iter();
        assert!(python_from(&root, search()).is_none());
        std::fs::write(root.join("runtime/python313._pth"), []).unwrap();
        std::fs::write(root.join("edition.txt"), "Standard").unwrap();
        assert_eq!(
            helper_python(&root, "pdf=2"),
            Some(root.join("runtime/python.exe"))
        );
        std::fs::remove_file(root.join("edition.txt")).unwrap();
        std::fs::create_dir(root.join("runtime/pymupdf")).unwrap();
        std::fs::write(root.join("runtime/pymupdf/__init__.py"), []).unwrap();
        for op in 2..=6 {
            assert_eq!(
                helper_python(&root, &format!("pdf={op}")),
                Some(root.join("runtime/python.exe"))
            );
        }
        std::fs::write(root.join("runtime/translation-runtime.txt"), []).unwrap();
        for mode in [
            "translate",
            "overlay",
            "doctor",
            "portable",
            "audio",
            "feishu",
            "display",
            "visuals",
            "recorded=example.gif",
            "recorded_audio=0,20261226-124501-abcd1234",
            "save_pin",
            "tree",
            "rename",
            "layout=1",
            "collect",
            "quick",
            "export",
        ] {
            assert_eq!(
                helper_python(&root, mode),
                Some(root.join("runtime/python.exe"))
            );
        }
        assert_eq!(
            python_from(&root, search()),
            Some(root.join("runtime/python.exe"))
        );
        assert_eq!(
            python_from(&root, search().chain([root.join("系统环境")])),
            Some(root.join("系统环境/python.exe"))
        );
        std::fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn exclusive_until_released() {
        let name = format!("Local\\FlowDeck.Test.{}", std::process::id());
        let first = instance(&name).unwrap().unwrap();
        assert!(instance(&name).unwrap().is_none());
        drop(first);
        assert!(instance(&name).unwrap().is_some());
    }
    #[test]
    fn isolated_login_registration() {
        let path = format!(
            r"Software\FlowDeck-Test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        );
        let mut raw = null_mut();
        let mut created = 0;
        unsafe {
            assert_eq!(
                RegCreateKeyExW(
                    HKEY_CURRENT_USER,
                    wide(&path).as_ptr(),
                    0,
                    null(),
                    REG_OPTION_VOLATILE,
                    KEY_QUERY_VALUE | KEY_SET_VALUE,
                    null(),
                    &mut raw,
                    &mut created
                ),
                ERROR_SUCCESS
            );
        }
        let key = Key(raw);
        assert_eq!(created, REG_CREATED_NEW_KEY);
        let cmd = wide(r#""C:\临时 示例\FlowDeck.exe""#);
        assert!(update(&key, &cmd, Login::Disabled));
        let other = wide(r#""D:\other.exe""#);
        assert_eq!(read(&key, &other), Login::Other);
        assert!(!update(&key, &other, Login::Enabled));
        assert!(!update(&key, &cmd, Login::Disabled));
        assert_eq!(read(&open(&path, false).unwrap(), &cmd), Login::Enabled);
        assert!(update(&key, &cmd, Login::Enabled));
        assert_eq!(read(&key, &cmd), Login::Disabled);
        drop(key);
        unsafe {
            assert_eq!(
                RegDeleteKeyW(HKEY_CURRENT_USER, wide(&path).as_ptr()),
                ERROR_SUCCESS
            );
        }
    }
}
