use super::*;
use windows_sys::Win32::System::Threading::{OpenProcess, WaitForSingleObject};
const RUNNER: &str = "apply.exe";
const APP: &str = "FlowDeck.exe";
const SETUP: &str = "tools/FlowDeckSetup.exe";
const PARENT: &str = "FLOWDECK_UPDATE_PARENT";

fn invalid() -> io::Error {
    io::Error::other("Invalid FlowDeck update")
}
fn plain(path: &Path) -> io::Result<fs::Metadata> {
    let meta = fs::symlink_metadata(path)?;
    if meta.file_attributes() & 0x400 != 0 {
        return Err(invalid());
    }
    Ok(meta)
}
fn tree(dir: &Path, prefix: &Path, files: &mut Vec<PathBuf>) -> io::Result<()> {
    for child in fs::read_dir(dir.join(prefix))? {
        let child = child?;
        let name = prefix.join(child.file_name());
        let meta = plain(&child.path())?;
        if meta.is_dir() {
            tree(dir, &name, files)?
        } else if meta.is_file() {
            files.push(name)
        } else {
            return Err(invalid());
        }
    }
    Ok(())
}
fn validate(folder: &Path) -> io::Result<()> {
    if !folder
        .file_name()
        .and_then(|s| s.to_str())
        .is_some_and(slot)
        || !plain(folder)?.is_dir()
        || !plain(&folder.join("payload"))?.is_dir()
        || !newer(&fs::read_to_string(folder.join("version"))?)
    {
        return Err(invalid());
    }
    Ok(())
}
pub(super) fn handoff(folder: &Path) -> io::Result<()> {
    validate(folder)?;
    let runner = folder.join(RUNNER);
    // Keep the running executable separate so Windows can replace the original.
    let mut temp = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&runner)?;
    io::copy(&mut fs::File::open(env::current_exe()?)?, &mut temp)?;
    drop(temp);
    Command::new(runner)
        .arg("--apply-update")
        .current_dir(folder)
        .env(PARENT, std::process::id().to_string())
        .spawn()?;
    Ok(())
}

fn destination(root: &Path, file: &Path) -> io::Result<PathBuf> {
    let mut dest = root.to_owned();
    for component in file.components() {
        if !matches!(component, std::path::Component::Normal(_)) {
            return Err(invalid());
        }
        dest.push(component);
        match plain(&dest) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) => return Err(e),
            Ok(m) if m.is_dir() && dest == root.join(file) => return Err(invalid()),
            _ => {}
        }
    }
    Ok(dest)
}

fn transaction(
    root: &Path,
    folder: &Path,
    boot: impl FnOnce() -> io::Result<()>,
) -> io::Result<()> {
    let incoming = folder.join("payload");
    let backup = folder.join("backup");
    let mut files = vec![];
    tree(&incoming, Path::new(""), &mut files)?;
    if ![APP, SETUP, "src/notes_ui.py"]
        .iter()
        .all(|n| files.contains(&PathBuf::from(n)))
    {
        return Err(invalid());
    }
    // Arbitrary local files and optional extensions absent from the ZIP stay put.
    files.sort_by_key(|path| path == Path::new(APP));
    fs::create_dir(&backup)?;
    let mut moved = Vec::new();
    let result = (|| {
        for rel in &files {
            let dest = destination(root, rel)?;
            if dest.try_exists()? {
                let old = backup.join(rel);
                fs::create_dir_all(old.parent().unwrap())?;
                fs::copy(&dest, old)?;
            }
        }
        for rel in &files {
            let dest = destination(root, rel)?;
            fs::create_dir_all(dest.parent().unwrap())?;
            fs::rename(incoming.join(rel), &dest)?;
            moved.push(rel);
        }
        boot()
    })();
    if let Err(err) = result {
        let mut failed = false;
        for rel in moved.into_iter().rev() {
            let old = backup.join(rel);
            let restored = destination(root, rel).and_then(|dest| {
                if old.try_exists()? {
                    fs::rename(old, dest)
                } else {
                    fs::remove_file(dest)
                }
            });
            failed |= restored.is_err();
        }
        if failed {
            fs::write(
                folder.join("recovery-needed"),
                b"Restore backup before restarting",
            )?;
            return Err(invalid());
        }
        return Err(err);
    }
    Ok(())
}

fn boot(root: &Path, folder: &Path) -> io::Result<()> {
    let expected = fs::read_to_string(folder.join("version"))?;
    let mut child = Command::new(root.join(APP))
        .current_dir(root)
        .env(BOOT, folder.file_name().unwrap())
        .spawn()?;
    let deadline = Instant::now() + Duration::from_secs(90);
    loop {
        if child.try_wait()?.is_some() {
            return Err(invalid());
        }
        if fs::read_to_string(folder.join("ready")).is_ok_and(|s| s == expected) {
            return Ok(());
        }
        if Instant::now() >= deadline {
            // Only the new process started here, never an existing session.
            child.kill()?;
            child.wait()?;
            return Err(io::Error::new(
                io::ErrorKind::TimedOut,
                "No tray acknowledgement",
            ));
        }
        thread::sleep(Duration::from_millis(150));
    }
}

