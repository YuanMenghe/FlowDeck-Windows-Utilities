//! Isolated synthetic experiment. Does not acquire the Windows clipboard.
use super::*;
use crate::bench::memory;
use crate::store::{Content, Store};
use std::{fs, io::Write, time::Instant};

const HISTORY_TRAY_ACTIVATED: isize = ((1 << 16) | NIN_SELECT) as isize;
pub(crate) fn art(seed: u32) -> Content {
    let (width, height) = (640, 360);
    let mut bgra = Vec::with_capacity(640 * 360 * 4);
    for y in 0..360i32 {
        for x in 0..640i32 {
            let mut rgb = [234 - y / 6, 242 - y / 9, 229 + seed as i32 % 24];
            if (x - 454).pow(2) + (y - 110).pow(2) < 51 * 51 {
                rgb = [255, 225, 160]
            }
            for (index, level) in [160, 215, 282].into_iter().enumerate() {
                let wave = ((x as f64 / 105. + index as f64 * 1.7 + seed as f64 / 200.).sin() * 50.)
                    as i32;
                if y > level + wave {
                    rgb = [[122, 196, 181], [38, 150, 144], [12, 91, 98]][index]
                }
            }
            bgra.extend([rgb[2] as u8, rgb[1] as u8, rgb[0] as u8, 255])
        }
    }
    Content::Image {
        width,
        height,
        bgra,
    }
}
pub unsafe fn run(h: HWND, path: &str) {
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-synthetic-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&dir).unwrap();
    let mut db = Store::open(dir.clone()).unwrap();
    let mut out = fs::File::create(path).unwrap();
    let initial = memory().0;
    let clock = Instant::now();
    db.insert(Content::Text(
        "周三下午三点，讨论新版界面和快捷键设置。".into(),
    ))
    .unwrap();
    let pin = db.entries[0].id;
    db.toggle(pin).unwrap();
    db.insert(Content::Text("淘汰检查".into())).unwrap();
    for i in 0..200 {
        let value = if i % 2 == 1 {
            art(i)
        } else {
            Content::Text(match i {
                198 => "项目笔记 · 便携包只带配置和窗口置顶规则，私人内容按需选择。".into(),
                196 => "设计参考 · 若生青绿".into(),
                194 => "周末书单与旅行计划".into(),
                0 => format!("{}远端检索", "普通内容".repeat(48)),
                _ => format!("图文样例 {i:03} · 记录与搜索测试"),
            })
        };
        db.insert(value)
            .unwrap_or_else(|e| panic!("insert #{i}: {e}"));
    }
    db.insert(art(199)).unwrap();
    let saved = clock.elapsed();
    drop(db);
    let bytes: u64 = fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().metadata().unwrap().len())
        .sum();
    let db = Store::open(dir.clone()).unwrap();
    assert_eq!(db.entries.len(), 201);
    assert!(db.entries[0].pinned && db.entries[0].id == pin);
    assert!(!db.entries.iter().any(|e| e.summary.contains("淘汰检查")));
    let original = art(199);
    assert_eq!(db.read(db.entries[1].id).unwrap(), original);
    if let Content::Image {
        width,
        height,
        ref bgra,
    } = original
    {
        let dib = clipio::encode_dib(width, height, bgra).unwrap();
        assert_eq!(clipio::decode_dib(&dib).unwrap(), original);
        assert!(clipio::decode_dib(&dib[..100]).is_err());
    }
    drop(original);
    update(h, |d| {
        d.db = Some(db);
        d.status = "双击或 Enter 粘贴";
        d.rebuild(None);
    });
    assert!(!active());
    SendMessageW(h, TRAY, 0, HISTORY_TRAY_ACTIVATED);
    assert!(active());
    assert_eq!(DATA.with_borrow(|d| d.ids.len()), 201);
    for (kind, n) in [(1, 101), (2, 100), (3, 1), (0, 201)] {
        update(h, |d| {
            d.kind = kind;
            d.rebuild(None);
            assert_eq!(d.ids.len(), n)
        });
    }
    let mut max = memory().0;
    let t = Instant::now();
    for query in ["远端检索", "项目笔记", "完全无匹配的内容", ""] {
        let wide: Vec<_> = query.encode_utf16().chain([0]).collect();
        SetWindowTextW(search::edit(), wide.as_ptr());
        assert_eq!(
            DATA.with_borrow(|d| d.ids.len()),
            match query {
                "" => 201,
                "完全无匹配的内容" => 0,
                _ => 1,
            }
        );
        UpdateWindow(h);
    }
    let search_time = t.elapsed();
    let t = Instant::now();
    for _ in 0..200 {
        step(h, 1);
        UpdateWindow(h);
        GdiFlush();
        max = max.max(memory().0);
    }
    let cycle = t.elapsed();
    update(h, |d| {
        d.pos = 1;
        d.status = "双击或 Enter 粘贴"
    });
    UpdateWindow(h);
    let preview = memory().0;
    // A benchmark snapshot can use a different DPI from the live popup.
    // Check both live buffers against their own display and compare content.
    #[cfg(feature = "slint-ui")]
    let live_frame = || {
        let (shown, rows, lines, thumbnail, capacity) = crate::slint_ui::history_frame_state();
        let (width, height) = view::size(popup::dpi(h));
        assert_eq!(capacity, (width * height) as usize);
        assert!(shown && rows == ROWS_PER_PAGE && thumbnail > 0);
        (shown, rows, lines, thumbnail)
    };
    #[cfg(feature = "slint-ui")]
    let before = live_frame();
    crate::bench::run(h, "--snapshot");
    #[cfg(feature = "slint-ui")]
    {
        close(h);
        assert_eq!(crate::slint_ui::history_frame_state(), (false, 0, 0, 0, 0));
        SendMessageW(h, TRAY, 0, HISTORY_TRAY_ACTIVATED);
        update(h, |d| d.pos = 1);
        UpdateWindow(h);
        assert_eq!(live_frame(), before);
    }
    SetWindowTextW(search::edit(), windows_sys::w!("项目笔记"));
    let scale = popup::dpi(h);
    let click_at = |x, y| view::px(x, scale) as isize | ((view::px(y, scale) as isize) << 16);
    SendMessageW(h, WM_LBUTTONUP, 0, click_at(340, 117));
    assert!(draft::active());
    crate::bench::run(h, "--snapshot");
    SendMessageW(h, WM_LBUTTONUP, 0, click_at(66, 402));
    assert!(!draft::active());
    assert_eq!(DATA.with_borrow(|d| d.ids.len()), 1);
    SetWindowTextW(search::edit(), windows_sys::w!(""));
    SendMessageW(h, WM_HOTKEY, 6, 0);
    assert!(active() && IsWindowVisible(h) != 0);
    crate::hotkeys::benchmark_capture(h);
    SendMessageW(h, WM_HOTKEY, 6, 0);
    crate::hotkeys::release(h);
    assert!(!crate::hotkeys::active(6));
    assert_ne!(KillTimer(h, 71), 0);
    assert!(!active() && IsWindowVisible(h) == 0);
    #[cfg(feature = "slint-ui")]
    assert_eq!(crate::slint_ui::history_frame_state(), (false, 0, 0, 0, 0));
    let full = memory().0;
    ShowWindow(h, SW_HIDE);
    std::thread::sleep(std::time::Duration::from_secs(5));
    let idle = memory();
    DATA.with_borrow_mut(|d| {
        let mut db = d.db.take().unwrap();
        db.toggle(pin).unwrap();
        assert_eq!(db.entries.len(), 200);
        db.remove(pin).unwrap();
        assert_eq!(db.entries.len(), 199);
        db.clear().unwrap();
        assert!(db.entries.is_empty());
    });
    assert!(Store::open(dir.clone()).unwrap().entries.is_empty());
    for e in fs::read_dir(&dir).unwrap() {
        let f = e.unwrap();
        if f.file_type().unwrap().is_file() {
            fs::remove_file(f.path()).unwrap();
        }
    }
    fs::remove_dir(dir).unwrap();
    writeln!(out,"initial={initial:.3} bytes={bytes} fill_ms={} four_queries_ms={} step_ms={:.3} sampled_max={max:.3} preview={preview:.3} snapshot={full:.3} idle_private={:.3} idle_working={:.3} PASS",saved.as_millis(),search_time.as_millis(),cycle.as_secs_f64()*5.,idle.0,idle.1).unwrap();
}
