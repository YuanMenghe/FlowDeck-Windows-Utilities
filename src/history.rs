use super::*;
const ROWS_PER_PAGE: usize = 7;
const ROW_TOP: i32 = 101;
const ROW_PITCH: i32 = 39;
const ROW_HEIGHT: i32 = 37;
const PASTE_TIMER: usize = 63;
const PASTE_FOCUS_TIMEOUT_MS: u64 = 350;
const PASTE_FOCUS_SETTLE_MS: u64 = 50;
#[path = "draft.rs"]
pub mod draft;
#[path = "history_test.rs"]
pub mod experiment;
#[path = "history_hover.rs"]
pub(super) mod hover;
#[path = "rich_editor.rs"]
pub(crate) mod rich_editor;
#[cfg(test)]
#[path = "rich_paste_fixture.rs"]
mod rich_paste_fixture;
#[cfg(any(feature = "slint-ui", feature = "d2d"))]
#[path = "word_paste.rs"]
pub(super) mod word_paste;
use crate::store::retention::{Limits, AGES, COUNTS, SIZES};
use crate::{
    slint_ui::{HistoryRow, Panel},
    store::{Content, PinMove, PreviewFile, Store},
};
use slint::{Image, ModelRc, Rgb8Pixel, Rgba8Pixel, SharedPixelBuffer, SharedString, VecModel};
use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver};
use windows_sys::Win32::System::SystemInformation::GetTickCount64;
#[derive(Default)]
struct History {
    db: Option<Store>,
    kind: usize,
    ids: Vec<u64>,
    pos: usize,
    chosen: Option<u64>,
    first_click: Option<(HistoryClick, u64)>,
    paste_press: Option<(u64, bool)>,
    query: String,
    // Only IDs of successfully read long texts excluded by the current query.
    misses: std::collections::HashSet<u64>,
    status: &'static str,
    dirty: bool,
    failed_preview: Option<PreviewFile>,
    // None as the inner target means all unpinned records.
    confirm: Option<(Option<u64>, std::time::Instant)>,
}
#[derive(Clone, Copy, PartialEq, Eq)]
enum HistoryClick {
    Row(usize),
    ImagePreview,
}

#[derive(Clone, Copy)]
struct PinDrag {
    id: u64,
    start: (i32, i32),
    moved: bool,
}

impl PinDrag {
    fn moved_to(self, (x, y): (i32, i32)) -> bool {
        self.moved || x.abs_diff(self.start.0) > 4 || y.abs_diff(self.start.1) > 4
    }
}

#[derive(Clone, Copy)]
struct PendingShortcut {
    target: HWND,
    pid: u32,
    field: HWND,
    sequence: u32,
    deadline: u64,
    ready_since: Option<u64>,
    from_editor: bool,
    #[cfg(any(feature = "slint-ui", feature = "d2d"))]
    word_image: bool,
}

struct PreviewJob {
    file: PreviewFile,
    result: Receiver<std::io::Result<Content>>,
}
pub(super) const PREVIEW_READY: u32 = WM_APP + 84;

thread_local! {
 static DRAG:Cell<Option<PinDrag>>=const{Cell::new(None)};
 static DROP_ROW:Cell<i32>=const{Cell::new(-1)};
 static PREVIEW_JOB:RefCell<Option<PreviewJob>>=const{RefCell::new(None)};
 static OPEN:Cell<bool>=const{Cell::new(false)};
 static DATA:RefCell<History>=RefCell::new(History::default());
 static RETRIES:Cell<u8>=const{Cell::new(0)};
 static OWN:Cell<u32>=const{Cell::new(0)};
 static PASTE_FOCUS:Cell<HWND>=const{Cell::new(null_mut())};
 static PASTE_RANGE:Cell<Option<suggest::text::Selection>>=const{Cell::new(None)};
 static PENDING_SHORTCUT:Cell<Option<PendingShortcut>>=const{Cell::new(None)};
}
#[cfg(test)]
thread_local! {
    static SYNC_PREVIEW_BASELINE: Cell<bool> = const { Cell::new(false) };
}
pub fn selected_content() -> Option<Content> {
    DATA.with_borrow(|d| d.db.as_ref()?.read(d.explicit_id()?).ok())
}
pub fn active() -> bool {
    OPEN.get()
}

pub(super) fn shortcut_pending() -> bool {
    PENDING_SHORTCUT.get().is_some()
}

#[cfg(test)]
pub fn fixture_counts() -> (usize, usize, usize) {
    DATA.with_borrow(|d| (d.ids.len(), d.pos, d.kind))
}

#[cfg(test)]
pub(super) unsafe fn fixture_pin_drag_and_hover(h: HWND) {
    let long = "Hover fixture\n".repeat(300) + "end of hover fixture 🖼";
    let dir = std::env::current_dir()
        .unwrap()
        .join("pin-drag-hover-fixture");
    let fixture = History {
        db: Some(Store::open(dir.clone()).unwrap()),
        ..History::default()
    };
    let original = DATA.replace(fixture);
    let (long_id, short_id, selected_id) = DATA.with_borrow_mut(|d| {
        let db = d.db.as_mut().unwrap();
        let mut pin = |text| {
            db.insert(Content::Text(text)).unwrap();
            let id = db.entries.iter().find(|e| !e.pinned).unwrap().id;
            db.toggle(id).unwrap();
            id
        };
        let long_id = pin(long.clone());
        let short_id = pin("Selected hover fixture".into());
        d.rebuild(Some(short_id));
        d.choose(0);
        (long_id, short_id, d.id().unwrap())
    });
    assert_eq!(selected_id, short_id);
    hover::show_at(h, 60, 152);
    DATA.with_borrow(|d| {
        assert_eq!(d.preview_id(), Some(long_id));
        assert_eq!(d.explicit_id(), Some(short_id));
    });
    let edit = hover::edit();
    assert_ne!(IsWindowVisible(edit), 0);
    let len = GetWindowTextLengthW(edit);
    let mut data = vec![0u16; (len + 1) as usize];
    assert_eq!(GetWindowTextW(edit, data.as_mut_ptr(), len + 1), len);
    assert_eq!(
        String::from_utf16(&data[..len as usize]).unwrap(),
        long.replace('\n', "\r\n")
    );
    hover::show_at(h, 260, 160);
    assert_eq!(hover::item(), Some(long_id));
    hover::clear(h);
    assert_eq!(IsWindowVisible(edit), 0);
    let mouse = |message, y| {
        let dpi = popup::dpi(h);
        let point = view::px(60, dpi) as isize | ((view::px(y, dpi) as isize) << 16);
        SendMessageW(h, message, 0, point);
    };
    mouse(WM_LBUTTONDOWN, 152);
    mouse(WM_MOUSEMOVE, 120);
    assert_eq!(DROP_ROW.get(), 0);
    mouse(WM_LBUTTONUP, 120);
    DATA.with_borrow(|d| {
        assert_eq!(d.ids[..2], [long_id, short_id]);
        assert_eq!(d.explicit_id(), Some(long_id));
    });
    drop(DATA.replace(original));
    std::fs::remove_dir_all(dir).unwrap();
    update(h, |_| {});
}

#[cfg(test)]
pub(super) fn fixture_swap_first_two(h: HWND) {
    update(h, |d| {
        let keep = d.id();
        let entries = &mut d.db.as_mut().unwrap().entries;
        let [a, b] =
            [d.ids[0], d.ids[1]].map(|id| entries.iter().position(|e| e.id == id).unwrap());
        entries.swap(a, b);
        d.rebuild(keep);
    });
}

// Only delimit a phrase at a word boundary. Partial quotes remain searchable
// while typing, and quotes embedded in filenames or code remain literal.
fn search_terms(mut text: &str) -> Vec<&str> {
    let mut terms = Vec::new();
    while !text.is_empty() {
        let end_quote = match text.chars().next() {
            Some('"') => Some('"'),
            Some('“') => Some('”'),
            Some('「') => Some('」'),
            _ => None,
        };
        if let Some(close) = end_quote {
            let tail = &text[close.len_utf8()..];
            if let Some((phrase, rest)) = tail.split_once(close) {
                if !phrase.is_empty() && (rest.is_empty() || rest.starts_with(char::is_whitespace))
                {
                    terms.push(phrase);
                    text = rest.trim_start();
                    continue;
                }
            }
        }
        let end = text.find(char::is_whitespace).unwrap_or(text.len());
        if end != 0 {
            terms.push(&text[..end]);
        }
        text = text[end..].trim_start();
    }
    terms
}

fn image_size(query: &str) -> Option<(u32, u32)> {
    let bare = query
        .strip_prefix("图片")
        .or_else(|| query.strip_prefix("image"))
        .unwrap_or(query)
        .trim();
    let (width, height) = bare.split_once(['x', '×', '*'])?;
    Some((width.trim().parse().ok()?, height.trim().parse().ok()?))
}

impl History {
    fn hover_index(&self) -> Option<usize> {
        let id = hover::item()?;
        self.ids
            .get(self.pos / ROWS_PER_PAGE * ROWS_PER_PAGE..)?
            .iter()
            .take(ROWS_PER_PAGE)
            .position(|&visible| visible == id)
    }

