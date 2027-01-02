//! Event-driven login and Explorer recovery. No timer while the icon is healthy.
use super::*;
use std::time::{Duration, Instant};

pub(super) const TIMER: usize = 0x7452;
const LIMIT: Duration = Duration::from_secs(60);

#[derive(Clone, Copy, Default)]
struct State {
    started: bool,
    since: Option<Instant>,
    attempts: u32,
}

#[derive(Debug, PartialEq)]
enum Step {
    Start,
    Restored,
    Wait,
    Timeout,
}

impl State {
    fn begin(&mut self, now: Instant) {
        if self.since.is_none() {
            self.since = Some(now);
            self.attempts = 0;
        }
    }

    fn result(&mut self, now: Instant, ready: bool) -> Step {
        if ready {
            self.since = None;
            if std::mem::replace(&mut self.started, true) {
                Step::Restored
            } else {
                Step::Start
            }
        } else if self
            .since
            .is_some_and(|start| now.duration_since(start) >= LIMIT)
        {
            self.since = None;
            Step::Timeout
        } else {
            Step::Wait
        }
    }
}

thread_local! {
    static STATE: Cell<State> = Cell::new(State::default());
    static BUSY: Cell<bool> = const { Cell::new(false) };
}

// Avoid creating a second, unpinned numeric identity during shell startup.
pub(super) fn prefer_guid() -> bool {
    let state = STATE.get();
    state.since.is_some() && state.attempts <= 3
}

pub(super) unsafe fn cancel(h: HWND) {
    KillTimer(h, TIMER);
    STATE.set(State::default());
}

pub(super) unsafe fn begin(h: HWND) {
    if BUSY.get() {
        return;
    }
    let mut state = STATE.get();
    state.begin(Instant::now());
    STATE.set(state);
    tick(h);
}

pub(super) unsafe fn tick(h: HWND) {
    let mut state = STATE.get();
    if state.since.is_none() || BUSY.replace(true) {
        return;
    }
    let shell = !FindWindowW(windows_sys::w!("Shell_TrayWnd"), null()).is_null();
    let ready = shell && {
        state.attempts += 1;
        STATE.set(state);
        // A late TaskbarCreated can arrive after a successful timer tick.
        // Repair an existing icon first instead of adding another.
        let main = (state.started && tray(h, NIM_MODIFY)) || tray(h, NIM_ADD);
        main && (!state.started || audio_tray::restore(h))
    };
    let mut step = state.result(Instant::now(), ready);
    if step == Step::Wait && SetTimer(h, TIMER, 500, None) == 0 {
        state.since = None;
        step = Step::Timeout;
    }
    if step != Step::Wait {
        KillTimer(h, TIMER);
    }
    STATE.set(state);
    BUSY.set(false);
    match step {
        Step::Start => resident::start(h),
        Step::Timeout => {
            let result = MessageBoxW(h, language::wide!(
                "Windows 托盘暂时不可用。请等待任务栏出现后重试。取消将停止本次重试。",
                "The Windows notification area is unavailable. Retry when the taskbar appears, or cancel to stop retrying."
            ), windows_sys::w!("FlowDeck"), MB_RETRYCANCEL | MB_ICONWARNING);
            // The dialog pumps messages; Explorer may already have recovered.
            if result == IDRETRY {
                begin(h);
            } else if !STATE.get().started && STATE.get().since.is_none() {
                DestroyWindow(h);
            }
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shell_late_at_login_then_recreated() {
        let t = Instant::now();
        let mut s = State::default();
        s.begin(t);
        for ms in [0, 500, 704, 1000] {
            assert_eq!(s.result(t + Duration::from_millis(ms), false), Step::Wait);
            assert!(!s.started);
        }
        assert_eq!(s.result(t + Duration::from_secs(2), true), Step::Start);
        assert!(s.since.is_none());
        s.begin(t + Duration::from_secs(3));
        assert_eq!(s.result(t + Duration::from_secs(4), false), Step::Wait);
        assert_eq!(s.result(t + Duration::from_secs(5), true), Step::Restored);
        assert!(s.since.is_none());
    }
    #[test]
    fn repeated_broadcasts_do_not_extend_deadline() {
        let t = Instant::now();
        let mut s = State::default();
        s.begin(t);
        s.begin(t + Duration::from_secs(59));
        assert_eq!(s.result(t + LIMIT, false), Step::Timeout);
        assert!(s.since.is_none());
        s.begin(t + LIMIT);
        assert_eq!(s.result(t + LIMIT, true), Step::Start);
    }
    #[test]
    fn temporary_failure_does_not_claim_numeric_icon() {
        let mut s = State::default();
        s.begin(Instant::now());
        let identity = Cell::new(None);
        for attempt in 1..=4 {
            s.attempts = attempt;
            STATE.set(s);
            let mut data: NOTIFYICONDATAW = unsafe { zeroed() };
            data.uID = 1;
            let ok = send_tray(NIM_ADD, &mut data, &identity, |d| d.uFlags & NIF_GUID == 0);
            assert_eq!(ok, attempt == 4);
        }
        STATE.set(State::default());
    }
}
