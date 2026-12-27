//! Standalone Windows actions.
use super::*;
use std::{
    ffi::OsString,
    io,
    os::windows::{
        ffi::{OsStrExt, OsStringExt},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::Command,
};
use windows_sys::Win32::{
    Storage::FileSystem::MoveFileW,
    UI::{
        Controls::Dialogs::*,
        Shell::{SHGetSetSettings, SHELLSTATEA, SSF_SHOWEXTENSIONS},
    },
};
type Result<T> = std::result::Result<T, String>;
fn everything_cmd(exe: &Path, query: &str) -> Command {
    let mut cmd = Command::new(exe);
    cmd.arg("-new-window");
    let query = query.trim();
    if !query.is_empty() {
        cmd.arg("-search");
        if query.contains('"') {
            // Everything parses its own command line. Its literal quote escape
            // is three quotes, while Rust's generic Windows quoting uses \".
            cmd.raw_arg(format!("\"{}\"", query.replace('"', "\"\"\"")));
        } else {
            cmd.arg(query);
        }
    }
    cmd
}
pub const MISSING_SEARCH: &str = "未找到 Everything，请安装到默认目录";
pub const FAILED_SEARCH: &str = "Everything 启动失败，请检查权限";
fn locate_everything(
    dirs: impl IntoIterator<Item = PathBuf>,
) -> std::result::Result<PathBuf, &'static str> {
    dirs.into_iter()
        .filter(|p| p.is_absolute())
        .map(|p| p.join("Everything").join("Everything.exe"))
        .find(|p| p.is_file())
        .ok_or(MISSING_SEARCH)
}
pub unsafe fn everything(h: HWND, query: &str) {
    let dirs = ["ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"]
        .iter()
        .filter_map(std::env::var_os)
        .map(PathBuf::from);
    match locate_everything(dirs) {
        Ok(p) if everything_cmd(&p, query).spawn().is_ok() => {
            ShowWindow(h, SW_HIDE);
        }
        Ok(_) => report(h, FAILED_SEARCH),
        Err(msg) => report(h, msg),
    }
}
#[test]
#[ignore = "run via verify_everything.py with a temporary search fixture"]
fn everything_fixture() {
    let token = std::env::var("FLOWDECK_EVERYTHING_FIXTURE").unwrap();
    assert!(token.len() == 24 && token.bytes().all(|b| b.is_ascii_hexdigit()));
    let dirs = ["ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"]
        .iter()
        .filter_map(std::env::var_os)
        .map(PathBuf::from);
    let exe = locate_everything(dirs).unwrap();
    let query = if let Some(scope) = std::env::var_os("FLOWDECK_EVERYTHING_SCOPE") {
        let scope = PathBuf::from(scope);
        assert!(scope.is_absolute() && scope.is_dir());
        format!("  \"{}\\\" FlowDeck{token} 测试  ", scope.display())
    } else if std::env::var_os("FLOWDECK_EVERYTHING_QUOTED").is_some() {
        format!("  \"FlowDeck{token} 测试\"  ")
    } else {
        format!("  FlowDeck{token} 测试  ")
    };
    let _child = everything_cmd(&exe, &query)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .unwrap();
}
#[test]
fn missing_everything_has_guidance() {
    assert_eq!(locate_everything([PathBuf::from(".")]), Err(MISSING_SEARCH));
}
unsafe fn report(h: HWND, msg: &'static str) {
    STATE.with_borrow_mut(|s| s.notice = msg);
    InvalidateRect(h, null(), 0);
}
fn extension_bit(value: i32) -> i32 {
    value ^ 2
}
unsafe fn extensions() -> SHELLSTATEA {
    let mut state = zeroed();
    SHGetSetSettings(&mut state, SSF_SHOWEXTENSIONS, 0);
    state
}
unsafe fn toggle_extensions() -> Result<&'static str> {
    let mut state = extensions();
    state._bitfield1 = extension_bit(state._bitfield1);
    let wanted = state._bitfield1 & 2;
    SHGetSetSettings(&mut state, SSF_SHOWEXTENSIONS, 1);
    if extensions()._bitfield1 & 2 != wanted {
        return Err("系统未接受更改，请检查资源管理器设置。".into());
    }
    Ok(if wanted == 0 {
        "已隐藏已知文件的扩展名"
    } else {
        "已显示文件扩展名"
    })
}
pub const PDF_COMMANDS: &[&str] = &[
    "打开 PDF…",
    "合并 PDF",
    "拆分 PDF",
    "提取页面",
    "删除页面",
    "PDF 转图片",
    "转为 PDF",
    "当前文档导出 PDF…",
    "已知密码另存无密码副本",
];
pub const PDF_EN: [&str; PDF_COMMANDS.len()] = [
    "Open PDF…",
    "Merge PDFs",
    "Split PDF",
    "Extract pages",
    "Delete pages",
    "PDF to images",
    "Convert to PDF",
    "Export current document to PDF…",
    "Save a copy without a password (known password required)",
];
unsafe fn pdf_menu(h: HWND) {
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return report(
            h,
            language::text("无法打开 PDF 菜单", "Cannot open PDF menu"),
        );
    }
    for (i, title) in PDF_COMMANDS.iter().enumerate() {
        if i == 7 && notes::office_origin().is_none() {
            continue;
        }
        if i == 1 {
            AppendMenuW(menu, MF_SEPARATOR, 0, null());
        }
        let text: Vec<_> = language::text(title, PDF_EN[i])
            .encode_utf16()
            .chain([0])
            .collect();
        AppendMenuW(menu, MF_STRING, i + 1, text.as_ptr());
    }
    let mut pos: POINT = zeroed();
    GetCursorPos(&mut pos);
    let choice = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_RIGHTBUTTON,
        pos.x,
        pos.y,
        0,
        h,
        null(),
    );
    DestroyMenu(menu);
    if (2..=9).contains(&choice) {
        ShowWindow(h, SW_HIDE);
        if choice == 8 {
            notes::launch("office_current", None)
        } else if choice == 7 {
            notes::launch("convert", None)
        } else {
            notes::launch(&format!("pdf={choice}"), None)
        }
        return;
    }
    if choice != 1 {
        return;
    }
    let mut buf = vec![0u16; 32768];
    let mut dialog: OPENFILENAMEW = zeroed();
    dialog.lStructSize = size_of::<OPENFILENAMEW>() as _;
    dialog.hwndOwner = h;
    dialog.lpstrFilter = windows_sys::w!("PDF (*.pdf)\0*.pdf\0");
    dialog.lpstrFile = buf.as_mut_ptr();
    dialog.nMaxFile = buf.len() as _;
    dialog.Flags = OFN_EXPLORER | OFN_NOCHANGEDIR | OFN_FILEMUSTEXIST | OFN_DONTADDTORECENT;
    if GetOpenFileNameW(&mut dialog) == 0 {
        return;
    }
    let file = PathBuf::from(OsString::from_wide(
        buf.split(|c| *c == 0).next().unwrap_or_default(),
    ));
    if !file.is_file()
        || !file
            .extension()
            .is_some_and(|e| e.eq_ignore_ascii_case("pdf"))
    {
        return report(h, "请选择 PDF 文件");
    }
    if windows_sys::Win32::UI::Shell::ShellExecuteW(
        h,
        windows_sys::w!("open"),
        buf.as_ptr(),
        null(),
        null(),
        SW_SHOWNORMAL,
    ) as isize
        <= 32
    {
        report(h, "无法打开 PDF，请检查默认应用");
    } else {
        ShowWindow(h, SW_HIDE);
    }
}
pub unsafe fn run(h: HWND, name: &str) {
    match name {
        "PDF 工具" => with_modal(|| pdf_menu(h)),
        "Everything" => everything(h, ""),
        "显隐扩展名" | "批量重命名" => with_modal(|| {
            let result = if name == "显隐扩展名" {
                let hidden = extensions()._bitfield1 & 2 == 0;
                let question = if hidden {
                    "在资源管理器中显示已知文件类型的扩展名？"
                } else {
                    "在资源管理器中隐藏已知文件类型的扩展名？隐藏后不易分辨真实文件类型。"
                };
                if !confirm(h, question) {
                    return;
                }
                if (extensions()._bitfield1 & 2 == 0) != hidden {
                    return report(h, "设置已变化，请重试");
                }
                toggle_extensions()
            } else {
                rename_dialog(h)
            };
            match result {
                Ok(msg) => report(h, msg),
                Err(e) => {
                    message(h, &e, MB_OK | MB_ICONERROR);
                }
            }
        }),
        _ => report(h, "此操作不可用"),
    }
}
thread_local! {static MODAL:Cell<bool>=const{Cell::new(false)};}
pub fn modal() -> bool {
    MODAL.get()
}
pub(crate) fn with_modal(f: impl FnOnce()) {
    if !MODAL.replace(true) {
        f();
        MODAL.set(false)
    }
}
unsafe fn message(h: HWND, text: &str, style: u32) -> i32 {
    let buf: Vec<_> = text.encode_utf16().chain([0]).collect();
    MessageBoxW(
        h,
        buf.as_ptr(),
        windows_sys::w!("FlowDeck · 本机工具"),
        style,
    )
}
unsafe fn confirm(h: HWND, text: &str) -> bool {
    message(h, text, MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION) == IDYES
}
type Pair = (PathBuf, PathBuf);
#[derive(PartialEq, Debug)]
struct Identity {
    volume: u32,
    index: u64,
    created: u64,
    modified: u64,
    size: u64,
}
fn identity(p: &Path) -> Result<Identity> {
    use std::os::windows::{fs::OpenOptionsExt, io::AsRawHandle};
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION, FILE_ATTRIBUTE_REPARSE_POINT,
        FILE_FLAG_OPEN_REPARSE_POINT,
    };
    let f = std::fs::OpenOptions::new()
        .access_mode(0)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(p)
        .map_err(|e| format!("无法核对 {}，{e}", p.display()))?;
    let mut meta: BY_HANDLE_FILE_INFORMATION = unsafe { zeroed() };
    let join = |a: u32, b: u32| ((a as u64) << 32) | b as u64;
    if unsafe { GetFileInformationByHandle(f.as_raw_handle(), &mut meta) } == 0
        || meta.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0
        || (meta.nFileIndexHigh == 0 && meta.nFileIndexLow == 0)
    {
        return Err(format!("无法确定文件身份，已停止。{}", p.display()));
    }
    Ok(Identity {
        volume: meta.dwVolumeSerialNumber,
        index: join(meta.nFileIndexHigh, meta.nFileIndexLow),
        created: join(
            meta.ftCreationTime.dwHighDateTime,
            meta.ftCreationTime.dwLowDateTime,
        ),
        modified: join(
            meta.ftLastWriteTime.dwHighDateTime,
            meta.ftLastWriteTime.dwLowDateTime,
        ),
        size: join(meta.nFileSizeHigh, meta.nFileSizeLow),
    })
}
struct Batch {
    pairs: Vec<Pair>,
    ids: Vec<Identity>,
}
thread_local! {static LAST:RefCell<Option<Batch>>=const{RefCell::new(None)};}
impl Batch {
    fn prepare(pairs: Vec<Pair>) -> Result<Self> {
        let ids = pairs
            .iter()
            .map(|(src, _)| identity(src))
            .collect::<Result<Vec<_>>>()?;
        Ok(Self { pairs, ids })
    }
    fn apply(&self) -> Result<()> {
        for ((src, dst), expected) in self.pairs.iter().zip(&self.ids) {
            if &identity(src)? != expected {
                return Err(format!("文件已变化，未执行。{}", src.display()));
            }
            if dst.try_exists().map_err(|e| e.to_string())? {
                return Err(format!("目标被占用，未执行。{}", dst.display()));
            }
        }
        execute(&self.pairs)
    }
    fn reverse(mut self) -> Self {
        for (a, b) in &mut self.pairs {
            std::mem::swap(a, b)
        }
        self
    }
    fn preview(&self, undo: bool) -> String {
        let action = if undo {
            "恢复原文件名"
        } else {
            "按文件名排序后添加编号"
        };
        let mut text = format!(
            "{action}，共 {} 个文件。确认执行？\n{}\n",
            self.pairs.len(),
            self.pairs[0].0.parent().unwrap().display()
        );
        for (src, dst) in &self.pairs {
            text.push_str(&format!(
                "\n{}  →  {}",
                src.file_name().unwrap().to_string_lossy(),
                dst.file_name().unwrap().to_string_lossy()
            ))
        }
        text
    }
}
fn undo() -> Result<()> {
    LAST.with_borrow_mut(|last| {
        last.as_ref().ok_or("没有可撤销的操作")?.apply()?;
        *last = None;
        Ok(())
    })
}
fn plan(mut paths: Vec<PathBuf>) -> Result<Vec<Pair>> {
    if !(1..=20).contains(&paths.len()) {
        return Err("一次请选择 1 至 20 个文件，以便完整预览。".into());
    }
    paths.sort_by_cached_key(|p| {
        p.file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_lowercase()
    });
    paths
        .into_iter()
        .enumerate()
        .map(|(i, src)| {
            if !src.is_absolute() || !src.symlink_metadata().is_ok_and(|m| m.is_file()) {
                return Err("只支持普通文件。".into());
            }
            let mut name = OsString::from(format!("{:03}_", i + 1));
            name.push(src.file_name().ok_or("文件名无效")?);
            let dst = src.with_file_name(name);
            if dst.try_exists().map_err(|e| e.to_string())? {
                return Err(format!("目标已存在，未执行改名。\n{}", dst.display()));
            }
            Ok((src, dst))
        })
        .collect()
}
fn move_new(from: &Path, to: &Path) -> io::Result<()> {
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<_>>();
    if unsafe { MoveFileW(wide(from).as_ptr(), wide(to).as_ptr()) } == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}