    fn preview_id(&self) -> Option<u64> {
        self.hover_index()
            .and_then(|_| hover::item())
            .or_else(|| self.id())
    }
    fn clear_snapshot(&self) -> Result<Vec<(u64, bool)>, &'static str> {
        if self.kind != 0 || !self.query.is_empty() {
            return Err("请先回到全部并清除搜索");
        }
        let db = self.db.as_ref().ok_or("历史库不可用")?;
        if db.entries.is_empty() {
            return Err("暂无可清空的记录");
        }
        Ok(db.entries.iter().map(|e| (e.id, e.pinned)).collect())
    }
    fn clear_confirmed(&mut self, expected: &[(u64, bool)], all: bool, confirmed: bool) {
        if !confirmed {
            self.status = "已取消清空";
            return;
        }
        if self.clear_snapshot().as_deref() != Ok(expected) {
            self.status = "记录已变化，请重新确认";
            return;
        }
        if !all && expected.iter().all(|e| e.1) {
            self.status = "没有未固定项";
            return;
        }
        self.change(if all { 3 } else { 2 });
    }
    fn explicit_id(&self) -> Option<u64> {
        self.chosen.filter(|id| self.id() == Some(*id))
    }
    fn choose(&mut self, pos: usize) {
        self.first_click = None;
        self.failed_preview = None;
        self.pos = pos;
        self.chosen = self.id();
    }
    fn id(&self) -> Option<u64> {
        self.ids.get(self.pos).copied()
    }
    fn rebuild(&mut self, keep: Option<u64>) {
        self.misses.clear();
        self.scan(keep);
    }
    fn filter_text(&mut self, value: &str) {
        let value = value.trim();
        if !self.misses.is_empty() {
            let previous = self.query.to_lowercase();
            let next = value.to_lowercase();
            // Closing a quoted phrase can change every token. Reuse a miss
            // only when each old term is implied by a new one.
            let narrower = previous != next && previous.len() <= 512 && next.len() <= 512 && {
                let terms = search_terms(&next);
                search_terms(&previous)
                    .iter()
                    .all(|old| terms.iter().any(|term| term.contains(*old)))
            };
            if !narrower {
                self.misses.clear();
            }
        }
        self.query = value.into();
        self.scan(None);
    }
    fn scan(&mut self, keep: Option<u64>) {
        self.ids.clear();
        self.dirty = true;
        if let Some(db) = &self.db {
            let query = self.query.trim().to_lowercase();
            let terms = search_terms(&query);
            let size = image_size(&query);
            for e in &db.entries {
                if (match self.kind {
                    1 => e.dims.is_none(),
                    2 => e.dims.is_some(),
                    3 => e.pinned,
                    _ => true,
                }) && match (size, e.dims) {
                    (Some(wanted), Some(actual)) => actual == wanted,
                    (_, Some((w, h)))
                        if terms
                            .iter()
                            .any(|s| "image".contains(*s) || s.starts_with("image")) =>
                    {
                        let label = format!("image {w} × {h}");
                        terms.iter().all(|t| label.contains(*t))
                    }
                    _ if self.misses.contains(&e.id) => false,
                    _ => match db.matches_terms(e, &terms) {
                        Ok(false) if e.truncated && e.dims.is_none() => {
                            self.misses.insert(e.id);
                            false
                        }
                        Ok(found) => found,
                        Err(_) => false, // Retry transient file errors on the next keystroke.
                    },
                } {
                    self.ids.push(e.id);
                }
            }
        }
        self.pos = keep
            .and_then(|id| self.ids.iter().position(|x| *x == id))
            .unwrap_or(0);
        self.chosen = self.explicit_id().filter(|id| Some(*id) == keep);
    }
    fn paste_selection(
        &self,
        plain: bool,
    ) -> Result<(Content, crate::store::rich::Formats), &'static str> {
        let (item, formats) = self
            .db
            .as_ref()
            .and_then(|db| db.read_full(self.id()?).ok())
            .ok_or("无法读取选中项")?;
        if !plain {
            return Ok((item, formats));
        }
        if !matches!(item, Content::Text(_)) {
            return Err("请选择文字记录");
        }
        Ok((item, crate::store::rich::Formats::default()))
    }
    fn load(&mut self, dir: PathBuf) {
        match Store::open(dir) {
            Ok(db) => self.db = Some(db),
            Err(_) => self.status = "历史库不可用，请检查其他实例",
        }
        self.expire();
        self.rebuild(None);
    }
    fn expire(&mut self) {
        if let Some(db) = &mut self.db {
            if db.expire().is_err() {
                self.status = "过期清理失败，请检查磁盘";
            }
        }
    }
    fn request_delete(&mut self, bulk: bool, previous: Option<(Option<u64>, std::time::Instant)>) {
        let Some(db) = &self.db else { return };
        let target = if bulk {
            if self.kind != 0 || !self.query.is_empty() {
                self.status = "请先回到全部并清除搜索";
                return;
            }
            if db.entries.iter().all(|e| e.pinned) {
                self.status = "没有未固定项";
                return;
            }
            None
        } else {
            let Some(id) = self.id() else { return };
            if !db.entries.iter().any(|e| e.id == id && e.pinned) {
                self.change(1);
                return;
            }
            Some(id)
        };
        if previous.is_some_and(|(key, at)| key == target && at.elapsed().as_millis() < 3500) {
            self.change(if bulk { 2 } else { 1 });
        } else {
            self.confirm = Some((target, std::time::Instant::now()));
            self.status = if bulk {
                "再按一次清空未固定项"
            } else {
                "再点删除此固定项"
            };
        }
    }
    fn change(&mut self, action: usize) {
        let id = self.id();
        let Some(db) = &mut self.db else { return };
        let result = match (action, id) {
            (3, _) => db.clear_history(true),
            (2, _) => db.clear(),
            (1, Some(i)) => db.remove(i),
            (0, Some(i)) => db.toggle(i),
            _ => return,
        };
        self.status = if result.is_err() {
            "历史更新失败"
        } else if action == 0 && db.trimmed > 0 {
            "已更新，超限旧记录已清理"
        } else {
            [
                "已更新固定状态",
                "已删除",
                "已清空未固定项",
                "已清空全部历史",
            ][action]
        };
        self.rebuild(if action == 0 { id } else { None });
    }
}
#[test]
fn clear_history_including_pins() -> std::io::Result<()> {
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-clear-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&dir)?;
    let other = dir.join("unrelated.txt");
    std::fs::write(&other, "preserve")?;
    let mut db = Store::open(dir.clone())?;
    db.insert(Content::Image {
        width: 2,
        height: 2,
        bgra: vec![33; 16],
    })?;
    db.toggle(db.entries[0].id)?;
    db.insert(Content::Text("测试".into()))?;
    let mut d = History {
        db: Some(db),
        ..Default::default()
    };
    d.rebuild(None);
    d.choose(1);
    let original = d.clear_snapshot().unwrap();
    assert!(clear_question(2, 1, true).contains("包括 1 条固定记录"));
    assert!(clear_question(2, 1, false).contains("保留 1 条固定记录"));
    d.clear_confirmed(&original, true, false);
    assert_eq!(d.clear_snapshot().unwrap(), original);
    d.kind = 3;
    d.clear_confirmed(&original, true, true);
    assert!(d.clear_snapshot().is_err());
    d.kind = 0;
    d.query = "测试".into();
    d.clear_confirmed(&original, true, true);
    assert!(d.clear_snapshot().is_err());
    d.query.clear();
    assert_eq!(d.clear_snapshot().unwrap(), original);
    let db = d.db.as_mut().unwrap();
    db.insert(Content::Text("新记录".into()))?;
    d.rebuild(None);
    d.clear_confirmed(&original, true, true);
    assert_eq!(d.clear_snapshot().unwrap().len(), 3);
    let current = d.clear_snapshot().unwrap();
    d.clear_confirmed(&current, false, true);
    let pinned = d.clear_snapshot().unwrap();
    assert_eq!(pinned.len(), 1);
    assert!(pinned[0].1);
    d.clear_confirmed(&pinned, false, true);
    assert_eq!(d.clear_snapshot().unwrap(), pinned);
    d.choose(0);
    d.clear_confirmed(&pinned, true, true);
    assert!(d.ids.is_empty() && d.chosen.is_none());
    assert_eq!(d.status, "已清空全部历史");
    drop(d);
    let mut db = Store::open(dir.clone())?;
    assert!(db.entries.is_empty());
    assert!(!std::fs::read_dir(&dir)?.any(|f| f
        .unwrap()
        .file_name()
        .to_string_lossy()
        .starts_with("clip-")));
    assert_eq!(std::fs::read_to_string(&other)?, "preserve");
    db.insert(Content::Text("清空后".into()))?;
    assert_eq!(db.read(db.entries[0].id)?, Content::Text("清空后".into()));
    drop(db);
    std::fs::remove_dir_all(dir)
}
#[test]
fn history_phrase_and_size_input() {
    assert_eq!(
        search_terms("  “检测 报告”　\"q3 data\" 12.5%"),
        ["检测 报告", "q3 data", "12.5%"]
    );
    assert_eq!(search_terms("「年 度」 2026"), ["年 度", "2026"]);
    assert_eq!(search_terms("“未完成 搜索"), ["“未完成", "搜索"]);
    assert_eq!(search_terms("a\"b c"), ["a\"b", "c"]);
    assert_eq!(image_size("图片 1920 × 1080"), Some((1920, 1080)));
    assert_eq!(image_size("1920*1080"), Some((1920, 1080)));
    assert_eq!(image_size("3x2x1"), None);
}

#[test]
fn mixed_restart_search_and_paste_modes() -> std::io::Result<()> {
    let dir = std::env::temp_dir().join(format!(
        "fd-mixed-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&dir)?;
    let mut db = Store::open(dir.clone())?;
    let original = || Content::Text(format!("报告 Q3 {}\r\nResults 12.50%", "样本".repeat(80)));
    let rich = || crate::store::rich::Formats {
        html: vec![],
        rtf: br"{\rtf1\ansi {\b Results} 12.50%}".to_vec(),
    };
    db.insert_full(original(), rich(), true)?;
    let mixed = |i: u8| {
        if i % 2 == 0 {
            Content::Image {
                width: 3,
                height: 2,
                bgra: vec![i; 24],
            }
        } else {
            Content::Text(format!("Q3 普通报告 {i}"))
        }
    };
    for i in 0..205 {
        db.insert(mixed(i))?;
    }
    drop(db);
    let mut history = History::default();
    history.load(dir.clone());
    assert_eq!(history.ids.len(), 201);
    let db = history.db.as_ref().unwrap();
    assert!(db.entries[0].pinned);
    for (index, id) in history.ids.iter().skip(1).enumerate() {
        assert_eq!(db.read(*id)?, mixed(204 - index as u8));
    }
    for (query, expected) in [
        ("results　报告 Q3", 1),
        ("报告 q3", 101),
        ("\"报告 Q3\"", 1),
        ("“报告 Q3” results", 1),
        ("“q3 报告”", 0),
        ("\"普通报告 203\" q3", 1),
        ("图片 3X2", 100),
        ("Image 3X2", 100),
        ("IMAGE 2×3", 0),
        ("image 3", 100),
        ("Imag", 100),
        ("3 * 2", 100),
        ("3×2", 100),
        ("2 × 3", 0),
        ("3x20", 0),
        ("普通报告 203", 1),
        ("报告 不存在", 0),
        ("图片 3", 100),
    ] {
        history.query = query.into();
        history.rebuild(None);
        assert_eq!(history.ids.len(), expected, "{query}");
        if expected == 0 {
            assert!(history.paste_selection(false).is_err());
        }
    }
    assert!(history.paste_selection(true).is_err());
    assert_eq!(history.paste_selection(false).unwrap().0, mixed(204));
    history.kind = 3;
    history.query = "12.50% 报告".into();
    history.rebuild(None);
    assert_eq!(history.ids.len(), 1);
    let (text, formats) = history.paste_selection(true).unwrap();
    assert_eq!(text, original());
    assert_eq!(clipio::prepared_formats(&text, &formats), vec![13]);
    let (text, formats) = history.paste_selection(false).unwrap();
    assert_eq!(text, original());
    assert_eq!(formats, rich());
    assert_eq!(clipio::prepared_formats(&text, &formats).len(), 2);
    drop(history);
    std::fs::remove_dir_all(dir)
}
#[test]
fn incremental_mixed_history_search() -> std::io::Result<()> {
    use crate::store::SEARCH_READS;
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-refine-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&dir)?;
    let mut db = Store::open(dir.clone())?;
    for i in 0..5 {
        db.insert(Content::Text(format!("固定 {i}")))?;
        db.toggle(db.entries[i].id)?;
    }
    for i in 0..205u8 {
        db.insert(if i % 2 == 0 {
            Content::Image {
                width: 3,
                height: 2,
                bgra: vec![i; 24],
            }
        } else {
            Content::Text(format!("{} 研究 Q3 编号{i:03}", "摘要".repeat(128)))
        })?;
    }
    drop(db);
    let mut h = History::default();
    h.load(dir.clone());
    assert_eq!(h.ids.len(), 205);
    let mut reads = 0;
    let mut baseline = 0;
    for (query, expected, count) in [
        ("编号2", 2, 100),
        ("编号20", 2, 2),
        ("编号203", 1, 2),
        ("编号203 Q3", 1, 1),
        ("编号203 Q3 错", 0, 1),
        ("编号203 Q3 错误", 0, 0),
        ("编号", 100, 100),
        ("“研究 Q3", 0, 100),
        ("“研究 Q3”", 100, 100),
        ("3x", 0, 100),
        ("3x2", 100, 0),
        ("固定", 5, 100),
        ("", 205, 0),
    ] {
        SEARCH_READS.set(0);
        h.filter_text(query);
        assert_eq!(h.ids.len(), expected, "{query}");
        assert_eq!(SEARCH_READS.get(), count, "{query}");
        reads += count;
        let filtered = h.ids.clone();
        let misses = std::mem::take(&mut h.misses);
        SEARCH_READS.set(0);
        h.rebuild(None);
        baseline += SEARCH_READS.get();
        assert_eq!(filtered, h.ids, "{query}");
        assert_eq!(misses, h.misses, "{query}");
        h.misses = misses;
    }
    println!("long text reads: {reads} vs {baseline}");
    assert!(reads < baseline);
    // A transiently unavailable record must be eligible on the next keystroke.
    h.filter_text("编号203");
    let record = dir.join(format!("clip-{:016x}.bin", h.ids[0]));
    let offline = dir.join("temporarily-offline");
    std::fs::rename(&record, &offline)?;
    h.filter_text("编号20");
    assert_eq!(h.ids.len(), 1);
    std::fs::rename(&offline, &record)?;
    h.filter_text("编号203");
    assert_eq!(h.ids.len(), 1);
    h.filter_text("新记录");
    h.db.as_mut()
        .unwrap()
        .insert(Content::Text("图".repeat(150) + "新记录abc"))?;
    h.rebuild(None);
    h.filter_text("新记录a");
    assert_eq!(h.ids.len(), 1);
    h.kind = 3;
    h.rebuild(None);
    h.filter_text("固定");
    assert_eq!(h.ids.len(), 5);
    drop(h);
    std::fs::remove_dir_all(dir)
}
#[test]
fn protected_history_capacity_and_deletion() -> std::io::Result<()> {
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-limit-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&dir)?;
    let mut db = Store::open(dir.clone())?;
    let image = || Content::Image {
        width: 32,
        height: 32,
        bgra: vec![123; 4096],
    };
    for i in 0..5 {
        db.insert(if i == 4 {
            image()
        } else {
            Content::Text(format!("固定{i}"))
        })?;
        db.toggle(db.entries[i].id)?;
    }
    for i in 0..205 {
        db.insert(Content::Text(format!("普通{i}")))?;
    }
    for _ in 0..3 {
        db.insert(image())?;
        db.insert(Content::Text("普通204".into()))?;
    }
    drop(db);
    let mut d = History::default();
    d.load(dir.clone());
    assert_eq!(d.ids.len(), 205);
    let db = d.db.as_ref().unwrap();
    for (i, e) in db.entries.iter().skip(5).enumerate() {
        assert_eq!(db.read(e.id)?, Content::Text(format!("普通{}", 204 - i)));
    }
    d.query = "普通".into();
    d.request_delete(true, None);
    assert!(d.confirm.is_none());
    d.query.clear();
    d.kind = 3;
    d.request_delete(true, None);
    assert!(d.confirm.is_none());
    d.kind = 0;
    d.request_delete(true, None);
    let prior = d.confirm.take();
    d.request_delete(true, prior);
    drop(d);
    let mut d = History::default();
    d.load(dir.clone());
    assert_eq!(d.ids.len(), 5);
    let db = d.db.as_ref().unwrap();
    assert!(db.entries.iter().all(|e| e.pinned));
    assert_eq!(db.read(d.ids[0])?, image());
    for i in 1..5 {
        assert_eq!(db.read(d.ids[i])?, Content::Text(format!("固定{}", 4 - i)));
    }
    d.choose(0);
    d.request_delete(false, None);
    let prior = d.confirm.take();
    d.choose(1);
    d.request_delete(false, prior);
    let (key, at) = d.confirm.take().unwrap();
    d.request_delete(false, Some((key, at - std::time::Duration::from_secs(4))));
    assert_eq!(d.ids.len(), 5);
    let prior = d.confirm.take();
    d.request_delete(false, prior);
    assert_eq!(d.ids.len(), 4);
    assert!(!d.ids.contains(&key.unwrap()));
    drop(d);
    std::fs::remove_dir_all(dir)
}
#[test]
fn explicit_history_choice_survives_only_the_same_record() -> std::io::Result<()> {
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-choice-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&dir)?;
    let mut d = History::default();
    d.db = Some(Store::open(dir.clone())?);
    for text in ["旧记录", "新记录"] {
        d.db.as_mut().unwrap().insert(Content::Text(text.into()))?;
    }
    d.rebuild(None);
    assert_eq!(d.explicit_id(), None);
    d.choose(1);
    let chosen = d.explicit_id().unwrap();
    d.db.as_mut()
        .unwrap()
        .insert(Content::Text("其他内容".into()))?;
    d.rebuild(Some(chosen));
    assert_eq!(d.explicit_id(), Some(chosen));
    d.query = "记录".into();
    d.rebuild(None);
    assert_eq!(d.explicit_id(), None);
    d.choose(0);
    d.change(1);
    assert!(d.id().is_some());
    assert_eq!(d.explicit_id(), None);
    drop(d);
    std::fs::remove_dir_all(dir)
}

