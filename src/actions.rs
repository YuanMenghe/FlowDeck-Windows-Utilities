use super::*;

pub const FIXED: [&str; 12] = [
    "置顶窗口",
    "Everything",
    "思源笔记",
    "飞书消息切换",
    "虚拟副屏",
    "录音",
    "防休眠",
    "",
    "",
    "",
    "",
    "",
];
pub const LABELS: [[&str; 16]; 2] = [
    [
        "PDF 工具",
        "文档转换",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
    ],
    [
        "批量重命名",
        "显隐扩展名",
        "文件夹预览",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
    ],
];
pub fn first_page(class: &str) -> usize {
    usize::from(matches!(
        class,
        "CabinetWClass" | "ExploreWClass" | "Progman" | "WorkerW" | "#32770"
    ))
}
pub unsafe fn context(target: HWND) -> usize {
    let mut buf = [0u16; 128];
    let n = GetClassNameW(target, buf.as_mut_ptr(), 128);
    first_page(&String::from_utf16_lossy(&buf[..n as usize]))
}
#[test]
fn context_pages() {
    assert_eq!(search::item(0, 6), Some("防休眠"));
    assert_eq!(first_page("CabinetWClass"), 1);
    assert_eq!(first_page("WorkerW"), 1);
    assert_eq!(first_page("Chrome_WidgetWin_1"), 0);
    assert_eq!(first_page(""), 0);
    for i in 0..12 {
        assert_eq!(search::item(0, i), search::item(1, i));
    }
    assert_ne!(search::item(0, 12), search::item(1, 12));
    assert!(search::item(1, 27).is_none());
}

