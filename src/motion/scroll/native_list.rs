//! A native list in an off-screen window. Only its own client DC is rendered.
use super::*;

struct List(HWND);
impl Drop for List {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}
impl List {
    unsafe fn new(rows: i32) -> Self {
        let h = CreateWindowExW(
            0,
            w!("LISTBOX"),
            w!(""),
            WS_POPUP | WS_VSCROLL | LBS_NOINTEGRALHEIGHT as u32,
            -28000,
            -28000,
            360,
            300,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!h.is_null());
        let list = Self(h);
        let height = list.line();
        assert!(height > 0);
        assert_ne!(
            SetWindowPos(
                h,
                null_mut(),
                0,
                0,
                360,
                rows * height,
                SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOZORDER
            ),
            0
        );
        for n in 0..47 {
            let text: Vec<_> = format!("Item {:02}    FlowDeck   {:05}    sample", n + 1, n * 997)
                .encode_utf16()
                .chain([0])
                .collect();
            assert_eq!(SendMessageW(h, LB_ADDSTRING, 0, text.as_ptr() as isize), n);
        }
        list
    }
    unsafe fn line(&self) -> i32 {
        SendMessageW(self.0, LB_GETITEMHEIGHT, 0, 0) as i32
    }
    unsafe fn top(&self) -> usize {
        SendMessageW(self.0, LB_GETTOPINDEX, 0, 0) as usize
    }
    unsafe fn frame(&self, rows: i32) -> Vec<u8> {
        let mut rect: RECT = zeroed();
        assert_ne!(GetClientRect(self.0, &mut rect), 0);
        let (w, h) = (300, rows * self.line());
        assert!(rect.right >= w && rect.bottom == h);
        let dc = CreateCompatibleDC(null_mut());
        let mut info: BITMAPINFO = zeroed();
        info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
        info.bmiHeader.biWidth = w;
        info.bmiHeader.biHeight = -h;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        let mut ptr = null_mut();
        let bmp = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
        assert!(!bmp.is_null() && !ptr.is_null());
        let old = SelectObject(dc, bmp);
        SendMessageW(
            self.0,
            WM_PRINTCLIENT,
            dc as usize,
            (PRF_CLIENT | PRF_ERASEBKGND) as isize,
        );
        GdiFlush();
        let mut data = std::slice::from_raw_parts(ptr.cast::<u8>(), (4 * w * h) as usize).to_vec();
        SelectObject(dc, old);
        DeleteObject(bmp);
        DeleteDC(dc);
        for pixel in data.chunks_exact_mut(4) {
            pixel[3] = 255;
        }
        assert!(
            data.chunks_exact(4).any(|p| p[0] != data[0]),
            "blank control"
        );
        data
    }
}

#[test]
#[ignore = "uses local Windows wheel settings, no desktop capture"]
fn wheel_to_bottom() {
    unsafe {
        let list = List::new(20);
        let h = list.0;
        let region = Region {
            x: -28000,
            y: -28000,
            w: 300,
            h: list.line() * 20,
        };
        let auto = Auto {
            root_thread: GetWindowThreadProcessId(h, null_mut()),
            target: h,
            root: h,
            thread: GetWindowThreadProcessId(h, null_mut()),
            region,
            bounds: zeroed(),
            sample: vec![],
            ticks: 0,
        };
        let mut session = Session {
            _font: None,
            owner: h,
            bar: h,
            label: h,
            rect: region,
            start: Instant::now(),
            movie: None,
            stitched: vec![],
            previous: vec![],
            auto: Some(auto),
            paused: false,
            stop_key: false,
            cancel_key: false,
        };
        let mut tops = vec![];
        for _ in 0..50 {
            let top = list.top();
            tops.push(top);
            let auto = session.auto.as_mut().unwrap();
            assert!(auto.waiting() && auto.waiting());
            for _ in 0..if tops.len() > 1 && tops[tops.len() - 2] == top {
                8
            } else {
                2
            } {
                session
                    .accept(list.frame(20), 0, |a| wheel(a.target, a.region.center()))
                    .unwrap();
            }
            let mut msg: MSG = zeroed();
            let posted = PeekMessageW(&mut msg, h, WM_MOUSEWHEEL, WM_MOUSEWHEEL, PM_REMOVE);
            if session.paused {
                assert_eq!(posted, 0);
                break;
            }
            assert_ne!(posted, 0);
            DispatchMessageW(&msg);
        }
        println!("Native LISTBOX top rows: {tops:?}");
        assert!(session.paused && tops.len() > 2 && tops.ends_with(&[27, 27]));
        let full = List::new(47).frame(47);
        assert_eq!(session.stitched.len(), full.len());
        assert!(
            session.stitched == full,
            "stitched image differs from full native control"
        );
    }
}