fn update(h: HWND, f: impl FnOnce(&mut History)) {
    let count = DATA.with_borrow_mut(|d| {
        d.dirty = true;
        d.confirm = None;
        f(d);
        d.db.as_ref().map_or(0, |db| db.entries.len() as u32)
    });
    STATE.with_borrow_mut(|s| s.count = count);
    unsafe {
        InvalidateRect(h, null(), 0);
    }
}
pub fn prepare(h: HWND) -> bool {
    update(h, |d| {
        if d.db.is_none() {
            if let Some(base) = std::env::var_os("LOCALAPPDATA") {
                d.load(PathBuf::from(base).join("FlowDeck/HistoryLab"))
            }
        }
    });
    DATA.with_borrow(|d| d.db.is_some())
}
pub unsafe fn open(h: HWND, focus: HWND) {
    let range = if focus.is_null() {
        None
    } else {
        suggest::text::paste_range(GetAncestor(focus, GA_ROOT), focus)
    };
    open_saved(h, focus, range);
}
pub(super) unsafe fn open_saved(h: HWND, focus: HWND, range: Option<suggest::text::Selection>) {
    if PENDING_SHORTCUT.take().is_some() {
        KillTimer(h, PASTE_TIMER);
    }
    PASTE_FOCUS.set(focus);
    PASTE_RANGE.set(range);
    search::reset();
    OPEN.set(true);
    update(h, |d| {
        d.kind = 0;
        d.failed_preview = None;
        d.first_click = None;
        d.paste_press = None;
        d.query.clear();
        d.status = "双击或 Enter 粘贴";
        if d.db.is_none() {
            if let Some(base) = std::env::var_os("LOCALAPPDATA") {
                d.load(PathBuf::from(base).join("FlowDeck/HistoryLab"))
            } else {
                d.status = "本机目录不可用"
            }
        } else {
            d.expire();
            d.rebuild(None)
        }
        if d.db.is_some() && d.ids.is_empty() {
            d.status = if STATE.with_borrow(|s| s.clip) {
                "等待新复制的图文"
            } else {
                "开启后记录新复制的图文"
            };
        }
    });
    SetFocus(search::edit());
}
pub fn hide() {
    gif_stop();
    PASTE_FOCUS.set(null_mut());
    PASTE_RANGE.set(None);
    unsafe {
        draft::finish();
    }
    OPEN.set(false);
    unsafe {
        cancel_drag(WIN.get());
        hover::clear(WIN.get());
    }
    DATA.with_borrow_mut(|d| {
        if let Some(db) = &mut d.db {
            db.trim_previews();
        }
        d.query.clear();
        d.ids.clear();
        d.misses.clear();
        d.chosen = None;
        d.first_click = None;
        d.paste_press = None;
        d.confirm = None;
    });
}
pub unsafe fn close(h: HWND) {
    ShowWindow(h, SW_HIDE);
}
pub fn filter(h: HWND, value: String) {
    unsafe { hover::clear(h) };
    update(h, |d| {
        d.filter_text(&value);
        d.status = if d.ids.is_empty() {
            "没有匹配记录"
        } else {
            "双击或 Enter 粘贴"
        }
    });
}
pub fn step(h: HWND, delta: isize) {
    if draft::active() {
        return;
    }
    unsafe { hover::clear(h) };
    update(h, |d| {
        let pos = d
            .pos
            .saturating_add_signed(delta)
            .min(d.ids.len().saturating_sub(1));
        d.choose(pos);
    });
}
pub(crate) fn thumbnail(w: u32, h: u32, pixels: &[u8]) -> Image {
    if pixels.iter().skip(3).step_by(4).any(|&alpha| alpha != 255) {
        let mut buffer = SharedPixelBuffer::<Rgba8Pixel>::new(w, h);
        for (out, src) in buffer
            .make_mut_slice()
            .iter_mut()
            .zip(pixels.chunks_exact(4))
        {
            *out = Rgba8Pixel::new(src[2], src[1], src[0], src[3]);
        }
        return Image::from_rgba8(buffer);
    }
    let mut buffer = SharedPixelBuffer::<Rgb8Pixel>::new(w, h);
    for (p, src) in buffer
        .make_mut_slice()
        .iter_mut()
        .zip(pixels.chunks_exact(4))
    {
        *p = Rgb8Pixel::new(src[2], src[1], src[0]);
    }
    Image::from_rgb8(buffer)
}

fn visible_preview(
    db: &Store,
    id: u64,
    failed: Option<&PreviewFile>,
) -> Result<Option<Content>, ()> {
    #[cfg(test)]
    if SYNC_PREVIEW_BASELINE.get() {
        return db.preview_image(id).map(Some).map_err(|_| ());
    }
    if let Some(preview) = db.cached_preview(id) {
        return Ok(Some(preview));
    }
    let Some(file) = db.large_preview_file(id) else {
        return db.preview_image(id).map(Some).map_err(|_| ());
    };
    if failed == Some(&file) {
        return Err(());
    }
    let window = WIN.get() as usize;
    PREVIEW_JOB.with_borrow_mut(|job| {
        if job.is_none() {
            let (sender, result) = mpsc::channel();
            let request = file.clone();
            std::thread::Builder::new()
                .name("history-preview".into())
                .spawn(move || {
                    if sender.send(request.read()).is_ok() {
                        unsafe { PostMessageW(window as HWND, PREVIEW_READY, 0, 0) };
                    }
                })
                .map_err(|_| ())?;
            *job = Some(PreviewJob { file, result });
        }
        Ok(None)
    })
}

#[test]
#[cfg(feature = "slint-ui")]
#[ignore = "run with verify_preview_response.py on a private desktop"]
fn cold_preview_response() {
    use crate::slint_ui::history_frame_state;
    use std::time::{Duration, Instant};
    use windows_sys::Win32::System::{ProcessStatus::*, Threading::GetCurrentProcess};
    let cwd = std::env::current_dir().unwrap();
    assert_eq!(
        std::env::var_os("LOCALAPPDATA").unwrap(),
        cwd.join("isolated-profile")
    );
    SYNC_PREVIEW_BASELINE.set(std::env::var("FD_PREVIEW_PATH").as_deref() == Ok("sync"));
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let mut class: WNDCLASSW = zeroed();
        class.lpfnWndProc = Some(proc);
        class.lpszClassName = windows_sys::w!("FlowDeckPreviewProbe");
        class.hInstance = GetModuleHandleW(null());
        assert_ne!(RegisterClassW(&class), 0);
        let h = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            class.lpszClassName,
            null(),
            WS_POPUP | WS_CLIPCHILDREN,
            0,
            0,
            W,
            H,
            null_mut(),
            null_mut(),
            class.hInstance,
            null(),
        );
        assert!(!h.is_null());
        crate::panel_fixture::check_desktop(h);
        WIN.set(h);
        search::create(h);
        assert!(prepare(h));
        DATA.with_borrow(|d| {
            let entries = &d.db.as_ref().unwrap().entries;
            assert_eq!(entries.len(), 1);
            assert_eq!(entries[0].dims, Some((3840, 2160)));
        });

        let before = crate::bench::memory().0;
        let start = Instant::now();
        SendMessageW(h, TRAY, 1, WM_LBUTTONUP as isize);
        UpdateWindow(h);
        GdiFlush();
        let first = start.elapsed().as_secs_f64() * 1000.;
        let (visible, rows, _, width, _) = history_frame_state();
        assert!(visible && rows == 1);
        assert_eq!(width > 0, SYNC_PREVIEW_BASELINE.get());
        let mut message: MSG = zeroed();
        while history_frame_state().3 == 0 {
            assert!(
                start.elapsed() < Duration::from_secs(15),
                "preview timed out"
            );
            while PeekMessageW(&mut message, null_mut(), 0, 0, PM_REMOVE) != 0 {
                DispatchMessageW(&message);
            }
            std::thread::sleep(Duration::from_millis(1));
        }
        GdiFlush();
        assert_eq!(history_frame_state().3, 384);
        let ready = start.elapsed().as_secs_f64() * 1000.;
        let mut counters: PROCESS_MEMORY_COUNTERS_EX = zeroed();
        let size = size_of::<PROCESS_MEMORY_COUNTERS_EX>() as u32;
        assert_ne!(
            GetProcessMemoryInfo(
                GetCurrentProcess(),
                (&mut counters as *mut PROCESS_MEMORY_COUNTERS_EX).cast(),
                size
            ),
            0
        );
        let peak = counters.PeakPagefileUsage as f64 / 1048576.;
        ShowWindow(h, SW_HIDE);
        assert_eq!(history_frame_state(), (false, 0, 0, 0, 0));
        let idle = crate::bench::memory().0;
        println!("PREVIEW_METRICS first_paint_ms={first:.3} thumbnail_ms={ready:.3} before_mib={before:.3} peak_commit_mib={peak:.3} hidden_private_mib={idle:.3}");
        DestroyWindow(h);
    }
}

pub(super) unsafe fn preview_ready(h: HWND) {
    let ready = PREVIEW_JOB.with_borrow_mut(|job| {
        let result = job.as_ref()?.result.try_recv();
        if matches!(result, Err(mpsc::TryRecvError::Empty)) {
            return None;
        }
        Some((job.take()?, result))
    });
    let Some((job, result)) = ready else {
        return;
    };
    if !active() {
        return;
    }
    DATA.with_borrow_mut(|d| {
        if let Some(db) = &d.db {
            if d.preview_id()
                .and_then(|id| db.large_preview_file(id))
                .as_ref()
                == Some(&job.file)
            {
                match result {
                    Ok(Ok(content)) => db.cache_preview(job.file.id, content),
                    _ => d.failed_preview = Some(job.file),
                }
            }
        }
        // If the user selected another image during the read, start only
        // that latest request on the next paint.
        d.dirty = true;
    });
    InvalidateRect(h, null(), 0);
}

