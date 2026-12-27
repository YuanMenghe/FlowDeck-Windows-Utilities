//! Inspect offsets only until the user explicitly requests a preview.
use super::*;
use windows::Win32::UI::Accessibility::*;

#[test]
fn native_selection_preview() {
    preview_fixture(windows_sys::w!("EDIT"), false);
}
#[test]
#[ignore = "verify_richedit.ps1 checks the installed Office signature before loading"]
fn office_selection_preview() {
    use std::os::windows::ffi::OsStrExt;
    let dll = std::env::var_os("FD_TEST_RICHEDIT").unwrap();
    let path = std::path::Path::new(&dll);
    assert!(path.is_absolute() && path.ends_with("OFFICE16/RICHED20.DLL"));
    let wide: Vec<_> = dll.encode_wide().chain([0]).collect();
    unsafe {
        assert!(!LoadLibraryExW(
            wide.as_ptr(),
            null_mut(),
            LOAD_LIBRARY_SEARCH_SYSTEM32 | 0x100
        )
        .is_null());
    }
    preview_fixture(windows_sys::w!("RichEditD2DPT"), true);
}

#[test]
fn rich_plain_capacity() {
    unsafe {
        for (dll, class) in [
            (
                windows_sys::w!("Msftedit.dll"),
                windows_sys::w!("RICHEDIT50W"),
            ),
            (
                windows_sys::w!("Riched20.dll"),
                windows_sys::w!("RichEdit20W"),
            ),
        ] {
            assert!(!LoadLibraryExW(dll, null_mut(), LOAD_LIBRARY_SEARCH_SYSTEM32).is_null());
            let parent = CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                windows_sys::w!("STATIC"),
                null(),
                WS_POPUP | WS_VISIBLE,
                -30000,
                -30000,
                260,
                90,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null()),
                null(),
            );
            for multiline in [true, false] {
                let flags = if multiline {
                    ES_MULTILINE | ES_AUTOVSCROLL
                } else {
                    ES_AUTOHSCROLL
                };
                let edit = CreateWindowExW(
                    0,
                    class,
                    null(),
                    WS_CHILD | WS_VISIBLE | flags as u32,
                    0,
                    0,
                    250,
                    80,
                    parent,
                    null_mut(),
                    GetModuleHandleW(null()),
                    null(),
                );
                assert!(!edit.is_null());
                let input = if multiline {
                    windows_sys::w!("左XX右\r\n末")
                } else {
                    windows_sys::w!("左XX右")
                };
                SetWindowTextW(edit, input);
                SendMessageW(edit, 0xb1, 1, 3);
                SendMessageW(edit, 0xc5, if multiline { 7 } else { 5 }, 0);
                let sel = paste_range(parent, edit).unwrap();
                let fits = if multiline { "🚀\r\n" } else { "🚀文" };
                assert_eq!(sel.check_clipboard_text(fits), Ok(()));
                assert!(sel.check_clipboard_text("🚀文末").is_err());
                if !multiline {
                    assert!(sel.check_clipboard_text("a\nb").is_err());
                }
                assert!(sel.insert_plain("🚀文末", || true).is_err());
                assert_eq!(paste_range(parent, edit), Some(sel));
                sel.insert_plain(fits, || true).unwrap();
                assert!(sel.paste_extent_matches(fits, false));
                DestroyWindow(edit);
            }
            DestroyWindow(parent);
        }
    }
}

