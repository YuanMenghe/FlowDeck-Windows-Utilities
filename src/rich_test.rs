use super::*;
#[test]
fn mixed_clipboard_formats() {
    let pixels = [10, 20, 30, 255];
    let dib = encode_dib(1, 1, &pixels).unwrap();
    let got = select_content(
        0,
        |_| true,
        || decode_text(&[0, 0]),
        |id| decode_dib(if id == DIB { &dib } else { &[] }),
        || panic!("empty text cannot own rich formats"),
    )
    .unwrap();
    assert!(matches!(got, Some((Content::Image { bgra, .. }, f)) if bgra == pixels && f.empty()));
    let malformed_text = [0, 0xd8, 0, 0]; // Unpaired UTF-16 high surrogate.
    let got = select_content(
        0,
        |id| id == UNICODE || id == DIB,
        || decode_text(&malformed_text),
        |_| decode_dib(&dib),
        || panic!("malformed text cannot own rich formats"),
    )
    .unwrap();
    assert!(matches!(got, Some((Content::Image { bgra, .. }, f)) if bgra == pixels && f.empty()));
    assert_eq!(
        select_content(
            0,
            |id| id == UNICODE,
            || decode_text(&malformed_text),
            |_| unreachable!(),
            || unreachable!(),
        )
        .unwrap_err(),
        BAD_TEXT
    );
    let text = select_content(
        0,
        |_| true,
        || decode_text(&[65, 0, 0, 0]),
        |_| panic!("real text takes precedence"),
        Formats::default,
    )
    .unwrap();
    assert!(matches!(text, Some((Content::Text(s), _)) if s == "A"));
    assert!(select_content(
        0,
        |id| id == UNICODE,
        || decode_text(&[0, 0]),
        |_| unreachable!(),
        || unreachable!(),
    )
    .unwrap()
    .is_none());
}

#[test]
fn png_only_clipboard_preserves_pixels_and_alpha() {
    const PNG: u32 = 0xc111;
    let pixels = [10, 20, 30, 96, 220, 130, 40, 255];
    let encoded = crate::export::png(2, 1, &pixels).unwrap();
    let read = |available_dib| {
        select_content(
            PNG,
            |id| id == PNG || (available_dib && id == DIBV5),
            || panic!("no text format"),
            |id| {
                if id == PNG {
                    decode_png(&encoded)
                } else {
                    decode_dib(&[])
                }
            },
            || panic!("image does not own text formats"),
        )
        .unwrap()
        .unwrap()
    };
    let expected = Content::Image {
        width: 2,
        height: 1,
        bgra: pixels.to_vec(),
    };
    assert_eq!(read(false).0, expected);
    assert_eq!(read(true).0, expected);
    assert!(decode_png(&encoded[..encoded.len() - 12]).is_err());
}

#[test]
fn png_clipboard_decodes_palette_and_rejects_oversized_header() {
    let mut indexed = Vec::new();
    {
        let mut encoder = png::Encoder::new(&mut indexed, 2, 1);
        encoder.set_color(png::ColorType::Indexed);
        encoder.set_palette(vec![212, 3, 19, 39, 118, 220]);
        encoder.set_trns(vec![255, 80]);
        encoder
            .write_header()
            .unwrap()
            .write_image_data(&[0, 1])
            .unwrap();
    }
    assert_eq!(
        decode_png(&indexed).unwrap(),
        Content::Image {
            width: 2,
            height: 1,
            bgra: vec![19, 3, 212, 255, 220, 118, 39, 80],
        }
    );
    let mut oversized = Vec::new();
    drop(
        png::Encoder::new(&mut oversized, 16385, 1024)
            .write_header()
            .unwrap(),
    );
    assert_eq!(
        decode_png(&oversized).unwrap_err(),
        packed_len(16385, 1024).unwrap_err()
    );
}

use crate::store::Store;
use std::{
    ffi::c_void,
    ptr::{null, null_mut},
};
type Handle = *mut c_void;
#[link(name = "user32")]
extern "system" {
    fn CreateWindowStationW(name: *const u16, flags: u32, mask: u32, sa: Handle) -> Handle;
    fn GetProcessWindowStation() -> Handle;
    fn SetProcessWindowStation(station: Handle) -> i32;
    fn CreateDesktopW(
        name: *const u16,
        device: *const u16,
        mode: Handle,
        flags: u32,
        mask: u32,
        sa: Handle,
    ) -> Handle;
    fn SetThreadDesktop(desktop: Handle) -> i32;
    fn GetThreadDesktop(thread: u32) -> Handle;
}