#[test]
fn cold_preview_worker_skips_stale_selection_and_closed_history() {
    let folder = std::env::temp_dir().join(format!(
        "fd-preview-worker-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&folder).unwrap();
    let mut store = Store::open(folder.clone()).unwrap();
    for red in [30, 70] {
        store
            .insert(Content::Image {
                width: 1024,
                height: 1024,
                bgra: [5, 9, red, 255].repeat(1024 * 1024),
            })
            .unwrap();
    }
    let ids: Vec<_> = store.entries.iter().map(|entry| entry.id).collect();
    drop(store);
    DATA.set(History {
        db: Some(Store::open(folder.clone()).unwrap()),
        ids: ids.clone(),
        ..Default::default()
    });
    unsafe {
        let hwnd = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            10,
            10,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        assert!(!hwnd.is_null());
        WIN.set(hwnd);
        OPEN.set(true);
        let start = |id| {
            DATA.with_borrow(|d| {
                assert!(matches!(
                    visible_preview(d.db.as_ref().unwrap(), id, None),
                    Ok(None)
                ));
            })
        };
        let cached = |id| DATA.with_borrow(|d| d.db.as_ref().unwrap().cached_preview(id));
        let finish = || {
            let deadline = GetTickCount64() + 10_000;
            let mut msg: MSG = zeroed();
            while PeekMessageW(&mut msg, hwnd, PREVIEW_READY, PREVIEW_READY, PM_REMOVE) == 0 {
                assert!(GetTickCount64() < deadline, "preview did not finish");
                std::thread::sleep(std::time::Duration::from_millis(4));
            }
            preview_ready(hwnd);
        };
        start(ids[0]);
        DATA.with_borrow_mut(|d| d.choose(1));
        start(ids[1]);
        assert_eq!(
            PREVIEW_JOB.with_borrow(|job| job.as_ref().unwrap().file.id),
            ids[0]
        );
        finish();
        assert!(cached(ids[0]).is_none() && cached(ids[1]).is_none());
        start(ids[1]);
        OPEN.set(false);
        finish();
        assert!(cached(ids[1]).is_none());
        OPEN.set(true);
        start(ids[1]);
        finish();
        assert!(
            matches!(cached(ids[1]), Some(Content::Image {bgra,..}) if bgra[..4]==[5,9,30,255])
        );
        OPEN.set(false);
        WIN.set(null_mut());
        DestroyWindow(hwnd);
    }
    DATA.set(History::default());
    std::fs::remove_dir_all(folder).unwrap();
}

thread_local! {
    static GIF:std::cell::RefCell<Option<(u64,crate::gif_clip::Player)>>=const{std::cell::RefCell::new(None)};
}
fn gif_stop() {
    if GIF.take().is_some() && !WIN.get().is_null() {
        unsafe {
            KillTimer(WIN.get(), crate::gif_clip::PLAY);
        }
    }
}
fn gif_preview(db: &Store, id: u64) -> Option<Image> {
    GIF.with_borrow_mut(|slot| {
        if slot.as_ref().map(|(key, _)| *key) != Some(id) {
            let p = crate::gif_clip::Player::new(db.gif(id).ok()??, true).ok()?;
            unsafe {
                SetTimer(WIN.get(), crate::gif_clip::PLAY, p.delay, None);
            }
            *slot = Some((id, p));
        }
        let p = &slot.as_ref()?.1;
        Some(thumbnail(p.width, p.height, &p.pixels))
    })
}
pub fn sync(ui: &Panel) {
    ui.set_editing_history(draft::active());
    if !active() {
        if ui.get_show_history() {
            ui.set_show_history(false);
            ui.set_preview_lines(ModelRc::default());
            ui.set_records(ModelRc::default());
            ui.set_thumbnail(Image::default());
        }
        return;
    }
    DATA.with_borrow_mut(|d| {
        if !d.dirty && ui.get_show_history() {
            return;
        }
        d.dirty = false;
        let page = d.pos / ROWS_PER_PAGE;
        let mut rows = Vec::new();
        let mut lines = Vec::<SharedString>::new();
        let mut preview = Image::default();
        let mut preview_status = None;
        let mut fixed = false;
        let mut pic = false;
        let mut preview_picture = false;
        let hover_index = d.hover_index();
        let preview_id = d.preview_id();
        if GIF.with_borrow(|s| s.as_ref().is_some_and(|(id, _)| Some(*id) != preview_id)) {
            gif_stop()
        }
        if let Some(db) = &d.db {
            for &id in d.ids.iter().skip(page * ROWS_PER_PAGE).take(ROWS_PER_PAGE) {
                if let Some(e) = db.entries.iter().find(|e| e.id == id) {
                    let caption = match e.dims {
                        Some(_) if db.is_gif(id) => e.summary.clone(),
                        Some((w, h)) if language::english() => format!("Image {w} × {h}"),
                        _ => e.summary.split_whitespace().collect::<Vec<_>>().join(" "),
                    };
                    rows.push(HistoryRow {
                        title: caption.into(),
                        picture: e.dims.is_some(),
                        pinned: e.pinned,
                    });
                    if d.id() == Some(id) {
                        fixed = e.pinned;
                        pic = e.dims.is_some();
                    }
                    if preview_id == Some(id) {
                        if e.dims.is_none() {
                            let chars: Vec<_> = e
                                .summary
                                .chars()
                                .take(if hover_index.is_some() { 0 } else { 108 })
                                .collect();
                            for part in chars.chunks(12) {
                                lines.push(
                                    part.iter()
                                        .map(|c| if c.is_control() { ' ' } else { *c })
                                        .collect::<String>()
                                        .into(),
                                );
                            }
                        } else {
                            preview_picture = true;
                            if db.is_gif(id) {
                                if let Some(frame) = gif_preview(db, id) {
                                    preview = frame
                                } else {
                                    preview_status = Some("GIF 读取失败")
                                }
                            } else {
                                match visible_preview(db, id, d.failed_preview.as_ref()) {
                                    Ok(Some(Content::Image {
                                        width,
                                        height,
                                        bgra,
                                    })) => {
                                        preview = thumbnail(width, height, &bgra);
                                    }
                                    Ok(None) => preview_status = Some("正在读取图片预览…"),
                                    _ => preview_status = Some("图片读取失败"),
                                }
                            }
                        }
                    }
                }
            }
        }
        ui.set_records(ModelRc::new(VecModel::from(rows)));
        ui.set_cursor_index(if d.ids.is_empty() {
            -1
        } else {
            (d.pos % ROWS_PER_PAGE) as i32
        });
        ui.set_kind(d.kind as i32);
        ui.set_amount(d.ids.len() as i32);
        ui.set_paging(
            format!(
                "{} / {}",
                page + 1,
                d.ids.len().div_ceil(ROWS_PER_PAGE).max(1)
            )
            .into(),
        );
        let status = if d.status == "双击或 Enter 粘贴" {
            preview_status.unwrap_or(d.status)
        } else {
            d.status
        };
        ui.set_feedback(language::history_status(status).into());
        ui.set_thumbnail(preview);
        ui.set_preview_lines(ModelRc::new(VecModel::from(lines)));
        ui.set_is_image(pic);
        ui.set_preview_picture(preview_picture);
        ui.set_history_hover(hover_index.map_or(-1, |row| row as i32));
        ui.set_history_preview_actions(preview_id == d.id());
        ui.set_history_drop(DROP_ROW.get());
        ui.set_is_fixed(fixed);
        ui.set_show_history(true);
    });
}
pub unsafe fn notify(h: HWND) {
    if GetClipboardSequenceNumber() == OWN.get() {
        return;
    }
    RETRIES.set(3);
    SetTimer(h, 61, 35, None);
}
pub unsafe fn record_own(h: HWND, c: Content) {
    OWN.set(GetClipboardSequenceNumber());
    if STATE.with_borrow(|s| s.clip) {
        update(h, |d| {
            if let Some(db) = &mut d.db {
                if db.insert(c).is_err() {
                    d.status = "截图已复制，历史写入失败"
                } else {
                    if !active() {
                        db.trim_previews();
                    }
                    d.status = if db.trimmed > 0 {
                        "已保存，已清理旧记录"
                    } else {
                        "已保存"
                    };
                    d.rebuild(None);
                }
            }
        });
    }
}
pub unsafe fn copy_gif(h: HWND, bytes: &[u8]) -> Result<(), &'static str> {
    crate::gif_clip::publish(h, bytes, || true)?;
    OWN.set(GetClipboardSequenceNumber());
    let mut status = "GIF 已复制";
    if STATE.with_borrow(|s| s.clip) {
        update(h, |d| {
            if d.db.as_mut().is_some_and(|db| db.insert_gif(bytes).is_ok()) {
                d.rebuild(None);
            } else {
                status = "已复制，GIF 历史写入失败";
            }
            d.status = status;
        });
    }
    crate::resident::paste_notice(h, status);
    Ok(())
}
pub unsafe fn timer(h: HWND, n: usize) -> bool {
    if n == crate::gif_clip::CLEAN {
        crate::gif_clip::sweep(h);
        return true;
    }
    if n == crate::gif_clip::PLAY {
        KillTimer(h, n);
        if active()
            && GIF.with_borrow_mut(|slot| {
                let Some((_, p)) = slot else { return false };
                if p.advance().is_err() {
                    return false;
                }
                SetTimer(h, n, p.delay, None);
                true
            })
        {
            DATA.with_borrow_mut(|d| d.dirty = true);
            InvalidateRect(h, null(), 0);
        } else {
            gif_stop()
        }
        return true;
    }
    if rich_editor::timer(h, n) {
        return true;
    }
    if hover::timer(h, n) {
        return true;
    }
    if n == PASTE_TIMER {
        finish_shortcut(h);
        return true;
    }
    if n == 62 {
        KillTimer(h, 62);
        if DATA.with_borrow(|d| d.confirm.is_some()) {
            update(h, |d| d.status = "双击或 Enter 粘贴");
        }
        return true;
    }
    if n != 61 {
        return false;
    }
    KillTimer(h, 61);
    if !STATE.with_borrow(|s| s.clip) || GetClipboardSequenceNumber() == OWN.get() {
        return true;
    }
    match clipio::read_full(h, true) {
        Ok(Some((c, formats))) => update(h, |d| {
            let current = d.id();
            if let Some(db) = &mut d.db {
                if db.insert_full(c, formats, false).is_ok() {
                    if !active() {
                        db.trim_previews();
                    }
                    d.status = if db.trimmed > 0 {
                        "已保存，已清理旧记录"
                    } else {
                        "已保存"
                    };
                    d.rebuild(current);
                } else {
                    d.status = "保存失败，请检查磁盘"
                }
            }
        }),
        Ok(None) => {}
        Err(_) if RETRIES.get() > 0 => {
            RETRIES.set(RETRIES.get() - 1);
            SetTimer(h, 61, 80, None);
        }
        Err(e) => update(h, |d| d.status = e),
    }
    true
}
pub(super) unsafe fn focus_of(target: HWND) -> HWND {
    if target.is_null() {
        return null_mut();
    }
    let tid = GetWindowThreadProcessId(target, null_mut());
    let mut info: GUITHREADINFO = zeroed();
    info.cbSize = size_of::<GUITHREADINFO>() as u32;
    if tid == 0
        || GetGUIThreadInfo(tid, &mut info) == 0
        || info.hwndActive != target
        || info.hwndFocus.is_null()
        || GetAncestor(info.hwndFocus, GA_ROOT) != target
    {
        return null_mut();
    }
    info.hwndFocus
}
unsafe fn native_edit(field: HWND) -> Option<bool> {
    let mut name = [0u16; 64];
    let len = GetClassNameW(field, name.as_mut_ptr(), name.len() as i32);
    if len <= 0 {
        return None;
    }
    let class = String::from_utf16_lossy(&name[..len as usize]).to_ascii_lowercase();
    Some(matches!(
        class.as_str(),
        "edit" | "richedit" | "richedit20a" | "richedit20w" | "richedit50w" | "richeditd2dpt"
    ))
}

unsafe fn valid_field(target: HWND, field: HWND) -> bool {
    if target.is_null() || field.is_null() || GetAncestor(field, GA_ROOT) != target {
        return false;
    }
    // Disabled parents do not necessarily clear the child's own enabled flag.
    let mut current = field;
    for _ in 0..128 {
        if current.is_null() || IsWindowEnabled(current) == 0 {
            return false;
        }
        if current == target {
            let Some(edit) = native_edit(field) else {
                return false;
            };
            // ES_READONLY has other meanings on unrelated window classes.
            return !edit || GetWindowLongW(field, GWL_STYLE) & 0x0800 == 0;
        }
        current = GetAncestor(current, GA_PARENT);
    }
    false
}

unsafe fn visible_target(target: HWND, field: HWND) -> bool {
    valid_field(target, field) && IsWindowVisible(field) != 0 && IsIconic(target) == 0
}
#[cfg(test)]
unsafe fn same_field(target: HWND, field: HWND) -> bool {
    valid_field(target, field) && focus_of(target) == field
}
pub(super) unsafe fn same_target(h: HWND, target: HWND, pid: u32) -> bool {
    let mut current = 0;
    !target.is_null()
        && target != h
        && target != GetShellWindow()
        && target != GetDesktopWindow()
        && pid != 0
        && GetWindowThreadProcessId(target, &mut current) != 0
        && current == pid
}

fn unchanged(h: HWND, seq: u32, owner: HWND, current: u32) -> bool {
    seq != 0 && seq == current && owner == h && !h.is_null()
}

unsafe fn paste(h: HWND) {
    paste_mode(h, false)
}
unsafe fn paste_mode(h: HWND, plain: bool) {
    let before = GetClipboardSequenceNumber();
    if !plain {
        if let Some(result) = DATA.with_borrow(|d| {
            let db = d.db.as_ref()?;
            let id = d.id()?;
            db.is_gif(id).then(|| db.gif(id))
        }) {
            match result {
                Ok(Some(bytes)) => paste_origin_inner(
                    h,
                    Content::Text(String::new()),
                    &Default::default(),
                    before,
                    None,
                    Some(&bytes),
                ),
                _ => update(h, |d| d.status = "GIF 读取失败"),
            }
            return;
        }
    }
    match DATA.with_borrow(|d| d.paste_selection(plain)) {
        Ok((item, formats)) => {
            if plain {
                if let (Some(range), Content::Text(text)) = (PASTE_RANGE.get(), &item) {
                    if range.allows_direct_insert() && text.encode_utf16().count() <= 65535 {
                        return paste_direct(h, range, text);
                    }
                }
            }
            paste_full(h, item, &formats, before)
        }
        Err(message) => update(h, |d| d.status = message),
    }
}
unsafe fn paste_direct(h: HWND, range: suggest::text::Selection, text: &str) {
    #[cfg(test)]
    use crate::panel_fixture::{
        fixture_activate as SetForegroundWindow, fixture_foreground as GetForegroundWindow,
    };
    let (target, pid) = STATE.with_borrow(|s| (s.target, s.target_pid));
    let field = PASTE_FOCUS.get();
    let usable = || same_target(h, target, pid) && visible_target(target, field);
    if !active() || GetForegroundWindow() != h || !usable() {
        update(h, |d| d.status = "原窗口已变化，未粘贴");
        return;
    }
    SetForegroundWindow(target);
    let result = range.insert_plain(text, || {
        usable() && focus_of(target) == field && GetForegroundWindow() == target
    });
    match result {
        Ok(()) => {
            if IsWindowVisible(h) != 0 {
                ShowWindow(h, SW_HIDE);
            }
        }
        Err(msg) if active() && GetForegroundWindow() == h => update(h, |d| d.status = msg),
        Err(msg) => resident::paste_notice(h, msg),
    }
}
unsafe fn paste_item(h: HWND, item: Content, before: u32) {
    paste_full(h, item, &crate::store::rich::Formats::default(), before)
}
// A delayed global Ctrl+V can land in an unrelated foreground window.
// For native text controls only address the original HWND. Never retry a timeout.
pub(crate) unsafe fn send_native_paste(field: HWND, ready: impl FnOnce() -> bool) -> Option<bool> {
    if !ready() {
        return None;
    }
    let mut ignored = 0usize;
    Some(
        SendMessageTimeoutW(
            field,
            WM_PASTE,
            0,
            0,
            SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT,
            750,
            &mut ignored,
        ) != 0,
    )
}

unsafe fn range_unchanged(
    target: HWND,
    field: HWND,
    original: Option<suggest::text::Selection>,
) -> bool {
    original.is_none() || suggest::text::paste_range(target, field) == original
}

unsafe fn checked_native_paste(
    field: HWND,
    original: Option<suggest::text::Selection>,
    item: &Content,
    formatted: bool,
    ready: impl FnOnce() -> bool,
) -> Result<Option<bool>, &'static str> {
    // WM_PASTE has no success return value. A plain Edit can silently
    // discard an image or transform text even when the message was delivered.
    // Check the class independently: password fields have no saved range.
    let mut name = [0u16; 64];
    let len = GetClassNameW(field, name.as_mut_ptr(), name.len() as i32);
    if len <= 0 {
        return Err("已复制，原输入框已关闭");
    }
    if String::from_utf16_lossy(&name[..len as usize]).eq_ignore_ascii_case("edit") {
        let Content::Text(text) = item else {
            return Err("图片已复制，纯文本框不支持图片");
        };
        let style = GetWindowLongW(field, GWL_STYLE);
        if style & ES_MULTILINE == 0 && text.contains(['\r', '\n']) {
            return Err("已复制，多行内容未粘贴到单行输入框");
        }
        if style & ES_NUMBER != 0 && !text.bytes().all(|b| b.is_ascii_digit()) {
            return Err("已复制，数字输入框仅接受 0 至 9");
        }
        if (style & ES_UPPERCASE != 0 && text.chars().any(char::is_lowercase))
            || (style & ES_LOWERCASE != 0 && text.chars().any(char::is_uppercase))
        {
            return Err("已复制，输入框会改变字母大小写，未自动粘贴");
        }
    }
    // A timeout, masked input or legacy control can leave us without a
    // snapshot. Current focus alone cannot establish the original caret.
    let range = original.ok_or("已复制，无法核实原光标位置，请手动粘贴")?;
    if let Content::Text(text) = item {
        // RTF/HTML may have a different length from the plain fallback.
        if !formatted || !range.is_rich() {
            range.check_clipboard_text(text)?;
        }
    }
    let delivered = send_native_paste(field, ready);
    if delivered == Some(true) {
        // Some fixed-width controls accept a prefix even below EM_GETLIMITTEXT.
        // Never retry a partial write or restore over a user's intervening edit.
        return Ok(Some(match item {
            Content::Text(text) => range.paste_extent_matches(text, formatted),
            Content::Image { .. } => range.image_paste_matches(),
        }));
    }
    Ok(delivered)
}

