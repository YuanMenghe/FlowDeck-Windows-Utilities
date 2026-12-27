//! Portable pin rules deliberately contain no window titles, handles or full paths.
use super::*;
use std::{
    collections::BTreeSet,
    fs,
    io::Write,
    path::{Path, PathBuf},
};
use windows_sys::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION,
};

#[derive(Debug, PartialEq, Eq, Ord, PartialOrd, Clone)]
pub(crate) struct Rule(pub String, pub String);
const EXACT: &str = "@fd1:";

fn parts(cls: &str) -> Option<(&str, &str)> {
    let (hash, class) = cls.strip_prefix(EXACT)?.split_once(':')?;
    (hash.len() == 64
        && !hash.bytes().any(|b| b.is_ascii_uppercase())
        && hash.bytes().all(|b| b.is_ascii_hexdigit())
        && !class.trim().is_empty()
        && !class.starts_with(EXACT))
    .then_some((hash, class))
}

pub(crate) unsafe fn title_key(t: HWND, base: &Rule) -> Option<Rule> {
    use windows_sys::Win32::Security::Cryptography::*;
    let mut buf = [0u16; 2049];
    let len = GetWindowTextW(t, buf.as_mut_ptr(), buf.len() as i32);
    if len <= 0 || len >= 2048 || GetWindowTextLengthW(t) != len {
        return None;
    }
    let text = String::from_utf16(&buf[..len as usize]).ok()?;
    if text.trim().is_empty() {
        return None;
    }
    let mut handle = null_mut();
    if BCryptOpenAlgorithmProvider(&mut handle, BCRYPT_SHA256_ALGORITHM, null(), 0) < 0 {
        return None;
    }
    let mut digest = [0u8; 32];
    let status = BCryptHash(
        handle,
        null(),
        0,
        text.as_ptr(),
        text.len() as u32,
        digest.as_mut_ptr(),
        32,
    );
    BCryptCloseAlgorithmProvider(handle, 0);
    if status < 0 {
        return None;
    }
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    Rule::new(&base.0, &format!("{EXACT}{hex}:{}", base.1))
}

pub(crate) unsafe fn matching(t: HWND, base: Rule, set: &BTreeSet<Rule>) -> Option<Rule> {
    if set.contains(&base) {
        return Some(base);
    }
    if !set
        .iter()
        .any(|r| r.0 == base.0 && parts(&r.1).is_some_and(|(_, c)| c == base.1))
    {
        return None;
    }
    title_key(t, &base).filter(|r| set.contains(r))
}

