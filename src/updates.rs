//! Only the tray may authorize a handoff. Network and ZIP work stay in Setup.
//! Worker mode is a temporary copy of the currently trusted Rust executable.
use super::*;
use std::{
    env, fs, io,
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
    process::Command,
    sync::{
        atomic::{AtomicBool, AtomicU32, Ordering},
        Mutex,
    },
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::System::{Diagnostics::ToolHelp::*, SystemInformation::GetLocalTime};
mod install;
pub(super) const FINISHED: u32 = WM_APP + 987;
const PREFIX: &str = ".flowdeck-update-";
const BOOT: &str = "FLOWDECK_UPDATE_BOOT";
static PENDING: Mutex<Option<io::Result<Option<PathBuf>>>> = Mutex::new(None);
static CHECKING: AtomicBool = AtomicBool::new(false);
static PROBE: AtomicU32 = AtomicU32::new(0);
static NOTICE: Mutex<String> = Mutex::new(String::new());

fn slot(name: &str) -> bool {
    name.strip_prefix(PREFIX)
        .is_some_and(|s| s.len() == 32 && s.bytes().all(|c| c.is_ascii_hexdigit()))
}
fn root() -> io::Result<PathBuf> {
    env::current_exe()?
        .parent()
        .map(Path::to_owned)
        .ok_or_else(|| io::Error::other("installation path"))
}
fn profile() -> Option<PathBuf> {
    Some(PathBuf::from(env::var_os("LOCALAPPDATA")?).join("FlowDeck"))
}
fn date() -> String {
    let mut d = unsafe { zeroed() };
    unsafe { GetLocalTime(&mut d) };
    format!("{:04}{:02}{:02}", d.wYear, d.wMonth, d.wDay)
}
fn newer(version: &str) -> bool {
    fn parts(s: &str) -> Option<[u32; 3]> {
        let mut it = s.split('.');
        let v = [
            it.next()?.parse().ok()?,
            it.next()?.parse().ok()?,
            it.next()?.parse().ok()?,
        ];
        it.next().is_none().then_some(v)
    }
    version.len() < 36
        && version.starts_with('v')
        && parts(&version[1..]) > parts(env!("CARGO_PKG_VERSION"))
}
pub(super) fn label() -> Vec<u16> {
    let version = NOTICE.lock().unwrap();
    let text = if version.is_empty() {
        language::text("检查更新…", "Check for updates…").to_string()
    } else {
        format!("{} {}…", language::text("更新到", "Update to"), *version)
    };
    text.encode_utf16().chain([0]).collect()
}

fn daily() {
    let Some(dir) = profile() else { return };
    if dir.join("no-daily-update").exists() {
        return;
    }
    let Some(mut command) = resident::center() else {
        return;
    };
    let path = dir.join("update-check.txt");
    let today = date();
    let key = format!("{} {}", today, env!("CARGO_PKG_VERSION"));
    if let Ok(previous) = fs::read_to_string(&path) {
        if let Some(tag) = previous.strip_prefix(&(key.clone() + " ")) {
            if newer(tag) {
                *NOTICE.lock().unwrap() = tag.to_owned();
            }
            return;
        }
    }
    // Metadata only, once per local day, including offline failures.
    if fs::write(&path, format!("{key} ")).is_err() {
        return;
    }
    if CHECKING.load(Ordering::Relaxed) {
        return;
    }
    let Ok(child) = command
        .arg("--probe-update")
        .stdout(std::process::Stdio::piped())
        .spawn()
    else {
        return;
    };
    PROBE.store(child.id(), Ordering::Relaxed);
    let output = child.wait_with_output();
    PROBE.store(0, Ordering::Relaxed);
    let Ok(out) = output else { return };
    let version = String::from_utf8_lossy(&out.stdout);
    let tag = version.trim();
    if out.status.success() && newer(tag) && !dir.join("no-daily-update").exists() {
        let _ = fs::write(path, format!("{key} {tag}"));
        *NOTICE.lock().unwrap() = tag.to_owned();
    }
}

pub(super) fn ready() {
    if cfg!(test) || env::args_os().len() != 1 {
        return;
    }
    if let Ok(name) = env::var(BOOT) {
        env::remove_var(BOOT);
        if let Ok(base) = root() {
            if slot(&name) {
                install::acknowledge(base.join(name));
            }
        }
    }
    if resident::center().is_some() {
        thread::spawn(|| {
            thread::sleep(Duration::from_secs(8));
            daily();
        });
    }
}

// Conservatively defer when a separate tool (e.g. batch rename) is open.
fn has_child() -> bool {
    unsafe {
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snap == INVALID_HANDLE_VALUE {
            return true;
        }
        let mut entry: PROCESSENTRY32W = zeroed();
        entry.dwSize = size_of::<PROCESSENTRY32W>() as u32;
        let mut valid = Process32FirstW(snap, &mut entry) != 0;
        let mut busy = !valid;
        while valid {
            if entry.th32ParentProcessID == std::process::id()
                && entry.th32ProcessID != PROBE.load(Ordering::Relaxed)
            {
                busy = true;
                break;
            }
            valid = Process32NextW(snap, &mut entry) != 0;
        }
        CloseHandle(snap);
        busy
    }
}
fn busy() -> bool {
    motion::active()
        || audio_tray::active()
        || CAPTURE_TIMER.get() != 0
        || capture::overlay_visible()
        || capture::has_pending_edits()
        || pin::active()
        || history::draft::active()
        || history::rich_editor::active()
        || native::modal()
        || has_child()
}
unsafe fn defer(h: HWND) {
    resident::paste_notice(
        h,
        language::text(
            "请先结束录制、保存贴图并关闭编辑器或其他工具，再检查更新。",
            "Finish recording, save pins and close editors or other tools before updating.",
        ),
    );
}
fn stage(mut cmd: Command, only_update: bool) -> io::Result<Option<PathBuf>> {
    let base = root()?;
    let guid = unsafe {
        let mut guid = zeroed();
        if windows_sys::Win32::System::Com::CoCreateGuid(&mut guid) != 0 {
            return Err(io::Error::other("GUID"));
        }
        guid
    };
    let name = format!(
        "{PREFIX}{:08x}{:04x}{:04x}{:016x}",
        guid.data1,
        guid.data2,
        guid.data3,
        u64::from_be_bytes(guid.data4)
    );
    if only_update {
        cmd.arg("--update");
    }
    let result = cmd.arg(&name).status()?;
    match result.code() {
        Some(42) => Ok(Some(base.join(name))),
        Some(0 | 20) => Ok(None),
        _ => Err(io::Error::other("Setup")),
    }
}
pub(super) unsafe fn open(h: HWND, only_update: bool) {
    if CHECKING.load(Ordering::Relaxed) {
        resident::paste_notice(
            h,
            language::text(
                "请先查看已打开的组件或更新窗口。",
                "Check the open setup window.",
            ),
        );
        return;
    }
    if only_update && busy() {
        defer(h);
        return;
    }
    let Some(cmd) = resident::center() else {
        return;
    };
    CHECKING.store(true, Ordering::Relaxed);
    let owner = h as usize;
    thread::spawn(move || {
        let result = stage(cmd, only_update);
        *PENDING.lock().unwrap() = Some(result);
        PostMessageW(owner as HWND, FINISHED, 0, 0);
    });
}

pub(super) unsafe fn finish(h: HWND) {
    let Some(result) = PENDING.lock().unwrap().take() else {
        return;
    };
    CHECKING.store(false, Ordering::Relaxed);
    if profile().is_some_and(|p| p.join("no-daily-update").exists()) {
        NOTICE.lock().unwrap().clear();
    }
    match result {
        Ok(None) => return,
        Ok(Some(folder)) => {
            // Final check on the window thread, after the download and UI exit.
            let occupied = busy() || PROBE.load(Ordering::Relaxed) != 0;
            if !occupied && install::handoff(&folder).is_ok() {
                DestroyWindow(h);
                return;
            }
            let _ = fs::remove_dir_all(folder);
            if occupied {
                defer(h);
                return;
            }
        }
        Err(_) => {}
    }
    resident::paste_notice(
        h,
        language::text(
            "未启动更新。请关闭组件窗口并检查目录权限。",
            "Update not started. Close Setup and check folder permissions.",
        ),
    );
}

pub(super) fn worker() -> i32 {
    if install::run().is_ok() {
        0
    } else {
        1
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn strict_cache_and_stage() {
        assert!(newer("v9.0.1"));
        for tag in ["v0.1.3", "v0.1.2", "v9.0.1-beta.1", "v1.2", "../root"] {
            assert!(!newer(tag))
        }
        assert!(slot(".flowdeck-update-0123456789abcdef0123456789abcdef"));
        assert!(!slot(".flowdeck-update-../../"));
    }
}