unsafe fn paste_full(h: HWND, item: Content, formats: &crate::store::rich::Formats, before: u32) {
    paste_to_origin(h, item, formats, before, None)
}

unsafe fn paste_to_origin(
    h: HWND,
    item: Content,
    formats: &crate::store::rich::Formats,
    before: u32,
    editor_private: Option<bool>,
) {
    paste_origin_inner(h, item, formats, before, editor_private, None)
}
unsafe fn paste_origin_inner(
    h: HWND,
    item: Content,
    formats: &crate::store::rich::Formats,
    before: u32,
    editor_private: Option<bool>,
    gif: Option<&[u8]>,
) {
    let from_editor = editor_private.is_some();
    #[cfg(test)]
    if crate::panel_fixture::PASTE_PROBE.with_borrow(|v| v.is_some()) {
        crate::panel_fixture::PASTE_PROBE.with_borrow_mut(|v| v.as_mut().unwrap().push(item));
        return;
    }
    #[cfg(test)]
    assert!(
        crate::panel_fixture::PASTE_FIELD.get().is_null(),
        "unexpected clipboard fallback"
    );
    if PENDING_SHORTCUT.get().is_some() {
        return;
    }
    let (target, pid) = STATE.with_borrow(|s| (s.target, s.target_pid));
    // Activation can synchronously hide history and clear its thread-local state.
    let field = PASTE_FOCUS.get();
    let original = PASTE_RANGE.get();
    if !from_editor && !range_unchanged(target, field, original) {
        update(h, |d| d.status = "原选区已变化，未复制或粘贴");
        return;
    }
    let current = || {
        active()
            && (from_editor || GetForegroundWindow() == h)
            && before == GetClipboardSequenceNumber()
    };
    let write = if let Some(bytes) = gif {
        crate::gif_clip::publish(h, bytes, current)
    } else if editor_private == Some(true) {
        clipio::write_private_paste(h, &item, formats, current)
    } else {
        clipio::write_paste(
            h,
            &item,
            formats,
            original.is_some_and(|r| r.is_rich()),
            current,
        )
    };
    if let Err(e) = write {
        report_paste(h, e);
        return;
    }
    let seq = GetClipboardSequenceNumber();
    let ours = || unchanged(h, seq, GetClipboardOwner(), GetClipboardSequenceNumber());
    if ours() {
        OWN.set(seq);
    }
    // The separate editor has already closed. Never redirect to whichever
    // window happens to be active, or overwrite a changed selection.
    if from_editor && !range_unchanged(target, field, original) {
        report_paste(h, "已复制，原光标或选区已变化，请手动粘贴");
        return;
    }
    // Activation may synchronously hide the popup or change clipboard data.
    let mut uncertain = false;
    let mut refused = Some("已复制，未找到原输入位置");
    if same_target(h, target, pid)
        && visible_target(target, field)
        && ours()
        && (from_editor || GetForegroundWindow() == h)
    {
        refused = None;
        let ready = || {
            same_target(h, target, pid)
                && visible_target(target, field)
                && focus_of(target) == field
                && ours()
        };
        let sent = match if gif.is_some() {
            Some(false)
        } else {
            native_edit(field)
        } {
            Some(true) => {
                SetForegroundWindow(target);
                let formatted = !formats.html.is_empty() || !formats.rtf.is_empty();
                match checked_native_paste(field, original, &item, formatted, || {
                    range_unchanged(target, field, original)
                        && ready()
                        && GetForegroundWindow() == target
                }) {
                    Err(reason) => {
                        refused = Some(reason);
                        false
                    }
                    Ok(Some(false)) => {
                        uncertain = true;
                        false
                    }
                    Ok(result) => result == Some(true),
                }
            }
            Some(false) => {
                // Cross-process activation and focus restoration are asynchronous.
                // Let the target process its activation before sending input.
                if SetTimer(h, PASTE_TIMER, 15, None) != 0 {
                    PENDING_SHORTCUT.set(Some(PendingShortcut {
                        target,
                        pid,
                        field,
                        sequence: seq,
                        deadline: GetTickCount64().saturating_add(if from_editor {
                            900
                        } else {
                            PASTE_FOCUS_TIMEOUT_MS
                        }),
                        ready_since: None,
                        from_editor,
                        #[cfg(any(feature = "slint-ui", feature = "d2d"))]
                        word_image: matches!(item, Content::Image { .. })
                            && word_paste::matches(target, field),
                    }));
                    // WM_ACTIVATE may run inside SetForegroundWindow.
                    SetForegroundWindow(target);
                    return;
                }
                false
            }
            None => false,
        };
        if sent {
            if IsWindowVisible(h) != 0 {
                ShowWindow(h, SW_HIDE);
            }
            return;
        }
    }
    let message = if uncertain {
        "未能确认粘贴，请先检查原输入框"
    } else if ours() {
        refused.unwrap_or("已复制，请手动粘贴")
    } else {
        "剪贴板已变化，未自动粘贴"
    };
    report_paste(h, message);
}