fn html(body: &str) -> Vec<u8> {
    let header = |a: usize, b: usize, c: usize, d: usize| {
        format!("Version:1.0\r\nStartHTML:{a:010}\r\nEndHTML:{b:010}\r\nStartFragment:{c:010}\r\nEndFragment:{d:010}\r\n")
    };
    let prefix = "<html><body><!--StartFragment-->";
    let suffix = "<!--EndFragment--></body></html>";
    let a = header(0, 0, 0, 0).len();
    let c = a + prefix.len();
    let d = c + body.len();
    (header(a, d + suffix.len(), c, d) + prefix + body + suffix).into_bytes()
}
#[test]
fn format_validation() {
    let good = html("中文📄");
    assert!(rich::html_valid(&good));
    assert!(!rich::html_valid(&good[..good.len() - 1]));
    assert!(!rich::html_valid(b"Version:1.0\nStartFragment:10\n"));
    assert!(!rich::rtf_valid(b"{\\rtf1 nope"));
    assert!(!rich::rtf_valid(b"{\\rtf1 \0hidden}"));
    let formats = Formats {
        html: good,
        rtf: vec![],
    };
    let mut raw = formats.pack("中文".into()).unwrap();
    assert_eq!(Formats::unpack(&raw).unwrap().1, formats);
    raw[5..9].copy_from_slice(&u32::MAX.to_le_bytes());
    assert!(Formats::unpack(&raw).is_err());
    assert!(Formats::unpack(b"legacy").unwrap().1.empty());
}

#[test]
fn fragment_only_history() {
    let body = "<table><tr><td>中文📄</td><td>3.20</td></tr></table>";
    for nl in ["\r\n", "\r", "\n"] {
        let head = |c: usize, d: usize| {
            format!("Version:1.0{nl}StartHTML:-1{nl}EndHTML:-1{nl}StartFragment:{c:010}{nl}EndFragment:{d:010}{nl}")
        };
        let c = head(0, 0).len();
        let d = c + body.len();
        let data = format!("{}{body}", head(c, d));
        let formats = Formats {
            html: data.as_bytes().to_vec(),
            rtf: vec![],
        };
        let plain = "中文📄\t3.20";
        let packed = formats.pack(plain.into()).unwrap();
        let (text, restored) = Formats::unpack(&packed).unwrap();
        assert_eq!(restored, formats);
        let content = Content::Text(text);
        assert_eq!(
            unsafe { roundtrip(&content, &restored) },
            (Content::Text(plain.into()), formats)
        );
        assert!(unsafe { roundtrip(&content, &Formats::default()) }
            .1
            .empty());
        for bad in [
            data.replace("EndHTML:-1", "EndHTML:00"),
            format!("{}{body}", head(c, d + 1)),
            format!("{}{body}", head(c + body.find('中').unwrap() + 1, d)),
            format!("{}{body}", head(0, d)),
        ] {
            assert!(!rich::html_valid(bad.as_bytes()));
        }
    }
}

