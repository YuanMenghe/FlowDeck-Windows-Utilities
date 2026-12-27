use super::*;
use std::{io::Write, time::Instant};
use windows_sys::Win32::System::{ProcessStatus::*, Threading::GetCurrentProcess};
pub(crate) unsafe fn memory() -> (f64, f64) {
    let mut m: PROCESS_MEMORY_COUNTERS_EX = zeroed();
    let len = size_of::<PROCESS_MEMORY_COUNTERS_EX>() as u32;
    assert_ne!(
        GetProcessMemoryInfo(
            GetCurrentProcess(),
            (&mut m as *mut PROCESS_MEMORY_COUNTERS_EX).cast(),
            len
        ),
        0
    );
    (
        m.PrivateUsage as f64 / 1048576.,
        m.WorkingSetSize as f64 / 1048576.,
    )
}
unsafe fn pump() {
    let mut m = zeroed();
    while PeekMessageW(&mut m, null_mut(), 0, 0, PM_REMOVE) != 0 {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
}
unsafe fn cpu_ticks() -> u64 {
    use windows_sys::Win32::System::Threading::GetProcessTimes;
    let mut times = [std::mem::zeroed(); 4];
    let p: *mut windows_sys::Win32::Foundation::FILETIME = times.as_mut_ptr();
    assert_ne!(
        GetProcessTimes(GetCurrentProcess(), p, p.add(1), p.add(2), p.add(3)),
        0
    );
    times[2..]
        .iter()
        .map(|t| (u64::from(t.dwHighDateTime) << 32) | u64::from(t.dwLowDateTime))
        .sum()
}
unsafe fn measure_idle(h: HWND, out: &mut std::fs::File, stage: &str) {
    let timer = SetTimer(h, 8, 5000, None);
    assert_ne!(timer, 0);
    let begin = Instant::now();
    let ticks = cpu_ticks();
    let mut event = zeroed();
    while GetMessageW(&mut event, null_mut(), 0, 0) > 0 {
        if event.hwnd == h && event.message == WM_TIMER && event.wParam == timer {
            break;
        }
        TranslateMessage(&event);
        DispatchMessageW(&event);
    }
    KillTimer(h, timer);
    let seconds = begin.elapsed().as_secs_f64();
    let cpu = (cpu_ticks() - ticks) as f64 / 100000.0 / seconds;
    let (private, working) = memory();
    writeln!(out,"stage={stage} seconds={seconds:.3} cpu_pct_core={cpu:.4} private_mib={private:.3} working_mib={working:.3}").unwrap();
}
pub unsafe fn run(h: HWND, arg: &str) {
    let snapshot = arg == "--snapshot";
    if arg != "--benchmark" && !snapshot {
        return;
    }
    let mut path = std::env::args().nth(2).unwrap();
    if snapshot {
        if history::draft::active() {
            path.push_str(".draft");
        }
        path.push_str(".bmp");
        #[cfg(feature = "slint-ui")]
        if !history::active() && layout::refresh() {
            slint_ui::reload();
        }
    }
    let mut out = std::fs::File::create(&path).unwrap();
    if !snapshot && (path.ends_with(".preview4k") || path.ends_with(".full4k")) {
        let isolated = std::env::current_dir().unwrap().join("isolated-profile");
        assert_eq!(
            std::env::var_os("LOCALAPPDATA").unwrap(),
            isolated.as_os_str()
        );
        let store = crate::store::Store::open(isolated.join("FlowDeck/HistoryLab")).unwrap();
        assert_eq!(store.entries.len(), 1);
        let entry = &store.entries[0];
        assert_eq!(entry.dims, Some((3840, 2160)));
        let before = memory().0;
        let started = Instant::now();
        let preview = path.ends_with(".preview4k");
        let result = if preview {
            store.preview_image(entry.id)
        } else {
            store.read(entry.id)
        };
        let crate::store::Content::Image {
            width,
            height,
            bgra,
        } = result.unwrap()
        else {
            panic!()
        };
        assert_eq!(
            (width, height),
            if preview { (384, 216) } else { (3840, 2160) }
        );
        let elapsed = started.elapsed().as_secs_f64() * 1000.;
        let (held, working) = memory();
        let mut m: PROCESS_MEMORY_COUNTERS_EX = zeroed();
        let len = size_of::<PROCESS_MEMORY_COUNTERS_EX>() as u32;
        assert_ne!(
            GetProcessMemoryInfo(
                GetCurrentProcess(),
                (&mut m as *mut PROCESS_MEMORY_COUNTERS_EX).cast(),
                len
            ),
            0
        );
        let peak = m.PeakPagefileUsage as f64 / 1048576.;
        if preview {
            let again = Instant::now();
            let cached = store.preview_image(entry.id).unwrap();
            let repeat_ms = again.elapsed().as_secs_f64() * 1000.;
            assert_eq!(
                cached,
                crate::store::Content::Image {
                    width,
                    height,
                    bgra: bgra.clone()
                }
            );
            write!(out, "repeat_ms={repeat_ms:.3} ").unwrap();
        }
        writeln!(out,"before={before:.3} held={held:.3} working={working:.3} peak_commit={peak:.3} elapsed_ms={elapsed:.3} bytes={}",bgra.len()).unwrap();
        return;
    }
    let profile = !snapshot && path.ends_with(".resident");
    if profile {
        let base = std::env::current_dir().unwrap();
        assert_eq!(
            std::env::var_os("LOCALAPPDATA").unwrap(),
            base.join("isolated-profile").into_os_string()
        );
        assert!(history::prepare(h));
        // Distribution probes use throwaway executable paths. Explorer
        // remembers those paths even after the benchmark deletes its icon.
        if std::env::var("FLOWDECK_PROFILE_NO_TRAY").as_deref() != Ok("1") {
            assert!(tray_icon(h, NIM_ADD, false));
        }
        measure_idle(h, &mut out, "cold");
    }
    if path.ends_with(".join.bmp") {
        crate::pin::join::demo(&mut out);
        return;
    }
    if path.ends_with(".picker.bmp") {
        crate::capture::picker::demo(&mut out);
        return;
    }
    if path.ends_with(".overlay.bmp") {
        crate::capture::demo(&mut out);
        return;
    }
    let start = Instant::now();
    SetWindowLongW(
        h,
        GWL_EXSTYLE,
        (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) as i32,
    );
    SetLayeredWindowAttributes(h, 0, 0, LWA_ALPHA);
    ShowWindow(h, SW_SHOWNOACTIVATE);
    UpdateWindow(h);
    pump();
    GdiFlush();
    let first = start.elapsed().as_secs_f64() * 1000.;
    assert!(dwrite::count() > 0);
    if profile {
        ShowWindow(h, SW_HIDE);
        pump();
        measure_idle(h, &mut out, "warm");
        if let Some(sample) = std::env::var_os("FLOWDECK_PROFILE_IMAGE") {
            let result =
                capture::translate(std::fs::read(sample).unwrap(), 700 * 180 * 4, 0).unwrap();
            assert!(result.chunks_exact(4).any(|pixel| pixel[0] < 100));
            drop(result);
            measure_idle(h, &mut out, "post_translation");
        }
    } else if path.ends_with(".history") {
        drop(out);
        history::experiment::run(h, &path);
    } else if path.ends_with(".search") {
        let edit = search::edit();
        let start = memory().0;
        let count = dwrite::count();
        let mut peak = start;
        for _ in 0..50 {
            SetWindowTextW(edit, windows_sys::w!("思源"));
            assert_eq!(search::results(), vec!["思源笔记"]);
            SendMessageW(edit, 0xb1, 0, 2);
            assert_eq!(SendMessageW(edit, 0xb0, 0, 0), 2 << 16);
            UpdateWindow(h);
            SendMessageW(edit, 0xc2, 0, windows_sys::w!("窗口") as isize);
            assert_eq!(search::results(), vec!["置顶窗口"]);
            assert_eq!(SendMessageW(edit, 0xb0, 0, 0), (2 << 16) | 2);
            UpdateWindow(h);
            SetWindowTextW(edit, windows_sys::w!("无此动作"));
            assert!(search::active() && search::item(0, 12).is_none());
            assert_eq!(search::item(0, 0), Some(actions::FIXED[0]));
            UpdateWindow(h);
            search::reset();
            assert!(!search::active());
            UpdateWindow(h);
            pump();
            GdiFlush();
            peak = peak.max(memory().0);
        }
        let end = memory().0;
        let draws = dwrite::count() - count;
        assert!(draws > 0);
        writeln!(
            out,
            "start={start:.3} final={end:.3} max_after_cycle={peak:.3} labels={draws} cycles=50"
        )
        .unwrap();
    } else if path.ends_with(".idle") {
        ShowWindow(h, SW_HIDE);
        let timer = SetTimer(h, 8, 5000, None);
        assert_ne!(timer, 0);
        let mut event = zeroed();
        while GetMessageW(&mut event, null_mut(), 0, 0) > 0 {
            if event.message == WM_TIMER && event.wParam == timer {
                break;
            }
            TranslateMessage(&event);
            DispatchMessageW(&event);
        }
        KillTimer(h, timer);
        pump();
        let (a, b) = memory();
        writeln!(
            out,
            "private={a:.3} working={b:.3} first_paint_ms={first:.3}"
        )
        .unwrap();
    } else if path.ends_with(".bmp") {
        let dc = GetDC(h);
        let buf = CreateCompatibleDC(dc);
        let mut info: BITMAPINFO = zeroed();
        let b = &mut info.bmiHeader;
        b.biSize = 40;
        let dpi = std::env::args()
            .nth(3)
            .and_then(|s| s.parse().ok())
            .unwrap_or(96u32)
            .clamp(96, 384);
        let page = std::env::args()
            .nth(4)
            .and_then(|s| s.parse().ok())
            .unwrap_or(0usize)
            .min(layout::count() - 1);
        let (width, height) = view::size(dpi);
        b.biWidth = width;
        b.biHeight = -height;
        b.biPlanes = 1;
        b.biBitCount = 32;
        let len = (4 * width * height) as usize;
        let mut ptr = null_mut();
        let bmp = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
        assert!(!ptr.is_null());
        let old = SelectObject(buf, bmp);
        let query = std::env::args().nth(5).unwrap_or_default();
        let value: Vec<_> = query.encode_utf16().chain([0]).collect();
        search::resize(dpi);
        if !snapshot {
            SetWindowTextW(search::edit(), value.as_ptr());
        }
        view::render(
            buf,
            &State {
                page,
                hover: -1,
                clip: true,
                hook: std::ptr::dangling_mut(),
                ..Default::default()
            },
            dpi,
        );
        let saved = SaveDC(buf);
        let (x, y, control) = if history::draft::active() {
            (26, 62, history::draft::editor())
        } else {
            let (x, y, _) = search::edit_position();
            (x, y, search::edit())
        };
        SetViewportOrgEx(buf, view::px(x, dpi), view::px(y, dpi), null_mut());
        SendMessageW(
            control,
            WM_PRINTCLIENT,
            buf as usize,
            (PRF_CLIENT | PRF_ERASEBKGND) as isize,
        );
        RestoreDC(buf, saved);
        GdiFlush();
        out.write_all(b"BM").unwrap();
        for v in [
            (54 + len) as u32,
            0,
            54,
            40,
            width as u32,
            (-height) as u32,
            0x200001,
            0,
            len as u32,
            0,
            0,
            0,
            0,
        ] {
            out.write_all(&v.to_le_bytes()).unwrap();
        }
        out.write_all(std::slice::from_raw_parts(ptr.cast::<u8>(), len))
            .unwrap();
        SelectObject(buf, old);
        DeleteObject(bmp);
        DeleteDC(buf);
        ReleaseDC(h, dc);
        if snapshot {
            return;
        }
        let mut pins = Vec::new();
        SetWindowPos(
            h,
            HWND_NOTOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOMOVE,
        );
        assert_eq!(GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
        assert!(actions::pin(h, &mut pins));
        assert_ne!(GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
        actions::restore(&pins);
        assert_eq!(GetWindowLongW(h, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST, 0);
    } else {
        let cycle = || {
            SendMessageW(h, WM_MOUSEWHEEL, ((-120i32) as usize) << 16, 0);
            UpdateWindow(h);
            pump();
            GdiFlush();
        };
        for i in 0..12 {
            cycle();
            assert_eq!(STATE.with_borrow(|s| s.page), (i + 1) % 2);
            let page = STATE.with_borrow(|s| s.page);
            for (n, &name) in actions::FIXED.iter().enumerate() {
                assert_eq!(search::item(page, n), (!name.is_empty()).then_some(name));
            }
            assert_eq!(search::item(page, 12), Some(LABELS[page][0]));
        }
        let (a, _) = memory();
        let now = Instant::now();
        for _ in 0..300 {
            cycle()
        }
        let ms = now.elapsed().as_secs_f64() * 1000. / 300.;
        let (b, c) = memory();
        assert_eq!(STATE.with_borrow(|s| s.page), 0);
        writeln!(
            out,
            "warm={a:.3} final={b:.3} working={c:.3} ms_per_turn={ms:.3}"
        )
        .unwrap();
    }
}
