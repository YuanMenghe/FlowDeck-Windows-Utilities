use super::*;
use windows::Win32::UI::Accessibility::*;

fn host(value: &str) -> Option<String> {
    let (scheme, rest) = value.split_once("://")?;
    if !matches!(scheme, "http" | "https") {
        return None;
    }
    let authority = rest.split(['/', '?', '#']).next()?;
    let name = match authority.split_once(':') {
        None => authority,
        Some((name, port)) => {
            port.parse::<u16>().ok()?;
            name
        }
    };
    let name = name.strip_suffix('.').unwrap_or(name);
    (!name.is_empty()
        && name.len() <= 59
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-')))
    .then(|| name.to_ascii_lowercase())
}

unsafe fn lookup(root: usize, pid: u32, rules: &layout::FileRules) -> Option<usize> {
    let h = root as HWND;
    let valid = || {
        let mut current = 0;
        GetWindowThreadProcessId(h, &mut current) != 0
            && current == pid
            && IsWindowVisible(h) != 0
            && IsIconic(h) == 0
    };
    if !valid()
        || !matches!(
            page_memory::key(h).as_deref(),
            Some("chrome.exe" | "msedge.exe")
        )
    {
        return None;
    }
    let ui: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).ok()?;
    let window = ui
        .ElementFromHandle(windows::Win32::Foundation::HWND(h))
        .ok()?;
    let filter = ui
        .CreatePropertyCondition(
            UIA_ControlTypePropertyId,
            &VARIANT::from(UIA_DocumentControlTypeId.0),
        )
        .ok()?;
    let document = || {
        let docs = window.FindAll(TreeScope_Descendants, &filter).ok()?;
        let mut one = None;
        for i in 0..docs.Length().ok()? {
            let doc = docs.GetElement(i).ok()?;
            if doc.CurrentIsOffscreen().ok()?.as_bool() {
                continue;
            }
            let r = doc.CurrentBoundingRectangle().ok()?;
            if r.right <= r.left || r.bottom <= r.top {
                continue;
            }
            if one.is_some() || doc.CurrentIsPassword().ok()?.as_bool() {
                return None;
            }
            one = Some(doc);
        }
        let doc = one?;
        let provider: IUIAutomationValuePattern =
            doc.GetCurrentPatternAs(UIA_ValuePatternId).ok()?;
        let url = provider.CurrentValue().ok()?;
        if url.len() > 8192 {
            return None;
        }
        Some((doc, url))
    };
    // Chromium may only expose its document after the first UIA query.
    let start = std::time::Instant::now();
    let (first, url) = loop {
        if let Some(found) = document() {
            break found;
        }
        if !valid() || start.elapsed().as_millis() >= 240 {
            return None;
        }
        std::thread::sleep(std::time::Duration::from_millis(35));
    };
    let page = rules.get(&host(&String::from_utf16(url.as_wide()).ok()?)?)?;
    let (last, again) = document()?;
    (url == again && ui.CompareElements(&first, &last).ok()?.as_bool() && valid())
        .then_some((page + 1) * NAMES.len())
}
pub(super) fn browser_page(root: usize, pid: u32, rules: &layout::FileRules) -> Option<usize> {
    unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED).ok().ok()?;
        let result = lookup(root, pid, rules);
        CoUninitialize();
        result
    }
}
#[test]
fn domain_only() {
    assert_eq!(
        host("https://Docs.Example.com:8443/path?a=b#fragment").as_deref(),
        Some("docs.example.com")
    );
    for invalid in [
        "file:///a",
        "https://good.com@bad.com",
        "data:text/html,abc",
        "https://foo:abc/",
        "https://foo\\bar",
    ] {
        assert!(host(invalid).is_none());
    }
}
#[test]
#[ignore = "verify_domain.py supplies the private browser"]
fn isolated_browser() {
    let id = |key| std::env::var(key).unwrap().parse::<usize>().unwrap();
    let (root, pid) = (id("FD_HWND"), id("FD_PID") as u32);
    let rules = layout::FileRules::from([("127.0.0.1".into(), 1)]);
    assert_eq!(browser_page(root, pid + 1, &rules), None);
    let start = std::time::Instant::now();
    let result = browser_page(root, pid, &rules);
    println!("ms={}", start.elapsed().as_millis());
    if let Some(value) = result {
        let begin = || FOLLOW.set(Some((start, 10, 20)));
        STATE.with_borrow_mut(|s| {
            s.page = 0;
            s.page_key = Some("chrome.exe".into());
        });
        begin();
        stay();
        follow(value / NAMES.len(), 10, 20);
        assert_eq!(STATE.with_borrow(|s| s.page), 0);
        begin();
        follow(value / NAMES.len(), 30, 20);
        assert_eq!(STATE.with_borrow(|s| s.page), 0);
        begin();
        follow(value / NAMES.len(), 10, 20);
        assert_eq!(
            STATE.with_borrow(|s| (s.page, s.page_key.clone())),
            if start.elapsed().as_millis() <= 450 {
                (1, None)
            } else {
                (0, Some("chrome.exe".into()))
            }
        );
    }
    assert_eq!(
        result,
        if id("FD_EXPECT") == 1 {
            Some(2 * NAMES.len())
        } else {
            None
        }
    );
}
