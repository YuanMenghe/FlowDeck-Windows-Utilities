//! Last manually chosen lower page per executable. Oldest entry comes first.
use std::{
    fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicUsize, Ordering},
        Mutex,
    },
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, HWND},
    System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
    },
    UI::WindowsAndMessaging::GetWindowThreadProcessId,
};

const LIMIT: usize = 128;
const MAX_BYTES: u64 = (LIMIT * 1024) as u64;
static SERIAL: AtomicUsize = AtomicUsize::new(0);
static WRITE_LOCK: Mutex<()> = Mutex::new(());

pub(super) fn normalized(name: &str) -> Option<String> {
    let name = name.to_lowercase();
    if name.len() <= 4
        || !name.ends_with(".exe")
        || name.encode_utf16().count() > 255
        || name.contains(['/', '\\', ':', '*', '?', '"', '<', '>', '|'])
        || name.chars().any(char::is_control)
        || name.trim() != name
    {
        return None;
    }
    Some(name)
}

fn valid_id(id: &str) -> bool {
    (1..=16).contains(&id.len())
        && id
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
}

/// No title or process path is retained. Inaccessible windows use the default page.
pub unsafe fn key(target: HWND) -> Option<String> {
    if target.is_null() {
        return None;
    }
    let mut pid = 0;
    if GetWindowThreadProcessId(target, &mut pid) == 0 || pid == 0 || pid == std::process::id() {
        return None;
    }
    let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
    if handle.is_null() {
        return None;
    }
    let mut path = vec![0u16; 32768];
    let mut n = path.len() as u32;
    let result = QueryFullProcessImageNameW(handle, 0, path.as_mut_ptr(), &mut n);
    CloseHandle(handle);
    if result == 0 {
        return None;
    }
    let path = String::from_utf16(path.get(..n as usize)?).ok()?;
    normalized(Path::new(&path).file_name()?.to_str()?)
}

#[cfg(not(test))]
fn location() -> Option<PathBuf> {
    let root = PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
    root.is_absolute()
        .then(|| root.join("FlowDeck/page-memory.tsv"))
}

// Tests exercise the same storage functions with explicit, isolated paths.
#[cfg(test)]
fn location() -> Option<PathBuf> {
    TEST_LOCATION.with_borrow(Clone::clone)
}
#[cfg(test)]
thread_local! {pub(super) static TEST_LOCATION:std::cell::RefCell<Option<PathBuf>>=const{std::cell::RefCell::new(None)};}

fn load(path: &Path) -> io::Result<Vec<(String, String)>> {
    let file = match fs::File::open(path) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(e),
    };
    let mut data = String::new();
    file.take(MAX_BYTES + 1).read_to_string(&mut data)?;
    let malformed = || io::Error::from(io::ErrorKind::InvalidData);
    if data.len() as u64 > MAX_BYTES {
        return Err(malformed());
    }
    let mut rows: Vec<(String, String)> = Vec::new();
    for line in data.lines() {
        let (exe, id) = line.split_once('\t').ok_or_else(malformed)?;
        let name = normalized(exe).ok_or_else(malformed)?;
        if !valid_id(id) || rows.len() == LIMIT || rows.iter().any(|(k, _)| *k == name) {
            return Err(malformed());
        }
        rows.push((name, id.to_owned()));
    }
    Ok(rows)
}

fn read_at(path: &Path, key: &str) -> Option<String> {
    let key = normalized(key)?;
    load(path)
        .ok()?
        .into_iter()
        .find(|(k, _)| *k == key)
        .map(|(_, id)| id)
}

pub fn recall(key: &str) -> Option<String> {
    read_at(&location()?, key)
}

