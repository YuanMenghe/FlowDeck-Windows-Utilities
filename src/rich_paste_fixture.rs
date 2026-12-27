//! The default test substitutes synthetic content at the receiver. Only the
//! separately gated manual test below writes the Windows clipboard.
use super::*;
use std::io::{BufRead, Write};
use std::process::{Command, Stdio};

const CHILD: &str = "FD_RICH_PASTE_CHILD";
const FINISH: u32 = WM_APP + 89;
const TABLE: &str = "甲\t\t丙\r\n🚀\t3.20\t乙";
fn image_only() -> bool {
    matches!(
        std::env::var("FD_CLIPBOARD_CASE").as_deref(),
        Ok("image" | "fixture")
    )
}

// Exercise both ways RichEdit can represent a freshly inserted object,
// without touching the clipboard or supplying a pointer across processes.
unsafe extern "system" fn insert_object(
    h: HWND,
    msg: u32,
    w: usize,
    l: isize,
    _: usize,
    _: usize,
) -> isize {
    if msg != WM_PASTE {
        return DefSubclassProc(h, msg, w, l);
    }
    let image = Content::Image {
        width: 3840,
        height: 2160,
        bgra: [36, 120, 230, 255].repeat(3840 * 2160),
    };
    let Some(mut rtf) = crate::clipio::rich_picture(&image) else {
        return 0;
    };
    rtf.push(0);
    let options = [2u32, 0];
    SendMessageW(
        h,
        WM_USER + 97,
        options.as_ptr() as usize,
        rtf.as_ptr() as isize,
    );
    SendMessageW(h, 0xb1, 0, 1);
    0
}
const RTF: &[u8] = b"{\\rtf1\\ansi\\uc1 {\\b Bold} text \\u20013?\\u25991?}\0";

unsafe extern "system" fn receive(
    h: HWND,
    msg: u32,
    w: usize,
    l: isize,
    _: usize,
    data: usize,
) -> isize {
    if msg != WM_PASTE {
        return DefSubclassProc(h, msg, w, l);
    }
    let hits = &*(data as *const Cell<u32>);
    hits.set(hits.get() + 1);
    match hits.get() {
        1 => {
            let options = [2u32, 0]; // EM_SETTEXTEX, ST_SELECTION
            SendMessageW(
                h,
                WM_USER + 97,
                options.as_ptr() as usize,
                RTF.as_ptr() as isize,
            );
        }
        2 => {
            SendMessageW(h, 0xc2, 1, windows_sys::w!("甲🚀\r乙") as isize);
        }
        _ => {} // Deliberately decline a paste after delivery.
    }
    0
}