// USER objects and clipboard belong to a new noninteractive station in a disposable child.
// The child exits with both station and desktop handles. Never fall back to WinSta0.
#[test]
#[ignore = "requires permission to create a disposable Windows window station"]
fn isolated_history() {
    if std::env::var_os("FLOWDECK_TEST_ISOLATED_CLIP").is_none() {
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--ignored",
                "--exact",
                "clipio::rich_test::isolated_history",
                "--nocapture",
            ])
            .env("FLOWDECK_TEST_ISOLATED_CLIP", "1")
            .output()
            .unwrap();
        assert!(
            output.status.success()
                && String::from_utf8_lossy(&output.stdout).contains("isolated formats passed"),
            "{} {}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        return;
    }
    unsafe {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            CreateWindowExW, DestroyWindow, WS_POPUP,
        };
        let old = GetProcessWindowStation();
        let name: Vec<_> = format!(
            "FlowDeckTest-{}-{}\0",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        )
        .encode_utf16()
        .collect();
        let station = CreateWindowStationW(name.as_ptr(), 0, 0x000F037F, null_mut());
        assert!(
            !station.is_null() && station != old,
            "station {:?}",
            std::io::Error::last_os_error()
        );
        assert_ne!(SetProcessWindowStation(station), 0);
        let desktop = CreateDesktopW(
            w!("FlowDeckTest"),
            null(),
            null_mut(),
            0,
            0x000F01FF,
            null_mut(),
        );
        assert!(!desktop.is_null());
        assert_ne!(SetThreadDesktop(desktop), 0);
        assert_eq!(GetProcessWindowStation(), station);
        assert_eq!(GetThreadDesktop(GetCurrentThreadId()), desktop);
        let window = || {
            CreateWindowExW(
                0,
                w!("STATIC"),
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
            )
        };
        let a = window();
        let b = window();
        assert!(!a.is_null() && !b.is_null() && a != b);
        let path = std::env::temp_dir().join(String::from_utf16(&name[..name.len() - 1]).unwrap());
        std::fs::create_dir(&path).unwrap();
        let mut db = Store::open(path.clone()).unwrap();
        let (web, table) = samples();
        run_loop(a, b, &mut db, web, table);
        check_paste(Some(a), &mut db);
        drop(db);
        std::fs::remove_dir_all(path).unwrap();
        DestroyWindow(a);
        DestroyWindow(b);
        println!("isolated formats passed");
    }
}
// Only the disposable station supplies an owner. The default test uses
// decoded memory blocks directly, never opening the session clipboard.
unsafe fn check_paste(owner: Option<HWND>, db: &mut Store) {
    use windows_sys::Win32::UI::WindowsAndMessaging::*;
    #[link(name = "kernel32")]
    extern "system" {
        fn LoadLibraryW(name: *const u16) -> Handle;
    }
    #[link(name = "ole32")]
    extern "system" {
        fn OleInitialize(reserved: Handle) -> i32;
        fn OleUninitialize();
    }
    assert!(OleInitialize(null_mut()) >= 0);
    assert!(!LoadLibraryW(w!("Msftedit.dll")).is_null());
    let content = Content::Text("Bold text 中文".into());
    let rich = Formats {
        html: html("<b>Bold</b> text 中文"),
        rtf: br"{\rtf1\ansi\uc1 {\b Bold} text \u20013?\u25991?}".to_vec(),
    };
    db.insert_full(content, rich, false).unwrap();
    let (saved, formats) = db
        .read_full(
            db.entries
                .iter()
                .find(|e| e.summary == "Bold text 中文")
                .unwrap()
                .id,
        )
        .unwrap();
    assert_eq!(saved, Content::Text("Bold text 中文".into()));
    assert!(!formats.rtf.is_empty() && !formats.html.is_empty());
    let plain = Formats::default();
    let (table, cells) = db
        .read_full(
            db.entries
                .iter()
                .find(|e| e.pinned && e.summary.starts_with('甲'))
                .unwrap()
                .id,
        )
        .unwrap();
    assert_eq!(
        table,
        Content::Text("甲\t\t丙\tD\r\n A B \t3.20\t\t4\r\nX\tY\tZ\t".into())
    );
    assert_eq!(cells, samples().1);
    for (class, item, extra, bold) in [
        (w!("RICHEDIT50W"), &saved, &formats, true),
        (w!("RICHEDIT50W"), &saved, &plain, false),
        (w!("EDIT"), &table, &cells, false),
    ] {
        let field = CreateWindowExW(
            0,
            class,
            null(),
            WS_POPUP | 4,
            0,
            0,
            480,
            160,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!field.is_null());
        if let Some(owner) = owner {
            write_if(owner, item, extra, || true).unwrap();
            let seq = GetClipboardSequenceNumber();
            let deliver = |allow| {
                crate::history::send_native_paste(field, || {
                    allow && GetClipboardSequenceNumber() == seq
                })
            };
            assert_eq!(deliver(false), None);
            assert_eq!(GetWindowTextLengthW(field), 0);
            assert_eq!(deliver(true), Some(true));
            assert_eq!(GetClipboardSequenceNumber(), seq);
        } else {
            let (Content::Text(text), mut decoded) = roundtrip(item, extra) else {
                unreachable!()
            };
            if decoded.rtf.is_empty() {
                let wide: Vec<_> = text.encode_utf16().chain([0]).collect();
                SendMessageW(field, 0xc2, 1, wide.as_ptr() as isize); // EM_REPLACESEL
            } else {
                decoded.rtf.push(0);
                let options = [2u32, 0]; // ST_SELECTION, CP_ACP
                SendMessageW(
                    field,
                    WM_USER + 97,
                    options.as_ptr() as usize,
                    decoded.rtf.as_ptr() as isize,
                );
            }
        }
        let mut buf = [0u16; 256];
        let count = GetWindowTextW(field, buf.as_mut_ptr(), buf.len() as i32);
        assert_eq!(
            &Content::Text(String::from_utf16(&buf[..count as usize]).unwrap()),
            item
        );
        if item == &saved {
            for (start, expected) in [(0, bold), (5, false), (10, false)] {
                SendMessageW(field, 0xb1, start, start as isize + 1);
                // CHARFORMATW (92 bytes), SCF_SELECTION, CFM_BOLD and CFE_BOLD.
                let mut cf = [0u32; 23];
                cf[0] = 92;
                SendMessageW(field, WM_USER + 58, 1, cf.as_mut_ptr() as isize);
                assert_eq!(cf[1] & 1, 1);
                assert_eq!(cf[2] & 1 != 0, expected, "offset {start}");
            }
        }
        assert_ne!(DestroyWindow(field), 0);
    }
    OleUninitialize();
}