fn update(path: &Path, key: &str, id: &str) -> io::Result<()> {
    let key = normalized(key)
        .filter(|_| valid_id(id))
        .ok_or(io::ErrorKind::InvalidInput)?;
    let _guard = WRITE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let mut rows = load(path)?;
    if rows.last().is_some_and(|(k, v)| k == &key && v == id) {
        return Ok(());
    }
    rows.retain(|(k, _)| k != &key);
    if rows.len() == LIMIT {
        rows.remove(0);
    }
    rows.push((key, id.to_owned()));
    let parent = path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    fs::create_dir_all(parent)?;
    let tmp = parent.join(format!(
        "page-memory.{}.{}.tmp",
        std::process::id(),
        SERIAL.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&tmp)?;
    let result = (move || {
        for (name, id) in rows {
            writeln!(file, "{name}\t{id}")?;
        }
        file.sync_all()?;
        drop(file);
        Ok::<_, io::Error>(())
    })()
    .and_then(|_| fs::rename(&tmp, path));
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}

pub fn remember(key: &str, id: &str) {
    if let Some(path) = location() {
        let _ = update(&path, key, id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn isolated(test: impl FnOnce(&Path)) {
        let path = std::env::temp_dir().join(format!(
            "flowdeck-page-test-{}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos(),
            SERIAL.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        let file = path.join("page-memory.tsv");
        test(&file);
        fs::remove_file(&file).unwrap();
        fs::remove_dir(path).unwrap(); // Fails if a staging file was left behind.
    }

    #[test]
    fn executable_and_id_validation() {
        assert!(unsafe { key(std::ptr::null_mut()) }.is_none());
        for exe in [
            "",
            ".exe",
            "a.txt",
            "a\tb.exe",
            "c:\\a.exe",
            "/dir/a.exe",
            "a.exe\n",
        ] {
            assert!(normalized(exe).is_none());
        }
        for id in ["", "A", "a\tb", "../", "a-b", "12345678901234567", "中文"] {
            assert!(!valid_id(id));
        }
        assert!(valid_id("1234567890123456"));
        assert!(location().is_none());
    }

    #[test]
    fn independent_pages_and_invalid_updates() {
        isolated(|path| {
            assert_eq!(read_at(path, "Editor.exe"), None);
            update(path, "Editor.EXE", "tools2").unwrap();
            update(path, "表格.exe", "calc").unwrap();
            update(path, "EDITOR.exe", "next").unwrap();
            let data = fs::read_to_string(path).unwrap();
            assert_eq!(data, "表格.exe\tcalc\neditor.exe\tnext\n");
            assert!(update(path, "bad/path.exe", "abc").is_err());
            assert!(update(path, "editor.exe", "bad\n").is_err());
            assert_eq!(fs::read_to_string(path).unwrap(), data);
            assert_eq!(read_at(path, "Editor.exe").as_deref(), Some("next"));
        });
    }

    #[test]
    fn eviction_follows_manual_changes_only() {
        isolated(|path| {
            let mut data = String::new();
            for n in 0..LIMIT {
                data.push_str(&format!("a{n}.exe\tpage\n"));
            }
            fs::write(path, data).unwrap();
            update(path, "a0.exe", "new").unwrap();
            assert!(read_at(path, "a1.exe").is_some());
            update(path, "new.exe", "next").unwrap();
            assert_eq!(load(path).unwrap().len(), LIMIT);
            assert_eq!(read_at(path, "a1.exe"), None);
            assert_eq!(read_at(path, "a0.exe").as_deref(), Some("new"));
        });
    }

    #[test]
    fn refuse_to_overwrite_corrupt_files() {
        isolated(|path| {
            for bad in [
                "one.exe\ta\nONE.exe\tb\n",
                "bad/path.exe\tx\n",
                "x.exe\ta\tb",
            ] {
                fs::write(path, bad).unwrap();
                assert_eq!(read_at(path, "one.exe"), None);
                assert!(update(path, "editor.exe", "abc").is_err());
                assert_eq!(fs::read_to_string(path).unwrap(), bad);
            }
        });
    }
}