pub(super) fn acknowledge(folder: PathBuf) {
    if !plain(&folder).is_ok_and(|m| m.is_dir()) || !folder.join(RUNNER).is_file() {
        return;
    }
    let version = concat!("v", env!("CARGO_PKG_VERSION"));
    if fs::read_to_string(folder.join("version")).as_deref().ok() != Some(version) {
        return;
    }
    use std::io::Write;
    if fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(folder.join("ready"))
        .and_then(|mut f| f.write_all(version.as_bytes()))
        .is_err()
    {
        return;
    }
    cleanup_later(folder);
}
fn cleanup_later(folder: PathBuf) {
    thread::spawn(move || {
        for _ in 0..120 {
            if folder.join("finished").exists() && fs::remove_file(folder.join(RUNNER)).is_ok() {
                let _ = fs::remove_file(folder.join("finished"));
                let _ = fs::remove_dir(folder);
                break;
            }
            thread::sleep(Duration::from_millis(250));
        }
    });
}

pub(super) fn run() -> io::Result<()> {
    let folder = root()?;
    let base = folder.parent().ok_or_else(invalid)?;
    let parent = env::var(PARENT)
        .ok()
        .and_then(|v| v.parse::<u32>().ok())
        .ok_or_else(invalid)?;
    if env::current_exe()? != folder.join(RUNNER) {
        return Err(invalid());
    }
    validate(&folder)?;
    unsafe {
        let handle = OpenProcess(0x00100000, 0, parent);
        if !handle.is_null() {
            let result = WaitForSingleObject(handle, 30000);
            CloseHandle(handle);
            if result != WAIT_OBJECT_0 {
                return Err(invalid());
            }
        } else if GetLastError() != ERROR_INVALID_PARAMETER {
            return Err(invalid());
        }
    }
    env::remove_var(PARENT);
    let result = transaction(base, &folder, || boot(base, &folder));
    let recover = folder.join("recovery-needed").exists();
    if !recover {
        for dir in ["payload", "backup"] {
            let _ = fs::remove_dir_all(folder.join(dir));
        }
        for name in ["version", "ready"] {
            let _ = fs::remove_file(folder.join(name));
        }
        let _ = fs::write(folder.join("finished"), []);
    }
    if result.is_err() {
        let msg = if recover {
            "更新回退未完成。请保留安装目录中的 .flowdeck-update-* 备份。"
        } else {
            let _ = Command::new(base.join(APP)).current_dir(base).spawn();
            "更新未完成，已保留原版本。请关闭占用文件的程序后重试。"
        };
        unsafe {
            MessageBoxW(
                null_mut(),
                msg.encode_utf16().chain([0]).collect::<Vec<_>>().as_ptr(),
                windows_sys::w!("FlowDeck"),
                MB_ICONWARNING,
            );
        }
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(test: impl FnOnce(&Path, &Path)) {
        let base = env::temp_dir().join(format!(
            "FD-{}-{:?}",
            std::process::id(),
            thread::current().id()
        ));
        fs::create_dir(&base).unwrap();
        let folder = base.join(".flowdeck-update-abcdef0123456789abcdef0123456789");
        let payload = folder.join("payload");
        for rel in [APP, SETUP, "src/notes_ui.py", "added.txt"] {
            fs::create_dir_all(payload.join(rel).parent().unwrap()).unwrap();
            fs::write(payload.join(rel), "new").unwrap();
            if rel != "added.txt" {
                fs::create_dir_all(base.join(rel).parent().unwrap()).unwrap();
                fs::write(base.join(rel), "old").unwrap();
            }
        }
        fs::write(base.join("optional.dll"), "keep").unwrap();
        test(&base, &folder);
        assert_eq!(fs::read(base.join("optional.dll")).unwrap(), b"keep");
        fs::remove_dir_all(base).unwrap();
    }
    #[test]
    fn commit_only_after_boot() {
        fixture(|base, folder| {
            transaction(base, folder, || {
                assert_eq!(fs::read(base.join(APP))?, b"new");
                Ok(())
            })
            .unwrap();
            assert_eq!(fs::read(base.join(SETUP)).unwrap(), b"new");
        });
    }
    #[test]
    fn failed_boot_restores_all_files() {
        fixture(|base, folder| {
            assert!(transaction(base, folder, || Err(invalid())).is_err());
            for rel in [APP, SETUP, "src/notes_ui.py"] {
                assert_eq!(fs::read(base.join(rel)).unwrap(), b"old");
            }
            assert!(!base.join("added.txt").exists());
        });
    }
    #[test]
    fn locked_executable_rolls_back_helpers() {
        use std::os::windows::fs::OpenOptionsExt;
        fixture(|base, folder| {
            let _lock = fs::OpenOptions::new()
                .read(true)
                .share_mode(1)
                .open(base.join(APP))
                .unwrap();
            assert!(transaction(base, folder, || panic!("must not boot")).is_err());
            assert_eq!(fs::read(base.join(SETUP)).unwrap(), b"old");
            assert!(!base.join("added.txt").exists());
        });
    }
}
