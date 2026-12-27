//! Resolve selection in the window that opened the panel.
//! Pass a small action id back to the UI, never a path.
use super::*;
pub mod text;
#[cfg(test)]
#[allow(non_snake_case)]
unsafe fn GetCursorPos(pt: &mut POINT) -> i32 {
    if !panel_fixture::BROWSER.get().is_null() {
        (pt.x, pt.y) = panel_fixture::POINTER.get();
        return 1;
    }
    windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos(pt)
}
use std::sync::atomic::{AtomicBool, Ordering};
use windows::{
    core::{Interface, VARIANT},
    Win32::{
        System::{
            Com::*,
            SystemServices::{SFGAO_FILESYSTEM, SFGAO_FOLDER},
        },
        UI::Shell::{
            IFolderView2, IShellBrowser, IShellWindows, IWebBrowserApp, SID_STopLevelBrowser,
            ShellWindows, SIGDN_FILESYSPATH,
        },
    },
};
pub const READY: u32 = WM_APP + 93;
static BUSY: AtomicBool = AtomicBool::new(false);
static SITE_BUSY: AtomicBool = AtomicBool::new(false);
thread_local! {
    static SERIAL:Cell<usize>=const{Cell::new(0)};
    static PICK:Cell<usize>=const{Cell::new(0)};
    static SITE:Cell<Option<(usize,u32)>>=const{Cell::new(None)};
    static FOLLOW:Cell<Option<(std::time::Instant,i32,i32)>>=const{Cell::new(None)};
}
const NAMES: [&str; 7] = [
    "",
    "PDF 工具",
    "文档转换",
    "文档转换",
    "文件夹预览",
    "批量重命名",
    "思源笔记",
];
fn classify(ext: &str, folder: bool) -> usize {
    if folder {
        return 4;
    }
    match ext.to_ascii_lowercase().as_str() {
        "pdf" => 1,
        "png" | "jpg" | "jpeg" | "bmp" | "tif" | "tiff" | "webp" => 2,
        "md" | "markdown" | "docx" | "pptx" | "xlsx" | "html" | "htm" => 3,
        "txt" => 6,
        _ => 0,
    }
}
fn choose(kinds: &[usize]) -> usize {
    match kinds {
        [] => 0,
        [one] => *one,
        many if many.iter().all(|&i| i == 4) => 4,
        many if many.contains(&4) => 0,
        many if many.iter().all(|&i| i == 1) => 1,
        many if many.iter().all(|&i| i == 2) => 2,
        _ => 5,
    }
}
fn recommendation(items: &[(usize, Option<usize>)]) -> usize {
    let kind = choose(&items.iter().map(|i| i.0).collect::<Vec<_>>());
    let page = items
        .first()
        .and_then(|i| i.1)
        .filter(|p| items.iter().all(|i| i.1 == Some(*p)));
    kind + NAMES.len() * page.map_or(0, |p| p + 1)
}
unsafe fn selection(view: &IFolderView2, rules: &layout::FileRules) -> Option<usize> {
    let selected = view.GetSelection(false).ok()?;
    let n = selected.GetCount().ok()?;
    if !(1..=512).contains(&n) {
        return None;
    }
    let mut types = Vec::new();
    let mut folder_parent = None;
    for i in 0..n {
        let item = selected.GetItemAt(i).ok()?;
        let flags = item.GetAttributes(SFGAO_FILESYSTEM | SFGAO_FOLDER).ok()?;
        if flags.0 & SFGAO_FILESYSTEM.0 == 0 {
            return None;
        }
        let name = item.GetDisplayName(SIGDN_FILESYSPATH).ok()?;
        let text = name.to_string();
        CoTaskMemFree(Some(name.0.cast()));
        let text = text.ok()?;
        let ext = std::path::Path::new(&text)
            .extension()
            .and_then(|s| s.to_str())
            .unwrap_or("");
        let folder = flags.0 & SFGAO_FOLDER.0 != 0;
        if folder && n > 1 {
            // Search results can span unrelated folders. Never suggest a broader root.
            let parent = std::path::Path::new(&text).parent()?;
            if folder_parent
                .get_or_insert_with(|| parent.to_path_buf())
                .as_path()
                != parent
            {
                return None;
            }
        }
        let page = if folder || ext.is_empty() {
            None
        } else {
            rules.get(&ext.to_lowercase()).copied()
        };
        types.push((classify(ext, folder), page));
    }
    Some(recommendation(&types))
}
unsafe fn query(root: usize, child: usize, rules: &layout::FileRules) -> Option<usize> {
    if child == 0 || notes::view_id(root as HWND) != child {
        return None;
    }
    let list: IShellWindows = CoCreateInstance(&ShellWindows, None, CLSCTX_LOCAL_SERVER).ok()?;
    let mut found = None;
    for i in 0..list.Count().ok()? {
        let Ok(item) = list.Item(&VARIANT::from(i)) else {
            continue;
        };
        let Ok(web) = item.cast::<IWebBrowserApp>() else {
            continue;
        };
        if !web.HWND().is_ok_and(|h| h.0 as usize == root) {
            continue;
        }
        let svc = item.cast::<IServiceProvider>().ok()?;
        let browser: IShellBrowser = svc.QueryService(&SID_STopLevelBrowser).ok()?;
        let active = browser.QueryActiveShellView().ok()?;
        if active.GetWindow().ok()?.0 as usize == child {
            if found.is_some() {
                return None;
            }
            found = Some(active.cast::<IFolderView2>().ok()?);
        }
    }
    let view = found?;
    let choice = selection(&view, rules)?;
    (choice != 0 && notes::view_id(root as HWND) == child && selection(&view, rules)? == choice)
        .then_some(choice)
}
fn resolve(root: usize, child: usize, rules: &layout::FileRules) -> usize {
    unsafe {
        if CoInitializeEx(None, COINIT_APARTMENTTHREADED).is_err() {
            return 0;
        }
        let result = query(root, child, rules).unwrap_or_default();
        CoUninitialize();
        result
    }
}
pub fn reset() {
    SITE.set(None);
    text::clear();
    stay();
    SERIAL.set(SERIAL.get().wrapping_add(1));
    PICK.set(0);
}
pub fn stay() {
    FOLLOW.set(None);
}
fn follow(page: usize, x: i32, y: i32) {
    if let Some((start, sx, sy)) = FOLLOW.take() {
        if page > 0
            && page <= layout::count()
            && start.elapsed().as_millis() <= 450
            && sx.abs_diff(x) <= 3
            && sy.abs_diff(y) <= 3
            && !search::active()
        {
            STATE.with_borrow_mut(|s| {
                s.page = page - 1;
                s.page_key = None;
                s.hover = -1;
            });
        }
    }
}
mod domain;
use domain::browser_page;
pub fn start(owner: HWND, root: HWND, child: usize, origin: POINT) {
    reset();
    let (rules, pid) = if child == 0 {
        STATE.with_borrow(|s| {
            (
                layout::host_rules(s.page_key.as_deref().unwrap_or_default()),
                s.target_pid,
            )
        })
    } else {
        (layout::file_rules(), 0)
    };
    if child == 0 && (pid == 0 || rules.is_empty()) {
        return;
    }
    let busy = if child == 0 { &SITE_BUSY } else { &BUSY };
    if busy.swap(true, Ordering::AcqRel) {
        return;
    }
    let (owner, root, id) = (owner as usize, root as usize, SERIAL.get());
    if child == 0 {
        SITE.set(Some((root, pid)));
    }
    if !rules.is_empty()
        && (child == 0 || STATE.with_borrow(|s| s.page_key.as_deref() == Some("explorer.exe")))
    {
        // Capture the triggering point, not the cursor after the first frame.
        FOLLOW.set(Some((std::time::Instant::now(), origin.x, origin.y)));
    }
    if std::thread::Builder::new()
        .spawn(move || {
            let result = if child == 0 {
                browser_page(root, pid, &rules).unwrap_or_default()
            } else {
                resolve(root, child, &rules)
            };
            busy.store(false, Ordering::Release);
            unsafe {
                PostMessageW(owner as HWND, READY, id, result as isize);
            }
        })
        .is_err()
    {
        busy.store(false, Ordering::Release);
    }
}
pub unsafe fn accept(h: HWND, id: usize, value: usize) {
    if id != SERIAL.get()
        || value / NAMES.len() > layout::count()
        || IsWindowVisible(h) == 0
        || history::active()
    {
        return;
    }
    if let Some((root, pid)) = SITE.take() {
        let mut current = 0;
        if value > 0
            && STATE.with_borrow(|s| s.target as usize == root && s.target_pid == pid)
            && GetWindowThreadProcessId(root as HWND, &mut current) != 0
            && current == pid
            && IsWindowVisible(root as HWND) != 0
        {
            let mut point = zeroed();
            if GetCursorPos(&mut point) != 0 {
                follow(value / NAMES.len(), point.x, point.y);
                InvalidateRect(h, null(), 0);
            }
        }
        return;
    }
    let valid =
        STATE.with_borrow(|s| s.shell_view != 0 && notes::view_id(s.target) == s.shell_view);
    if valid {
        PICK.set(value % NAMES.len());
        let mut point = zeroed();
        if GetCursorPos(&mut point) != 0 {
            follow(value / NAMES.len(), point.x, point.y);
        }
        InvalidateRect(h, null(), 0);
    }
}
pub fn action() -> Option<&'static str> {
    let name = NAMES[PICK.get()];
    if name.is_empty() || search::active() {
        return None;
    }
    layout::slot(name).map(|_| name)
}
pub fn visible(page: usize) -> i32 {
    let Some(slot) = action().and_then(layout::slot) else {
        return -1;
    };
    if slot < 12 {
        return slot as i32;
    }
    if (slot - 12) / 16 == page {
        return (12 + (slot - 12) % 16) as i32;
    }
    -1
}
pub fn shortcut(page: usize) -> Option<&'static str> {
    action().filter(|_| visible(page) < 0)
}
#[test]
fn suggestion_placement() {
    reset();
    PICK.set(1);
    assert_eq!(visible(0), 12);
    assert_eq!(shortcut(0), None);
    assert_eq!(visible(1), -1);
    assert_eq!(shortcut(1), Some("PDF 工具"));
    for dpi in [96, 120, 144, 192, 240] {
        let hit = |page, searching| {
            view::panel_hit(page, searching, view::px(172, dpi), view::px(240, dpi), dpi)
        };
        assert_eq!(hit(1, false), 54);
        assert_ne!(hit(0, false), 54);
        assert_ne!(hit(1, true), 54);
    }
    PICK.set(6);
    assert_eq!(visible(1), 2);
    assert_eq!(shortcut(1), None);
    reset();
    assert_eq!(action(), None);
    assert_eq!(choose(&[1, 2]), 5);
    assert_eq!(choose(&[4, 2]), 0);
    assert_eq!(choose(&[1, 1]), 1);
}
#[test]
fn mixed_order_is_stable() {
    // Explorer may sort its selection independently of click order.
    let pdf = (1, Some(0));
    let png = (2, Some(0));
    let md = (3, None);
    let folder = (4, None);
    for (third, expected) in [
        ((0, Some(0)), NAMES.len() + 5),
        ((0, Some(1)), 5),
        (md, 5),
        (folder, 0),
    ] {
        let mut items = [pdf, png, third];
        for _ in 0..3 {
            assert_eq!(recommendation(&items), expected);
            items.swap(1, 2);
            assert_eq!(recommendation(&items), expected);
            items.swap(1, 2);
            items.rotate_left(1);
        }
    }
}
#[test]
fn file_page_policy() {
    let n = NAMES.len();
    assert_eq!(recommendation(&[]), 0);
    assert_eq!(recommendation(&[(1, Some(0)), (2, Some(0))]), n + 5);
    assert_eq!(recommendation(&[(1, Some(0)), (2, Some(1))]), 5);
    assert_eq!(recommendation(&[(1, Some(0)), (0, None)]), 5);
    assert_eq!(recommendation(&[(4, None)]), 4);
    assert_eq!(recommendation(&[(4, None), (4, None)]), 4);
    assert_eq!(recommendation(&[(4, None), (4, None), (1, None)]), 0);
    let begin = || FOLLOW.set(Some((std::time::Instant::now(), 10, 20)));
    STATE.with_borrow_mut(|s| s.page = 1);
    begin();
    stay();
    follow(1, 10, 20);
    assert_eq!(STATE.with_borrow(|s| s.page), 1);
    begin();
    follow(1, 50, 20);
    assert_eq!(STATE.with_borrow(|s| s.page), 1);
    FOLLOW.set(Some((
        std::time::Instant::now() - std::time::Duration::from_secs(1),
        10,
        20,
    )));
    follow(1, 10, 20);
    assert_eq!(STATE.with_borrow(|s| s.page), 1);
    begin();
    follow(1, 10, 20);
    assert_eq!(STATE.with_borrow(|s| s.page), 0);
    reset();
}
#[test]
fn real_selection() {
    if let Ok(spec) = std::env::var("FLOWDECK_SUGGEST_FIXTURE") {
        let parts = spec
            .split(',')
            .map(|s| s.parse::<usize>().unwrap())
            .collect::<Vec<_>>();
        unsafe {
            let owner = CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                windows_sys::w!("STATIC"),
                null(),
                WS_POPUP,
                -30000,
                -30000,
                1,
                1,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null()),
                null(),
            );
            assert!(!owner.is_null());
            ShowWindow(owner, SW_SHOWNOACTIVATE);
            let root = parts[0] as HWND;
            layout::fixture_extensions();
            let key = page_memory::key(root);
            assert_eq!(key.as_deref(), Some("explorer.exe"));
            STATE.with_borrow_mut(|s| {
                s.target = root;
                s.shell_view = parts[1];
                s.page = 1;
                s.page_key = key;
            });
            let mut point = zeroed();
            assert_ne!(GetCursorPos(&mut point), 0);
            start(owner, root, parts[1], point);
            let mut msg = zeroed();
            let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
            while PeekMessageW(&mut msg, owner, READY, READY, PM_REMOVE) == 0 {
                assert!(
                    std::time::Instant::now() < deadline,
                    "selection task timed out"
                );
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            assert_eq!(msg.lParam as usize, parts[2] + parts[3] * NAMES.len());
            accept(owner, msg.wParam, msg.lParam as usize);
            assert_eq!(PICK.get(), parts[2]);
            assert_eq!(
                STATE.with_borrow(|s| s.page),
                if parts[3] == 1 { 0 } else { 1 }
            );
            reset();
            accept(owner, msg.wParam, 1);
            assert_eq!(action(), None);
            DestroyWindow(owner);
        }
    }
}
