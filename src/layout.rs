use super::*;
#[derive(Clone, PartialEq, Debug)]
struct Tile {
    slot: usize,
    link: Option<String>,
    action: &'static str,
    title: String,
    icon: &'static str,
}
fn defaults() -> Vec<Tile> {
    actions::FIXED
        .iter()
        .chain(LABELS.iter().flatten())
        .enumerate()
        .filter(|(_, a)| !a.is_empty())
        .map(|(slot, &a)| Tile {
            slot,
            link: None,
            action: a,
            title: a.to_owned(),
            icon: a,
        })
        .collect()
}
thread_local! {static LIST:RefCell<Vec<Tile>>=RefCell::new(defaults());}
pub const MAX_PAGES: usize = 12;
type Pages = Vec<(String, String)>;
fn default_pages() -> Pages {
    vec![
        ("office".into(), "文件与办公".into()),
        ("files".into(), "文件管理".into()),
    ]
}
fn starter() -> (Pages, Vec<Tile>, Bindings) {
    let mut tiles = defaults();
    let office_count = LABELS[0].iter().filter(|name| !name.is_empty()).count();
    for tile in &mut tiles {
        if tile.slot >= 28 {
            tile.slot -= 16 - office_count;
        }
    }
    (vec![default_pages().remove(0)], tiles, Bindings::new())
}

#[test]
fn starter_puts_all_file_actions_on_one_page() {
    let (pages, tiles, bindings) = starter();
    assert_eq!(pages, [("office".into(), "文件与办公".into())]);
    assert!(bindings.is_empty());
    let lower: Vec<_> = tiles
        .iter()
        .filter(|tile| tile.slot >= 12)
        .map(|tile| (tile.slot, tile.action))
        .collect();
    assert_eq!(
        lower,
        [
            (12, "PDF 工具"),
            (13, "文档转换"),
            (14, "批量重命名"),
            (15, "显隐扩展名"),
            (16, "文件夹预览")
        ]
    );
}
thread_local! {static PAGES:RefCell<Pages>=RefCell::new(default_pages());}
pub fn count() -> usize {
    PAGES.with_borrow(Vec::len)
}
pub fn page(n: usize) -> (String, String) {
    PAGES.with_borrow(|v| v[n].clone())
}
pub fn resolve(saved: Option<&str>) -> usize {
    PAGES.with_borrow(|v| {
        let index = |key: &str| v.iter().position(|(id, _)| id == key);
        saved.and_then(index).unwrap_or(0)
    })
}
type Bindings = std::collections::BTreeMap<String, String>;
pub type FileRules = std::collections::BTreeMap<String, usize>;
#[cfg(test)]
pub fn fixture_extensions() {
    let (_,_,rules)=decode("@app\texplorer.exe|*.pdf\toffice\n@app\texplorer.exe|*.png\toffice\n@app\texplorer.exe|*.xyz\toffice\n").unwrap();
    BINDINGS.replace(rules);
}

