use std::{
    io::{Read, Write},
    os::windows::ffi::OsStrExt,
    path::Path,
};
use windows_sys::Win32::{
    Foundation::{GetLastError, ERROR_NO_MORE_FILES, HANDLE, INVALID_HANDLE_VALUE},
    Storage::FileSystem::{FindClose, FindFirstFileW, FindNextFileW, WIN32_FIND_DATAW},
};

struct Search(HANDLE);
impl Drop for Search {
    fn drop(&mut self) {
        unsafe {
            FindClose(self.0);
        }
    }
}
fn append(buf: &mut Vec<u8>, name: &[u16]) -> Result<(), ()> {
    let end = name.iter().position(|&n| n == 0).unwrap_or(name.len());
    let name = String::from_utf16(&name[..end]).map_err(|_| ())?;
    if !matches!(name.as_str(), "" | "." | "..") {
        if buf.len() + name.len() + 1 > 32 * 1024 * 1024 {
            return Err(());
        }
        buf.extend(name.as_bytes());
        buf.push(0);
    }
    Ok(())
}
// Include DOS aliases, which read_dir/listdir do not report. Never return a
// partial listing to the caller if enumeration or decoding fails.
fn list(path: &Path) -> Result<Vec<u8>, ()> {
    if !path.is_absolute() || !path.is_dir() {
        return Err(());
    }
    let mut pat: Vec<u16> = path.join("*").as_os_str().encode_wide().collect();
    if pat.contains(&0) {
        return Err(());
    }
    pat.push(0);
    let mut names = Vec::new();
    unsafe {
        let mut entry: WIN32_FIND_DATAW = std::mem::zeroed();
        let handle = FindFirstFileW(pat.as_ptr(), &mut entry);
        if handle == INVALID_HANDLE_VALUE {
            return Err(());
        }
        let search = Search(handle);
        loop {
            append(&mut names, &entry.cFileName)?;
            append(&mut names, &entry.cAlternateFileName)?;
            if FindNextFileW(search.0, &mut entry) == 0 {
                if GetLastError() != ERROR_NO_MORE_FILES {
                    return Err(());
                }
                break;
            }
        }
    }
    Ok(names)
}
pub fn worker() -> i32 {
    let mut input = String::new();
    if std::io::stdin()
        .take(131073)
        .read_to_string(&mut input)
        .is_err()
        || input.len() > 131072
    {
        return 2;
    }
    match list(Path::new(&input)) {
        Ok(names) if std::io::stdout().write_all(&names).is_ok() => 0,
        _ => 1,
    }
}
#[test]
fn include_short_names_and_no_lossy_collisions() {
    let mut bytes = vec![];
    for s in ["..", "长文档名.docx", "LONGDO~1.DOC"] {
        append(&mut bytes, &s.encode_utf16().collect::<Vec<_>>()).unwrap();
    }
    assert_eq!(bytes, "长文档名.docx\0LONGDO~1.DOC\0".as_bytes());
    assert!(append(&mut bytes, &[0xd800]).is_err());
    assert!(list(Path::new(".")).is_err());
}