impl Rule {
    pub fn description(&self) -> String {
        match parts(&self.1) {
            Some((hash, cls)) => format!("{} · {cls} · 精确标题 #{}", self.0, &hash[..8]),
            None => format!("{} · {}", self.0, self.1),
        }
    }
    fn new(exe: &str, class: &str) -> Option<Self> {
        let exe = exe.to_lowercase();
        if !exe.ends_with(".exe")
            || exe.len() <= 4
            || exe.contains(['/', '\\', ':', '*', '?', '"', '<', '>', '|'])
            || class.contains(['/', '\\'])
            || class.trim().is_empty()
            || (class.starts_with(EXACT) && parts(class).is_none())
            || exe.chars().chain(class.chars()).any(char::is_control)
            || exe.encode_utf16().count() > 255
            || class.encode_utf16().count() > 255
        {
            return None;
        }
        Some(Self(exe, class.into()))
    }
}
pub(crate) fn parse(data: &str) -> Option<BTreeSet<Rule>> {
    let mut rules = BTreeSet::new();
    for line in data.lines() {
        let (exe, class) = line.split_once('\t')?;
        if !rules.insert(Rule::new(exe, class)?) || rules.len() > 32 {
            return None;
        }
    }
    for rule in &rules {
        if let Some((_, cls)) = parts(&rule.1) {
            if rules.contains(&Rule(rule.0.clone(), cls.into())) {
                return None;
            }
        }
    }
    Some(rules)
}
pub(crate) fn location() -> Option<PathBuf> {
    Some(PathBuf::from(std::env::var_os("LOCALAPPDATA")?).join("FlowDeck/pins.tsv"))
}
pub(crate) fn store(path: &Path, rules: &BTreeSet<Rule>) -> std::io::Result<()> {
    let parent = path.parent().unwrap();
    fs::create_dir_all(parent)?;
    let tmp = parent.join(format!("pins.{}.tmp", std::process::id()));
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&tmp)?;
    let result = (|| {
        for Rule(exe, class) in rules {
            writeln!(file, "{exe}\t{class}")?;
        }
        file.sync_all()?;
        drop(file);
        fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}
pub(crate) unsafe fn identify(t: HWND) -> Option<Rule> {
    if IsWindowVisible(t) == 0
        || GetAncestor(t, GA_ROOT) != t
        || t == GetShellWindow()
        || t == GetDesktopWindow()
    {
        return None;
    }
    let mut cls = [0; 256];
    let len = GetClassNameW(t, cls.as_mut_ptr(), 256) as usize;
    let name = String::from_utf16(&cls[..len]).ok()?;
    if name.starts_with(EXACT) {
        return None;
    }
    if matches!(
        name.as_str(),
        "Progman" | "WorkerW" | "Shell_TrayWnd" | "Shell_SecondaryTrayWnd" | "#32768"
    ) {
        return None;
    }
    let mut pid = 0;
    GetWindowThreadProcessId(t, &mut pid);
    if pid == 0 || pid == std::process::id() {
        return None;
    }
    let proc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
    if proc.is_null() {
        return None;
    }
    let mut path = vec![0u16; 32768];
    let mut count = path.len() as u32;
    let ok = QueryFullProcessImageNameW(proc, 0, path.as_mut_ptr(), &mut count);
    CloseHandle(proc);
    if ok == 0 {
        return None;
    }
    let path = String::from_utf16(&path[..count as usize]).ok()?;
    Rule::new(Path::new(&path).file_name()?.to_str()?, &name)
}
unsafe extern "system" fn gather(t: HWND, l: isize) -> i32 {
    if IsWindowVisible(t) != 0
        && GetWindowLongW(t, GWL_EXSTYLE) as u32 & (WS_EX_TOPMOST | WS_EX_TOOLWINDOW) == 0
    {
        (*(l as *mut Vec<HWND>)).push(t)
    }
    1
}
fn unique(rules: &BTreeSet<Rule>, candidates: &[(HWND, Rule)]) -> Vec<(HWND, Rule)> {
    rules
        .iter()
        .filter_map(|rule| {
            let mut found = candidates.iter().filter(|(_, r)| r == rule);
            let first = found.next()?;
            found.next().is_none().then(|| first.clone())
        })
        .collect()
}
pub(crate) unsafe fn prompt(h: HWND, msg: &str, confirm: bool) -> bool {
    let wide: Vec<_> = msg.encode_utf16().chain([0]).collect();
    MessageBoxW(
        h,
        wide.as_ptr(),
        windows_sys::w!("FlowDeck · 置顶规则"),
        if confirm {
            MB_YESNO | MB_DEFBUTTON2
        } else {
            MB_OK
        },
    ) == IDYES
}
pub unsafe fn run(h: HWND, save: bool, exact: bool) {
    let Some(path) = location() else { return };
    if save {
        let windows = STATE.with_borrow(|s| s.pins.clone());
        let mut rules = BTreeSet::new();
        for t in windows {
            if !GetPropW(t, actions::MARK).is_null()
                && GetWindowLongW(t, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST != 0
            {
                if let Some(rule) = identify(t) {
                    if exact {
                        let Some(key) = title_key(t, &rule) else {
                            prompt(h, "有窗口标题为空、过长或无法读取。原规则已保留。", false);
                            return;
                        };
                        rules.insert(key);
                    } else {
                        rules.insert(rule);
                    }
                }
            }
        }
        if rules.len() > 32 {
            prompt(h, "请先将置顶规则减至 32 条以内。", false);
            return;
        }
        let summary = if rules.is_empty() {
            "当前没有可记录的置顶窗口。清空已保存的规则？".into()
        } else if exact {
            format!("用当前 {} 条精确规则替换所有已保存规则？\n应用、窗口类型和完整标题都相同时才匹配。仅保存标题摘要，会随配置导出。标题变化后需重新记住。",rules.len())
        } else {
            format!(
                "用当前 {} 条规则替换已保存的规则？仅保存应用文件名及窗口类，不保存文档标题。",
                rules.len()
            )
        };
        if prompt(h, &summary, true) {
            if store(&path, &rules).is_err() {
                prompt(h, "保存失败，请检查配置目录。", false);
            } else if auto_pin::enabled() && !auto_pin::same_rules(&rules) {
                auto_pin::disable(h);
                prompt(h, "已更新置顶规则。请重新开启自动置顶以应用新规则。", false);
            }
        }
        return;
    }
    let Some(rules) = fs::read_to_string(&path)
        .ok()
        .and_then(|s| parse(&s))
        .filter(|v| !v.is_empty())
    else {
        prompt(h, "没有可用规则，请先置顶窗口并保存规则。", false);
        return;
    };
    let mut handles = Vec::<HWND>::new();
    EnumWindows(Some(gather), &mut handles as *mut _ as isize);
    let matches = handles
        .into_iter()
        .filter_map(|t| matching(t, identify(t)?, &rules).map(|r| (t, r)))
        .collect::<Vec<_>>();
    let list = unique(&rules, &matches);
    if list.is_empty() {
        prompt(
            h,
            "未找到唯一匹配的普通窗口。请先打开应用，或关闭同类多余窗口。",
            false,
        );
        return;
    }
    let apps = list
        .iter()
        .map(|(_, r)| r.description())
        .collect::<Vec<_>>()
        .join("、");
    if !prompt(
        h,
        &format!("置顶以下应用的匹配窗口？\n{apps}\n已置顶、未匹配或有多个候选的规则会跳过。"),
        true,
    ) {
        return;
    }
    let mut count = 0;
    let mut pins = STATE.with_borrow_mut(|s| std::mem::take(&mut s.pins));
    for (t, r) in list {
        if identify(t).and_then(|base| matching(t, base, &rules)) == Some(r)
            && GetWindowLongW(t, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST == 0
            && actions::pin(t, &mut pins)
        {
            count += 1;
        }
    }
    STATE.with_borrow_mut(|s| s.pins = pins);
    SetTimer(h, deskpin::TIMER, 250, None);
    deskpin::sync(h);
    prompt(
        h,
        &format!(
            "已置顶 {count} 个窗口，跳过 {} 条规则。",
            rules.len() - count
        ),
        false,
    );
}

#[test]
fn portable_rules() {
    let rows = "winword.EXE\tOpusApp\nnotepad.exe\tNote:Pad\n";
    let rules = parse(rows).unwrap();
    let w = Rule::new("WINWORD.EXE", "OpusApp").unwrap();
    let n = Rule::new("notepad.exe", "Note:Pad").unwrap();
    let matches = unique(
        &rules,
        &[
            (null_mut(), w.clone()),
            (null_mut(), w),
            (null_mut(), n.clone()),
        ],
    );
    assert_eq!(matches, vec![(null_mut(), n)]);
    assert!(parse("C:\\test.exe\tEditor").is_none());
    assert!(parse("a.exe\tclass\nA.exe\tclass").is_none());
    assert!(parse("a.exe\t@fd1:short:Class").is_none());
    let folder = std::env::temp_dir().join(format!("fd-rules-{}-{}", std::process::id(), unsafe {
        windows_sys::Win32::System::SystemInformation::GetTickCount64()
    }));
    fs::create_dir(&folder).unwrap();
    let path = folder.join("pins.tsv");
    store(&path, &rules).unwrap();
    assert_eq!(parse(&fs::read_to_string(&path).unwrap()), Some(rules));
    store(&path, &BTreeSet::new()).unwrap();
    assert!(fs::read(&path).unwrap().is_empty());
    fs::remove_file(path).unwrap();
    fs::remove_dir(folder).unwrap();
}