pub const MARK: *const u16 = windows_sys::w!("FlowDeck.Lab.Pinned");
#[test]
fn own_pins_only() {
    unsafe {
        let make = || {
            CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                windows_sys::w!("STATIC"),
                null(),
                WS_POPUP | WS_VISIBLE,
                -20000,
                -20000,
                200,
                120,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null()),
                null(),
            )
        };
        let a = make();
        let b = make();
        let mut pins = Vec::new();
        assert!(pin(a, &mut pins) && pin(b, &mut pins));
        assert_eq!(pins.len(), 2);
        assert!(pin(a, &mut pins));
        assert_eq!(pins, vec![b]);
        assert_ne!(GetWindowLongW(b, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
        restore(&pins);
        assert_eq!(GetWindowLongW(b, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
        SetWindowPos(
            a,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        );
        assert!(!pin(a, &mut pins));
        assert_ne!(GetWindowLongW(a, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
        DestroyWindow(a);
        DestroyWindow(b);
    }
}
#[test]
fn unique_titles() {
    let mut names = std::collections::HashSet::new();
    for &n in FIXED
        .iter()
        .chain(LABELS.iter().flatten())
        .filter(|s| !s.is_empty())
    {
        assert!(names.insert(n), "{n}");
    }
}
pub unsafe fn pin(target: HWND, pins: &mut Vec<HWND>) -> bool {
    pins.retain(|&h| !GetPropW(h, MARK).is_null());
    if target.is_null()
        || target == GetShellWindow()
        || target == GetDesktopWindow()
        || IsWindowVisible(target) == 0
    {
        return false;
    }
    let remove = GetWindowLongW(target, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST != 0;
    if remove && (!pins.contains(&target) || GetPropW(target, MARK).is_null()) {
        return false;
    }
    // Allow one badge refresh for a cross-process topmost style to settle.
    if !remove && SetPropW(target, MARK, 2usize as _) == 0 {
        return false;
    }
    if SetWindowPos(
        target,
        if remove { HWND_NOTOPMOST } else { HWND_TOPMOST },
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    ) == 0
    {
        if !remove {
            RemovePropW(target, MARK);
        }
        return false;
    }
    pins.retain(|&h| h != target);
    if remove {
        auto_pin::exempt(target);
        RemovePropW(target, MARK);
    } else {
        pins.push(target);
    }
    true
}
pub unsafe fn restore(pins: &[HWND]) {
    for &h in pins {
        if !RemovePropW(h, MARK).is_null() {
            SetWindowPos(
                h,
                HWND_NOTOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }
}
pub unsafe fn ctrl_key(target: HWND, key: u8, ready: impl FnOnce() -> bool) -> bool {
    let mut input: [INPUT; 4] = zeroed();
    for (i, k) in [VK_CONTROL, key as u16, key as u16, VK_CONTROL]
        .into_iter()
        .enumerate()
    {
        input[i].r#type = INPUT_KEYBOARD;
        input[i].Anonymous.ki.wVk = k;
        if i >= 2 {
            input[i].Anonymous.ki.dwFlags = KEYEVENTF_KEYUP;
        }
    }
    if [VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN]
        .iter()
        .any(|&k| GetAsyncKeyState(k as i32) < 0)
    {
        return false;
    }
    ready()
        && GetForegroundWindow() == target
        && SendInput(4, input.as_ptr(), size_of::<INPUT>() as i32) == 4
}
#[test]
fn shortcut_targets() {
    let dir = std::env::temp_dir().join(format!("FlowDeck 路径 {}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let file = dir.join("文档 1.txt");
    std::fs::write(&file, "data").unwrap();
    for target in [
        dir.to_str().unwrap(),
        file.to_str().unwrap(),
        "https://example.org/page?q=1&b=2",
    ] {
        std::fs::write(dir.join("test"), target).unwrap();
        assert_eq!(local_target(&dir, "test").as_deref(), Some(target));
    }
    for target in [
        "https://user:pwd@example.org",
        "file:///c:/",
        "cmd.exe",
        "javascript:foo",
        "https://evil\\x",
        "https://x\n",
    ] {
        assert!(!valid_target(target));
    }
    std::fs::remove_file(file).unwrap();
    std::fs::remove_file(dir.join("test")).unwrap();
    std::fs::remove_dir(dir).unwrap();
}
fn valid_target(s: &str) -> bool {
    if s.len() > 4096 || s.chars().any(|c| c.is_control() || c == '"') {
        return false;
    }
    if let Some(url) = s.strip_prefix("https://") {
        let host = url.split(['/', '?', '#']).next().unwrap_or_default();
        return !host.is_empty()
            && host
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b".-:".contains(&b))
            && !url.contains('\\')
            && !url.chars().any(char::is_whitespace);
    }
    let b = s.as_bytes();
    b.len() >= 3
        && b[0].is_ascii_alphabetic()
        && &b[1..3] == b":\\"
        && !s[2..].contains(':')
        && std::path::Path::new(s).exists()
}
fn local_target(dir: &std::path::Path, id: &str) -> Option<String> {
    let mut data = String::new();
    use std::io::Read;
    std::fs::File::open(dir.join(id))
        .ok()?
        .take(4097)
        .read_to_string(&mut data)
        .ok()?;
    valid_target(&data).then_some(data)
}
pub unsafe fn run(label: &str, target: HWND, pins: &mut Vec<HWND>) -> bool {
    if let Some(id) = crate::layout::link(label) {
        let Some(path) = std::env::var_os("LOCALAPPDATA").and_then(|root| {
            local_target(
                &std::path::PathBuf::from(root).join("FlowDeck/shortcuts"),
                &id,
            )
        }) else {
            return false;
        };
        let wide: Vec<u16> = path.encode_utf16().chain([0]).collect();
        return ShellExecuteW(null_mut(), null(), wide.as_ptr(), null(), null(), SW_SHOW) as usize
            > 32;
    }
    if label == "置顶窗口" {
        return pin(target, pins);
    }
    let key = match label {
        "剪切" => b'X',
        "复制" => b'C',
        "粘贴" => b'V',
        "全选" => b'A',
        "撤销" => b'Z',
        "重做" => b'Y',
        "查找" => b'F',
        "替换" => b'H',
        "新建" => b'N',
        "打开" => b'O',
        "保存" => b'S',
        "打印" => b'P',
        _ => 0,
    };
    if key != 0 {
        if target.is_null() || IsWindow(target) == 0 {
            return false;
        }
        SetForegroundWindow(target);
        return ctrl_key(target, key, || true);
    }
    let mut buf = [0u16; 512];
    let n =
        windows_sys::Win32::System::SystemInformation::GetSystemDirectoryW(buf.as_mut_ptr(), 512)
            as usize;
    if n == 0 || n >= 512 {
        return false;
    }
    let mut path = String::from_utf16_lossy(&buf[..n]);
    match label {
        "个性化" => path = "ms-settings:personalization".into(),
        "通知设置" => path = "ms-settings:notifications".into(),
        "时间日期" => path = "ms-settings:dateandtime".into(),
        "系统信息" => path = "ms-settings:about".into(),
        "设置" => path = "ms-settings:".into(),
        "显示设置" => path = "ms-settings:display".into(),
        "声音设置" => path = "ms-settings:sound".into(),
        "蓝牙设备" => path = "ms-settings:bluetooth".into(),
        "网络状态" => path = "ms-settings:network-status".into(),
        "存储空间" => path = "ms-settings:storagesense".into(),
        "已装应用" => path = "ms-settings:appsfeatures".into(),
        "默认应用" => path = "ms-settings:defaultapps".into(),
        "启动应用" => path = "ms-settings:startupapps".into(),
        "鼠标设置" => path = "ms-settings:mousetouchpad".into(),
        "打印机" => path = "ms-settings:printers".into(),
        "资源管理器" => {
            path.truncate(path.rfind('\\').unwrap_or(0));
            path.push_str("\\explorer.exe")
        }
        _ => path.push_str(match label {
            "记事本" => "\\notepad.exe",
            "计算器" => "\\calc.exe",
            "画图" => "\\mspaint.exe",
            "任务管理器" => "\\taskmgr.exe",
            "控制面板" => "\\control.exe",
            "字符映射" => "\\charmap.exe",
            "放大镜" => "\\magnify.exe",
            "屏幕键盘" => "\\osk.exe",
            _ => return false,
        }),
    }
    let wide: Vec<u16> = path.encode_utf16().chain([0]).collect();
    ShellExecuteW(null_mut(), null(), wide.as_ptr(), null(), null(), SW_SHOW) as usize > 32
}