#[cfg(test)]
pub fn fixture_default_layout() {
    let path = std::path::PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap())
        .join("FlowDeck/layout.tsv");
    if !path.exists() {
        let data = defaults()
            .iter()
            .map(|tile| {
                format!(
                    "{}\t{}\t{}\t{}\n",
                    tile.slot, tile.action, tile.title, tile.icon
                )
            })
            .collect::<String>();
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, data).unwrap();
    }
}
pub fn file_rules() -> FileRules {
    page_rules("explorer.exe|*.")
}
pub fn host_rules(exe: &str) -> FileRules {
    if !matches!(exe, "msedge.exe" | "chrome.exe") {
        return FileRules::new();
    }
    page_rules(&format!("{exe}|host:"))
}
fn page_rules(prefix: &str) -> FileRules {
    BINDINGS.with_borrow(|rules| {
        PAGES.with_borrow(|pages| {
            rules
                .iter()
                .filter_map(|(key, page)| {
                    let ext = key.strip_prefix(prefix)?;
                    let i = pages.iter().position(|(id, _)| id == page)?;
                    Some((ext.to_owned(), i))
                })
                .collect()
        })
    })
}
thread_local! {static BINDINGS:RefCell<Bindings>=RefCell::new(Bindings::new());}
pub fn preferred_page(exe: &str) -> Option<String> {
    BINDINGS
        .with_borrow(|rules| rules.get(exe).cloned())
        .or_else(|| page_memory::recall(exe))
}
fn binding_name(raw: &str) -> Option<String> {
    let Some((exe, term)) = raw.split_once('|') else {
        return page_memory::normalized(raw);
    };
    let term = term.to_lowercase();
    if let Some(host) = term.strip_prefix("host:") {
        if !matches!(
            exe.to_ascii_lowercase().as_str(),
            "msedge.exe" | "chrome.exe"
        ) || host.split('.').any(|part| {
            part.is_empty()
                || part.starts_with('-')
                || part.ends_with('-')
                || !part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        }) {
            return None;
        }
    }
    if exe.eq_ignore_ascii_case("explorer.exe") {
        if let Some(ext) = term.strip_prefix("*.") {
            if ext.is_empty()
                || ext
                    .chars()
                    .any(|c| c.is_whitespace() || "\\/:*?\"<>|.".contains(c))
            {
                return None;
            }
        }
    }
    if term.trim() != term
        || term.is_empty()
        || term.contains('|')
        || term.chars().count() > 64
        || term.chars().any(char::is_control)
    {
        return None;
    }
    Some(format!("{}|{}", page_memory::normalized(exe)?, term))
}