unsafe fn receiver(native: bool) {
    #[link(name = "ole32")]
    extern "system" {
        fn OleInitialize(reserved: *mut std::ffi::c_void) -> i32;
        fn OleUninitialize();
    }
    if native {
        assert!(OleInitialize(null_mut()) >= 0);
    }
    use windows_sys::Win32::System::LibraryLoader::{LoadLibraryExW, LOAD_LIBRARY_SEARCH_SYSTEM32};
    assert!(!LoadLibraryExW(
        windows_sys::w!("Msftedit.dll"),
        null_mut(),
        LOAD_LIBRARY_SEARCH_SYSTEM32
    )
    .is_null());
    let root = CreateWindowExW(
        WS_EX_NOACTIVATE,
        windows_sys::w!("STATIC"),
        null(),
        WS_POPUP,
        -30000,
        -30000,
        480,
        160,
        null_mut(),
        null_mut(),
        null_mut(),
        null(),
    );
    let edit = CreateWindowExW(
        0,
        windows_sys::w!("RICHEDIT50W"),
        windows_sys::w!("aXXz"),
        WS_CHILD | WS_VISIBLE | ES_MULTILINE as u32,
        0,
        0,
        460,
        140,
        root,
        null_mut(),
        null_mut(),
        null(),
    );
    assert!(!root.is_null() && !edit.is_null());
    let hits = Cell::new(0u32);
    let mut fields = vec![edit];
    if native {
        for class in [windows_sys::w!("EDIT"), windows_sys::w!("RICHEDIT50W")] {
            let h = CreateWindowExW(
                0,
                class,
                null(),
                WS_CHILD | WS_VISIBLE | ES_MULTILINE as u32,
                0,
                0,
                460,
                140,
                root,
                null_mut(),
                null_mut(),
                null(),
            );
            assert!(!h.is_null());
            fields.push(h);
        }
        if std::env::var("FD_CLIPBOARD_CASE").as_deref() == Ok("fixture") {
            assert_ne!(SetWindowSubclass(fields[2], Some(insert_object), 1, 0), 0);
        }
    } else {
        assert_ne!(
            SetWindowSubclass(edit, Some(receive), 1, &hits as *const _ as usize),
            0
        );
    }
    ShowWindow(root, SW_SHOWNOACTIVATE);
    SendMessageW(edit, 0xb1, 1, 3);
    println!(
        "\nRICH {} {}",
        root as usize,
        fields
            .iter()
            .map(|h| (*h as usize).to_string())
            .collect::<Vec<_>>()
            .join(" ")
    );
    std::io::stdout().flush().unwrap();
    let until = std::time::Instant::now() + std::time::Duration::from_secs(15);
    let mut msg = zeroed();
    'pump: loop {
        while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
            if msg.hwnd == root && msg.message == FINISH {
                break 'pump;
            }
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        assert!(std::time::Instant::now() < until);
        std::thread::sleep(std::time::Duration::from_millis(1));
    }
    let text = |field| {
        let mut buf = [0u16; 64];
        let n = GetWindowTextW(field, buf.as_mut_ptr(), 64);
        String::from_utf16(&buf[..n as usize]).unwrap()
    };
    if native {
        // Do not log any text received from the desktop.
        if !image_only() {
            println!("TABLE_MATCH {}", text(fields[1]) == TABLE);
        }
        let mut raw = [0u16; 8];
        #[repr(C)]
        struct GetText {
            bytes: u32,
            flags: u32,
            codepage: u32,
            default_char: usize,
            used_default: usize,
        }
        let query = GetText {
            bytes: 16,
            flags: 4,
            codepage: 1200,
            default_char: 0,
            used_default: 0,
        };
        let count = SendMessageW(
            fields[2],
            WM_USER + 94,
            &query as *const _ as usize,
            raw.as_mut_ptr() as isize,
        );
        println!("IMAGE_OBJECT {}", count == 1 && raw[0] == 0xfffc);
        if image_only() {
            DestroyWindow(root);
            OleUninitialize();
            return;
        }
        assert!(text(fields[1]) == TABLE);
    } else {
        assert_eq!(hits.get(), 3);
        assert_eq!(text(edit), "aBold text 中文甲🚀\r\n乙z");
        assert_ne!(SendMessageW(edit, WM_UNDO, 0, 0), 0);
    }
    assert!(text(edit) == "aBold text 中文z");
    for (index, bold) in [(1, 1), (6, 0), (11, 0)] {
        SendMessageW(edit, 0xb1, index, index as isize + 1);
        let mut cf = [0u32; 23];
        cf[0] = 92;
        SendMessageW(edit, WM_USER + 58, 1, cf.as_mut_ptr() as isize);
        assert_eq!(cf[1] & 1, 1);
        assert_eq!(cf[2] & 1, bold);
    }
    DestroyWindow(root);
    if native {
        OleUninitialize();
        println!("RICH_MATCH true");
    }
}

#[test]
fn cross_process_rich_paste() {
    if std::env::var_os(CHILD).is_some() {
        unsafe { receiver(false) };
        return;
    }
    let mut child = Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            "history::rich_paste_fixture::cross_process_rich_paste",
            "--nocapture",
        ])
        .env(CHILD, "1")
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let line = std::io::BufReader::new(child.stdout.as_mut().unwrap())
        .lines()
        .map(Result::unwrap)
        .find(|s| s.starts_with("RICH "))
        .unwrap();
    let mut ids = line
        .split_whitespace()
        .skip(1)
        .map(|n| n.parse::<usize>().unwrap() as HWND);
    let (root, field) = (ids.next().unwrap(), ids.next().unwrap());
    unsafe {
        assert!(same_target(null_mut(), root, child.id()));
        // Four UTF-16 units in aXXz, two selected. One emoji plus a
        // paragraph break fits; adding one more character must not dispatch.
        let selected = suggest::text::paste_range(root, field).unwrap();
        let old_limit = SendMessageW(field, 0xd5, 0, 0);
        SendMessageW(field, 0xc5, 5, 0);
        assert_eq!(SendMessageW(field, 0xd5, 0, 0), 5);
        assert!(selected.check_clipboard_text("🚀\r\n").is_ok());
        let attempted = Cell::new(false);
        let denied = checked_native_paste(
            field,
            Some(selected),
            &Content::Text("🚀\r\n甲".into()),
            false,
            || {
                attempted.set(true);
                false
            },
        );
        SendMessageW(field, 0xc5, old_limit as usize, 0);
        assert_eq!(denied, Err("已复制，超过输入框字数限制，未粘贴"));
        assert!(!attempted.get());
        assert_eq!(suggest::text::paste_range(root, field), Some(selected));
        for (value, formatted, accepted) in [
            ("Bold text 中文", true, true),
            ("甲🚀\r\n乙", false, true),
            ("不插入", true, false),
        ] {
            let before = suggest::text::paste_range(root, field).unwrap();
            let result = checked_native_paste(
                field,
                Some(before),
                &Content::Text(value.into()),
                formatted,
                || {
                    same_target(null_mut(), root, child.id())
                        && range_unchanged(root, field, Some(before))
                },
            );
            assert_eq!(result, Ok(Some(accepted)));
        }
        assert_ne!(PostMessageW(root, FINISH, 0, 0), 0);
    }
    assert!(child.wait_with_output().unwrap().status.success());
}

