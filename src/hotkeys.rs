//! Global shortcuts owned by the tray window. Recording has its own window.
use super::*;

#[cfg(test)]
#[path = "hotkeys_integration.rs"]
mod integration;

const CTRL_ALT: u32 = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT;
type Chord = (u32, u32);
type Config = [(Chord, bool); 7];
const MODS: [u32; 5] = [
    MOD_NOREPEAT,
    CTRL_ALT,
    MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT,
    MOD_ALT | MOD_SHIFT | MOD_NOREPEAT,
    CTRL_ALT | MOD_SHIFT,
];
const MOD_NAMES: [&str; 5] = [
    "",
    "Ctrl+Alt+",
    "Ctrl+Shift+",
    "Alt+Shift+",
    "Ctrl+Alt+Shift+",
];
fn defaults() -> Config {
    KEYS.map(|(_, m, k, _)| ((m, k), true))
}
fn valid((m, k): Chord) -> bool {
    MODS.contains(&m)
        && ((112..=122).contains(&k) || (m != MOD_NOREPEAT && (matches!(k,32|48..=57|65..=90))))
}
fn label((m, k): Chord) -> String {
    let prefix = MOD_NAMES[MODS.iter().position(|&v| v == m).unwrap()];
    let key = match k {
        32 => language::text("空格", "Space").into(),
        112..=122 => format!("F{}", k - 111),
        _ => char::from_u32(k).unwrap().to_string(),
    };
    format!("{prefix}{key}")
}
fn title(i: usize) -> String {
    let name = language::text(
        KEYS[i].3,
        [
            "Actions",
            "Always on top",
            "Backup screenshot",
            "Screenshot",
            "Save to SiYuan",
            "Share from SiYuan",
            "Clean and paste",
        ][i],
    );
    format!("{name}    {}", label(CONFIG.get()[i].0))
}
fn path() -> Option<std::path::PathBuf> {
    let dir = std::path::PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
    dir.is_absolute().then(|| dir.join("FlowDeck/hotkeys.tsv"))
}
fn parse(s: &str) -> Option<Config> {
    let mut config = defaults();
    let legacy = s.lines().count() == KEYS.len() - 1;
    let mut lines = s.lines();
    for (i, slot) in config.iter_mut().enumerate() {
        if legacy && i == KEYS.len() - 1 {
            break;
        }
        let mut fields = lines.next()?.split('\t');
        if fields.next()?.parse::<usize>().ok()? != KEYS[i].0 {
            return None;
        }
        let chord = (fields.next()?.parse().ok()?, fields.next()?.parse().ok()?);
        let on = match fields.next()? {
            "1" => true,
            "0" => false,
            _ => return None,
        };
        if fields.next().is_some() || !valid(chord) {
            return None;
        }
        *slot = (chord, on);
    }
    let last = KEYS.len() - 1;
    if legacy && config[..last].contains(&config[last]) {
        config[last].1 = false;
    }
    if lines.next().is_some()
        || config
            .iter()
            .enumerate()
            .any(|(i, x)| x.1 && config[..i].contains(x))
    {
        return None;
    }
    Some(config)
}
fn read(p: &std::path::Path) -> Option<Config> {
    use std::io::Read;
    match std::fs::File::open(p) {
        Ok(file) => {
            let mut s = String::new();
            file.take(1025).read_to_string(&mut s).ok()?;
            if s.len() > 1024 {
                return None;
            }
            parse(&s)
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(defaults()),
        _ => None,
    }
}
fn save(p: &std::path::Path, old: Config, new: Config) -> std::io::Result<()> {
    use std::{
        fs,
        io::{Error, Write},
    };
    if read(p) != Some(old) {
        return Err(Error::other("changed"));
    }
    fs::create_dir_all(p.parent().unwrap())?;
    let tmp = p.with_extension(format!("{}.tmp", std::process::id()));
    let mut file = fs::File::create_new(&tmp)?;
    let result = (|| {
        for (i, ((m, k), on)) in new.into_iter().enumerate() {
            writeln!(file, "{}\t{m}\t{k}\t{}", KEYS[i].0, u8::from(on))?;
        }
        file.sync_all()?;
        drop(file);
        if read(&tmp) != Some(new) || read(p) != Some(old) {
            return Err(Error::other("changed"));
        }
        fs::rename(&tmp, p)
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}
const KEYS: [(usize, u32, u32, &str); 7] = [
    (1, CTRL_ALT, VK_SPACE as u32, "动作盘"),
    (2, CTRL_ALT, b'T' as u32, "窗口置顶"),
    (4, CTRL_ALT, b'S' as u32, "截图备用键"),
    (6, MOD_NOREPEAT, VK_F1 as u32, "截图主键"),
    (7, CTRL_ALT, b'N' as u32, "思源收藏"),
    (8, CTRL_ALT, b'H' as u32, "思源分享"),
    (9, CTRL_ALT | MOD_SHIFT, b'V' as u32, "清理格式后粘贴"),
];

#[derive(Clone, Copy, PartialEq)]
enum Status {
    Pending,
    On,
    Off,
}
thread_local! {
    static CONFIG:Cell<Config>=Cell::new(defaults());
    static IDS:Cell<[usize; 7]>=Cell::new(KEYS.map(|k|k.0));
    static STATE_KEYS:Cell<[Status; 7]>=const{Cell::new([Status::Pending; 7])};
}
pub fn dispatch(raw: usize) -> usize {
    IDS.get()
        .iter()
        .position(|&id| id == raw)
        .map_or(0, |i| KEYS[i].0)
}
fn restore() -> bool {
    if let Some(cfg) = path().and_then(|p| read(&p)) {
        CONFIG.set(cfg);
        STATE_KEYS.set(cfg.map(|(_, on)| if on { Status::Pending } else { Status::Off }));
        true
    } else {
        false
    }
}
pub unsafe fn start(h: HWND) {
    if !restore() {
        MessageBoxW(
            h,
            language::wide!(
                "快捷键配置无法读取。暂用默认键，原文件未覆盖。",
                "Cannot read shortcuts. Using defaults without changing the original file."
            ),
            windows_sys::w!("FlowDeck"),
            MB_ICONWARNING,
        );
    }
    if !history::rich_editor::installed() {
        let mut states = STATE_KEYS.get();
        states[6] = Status::Off;
        STATE_KEYS.set(states);
    }
    retry(h, false);
}

pub(super) const PRIMARY_RETRY: usize = 0xf106;

fn pending_capture() -> bool {
    STATE_KEYS.get()[2..=3].contains(&Status::Pending)
}

unsafe fn schedule_capture(h: HWND) -> bool {
    if h.is_null() {
        return false;
    }
    if pending_capture() {
        SetTimer(h, PRIMARY_RETRY, 5000, None) != 0
    } else {
        KillTimer(h, PRIMARY_RETRY);
        false
    }
}

pub(super) unsafe fn recover_primary(h: HWND) {
    // A queued WM_TIMER can outlive release() or a settings change.
    if KillTimer(h, PRIMARY_RETRY) == 0 || !pending_capture() {
        return;
    }
    let mut states = STATE_KEYS.get();
    let had_primary = active(6);
    let had_backup = active(4);
    for action in [6, 4] {
        register(&mut states, Some(action), |id, m, k| {
            RegisterHotKey(h, id as i32, m, k) != 0
        });
    }
    STATE_KEYS.set(states);
    schedule_capture(h);
    if !had_primary && active(6) {
        resident::paste_notice(h, &restored_message());
    } else if !active(6) && !had_backup && active(4) {
        let text = language::text("截图备用键已恢复", "Backup screenshot shortcut restored");
        resident::paste_notice(h, &format!("{text} {}", label(CONFIG.get()[2].0)));
    }
}

fn restored_message() -> String {
    format!(
        "{} {}",
        language::text("截图主键已恢复", "Screenshot shortcut restored"),
        label(CONFIG.get()[3].0)
    )
}
pub unsafe fn append(menu: HMENU, flags: u32, item: usize, text: &str, index: usize) {
    let name = if STATE_KEYS.get()[index] == Status::On {
        format!("{text}\t{}", label(CONFIG.get()[index].0))
    } else {
        text.to_owned()
    };
    let wide: Vec<_> = name.encode_utf16().chain([0]).collect();
    AppendMenuW(menu, flags, item, wide.as_ptr());
}

pub fn active(id: usize) -> bool {
    let states = STATE_KEYS.get();
    KEYS.iter()
        .enumerate()
        .any(|(i, k)| k.0 == id && states[i] == Status::On)
}

fn screenshot_label() -> String {
    let cfg = CONFIG.get();
    let key = label(cfg[3].0);
    match STATE_KEYS.get()[3] {
        Status::On => format!(
            "{}\t{key}",
            language::text("截图主快捷键", "Screenshot shortcut")
        ),
        Status::Off => format!(
            "{} {key}",
            language::text("启用截图主键", "Enable screenshot shortcut")
        ),
        Status::Pending => {
            let mut line = format!(
                "{} {key}",
                language::text("重试截图主键", "Retry screenshot shortcut")
            );
            if active(4) {
                line.push_str(&format!(
                    "    {} {}",
                    language::text("备用", "Backup"),
                    label(cfg[2].0)
                ));
            }
            line
        }
    }
}

pub unsafe fn append_screenshot(menu: HMENU) {
    let flags = if active(6) { MF_CHECKED } else { MF_UNCHECKED };
    let wide: Vec<_> = screenshot_label().encode_utf16().chain([0]).collect();
    AppendMenuW(menu, flags, 5, wide.as_ptr());
}

// An enabled key may still be unavailable. Retrying must never persist "off".
unsafe fn retry_primary(h: HWND) -> String {
    let mut states = STATE_KEYS.get();
    register(&mut states, Some(6), |id, m, k| {
        RegisterHotKey(h, id as i32, m, k) != 0
    });
    STATE_KEYS.set(states);
    let key = label(CONFIG.get()[3].0);
    schedule_capture(h);
    if active(6) {
        return restored_message();
    }
    if active(4) {
        let alt = label(CONFIG.get()[2].0);
        if language::english() {
            format!("{key} is unavailable. Use {alt} for screenshots.")
        } else {
            format!("{key} 仍不可用，可按 {alt} 截图。")
        }
    } else if language::english() {
        format!("{key} is unavailable. Use Shortcuts → Take screenshot now.")
    } else {
        format!("{key} 仍不可用，可在快捷键状态中选择「立即截图」。")
    }
}

fn register(
    states: &mut [Status; 7],
    only: Option<usize>,
    mut bind: impl FnMut(usize, u32, u32) -> bool,
) {
    for (i, state) in states.iter_mut().enumerate() {
        let (mods, key) = CONFIG.get()[i].0;
        if *state == Status::Pending
            && only.is_none_or(|n| n == KEYS[i].0)
            && bind(IDS.get()[i], mods, key)
        {
            *state = Status::On;
        }
    }
}

unsafe fn report(h: HWND, manual: bool) {
    let scheduled = schedule_capture(h);
    let failures: Vec<_> = STATE_KEYS
        .get()
        .into_iter()
        .enumerate()
        .filter_map(|(i, status)| (status == Status::Pending).then(|| title(i)))
        .collect();
    if !manual {
        if !failures.is_empty() {
            let mut msg = if language::english() {
                format!("Unavailable shortcuts: {}. ", failures.join(", "))
            } else {
                format!("未能注册 {}。", failures.join("、"))
            };
            if !active(6) && active(4) {
                let alt = label(CONFIG.get()[2].0);
                msg.push_str(&if language::english() {
                    format!("Use {alt} for screenshots. ")
                } else {
                    format!("可用 {alt} 截图。")
                });
            }
            if !active(6) && !active(4) && pending_capture() {
                msg.push_str(language::text(
                    "可从快捷键状态选择「立即截图」。",
                    "Use Shortcuts → Take screenshot now. ",
                ));
            }
            if scheduled {
                msg.push_str(language::text(
                    "未注册的截图快捷键会自动重试。",
                    "Unavailable screenshot shortcuts will retry automatically. ",
                ));
            }
            msg.push_str(language::text(
                "右键托盘 → 快捷键状态，可修改或重试。",
                "Right-click the tray icon and open Shortcuts to change or retry.",
            ));
            resident::paste_notice(h, &msg);
        }
        return;
    }
    let msg = if failures.is_empty() {
        language::text(
            "所有已启用的快捷键均已注册。",
            "All enabled shortcuts are registered.",
        )
        .to_owned()
    } else if language::english() {
        format!("These shortcuts may be in use:\n\n{}\n\nFree them, then choose Shortcuts → Retry unavailable shortcuts.",failures.join("\n"))
    } else {
        format!("以下快捷键未能注册，可能正被占用。\n\n{}\n\n释放后右键托盘 → 快捷键状态 → 重试未注册项。",failures.join("\n"))
    };
    let wide: Vec<_> = msg.encode_utf16().chain([0]).collect();
    MessageBoxW(
        h,
        wide.as_ptr(),
        language::wide!("FlowDeck · 快捷键", "FlowDeck · Shortcuts"),
        MB_ICONINFORMATION,
    );
}

pub unsafe fn retry(h: HWND, manual: bool) {
    let mut states = STATE_KEYS.get();
    register(&mut states, None, |id, m, k| {
        RegisterHotKey(h, id as i32, m, k) != 0
    });
    STATE_KEYS.set(states);
    report(h, manual);
}

// Reserve a second id first, so a conflict never releases the working chord.
unsafe fn change(
    h: HWND,
    p: &std::path::Path,
    i: usize,
    chord: Chord,
    on: bool,
) -> Result<(), &'static str> {
    let old = CONFIG.get();
    let mut states = STATE_KEYS.get();
    let mut ids = IDS.get();
    if !valid(chord) {
        return Err(language::text(
            "不支持这个组合键。",
            "Unsupported shortcut.",
        ));
    }
    if on
        && old
            .iter()
            .enumerate()
            .any(|(j, x)| j != i && *x == (chord, true))
    {
        return Err(language::text(
            "该组合键已分配给其他入口，原设置保留。",
            "Already assigned to another action. Previous shortcut kept.",
        ));
    }
    if old[i] == (chord, on) && states[i] != Status::Pending {
        return Ok(());
    }
    let next = ids[i] ^ 0x100;
    if on && RegisterHotKey(h, next as i32, chord.0, chord.1) == 0 {
        return Err(language::text(
            "组合键被占用或系统不支持，原设置保留。",
            "Shortcut in use or unsupported. Previous shortcut kept.",
        ));
    }
    let mut new = old;
    new[i] = (chord, on);
    if save(p, old, new).is_err() {
        if on {
            UnregisterHotKey(h, next as i32);
        }
        return Err(language::text("配置已变化或无法写入，原快捷键保持不变。请检查文件后重启。", "Settings changed or could not be saved. Previous shortcut kept. Check the file and restart."));
    }
    if states[i] == Status::On && UnregisterHotKey(h, ids[i] as i32) == 0 {
        if on {
            UnregisterHotKey(h, next as i32);
        }
        if save(p, new, old).is_err() {
            return Err(language::text("原键释放失败，配置未能还原，请重启并检查快捷键状态。", "Could not release the old shortcut or restore settings. Restart and check Shortcuts."));
        }
        return Err(language::text(
            "原键未能释放，已撤回变更。",
            "Could not release the old shortcut. Change reverted.",
        ));
    }
    ids[i] = next;
    states[i] = if on { Status::On } else { Status::Off };
    IDS.set(ids);
    CONFIG.set(new);
    STATE_KEYS.set(states);
    if i == 2 || i == 3 {
        schedule_capture(h);
    }
    Ok(())
}

// The isolated history benchmark never registers the user's global shortcuts.
// Exercise the real window registration and dispatch with a temporary chord.
pub unsafe fn benchmark_capture(h: HWND) {
    let mut states = STATE_KEYS.get();
    assert!(states.iter().all(|s| *s == Status::Pending));
    register(&mut states, Some(6), |id, _, _| {
        RegisterHotKey(h, id as i32, CTRL_ALT | MOD_SHIFT, VK_F24 as u32) != 0
    });
    STATE_KEYS.set(states);
    assert!(active(6));
}

#[cfg(test)]
pub(super) unsafe fn review_backup(h: HWND) -> isize {
    assert_eq!(std::env::var("FD_PRIVATE_REVIEW").as_deref(), Ok("1"));
    if !active(4) {
        let mut cfg = CONFIG.get();
        cfg[2].0 = (CTRL_ALT | MOD_SHIFT, VK_F10 as u32);
        CONFIG.set(cfg);
        retry(h, false);
        assert!(active(4));
        std::fs::write("backup.conflict", label(cfg[2].0)).unwrap();
    }
    let (mods, vk) = CONFIG.get()[2].0;
    ((vk as isize) << 16) | mods as isize
}

#[cfg(test)]
pub(super) unsafe fn exercise_screenshot_retry(h: HWND) -> isize {
    assert_eq!(std::env::var("FD_PRIVATE_REVIEW").as_deref(), Ok("1"));
    let file = path().unwrap();
    assert_eq!(
        file,
        std::env::current_dir()
            .unwrap()
            .join("profile/FlowDeck/hotkeys.tsv")
    );
    assert!(!file.exists());
    let backup = CONFIG.get()[2];
    release(h);
    let mut config = defaults();
    config[2] = backup;
    let mods = CTRL_ALT | MOD_SHIFT;
    let vk = VK_F11 as u32;
    config[3].0 = (mods, vk);
    save(&file, defaults(), config).unwrap();
    let original = std::fs::read(&file).unwrap();
    assert_ne!(RegisterHotKey(h, 902, mods, vk), 0);
    start(h);
    let menu_text = || {
        let menu = CreatePopupMenu();
        append_screenshot(menu);
        let mut buf = [0u16; 160];
        let n = GetMenuStringW(menu, 5, buf.as_mut_ptr(), buf.len() as i32, MF_BYCOMMAND);
        DestroyMenu(menu);
        assert!(n > 0);
        String::from_utf16(&buf[..n as usize]).unwrap()
    };
    assert!(!active(6) && active(4));
    assert!(menu_text().contains(&label(config[2].0)));
    edit(h, 3, true);
    assert!(!active(6) && active(4));
    SendMessageW(h, WM_TIMER, PRIMARY_RETRY, 0);
    assert!(!active(6) && active(4));
    assert_eq!(std::fs::read(&file).unwrap(), original);
    assert_ne!(UnregisterHotKey(h, 902), 0);
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(12);
    while !active(6) {
        assert!(
            std::time::Instant::now() < deadline,
            "automatic recovery timed out"
        );
        let mut msg: MSG = zeroed();
        while PeekMessageW(&mut msg, h, WM_TIMER, WM_TIMER, PM_REMOVE) != 0 {
            DispatchMessageW(&msg);
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    assert_eq!(KillTimer(h, PRIMARY_RETRY), 0);
    assert!(active(6) && active(4));
    assert!(menu_text().ends_with("\tCtrl+Alt+Shift+F11"));
    assert_eq!(std::fs::read(&file).unwrap(), original);
    release(h);
    SendMessageW(h, WM_TIMER, PRIMARY_RETRY, 0);
    assert!(!active(6));
    CONFIG.set(defaults());
    start(h);
    assert!(active(6) && active(4));
    assert_eq!(CONFIG.get(), config);
    ((vk as isize) << 16) | 7
}

pub unsafe fn release(h: HWND) {
    KillTimer(h, PRIMARY_RETRY);
    for (state, id) in STATE_KEYS
        .replace([Status::Pending; 7])
        .into_iter()
        .zip(IDS.get())
    {
        if state == Status::On {
            UnregisterHotKey(h, id as i32);
        }
    }
}

pub unsafe fn edit(h: HWND, i: usize, quick: bool) {
    if KEYS[i].0 == 9 && !history::rich_editor::installed() {
        resident::paste_notice(
            h,
            language::text(
                "请先安装富文本编辑组件并重启",
                "Install the rich editor and restart first",
            ),
        );
        return;
    }
    if quick && i == 3 && STATE_KEYS.get()[i] == Status::Pending {
        resident::paste_notice(h, &retry_primary(h));
        return;
    }
    let (chord, on) = CONFIG.get()[i];
    let request = if quick {
        (chord, !on)
    } else {
        let menu = CreatePopupMenu();
        if menu.is_null() {
            return;
        }
        let add = |m: HMENU, flag: u32, id: usize, text: &str| {
            let w: Vec<_> = text.encode_utf16().chain([0]).collect();
            AppendMenuW(m, flag, id, w.as_ptr());
        };
        add(menu, MF_DISABLED, 0, &title(i));
        add(
            menu,
            MF_STRING,
            1,
            if on {
                language::text("关闭此快捷键", "Disable this shortcut")
            } else {
                language::text("启用此快捷键", "Enable this shortcut")
            },
        );
        add(
            menu,
            MF_STRING,
            2,
            &format!(
                "{} · {}",
                language::text("恢复默认", "Reset"),
                label(defaults()[i].0)
            ),
        );
        AppendMenuW(menu, MF_SEPARATOR, 0, null());
        for (j, m) in MODS.into_iter().enumerate() {
            let sub = CreatePopupMenu();
            if sub.is_null() {
                continue;
            }
            for k in (112..=122).chain([32]).chain(48..=57).chain(65..=90) {
                if !valid((m, k)) {
                    continue;
                }
                let mut flags = if chord == (m, k) {
                    MF_CHECKED
                } else {
                    MF_STRING
                };
                if k == 32 || k == 65 || k == 78 {
                    flags |= MF_MENUBARBREAK
                }
                add(
                    sub,
                    flags,
                    1000 + j * 256 + k as usize,
                    &label((MOD_NOREPEAT, k)),
                );
            }
            add(
                menu,
                MF_POPUP,
                sub as usize,
                if j == 0 {
                    language::text("单独功能键", "Function key only")
                } else {
                    MOD_NAMES[j].trim_end_matches('+')
                },
            );
        }
        let mut p = zeroed();
        GetCursorPos(&mut p);
        SetForegroundWindow(h);
        let id = TrackPopupMenu(
            menu,
            TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
            p.x,
            p.y,
            0,
            h,
            null(),
        ) as usize;
        DestroyMenu(menu);
        match id {
            1 => (chord, !on),
            2 => defaults()[i],
            1000..=2279 => ((MODS[(id - 1000) / 256], ((id - 1000) % 256) as u32), true),
            _ => return,
        }
    };
    if let Err(msg) = path()
        .ok_or(language::text(
            "无法定位本机配置目录。",
            "Cannot locate the settings folder.",
        ))
        .and_then(|p| change(h, &p, i, request.0, request.1))
    {
        let text: Vec<_> = msg.encode_utf16().chain([0]).collect();
        MessageBoxW(
            h,
            text.as_ptr(),
            language::wide!("FlowDeck · 快捷键", "FlowDeck · Shortcuts"),
            MB_ICONWARNING,
        );
    }
}

pub unsafe fn submenu(menu: HMENU) {
    let sub = CreatePopupMenu();
    if sub.is_null() {
        return;
    }
    let mut pending = false;
    AppendMenuW(
        sub,
        MF_DISABLED,
        0,
        language::wide!(
            "点击下方快捷键可更改或关闭",
            "Select a shortcut to edit or disable it"
        ),
    );
    for (i, state) in STATE_KEYS.get().into_iter().enumerate() {
        let name = title(i);
        pending |= state == Status::Pending;
        let label = match state {
            Status::On => language::text("已注册", "Active"),
            Status::Off => language::text("已关闭", "Off"),
            Status::Pending => language::text("未注册", "Unavailable"),
        };
        let line: Vec<_> = format!("{name}\t{label}")
            .encode_utf16()
            .chain([0])
            .collect();
        AppendMenuW(sub, MF_STRING, 100 + i, line.as_ptr());
    }
    AppendMenuW(sub, MF_SEPARATOR, 0, null());
    AppendMenuW(
        sub,
        if pending { MF_STRING } else { MF_GRAYED },
        18,
        language::wide!("重试未注册项", "Retry unavailable shortcuts"),
    );
    AppendMenuW(
        sub,
        MF_STRING,
        19,
        language::wide!("立即截图", "Take screenshot now"),
    );
    AppendMenuW(
        sub,
        MF_STRING,
        20,
        language::wide!("打开动作盘", "Open actions"),
    );
    if AppendMenuW(
        menu,
        MF_POPUP,
        sub as usize,
        language::wide!("快捷键状态", "Shortcuts"),
    ) == 0
    {
        DestroyMenu(sub);
    }
}

#[test]
fn restart_with_custom_keys() {
    const VAR: &str = "FLOWDECK_TEST_RESTORE_KEYS";
    if std::env::var_os(VAR).is_some() {
        assert!(path().unwrap().starts_with(std::env::temp_dir()));
        assert!(restore());
        let mut attempts = vec![];
        let mut states = STATE_KEYS.get();
        register(&mut states, None, |id, m, k| {
            attempts.push((id, m, k));
            true
        });
        assert_eq!(attempts, [(7, CTRL_ALT | MOD_SHIFT, VK_F8 as u32)]);
        assert!(states[3] == Status::Off);
        assert!(title(4).contains("Ctrl+Alt+Shift+F8"));
        return;
    }
    let root = std::env::temp_dir().join(format!("flowdeck-restart-{}", std::process::id()));
    std::fs::create_dir(&root).unwrap();
    let p = root.join("FlowDeck/hotkeys.tsv");
    let mut cfg = defaults().map(|(k, _)| (k, false));
    cfg[4] = ((CTRL_ALT | MOD_SHIFT, VK_F8 as u32), true);
    save(&p, defaults(), cfg).unwrap();
    let result = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "hotkeys::restart_with_custom_keys"])
        .env(VAR, "1")
        .env("LOCALAPPDATA", &root)
        .output()
        .unwrap();
    std::fs::remove_file(p).unwrap();
    std::fs::remove_dir(root.join("FlowDeck")).unwrap();
    std::fs::remove_dir(root).unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stdout)
    );
}
// These two Windows tests contend for the same global F9/F10 chords.
#[cfg(test)]
static SCREENSHOT_TEST_KEYS: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[test]
fn switch_conflict_persist_and_disable() {
    let _keys = SCREENSHOT_TEST_KEYS.lock().unwrap();
    let dir = std::env::temp_dir().join(format!("FlowDeck-key-test-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let p = dir.join("keys.tsv");
    let first = (CTRL_ALT | MOD_SHIFT, VK_F9 as u32);
    let second = (CTRL_ALT | MOD_SHIFT, VK_F10 as u32);
    let h = null_mut();
    unsafe {
        change(h, &p, 3, first, true).unwrap();
        let id = IDS.get()[3];
        assert_eq!(dispatch(id), 6);
        assert_eq!(dispatch(6), 0);
        assert!(change(h, &p, 4, first, true).is_err());
        assert_ne!(RegisterHotKey(h, 805, second.0, second.1), 0);
        assert!(change(h, &p, 3, second, true).is_err());
        assert_eq!(RegisterHotKey(h, 806, first.0, first.1), 0);
        assert_eq!(read(&p).unwrap()[3], (first, true));
        assert_ne!(UnregisterHotKey(h, 805), 0);
        std::fs::write(&p, "broken").unwrap();
        assert!(change(h, &p, 3, second, true).is_err());
        assert_eq!(std::fs::read_to_string(&p).unwrap(), "broken");
        assert_ne!(RegisterHotKey(h, 806, second.0, second.1), 0);
        assert_ne!(UnregisterHotKey(h, 806), 0);
        std::fs::remove_file(&p).unwrap();
        save(&p, defaults(), CONFIG.get()).unwrap();
        change(h, &p, 3, second, true).unwrap();
        assert_ne!(RegisterHotKey(h, 806, first.0, first.1), 0);
        assert_ne!(UnregisterHotKey(h, 806), 0);
        assert_eq!(dispatch(id), 0);
        assert!(active(6));
        change(h, &p, 3, second, false).unwrap();
        assert!(!active(6));
        assert_eq!(read(&p).unwrap()[3], (second, false));
        release(h);
        CONFIG.set(defaults());
        IDS.set(KEYS.map(|k| k.0));
    }
    std::fs::remove_file(p).unwrap();
    std::fs::remove_dir(dir).unwrap();
}
#[test]
fn legacy_config_keeps_existing_assignment_when_adding_clean_paste() {
    let mut legacy = String::new();
    for &(id, m, k, _) in &KEYS[..6] {
        legacy.push_str(&format!("{id}\t{m}\t{k}\t1\n"));
    }
    assert_eq!(parse(&legacy), Some(defaults()));
    let (_, m, k, _) = KEYS[6];
    let changed = legacy.replacen("1\t16387\t32", &format!("1\t{m}\t{k}"), 1);
    let config = parse(&changed).unwrap();
    assert_eq!(config[0], ((m, k), true));
    assert_eq!(config[6], ((m, k), false));
}

#[test]
fn retry_skips_disabled_and_registered_keys() {
    let mut states = [Status::Pending; 7];
    register(&mut states, None, |id, _, _| id != 7);
    states[3] = Status::Off;
    let mut attempts = vec![];
    register(&mut states, None, |id, _, _| {
        attempts.push(id);
        true
    });
    assert_eq!(attempts, [7]);
    assert!(states[3] == Status::Off);
    register(&mut states, None, |_, _, _| {
        panic!("duplicate registration")
    });
}

#[test]
fn primary_retry_preserves_config_and_backup() {
    let h = null_mut();
    let mut cfg = defaults();
    cfg[3].0 = (CTRL_ALT | MOD_SHIFT, VK_F11 as u32);
    cfg[2].0 = (CTRL_ALT, b'B' as u32);
    CONFIG.set(cfg);
    let mut states = [Status::Pending; 7];
    states[2] = Status::On;
    STATE_KEYS.set(states);
    unsafe {
        assert_ne!(RegisterHotKey(h, 815, cfg[3].0 .0, cfg[3].0 .1), 0);
        assert!(screenshot_label().contains("Ctrl+Alt+B"));
        assert!(retry_primary(h).contains("Ctrl+Alt+B"));
        assert!(!active(6) && active(4) && !active(7));
        assert_eq!(CONFIG.get(), cfg);
        states[2] = Status::Off;
        STATE_KEYS.set(states);
        assert!(!screenshot_label().contains("Ctrl+Alt+B"));
        assert!(!retry_primary(h).contains("Ctrl+Alt+B"));
        assert_ne!(UnregisterHotKey(h, 815), 0);
        assert!(retry_primary(h).contains("Ctrl+Alt+Shift+F11"));
        assert!(active(6) && !active(4) && !active(7));
        assert_eq!(CONFIG.get(), cfg);
        assert_ne!(UnregisterHotKey(h, IDS.get()[3] as i32), 0);
        STATE_KEYS.set([Status::Pending; 7]);
        CONFIG.set(defaults());
    }
}

#[test]
fn recover_after_windows_conflict() {
    // Two thread registrations contend for an uncommon synthetic test chord.
    // No keyboard events are generated. The test thread owns both ids.
    unsafe {
        let mods = CTRL_ALT | MOD_SHIFT;
        let key = VK_F24 as u32;
        let h = null_mut();
        assert_ne!(RegisterHotKey(h, 801, mods, key), 0);
        let mut states = [Status::Off; 7];
        states[4] = Status::Pending;
        let attempt = |id, _, _| RegisterHotKey(h, id as i32, mods, key) != 0;
        register(&mut states, None, attempt);
        assert_ne!(UnregisterHotKey(h, 801), 0);
        assert!(states[4] == Status::Pending);
        register(&mut states, None, attempt);
        assert!(states[4] == Status::On);
        assert_ne!(UnregisterHotKey(h, 7), 0);
    }
}