unsafe fn finish_shortcut(h: HWND) {
    let Some(pending) = PENDING_SHORTCUT.get() else {
        KillTimer(h, PASTE_TIMER);
        return;
    };
    let PendingShortcut {
        target,
        pid,
        field,
        sequence,
        deadline,
        ready_since,
        ..
    } = pending;
    let ours = || {
        unchanged(
            h,
            sequence,
            GetClipboardOwner(),
            GetClipboardSequenceNumber(),
        )
    };
    let viable = || same_target(h, target, pid) && visible_target(target, field) && ours();
    let foreground = GetForegroundWindow();
    let focus = if foreground == target {
        focus_of(target)
    } else {
        null_mut()
    };
    // Web-based editors may activate the frame before the document child.
    // Only wait for an ancestor. Never redirect input to a sibling field.
    let handoff = if pending.from_editor
        && foreground == target
        && !focus.is_null()
        && IsChild(focus, field) != 0
    {
        PasteFocus::Waiting
    } else {
        paste_focus(h, target, field, foreground, focus)
    };
    let now = GetTickCount64();
    let within_deadline = now < deadline;
    // Poll focus, never the keystroke. If attention moves to a third window,
    // abandon the request instead of stealing focus or pasting into that window.
    if within_deadline && viable() {
        if handoff == PasteFocus::Waiting {
            PENDING_SHORTCUT.set(Some(PendingShortcut {
                ready_since: None,
                ..pending
            }));
            return;
        }
        if handoff == PasteFocus::Ready {
            // The window can report its edit HWND before completing activation.
            // Also wait for the double-click's button release before typing.
            let ready_since = ready_since.unwrap_or(now);
            let settle = if pending.from_editor {
                150
            } else {
                PASTE_FOCUS_SETTLE_MS
            };
            if now.saturating_sub(ready_since) < settle
                || GetAsyncKeyState(VK_LBUTTON as i32) < 0
                || (pending.from_editor
                    && [VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN]
                        .iter()
                        .any(|&key| GetAsyncKeyState(key as i32) < 0))
            {
                PENDING_SHORTCUT.set(Some(PendingShortcut {
                    ready_since: Some(ready_since),
                    ..pending
                }));
                return;
            }
        }
    }
    PENDING_SHORTCUT.set(None);
    KillTimer(h, PASTE_TIMER);
    let sent = within_deadline && handoff == PasteFocus::Ready && viable() && {
        #[cfg(any(feature = "slint-ui", feature = "d2d"))]
        if pending.word_image {
            word_paste::start(h, pending)
        } else {
            actions::ctrl_key(target, b'V', || viable() && focus_of(target) == field)
        }
        #[cfg(not(any(feature = "slint-ui", feature = "d2d")))]
        actions::ctrl_key(target, b'V', || viable() && focus_of(target) == field)
    };
    if GetForegroundWindow() != h && IsWindowVisible(h) != 0 {
        SetWindowPos(
            h,
            null_mut(),
            0,
            0,
            0,
            0,
            SWP_HIDEWINDOW | SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER,
        );
    }
    if sent {
        return;
    }
    report_paste(
        h,
        if !ours() {
            "剪贴板已变化，未自动粘贴"
        } else if !within_deadline || handoff != PasteFocus::Ready {
            "已复制，未恢复原输入焦点"
        } else {
            "已复制，未能发送粘贴快捷键"
        },
    );
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum PasteFocus {
    Waiting,
    Ready,
    Changed,
}

fn paste_focus(
    popup: HWND,
    target: HWND,
    field: HWND,
    foreground: HWND,
    focus: HWND,
) -> PasteFocus {
    if foreground.is_null() || foreground == popup {
        // The popup hides while Windows is still activating the original app.
        return PasteFocus::Waiting;
    }
    if foreground == target {
        if focus.is_null() {
            return PasteFocus::Waiting;
        }
        if focus == field {
            return PasteFocus::Ready;
        }
    }
    PasteFocus::Changed
}

#[test]
fn paste_focus_allows_a_foreground_gap_but_rejects_another_window_or_field() {
    let [popup, target, field, other] = [1usize, 2, 3, 4].map(|id| id as HWND);
    let classify = |foreground, focus| paste_focus(popup, target, field, foreground, focus);
    assert_eq!(classify(popup, null_mut()), PasteFocus::Waiting);
    assert_eq!(classify(null_mut(), null_mut()), PasteFocus::Waiting);
    assert_eq!(classify(target, null_mut()), PasteFocus::Waiting);
    assert_eq!(classify(target, field), PasteFocus::Ready);
    assert_eq!(classify(target, other), PasteFocus::Changed);
    assert_eq!(classify(other, field), PasteFocus::Changed);
}

unsafe fn report_paste(h: HWND, message: &'static str) {
    if active() && GetForegroundWindow() == h {
        update(h, |d| d.status = message);
    } else {
        resident::paste_notice(h, language::history_status(message));
    }
}

#[cfg(any(feature = "slint-ui", feature = "d2d"))]
pub(super) unsafe fn word_paste_failed(h: HWND, sequence: u32) {
    if OWN.get() == sequence {
        report_paste(h, "Word 未能回贴图片，请检查原文档");
    }
}

#[test]
fn paste_focus_changed_inside_window() {
    unsafe {
        let root = CreateWindowExW(
            0,
            windows_sys::w!("STATIC"),
            null(),
            WS_POPUP,
            0,
            0,
            80,
            80,
            null_mut(),
            null_mut(),
            null_mut(),
            null(),
        );
        let make = |style: i32| {
            CreateWindowExW(
                0,
                windows_sys::w!("EDIT"),
                null(),
                WS_CHILD | style as u32,
                0,
                0,
                40,
                30,
                root,
                null_mut(),
                null_mut(),
                null(),
            )
        };
        let first = make(0);
        let second = make(0);
        assert!(!root.is_null() && !first.is_null() && !second.is_null());
        let check = |field, item| checked_native_paste(field, None, &item, false, || false);
        assert!(check(
            first,
            Content::Image {
                width: 1,
                height: 1,
                bgra: vec![0; 4]
            }
        )
        .unwrap_err()
        .contains("图片"));
        assert!(check(first, Content::Text("甲\n乙".into()))
            .unwrap_err()
            .contains("单行"));
        for (style, allow, refuse, reason) in [
            (ES_NUMBER, "0123", "12.5", "数字"),
            (ES_UPPERCASE, "甲ABC", "甲AbC", "大小写"),
            (ES_LOWERCASE, "乙abc", "É", "大小写"),
        ] {
            let field = make(style);
            assert!(!field.is_null());
            assert!(check(field, Content::Text(allow.into()))
                .unwrap_err()
                .contains("原光标"));
            assert!(check(field, Content::Text(refuse.into()))
                .unwrap_err()
                .contains(reason));
            // Off-screen controls exercise selection checks without reading the clipboard.
            SetWindowPos(
                root,
                null_mut(),
                -30000,
                -30000,
                0,
                0,
                SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER,
            );
            ShowWindow(root, SW_SHOWNOACTIVATE);
            ShowWindow(field, SW_SHOWNOACTIVATE);
            SetWindowTextW(field, windows_sys::w!("1234"));
            SendMessageW(field, 0xc5, 4, 0); // EM_SETLIMITTEXT
            SendMessageW(field, 0xb1, 1, 3); // EM_SETSEL
            let original = suggest::text::paste_range(root, field).unwrap();
            assert!(!original.allows_direct_insert());
            let attempt = |value: &str| {
                checked_native_paste(
                    field,
                    Some(original),
                    &Content::Text(value.into()),
                    false,
                    || false,
                )
            };
            assert_eq!(attempt("56"), Ok(None));
            assert!(attempt("567").unwrap_err().contains("字数限制"));
            assert!(range_unchanged(root, field, Some(original)));
            SendMessageW(field, 0xb1, 2, 2);
            assert!(!range_unchanged(root, field, Some(original)));
            ShowWindow(root, SW_HIDE);
        }
        // Supply a known replacement in place of the system clipboard.
        unsafe extern "system" fn simulated_paste(
            h: HWND,
            msg: u32,
            w: usize,
            l: isize,
            _id: usize,
            ctx: usize,
        ) -> isize {
            if msg == WM_PASTE {
                let count = &*(ctx as *const Cell<u32>);
                count.set(count.get() + 1);
                if count.get() == 1 {
                    SendMessageW(h, 0xc2, 1, windows_sys::w!("🚀A") as isize);
                } else if count.get() == 2 {
                    SendMessageW(h, 0xc2, 1, windows_sys::w!("🚀") as isize);
                } else if count.get() == 4 {
                    SendMessageW(h, 0xc2, 1, windows_sys::w!("WWWWWWWWWWWWWWWW") as isize);
                }
                return 0;
            }
            DefSubclassProc(h, msg, w, l)
        }
        let field = make(ES_AUTOHSCROLL);
        let attempts = Cell::new(0u32);
        assert_ne!(
            SetWindowSubclass(
                field,
                Some(simulated_paste),
                1,
                &attempts as *const _ as usize
            ),
            0
        );
        ShowWindow(root, SW_SHOWNOACTIVATE);
        ShowWindow(field, SW_SHOWNOACTIVATE);
        for (i, accepted) in [true, false, false].into_iter().enumerate() {
            SetWindowTextW(field, windows_sys::w!("12345"));
            SendMessageW(field, 0xb1, 1, 3);
            let before = suggest::text::paste_range(root, field).unwrap();
            assert_eq!(
                checked_native_paste(
                    field,
                    Some(before),
                    &Content::Text("🚀A".into()),
                    false,
                    || true
                ),
                Ok(Some(accepted))
            );
            assert_eq!(attempts.get(), i as u32 + 1);
        }
        DestroyWindow(field);
        // Give the real fixed-width Edit the entire string. Its pixel limit
        // is independent of the character limit reported by EM_GETLIMITTEXT.
        let narrow = make(0);
        ShowWindow(narrow, SW_SHOWNOACTIVATE);
        assert_ne!(
            SetWindowSubclass(
                narrow,
                Some(simulated_paste),
                1,
                &attempts as *const _ as usize
            ),
            0
        );
        let before = suggest::text::paste_range(root, narrow).unwrap();
        let value = "W".repeat(16);
        let result =
            checked_native_paste(narrow, Some(before), &Content::Text(value), false, || true);
        let stored = GetWindowTextLengthW(narrow);
        assert!(
            (1..16).contains(&stored),
            "expected clipping, stored {stored}"
        );
        assert_eq!(result, Ok(Some(false)));
        assert_eq!(attempts.get(), 4);
        DestroyWindow(narrow);
        ShowWindow(root, SW_HIDE);
        SetFocus(first);
        let saved = focus_of(root);
        assert_eq!(saved, first);
        assert!(same_field(root, saved));
        assert!(!same_field(root, null_mut()));
        SetFocus(second);
        assert_eq!(focus_of(root), second);
        assert!(!same_field(root, saved));
        SetFocus(first);
        assert!(same_field(root, saved));
        assert!(!visible_target(root, saved));
        SendMessageW(first, 0x00cf, 1, 0); // EM_SETREADONLY
        assert!(!valid_field(root, saved));
        SendMessageW(first, 0x00cf, 0, 0);
        assert!(valid_field(root, saved));
        EnableWindow(root, 0);
        assert!(!valid_field(root, saved));
        EnableWindow(root, 1);
        EnableWindow(first, 0);
        assert!(!valid_field(root, saved));
        DestroyWindow(first);
        assert!(!same_field(root, saved));
        DestroyWindow(root);
    }
}
#[test]
fn paste_cross_process_target() {
    use std::io::{BufRead, Write};
    use std::process::{Command, Stdio};
    const CHILD: &str = "FLOWDECK_TEST_FIELD_CHILD";
    if std::env::var_os(CHILD).is_some() {
        // Consume WM_PASTE without letting the Edit control touch the user's clipboard.
        unsafe extern "system" fn sink(
            h: HWND,
            msg: u32,
            w: usize,
            l: isize,
            _id: usize,
            ctx: usize,
        ) -> isize {
            if msg == WM_PASTE {
                let hits = &*(ctx as *const Cell<u32>);
                hits.set(hits.get() + 1);
                return 0;
            }
            DefSubclassProc(h, msg, w, l)
        }
        unsafe {
            let create = |class, parent: HWND| {
                CreateWindowExW(
                    0,
                    class,
                    null(),
                    if parent.is_null() {
                        WS_POPUP
                    } else {
                        WS_CHILD | WS_VISIBLE
                    },
                    0,
                    0,
                    40,
                    30,
                    parent,
                    null_mut(),
                    null_mut(),
                    null(),
                )
            };
            let root = create(windows_sys::w!("STATIC"), null_mut());
            let group = create(windows_sys::w!("STATIC"), root);
            let first = create(windows_sys::w!("EDIT"), group);
            let second = create(windows_sys::w!("EDIT"), group);
            // A fixed-width single-line control can truncate EM_REPLACESEL.
            for window in [root, group, first] {
                MoveWindow(window, 0, 0, 360, 40, 0);
            }
            assert!(!root.is_null() && !group.is_null() && !first.is_null() && !second.is_null());
            let hits = [Cell::new(0u32), Cell::new(0u32)];
            for (field, counter) in [first, second].into_iter().zip(&hits) {
                assert_ne!(
                    SetWindowSubclass(field, Some(sink), 1, counter as *const _ as usize),
                    0
                );
            }
            if std::env::var_os("FD_VISIBLE_TARGET").is_some() {
                ShowWindow(root, SW_SHOWNOACTIVATE);
            }
            SetFocus(first);
            for line in std::io::stdin().lock().lines() {
                let command = line.unwrap();
                match command.as_str() {
                    "ready" => (),
                    "other" => {
                        SetFocus(second);
                    }
                    "readonly" => {
                        SetFocus(first);
                        SendMessageW(first, 0xcf, 1, 0);
                    }
                    "disabled" => {
                        SendMessageW(first, 0xcf, 0, 0);
                        EnableWindow(group, 0);
                    }
                    "hidden" => {
                        EnableWindow(group, 1);
                        ShowWindow(first, SW_HIDE);
                    }
                    "restored" => {
                        ShowWindow(first, SW_SHOWNOACTIVATE);
                        SetFocus(first);
                    }
                    "closed" => {
                        DestroyWindow(first);
                        SetFocus(second);
                    }
                    "done" => break,
                    _ => panic!("unexpected fixture command"),
                }
                println!(
                    "\nFIELD {} {} {}",
                    root as usize, first as usize, second as usize
                );
                std::io::stdout().flush().unwrap();
                if matches!(command.as_str(), "ready" | "restored") {
                    let count = if command == "ready" { 1 } else { 2 };
                    let until = std::time::Instant::now() + std::time::Duration::from_secs(5);
                    while hits[0].get() < count {
                        let mut msg = zeroed();
                        PeekMessageW(&mut msg, null_mut(), 0, 0, PM_NOREMOVE);
                        assert!(std::time::Instant::now() < until);
                        std::thread::sleep(std::time::Duration::from_millis(1));
                    }
                    assert_eq!(hits[0].get(), count);
                    assert_eq!(hits[1].get(), 0);
                }
            }
            DestroyWindow(root);
        }
        return;
    }
    let mut child = Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            "history::paste_cross_process_target",
            "--nocapture",
        ])
        .env(CHILD, "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    let mut output = std::io::BufReader::new(child.stdout.take().unwrap()).lines();
    let mut saved = null_mut();
    let visible = std::env::var_os("FD_VISIBLE_TARGET").is_some();
    for cmd in [
        "ready", "other", "readonly", "disabled", "hidden", "restored", "closed",
    ] {
        writeln!(input, "{cmd}").unwrap();
        let row = output
            .by_ref()
            .map(Result::unwrap)
            .find(|s| s.starts_with("FIELD "))
            .unwrap();
        let handles: Vec<_> = row
            .split_whitespace()
            .skip(1)
            .map(|n| n.parse::<usize>().unwrap() as HWND)
            .collect();
        let (root, first, second) = (handles[0], handles[1], handles[2]);
        unsafe {
            assert!(same_target(null_mut(), root, child.id()));
            if matches!(cmd, "ready" | "restored") {
                if cmd == "restored" {
                    assert_eq!(saved, first);
                }
                saved = focus_of(root);
                assert_eq!(saved, first);
                assert!(same_field(root, saved));
            } else if matches!(cmd, "other" | "closed") {
                assert_eq!(focus_of(root), second);
                assert!(!same_field(root, saved));
            } else if cmd == "hidden" {
                assert_eq!(IsWindowVisible(saved), 0);
            } else {
                assert!(!valid_field(root, saved), "{cmd}");
            }
            assert_eq!(
                visible_target(root, saved),
                visible && matches!(cmd, "ready" | "other" | "restored")
            );
            let eligible = |pid| {
                same_target(null_mut(), root, pid)
                    && visible_target(root, saved)
                    && focus_of(root) == saved
            };
            assert_eq!(
                eligible(child.id()),
                visible && matches!(cmd, "ready" | "restored")
            );
            assert!(!eligible(std::process::id()));
            if matches!(cmd, "ready" | "restored") {
                assert_eq!(native_edit(saved), Some(true));
                if visible {
                    // The child consumes WM_PASTE. Only the direct plain text path
                    // changes the fixture, without reading or writing the clipboard.
                    let caret = suggest::text::paste_range(root, saved).unwrap();
                    // A missed initial snapshot must not become permission to
                    // paste at whatever position the responding child has now.
                    assert!(checked_native_paste(
                        saved,
                        None,
                        &Content::Text("未定位".into()),
                        false,
                        || panic!("missing original range must not dispatch WM_PASTE"),
                    )
                    .unwrap_err()
                    .contains("原光标"));
                    assert!(range_unchanged(root, saved, Some(caret)));
                    caret
                        .insert_plain("测试🚀", || eligible(child.id()))
                        .unwrap();
                    assert!(!range_unchanged(root, saved, Some(caret)));
                    assert_eq!(
                        send_native_paste(saved, || range_unchanged(root, saved, Some(caret))
                            && eligible(child.id())),
                        None
                    );
                    let mut text = [0u16; 32];
                    let len =
                        SendMessageW(saved, WM_GETTEXT, text.len(), text.as_mut_ptr() as isize);
                    assert_eq!(String::from_utf16_lossy(&text[..len as usize]), "测试🚀");
                    SendMessageW(saved, 0xb1, 0, 2); // EM_SETSEL
                    let selected = suggest::text::paste_range(root, saved).unwrap();
                    let limit = SendMessageW(saved, 0xd5, 0, 0);
                    SendMessageW(saved, 0xc5, 4, 0); // EM_SETLIMITTEXT
                    assert!(selected.check_clipboard_text("🚀").is_ok());
                    let reject = |value: &str| {
                        checked_native_paste(
                            saved,
                            Some(selected),
                            &Content::Text(value.into()),
                            false,
                            || panic!("rejected input must not reach WM_PASTE"),
                        )
                        .unwrap_err()
                    };
                    assert!(reject("🚀a").contains("限制"));
                    for lines in ["a\nb", "a\rb", "a\r\nb"] {
                        assert!(reject(lines).contains("单行"));
                    }
                    SendMessageW(saved, 0xc5, limit as usize, 0);
                    // Another program refreshed the document but restored the
                    // same selection. Neither Enter nor F3 may replace it.
                    SendMessageW(saved, WM_SETTEXT, 0, windows_sys::w!("已刷新🚀") as isize);
                    SendMessageW(saved, 0xb1, 0, 2);
                    assert!(!range_unchanged(root, saved, Some(selected)));
                    assert!(selected.insert_plain("错误", || true).is_err());
                    let len =
                        SendMessageW(saved, WM_GETTEXT, text.len(), text.as_mut_ptr() as isize);
                    assert_eq!(String::from_utf16_lossy(&text[..len as usize]), "已刷新🚀");
                    SendMessageW(saved, WM_SETTEXT, 0, windows_sys::w!("测试🚀") as isize);
                    SendMessageW(saved, 0xb1, 0, 1);
                    assert!(!range_unchanged(root, saved, Some(selected)));
                    assert!(selected.insert_plain("错误", || true).is_err());
                    SendMessageW(saved, 0xb1, 0, 2);
                    assert!(range_unchanged(root, saved, Some(selected)));
                    selected
                        .insert_plain("成功", || eligible(child.id()))
                        .unwrap();
                    let len =
                        SendMessageW(saved, WM_GETTEXT, text.len(), text.as_mut_ptr() as isize);
                    assert_eq!(String::from_utf16_lossy(&text[..len as usize]), "成功🚀");
                    SendMessageW(saved, WM_SETTEXT, 0, windows_sys::w!("") as isize);
                    let narrow = suggest::text::paste_range(root, saved).unwrap();
                    let long = "W".repeat(128);
                    let err = narrow
                        .insert_plain(&long, || eligible(child.id()))
                        .unwrap_err();
                    assert!(err.contains("部分文字"));
                    let written = SendMessageW(saved, WM_GETTEXTLENGTH, 0, 0);
                    assert!(written > 0 && written < long.len() as isize);
                    SendMessageW(saved, WM_SETTEXT, 0, windows_sys::w!("") as isize);
                }
                assert_eq!(
                    send_native_paste(saved, || same_field(root, saved)
                        && (!visible || eligible(child.id()))),
                    Some(true)
                );
            } else {
                assert_eq!(send_native_paste(saved, || eligible(child.id())), None);
            }
        }
    }
    writeln!(input, "done").unwrap();
    assert!(child.wait().unwrap().success());
    unsafe {
        assert_eq!(IsWindow(saved), 0);
    }
}

