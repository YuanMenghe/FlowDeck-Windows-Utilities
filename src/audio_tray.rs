use super::*;
use std::{
    io::{Read, Write},
    os::windows::process::CommandExt,
    process::{Child, Command, Stdio},
};
const CLICK: u32 = WM_APP + 942;
const POLL: usize = 0xfe72;
#[cfg(any(feature = "slint-ui", feature = "d2d"))]
pub(super) unsafe fn choose_directory(h: HWND) {
    let owner = h as usize;
    std::thread::spawn(move || unsafe {
        use windows::Win32::System::Com::*;
        let result = CoInitializeEx(None, COINIT_APARTMENTTHREADED)
            .ok()
            .and_then(|_| {
                let r = pick_directory();
                CoUninitialize();
                r
            });
        if result.is_err() {
            MessageBoxW(
                owner as _,
                windows_sys::w!("无法保存录音目录设置。"),
                windows_sys::w!("FlowDeck"),
                MB_OK | MB_ICONWARNING,
            );
        }
    });
}
#[cfg(not(any(feature = "slint-ui", feature = "d2d")))]
pub(super) unsafe fn choose_directory(_: HWND) {
    notes::launch("audio_directory", None)
}
#[cfg(any(feature = "slint-ui", feature = "d2d"))]
unsafe fn pick_directory() -> windows::core::Result<()> {
    use std::{fs, path::PathBuf};
    use windows::{
        core::{w, HSTRING},
        Win32::{System::Com::*, UI::Shell::*},
    };
    let config =
        PathBuf::from(std::env::var_os("LOCALAPPDATA").ok_or(windows::Win32::Foundation::E_FAIL)?)
            .join("FlowDeck");
    let file = config.join("audio-directory.txt");
    let picker: IFileOpenDialog = CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER)?;
    picker.SetOptions(
        FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_DONTADDTORECENT,
    )?;
    picker.SetTitle(w!("FlowDeck · 录音保存位置（下次录音生效）"))?;
    if let Ok(path) = fs::read_to_string(&file) {
        if let Ok(folder) =
            SHCreateItemFromParsingName::<_, _, IShellItem>(&HSTRING::from(path.trim()), None)
        {
            let _ = picker.SetFolder(&folder);
        }
    }
    if let Err(e) = picker.Show(None) {
        if e.code().0 as u32 == 0x800704c7 {
            return Ok(());
        }
        return Err(e);
    }
    let item = picker.GetResult()?.GetDisplayName(SIGDN_FILESYSPATH)?;
    let path = item.to_string();
    CoTaskMemFree(Some(item.0.cast()));
    let path = path?;
    fs::create_dir_all(&config)?;
    let pending = config.join(format!(
        "audio-{}-{}.tmp",
        std::process::id(),
        windows_sys::Win32::System::Threading::GetCurrentThreadId()
    ));
    let mut fd = fs::File::create_new(&pending)?;
    let result = fd.write_all(path.as_bytes()).and_then(|_| fd.sync_all());
    drop(fd);
    if let Err(e) = result.and_then(|_| fs::rename(&pending, file)) {
        let _ = fs::remove_file(pending);
        return Err(e.into());
    }
    Ok(())
}
thread_local! {static JOB:std::cell::RefCell<Option<Child>>=const{std::cell::RefCell::new(None)};}

