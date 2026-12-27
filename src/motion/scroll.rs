use super::*;
#[cfg(test)]
mod native_list;

pub(super) struct Auto {
    root_thread: u32,
    target: HWND,
    root: HWND,
    thread: u32,
    region: Region,
    bounds: RECT,
    sample: Vec<u8>,
    ticks: usize,
}
impl Region {
    fn center(self) -> POINT {
        POINT {
            x: self.x + self.w / 2,
            y: self.y + self.h / 2,
        }
    }
}

unsafe fn wheel(target: HWND, point: POINT) -> bool {
    let (Ok(x), Ok(y)) = (i16::try_from(point.x), i16::try_from(point.y)) else {
        return false;
    };
    let coords = (x as u16 as u32) | ((y as u16 as u32) << 16);
    PostMessageW(
        target,
        WM_MOUSEWHEEL,
        (-120i16 as u16 as usize) << 16,
        coords as isize,
    ) != 0
}

#[cfg(test)]
thread_local! {
    pub(super) static TEST_TARGET: std::cell::Cell<Option<HWND>> = const {std::cell::Cell::new(None)};
}

unsafe fn hit(point: POINT) -> HWND {
    #[cfg(test)]
    if let Some(h) = TEST_TARGET.get() {
        return h;
    }
    WindowFromPoint(point)
}

impl Auto {
    pub(super) unsafe fn target(region: Region) -> Option<Self> {
        let target = hit(region.center());
        let root = GetAncestor(target, GA_ROOT);
        let thread = GetWindowThreadProcessId(target, null_mut());
        let mut bounds = zeroed();
        if root.is_null()
            || root == GetDesktopWindow()
            || thread == 0
            || GetWindowRect(root, &mut bounds) == 0
        {
            return None;
        }
        Some(Self {
            root_thread: GetWindowThreadProcessId(root, null_mut()),
            target,
            root,
            thread,
            region,
            bounds,
            sample: vec![],
            ticks: 0,
        })
    }
    pub(super) unsafe fn valid(&self) -> bool {
        WindowFromPoint(self.region.center()) == self.target
            && GetWindowThreadProcessId(self.target, null_mut()) == self.thread
            && GetAncestor(self.target, GA_ROOT) == self.root
            && self.window_valid()
    }
    pub(super) unsafe fn window_valid(&self) -> bool {
        let r = self.region;
        let mut rect: RECT = zeroed();
        let a = self.bounds;
        self.root_thread != 0
            && GetWindowThreadProcessId(self.root, null_mut()) == self.root_thread
            && GetAncestor(hit(r.center()), GA_ROOT) == self.root
            && GetWindowRect(self.root, &mut rect) != 0
            && (rect.left, rect.top, rect.right, rect.bottom) == (a.left, a.top, a.right, a.bottom)
            && IsWindowVisible(self.root) != 0
            && IsIconic(self.root) == 0
            && [r.x + 1, r.x + r.w - 2].into_iter().all(|x| {
                [r.y + 1, r.y + r.h - 2]
                    .into_iter()
                    .all(|y| GetAncestor(hit(POINT { x, y }), GA_ROOT) == self.root)
            })
    }
    // Two matching content samples after settling. Side scroll indicators
    // are excluded here and in alignment. Never retry an unconfirmed wheel.
    pub(super) fn waiting(&mut self) -> bool {
        if self.ticks < 2 {
            self.ticks += 1;
            return true;
        }
        false
    }
    pub(super) fn stable(&mut self, pixels: &mut Vec<u8>) -> Option<bool> {
        self.ticks += 1;
        if self.ticks > 18 {
            return None;
        }
        if same_scroll_content(&self.sample, pixels, self.region.w as usize) {
            self.sample = Vec::new();
            return Some(true);
        }
        self.sample = std::mem::take(pixels);
        Some(false)
    }
    // A browser can still be showing the old page or a loading panel. Allow
    // another few samples without sending a second wheel or resetting the budget.
    pub(super) fn awaiting_content(&self) -> bool {
        self.ticks < 10
    }
    pub(super) fn accepted(&mut self) {
        self.ticks = 0;
    }
    pub(super) unsafe fn advance(&self) -> bool {
        self.valid() && wheel(self.target, self.region.center())
    }
}

#[cfg(test)]
pub(super) fn delayed_browser_frames(
    dir: &std::path::Path,
    width: usize,
    height: usize,
    count: usize,
    expected: &[u8],
) {
    unsafe {
        let h = CreateWindowExW(
            0,
            w!("STATIC"),
            null(),
            0,
            0,
            0,
            0,
            0,
            HWND_MESSAGE,
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!h.is_null());
        let rect = Region {
            x: 0,
            y: 0,
            w: width as i32,
            h: height as i32,
        };
        let auto = Auto {
            root_thread: 0,
            target: h,
            root: h,
            thread: 0,
            region: rect,
            bounds: zeroed(),
            sample: vec![],
            ticks: 0,
        };
        let mut session = Session {
            _font: None,
            owner: h,
            bar: h,
            label: h,
            rect,
            start: Instant::now(),
            movie: None,
            stitched: vec![],
            previous: vec![],
            auto: Some(auto),
            paused: false,
            stop_key: false,
            cancel_key: false,
        };
        let mut wheels = 0;
        for i in 0..count {
            let a = session.auto.as_mut().unwrap();
            assert!(a.waiting() && a.waiting() && !a.waiting());
            if i == 1 {
                for sample in ["0.raw", "loading.raw"] {
                    let frame = std::fs::read(dir.join(sample)).unwrap();
                    for _ in 0..2 {
                        session
                            .accept(frame.clone(), 0, |_| panic!("unexpected wheel"))
                            .unwrap();
                        assert!(!session.paused);
                    }
                }
            }
            let frame = std::fs::read(dir.join(format!("{i}.raw"))).unwrap();
            let animated = std::fs::read(dir.join(format!("edge-{i}.raw"))).unwrap();
            assert_ne!(animated, frame);
            for sample in 0..if i + 1 == count { 8 } else { 2 } {
                session
                    .accept(
                        if sample % 2 == 0 {
                            animated.clone()
                        } else {
                            frame.clone()
                        },
                        0,
                        |_| {
                            wheels += 1;
                            true
                        },
                    )
                    .unwrap();
                if session.paused {
                    break;
                }
            }
        }
        assert!(session.paused);
        assert_eq!(wheels, count - 1);
        assert!(session.stitched == expected);
        DestroyWindow(h);
    }
}