#[test]
#[ignore = "manual only: overwrites the system clipboard, including history"]
fn live_clipboard_paste() {
    run_clipboard(false);
}

#[test]
fn selected_image_paste() {
    run_clipboard(true);
}

fn run_clipboard(fixture: bool) {
    use crate::store::rich::Formats;
    if std::env::var_os(CHILD).is_some() {
        unsafe { receiver(true) };
        return;
    }
    let live = !fixture && std::env::var("FD_CLIPBOARD_ONCE").as_deref() == Ok("overwrite");
    let mut child = Command::new(std::env::current_exe().unwrap())
        .args([
            "--ignored",
            "--exact",
            "history::rich_paste_fixture::live_clipboard_paste",
            "--nocapture",
        ])
        .env(CHILD, "1")
        .env_remove("FD_CLIPBOARD_ONCE")
        .env(
            "FD_CLIPBOARD_CASE",
            if fixture {
                "fixture"
            } else if image_only() {
                "image"
            } else {
                "all"
            },
        )
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut lines = std::io::BufReader::new(child.stdout.take().unwrap())
        .lines()
        .map(Result::unwrap);
    let line = lines.find(|s| s.starts_with("RICH ")).unwrap();
    let ids: Vec<_> = line
        .split_whitespace()
        .skip(1)
        .map(|s| s.parse::<usize>().unwrap() as HWND)
        .collect();
    assert_eq!(ids.len(), 4);
    let root = ids[0];
    unsafe {
        let owner = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            1,
            1,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!owner.is_null());
        let mut seq = GetClipboardSequenceNumber();
        let mut results = Vec::new();
        for (field, item, formats) in [
            (
                ids[1],
                Content::Text("Bold text 中文".into()),
                Formats {
                    html: vec![],
                    rtf: RTF[..RTF.len() - 1].to_vec(),
                },
            ),
            (ids[2], Content::Text(TABLE.into()), Formats::default()),
            (
                ids[3],
                Content::Image {
                    width: 20,
                    height: 12,
                    bgra: [36, 120, 230, 255].repeat(240),
                },
                Formats::default(),
            ),
        ] {
            if (fixture || image_only()) && field != ids[3] {
                continue;
            }
            let valid = || {
                same_target(null_mut(), root, child.id())
                    && same_target(null_mut(), field, child.id())
                    && GetParent(field) == root
            };
            assert!(valid());
            let range = suggest::text::paste_range(root, field).unwrap();
            if fixture {
                let result = checked_native_paste(field, Some(range), &item, false, valid);
                println!(
                    "synthetic image {result:?} before {range:?} after {:?}",
                    suggest::text::paste_range(root, field)
                );
                results.push(result);
                continue;
            }
            if !live {
                assert!(!crate::clipio::prepared_formats(&item, &formats).is_empty());
                continue;
            }
            crate::clipio::write_paste(owner, &item, &formats, range.is_rich(), || {
                valid() && seq == GetClipboardSequenceNumber()
            })
            .unwrap();
            seq = GetClipboardSequenceNumber();
            let delivered =
                checked_native_paste(field, Some(range), &item, !formats.empty(), || {
                    valid()
                        && range_unchanged(root, field, Some(range))
                        && unchanged(
                            owner,
                            seq,
                            GetClipboardOwner(),
                            GetClipboardSequenceNumber(),
                        )
                });
            println!("native paste {delivered:?}");
            if field == ids[3] {
                println!(
                    "image before {range:?} after {:?}",
                    suggest::text::paste_range(root, field)
                );
            }
            results.push(delivered);
        }
        if !fixture && !live {
            child.kill().unwrap();
            child.wait().unwrap();
            DestroyWindow(owner);
            println!("dry run only, clipboard untouched");
            return;
        }
        assert_ne!(PostMessageW(root, FINISH, 0, 0), 0);
        let status = child.wait().unwrap();
        DestroyWindow(owner);
        let markers: Vec<_> = lines
            .filter(|l| {
                l.starts_with("RICH_MATCH ")
                    || l.starts_with("TABLE_MATCH ")
                    || l.starts_with("IMAGE_OBJECT ")
            })
            .collect();
        println!("{markers:?}");
        assert!(status.success());
        if fixture || image_only() {
            assert_eq!(markers, ["IMAGE_OBJECT true"]);
            assert_eq!(results, [Ok(Some(true))]);
            return;
        }
        assert_eq!(results, vec![Ok(Some(true)); 3]);
        assert_eq!(
            markers,
            ["TABLE_MATCH true", "IMAGE_OBJECT true", "RICH_MATCH true"]
        );
    }
}