fn execute(pairs: &[Pair]) -> Result<()> {
    for (i, (src, dst)) in pairs.iter().enumerate() {
        if let Err(e) = move_new(src, dst) {
            let mut error = format!("无法重命名 {}。{e}\n已尝试恢复之前的改名。", src.display());
            for (a, b) in pairs[..i].iter().rev() {
                if move_new(b, a).is_err() {
                    error.push_str(&format!("\n未恢复 {}", b.display()))
                }
            }
            return Err(error);
        }
    }
    Ok(())
}
unsafe fn rename_dialog(h: HWND) -> Result<&'static str> {
    let previous = LAST.with_borrow(|last| last.as_ref().map(|b| b.preview(true)));
    if let Some(preview) = previous {
        let menu = CreatePopupMenu();
        if menu.is_null() {
            return Err("无法创建菜单".into());
        }
        AppendMenuW(menu, MF_STRING, 1, windows_sys::w!("新一批编号…"));
        AppendMenuW(menu, MF_STRING, 2, windows_sys::w!("撤销上次编号…"));
        let mut point = zeroed();
        GetCursorPos(&mut point);
        let choice = TrackPopupMenu(
            menu,
            TPM_RETURNCMD | TPM_NONOTIFY,
            point.x,
            point.y,
            0,
            h,
            null(),
        );
        DestroyMenu(menu);
        match choice {
            1 => {}
            2 if confirm(h, &preview) => {
                undo()?;
                return Ok("已恢复原文件名");
            }
            _ => return Ok("已取消"),
        }
    }
    let mut buf = vec![0u16; 32768];
    let mut ofn: OPENFILENAMEW = zeroed();
    ofn.lStructSize = size_of::<OPENFILENAMEW>() as _;
    ofn.hwndOwner = h;
    ofn.lpstrTitle = windows_sys::w!("选择要添加编号前缀的文件（最多 20 个）");
    ofn.lpstrFile = buf.as_mut_ptr();
    ofn.nMaxFile = buf.len() as _;
    ofn.Flags = OFN_EXPLORER
        | OFN_ALLOWMULTISELECT
        | OFN_NOCHANGEDIR
        | OFN_FILEMUSTEXIST
        | OFN_DONTADDTORECENT
        | OFN_NODEREFERENCELINKS;
    if GetOpenFileNameW(&mut ofn) == 0 {
        return if CommDlgExtendedError() == 0 {
            Ok("已取消")
        } else {
            Err("无法读取所选文件，请减少选择数量。".into())
        };
    }
    let mut items = buf
        .split(|c| *c == 0)
        .take_while(|s| !s.is_empty())
        .map(|s| PathBuf::from(OsString::from_wide(s)));
    let first = items.next().ok_or("未选文件")?;
    let mut files = items.map(|name| first.join(name)).collect::<Vec<_>>();
    if files.is_empty() {
        files.push(first)
    }
    let batch = Batch::prepare(plan(files)?)?;
    let mut preview = batch.preview(false);
    if LAST.with_borrow(Option::is_some) {
        preview.push_str("\n\n成功后将替换上次的撤销记录。")
    }
    if !confirm(h, &preview) {
        return Ok("已取消");
    }
    batch.apply()?;
    LAST.replace(Some(batch.reverse()));
    Ok("再次点击批量重命名可撤销")
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn everything_one_query() {
        let cmd = everything_cmd(Path::new("Everything.exe"), "文件 & x | y");
        assert_eq!(cmd.get_args().count(), 3);
        assert_eq!(cmd.get_args().last().unwrap(), "文件 & x | y");
    }
    #[test]
    fn mask_only() {
        for n in [0, 2, 0xff, -1] {
            assert_eq!(extension_bit(n) ^ n, 2);
            assert_eq!(extension_bit(extension_bit(n)), n)
        }
    }
    #[test]
    fn undo_checks_before_moving_any_file() {
        use std::fs;
        let root = std::env::temp_dir().join(format!("flowdeck-undo-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let a = root.join("第一份.docx");
        let b = root.join("第二份.pdf");
        fs::write(&a, b"a").unwrap();
        fs::write(&b, b"b").unwrap();
        let run = || {
            let batch = Batch::prepare(plan(vec![a.clone(), b.clone()]).unwrap()).unwrap();
            let numbered = batch.pairs[0].1.clone();
            let other = batch.pairs[1].1.clone();
            batch.apply().unwrap();
            LAST.replace(Some(batch.reverse()));
            (numbered, other)
        };
        let (x, y) = run();
        fs::write(&b, b"occupied").unwrap();
        assert!(undo().is_err());
        assert!(x.exists() && y.exists());
        fs::remove_file(&b).unwrap();
        undo().unwrap();
        assert!(undo().is_err());
        assert_eq!(fs::read(&a).unwrap(), b"a");
        assert_eq!(fs::read(&b).unwrap(), b"b");
        let (x, y) = run();
        fs::write(&y, b"modified").unwrap();
        assert!(undo().is_err());
        assert!(x.exists() && y.exists());
        LAST.replace(None);
        fs::remove_file(x).unwrap();
        fs::remove_file(y).unwrap();
        fs::remove_dir(root).unwrap();
    }
    #[test]
    fn rename_and_rollback() {
        use std::fs;
        let dir = std::env::temp_dir().join(format!("flowdeck-rename-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let a = dir.join("a.tar.gz");
        let b = dir.join("B 中文.pdf");
        fs::write(&a, b"a").unwrap();
        fs::write(&b, b"b").unwrap();
        let files = vec![b.clone(), a.clone()];
        let pairs = plan(files.clone()).unwrap();
        assert_eq!(pairs[0].1, dir.join("001_a.tar.gz"));
        fs::write(&pairs[1].1, b"existing").unwrap();
        assert!(plan(files).is_err());
        assert!(execute(&pairs).is_err());
        assert_eq!(fs::read(&a).unwrap(), b"a");
        assert_eq!(fs::read(&pairs[1].1).unwrap(), b"existing");
        fs::remove_file(&pairs[1].1).unwrap();
        execute(&pairs).unwrap();
        for (src, dst) in pairs {
            assert!(!src.exists());
            fs::remove_file(dst).unwrap()
        }
        fs::remove_dir(dir).unwrap();
    }
}