unsafe fn indicator(h: HWND, op: u32) -> bool {
    let mut d: NOTIFYICONDATAW = zeroed();
    d.cbSize = size_of::<NOTIFYICONDATAW>() as u32;
    d.uID = 2;
    d.hWnd = h;
    d.uFlags = NIF_ICON | NIF_TIP | NIF_MESSAGE;
    d.uCallbackMessage = CLICK;
    let saving = JOB.with_borrow(|j| j.as_ref().is_some_and(|child| child.stdin.is_none()));
    if op == NIM_MODIFY {
        d.uFlags = NIF_TIP;
    }
    if op != NIM_DELETE {
        let tip = if saving {
            "FlowDeck · 正在保存录音"
        } else {
            "FlowDeck · 录音中 · 点击停止并保存"
        };
        for (a, b) in d.szTip.iter_mut().zip(tip.encode_utf16()) {
            *a = b;
        }
    }
    if op == NIM_ADD {
        let mut pixels = vec![0u8; 32 * 32 * 4];
        for (i, p) in pixels.chunks_exact_mut(4).enumerate() {
            let x = (i % 32) as i32 - 16;
            let y = (i / 32) as i32 - 16;
            if x * x + y * y <= 225 {
                p.copy_from_slice(if x.abs() <= 5 && y.abs() <= 5 {
                    &[255, 255, 255, 255]
                } else {
                    &[84, 72, 235, 255]
                });
            }
        }
        let Ok(png) = crate::export::png(32, 32, &pixels) else {
            return false;
        };
        let n = GetSystemMetrics(SM_CXSMICON);
        d.hIcon = CreateIconFromResourceEx(
            png.as_ptr(),
            png.len() as u32,
            1,
            0x30000,
            n,
            n,
            LR_DEFAULTCOLOR,
        );
        if d.hIcon.is_null() {
            return false;
        }
    }
    #[cfg(test)]
    let ok = if tests::ISOLATED.get() {
        let tip = d.szTip;
        let len = tip.iter().position(|&i| i == 0).unwrap_or(tip.len());
        tests::ICONS
            .with_borrow_mut(|events| events.push((op, String::from_utf16_lossy(&tip[..len]))));
        true
    } else {
        notify_icon(op, &mut d)
    };
    #[cfg(not(test))]
    let ok = notify_icon(op, &mut d);
    if !d.hIcon.is_null() {
        DestroyIcon(d.hIcon);
    }
    ok
}
pub(super) fn active() -> bool {
    JOB.with_borrow(|j| j.is_some())
}
fn stop() -> bool {
    JOB.with_borrow_mut(|job| {
        job.as_mut()
            .is_some_and(|child| child.stdin.take().is_some())
    })
}
unsafe fn save(h: HWND) {
    if stop() {
        indicator(h, NIM_MODIFY);
    }
}
pub(super) unsafe fn restore(h: HWND) -> bool {
    !JOB.with_borrow(|j| j.is_some()) || indicator(h, NIM_MODIFY) || indicator(h, NIM_ADD)
}
pub(super) unsafe fn toggle(h: HWND) {
    if JOB.with_borrow(|j| j.is_some()) {
        save(h);
        return;
    }
    let Ok(exe) = std::env::current_exe() else {
        return;
    };
    let dir = exe.parent().unwrap();
    let helper = dir.join("tools/flowdeck-audio.exe");
    if !helper.is_file() {
        resident::paste_notice(h, "录音组件缺失，请检查更新包。");
        return;
    }
    if !indicator(h, NIM_ADD) || SetTimer(h, POLL, 350, None) == 0 {
        indicator(h, NIM_DELETE);
        resident::paste_notice(h, "无法显示录音标识，未开始录音。");
        return;
    }
    let mode = "--quick";
    #[cfg(test)]
    let mode = if tests::ISOLATED.get() {
        "--synthetic-tray"
    } else {
        mode
    };
    let mut command = Command::new(helper);
    command
        .current_dir(dir)
        .arg(mode)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(0x08000000);
    #[cfg(test)]
    if tests::ISOLATED.get() {
        let log = std::fs::File::create(dir.join("silent-worker.stderr"))
            .expect("create isolated recorder log");
        command.stderr(log);
    }
    match command.spawn() {
        Ok(mut c) => {
            if c.stdin
                .as_mut()
                .is_none_or(|pipe| pipe.write_all(&[1]).is_err())
            {
                let _ = c.kill();
                let _ = c.wait();
                shutdown(h);
                resident::paste_notice(h, "录音组件未能启动。");
                return;
            }
            JOB.replace(Some(c));
        }
        Err(_) => {
            shutdown(h);
            resident::paste_notice(h, "无法启动录音组件。");
        }
    }
}
pub(super) unsafe fn handle(h: HWND, msg: u32, w: usize, l: isize) -> bool {
    if msg == CLICK {
        if let Some(gesture) = tray_gesture(2, w, l) {
            if gesture == TrayGesture::Activate {
                save(h);
            }
            return true;
        }
    }
    if msg != WM_TIMER || w != POLL {
        return false;
    }
    if let Some(status) = JOB.with_borrow_mut(|j| j.as_mut()?.try_wait().ok().flatten()) {
        let session = JOB.with_borrow_mut(|j| {
            let output = j.as_mut()?.stdout.take()?;
            let mut name = String::new();
            output.take(65).read_to_string(&mut name).ok()?;
            valid_session_name(name.trim()).then(|| name.trim().to_owned())
        });
        shutdown(h);
        #[cfg(test)]
        if tests::ISOLATED.get() {
            tests::SESSION.set(session);
            tests::EXIT.set(status.code());
            return true;
        }
        resident::paste_notice(
            h,
            match (status.code(), session.is_some()) {
                (Some(0), true) => language::text("已保存", "Recording saved"),
                (Some(2), true) => language::text(
                    "已保存，请查看音轨说明",
                    "Recording saved. See track notes.",
                ),
                (Some(3), true) => {
                    language::text("已保存为分轨 WAV", "Recording saved as separate WAV files")
                }
                _ => language::text(
                    "录音未完成，请检查音源和保存目录。",
                    "Recording incomplete. Check audio sources and the save folder.",
                ),
            },
        );
    }
    true
}

