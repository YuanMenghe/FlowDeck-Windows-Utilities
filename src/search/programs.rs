//! Resolve shortcuts only on explicit search. Never execute the typed query.
use super::*;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::fs::MetadataExt;
use std::path::{Path, PathBuf};

const EMPTY: &str = "开始菜单中未找到匹配的快捷方式";
const FAILED: &str = "无法打开快捷方式，请检查应用是否已安装";

pub(super) fn clear_notice() {
    STATE.with_borrow_mut(|s| {
        if matches!(
            s.notice,
            EMPTY | FAILED | native::MISSING_SEARCH | native::FAILED_SEARCH
        ) {
            s.notice = "";
        }
    });
}

fn roots() -> Vec<PathBuf> {
    #[cfg(test)]
    if std::env::var_os("FD_PROGRAM_CASE").is_some() {
        return vec![std::env::current_dir().unwrap().join("FixturePrograms")];
    }
    [CSIDL_PROGRAMS, CSIDL_COMMON_PROGRAMS]
        .into_iter()
        .filter_map(|id| unsafe {
            let mut buf = [0u16; 260];
            if SHGetFolderPathW(null_mut(), id as i32, null_mut(), 0, buf.as_mut_ptr()) != 0 {
                return None;
            }
            let n = buf.iter().position(|c| *c == 0)?;
            let path = PathBuf::from(std::ffi::OsString::from_wide(&buf[..n]));
            path.is_absolute().then_some(path)
        })
        .collect()
}

fn collect(dir: &Path, q: &str, depth: usize, out: &mut Vec<(u8, String, PathBuf)>) {
    let Ok(entries) = dir.read_dir() else { return };
    for entry in entries.flatten() {
        let Ok(meta) = entry.metadata() else { continue };
        // Skip junctions and symbolic links, including cycles.
        if meta.file_attributes() & 0x400 != 0 {
            continue;
        }
        let path = entry.path();
        if meta.is_dir() && depth < 12 {
            collect(&path, q, depth + 1, out);
        } else if meta.is_file()
            && path
                .extension()
                .is_some_and(|e| e.eq_ignore_ascii_case("lnk"))
        {
            let Some(name) = path.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            let key = name.to_lowercase();
            if key.contains(q) {
                let rank = if key == q {
                    0
                } else if key.starts_with(q) {
                    1
                } else {
                    2
                };
                out.push((rank, name.to_owned(), path));
            }
        }
    }
}

fn find(dirs: &[PathBuf], query: &str) -> Vec<(u8, String, PathBuf)> {
    let mut out = Vec::new();
    let q = query.trim().to_lowercase();
    if !q.is_empty() {
        for dir in dirs {
            collect(dir, &q, 0, &mut out);
        }
        out.sort();
        out.dedup();
    }
    out
}

pub(super) unsafe fn choose(h: HWND, query: &str) {
    let dirs = roots();
    let hits = find(&dirs, query);
    let report = |msg: &'static str| {
        STATE.with_borrow_mut(|s| s.notice = msg);
        InvalidateRect(h, null(), 0);
    };
    if hits.is_empty() {
        return report(EMPTY);
    }
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return report(FAILED);
    }
    for (i, (_, name, path)) in hits.iter().take(20).enumerate() {
        let group = path
            .parent()
            .and_then(|p| p.file_name())
            .unwrap_or_default();
        let scope = if path.starts_with(&dirs[0]) && dirs.len() == 2 {
            crate::language::text("个人", "Personal")
        } else {
            crate::language::text("开始菜单", "Start menu")
        };
        let label =
            format!("{name}   ·   {scope} / {}", group.to_string_lossy()).replace('&', "&&");
        let wide: Vec<_> = label.encode_utf16().chain([0]).collect();
        AppendMenuW(menu, MF_STRING, i + 1, wide.as_ptr());
    }
    if hits.len() > 20 {
        AppendMenuW(
            menu,
            MF_GRAYED,
            0,
            crate::language::wide!(
                "仅显示前 20 项，请细化关键词",
                "First 20 results shown. Refine your search."
            ),
        );
    }
    let mut rect: RECT = std::mem::zeroed();
    GetWindowRect(edit(), &mut rect);
    let id = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_NONOTIFY,
        rect.left,
        rect.bottom,
        0,
        h,
        null(),
    );
    DestroyMenu(menu);
    #[cfg(test)]
    eprintln!("shortcut menu selection {id}");
    if id <= 0 {
        return;
    }
    let Some((_, _, path)) = hits.get(id as usize - 1) else {
        return;
    };
    let wide: Vec<_> = path.as_os_str().encode_wide().chain([0]).collect();
    if ShellExecuteW(h, null(), wide.as_ptr(), null(), null(), SW_SHOW) as usize > 32 {
        ShowWindow(h, SW_HIDE);
    } else {
        #[cfg(test)]
        eprintln!(
            "shortcut launch failed: {}",
            std::io::Error::last_os_error()
        );
        report(FAILED);
    }
}

#[test]
fn only_shortcuts_and_ranked() {
    let dir = std::env::temp_dir().join(format!("flowdeck-search-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    std::fs::create_dir(dir.join("办公")).unwrap();
    for file in [
        "办公/Word.LNK",
        "Word.lnk",
        "WordPad.lnk",
        "MyWord.lnk",
        "Word.exe",
        "Word.url",
        "中文 & 编辑.lnk",
    ] {
        std::fs::write(dir.join(file), []).unwrap();
    }
    let dirs = std::slice::from_ref(&dir);
    let hits = find(dirs, " wORD ");
    assert_eq!(
        hits.iter().map(|x| x.1.as_str()).collect::<Vec<_>>(),
        ["Word", "Word", "WordPad", "MyWord"]
    );
    assert_ne!(hits[0].2, hits[1].2);
    assert_eq!(find(dirs, "中文 &").len(), 1);
    assert!(find(dirs, " ").is_empty());
    assert!(find(dirs, "*.exe").is_empty());
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
#[ignore = "requires a populated Windows Start menu"]
fn installed_shortcut_roundtrip() {
    let dirs = roots();
    let hits = find(&dirs, "");
    assert!(hits.is_empty());
    let mut all = Vec::new();
    for dir in &dirs {
        collect(dir, "", 0, &mut all);
    }
    let (_, name, path) = all.first().unwrap();
    assert!(find(&dirs, name)
        .iter()
        .any(|(rank, _, p)| *rank == 0 && p == path));
    println!(
        "{} folders, {} shortcuts, exact match verified",
        dirs.len(),
        all.len()
    );
}