#[test]
fn rich_selection_preview() {
    unsafe {
        assert!(!LoadLibraryExW(
            windows_sys::w!("Msftedit.dll"),
            null_mut(),
            LOAD_LIBRARY_SEARCH_SYSTEM32
        )
        .is_null());
        assert!(!LoadLibraryExW(
            windows_sys::w!("Riched20.dll"),
            null_mut(),
            LOAD_LIBRARY_SEARCH_SYSTEM32
        )
        .is_null());
    }
    preview_fixture(windows_sys::w!("RICHEDIT50W"), true);
    preview_fixture(windows_sys::w!("RichEdit20W"), true);
}
#[cfg(test)]
fn preview_fixture(class: *const u16, rich: bool) {
    unsafe {
        let parent = CreateWindowExW(
            WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            -30000,
            -30000,
            260,
            90,
            null_mut(),
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        let edit = CreateWindowExW(
            0,
            class,
            windows_sys::w!("before 选中内容 after"),
            WS_CHILD | WS_VISIBLE | (ES_MULTILINE | ES_AUTOVSCROLL) as u32,
            0,
            0,
            250,
            80,
            parent,
            null_mut(),
            GetModuleHandleW(null()),
            null(),
        );
        assert!(!edit.is_null());
        ShowWindow(parent, SW_SHOWNOACTIVATE);
        SetWindowTextW(edit, windows_sys::w!("before 选中内容 after"));
        SendMessageW(edit, 0xb1, 7, 11);
        let selected = inspect(parent, edit).unwrap();
        offer(Some(selected));
        assert_eq!(action(), Some("思源笔记"));
        assert_eq!(current(), Some(selected));
        // Finish initial layout and first paint before timing queries against
        // the open editor. Office's first render can lazily load fonts/D2D.
        UpdateWindow(parent);
        UpdateWindow(edit);
        let mut queued = zeroed();
        while PeekMessageW(&mut queued, null_mut(), 0, 0, PM_REMOVE) != 0 {
            TranslateMessage(&queued);
            DispatchMessageW(&queued);
        }
        assert_eq!(inspect(parent, edit), Some(selected));
        if !rich {
            // Model an editor whose GUI thread is briefly busy. The panel's
            // probe must time out; explicit preview runs on its own worker.
            let quick =
                std::thread::spawn(move || inspect(selected.root as HWND, selected.edit as HWND));
            assert_eq!(quick.join().unwrap(), None);
        }
        let (ready, waiting) = std::sync::mpsc::sync_channel(0);
        let read = std::thread::spawn(move || {
            ready.send(()).unwrap();
            selected.read()
        });
        waiting.recv().unwrap();
        if !rich {
            // A busy editor can miss two consecutive 200 ms probes.
            std::thread::sleep(std::time::Duration::from_millis(500));
        }
        let start = std::time::Instant::now();
        while !read.is_finished() && start.elapsed().as_secs() < 8 {
            let mut msg = zeroed();
            while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            std::thread::sleep(std::time::Duration::from_millis(2));
        }
        assert!(read.is_finished());
        let result = read.join().unwrap();
        assert_eq!(
            result.as_deref(),
            Ok("选中内容"),
            "initial preview rich={rich}"
        );
        // Exercise a successful, but empty, provider reply with a real EDIT range.
        let mut attempts = 0;
        assert_eq!(
            selected
                .retry_empty(|| {
                    attempts += 1;
                    selected.provider_text(if attempts == 1 {
                        String::new()
                    } else {
                        "选中内容".into()
                    })
                })
                .as_deref(),
            Ok("选中内容")
        );
        assert_eq!(attempts, 2);
        for (value, expected) in [("", 2), ("    ", 1), ("短", 1), ("甲\0乙丙", 1)] {
            let mut calls = 0;
            let failure = selected
                .retry_empty(|| {
                    calls += 1;
                    selected.provider_text(value.into())
                })
                .unwrap_err();
            assert_eq!(calls, expected);
            assert!(selected.recover(failure).is_err());
        }
        let mut calls = 0;
        let denied = selected
            .retry_empty(|| {
                calls += 1;
                Err(("text", 0x80070005u32 as i32))
            })
            .unwrap_err();
        assert_eq!(calls, 1);
        assert!(selected.recover(denied).is_err());
        // Simulate provider failures after identity and password checks.
        assert_eq!(
            selected
                .recover(("pattern", 0x80004002u32 as i32))
                .as_deref(),
            Ok("选中内容")
        );
        assert!(selected.recover(("pattern", 0x80070005u32 as i32)).is_err());
        assert!(selected.recover(("text", 0x80070005u32 as i32)).is_err());
        assert_eq!(selected.recover(("text", -1)).as_deref(), Ok("选中内容"));
        for step in [
            "element",
            "password flag",
            "protected or changed",
            "selection",
            "range count",
            "final check",
        ] {
            assert!(selected.recover((step, -1)).is_err());
        }
        SendMessageW(edit, 0xb1, 0, 3);
        let mut calls = 0;
        assert!(selected
            .retry_empty(|| {
                calls += 1;
                selected.provider_text(String::new())
            })
            .is_err());
        assert_eq!(calls, 1);
        assert!(selected.recover(("text", -1)).is_err());
        let prefix = if rich {
            String::new()
        } else {
            "0123456789\r\n".repeat(6000)
        };
        let base = prefix.len();
        let fixture: Vec<_> = format!("{prefix}prefix 甲😀\r\n乙 suffix")
            .encode_utf16()
            .chain([0])
            .collect();
        SetWindowTextW(edit, fixture.as_ptr());
        SendMessageW(
            edit,
            0xb1,
            base + 7,
            base as isize + if rich { 12 } else { 13 },
        );
        assert_eq!(inspect(parent, edit).unwrap().start, base + 7);
        // Keep pumping while Windows starts the child. It can already be
        // sending its 25 ms probe before CreateProcess returns to this thread.
        let pair = format!(
            "{},{},{}",
            parent as usize,
            edit as usize,
            std::process::id()
        );
        let launch = std::thread::spawn(move || {
            std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "suggest::text::other_process"])
                .env("FD_TEST_PARENT_EDIT", pair)
                .spawn()
                .unwrap()
        });
        while !launch.is_finished() {
            let mut msg = zeroed();
            while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            std::thread::sleep(std::time::Duration::from_millis(2));
        }
        let mut child = launch.join().unwrap();
        let wait = std::time::Instant::now();
        loop {
            if let Some(status) = child.try_wait().unwrap() {
                assert!(status.success());
                break;
            }
            if wait.elapsed().as_secs() > 10 {
                let _ = child.kill();
                let _ = child.wait();
                panic!("cross-process selection timed out");
            }
            let mut msg = zeroed();
            while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            std::thread::sleep(std::time::Duration::from_millis(2));
        }
        for (case, sample) in [
            ("trailing break", "行末\r\n"),
            ("leading break", "\r\n下一行"),
            ("blank line", "甲\r\n\r\n乙"),
            ("wrapped", &"折行😀123 ".repeat(24)),
            (
                "wrapped multiline",
                &format!("{}\r\n第二行", "长行测试 abc123 ".repeat(12)),
            ),
        ] {
            let fixture = format!("左边{sample}右边\0")
                .encode_utf16()
                .collect::<Vec<_>>();
            assert_ne!(SetWindowTextW(edit, fixture.as_ptr()), 0);
            let width = sample.encode_utf16().count()
                - if rich {
                    sample.matches('\n').count()
                } else {
                    0
                };
            SendMessageW(edit, 0xb1, 2, (2 + width) as isize);
            let selection = inspect(parent, edit).unwrap();
            let worker = std::thread::spawn(move || selection.read());
            let deadline = std::time::Instant::now() + std::time::Duration::from_secs(8);
            while !worker.is_finished() {
                assert!(std::time::Instant::now() < deadline);
                let mut msg = zeroed();
                while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                std::thread::sleep(std::time::Duration::from_millis(2));
            }
            assert_eq!(
                worker.join().unwrap().as_deref(),
                Ok(sample),
                "{case} rich={rich}"
            );
            assert_eq!(
                selection.edit_lines().as_deref(),
                Some(sample),
                "{case} rich={rich}"
            );
        }
        SendMessageW(edit, 0xb1, 2, 4);
        assert!(!selected.valid());
        SendMessageW(edit, 0xb1, 0, 0);
        assert!(inspect(parent, edit).is_none());
        reset();
        assert!(current().is_none() && action().is_none());
        SendMessageW(edit, 0xb1, 7, if rich { 12 } else { 13 });
        SetWindowLongW(
            edit,
            GWL_STYLE,
            GetWindowLongW(edit, GWL_STYLE) | ES_PASSWORD,
        );
        assert!(inspect(parent, edit).is_none());
        assert!(selected.recover(("text", -1)).is_err());
        DestroyWindow(parent);
        assert!(!selected.valid());
    }
}
#[test]
fn other_process() {
    let Ok(pair) = std::env::var("FD_TEST_PARENT_EDIT") else {
        return;
    };
    let ids: Vec<usize> = pair.split(',').map(|s| s.parse().unwrap()).collect();
    unsafe {
        let s = inspect(ids[0] as HWND, ids[1] as HWND).unwrap();
        assert_eq!(s.pid as usize, ids[2]);
        let edit = ids[1] as HWND;
        let value = || {
            let mut buf = vec![0u16; 100000];
            let n = SendMessageW(edit, WM_GETTEXT, buf.len(), buf.as_mut_ptr() as isize);
            String::from_utf16(&buf[..n as usize]).unwrap()
        };
        let original = value();
        assert_ne!(s.pid, std::process::id());
        assert!(s.edit_lines().as_deref() == Some("甲😀\r\n乙"));
        assert_eq!(s.read().as_deref(), Ok("甲😀\r\n乙"));
        assert!(s.replace("已变化", "B").is_err());
        assert!(s.replace("甲😀\r\n乙", "").is_err());
        assert_eq!(s.read().as_deref(), Ok("甲😀\r\n乙"));
        if !s.rich {
            SendMessageW(edit, 0xc5, 100, 0);
            assert!(s.replace("甲😀\r\n乙", "译文🚀\n第二行").is_err());
            assert_eq!(value(), original);
            SendMessageW(edit, 0xc5, 100000, 0);
        }
        SendMessageW(edit, 0xcf, 1, 0);
        assert!(s.replace("甲😀\r\n乙", "B").is_err());
        SendMessageW(edit, 0xcf, 0, 0);
        assert_eq!(value(), original);
        s.replace("甲😀\r\n乙", "译文🚀\n第二行").unwrap();
        assert!(s.paste_extent_matches("译文🚀\r\n第二行", false));
        assert!(!s.paste_extent_matches("译文🚀\r\n第二行尾", false));
        if s.rich {
            assert!(s.paste_extent_matches("不同的纯文本备份", true));
            assert!(s.paste_extent_matches("译文🚀\n第二行", false));
            assert!(s.paste_extent_matches("译文🚀\r第二行", false));
        }
        assert_eq!(value(), original.replace("甲😀\r\n乙", "译文🚀\r\n第二行"));
        let changed = inspect(ids[0] as HWND, ids[1] as HWND);
        assert!(changed.is_none());
        assert!(s.replace("甲😀\r\n乙", "C").is_err());
        assert_ne!(SendMessageW(ids[1] as HWND, WM_UNDO, 0, 0), 0);
        assert_eq!(value(), original);
        let root = ids[0] as HWND;
        if !s.rich {
            // The destination can be much larger than the text being pasted.
            SendMessageW(edit, 0xb1, 0, 72000);
            assert!(inspect(root, edit).is_none());
            let large = paste_range(root, edit).expect("keep long paste selection");
            assert_eq!((large.start, large.end), (0, 72000));
            SendMessageW(edit, 0xb1, 12, 72000);
            assert!(large.insert_plain("不应写入", || true).is_err());
            assert_eq!(value(), original);
            SendMessageW(edit, 0xb1, 0, 72000);
            let suffix = &original[72000..];
            let available = suffix.encode_utf16().count() + 2;
            SendMessageW(edit, 0xc5, available, 0);
            assert!(large.check_clipboard_text("🚀a").is_err());
            assert!(large.check_clipboard_text("🚀").is_ok());
            assert!(large.insert_plain("🚀a", || true).is_err());
            assert_eq!(value(), original);
            SendMessageW(edit, 0xc5, 100000, 0);
            large.insert_plain("🚀", || true).unwrap();
            assert_eq!(value(), format!("🚀{suffix}"));
            assert_ne!(SendMessageW(edit, WM_UNDO, 0, 0), 0);
            assert_eq!(value(), original);
        }
        SendMessageW(edit, 0xb1, 0, 0);
        let caret = paste_range(root, edit).unwrap();
        assert!(!caret.paste_extent_matches("原地未动", true));
        assert!(inspect(root, edit).is_none());
        assert!(caret.insert_plain("wrong", || false).is_err());
        SendMessageW(edit, 0xb1, 1, 1);
        assert!(caret.insert_plain("wrong", || true).is_err());
        assert_eq!(value(), original);
        SendMessageW(edit, 0xb1, 0, 0);
        caret.insert_plain("前缀🚀\n", || true).unwrap();
        assert_eq!(value(), format!("前缀🚀\r\n{original}"));
        assert_ne!(SendMessageW(edit, WM_UNDO, 0, 0), 0);
        assert_eq!(value(), original);
        SendMessageW(edit, 0xb1, s.start, s.end as isize);
        paste_range(root, edit)
            .unwrap()
            .insert_plain("新文本", || true)
            .unwrap();
        assert_eq!(value(), original.replace("甲😀\r\n乙", "新文本"));
        assert_ne!(SendMessageW(edit, WM_UNDO, 0, 0), 0);
        assert_eq!(value(), original);
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Selection {
    root: usize,
    edit: usize,
    pid: u32,
    rich: bool,
    document_len: usize,
    start: usize,
    end: usize,
}
#[test]
fn image_paste_evidence() {
    let before = Selection {
        root: 1,
        edit: 2,
        pid: 3,
        rich: true,
        document_len: 18,
        start: 4,
        end: 7,
    };
    let selected = Selection {
        document_len: 16,
        end: 5,
        ..before
    };
    assert!(before.inserted_object(selected));
    assert!(before.inserted_object(Selection {
        start: 5,
        ..selected
    }));
    assert!(!selected.inserted_object(selected));
    for invalid in [
        Selection {
            document_len: 17,
            ..selected
        },
        Selection { pid: 4, ..selected },
        Selection {
            edit: 3,
            ..selected
        },
        Selection {
            root: 4,
            ..selected
        },
        Selection {
            rich: false,
            ..selected
        },
        Selection {
            start: 3,
            ..selected
        },
        Selection { end: 6, ..selected },
    ] {
        assert!(!before.inserted_object(invalid));
    }
}
thread_local! {
    static CURRENT: Cell<Option<Selection>> = const {Cell::new(None)};
}
pub fn clear() {
    CURRENT.set(None);
}
pub fn current() -> Option<Selection> {
    CURRENT.get()
}
pub fn offer(value: Option<Selection>) {
    CURRENT.set(value);
    if value.is_some() {
        PICK.set(6);
    }
}
pub unsafe fn panel_range(root: HWND, field: HWND) -> Option<Selection> {
    inspect_range(root, field, 25, true)
}
#[cfg(test)]
unsafe fn inspect(root: HWND, edit: HWND) -> Option<Selection> {
    inspect_range(root, edit, 25, false)
}
pub unsafe fn paste_range(root: HWND, edit: HWND) -> Option<Selection> {
    // Even format-constrained controls need caret and capacity checks for WM_PASTE.
    if IsWindowUnicode(edit) == 0 {
        return None;
    }
    inspect_range(root, edit, 40, true)
}
unsafe fn inspect_range(
    root: HWND,
    edit: HWND,
    timeout_ms: u32,
    for_paste: bool,
) -> Option<Selection> {
    inspect_once(root, edit, timeout_ms, for_paste, &mut false)
}
unsafe fn inspect_once(
    root: HWND,
    edit: HWND,
    timeout_ms: u32,
    for_paste: bool,
    timed_out: &mut bool,
) -> Option<Selection> {
    use windows_sys::Win32::Foundation::{GetLastError, SetLastError, ERROR_TIMEOUT};
    if edit.is_null()
        || edit == root
        || GetAncestor(edit, GA_ROOT) != root
        || IsWindowVisible(edit) == 0
    {
        return None;
    }
    let mut pid = 0;
    let mut owner = 0;
    if GetWindowThreadProcessId(edit, &mut pid) == 0
        || GetWindowThreadProcessId(root, &mut owner) == 0
        || pid != owner
    {
        return None;
    }
    let mut class = [0u16; 64];
    let n = GetClassNameW(edit, class.as_mut_ptr(), 64) as usize;
    let name = String::from_utf16_lossy(&class[..n]).to_ascii_lowercase();
    if !matches!(
        name.as_str(),
        "edit" | "richedit20w" | "richedit50w" | "richeditd2dpt"
    ) || GetWindowLongW(edit, GWL_STYLE) & ES_PASSWORD != 0
    {
        return None;
    }
    let mut send = |msg, w, l| {
        let timeout_ms = if msg == 0xb0 {
            timeout_ms.min(200)
        } else {
            timeout_ms
        };
        let mut result = 0;
        SetLastError(0);
        if SendMessageTimeoutW(
            edit,
            msg,
            w,
            l,
            SMTO_ABORTIFHUNG | SMTO_BLOCK,
            timeout_ms,
            &mut result,
        ) == 0
        {
            let error = GetLastError();
            *timed_out = error == ERROR_TIMEOUT;
            #[cfg(test)]
            eprintln!("selection probe: message={msg:#x} error={error} deadline={timeout_ms}");
            return None;
        }
        Some(result)
    };
    if send(0xd2, 0, 0)? != 0 {
        return None;
    } // EM_GETPASSWORDCHAR
      // The packed EM_GETSEL result loses offsets past 64K. Windows marshals
      // the two DWORD outputs for this system message across processes.
    let (mut a, mut b) = (0u32, 0u32);
    send(
        0xb0,
        std::ptr::addr_of_mut!(a) as usize,
        std::ptr::addr_of_mut!(b) as isize,
    )?;
    let (start, end) = (a as usize, b as usize);
    // A refresh may preserve both offsets. Track length without fetching
    // any text. RichEdit's paragraph length can differ from its offsets.
    if start > end
        || end > i32::MAX as usize
        || (!for_paste && (start == end || end - start > 65535))
    {
        return None;
    }
    Some(Selection {
        root: root as usize,
        edit: edit as usize,
        pid,
        rich: name != "edit",
        document_len: send(WM_GETTEXTLENGTH, 0, 0)?,
        start,
        end,
    })
}
impl Selection {
    pub fn can_preview(self) -> bool {
        self.start < self.end && self.end - self.start <= 65535
    }
    pub unsafe fn allows_direct_insert(self) -> bool {
        GetWindowLongW(self.edit as HWND, GWL_STYLE) & (ES_NUMBER | ES_UPPERCASE | ES_LOWERCASE)
            == 0
    }

    pub fn is_rich(self) -> bool {
        self.rich
    }

    // WM_GETTEXTLENGTH may include both halves of CRLF. RichEdit offsets and
    // limits count one paragraph mark. Only query the last line near the limit.
    fn fits_units(
        self,
        units: usize,
        mut query: impl FnMut(u32, usize) -> Option<usize>,
    ) -> Option<bool> {
        let limit = query(0xd5, 0)?;
        let length = query(WM_GETTEXTLENGTH, 0)?;
        if length != self.document_len || length < self.end {
            return None;
        }
        let fits = |len: usize| {
            len.checked_sub(self.end - self.start)
                .and_then(|n| n.checked_add(units))
                .is_some_and(|n| n <= limit)
        };
        if fits(length) {
            return Some(true);
        }
        if !self.rich || units > limit {
            return Some(false);
        }
        let last = query(0xba, 0)?.checked_sub(1)?; // EM_GETLINECOUNT
        let start = query(0xbb, last)?; // EM_LINEINDEX
        if start > length {
            return None;
        }
        let end = start.checked_add(query(0xc1, start)?)?; // EM_LINELENGTH
        if end < self.end || end > length || length - end > last {
            return None;
        }
        Some(fits(end))
    }

    pub unsafe fn check_clipboard_text(self, text: &str) -> Result<(), &'static str> {
        let edit = self.edit as HWND;
        if GetWindowLongW(edit, GWL_STYLE) & ES_MULTILINE == 0 && text.contains(['\r', '\n']) {
            return Err("已复制，多行内容未粘贴到单行输入框");
        }
        let query = |msg, w| {
            let mut result = 0usize;
            (SendMessageTimeoutW(
                edit,
                msg,
                w,
                0,
                SMTO_ABORTIFHUNG | SMTO_BLOCK | SMTO_ERRORONEXIT,
                100,
                &mut result,
            ) != 0)
                .then_some(result)
        };
        let mut units = text.encode_utf16().count();
        if self.rich {
            units -= text.matches("\r\n").count();
        }
        if !self
            .fits_units(units, query)
            .ok_or("已复制，未能核实输入框容量")?
        {
            return Err("已复制，超过输入框字数限制，未粘贴");
        }
        Ok(())
    }

    pub unsafe fn image_paste_matches(self) -> bool {
        paste_range(self.root as HWND, self.edit as HWND)
            .is_some_and(|after| self.inserted_object(after))
    }

    // A pasted RichEdit object occupies one position. It can stay selected
    // instead of leaving a collapsed caret. Don't accept an unchanged selection.
    fn inserted_object(self, after: Self) -> bool {
        if !self.rich || self == after {
            return false;
        }
        let Some(document_len) = self
            .document_len
            .checked_sub(self.end - self.start)
            .and_then(|len| len.checked_add(1))
        else {
            return false;
        };
        let end = self.start + 1;
        let selected = Self {
            document_len,
            end,
            ..self
        };
        after == selected
            || after
                == Self {
                    start: end,
                    ..selected
                }
    }

    /// Check the effects of a delivered WM_PASTE without retrieving the document.
    /// RichEdit can choose a different format with different offsets.
    pub unsafe fn paste_extent_matches(self, text: &str, formatted: bool) -> bool {
        let Some(after) = paste_range(self.root as HWND, self.edit as HWND) else {
            return false;
        };
        if self.rich {
            // RichEdit indexes a paragraph break as one unit, even though
            // WM_GETTEXTLENGTH may report CRLF. Never read the document.
            if !after.rich
                || after.pid != self.pid
                || after.start != after.end
                || after.start <= self.start
            {
                return false;
            }
            // HTML/RTF have no fixed correspondence
            // with the fallback Unicode text. Only verify cursor movement.
            if formatted {
                return true;
            }
            let units = text.encode_utf16().count() - text.matches("\r\n").count();
            return after.start - self.start == units;
        }
        let units = text.encode_utf16().count();
        let Some(length) = self
            .document_len
            .checked_sub(self.end - self.start)
            .and_then(|n| n.checked_add(units))
        else {
            return false;
        };
        let Some(caret) = self.start.checked_add(units) else {
            return false;
        };
        after
            == Self {
                document_len: length,
                start: caret,
                end: caret,
                ..self
            }
    }

    pub fn replace(self, original: &str, text: &str) -> Result<(), &'static str> {
        let stale = "原输入框或选区已变化，未替换。请重新选择。";
        if text.trim().is_empty() || text.contains('\0') || text.encode_utf16().count() > 65535 {
            return Err("修改内容为空或过长，未替换。");
        }
        if self.read().map_err(|_| stale)? != original {
            return Err(stale);
        }
        self.insert_plain(text, || true)
    }
    pub fn insert_plain(
        self,
        text: &str,
        ready: impl FnOnce() -> bool,
    ) -> Result<(), &'static str> {
        let stale = "原输入框或选区已变化，未粘贴。";
        if text.is_empty() || text.contains('\0') || text.encode_utf16().count() > 65535 {
            return Err("文字为空或过长，请用回车粘贴。");
        }
        unsafe {
            let h = self.edit as HWND;
            let style = GetWindowLongW(h, GWL_STYLE);
            if style & ES_READONLY != 0
                || !self.allows_direct_insert()
                || !self.range_valid()
                || IsWindowEnabled(h) == 0
                || IsWindowEnabled(self.root as HWND) == 0
            {
                return Err("原输入框不可编辑或已变化，未替换。");
            }
            let text = text.replace("\r\n", "\n").replace('\r', "\n");
            if text.contains('\n') && style & ES_MULTILINE == 0 {
                return Err("单行输入框无法写入多行内容。");
            }
            let text = text.replace('\n', if self.rich { "\r" } else { "\r\n" });
            let wide: Vec<_> = text.encode_utf16().chain([0]).collect();
            let send = |msg, w, l| {
                let mut result = 0;
                (SendMessageTimeoutW(
                    h,
                    msg,
                    w,
                    l,
                    SMTO_ABORTIFHUNG | SMTO_BLOCK,
                    500,
                    &mut result,
                ) != 0)
                    .then_some(result)
            };
            if !self
                .fits_units(wide.len() - 1, |msg, w| send(msg, w, 0))
                .ok_or(stale)?
            {
                return Err("修改后将超过输入框的字数限制，未替换。");
            }
            if !self.range_valid() || !ready() {
                return Err(stale);
            }
            // EM_REPLACESEL, with undo enabled. Never put the text on the clipboard.
            send(0xc2, 1, wide.as_ptr() as isize)
                .ok_or("输入框未及时响应，请检查原文，勿重复提交。")?;
            let (mut a, mut b) = (0u32, 0u32);
            if send(
                0xb0,
                std::ptr::addr_of_mut!(a) as usize,
                std::ptr::addr_of_mut!(b) as isize,
            )
            .is_none()
                || a != b
                || a as usize != self.start + wide.len() - 1
            {
                return Err("可能只写入了部分文字，请先核对，勿重复粘贴。");
            }
            Ok(())
        }
    }
    unsafe fn range_valid(self) -> bool {
        inspect_range(self.root as HWND, self.edit as HWND, 200, true) == Some(self)
    }
    unsafe fn valid(self) -> bool {
        self.valid_with_retry(200)
    }
    unsafe fn valid_with_retry(self, retry_ms: u32) -> bool {
        // Only the explicit preview worker waits for a busy editor. Keep
        // password, process, control and selection checks on both sides.
        let (root, edit) = (self.root as HWND, self.edit as HWND);
        let mut timed_out = false;
        let first = inspect_once(root, edit, 200, false, &mut timed_out);
        if !timed_out {
            return first == Some(self);
        }
        // A busy editor may answer the password probe and then stall on
        // EM_GETSEL. Retry only timeouts, restarting every identity check.
        // Keep the short path for ordinary revalidation and never retry writes.
        let started = std::time::Instant::now();
        let attempts = if retry_ms > 200 { 3 } else { 1 };
        for _ in 0..attempts {
            let remaining = u128::from(retry_ms).saturating_sub(started.elapsed().as_millis());
            if remaining == 0 {
                break;
            }
            timed_out = false;
            let next = inspect_once(root, edit, remaining as u32, false, &mut timed_out);
            if !timed_out {
                return next == Some(self);
            }
        }
        false
    }
    unsafe fn selected_text(self) -> Result<String, (&'static str, i32)> {
        // Keep diagnostics independent of the selection contents and window title.
        let stage = |name: &'static str| move |err: windows::core::Error| (name, err.code().0);
        if !self.valid_with_retry(650) {
            return Err(("initial check", 0));
        }
        let api: IUIAutomation =
            CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).map_err(stage("UIA"))?;
        let node = api
            .ElementFromHandle(windows::Win32::Foundation::HWND(self.edit as _))
            .map_err(stage("element"))?;
        if node
            .CurrentIsPassword()
            .map_err(stage("password flag"))?
            .as_bool()
            || node.CurrentProcessId().map_err(stage("process"))? as u32 != self.pid
        {
            return Err(("protected or changed", 0));
        }
        let pattern: IUIAutomationTextPattern = node
            .GetCurrentPatternAs(UIA_TextPatternId)
            .map_err(stage("pattern"))?;
        let ranges = pattern.GetSelection().map_err(stage("selection"))?;
        if ranges.Length().map_err(stage("count"))? != 1 {
            return Err(("range count", 0));
        }
        let range = ranges.GetElement(0).map_err(stage("range"))?;
        let text = String::from_utf16(range.GetText(65536).map_err(stage("text"))?.as_wide())
            .map_err(|_| ("unicode", 0))?;
        self.provider_text(text)
    }
    unsafe fn provider_text(self, text: String) -> Result<String, (&'static str, i32)> {
        if text.is_empty() && self.start < self.end {
            return Err(("empty response", 0));
        }
        self.checked(text).ok_or(("final check", 0))
    }
    unsafe fn retry_empty(
        self,
        mut request: impl FnMut() -> Result<String, (&'static str, i32)>,
    ) -> Result<String, (&'static str, i32)> {
        match request() {
            Err(("empty response", 0)) => {
                // Reacquire the provider, password flag and selection once. Never
                // interpret a permission error or a changed range as empty text.
                std::thread::sleep(std::time::Duration::from_millis(30));
                if !self.valid() {
                    return Err(("final check", 0));
                }
                request()
            }
            result => result,
        }
    }
    unsafe fn checked(self, text: String) -> Option<String> {
        let text = if self.rich {
            text.replace("\r\n", "\r").replace('\n', "\r")
        } else {
            text
        };
        let expected = self.end - self.start;
        if text.trim().is_empty() || text.contains('\0') {
            #[cfg(test)]
            eprintln!("selection check: blank or NUL");
            return None;
        }
        if text.encode_utf16().count() != expected {
            #[cfg(test)]
            eprintln!("selection check: UTF-16 length mismatch");
            return None;
        }
        if !self.valid() {
            #[cfg(test)]
            eprintln!("selection check: invalidated range");
            return None;
        }
        Some(if self.rich {
            text.replace('\r', "\r\n")
        } else {
            text
        })
    }
    // Legacy EDIT providers can lack TextPattern. Read only intersecting
    // lines, slice in UTF-16 before conversion and never request WM_GETTEXT.
    unsafe fn edit_lines(self) -> Option<String> {
        let h = self.edit as HWND;
        if !self.valid() {
            return None;
        }
        let started = std::time::Instant::now();
        let send = |msg, w, l| {
            let mut out = 0;
            (started.elapsed().as_millis() < 900
                && SendMessageTimeoutW(h, msg, w, l, SMTO_ABORTIFHUNG | SMTO_BLOCK, 100, &mut out)
                    != 0
                && out <= i32::MAX as usize)
                .then_some(out)
        };
        let (start, end) = (self.start, self.end);
        let first = send(0xc9, start, 0)?; // EM_LINEFROMCHAR
        let last = send(0xc9, end - 1, 0)?;
        if last < first || last - first > 1024 {
            return None;
        }
        let mut selected = Vec::with_capacity(end - start);
        let mut cursor = start;
        let mut buf = vec![0u16; 65535];
        for line in first..=last {
            let base = send(0xbb, line, 0)?; // EM_LINEINDEX
            if base > cursor {
                return None;
            }
            let count = (end - base).min(buf.len());
            if count == 0 {
                return None;
            }
            buf[0] = count as u16;
            let copied = send(0xc4, line, buf.as_mut_ptr() as isize)?; // EM_GETLINE
            if copied > count || base + copied < cursor {
                return None;
            }
            selected.extend_from_slice(&buf[cursor - base..copied]);
            cursor = base + copied;
            if cursor < end {
                let next = send(0xbb, line + 1, 0)?;
                if self.rich && next == cursor + 1 && next <= end {
                    selected.push(13);
                    cursor = next;
                } else if !self.rich && next == cursor + 2 && next <= end {
                    selected.extend_from_slice(&[13, 10]);
                    cursor = next;
                } else if next != cursor {
                    return None;
                }
            }
        }
        if cursor != end || !self.valid() {
            return None;
        }
        let result = String::from_utf16(&selected).ok()?;
        self.checked(result)
    }
    unsafe fn recover(self, (stage, code): (&'static str, i32)) -> Result<String, &'static str> {
        #[cfg(test)]
        eprintln!("selection: {stage} {code:#x}");
        // A denied automation request must never trigger a second read.
        if code == 0x80070005u32 as i32 || stage == "protected or changed" {
            return Err("控件受保护、权限不足或窗口已变化，已停止收藏。");
        }
        match stage {
            // Only reached after the UIA password and process checks, and
            // edit_lines revalidates the same offsets before and after reading.
            "pattern" | "text" => self
                .edit_lines()
                .ok_or("无法核对选中文字。请重新选择，或复制后收藏。"),
            "initial check" | "final check" => {
                Err("选区已变化或编辑器未响应。请重新选择文字再收藏。")
            }
            "range count" => Err("请只选择一段连续文字再收藏。"),
            "empty response" => {
                Err("编辑器两次返回空内容，未收藏。请复制选中文字后按 Ctrl+Alt+N。")
            }
            "password flag" | "process" | "element" => Err("无法确认原输入框的状态，已停止收藏。"),
            _ => Err("无法读取选中文字。请复制后按 Ctrl+Alt+N 收藏。"),
        }
    }
    pub fn read(self) -> Result<String, &'static str> {
        unsafe {
            let init = CoInitializeEx(None, COINIT_MULTITHREADED);
            if init.is_err() {
                #[cfg(test)]
                eprintln!("selection: COM {:#x}", init.0);
                return Err("文字读取服务未能启动，请稍后再试。");
            }
            let result = self.retry_empty(|| self.selected_text());
            CoUninitialize();
            result.or_else(|failure| self.recover(failure))
        }
    }
}
