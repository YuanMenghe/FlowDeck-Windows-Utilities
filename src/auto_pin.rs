//! Check captions only for explicitly scoped rules on foreground activation.
use super::*;
#[cfg(test)]
mod tests;
use crate::pin_rules::{self as rules, Rule};
use std::{collections::BTreeSet, path::Path};
use windows_sys::Win32::UI::Accessibility::{SetWinEventHook, UnhookWinEvent, HWINEVENTHOOK};
type Rules = BTreeSet<Rule>;
pub const WAKE: u32 = WM_APP + 91;
pub const RELOAD: u32 = WM_APP + 92;
const TAG: *const u16 = windows_sys::w!("FlowDeck.AutoPin.Seen");
thread_local! {
    static HOOK:Cell<HWINEVENTHOOK>=const{Cell::new(null_mut())};
    static APPROVED:RefCell<Rules>=const{RefCell::new(BTreeSet::new())};
    static SEEN:RefCell<Vec<HWND>>=const{RefCell::new(Vec::new())};
}
fn read(path: &Path) -> Option<Rules> {
    if std::fs::metadata(path).ok()?.len() > 65536 {
        return None;
    }
    rules::parse(&std::fs::read_to_string(path).ok()?).filter(|set| !set.is_empty())
}
fn approved(path: &Path) -> Option<Rules> {
    let saved = read(path)?;
    (read(&path.with_file_name("auto-pin.local"))? == saved).then_some(saved)
}
pub fn enabled() -> bool {
    !HOOK.get().is_null()
}
pub fn same_rules(new: &Rules) -> bool {
    APPROVED.with_borrow(|old| old == new)
}
unsafe extern "system" fn focus(_: HWINEVENTHOOK, _: u32, _: HWND, _: i32, _: i32, _: u32, _: u32) {
    let h = WIN.get();
    if !h.is_null() {
        PostMessageW(h, WAKE, 0, 0);
    }
}
unsafe fn start(set: Rules) -> bool {
    if enabled() {
        return false;
    }
    let hook = SetWinEventHook(
        EVENT_SYSTEM_FOREGROUND,
        EVENT_SYSTEM_FOREGROUND,
        null_mut(),
        Some(focus),
        0,
        0,
        WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
    );
    if hook.is_null() {
        return false;
    }
    APPROVED.replace(set);
    HOOK.set(hook);
    true
}
pub unsafe fn resume() {
    if let Some(set) = rules::location().and_then(|p| approved(&p)) {
        start(set);
    }
}
fn valid(path: &Path) -> bool {
    approved(path).is_some_and(|s| same_rules(&s))
}
pub unsafe fn reconcile(h: HWND) -> bool {
    if !enabled() {
        return false;
    }
    if rules::location().is_some_and(|p| valid(&p)) {
        return true;
    }
    disable(h);
    false
}
unsafe fn tag(t: HWND, kind: usize) -> bool {
    if SetPropW(t, TAG, kind as _) == 0 {
        return false;
    }
    SEEN.with_borrow_mut(|v| {
        v.retain(|&x| x != t && !GetPropW(x, TAG).is_null());
        v.push(t);
    });
    true
}
pub unsafe fn exempt(t: HWND) {
    if enabled() {
        tag(t, 2);
    }
}
unsafe fn matches(t: HWND) -> bool {
    !t.is_null()
        && GetWindow(t, GW_OWNER).is_null()
        && IsIconic(t) == 0
        && GetWindowLongW(t, GWL_EXSTYLE) as u32
            & (WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
            == 0
        && GetPropW(t, TAG).is_null()
        // A manual pin is marked before another process reflects WS_EX_TOPMOST.
        && GetPropW(t, actions::MARK).is_null()
        && rules::identify(t)
            .is_some_and(|r| r.1 != "#32770" && APPROVED.with_borrow(|set| rules::matching(t,r,set).is_some()))
}
unsafe fn apply(t: HWND) -> bool {
    if !matches(t) || !tag(t, 1) {
        return false;
    }
    let mut pins = STATE.with_borrow_mut(|s| std::mem::take(&mut s.pins));
    let ok = actions::pin(t, &mut pins);
    STATE.with_borrow_mut(|s| s.pins = pins);
    if !ok {
        RemovePropW(t, TAG);
    }
    ok
}
pub unsafe fn activate(h: HWND) {
    if !enabled() || native::modal() {
        return;
    }
    let t = GetForegroundWindow();
    if !matches(t) {
        return;
    }
    if !reconcile(h) {
        return;
    }
    if t == GetForegroundWindow() && apply(t) {
        SetTimer(h, deskpin::TIMER, 250, None);
        deskpin::sync(h);
    }
}
pub unsafe fn shutdown() {
    let hook = HOOK.replace(null_mut());
    if !hook.is_null() {
        UnhookWinEvent(hook);
    }
    APPROVED.replace(Rules::new());
    let mut release = Vec::new();
    for t in SEEN.take() {
        if RemovePropW(t, TAG) as usize == 1 && !GetPropW(t, actions::MARK).is_null() {
            release.push(t);
        }
    }
    actions::restore(&release);
}
pub unsafe fn disable(h: HWND) {
    shutdown();
    deskpin::sync(h);
    if let Some(path) = rules::location() {
        if let Err(err) = std::fs::remove_file(path.with_file_name("auto-pin.local")) {
            if err.kind() != std::io::ErrorKind::NotFound {
                rules::prompt(
                    h,
                    "本次已停止，未能保存关闭状态。请检查配置目录权限，重启后可能再次开启。",
                    false,
                );
            }
        }
    }
}
pub unsafe fn toggle(h: HWND) {
    if enabled() {
        disable(h);
        return;
    }
    let Some(path) = rules::location() else {
        return;
    };
    let Some(set) = read(&path) else {
        rules::prompt(
            h,
            "请先置顶一个普通窗口，再选择「记住当前置顶规则」。",
            false,
        );
        return;
    };
    let summary = set
        .iter()
        .map(Rule::description)
        .collect::<Vec<_>>()
        .join("\n");
    if !rules::prompt(h,&format!("普通窗口切到前台时，按以下规则置顶。精确规则还需完整标题相同。手动取消后本次运行不再自动置顶该窗口。关闭此项会解除自动置顶。\n\n{summary}"),true){return;}
    if !start(set.clone()) {
        rules::prompt(h, "无法监听前台窗口变化，未开启自动置顶。", false);
    } else if rules::store(&path.with_file_name("auto-pin.local"), &set).is_err() {
        shutdown();
        rules::prompt(h, "无法保存自动置顶设置，请检查配置目录。", false);
    }
}