fn valid_session_name(name: &str) -> bool {
    let bytes = name.as_bytes();
    bytes.len() == 24
        && bytes[8] == b'-'
        && bytes[15] == b'-'
        && bytes[..8].iter().all(u8::is_ascii_digit)
        && bytes[9..15].iter().all(u8::is_ascii_digit)
        && bytes[16..]
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || *b == b'_')
}
pub(super) unsafe fn shutdown(h: HWND) {
    stop();
    JOB.take();
    KillTimer(h, POLL);
    indicator(h, NIM_DELETE);
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};
    thread_local! {
        pub(super) static ISOLATED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
        pub(super) static ICONS: std::cell::RefCell<Vec<(u32,String)>> = const { std::cell::RefCell::new(Vec::new()) };
        pub(super) static EXIT: std::cell::Cell<Option<i32>> = const { std::cell::Cell::new(None) };
        pub(super) static SESSION: std::cell::RefCell<Option<String>> = const { std::cell::RefCell::new(None) };
    }

    #[test]
    #[ignore = "run from verify_personal_audio.py with an isolated packaged runtime"]
    fn isolated_tray_capture() {
        use std::ffi::c_void;
        type Desktop = *mut c_void;
        #[link(name = "user32")]
        extern "system" {
            fn CreateDesktopW(
                name: *const u16,
                device: *const u16,
                mode: Desktop,
                flags: u32,
                mask: u32,
                sa: Desktop,
            ) -> Desktop;
            fn SetThreadDesktop(desktop: Desktop) -> i32;
            fn GetThreadDesktop(thread: u32) -> Desktop;
            fn CloseDesktop(desktop: Desktop) -> i32;
        }
        let root = std::env::current_dir().unwrap();
        assert_eq!(root, std::env::current_exe().unwrap().parent().unwrap());
        assert_eq!(
            root,
            std::path::PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap())
        );
        assert!(root.join("native-test.marker").is_file() && !root.join("ready").exists());
        unsafe {
            let old = GetThreadDesktop(windows_sys::Win32::System::Threading::GetCurrentThreadId());
            let name: Vec<u16> = format!("FlowDeckAudio-{}\0", std::process::id())
                .encode_utf16()
                .collect();
            let desktop = CreateDesktopW(
                name.as_ptr(),
                std::ptr::null(),
                null_mut(),
                0,
                0x000F01FF,
                null_mut(),
            );
            assert!(!desktop.is_null() && desktop != old);
            assert_ne!(SetThreadDesktop(desktop), 0);
            ISOLATED.set(true);
            let h = CreateWindowExW(
                0,
                windows_sys::w!("STATIC"),
                null_mut(),
                WS_POPUP,
                0,
                0,
                1,
                1,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null_mut()),
                null_mut(),
            );
            assert!(!h.is_null());
            let original = SetWindowLongPtrW(h, GWLP_WNDPROC, crate::proc as *const () as isize);
            assert_ne!(original, 0);
            toggle(h);
            let deadline = Instant::now() + Duration::from_secs(30);
            while !root.join("ready").exists() {
                JOB.with_borrow_mut(|job| {
                    let child = job.as_mut().expect("isolated recorder did not start");
                    if let Some(status) = child.try_wait().expect("poll isolated recorder") {
                        panic!("isolated recorder exited before it was ready: {status}");
                    }
                });
                assert!(
                    Instant::now() < deadline,
                    "timed out waiting for recorder readiness"
                );
                std::thread::sleep(Duration::from_millis(25));
            }
            SendMessageW(h, CLICK, 2, WM_RBUTTONUP as isize);
            std::thread::sleep(Duration::from_millis(500));
            assert!(JOB.with_borrow(|j| j.as_ref().unwrap().stdin.is_some()));
            for _ in 0..2 {
                SendMessageW(h, CLICK, 2, WM_LBUTTONUP as isize);
            }
            assert!(JOB.with_borrow(|j| j.as_ref().unwrap().stdin.is_none()));
            let deadline = Instant::now() + Duration::from_secs(6);
            while JOB.with_borrow(|j| j.is_some()) {
                assert!(
                    Instant::now() < deadline,
                    "timed out waiting for WAV finalization"
                );
                let mut msg: MSG = zeroed();
                if PeekMessageW(&mut msg, h, WM_TIMER, WM_TIMER, PM_REMOVE) != 0 {
                    DispatchMessageW(&msg);
                } else {
                    std::thread::sleep(Duration::from_millis(10));
                }
            }
            // The silent fixture deliberately exercises the separate-WAV fallback.
            assert_eq!(EXIT.get(), Some(3));
            let saved = SESSION
                .take()
                .expect("worker returned the recording session");
            assert!(root
                .join("FlowDeck/Recordings")
                .join(saved)
                .join("录音说明.txt")
                .is_file());
            assert_eq!(
                ICONS.take(),
                vec![
                    (NIM_ADD, "FlowDeck · 录音中 · 点击停止并保存".into()),
                    (NIM_MODIFY, "FlowDeck · 正在保存录音".into()),
                    (NIM_DELETE, String::new())
                ]
            );
            SetWindowLongPtrW(h, GWLP_WNDPROC, original);
            DestroyWindow(h);
            assert_ne!(SetThreadDesktop(old), 0);
            assert_ne!(CloseDesktop(desktop), 0);
        }
    }

    #[test]
    #[ignore = "stdin-only child of the tray dispatch test"]
    fn stop_receiver() {
        use std::io::Read;
        assert_eq!(std::env::var("FLOWDECK_PIPE_TEST").as_deref(), Ok("1"));
        let mut data = Vec::new();
        std::io::stdin().read_to_end(&mut data).unwrap();
        assert!(data.is_empty());
    }

    #[test]
    fn tray_click_closes_only_the_recording_pipe() {
        unsafe {
            let h = CreateWindowExW(
                0,
                windows_sys::w!("STATIC"),
                null_mut(),
                WS_POPUP,
                0,
                0,
                1,
                1,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null_mut()),
                null_mut(),
            );
            assert!(!h.is_null());
            let old = SetWindowLongPtrW(h, GWLP_WNDPROC, crate::proc as *const () as isize);
            assert_ne!(old, 0);
            for click in [true, false] {
                let child = Command::new(std::env::current_exe().unwrap())
                    .args(["--exact", "audio_tray::tests::stop_receiver", "--ignored"])
                    .env("FLOWDECK_PIPE_TEST", "1")
                    .stdin(Stdio::piped())
                    .stdout(Stdio::null())
                    .creation_flags(0x08000000)
                    .spawn()
                    .unwrap();
                assert!(JOB.replace(Some(child)).is_none());
                assert!(!handle(h, CLICK, 1, WM_LBUTTONUP as isize));
                for message in [WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_RBUTTONUP] {
                    SendMessageW(h, CLICK, 2, message as isize);
                    assert!(JOB.with_borrow(|j| j.as_ref().unwrap().stdin.is_some()));
                }
                if click {
                    SendMessageW(h, CLICK, 0, ((2 << 16) | WM_LBUTTONUP) as isize);
                    assert!(JOB.with_borrow(|j| j.as_ref().unwrap().stdin.is_some()));
                    SendMessageW(h, CLICK, 0, ((2 << 16) | NIN_SELECT) as isize);
                    SendMessageW(h, CLICK, 0, ((2 << 16) | NIN_SELECT) as isize);
                } else {
                    toggle(h);
                }
                let mut child = JOB.take().unwrap();
                assert!(child.stdin.is_none());
                let deadline = Instant::now() + Duration::from_secs(8);
                while child.try_wait().unwrap().is_none() && Instant::now() < deadline {
                    std::thread::sleep(Duration::from_millis(10));
                }
                if child.try_wait().unwrap().is_none() {
                    let _ = child.kill();
                }
                assert!(child.wait().unwrap().success());
            }
            SetWindowLongPtrW(h, GWLP_WNDPROC, old);
            DestroyWindow(h);
        }
    }
}