#[test]
fn animated_scrollbar_does_not_hold_a_stable_page() {
    let mut auto = Auto {
        root_thread: 0,
        target: null_mut(),
        root: null_mut(),
        thread: 0,
        region: Region {
            x: 0,
            y: 0,
            w: 160,
            h: 100,
        },
        bounds: unsafe { zeroed() },
        sample: vec![],
        ticks: 2,
    };
    let page = |start: u8, edge: u8| {
        let mut pixels = Vec::new();
        for row in start..start + 100 {
            pixels.extend([edge; 16 * 4]);
            pixels.extend([row; 128 * 4]);
            pixels.extend([edge; 16 * 4]);
        }
        pixels
    };
    assert_eq!(auto.stable(&mut page(0, 40)), Some(false));
    assert_eq!(auto.stable(&mut page(20, 50)), Some(false));
    let mut next = page(20, 60);
    assert_eq!(auto.stable(&mut next), Some(true));
    assert_eq!(next, page(20, 60));
    assert_eq!(offset(&page(0, 40), &next, 160), Some(20));
    assert_eq!(offset(&page(20, 65), &next, 160), Some(0));
}

#[test]
fn isolated_wheel_and_settling() {
    unsafe {
        let h = CreateWindowExW(
            0,
            w!("STATIC"),
            w!(""),
            WS_POPUP,
            -28000,
            -28000,
            100,
            100,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!h.is_null());
        let r = Region {
            x: -28000,
            y: -28000,
            w: 100,
            h: 100,
        };
        let mut auto = Auto {
            root_thread: GetWindowThreadProcessId(h, null_mut()),
            target: h,
            root: h,
            thread: GetWindowThreadProcessId(h, null_mut()),
            region: r,
            bounds: zeroed(),
            sample: vec![],
            ticks: 0,
        };
        assert!(auto.waiting() && auto.waiting() && !auto.waiting());
        for i in 3..=18 {
            assert_eq!(auto.stable(&mut vec![i]), Some(false))
        }
        assert_eq!(auto.stable(&mut vec![19]), None);
        assert!(!auto.advance());
        let mut msg: MSG = zeroed();
        assert_eq!(
            PeekMessageW(&mut msg, h, WM_MOUSEWHEEL, WM_MOUSEWHEEL, PM_REMOVE),
            0
        );
        assert!(wheel(h, r.center()));
        assert_ne!(
            PeekMessageW(&mut msg, h, WM_MOUSEWHEEL, WM_MOUSEWHEEL, PM_REMOVE),
            0
        );
        assert_eq!((msg.wParam >> 16) as i16, -120);
        assert_eq!(msg.lParam as i16, -27950);
        assert_eq!((msg.lParam >> 16) as i16, -27950);
        auto.ticks = 0;
        auto.sample.clear();
        let mut session = Session {
            _font: None,
            owner: h,
            bar: h,
            label: h,
            rect: r,
            start: Instant::now(),
            movie: None,
            stitched: vec![],
            previous: vec![],
            auto: Some(auto),
            paused: false,
            stop_key: false,
            cancel_key: false,
        };
        let rows = |start: u8, end: u8| {
            (200..210)
                .chain(start..end)
                .chain(220..230)
                .flat_map(|i| vec![i; 400])
                .collect::<Vec<_>>()
        };
        for (i, y) in [0, 25, 50, 53, 53].into_iter().enumerate() {
            let a = session.auto.as_mut().unwrap();
            assert!(a.waiting() && a.waiting() && !a.waiting());
            if i == 1 {
                for frame in [rows(0, 80), rows(0, 80), vec![99; 40000], vec![99; 40000]] {
                    session.accept(frame, 0, |_| panic!("extra wheel")).unwrap();
                    assert!(!session.paused);
                    assert_eq!(session.stitched, rows(0, 80));
                }
            }
            for _ in 0..if i == 4 { 8 } else { 2 } {
                session
                    .accept(rows(y, y + 80), 0, |target| {
                        wheel(target.target, target.region.center())
                    })
                    .unwrap();
            }
        }
        assert!(session.paused && session.auto.is_none() && session.previous.is_empty());
        assert_eq!(session.stitched, rows(0, 133));
        let mut count = 0;
        while PeekMessageW(&mut msg, h, WM_MOUSEWHEEL, WM_MOUSEWHEEL, PM_REMOVE) != 0 {
            count += 1
        }
        assert_eq!(count, 4);
        DestroyWindow(h);
    }
}