#[test]
fn paste_rejects_swapped_clipboard_and_closed_window() {
    unsafe {
        let make = || {
            CreateWindowExW(
                0,
                windows_sys::w!("STATIC"),
                null(),
                WS_POPUP,
                0,
                0,
                10,
                10,
                null_mut(),
                null_mut(),
                null_mut(),
                null(),
            )
        };
        let h = make();
        let target = make();
        assert!(!target.is_null() && !h.is_null());
        let pid = std::process::id();
        assert!(same_target(h, target, pid));
        assert!(!same_target(h, target, pid + 1));
        assert!(!same_target(h, h, pid));
        assert!(unchanged(h, 7, h, 7));
        assert!(!unchanged(h, 7, h, 8));
        assert!(!unchanged(h, 7, target, 7));
        assert!(!unchanged(h, 0, h, 0));
        assert_ne!(DestroyWindow(target), 0);
        assert!(!same_target(h, target, pid));
        assert_ne!(DestroyWindow(h), 0);
    }
}
unsafe fn stick(h: HWND) {
    let item = DATA.with_borrow(|d| {
        let id = d.id()?;
        let db = d.db.as_ref()?;
        db.entries.iter().find(|e| e.id == id)?.dims?;
        db.read(id).ok()
    });
    if let Some(Content::Image {
        width,
        height,
        bgra,
    }) = item
    {
        let mut r: RECT = zeroed();
        GetWindowRect(h, &mut r);
        ShowWindow(h, SW_HIDE);
        if !pin::show(width, height, bgra, r.left, r.top) {
            STATE.with_borrow_mut(|s| s.notice = "图片贴出失败");
            toggle(h);
        }
    }
}
fn clear_question(total: usize, pinned: usize, all: bool) -> String {
    if language::english() {
        let scope = if all {
            format!("Clear all {total} items, including {pinned} pinned?")
        } else {
            format!(
                "Clear {} unpinned items and keep {pinned} pinned?",
                total - pinned
            )
        };
        return format!("{scope}\n\nThis cannot be undone. The system clipboard and exported backups will not change.");
    }
    let scope = if all {
        format!("清空全部 {total} 条历史，包括 {pinned} 条固定记录？")
    } else {
        format!(
            "清空 {} 条未固定记录，保留 {pinned} 条固定记录？",
            total - pinned
        )
    };
    format!("{scope}\n\n此操作无法撤销。系统剪贴板和已导出的备份不会被清除。")
}
#[test]
fn history_language_labels() {
    language::test_english(true);
    assert!(clear_question(200, 3, false).contains("197 unpinned items and keep 3 pinned"));
    assert!(clear_question(200, 3, true).contains("all 200 items, including 3 pinned"));
    assert_eq!(limit_text(1, "天"), "1 day");
    assert_eq!(limit_text(30, "天"), "30 days");
    assert_eq!(limit_text(200, "条"), "200 items");
    assert_eq!(limit_text(0, "MiB"), "No limit");
    assert_eq!(language::history_status("已删除"), "Deleted");
    language::test_english(false);
    assert_eq!(limit_text(200, "条"), "200 条");
    assert_eq!(language::history_status("已删除"), "已删除");
}
fn limit_choice(mut current: Limits, cmd: usize) -> Option<Limits> {
    match cmd {
        10..=19 => current.count = *COUNTS.get(cmd - 10)?,
        20..=29 => current.mib = *SIZES.get(cmd - 20)?,
        30..=39 => current.days = *AGES.get(cmd - 30)?,
        40 => current = Limits::default(),
        _ => return None,
    }
    Some(current)
}
fn limit_text(value: usize, unit: &str) -> String {
    if value == 0 {
        language::text("不限", "No limit").into()
    } else {
        let unit = match unit {
            "条" if language::english() => "items",
            "天" if language::english() && value == 1 => "day",
            "天" if language::english() => "days",
            _ => unit,
        };
        format!("{value} {unit}")
    }
}
unsafe fn limit_menu(menu: HMENU, limits: Limits) {
    for (base, title, unit, values, current) in [
        (
            10,
            language::text("最近记录", "Recent items"),
            "条",
            COUNTS.as_slice(),
            limits.count,
        ),
        (
            20,
            language::text("磁盘占用", "Storage"),
            "MiB",
            SIZES.as_slice(),
            limits.mib,
        ),
        (
            30,
            language::text("保留时间", "Keep for"),
            "天",
            AGES.as_slice(),
            limits.days,
        ),
    ] {
        let sub = CreatePopupMenu();
        if sub.is_null() {
            continue;
        }
        for (i, &v) in values.iter().enumerate() {
            let label: Vec<u16> = limit_text(v, unit).encode_utf16().chain([0]).collect();
            AppendMenuW(
                sub,
                MF_STRING | if v == current { MF_CHECKED } else { 0 },
                base + i,
                label.as_ptr(),
            );
        }
        let label: Vec<u16> = format!("{title}    {}", limit_text(current, unit))
            .encode_utf16()
            .chain([0])
            .collect();
        if AppendMenuW(menu, MF_POPUP, sub as usize, label.as_ptr()) == 0 {
            DestroyMenu(sub);
        }
    }
    AppendMenuW(
        menu,
        MF_STRING,
        40,
        language::wide!("恢复默认保存设置…", "Reset retention settings…"),
    );
}
unsafe fn configure_limits(h: HWND, old: Limits, limits: Limits) {
    if old == limits {
        return;
    }
    let Ok(removed) = DATA.with_borrow(|d| d.db.as_ref().unwrap().preview_limits(limits)) else {
        update(h, |d| d.status = "读取文件大小失败，未修改");
        return;
    };
    let mut question=format!("最近 {} 条  ·  磁盘 {}  ·  保留时间 {}\n\n只限制未固定的图文。达到任一上限时清理旧记录。固定项不计入限制。\n本次会清理 {} 条记录，删除后无法撤销。",
        limits.count,limit_text(limits.mib,"MiB"),limit_text(limits.days,"天"),removed.len());
    if language::english() {
        question=format!("Recent items: {}  ·  Disk: {}  ·  Age: {}\n\nThe oldest unpinned items are removed when any limit is reached. Pinned items do not count.\nItems to delete now: {}. This cannot be undone.",limits.count,limit_text(limits.mib,"MiB"),limit_text(limits.days,"天"),removed.len());
    }
    if old.days == 0 && limits.days > 0 {
        question.push_str(language::text(
            "\n现有记录从本次开启时开始计时。",
            "\nExisting items will be timed from now.",
        ));
    }
    question.push_str(language::text(
        "\n\n是否应用新设置？",
        "\n\nApply these settings?",
    ));
    let wide: Vec<u16> = question.encode_utf16().chain([0]).collect();
    if MessageBoxW(
        h,
        wide.as_ptr(),
        language::wide!("FlowDeck · 保存设置", "FlowDeck · Retention settings"),
        MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
    ) != IDYES
        || !active()
    {
        return;
    }
    update(h, |d| {
        let keep = d.id();
        let Some(db) = d.db.as_mut() else { return };
        if db.limits != old || db.set_limits(limits, &removed).is_err() {
            d.status = "记录变化或写入失败，未修改";
        } else {
            d.status = "已更新保存设置";
            d.rebuild(keep);
        }
    });
}
#[test]
fn retention_submenus() {
    unsafe {
        let menu = CreatePopupMenu();
        assert!(!menu.is_null());
        let defaults = Limits::default();
        limit_menu(menu, defaults);
        assert_eq!(GetMenuItemCount(menu), 4);
        for (pos, first, count, checked) in [(0, 10, 3, 12), (1, 20, 4, 20), (2, 30, 5, 30)] {
            let sub = GetSubMenu(menu, pos);
            assert_eq!(GetMenuItemCount(sub), count);
            for i in 0..count {
                let cmd = GetMenuItemID(sub, i);
                assert_eq!(cmd, first + i as u32);
                assert_eq!(
                    GetMenuState(sub, cmd, MF_BYCOMMAND) & MF_CHECKED != 0,
                    cmd == checked
                );
                assert_eq!(
                    limit_choice(defaults, cmd as usize).unwrap() == defaults,
                    cmd == checked
                );
            }
        }
        DestroyMenu(menu);
        assert_eq!(
            limit_choice(
                Limits {
                    days: 1,
                    count: 50,
                    mib: 128
                },
                40
            ),
            Some(defaults)
        );
        assert_eq!(limit_choice(defaults, 2), None);
    }
}
unsafe fn clear_menu(h: HWND) {
    KillTimer(h, 62);
    update(h, |d| d.status = "双击或 Enter 粘贴");
    let Some(limits) = DATA.with_borrow(|d| d.db.as_ref().map(|db| db.limits)) else {
        return;
    };
    if DATA.with_borrow(|d| d.kind != 0 || !d.query.is_empty()) {
        update(h, |d| d.status = "请先回到全部并清除搜索");
        return;
    }
    let snapshot = DATA
        .with_borrow(History::clear_snapshot)
        .unwrap_or_default();
    let pinned = snapshot.iter().filter(|e| e.1).count();
    let total = snapshot.len();
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return;
    }
    let mut point = POINT { x: 0, y: 0 };
    if GetCursorPos(&mut point) == 0 {
        DestroyMenu(menu);
        return;
    }
    limit_menu(menu, limits);
    AppendMenuW(menu, MF_SEPARATOR, 0, null());
    for (id, title, disabled) in [
        (
            1,
            if language::english() {
                format!("Clear unpinned ({})…", total - pinned)
            } else {
                format!("清空未固定项（{} 条）…", total - pinned)
            },
            total == pinned,
        ),
        (
            2,
            if language::english() {
                format!("Clear all including pins ({total})…")
            } else {
                format!("清空全部（含固定项，共 {total} 条）…")
            },
            total == 0,
        ),
    ] {
        let label: Vec<u16> = title.encode_utf16().chain([0]).collect();
        AppendMenuW(
            menu,
            MF_STRING | if disabled { MF_GRAYED } else { 0 },
            id,
            label.as_ptr(),
        );
    }
    let choice = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
        point.x,
        point.y,
        0,
        h,
        null(),
    );
    DestroyMenu(menu);
    if active() {
        if let Some(new) = limit_choice(limits, choice as usize) {
            configure_limits(h, limits, new);
            return;
        }
    }
    if !matches!(choice, 1 | 2) || !active() {
        return;
    }
    let all = choice == 2;
    let prompt: Vec<u16> = clear_question(total, pinned, all)
        .encode_utf16()
        .chain([0])
        .collect();
    let yes = MessageBoxW(
        h,
        prompt.as_ptr(),
        language::wide!(
            "FlowDeck · 清空剪贴历史",
            "FlowDeck · Clear clipboard history"
        ),
        MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
    ) == IDYES;
    if active() {
        update(h, |d| d.clear_confirmed(&snapshot, all, yes));
    }
}
unsafe fn delete(h: HWND, bulk: bool) {
    let previous = DATA.with_borrow_mut(|d| d.confirm.take());
    KillTimer(h, 62);
    update(h, |d| d.request_delete(bulk, previous));
    if DATA.with_borrow(|d| d.confirm.is_some()) {
        SetTimer(h, 62, 3500, None);
    }
}
pub unsafe fn key(h: HWND, k: u16, ctrl: bool) -> bool {
    match k {
        VK_F2 => draft::begin(h),
        VK_F3 => paste_mode(h, true),
        VK_ESCAPE => {
            if GetWindowTextLengthW(search::edit()) > 0 {
                search::reset()
            } else {
                close(h)
            }
        }
        VK_UP => step(h, -1),
        VK_DOWN => step(h, 1),
        VK_PRIOR => step(h, -(ROWS_PER_PAGE as isize)),
        VK_NEXT => step(h, ROWS_PER_PAGE as isize),
        VK_RETURN => paste(h),
        VK_DELETE if ctrl && GetKeyState(VK_SHIFT as i32) < 0 => {
            delete(h, true);
        }
        80 if ctrl => update(h, |d| d.change(0)),
        73 if ctrl => stick(h),
        _ => return false,
    }
    true
}
unsafe fn pointer_position(h: HWND, l: isize) -> (i32, i32) {
    let dpi = popup::dpi(h);
    (
        view::logical(l as i16 as i32, dpi),
        view::logical((l >> 16) as i16 as i32, dpi),
    )
}