// Read only captions for applications with an explicit rule. Never retain a
// window caption in the page memory, profile or diagnostics.
pub unsafe fn window_page(key: Option<String>, target: HWND) -> (Option<String>, Option<String>) {
    let Some(exe) = key.as_deref() else {
        return (None, None);
    };
    let matched = BINDINGS.with_borrow(|rules| {
        let prefix = format!("{exe}|");
        let mut candidates = rules
            .range(prefix.clone()..)
            .map_while(|(key, page)| key.strip_prefix(&prefix).map(|term| (term, page)))
            .filter(|(term, _)| exe != "explorer.exe" || !term.starts_with("*."))
            .filter(|(term, _)| !term.starts_with("host:"))
            .peekable();
        if candidates.peek().is_none() || target.is_null() {
            return None;
        }
        let mut buf = [0u16; 2049];
        let n = GetWindowTextW(target, buf.as_mut_ptr(), buf.len() as i32);
        if n <= 0 || n as usize >= buf.len() - 1 {
            return None;
        }
        let caption = String::from_utf16_lossy(&buf[..n as usize]).to_lowercase();
        candidates
            .filter_map(|(term, page)| {
                let pos = caption.find(term)?;
                Some(((term.chars().count(), std::cmp::Reverse(pos)), page))
            })
            .max_by_key(|(rank, _)| *rank)
            .map(|(_, page)| page.clone())
    });
    // A turn inside a special window must not replace the ordinary app's last page.
    if matched.is_some() {
        (matched, None)
    } else {
        (preferred_page(exe), key)
    }
}
#[test]
fn browser_rules() {
    let (_,_,rules)=decode("@app\tChrome.exe|host:Docs.Example.com\tfiles\n@app\tmsedge.exe|host:docs.example.com\toffice\n").unwrap();
    BINDINGS.replace(rules);
    assert_eq!(host_rules("chrome.exe").get("docs.example.com"), Some(&1));
    assert_eq!(host_rules("msedge.exe").get("docs.example.com"), Some(&0));
    assert!(host_rules("chrome.exe")
        .get("other.docs.example.com")
        .is_none());
    assert!(host_rules("word.exe").is_empty());
    for invalid in [
        "word.exe|host:a",
        "chrome.exe|host:",
        "chrome.exe|host:*.com",
        "msedge.exe|host:a/b",
        "chrome.exe|host:a..b",
        "chrome.exe|host:-a",
    ] {
        assert!(binding_name(invalid).is_none());
    }
    BINDINGS.replace(Bindings::new());
}
fn decode(s: &str) -> Option<(Pages, Vec<Tile>, Bindings)> {
    let mut pages = Pages::new();
    let mut rest = s;
    while rest.starts_with("@page\t") {
        let (row, next) = rest.split_once('\n').unwrap_or((rest, ""));
        let (id, title) = row
            .trim_end_matches('\r')
            .strip_prefix("@page\t")?
            .split_once('\t')?;
        if pages.len() >= MAX_PAGES
            || id.is_empty()
            || id.len() > 16
            || !id
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
            || pages.iter().any(|(key, _)| key == id)
            || title.is_empty()
            || title.trim() != title
            || title.chars().count() > 10
            || title.chars().any(char::is_control)
        {
            return None;
        }
        pages.push((id.into(), title.into()));
        rest = next;
    }
    if pages.is_empty() {
        pages = default_pages();
    }
    let mut bindings = Bindings::new();
    while let Some(tail) = rest.strip_prefix("@app\t") {
        let (row, next) = tail.split_once('\n').unwrap_or((tail, ""));
        let (exe, id) = row.trim_end_matches('\r').split_once('\t')?;
        let name = binding_name(exe)?;
        if bindings.len() >= 128
            || !pages.iter().any(|(key, _)| key == id)
            || bindings.insert(name, id.into()).is_some()
        {
            return None;
        }
        rest = next;
    }
    let items = parse(rest, pages.len())?;
    Some((pages, items, bindings))
}
fn known(name: &str) -> Option<&'static str> {
    actions::FIXED
        .iter()
        .chain(LABELS.iter().flatten())
        .chain(
            [
                "资源管理器",
                "任务管理器",
                "记事本",
                "计算器",
                "画图",
                "控制面板",
                "放大镜",
                "设置",
                "AI 文档翻译",
            ]
            .iter(),
        )
        .copied()
        .find(|s| !s.is_empty() && *s == name)
}
// A bounded static name per slot keeps user strings out of the static label pool.
fn link_name(slot: usize) -> Option<&'static str> {
    static NAMES: std::sync::LazyLock<Vec<String>> =
        std::sync::LazyLock::new(|| (0..12 + 16 * MAX_PAGES).map(|i| format!("@{i}")).collect());
    NAMES.get(slot).map(String::as_str)
}
pub fn link(action: &str) -> Option<String> {
    LIST.with_borrow(|v| v.iter().find(|e| e.action == action)?.link.clone())
}
fn parse(s: &str, pages: usize) -> Option<Vec<Tile>> {
    let mut out = Vec::<Tile>::new();
    for row in s.lines() {
        let mut fields = row.split('\t');
        let slot = fields.next()?.parse::<usize>().ok()?;
        let name = fields.next()?;
        let (action, link) = if let Some(id) = name.strip_prefix("local-") {
            if id.len() != 32
                || !id
                    .bytes()
                    .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
                || out.iter().any(|t| t.link.as_deref() == Some(name))
            {
                return None;
            }
            (link_name(slot)?, Some(name.to_owned()))
        } else {
            (known(name)?, None)
        };
        let title = fields.next()?;
        let icon = known(fields.next()?)?;
        if slot >= 12 + 16 * pages
            || title.trim().is_empty()
            || title.chars().count() > 12
            || title.chars().any(char::is_control)
            || fields.next().is_some()
            || out.iter().any(|t| t.slot == slot || t.action == action)
        {
            return None;
        }
        out.push(Tile {
            slot,
            link,
            action,
            title: title.to_string(),
            icon,
        });
    }
    out.sort_by_key(|t| t.slot);
    Some(out)
}
pub fn refresh() -> bool {
    let (pages, new, bindings) = std::env::var_os("LOCALAPPDATA")
        .map(std::path::PathBuf::from)
        .map(|p| p.join("FlowDeck/layout.tsv"))
        .filter(|p| p.metadata().is_ok_and(|m| m.len() < 16384))
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|s| decode(&s))
        .unwrap_or_else(starter);
    let bindings_changed = BINDINGS.with_borrow_mut(|v| std::mem::replace(v, bindings) != *v);
    let changed = PAGES.with_borrow_mut(|v| std::mem::replace(v, pages) != *v);
    LIST.with_borrow_mut(|old| {
        if *old == new {
            changed || bindings_changed
        } else {
            *old = new;
            true
        }
    })
}
pub fn entries() -> Vec<&'static str> {
    LIST.with_borrow(|v| v.iter().map(|e| e.action).collect())
}
pub fn item(i: usize) -> Option<&'static str> {
    LIST.with_borrow(|v| v.iter().find(|e| e.slot == i).map(|e| e.action))
}
pub fn slot(action: &str) -> Option<usize> {
    LIST.with_borrow(|v| v.iter().find(|e| e.action == action).map(|e| e.slot))
}
pub fn display(action: &'static str) -> (String, &'static str) {
    LIST.with_borrow(|v| {
        v.iter()
            .find(|e| e.action == action)
            .map(|e| {
                let label = if language::english() && e.link.is_none() && e.title == action {
                    language::action(action).to_owned()
                } else {
                    e.title.clone()
                };
                (label, e.icon)
            })
            .unwrap_or_else(|| {
                (
                    language::text(action, language::action(action)).into(),
                    action,
                )
            })
    })
}
#[test]
fn bilingual_layout_titles() {
    let previous=LIST.replace(parse("0\t置顶窗口\t置顶窗口\t置顶窗口\n1\t思源笔记\t我的收藏\t计算器\n2\tlocal-00112233445566778899aabbccddeeff\t置顶窗口\t思源笔记",2).unwrap());
    language::test_english(true);
    assert_eq!(display("置顶窗口"), ("Pin window".into(), "置顶窗口"));
    assert_eq!(display("思源笔记"), ("我的收藏".into(), "计算器"));
    assert_eq!(display(item(2).unwrap()).0, "置顶窗口");
    assert_eq!(
        language::heading(("office".into(), "文件与办公".into())),
        "Office"
    );
    assert_eq!(
        language::heading(("office".into(), "我的办公".into())),
        "我的办公"
    );
    assert_eq!(
        language::heading(("custom".into(), "文件管理".into())),
        "文件管理"
    );
    assert_eq!(item(0), Some("置顶窗口"));
    language::test_english(false);
    assert_eq!(display("置顶窗口").0, "置顶窗口");
    LIST.replace(previous);
}
#[test]
fn title_rule_hidden_window() {
    let (_, _, rules) = decode(concat!(
        "@app\tViewer.exe\toffice\n",
        "@app\texplorer.exe|*.PDF\toffice\n",
        "@app\tviewer.exe|思源\tfiles\n",
        "@app\tviewer.exe|思源笔记\toffice\n",
        "@app\tviewer.exe|.PDF\tfiles\n",
        "@app\tviewer.exe|.TXT\toffice\n",
        "@app\tother.exe\toffice\n"
    ))
    .unwrap();
    BINDINGS.replace(rules);
    unsafe {
        assert_eq!(file_rules().get("pdf"), Some(&resolve(Some("office"))));
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            1,
            1,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!h.is_null());
        for (title, want) in [
            ("普通窗口", "office"),
            ("思源 - Viewer", "files"),
            ("思源笔记 - Viewer", "office"),
            ("A.pdf - Viewer", "files"),
            ("B.txt - A.PDF", "office"),
            ("A.pdf - B.txt", "files"),
            ("", "office"),
        ] {
            let text = title.encode_utf16().chain([0]).collect::<Vec<_>>();
            SetWindowTextW(h, text.as_ptr());
            let (page, key) = window_page(Some("viewer.exe".into()), h);
            assert_eq!(page.as_deref(), Some(want));
            assert_eq!(key.is_some(), matches!(title, "普通窗口" | ""));
            assert_eq!(
                window_page(Some("other.exe".into()), h).0.as_deref(),
                Some("office")
            );
        }
        DestroyWindow(h);
    }
    for bad in [
        "viewer.exe|",
        "viewer.exe|a|b",
        "viewer.exe|  PDF",
        "viewer.exe|\rtitle",
    ] {
        assert!(decode(&format!("@app\t{bad}\tfiles")).is_none());
    }
    assert!(decode("@app\tA.exe|pdf\toffice\n@app\ta.exe|PDF\tfiles").is_none());
}
#[test]
fn right_click_hidden_panel() {
    // Only forward the messages under test. In particular, do not run
    // resident startup, tray registration or the normal WM_DESTROY path.
    use windows_sys::Win32::UI::Shell::{DefSubclassProc, SetWindowSubclass};
    unsafe extern "system" fn route(
        h: HWND,
        m: u32,
        w: usize,
        l: isize,
        _id: usize,
        _data: usize,
    ) -> isize {
        match m {
            WM_COMMAND | WM_MOUSEWHEEL | WM_RBUTTONUP => crate::proc(h, m, w, l),
            _ => DefSubclassProc(h, m, w, l),
        }
    }
    unsafe {
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            800,
            1000,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!h.is_null());
        assert_ne!(SetWindowSubclass(h, Some(route), 1, 0), 0);
        search::create(h);
        let dpi = GetDpiForWindow(h).max(96);
        let click = |x, y| {
            let l = view::px(x, dpi) as isize | ((view::px(y, dpi) as isize) << 16);
            SendMessageW(h, WM_RBUTTONUP, 0, l);
            notes::EDIT_REQUEST.take()
        };
        for page in [0, 1, 0] {
            assert_eq!(STATE.with_borrow(|s| s.page), page);
            for i in 0..28 {
                let expected = if i < 12 {
                    actions::FIXED[i]
                } else {
                    LABELS[page][i - 12]
                };
                let slot = if i < 12 { i } else { i + 16 * page };
                assert_eq!(
                    click(
                        56 + 96 * (i % 4) as i32,
                        74 + 60 * (i / 4) as i32 + if i >= 12 { 32 } else { 0 }
                    ),
                    Some(format!("layout={slot}:{expected}"))
                );
            }
            assert_eq!(click(315, 240), None);
            SendMessageW(h, WM_MOUSEWHEEL, (-120i32 as u16 as usize) << 16, 0);
        }
        SetWindowTextW(search::edit(), windows_sys::w!("PDF"));
        assert_eq!(click(56, 286).as_deref(), Some("layout=12:PDF 工具"));
        assert_eq!(click(152, 286), None);
        assert_eq!(click(56, 74).as_deref(), Some("layout=0:置顶窗口"));
        SetWindowTextW(search::edit(), windows_sys::w!("文件夹预览"));
        assert_eq!(click(56, 286).as_deref(), Some("layout=30:文件夹预览"));
        SetWindowTextW(search::edit(), windows_sys::w!("没有此动作"));
        assert_eq!(click(56, 286), None);
        search::reset();
        search::destroy();
        DestroyWindow(h);
    }
}
#[test]
fn hidden_page_window() {
    if std::env::var_os("FLOWDECK_TEST_HIDDEN_WINDOW").is_none() {
        return;
    }
    use std::io::{Read, Write};
    unsafe {
        let h = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            1,
            1,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!h.is_null());
        println!("\nWINDOW={}", h as usize);
        std::io::stdout().flush().unwrap();
        let _ = std::io::stdin().read(&mut [0u8; 1]);
        DestroyWindow(h);
    }
}
#[cfg(test)]
fn hidden_key(root: &std::path::Path, name: &str) -> String {
    use std::{
        io::{BufRead, Read},
        process::{Command, Stdio},
    };
    let path = root.join(name);
    if !path.exists() {
        std::fs::copy(std::env::current_exe().unwrap(), &path).unwrap();
    }
    let mut child = Command::new(path)
        .args(["--exact", "layout::hidden_page_window", "--nocapture"])
        .env("FLOWDECK_TEST_HIDDEN_WINDOW", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut reader = std::io::BufReader::new(child.stdout.take().unwrap());
    let hwnd = reader
        .by_ref()
        .lines()
        .find_map(|line| line.ok()?.strip_prefix("WINDOW=")?.parse::<usize>().ok())
        .unwrap();
    let key = unsafe { page_memory::key(hwnd as HWND) };
    drop(child.stdin.take());
    std::io::copy(&mut reader, &mut std::io::sink()).unwrap();
    assert!(child.wait().unwrap().success());
    assert_eq!(key.as_deref(), Some(name));
    key.unwrap()
}
#[test]
fn pages_across_processes() {
    use std::{fs, process::Command};
    const VAR: &str = "FLOWDECK_TEST_PAGE_STAGE";
    if let Ok(stage) = std::env::var(VAR) {
        let base = std::path::PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap());
        assert!(base.starts_with(std::env::temp_dir()));
        page_memory::TEST_LOCATION.set(Some(base.join("FlowDeck/page-memory.tsv")));
        assert!(refresh());
        let a = &*hidden_key(&base, "mock-office.exe");
        let b = &*hidden_key(&base, "mock-files.exe");
        let restore = |name: &str| resolve(page_memory::recall(name).as_deref());
        match stage.as_str() {
            "first" => {
                assert_eq!(count(), 5);
                STATE.with_borrow_mut(|s| s.page_key = Some(a.into()));
                turn(4);
                assert_eq!(search::item(4, 12), Some("思源笔记"));
                STATE.with_borrow_mut(|s| s.page_key = Some(b.into()));
                turn(2);
                assert_eq!(STATE.with_borrow(|s| s.page), 1);
            }
            "second" => {
                assert_eq!(restore(a), 0);
                assert_eq!(restore(b), 2);
                assert_eq!(page(0).1, "归档");
                assert_eq!(search::item(0, 12), Some("思源笔记"));
                assert_eq!(entries().len(), 1);
                assert_eq!(restore("unknown.exe"), 0);
            }
            "last" => {
                assert_eq!(restore(a), 0);
                assert_eq!(restore(b), 0);
            }
            _ => panic!("unknown stage"),
        }
        return;
    }
    let root = std::env::temp_dir().join(format!(
        "flowdeck-pages-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&root).unwrap();
    let dir = root.join("FlowDeck");
    fs::create_dir(&dir).unwrap();
    for (stage,rows) in [
        ("first","@page\toffice\t办公\n@page\tfiles\t文件\n@page\ta\t甲\n@page\tb\t乙\n@page\tnote\t收藏\n76\t思源笔记\t收集\t思源笔记"),
        ("second","@page\tnote\t归档\n@page\toffice\t办公\n@page\tfiles\t文件\n12\t思源笔记\t收集\t思源笔记"),
        ("last","@page\tfiles\t文件\n@page\toffice\t办公")
    ]{
        fs::write(dir.join("layout.tsv"),rows).unwrap();
        let output=Command::new(std::env::current_exe().unwrap()).args(["--exact","layout::pages_across_processes"]).env("LOCALAPPDATA",&root).env(VAR,stage).output().unwrap();
        let log=String::from_utf8_lossy(&output.stdout);
        assert!(output.status.success() && log.contains("1 passed"),"{stage} {log}");
    }
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn local_launch() {
    use std::{fs, process::Command};
    const STAGE: &str = "FLOWDECK_LINK_PROBE";
    let id = "local-00000000000000000000000000000001";
    if let Some(root) = std::env::var_os(STAGE) {
        let root = std::path::PathBuf::from(root);
        assert!(root.starts_with(std::env::temp_dir()));
        assert_eq!(std::env::var_os("LOCALAPPDATA").unwrap(), root);
        let marker = root.join("ok.txt");
        assert!(refresh());
        let label = search::item(0, 5).unwrap();
        assert_eq!(link(label).as_deref(), Some(id));
        assert!(!marker.exists());
        assert!(unsafe { actions::run(label, std::ptr::null_mut(), &mut vec![]) });
        for _ in 0..100 {
            if fs::read(&marker).unwrap_or_default() == b"ok" {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        panic!("shortcut target did not start")
    }
    let root = std::env::temp_dir().join(format!("FlowDeck 本机 {}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let dir = root.join("FlowDeck/shortcuts");
    fs::create_dir_all(&dir).unwrap();
    let exe = root.join("测试 入口.exe");
    let probe = root.join("probe.rs");
    fs::write(&probe,r#"#![windows_subsystem="windows"]
        fn main(){std::fs::write(std::env::current_exe().unwrap().with_file_name("ok.txt"),"ok").unwrap()}"#).unwrap();
    assert!(Command::new("rustc")
        .arg(&probe)
        .arg("-o")
        .arg(&exe)
        .status()
        .unwrap()
        .success());
    fs::write(dir.join(id), exe.to_str().unwrap()).unwrap();
    fs::write(
        root.join("FlowDeck/layout.tsv"),
        format!("5\t{id}\t测试\t资源管理器"),
    )
    .unwrap();
    let result = Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "layout::local_launch"])
        .env(STAGE, &root)
        .env("LOCALAPPDATA", &root)
        .output()
        .unwrap();
    fs::remove_dir_all(root).unwrap();
    assert!(
        result.status.success() && String::from_utf8_lossy(&result.stdout).contains("1 passed"),
        "{result:?}"
    );
}
#[test]
fn local_shortcut_identity() {
    let id = "local-0123456789abcdef0123456789abcdef";
    let row = format!("41\t{id}\t我的文档\t资源管理器");
    let v = parse(&row, 2).unwrap();
    assert_eq!(v[0].link.as_deref(), Some(id));
    assert_eq!(v[0].slot, 41);
    assert!(parse(&format!("{row}\n{}", row.replace("41\t", "42\t")), 2).is_none());
    assert!(parse(&row.replace(id, "local-../private"), 2).is_none());
    let old = LIST.replace(v);
    let label = item(41).unwrap();
    assert_eq!(link(label).as_deref(), Some(id));
    assert_eq!(display(label), ("我的文档".to_string(), "资源管理器"));
    LIST.replace(old);
}
#[test]
fn round_trip() {
    let parse = |s: &str| parse(s, 2);
    assert_eq!(
        parse("0\t思源笔记\t收集\t计算器\n12\t置顶窗口\t钉住\t置顶窗口\n").unwrap()[0].title,
        "收集"
    );
    assert!(parse("0\tcmd\t执行\t设置").is_none());
    assert_eq!(parse("1\t设置\t设置\t设置").unwrap()[0].slot, 1);
    assert!(parse("1\t设置\t设置\t设置\n1\t计算器\t算\t设置").is_none());
    assert_eq!(parse(""), Some(vec![]));
}
#[test]
fn dynamic_pages() {
    let (v, items, _) = decode(
        "@page\tfiles\t文件\n@page\tnew\t会议\n@page\toffice\t文档\n44\t思源笔记\t收集\t计算器",
    )
    .unwrap();
    assert_eq!(items[0].slot, 44);
    let previous = PAGES.replace(v);
    assert_eq!(resolve(None), 0);
    assert_eq!(resolve(Some("removed")), 0);
    assert_eq!(resolve(Some("new")), 1);
    PAGES.set(previous);
    assert!(decode("@page\ta\t1\n@page\ta\t2").is_none());
    assert!(decode("@page\ta\t1\n28\t设置\t设置\t设置").is_none());
    assert_eq!(
        decode("@page\ta\t1\n13\t设置\t设置\t设置").unwrap().1[0].slot,
        13
    );
    assert!(decode("@page\ta\t1\n").is_some());
}

#[test]
fn named_sparse_slots() {
    let (_, tiles, _) = decode(
        "11\t设置\t首选项\t计算器\n27\t思源笔记\t收藏\t思源笔记\n43\t置顶窗口\t钉住\t置顶窗口",
    )
    .unwrap();
    let old = LIST.replace(tiles);
    for slot_id in 0..44 {
        assert_eq!(
            item(slot_id),
            match slot_id {
                11 => Some("设置"),
                27 => Some("思源笔记"),
                43 => Some("置顶窗口"),
                _ => None,
            }
        );
    }
    assert_eq!(slot("置顶窗口"), Some(43));
    #[cfg(feature = "slint-ui")]
    for (start, len, caption) in [(0, 12, "首选项"), (12, 16, "收藏"), (28, 16, "钉住")] {
        let names = slint_ui::slot_titles(start, len);
        assert_eq!(names.len(), len);
        assert!(names[..len - 1].iter().all(String::is_empty));
        assert_eq!(names[len - 1], caption);
    }
    LIST.set(old);
}
#[test]
fn explicit_pages() {
    let (_, _, rules) = decode("@app\tFeishu.EXE\tfiles\n@app\tchrome.exe\toffice").unwrap();
    let previous = BINDINGS.replace(rules);
    assert_eq!(resolve(preferred_page("feishu.exe").as_deref()), 1);
    assert_eq!(resolve(preferred_page("chrome.exe").as_deref()), 0);
    BINDINGS.set(previous);
    for bad in [
        "@app\tx.exe\tmissing",
        "@app\tD:\\x.exe\tfiles",
        "@app\tx.exe\tfiles\n@app\tX.EXE\toffice",
    ] {
        assert!(decode(bad).is_none());
    }
}