fn samples() -> (Formats, Formats) {
    let web = Formats {
        html: html("<ul><li><b>标题</b></li><li><a href='https://example.org'>link</a></li></ul>"),
        rtf: br"{\rtf1\ansi {\b Bold} text}".to_vec(),
    };
    let table=Formats{html:html("<table><tr><td>甲</td><td></td><td>丙</td><td>D</td></tr><tr><td> A B </td><td style='mso-number-format:0.00'>3.20</td><td></td><td>4</td></tr><tr><td>X</td><td>Y</td><td>Z</td><td></td></tr></table>"),rtf:vec![]};
    (web, table)
}
unsafe fn run_loop(a: HWND, b: HWND, db: &mut Store, web: Formats, table: Formats) {
    for (i, (plain, formats)) in [
        ("标题\r\nlink", web),
        ("甲\t\t丙\tD\r\n A B \t3.20\t\t4\r\nX\tY\tZ\t", table),
    ]
    .into_iter()
    .enumerate()
    {
        let text = Content::Text(plain.to_owned());
        write_if(a, &text, &formats, || true).unwrap();
        assert!(read_full(a, true).unwrap().is_none());
        assert_eq!(read(b).unwrap().unwrap(), text);
        for _ in 0..2 {
            let (content, extra) = read_full(b, true).unwrap().unwrap();
            assert_eq!(extra, formats);
            db.insert_full(content, extra, false).unwrap();
        }
        assert_eq!(db.entries.len(), i * 2 + 1);
        let id = db.entries[i].id;
        db.toggle(id).unwrap();
        db.insert(Content::Text(plain.into())).unwrap();
        assert_eq!(db.entries.len(), i * 2 + 2);
        assert!(db.matches(id, plain));
        let (saved, extra) = db.read_full(id).unwrap();
        assert_eq!(saved, text);
        assert_eq!(extra, formats);
        write(b, &Content::Text("temporary".into())).unwrap();
        assert!(write_if(b, &saved, &extra, || false).is_err());
        assert_eq!(read(a).unwrap(), Some(Content::Text("temporary".into())));
        write_if(b, &saved, &extra, || true).unwrap();
        assert_eq!(read_full(a, true).unwrap(), Some((text, formats)));
        write(b, &Content::Text("draft".into())).unwrap();
        assert!(read_full(a, true).unwrap().unwrap().1.empty());
    }
}

unsafe fn roundtrip(text: &Content, formats: &Formats) -> (Content, Formats) {
    let blocks = prepare(text, formats, false).unwrap();
    let mut extra = Formats::default();
    let mut plain = None;
    for (id, block) in blocks {
        if id == UNICODE {
            plain = with_handle(block.0, MAX_TEXT * 2 + 4096, decode_text).unwrap()
        } else if id == RegisterClipboardFormatW(w!("HTML Format")) {
            extra.html = with_handle(block.0, rich::PART + 4096, |b| {
                Ok(decode_extra(b, rich::html_valid))
            })
            .unwrap()
        } else {
            assert_eq!(id, RegisterClipboardFormatW(w!("Rich Text Format")));
            extra.rtf = with_handle(block.0, rich::PART + 4096, |b| {
                Ok(decode_extra(b, rich::rtf_valid))
            })
            .unwrap()
        }
    }
    (plain.unwrap(), extra)
}
#[test]
fn memory_history() {
    let path = std::env::temp_dir().join(format!(
        "fd-rich-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&path).unwrap();
    let mut db = Store::open(path.clone()).unwrap();
    let (web, table) = samples();
    for (i, (plain, formats)) in [
        ("标题\r\nlink", web),
        ("甲\t\t丙\tD\r\n A B \t3.20\t\t4\r\nX\tY\tZ\t", table),
    ]
    .into_iter()
    .enumerate()
    {
        let text = Content::Text(plain.into());
        for _ in 0..2 {
            let (content, extra) = unsafe { roundtrip(&text, &formats) };
            assert_eq!(extra, formats);
            assert_eq!(content, text);
            db.insert_full(content, extra, false).unwrap();
        }
        assert_eq!(db.entries.len(), i * 2 + 1);
        let id = db
            .entries
            .iter()
            .find(|e| !e.pinned && e.summary == plain)
            .unwrap()
            .id;
        db.toggle(id).unwrap();
        db.insert(Content::Text(plain.into())).unwrap();
        assert_eq!(db.entries.len(), i * 2 + 2);
        assert!(db.matches(id, plain));
        drop(db);
        db = Store::open(path.clone()).unwrap();
        let (saved, extra) = db.read_full(id).unwrap();
        assert_eq!(
            unsafe { roundtrip(&saved, &Formats::default()) },
            (Content::Text(plain.into()), Formats::default())
        );
        assert_eq!(unsafe { roundtrip(&saved, &extra) }, (text, formats));
        assert!(!db.read_full(id).unwrap().1.empty());
    }
    unsafe { check_paste(None, &mut db) };
    drop(db);
    std::fs::remove_dir_all(path).unwrap();
}