fn over_paste(x: i32, y: i32) -> bool {
    (250..442).contains(&x) && (328..360).contains(&y)
}

fn paste_button(d: &History, x: i32) -> Option<(u64, bool)> {
    let id = d.id()?;
    let image =
        d.db.as_ref()?
            .entries
            .iter()
            .find(|entry| entry.id == id)?
            .dims
            .is_some();
    if !image && (330..334).contains(&x) {
        return None;
    }
    Some((id, !image && x >= 334))
}

fn row_at(x: i32, y: i32) -> Option<usize> {
    let offset = y - ROW_TOP;
    ((16..238).contains(&x)
        && (0..ROW_PITCH * ROWS_PER_PAGE as i32).contains(&offset)
        && offset % ROW_PITCH < ROW_HEIGHT)
        .then(|| (offset / ROW_PITCH) as usize)
}

fn pinned_at(x: i32, y: i32) -> Option<u64> {
    let row = row_at(x, y)?;
    DATA.with_borrow(|d| {
        let id = *d.ids.get(d.pos / ROWS_PER_PAGE * ROWS_PER_PAGE + row)?;
        d.db.as_ref()?
            .entries
            .iter()
            .any(|e| e.pinned && e.id == id)
            .then_some(id)
    })
}

fn set_drop(h: HWND, row: i32) {
    if DROP_ROW.replace(row) != row {
        DATA.with_borrow_mut(|d| d.dirty = true);
        unsafe {
            InvalidateRect(h, null(), 0);
        }
    }
}

pub(super) unsafe fn cancel_drag(h: HWND) {
    DRAG.take();
    if !h.is_null() && GetCapture() == h {
        ReleaseCapture();
    }
    set_drop(h, -1);
}

pub(super) unsafe fn pointer_move(h: HWND, l: isize) {
    let (x, y) = pointer_position(h, l);
    if let Some(mut drag) = DRAG.get() {
        drag.moved = drag.moved_to((x, y));
        DRAG.set(Some(drag));
        if drag.moved {
            hover::clear(h);
            let row = pinned_at(x, y)
                .filter(|&id| id != drag.id)
                .and_then(|_| row_at(x, y))
                .map_or(-1, |row| row as i32);
            set_drop(h, row);
        }
    } else {
        hover::watch(h, x, y);
    }
}

fn reorder_pin(h: HWND, id: u64, direction: PinMove) {
    update(h, |d| {
        match d.db.as_mut().map(|db| db.move_pin(id, direction)) {
            Some(Ok(true)) => {
                d.rebuild(Some(id));
                d.choose(d.pos);
                d.status = "双击或 Enter 粘贴";
            }
            Some(Err(_)) => d.status = "固定顺序未能保存",
            _ => {}
        }
    });
}

pub(super) unsafe fn right_click(h: HWND, l: isize) {
    if draft::active() {
        return;
    }
    let (x, y) = pointer_position(h, l);
    let Some(id) = pinned_at(x, y) else { return };
    let Some((first, last)) = DATA.with_borrow(|d| {
        let entries = &d.db.as_ref()?.entries;
        let index = entries.iter().position(|e| e.id == id)?;
        Some((
            index == 0,
            !entries.get(index + 1).is_some_and(|e| e.pinned),
        ))
    }) else {
        return;
    };
    hover::clear(h);
    DATA.with_borrow_mut(|d| d.first_click = None);
    native::with_modal(|| {
        let mut point = zeroed();
        if GetCursorPos(&mut point) == 0 {
            return;
        }
        let menu = CreatePopupMenu();
        if menu.is_null() {
            return;
        }
        for (command, zh, en, disabled) in [
            (1, "置于固定区顶部", "Move to top of pins", first),
            (2, "上移一位", "Move up", first),
            (3, "下移一位", "Move down", last),
            (4, "置于固定区底部", "Move to bottom of pins", last),
        ] {
            let label: Vec<u16> = if language::english() { en } else { zh }
                .encode_utf16()
                .chain([0])
                .collect();
            AppendMenuW(
                menu,
                MF_STRING | if disabled { MF_GRAYED } else { 0 },
                command,
                label.as_ptr(),
            );
        }
        let selected = TrackPopupMenu(
            menu,
            TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
            point.x,
            point.y,
            0,
            h,
            null(),
        );
        DestroyMenu(menu);
        if active() {
            if let Some(direction) = match selected {
                1 => Some(PinMove::Top),
                2 => Some(PinMove::Up),
                3 => Some(PinMove::Down),
                4 => Some(PinMove::Bottom),
                _ => None,
            } {
                reorder_pin(h, id, direction);
            }
        }
    });
}

pub unsafe fn pointer_down(h: HWND, l: isize) {
    let (x, y) = pointer_position(h, l);
    let on_paste = over_paste(x, y) && !draft::active();
    DATA.with_borrow_mut(|d| {
        d.paste_press = if on_paste { paste_button(d, x) } else { None };
    });
    if !draft::active() {
        if let Some(id) = pinned_at(x, y) {
            SetCapture(h);
            DRAG.set(Some(PinDrag {
                id,
                start: (x, y),
                moved: false,
            }));
        }
    }
}

pub unsafe fn pointer(h: HWND, l: isize, double: bool) {
    let (first, paste_press) =
        DATA.with_borrow_mut(|d| (d.first_click.take(), d.paste_press.take()));
    let (x, y) = pointer_position(h, l);
    if let Some(drag) = DRAG.get() {
        cancel_drag(h);
        if drag.moved_to((x, y)) {
            if let Some(target) = pinned_at(x, y) {
                reorder_pin(h, drag.id, PinMove::To(target));
            }
            return;
        }
    }
    let inside = |a, b, w, t| x >= a && x < a + w && y >= b && y < b + t;
    if draft::active() {
        if !double {
            draft::pointer(h, x, y);
        }
        return;
    }
    if let Some(index) = row_at(x, y) {
        let row = DATA.with_borrow(|d| d.pos / ROWS_PER_PAGE * ROWS_PER_PAGE + index);
        // Clipboard updates and filtering can move another item under the
        // pointer between WM_LBUTTONUP and WM_LBUTTONDBLCLK.
        if double {
            let same = DATA.with_borrow(|d| {
                d.pos == row
                    && d.explicit_id()
                        .is_some_and(|id| first == Some((HistoryClick::Row(row), id)))
            });
            if same {
                paste(h);
            } else {
                update(h, |d| d.status = "记录已变化，请重新双击");
            }
        } else if DATA.with_borrow(|d| row < d.ids.len()) {
            update(h, |d| {
                d.choose(row);
                d.first_click = d.id().map(|id| (HistoryClick::Row(row), id));
                d.status = "双击或 Enter 粘贴";
            });
        }
    } else if inside(260, 133, 172, 180) {
        let image = DATA.with_borrow(|d| {
            let id = d.id()?;
            if d.preview_id() != Some(id) {
                return None;
            }
            d.db.as_ref()?
                .entries
                .iter()
                .any(|entry| entry.id == id && entry.dims.is_some())
                .then_some(id)
        });
        if let Some(id) = image {
            let click = Some((HistoryClick::ImagePreview, id));
            if double {
                if first == click {
                    paste(h);
                } else {
                    update(h, |d| d.status = "记录已变化，请重新双击");
                }
            } else {
                DATA.with_borrow_mut(|d| d.first_click = click);
            }
        }
    } else if !double && inside(307, 105, 66, 25) && DATA.with_borrow(|d| d.preview_id() == d.id())
    {
        let picture = DATA.with_borrow(|d| {
            let id = d.id()?;
            d.db.as_ref()?
                .entries
                .iter()
                .find(|entry| entry.id == id)
                .map(|entry| entry.dims.is_some())
        });
        match picture {
            Some(true) => stick(h),
            Some(false) => draft::begin(h),
            None => {}
        }
    } else if double {
        return;
    } else if inside(96, 13, 84, 33) {
        native::with_modal(|| clear_menu(h));
    } else if inside(16, 58, 192, 32) {
        hover::clear(h);
        update(h, |d| {
            d.kind = ((x - 16) / 48) as usize;
            d.rebuild(None);
            d.status = "双击或 Enter 粘贴"
        });
    } else if inside(218, 58, 220, 32) {
        SetFocus(search::edit());
    } else if over_paste(x, y) {
        if let Some((_, clean)) =
            paste_press.filter(|p| DATA.with_borrow(|d| paste_button(d, x) == Some(*p)))
        {
            if clean {
                rich_editor::quick_paste(h)
            } else {
                paste(h)
            }
        } else {
            update(h, |d| d.status = "记录已变化，请重新点击粘贴");
        }
    } else if inside(375, 104, 28, 27) && DATA.with_borrow(|d| d.preview_id() == d.id()) {
        update(h, |d| d.change(0))
    } else if inside(408, 104, 28, 27) && DATA.with_borrow(|d| d.preview_id() == d.id()) {
        delete(h, false)
    } else if inside(16, 390, 56, 34) {
        step(h, -(ROWS_PER_PAGE as isize))
    } else if inside(136, 390, 56, 34) {
        step(h, ROWS_PER_PAGE as isize)
    } else if inside(406, 13, 36, 32) {
        close(h)
    } else if inside(302, 13, 96, 32) && DATA.with_borrow(|d| d.db.is_some()) {
        let old = STATE.with_borrow(|s| s.clip);
        click(h, 41);
        let on = STATE.with_borrow(|s| s.clip);
        update(h, |d| {
            d.status = if old == on {
                "监听切换失败"
            } else if on {
                "已开启 · 本机加密保存"
            } else {
                "已暂停，历史保留"
            }
        });
    }
}
