//! Session-scoped region recording. No hooks, desktop reads or timers while idle.
mod bar;
use super::*;
use std::{
    borrow::Cow, ffi::OsString, os::windows::ffi::OsStringExt, path::PathBuf, time::Instant,
};
use windows_sys::{w, Win32::UI::Controls::Dialogs::*};

const MAX_PIXELS: usize = 24_000_000;
const MAX_GIF: usize = 64 * 1024 * 1024;
type Outcome<T> = Result<T, &'static str>;

#[derive(Clone, Copy)]
struct Region {
    x: i32,
    y: i32,
    w: i32,
    h: i32,
}
impl Region {
    unsafe fn grab(self) -> Outcome<Vec<u8>> {
        let mut info: BITMAPINFO = zeroed();
        info.bmiHeader.biSize = size_of::<BITMAPINFOHEADER>() as u32;
        info.bmiHeader.biWidth = self.w;
        info.bmiHeader.biHeight = -self.h;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        let desktop = GetDC(null_mut());
        if desktop.is_null() {
            return Err(crate::language::text(
                "无法获取屏幕",
                "Cannot access screen.",
            ));
        }
        let dc = CreateCompatibleDC(desktop);
        let mut ptr = null_mut();
        let bm = CreateDIBSection(desktop, &info, DIB_RGB_COLORS, &mut ptr, null_mut(), 0);
        let mut data = None;
        if !bm.is_null() && !dc.is_null() && !ptr.is_null() {
            let old = SelectObject(dc, bm);
            if !old.is_null()
                && BitBlt(
                    dc,
                    0,
                    0,
                    self.w,
                    self.h,
                    desktop,
                    self.x,
                    self.y,
                    SRCCOPY | CAPTUREBLT,
                ) != 0
            {
                GdiFlush();
                let mut pixels = std::slice::from_raw_parts(
                    ptr.cast::<u8>(),
                    self.w as usize * self.h as usize * 4,
                )
                .to_vec();
                for p in pixels.chunks_exact_mut(4) {
                    p[3] = 255
                }
                data = Some(pixels);
            }
            SelectObject(dc, old);
        }
        if !bm.is_null() {
            DeleteObject(bm);
        }
        if !dc.is_null() {
            DeleteDC(dc);
        }
        ReleaseDC(null_mut(), desktop);
        data.ok_or(crate::language::text(
            "选区捕获失败，已停止",
            "Capture failed.",
        ))
    }
}

fn scroll_edge_bytes(width: usize) -> usize {
    if width >= 128 {
        16 * 4
    } else {
        0
    }
}

fn same_scroll_content(a: &[u8], b: &[u8], width: usize) -> bool {
    if a == b {
        return true;
    }
    let edge = scroll_edge_bytes(width);
    let stride = width * 4;
    edge != 0
        && a.len() == b.len()
        && a.len() % stride == 0
        && a.chunks_exact(stride)
            .zip(b.chunks_exact(stride))
            .all(|(a, b)| a[edge..stride - edge] == b[edge..stride - edge])
}

// Use row fingerprints to prune offsets, then check RGB data. Reject ambiguous
// repetitive regions rather than fabricating a gap or padding with duplicates.
// Return the displacement and a seam in the new viewport. Splice inside the
// matched text, replacing the old footer instead of copying it on every step.
fn alignment(last: &[u8], next: &[u8], width: usize) -> Option<(usize, usize)> {
    if same_scroll_content(last, next, width) {
        return Some((0, 0));
    }
    let stride = width * 4;
    let h = last.len() / stride;
    if next.len() != last.len() || h < 12 {
        return None;
    }
    // Ignore thin scrollbars on the sides.
    let edge = scroll_edge_bytes(width);
    let key = |row: &[u8]| {
        row[edge..stride - edge]
            .chunks_exact(4)
            .step_by((width / 80).max(1))
            .fold(0u64, |v, p| {
                v.wrapping_mul(16777619) ^ u32::from_le_bytes([p[0], p[1], p[2], 0]) as u64
            })
    };
    let a: Vec<_> = last.chunks_exact(stride).map(key).collect();
    let b: Vec<_> = next.chunks_exact(stride).map(key).collect();
    let same = |i: usize, j: usize| {
        a[i] == b[j]
            && last[i * stride + edge..(i + 1) * stride - edge]
                == next[j * stride + edge..(j + 1) * stride - edge]
    };
    // A ribbon may occupy more than a third of a short selection. Share
    // the fixed-area budget across both edges, keeping at least a third
    // for matching. Long blank margins can mimic fixed UI on both sides.
    let budget = 2 * (h / 3);
    let mut top = (0..=budget).take_while(|&i| same(i, i)).count();
    let mut bottom = (0..=budget)
        .take_while(|&i| same(h - 1 - i, h - 1 - i))
        .count();
    if top + bottom > budget {
        top = top.min(h / 3);
        bottom = bottom.min(h / 3);
    }
    let moving = h - top - bottom;
    let mut found = None;
    // Repeated row padding may look fixed. A large scroll must still prove
    // at least 25% overlap, including matching rows just outside the crop.
    for step in 1..=(moving * 4 / 5).min(h * 3 / 4) {
        let overlap = moving - step;
        let start = top + step;
        let end = top + overlap;
        let sample = (overlap / 60).max(1);
        if (top..end).step_by(sample).any(|j| a[step + j] != b[j]) {
            continue;
        }
        if a[start..start + overlap] != b[top..end] {
            continue;
        }
        if !b[top..end].windows(2).any(|s| s[0] != s[1]) {
            continue;
        }
        if (top..end).all(|j| same(step + j, j)) {
            let required = step.div_ceil(3);
            if overlap < required {
                let above = (0..top).rev().take_while(|&j| same(step + j, j)).count();
                let below = (end..h - step).take_while(|&j| same(step + j, j)).count();
                if overlap + above + below < required {
                    continue;
                }
            }
            if found.is_some() {
                return None;
            }
            found = Some((step, top + overlap / 2))
        }
    }
    found
}

#[cfg(test)]
fn offset(last: &[u8], next: &[u8], width: usize) -> Option<usize> {
    alignment(last, next, width).map(|a| a.0)
}

fn splice(out: &mut Vec<u8>, next: &[u8], width: usize, step: usize, seam: usize) {
    let stride = width * 4;
    out.truncate(out.len() - next.len() + (step + seam) * stride);
    out.extend_from_slice(&next[seam * stride..]);
}

mod pointer;
mod scroll;

struct Movie {
    guard: Option<scroll::Auto>,
    pointer: pointer::Pointer,
    marks: Vec<crate::ink::Mark>,
    encoder: gif::Encoder<Vec<u8>>,
    pending: Vec<u8>,
    last_ms: u64,
    paused_at: Option<u64>,
    excluded_ms: u64,
    patch: (u16, u16, u16, u16),
    w: u16,
    h: u16,
}
impl Movie {
    fn new(w: u16, h: u16) -> Outcome<Self> {
        // Global 6x6x6 color cube and a fine grey ramp for UI text.
        let mut palette = Vec::with_capacity(768);
        for r in 0..6 {
            for g in 0..6 {
                for b in 0..6 {
                    palette.extend([r * 51, g * 51, b * 51]);
                }
            }
        }
        for i in 0..40 {
            palette.extend([(i * 255 / 39) as u8; 3])
        }
        let mut encoder = gif::Encoder::new(Vec::new(), w, h, &palette)
            .map_err(|_| crate::language::text("无法创建 GIF", "Cannot create GIF."))?;
        encoder
            .set_repeat(gif::Repeat::Infinite)
            .map_err(|_| crate::language::text("GIF 初始化失败", "GIF initialization failed."))?;
        Ok(Self {
            encoder,
            guard: None,
            pointer: Default::default(),
            marks: Vec::new(),
            pending: vec![],
            last_ms: 0,
            paused_at: None,
            excluded_ms: 0,
            patch: (0, 0, w, h),
            w,
            h,
        })
    }
    fn elapsed(&self, now: u64) -> u64 {
        self.paused_at
            .unwrap_or(now)
            .saturating_sub(self.excluded_ms)
    }
    fn toggle(&mut self, now: u64) -> bool {
        self.pointer.clear();
        if let Some(start) = self.paused_at.take() {
            self.excluded_ms += now.saturating_sub(start);
            false
        } else {
            self.paused_at = Some(now);
            true
        }
    }
    fn flush(&mut self, now: u64) -> Outcome<()> {
        if self.pending.is_empty() {
            return Ok(());
        }
        let (left, top, width, height) = self.patch;
        let stride = self.w as usize;
        let buffer = if width == self.w {
            Cow::Borrowed(&self.pending[top as usize * stride..(top + height) as usize * stride])
        } else {
            let mut crop = Vec::with_capacity(width as usize * height as usize);
            for y in top..top + height {
                let i = y as usize * stride + left as usize;
                crop.extend_from_slice(&self.pending[i..i + width as usize]);
            }
            Cow::Owned(crop)
        };
        let frame = gif::Frame {
            left,
            top,
            width,
            height,
            dispose: gif::DisposalMethod::Keep,
            delay: ((now.saturating_sub(self.last_ms) + 5) / 10).clamp(2, 65535) as u16,
            buffer,
            ..Default::default()
        };
        self.encoder
            .write_frame(&frame)
            .map_err(|_| crate::language::text("GIF 编码失败", "GIF encoding failed."))
    }
    fn capture(&mut self, raw: &mut [u8], now: u64) -> Outcome<()> {
        for mark in &self.marks {
            crate::ink::apply(raw, self.w as u32, self.h as u32, mark);
        }
        self.add(raw, now)
    }
    fn add(&mut self, raw: &[u8], now: u64) -> Outcome<()> {
        if self.paused_at.is_some() {
            return Ok(());
        }
        let now = self.elapsed(now);
        if raw.len() != self.w as usize * self.h as usize * 4 {
            return Err(crate::language::text(
                "录制画面尺寸发生变化",
                "Frame size changed.",
            ));
        }
        let level = |x: u8| ((x as u16 + 25) / 51) as u8;
        let pixels: Vec<_> = raw
            .chunks_exact(4)
            .map(|p| {
                if p[0].abs_diff(p[1]) < 5 && p[1].abs_diff(p[2]) < 5 {
                    216 + ((p[1] as u16 * 39 + 127) / 255) as u8
                } else {
                    level(p[2]) * 36 + level(p[1]) * 6 + level(p[0])
                }
            })
            .collect();
        if self.pending != pixels {
            self.flush(now)?;
            if !self.pending.is_empty() {
                let (mut left, mut top, mut right, mut bottom) = (self.w, self.h, 0, 0);
                for (y, (a, b)) in self
                    .pending
                    .chunks_exact(self.w as usize)
                    .zip(pixels.chunks_exact(self.w as usize))
                    .enumerate()
                {
                    if a == b {
                        continue;
                    }
                    let y = y as u16;
                    top = top.min(y);
                    bottom = y + 1;
                    left = left.min(a.iter().zip(b).position(|(u, v)| u != v).unwrap() as u16);
                    right =
                        right.max(1 + a.iter().zip(b).rposition(|(u, v)| u != v).unwrap() as u16);
                }
                self.patch = (left, top, right - left, bottom - top);
            }
            self.last_ms = now;
            self.pending = pixels;
        }
        Ok(())
    }
    fn finish(mut self, now: u64) -> Outcome<Vec<u8>> {
        if self.pending.is_empty() {
            return Err(crate::language::text("尚未录到画面", "No frames recorded."));
        }
        self.flush(self.elapsed(now))?;
        self.encoder
            .into_inner()
            .map_err(|_| crate::language::text("GIF 写入失败", "GIF write failed."))
    }
}

struct Session {
    _font: Option<paint::Font>,
    owner: HWND,
    bar: HWND,
    label: HWND,
    rect: Region,
    start: Instant,
    movie: Option<Movie>,
    stitched: Vec<u8>,
    previous: Vec<u8>,
    auto: Option<scroll::Auto>,
    paused: bool,
    stop_key: bool,
    cancel_key: bool,
}
thread_local! {static CAP:RefCell<Option<Session>>=const{RefCell::new(None)};}
// Called from the existing low-level mouse callback. Never wait on a frame.
pub(super) fn mouse_down(pt: POINT) {
    CAP.with(|slot| {
        let Ok(mut slot) = slot.try_borrow_mut() else {
            return;
        };
        let Some(s) = slot.as_mut().filter(|s| !s.paused) else {
            return;
        };
        let Some(movie) = s.movie.as_mut() else {
            return;
        };
        if movie.pointer.enabled() {
            let mut bar: RECT = unsafe { zeroed() };
            if unsafe { GetWindowRect(s.bar, &mut bar) } != 0
                && pt.x >= bar.left
                && pt.x < bar.right
                && pt.y >= bar.top
                && pt.y < bar.bottom
            {
                return;
            }
            movie
                .pointer
                .press(s.rect, pt, s.start.elapsed().as_millis() as u64);
        }
    });
}
pub fn active() -> bool {
    CAP.with_borrow(|s| s.is_some())
}
unsafe fn alert(owner: HWND, text: &str) {
    let text: Vec<_> = text.encode_utf16().chain([0]).collect();
    MessageBoxW(
        owner,
        text.as_ptr(),
        w!("FlowDeck"),
        MB_OK | MB_ICONINFORMATION | MB_TOPMOST,
    );
}
fn gif_path(dir: &std::path::Path) -> PathBuf {
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    dir.join(format!("FlowDeck-{stamp}-{}.gif", std::process::id()))
}

fn save_gif_at(target: PathBuf, bytes: &[u8]) -> std::io::Result<PathBuf> {
    export::write_then_publish(&target, bytes, |temp| {
        match export::publish_new(temp, &target) {
            Ok(()) => Ok(target.clone()),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
                let alternative = gif_path(target.parent().ok_or(e)?);
                export::publish_new(temp, &alternative)?;
                Ok(alternative)
            }
            Err(e) => Err(e),
        }
    })
}

fn auto_gif(dir: &std::path::Path, bytes: &[u8]) -> std::io::Result<PathBuf> {
    std::fs::create_dir_all(dir)?;
    save_gif_at(gif_path(dir), bytes)
}

unsafe fn save_gif(owner: HWND, bytes: &[u8]) -> Outcome<()> {
    let dir = export::recordings_dir();
    #[cfg(test)]
    let dir = std::env::var_os("FD_GIF_SAVE_DIR")
        .map(PathBuf::from)
        .or(dir);
    if let Some(dir) = dir {
        if let Ok(path) = auto_gif(&dir, bytes) {
            crate::notes::launch(&format!("recorded={}", path.display()), None);
            return Ok(());
        }
    }
    let mut file = vec![0u16; 32768];
    for (d, c) in file.iter_mut().zip("FlowDeck.gif".encode_utf16()) {
        *d = c
    }
    let mut dlg: OPENFILENAMEW = zeroed();
    dlg.lStructSize = size_of::<OPENFILENAMEW>() as u32;
    dlg.hwndOwner = owner;
    dlg.lpstrTitle = crate::language::wide!(
        "保存 GIF（同名时另存）",
        "Save GIF (use a new name if needed)"
    );
    dlg.lpstrFilter =
        crate::language::wide!("GIF 动画 (*.gif)\0*.gif\0", "Animated GIF (*.gif)\0*.gif\0");
    dlg.nFilterIndex = 1;
    dlg.lpstrDefExt = w!("gif");
    dlg.lpstrFile = file.as_mut_ptr();
    dlg.nMaxFile = file.len() as _;
    dlg.Flags = OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST | OFN_DONTADDTORECENT;
    if GetSaveFileNameW(&mut dlg) == 0 {
        return if CommDlgExtendedError() == 0 {
            Ok(())
        } else {
            Err(crate::language::text(
                "无法打开另存为窗口",
                "Cannot open Save As.",
            ))
        };
    }
    let end = file.iter().position(|v| *v == 0).unwrap_or(file.len());
    let target = PathBuf::from(OsString::from_wide(&file[..end]));
    if !target
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("gif"))
    {
        return Err(crate::language::text(
            "请使用 .gif 扩展名",
            "Use the .gif extension.",
        ));
    }
    let target = save_gif_at(target, bytes).map_err(|_| {
        crate::language::text(
            "无法保存 GIF，请检查目录和权限",
            "Cannot save GIF. Check folder permissions.",
        )
    })?;
    crate::notes::launch(&format!("recorded={}", target.display()), None);
    Ok(())
}

impl Session {
    unsafe fn guard_changed(&mut self, now: u64) -> bool {
        let Some(movie) = self.movie.as_mut() else {
            return false;
        };
        if self.paused
            || movie
                .guard
                .as_ref()
                .is_none_or(|guard| guard.window_valid())
        {
            return false;
        }
        self.paused = movie.toggle(now);
        KillTimer(self.bar, 1);
        true
    }
    unsafe fn tick(&mut self) -> Outcome<(String, bool)> {
        let now = self.start.elapsed().as_millis() as u64;
        if let Some(auto) = &self.auto {
            if !auto.valid() {
                return Ok(self.pause(crate::language::text("窗口变化，已停", "Window changed")));
            }
            if now >= 300000 {
                return Ok(self.pause(crate::language::text("已达时间上限", "Time limit reached")));
            }
        }
        if self.auto.as_mut().is_some_and(|a| a.waiting()) {
            return Ok((
                format!(
                    "{}  {} px",
                    crate::language::text("自动长图", "Auto"),
                    self.stitched.len() / (4 * self.rect.w as usize)
                ),
                false,
            ));
        }
        // Discard the sampled frame if the window changed during the copy.
        let stopped = || {
            Ok((
                crate::language::text("窗口变化，已暂停", "Paused: check window").into(),
                false,
            ))
        };
        if self.guard_changed(now) {
            return stopped();
        }
        let mut pixels = self.rect.grab()?;
        if self.guard_changed(now) {
            return stopped();
        }
        if let Some(movie) = self.movie.as_mut() {
            movie.pointer.sample(self.rect, &mut pixels, now);
        }
        self.accept(pixels, now, |a| a.advance())
    }
    unsafe fn accept(
        &mut self,
        mut pixels: Vec<u8>,
        now: u64,
        advance: impl FnOnce(&scroll::Auto) -> bool,
    ) -> Outcome<(String, bool)> {
        if let Some(m) = &mut self.movie {
            m.capture(&mut pixels, now)?;
            let now = m.elapsed(now);
            return Ok((
                format!("●  GIF  {:02}:{:02}", now / 60000, now / 1000 % 60),
                now >= 120000 || m.encoder.get_ref().len() >= MAX_GIF,
            ));
        }
        let w = self.rect.w as usize;
        if let Some(auto) = &mut self.auto {
            match auto.stable(&mut pixels) {
                Some(true) => {}
                Some(false) => {
                    return Ok((
                        crate::language::text("等待画面稳定", "Waiting for stable view").into(),
                        false,
                    ))
                }
                None => {
                    return Ok(self.pause(crate::language::text("画面变化，已停", "View changed")))
                }
            }
        }
        if self.stitched.is_empty() {
            self.stitched = std::mem::take(&mut pixels)
        } else {
            let last = if self.previous.is_empty() {
                &self.stitched
            } else {
                &self.previous
            };
            let aligned = alignment(last, &pixels, w);
            if matches!(aligned, None | Some((0, _)))
                && self
                    .auto
                    .as_ref()
                    .is_some_and(scroll::Auto::awaiting_content)
            {
                return Ok((
                    crate::language::text("等待页面加载", "Waiting for page").into(),
                    false,
                ));
            }
            let Some((step, seam)) = aligned else {
                if self.auto.is_some() {
                    return Ok(
                        self.pause(crate::language::text("未对齐，已停", "No overlap found"))
                    );
                }
                return Ok((
                    crate::language::text("未拼接，请回滚少许", "Scroll back a little").into(),
                    now >= 300000,
                ));
            };
            if step == 0 && self.auto.is_some() {
                return Ok(self.pause(crate::language::text("无位移，已停", "End of scroll")));
            }
            let new_rows = self.stitched.len() / (4 * w) + step;
            if new_rows > 32767 || new_rows * w > MAX_PIXELS {
                return Ok((
                    crate::language::text("已达长度上限", "Length limit reached").into(),
                    true,
                ));
            }
            if step > 0 {
                splice(&mut self.stitched, &pixels, w, step, seam);
            }
        }
        self.previous = pixels;
        if let Some(auto) = &mut self.auto {
            auto.accepted();
            if !advance(auto) {
                return Ok(self.pause(crate::language::text("无法滚动，已停", "Cannot scroll")));
            }
        }
        Ok((
            format!(
                "{}  {} × {}",
                crate::language::text("长图", "Scroll"),
                w,
                self.stitched.len() / (4 * w)
            ),
            now >= 300000,
        ))
    }
    unsafe fn pause(&mut self, reason: &str) -> (String, bool) {
        KillTimer(self.bar, 1);
        self.paused = true;
        self.auto = None;
        self.previous = Vec::new();
        (reason.into(), false)
    }
    unsafe fn save(self) -> Outcome<()> {
        if let Some(movie) = self.movie {
            let bytes = movie.finish(self.start.elapsed().as_millis() as u64)?;
            return save_gif(self.owner, &bytes);
        }
        if self.stitched.is_empty() {
            return Err(crate::language::text(
                "还没有可保存的画面",
                "Nothing to save yet.",
            ));
        }
        let width = self.rect.w as u32;
        let height = (self.stitched.len() / (width as usize * 4)) as u32;
        export::save(self.owner, width, height, &self.stitched)
            .map(|_| ())
            .map_err(|_| {
                crate::language::text(
                    "无法保存长图，请检查目录和权限",
                    "Cannot save. Check folder permissions.",
                )
            })
    }
}
unsafe fn detach() -> Option<Session> {
    let s = CAP.take()?;
    KillTimer(s.bar, 1);
    if s.stop_key {
        UnregisterHotKey(s.bar, 1);
    }
    if s.cancel_key {
        UnregisterHotKey(s.bar, 2);
    }
    DestroyWindow(s.bar);
    Some(s)
}
unsafe fn pin_stitched(h: HWND) {
    if !CAP.with_borrow(|cap| {
        cap.as_ref()
            .is_some_and(|s| s.bar == h && s.movie.is_none() && !s.stitched.is_empty())
    }) {
        return;
    }
    let Some(mut s) = detach() else { return };
    let width = s.rect.w as u32;
    let height = (s.stitched.len() / (width as usize * 4)) as u32;
    if !crate::pin::long_image(width, height, &mut s.stitched, s.rect.x, s.rect.y) {
        let owner = s.owner;
        alert(
            owner,
            crate::language::text(
                "无法创建贴图，请将长图另存为 PNG。",
                "Could not pin. Save as PNG.",
            ),
        );
        if let Err(msg) = s.save() {
            alert(owner, msg)
        }
    }
}
unsafe fn end(save: bool) {
    if let Some(s) = detach() {
        if save {
            let owner = s.owner;
            if let Err(msg) = s.save() {
                alert(owner, msg)
            }
        }
    }
}
pub unsafe fn cancel() {
    end(false)
}
unsafe extern "system" fn proc(h: HWND, msg: u32, w: usize, l: isize) -> isize {
    match msg {
        WM_TIMER if w == 1 => {
            let result = CAP.with_borrow_mut(|slot| {
                slot.as_mut()
                    .filter(|s| s.bar == h && !s.paused)
                    .map(|s| (s.label, s.owner, s.tick()))
            });
            if let Some((label, owner, res)) = result {
                match res {
                    Ok((_, true)) => end(true),
                    Ok((status, false)) => {
                        if CAP.with_borrow(|c| {
                            c.as_ref().is_some_and(|s| s.paused && s.movie.is_some())
                        }) {
                            SetWindowTextW(
                                GetDlgItem(h, 3),
                                crate::language::wide!("继续", "Resume"),
                            );
                        }
                        if CAP.with_borrow(|c| {
                            c.as_ref()
                                .is_some_and(|s| s.movie.is_none() && !s.stitched.is_empty())
                        }) {
                            let button = GetDlgItem(h, 4);
                            if !button.is_null() {
                                EnableWindow(button, 1);
                            }
                        }
                        let title: Vec<_> = status.encode_utf16().chain([0]).collect();
                        SetWindowTextW(label, title.as_ptr());
                    }
                    Err(msg) => {
                        end(false);
                        alert(owner, msg)
                    }
                }
            }
            0
        }
        WM_COMMAND if matches!(w, 5 | 6) => {
            let title = CAP.with_borrow_mut(|slot| {
                let s = slot.as_mut().filter(|s| s.bar == h)?;
                let pointer = &mut s.movie.as_mut()?.pointer;
                Some(pointer.toggle(w))
            });
            if let Some(text) = title {
                let control = GetDlgItem(h, w as i32);
                if !control.is_null() {
                    SetWindowTextW(control, text);
                }
            }
            0
        }
        WM_COMMAND if w == 7 => {
            if CAP.with_borrow(|c| c.as_ref().is_some_and(|s| s.bar == h && s.movie.is_some())) {
                if let Some(s) = detach() {
                    let owner = s.owner;
                    match s
                        .movie
                        .unwrap()
                        .finish(s.start.elapsed().as_millis() as u64)
                    {
                        Ok(bytes) => {
                            if crate::history::copy_gif(owner, &bytes).is_err() {
                                if MessageBoxW(
                                    owner,
                                    crate::language::wide!(
                                        "复制失败，是否改为保存 GIF？",
                                        "Copy failed. Save the GIF instead?"
                                    ),
                                    w!("FlowDeck"),
                                    MB_YESNO | MB_ICONWARNING,
                                ) == IDYES
                                {
                                    if let Err(error) = save_gif(owner, &bytes) {
                                        alert(owner, error)
                                    }
                                }
                            }
                        }
                        Err(msg) => alert(owner, msg),
                    }
                }
            }
            0
        }
        WM_COMMAND if w & 0xffff == 4 => {
            pin_stitched(h);
            0
        }
        WM_COMMAND if w & 0xffff == 3 => {
            if CAP.with_borrow(|slot| {
                slot.as_ref().is_some_and(|s| {
                    s.bar == h
                        && s.paused
                        && s.movie
                            .as_ref()
                            .and_then(|m| m.guard.as_ref())
                            .is_some_and(|guard| !guard.window_valid())
                })
            }) {
                alert(h, crate::language::text("请先恢复原窗口的位置、大小和可见状态，或保存已录部分。","Restore the window's position, size and visibility or save the recording so far."));
                return 0;
            }
            let update = CAP.with_borrow_mut(|slot| {
                let s = slot.as_mut().filter(|s| s.bar == h)?;
                let movie = s.movie.as_mut()?;
                if s.paused && SetTimer(h, 1, 100, None) == 0 {
                    return None;
                }
                s.paused = movie.toggle(s.start.elapsed().as_millis() as u64);
                if s.paused {
                    KillTimer(h, 1);
                }
                Some((s.paused, s.label))
            });
            if let Some((paused, label)) = update {
                SetWindowTextW(
                    GetDlgItem(h, 3),
                    if paused {
                        crate::language::wide!("继续", "Resume")
                    } else {
                        crate::language::wide!("暂停", "Pause")
                    },
                );
                SetWindowTextW(
                    label,
                    if paused {
                        crate::language::wide!("GIF 已暂停", "GIF paused")
                    } else {
                        crate::language::wide!("GIF 录制中", "Recording GIF")
                    },
                );
            } else {
                alert(
                    h,
                    crate::language::text(
                        "无法继续录制，请保存已录部分或取消。",
                        "Cannot resume. Save the recording so far or cancel.",
                    ),
                )
            }
            0
        }
        WM_HOTKEY | WM_COMMAND => {
            match w & 0xffff {
                1 => end(true),
                2 => end(false),
                _ => {}
            }
            0
        }
        WM_CLOSE => {
            cancel();
            0
        }
        _ => DefWindowProcW(h, msg, w, l),
    }
}

pub(super) fn check_size(w: i32, h: i32, gif: bool) -> Outcome<()> {
    if w < 32
        || h < 32
        || w > 32767
        || h > 32767
        || w as i64 * h as i64 > if gif { 4_194_304 } else { 12_000_000 }
    {
        return Err(crate::language::text("请重新框选，最小 32 × 32，GIF 上限 419 万像素，长图选区上限 1200 万像素。","Select at least 32 × 32 pixels. Maximum area is 4.19 MP for GIF and 12 MP for scrolling capture."));
    }
    Ok(())
}
#[derive(Clone, Copy, PartialEq)]
pub enum Mode {
    Scroll,
    Guarded,
    Fixed,
}

pub unsafe fn start(
    owner: HWND,
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    mode: Mode,
    marks: Vec<crate::ink::Mark>,
) {
    let gif = mode != Mode::Scroll;
    if active() {
        return;
    }
    if let Err(message) = check_size(w, h, gif) {
        return alert(owner, message);
    }
    let movie = if gif {
        match Movie::new(w as u16, h as u16) {
            Ok(mut m) => {
                if mode == Mode::Guarded {
                    let Some(guard) =
                        scroll::Auto::target(Region { x, y, w, h }).filter(|g| g.window_valid())
                    else {
                        return alert(
                            owner,
                            crate::language::text(
                                "请在同一个可见窗口内框选，或选择固定区域录制。",
                                "Select within one visible window or use fixed-area recording.",
                            ),
                        );
                    };
                    m.guard = Some(guard);
                }
                m.marks = marks;
                Some(m)
            }
            Err(e) => return alert(owner, e),
        }
    } else {
        None
    };
    let target = if gif {
        None
    } else {
        scroll::Auto::target(Region { x, y, w, h })
    };
    let text =
crate::language::wide!("自动向下滚动长截图？\n是：向选区中心的窗口逐次发送滚轮，窗口变化或无法拼接时停止。\n否：手动滚动，每次保留至少四分之一重叠内容。\n请保持窗口无遮挡，避开动态内容。停止后可保存或取消。","Scroll down automatically?\nYes: Scroll the window under the center of the selection. Stop if the window changes or stitching fails.\nNo: Scroll manually with at least 25% overlap.\nKeep the window visible and avoid moving content. Save or cancel when done.")
    ;
    let choice = if gif {
        IDOK
    } else {
        MessageBoxW(
            owner,
            text,
            w!("FlowDeck"),
            MB_YESNOCANCEL | MB_DEFBUTTON2 | MB_TOPMOST | MB_ICONINFORMATION,
        )
    };
    let auto = match choice {
        IDYES if !gif => match target {
            Some(t) if t.valid() => Some(t),
            _ => {
                return alert(
                    owner,
                    crate::language::text(
                        "无法锁定选区中心的窗口，请重新框选或选择手动滚动。",
                        "Cannot lock the window. Select again or scroll manually.",
                    ),
                )
            }
        },
        IDNO if !gif => None,
        IDOK if gif => None,
        _ => return,
    };
    let class = w!("FlowDeck.Motion");
    let inst = GetModuleHandleW(null());
    let mut wc: WNDCLASSW = zeroed();
    wc.hInstance = inst;
    wc.lpszClassName = class;
    wc.lpfnWndProc = Some(proc);
    wc.hCursor = LoadCursorW(null_mut(), IDC_ARROW);
    wc.hbrBackground = GetSysColorBrush(COLOR_BTNFACE);
    RegisterClassW(&wc);
    let mut mon: MONITORINFO = zeroed();
    mon.cbSize = size_of::<MONITORINFO>() as u32;
    let monitor = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
    if GetMonitorInfoW(monitor, &mut mon) == 0 {
        return alert(
            owner,
            crate::language::text("显示器不可用", "Display unavailable."),
        );
    }
    let (mut dpi, mut vertical) = (96, 96);
    GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut dpi, &mut vertical);
    let rect = Region { x, y, w, h };
    let Some(plan) = bar::layout(mon.rcWork, rect, gif, dpi) else {
        return alert(
            owner,
            crate::language::text(
                "屏幕工作区太小，无法完整显示录制控制条",
                "The recording controls do not fit on this screen.",
            ),
        );
    };
    let Region {
        x: bx,
        y: by,
        w: bw,
        h: bh,
    } = plan.bounds;
    let [status, mut save, mut exit, mut action, mut halo, mut trail, mut copy] = plan.controls;
    if gif {
        (copy, save, exit, action, halo, trail) = (save, exit, action, halo, trail, copy);
    }
    let bar = CreateWindowExW(
        WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
        class,
        w!("FlowDeck"),
        WS_POPUP | WS_BORDER,
        bx,
        by,
        bw,
        bh,
        null_mut(),
        null_mut(),
        inst,
        null(),
    );
    if bar.is_null() {
        return alert(
            owner,
            crate::language::text("无法显示录制控制条", "Cannot show recording controls."),
        );
    }
    let mut affinity = WDA_NONE;
    let excluded = SetWindowDisplayAffinity(bar, WDA_EXCLUDEFROMCAPTURE) != 0
        && GetWindowDisplayAffinity(bar, &mut affinity) != 0
        && affinity == WDA_EXCLUDEFROMCAPTURE;
    if !excluded {
        SetWindowDisplayAffinity(bar, WDA_NONE);
    }
    if !excluded && plan.bounds.intersects(rect) {
        DestroyWindow(bar);
        return alert(
            owner,
            crate::language::text(
                "系统无法从截图中隐藏控制条，请在选区上方、下方或两侧留出空间",
                "Cannot hide controls from capture. Leave space around the selection.",
            ),
        );
    }
    let stop_key = RegisterHotKey(bar, 1, MOD_NOREPEAT, VK_F8 as u32) != 0;
    let cancel_key = RegisterHotKey(bar, 2, MOD_NOREPEAT, VK_ESCAPE as u32) != 0;
    let label = CreateWindowExW(
        0,
        w!("STATIC"),
        crate::language::wide!("准备中…", "Preparing…"),
        WS_CHILD | WS_VISIBLE | 0x200,
        status.x,
        status.y,
        status.w,
        status.h,
        bar,
        null_mut(),
        inst,
        null(),
    );
    let stop = CreateWindowExW(
        0,
        w!("BUTTON"),
        if gif && stop_key {
            crate::language::wide!("保存 F8", "Save F8")
        } else if stop_key {
            crate::language::wide!("结束保存 F8", "Save F8")
        } else {
            crate::language::wide!("保存", "Save")
        },
        WS_CHILD | WS_VISIBLE,
        save.x,
        save.y,
        save.w,
        save.h,
        bar,
        1usize as HMENU,
        inst,
        null(),
    );
    let close = CreateWindowExW(
        0,
        w!("BUTTON"),
        if cancel_key {
            crate::language::wide!("取消 Esc", "Cancel Esc")
        } else {
            crate::language::wide!("取消", "Cancel")
        },
        WS_CHILD | WS_VISIBLE,
        exit.x,
        exit.y,
        exit.w,
        exit.h,
        bar,
        2usize as HMENU,
        inst,
        null(),
    );
    let extra = CreateWindowExW(
        0,
        w!("BUTTON"),
        if gif {
            crate::language::wide!("暂停", "Pause")
        } else {
            crate::language::wide!("转贴图", "Pin")
        },
        WS_CHILD | WS_VISIBLE | if gif { 0 } else { WS_DISABLED },
        action.x,
        action.y,
        action.w,
        action.h,
        bar,
        (if gif { 3usize } else { 4usize }) as HMENU,
        inst,
        null(),
    );
    if gif {
        for (id, title, cell) in [
            (7usize, crate::language::wide!("结束复制", "Copy GIF"), copy),
            (5usize, crate::language::wide!("高亮 关", "Halo off"), halo),
            (6, crate::language::wide!("轨迹 关", "Trail off"), trail),
        ] {
            let button = CreateWindowExW(
                0,
                w!("BUTTON"),
                title,
                WS_CHILD | WS_VISIBLE,
                cell.x,
                cell.y,
                cell.w,
                cell.h,
                bar,
                id as HMENU,
                inst,
                null(),
            );
            if button.is_null() {
                if stop_key {
                    UnregisterHotKey(bar, 1);
                }
                if cancel_key {
                    UnregisterHotKey(bar, 2);
                }
                DestroyWindow(bar);
                return alert(
                    owner,
                    crate::language::text(
                        "无法创建鼠标效果开关",
                        "Cannot create pointer controls.",
                    ),
                );
            }
        }
    }
    let font = paint::Font::new("Microsoft YaHei UI", plan.font, 400);
    if !font.0.is_null() {
        for child in [
            label,
            stop,
            close,
            extra,
            GetDlgItem(bar, 5),
            GetDlgItem(bar, 6),
            GetDlgItem(bar, 7),
        ] {
            if !child.is_null() {
                SendMessageW(child, WM_SETFONT, font.0 as usize, 0);
            }
        }
    }
    CAP.replace(Some(Session {
        _font: Some(font),
        owner,
        bar,
        label,
        rect,
        start: Instant::now(),
        movie,
        stitched: vec![],
        previous: vec![],
        paused: false,
        auto,
        stop_key,
        cancel_key,
    }));
    if label.is_null()
        || extra.is_null()
        || stop.is_null()
        || close.is_null()
        || SetTimer(bar, 1, if gif { 100 } else { 160 }, None) == 0
    {
        cancel();
        return alert(
            owner,
            crate::language::text(
                "无法创建录制控制条或计时器",
                "Cannot start recording controls or timer.",
            ),
        );
    }
    ShowWindow(bar, SW_SHOWNOACTIVATE);
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn asymmetric_toolbars() {
        for (top, bottom) in [(50, 10), (10, 50)] {
            let frame = |start: u8, period: u8| {
                (200..200 + top)
                    .chain((start..start + 60).map(|y| y % period))
                    .chain(150..150 + bottom)
                    .flat_map(|y| vec![y; 64 * 4])
                    .collect::<Vec<_>>()
            };
            let first = frame(0, 128);
            assert_eq!(offset(&first, &frame(45, 128), 64), Some(45));
            assert_eq!(offset(&first, &frame(46, 128), 64), None);
            assert_eq!(offset(&frame(0, 4), &frame(1, 4), 64), None);
        }
    }
    #[test]
    fn fixed_header_and_footer() {
        let row = |y: u8| vec![y; 64 * 4];
        let view = |start: u8| {
            (200..210)
                .chain(start..start + 60)
                .chain(230..239)
                .flat_map(row)
                .collect::<Vec<_>>()
        };
        let mut last = view(0);
        let mut out = last.clone();
        for (start, expected) in [(24, 24), (55, 31), (59, 4)] {
            let next = view(start);
            let (step, seam) = alignment(&last, &next, 64).unwrap();
            assert_eq!(step, expected);
            splice(&mut out, &next, 64, step, seam);
            assert_eq!(
                out,
                (200..210)
                    .chain(0..start + 60)
                    .chain(230..239)
                    .flat_map(row)
                    .collect::<Vec<_>>()
            );
            last = next;
        }
        let periodic = |start: u8| {
            (start..start + 60)
                .flat_map(|y| row(y % 4))
                .collect::<Vec<_>>()
        };
        assert_eq!(alignment(&periodic(0), &periodic(1), 64), None);
        let mut changed = view(65);
        changed[32 * 64 * 4] ^= 1;
        assert_eq!(alignment(&last, &changed, 64), None);
    }
    #[test]
    #[ignore = "requires locally installed Chromium, Playwright and Pillow"]
    fn chromium_scroll() {
        let base = std::env::temp_dir().join(format!("flowdeck-browser-{}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        struct Cleanup(std::path::PathBuf);
        impl Drop for Cleanup {
            fn drop(&mut self) {
                let _ = std::fs::remove_dir_all(&self.0);
            }
        }
        let _cleanup = Cleanup(base.clone());
        let result = std::process::Command::new("python")
            .args(["-B", "-X", "utf8", "verify_browser_scroll.py"])
            .arg(&base)
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "Chromium fixture {}: {}",
            result.status,
            String::from_utf8_lossy(&result.stderr)
        );
        for scale in ["100", "125", "150", "tall-100", "tall-125", "tall-150"] {
            let dir = base.join(scale);
            let meta = std::fs::read_to_string(dir.join("frames.txt")).unwrap();
            let values: Vec<usize> = meta
                .split_whitespace()
                .map(|x| x.parse().unwrap())
                .collect();
            let (width, height, offsets) = (values[0], values[1], &values[2..]);
            let mut last = std::fs::read(dir.join("0.raw")).unwrap();
            let mut out = last.clone();
            for i in 1..offsets.len() {
                let next = std::fs::read(dir.join(format!("{i}.raw"))).unwrap();
                assert_eq!(next.len(), width * height * 4);
                let (step, seam) = alignment(&last, &next, width)
                    .unwrap_or_else(|| panic!("alignment at {scale}%, frame {i}"));
                assert_eq!(step, offsets[i] - offsets[i - 1], "{scale}% frame {i}");
                if step > 0 {
                    splice(&mut out, &next, width, step, seam);
                }
                last = next;
            }
            let reference = std::fs::read(dir.join("reference.raw")).unwrap();
            scroll::delayed_browser_frames(&dir, width, height, offsets.len(), &reference);
            assert_eq!(out.len(), reference.len());
            let mismatch = out
                .chunks_exact(4)
                .zip(reference.chunks_exact(4))
                .filter(|(a, b)| a != b)
                .count();
            assert_eq!(mismatch, 0, "different pixels at {scale}%");
            println!("{scale}%: {width} x {}, exact", out.len() / (4 * width));
        }
    }
    #[test]
    fn scrolling_overlap() {
        let rows: Vec<u8> = (0..90).flat_map(|y| vec![y; 64 * 4]).collect();
        let first = &rows[..64 * 4 * 60];
        let second = &rows[64 * 4 * 30..];
        assert_eq!(offset(first, second, 64), Some(30));
        assert_eq!(offset(first, first, 64), Some(0));
        assert_eq!(offset(second, first, 64), None);
        let mut inconsistent = second.to_vec();
        inconsistent[100] ^= 0x7f;
        assert_eq!(offset(first, &inconsistent, 64), None);
        let mut out = first.to_vec();
        out.extend_from_slice(&second[64 * 4 * 30..]);
        assert_eq!(out, rows);
    }
    #[test]
    fn pause_button_and_resume_timer() {
        unsafe {
            let bar = CreateWindowExW(
                0,
                w!("STATIC"),
                w!(""),
                WS_POPUP,
                -28000,
                -28000,
                472,
                44,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null()),
                null(),
            );
            assert!(!bar.is_null());
            let button = CreateWindowExW(
                0,
                w!("BUTTON"),
                crate::language::wide!("暂停", "Pause"),
                WS_CHILD,
                389,
                4,
                76,
                34,
                bar,
                3usize as HMENU,
                GetModuleHandleW(null()),
                null(),
            );
            assert!(!button.is_null());
            CAP.replace(Some(Session {
                _font: None,
                owner: bar,
                bar,
                label: bar,
                rect: Region {
                    x: -28000,
                    y: -28000,
                    w: 32,
                    h: 32,
                },
                start: Instant::now(),
                movie: Some(Movie::new(32, 32).unwrap()),
                stitched: vec![],
                previous: vec![],
                auto: None,
                paused: false,
                stop_key: false,
                cancel_key: false,
            }));
            assert_ne!(SetTimer(bar, 1, 100, None), 0);
            for (id, on, off) in if crate::language::english() {
                [(5, "Halo on", "Halo off"), (6, "Trail on", "Trail off")]
            } else {
                [(5, "高亮 开", "高亮 关"), (6, "轨迹 开", "轨迹 关")]
            } {
                let effect = CreateWindowExW(
                    0,
                    w!("BUTTON"),
                    w!(""),
                    WS_CHILD,
                    0,
                    0,
                    70,
                    30,
                    bar,
                    id as HMENU,
                    GetModuleHandleW(null()),
                    null(),
                );
                assert!(!effect.is_null());
                for expected in [on, off] {
                    proc(bar, WM_COMMAND, id, effect as isize);
                    let mut label = [0u16; 32];
                    let n = GetWindowTextW(effect, label.as_mut_ptr(), 32);
                    assert_eq!(String::from_utf16_lossy(&label[..n as usize]), expected);
                }
            }
            let clicks = || {
                CAP.with_borrow(|s| {
                    s.as_ref()
                        .unwrap()
                        .movie
                        .as_ref()
                        .unwrap()
                        .pointer
                        .pending_clicks()
                })
            };
            let point = || POINT {
                x: -27990,
                y: -27990,
            };
            mouse_down(point());
            assert_eq!(clicks(), 0);
            proc(bar, WM_COMMAND, 5, 0);
            // The fixture bar initially overlaps the complete capture region.
            mouse_down(point());
            assert_eq!(clicks(), 0);
            assert_ne!(
                SetWindowPos(
                    bar,
                    null_mut(),
                    -28000,
                    -28100,
                    0,
                    0,
                    SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOZORDER
                ),
                0
            );
            mouse_down(point());
            assert_eq!(clicks(), 1);
            CAP.with_borrow_mut(|_| mouse_down(point()));
            assert_eq!(clicks(), 1);
            proc(bar, WM_COMMAND, 3, button as isize);
            assert!(CAP.with_borrow(|s| s.as_ref().unwrap().paused));
            mouse_down(point());
            assert_eq!(clicks(), 0);
            let mut title = [0u16; 32];
            let n = GetWindowTextW(button, title.as_mut_ptr(), 32);
            assert_eq!(
                String::from_utf16_lossy(&title[..n as usize]),
                crate::language::text("继续", "Resume")
            );
            // An already queued timer must not capture anything while paused.
            proc(bar, WM_TIMER, 1, 0);
            assert!(CAP.with_borrow(|s| s
                .as_ref()
                .unwrap()
                .movie
                .as_ref()
                .unwrap()
                .pending
                .is_empty()));
            proc(bar, WM_COMMAND, 3, button as isize);
            assert!(!CAP.with_borrow(|s| s.as_ref().unwrap().paused));
            assert_ne!(KillTimer(bar, 1), 0);
            cancel();
            assert!(!active());
        }
    }
    #[test]
    #[ignore = "run via verify_gif_cancel.py on a private Win32 desktop"]
    fn gif_cancel_on_private_desktop() {
        use crate::ink::{Mark, Style, Tool};
        let id = std::env::var("FD_GIF_DESKTOP").unwrap();
        assert!(id.starts_with("FlowDeckGifTest"));
        pause_button_and_resume_timer();
        let stage = |step: &str| std::fs::write("stage", step).unwrap();
        stage("create");
        unsafe {
            let window = CreateWindowExW(
                WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                w!("STATIC"),
                w!("Test"),
                WS_POPUP | WS_VISIBLE,
                50,
                50,
                300,
                200,
                null_mut(),
                null_mut(),
                GetModuleHandleW(null()),
                null(),
            );
            assert!(!window.is_null());
            let region = Region {
                x: 100,
                y: 100,
                w: 64,
                h: 48,
            };
            scroll::TEST_TARGET.set(Some(window));
            stage("target");
            let guard = scroll::Auto::target(region).unwrap();
            assert!(guard.window_valid());
            start(null_mut(), 100, 100, 64, 48, Mode::Guarded, vec![]);
            stage("record");
            let bar = CAP.with_borrow_mut(|slot| {
                let s = slot.as_mut().unwrap();
                s.accept([0, 255, 0, 255].repeat(64 * 48), 0, |_| unreachable!())
                    .unwrap();
                s.bar
            });
            // Even a small move that keeps all samples inside must pause.
            for (x, width) in [(55, 300), (50, 310)] {
                stage("move");
                assert_ne!(MoveWindow(window, x, 50, width, 200, 1), 0);
                assert!(!guard.window_valid());
                SendMessageW(bar, WM_TIMER, 1, 0);
                CAP.with_borrow(|slot| {
                    let s = slot.as_ref().unwrap();
                    assert!(s.paused);
                    let m = s.movie.as_ref().unwrap();
                    assert!(m.paused_at.is_some());
                    assert_eq!(m.pending.len(), 64 * 48);
                });
                assert_ne!(MoveWindow(window, 50, 50, 300, 200, 1), 0);
                assert!(guard.window_valid());
                stage("resume");
                SendMessageW(GetDlgItem(bar, 3), 0x00f5, 0, 0);
                assert!(!CAP.with_borrow(|slot| slot.as_ref().unwrap().paused));
            }
            ShowWindow(window, SW_HIDE);
            stage("hidden");
            assert!(!guard.window_valid());
            stage("pause when hidden");
            SendMessageW(bar, WM_TIMER, 1, 0);
            assert!(CAP.with_borrow(|slot| slot.as_ref().unwrap().paused));
            stage("detach");
            cancel();
            stage("destroy");
            DestroyWindow(window);
            stage("destroyed");
            scroll::TEST_TARGET.set(None);
            assert!(!guard.window_valid());
            for route in 0..3 {
                stage("fixed");
                let mark = Mark {
                    tool: Tool::Fill,
                    points: vec![(8, 8), (24, 24)],
                    style: Style::default(),
                    text: String::new(),
                };
                start(null_mut(), 100, 100, 64, 48, Mode::Fixed, vec![mark]);
                stage("cancel");
                // Do not pump WM_TIMER or sample the screen. Feed synthetic BGRA frames.
                let (bar, stop, esc) = CAP.with_borrow_mut(|slot| {
                    let s = slot.as_mut().unwrap();
                    for t in [0, 100, 200] {
                        assert!(
                            !s.accept([t as u8, 0, 0, 255].repeat(64 * 48), t, |_| unreachable!())
                                .unwrap()
                                .1
                        );
                    }
                    (s.bar, s.stop_key, s.cancel_key)
                });
                assert_ne!(IsWindowVisible(bar), 0);
                let click = |id| {
                    let b = GetDlgItem(bar, id);
                    assert!(!b.is_null());
                    SendMessageW(b, 0x00f5, 0, 0); // BM_CLICK
                };
                if route == 1 {
                    click(3);
                    assert!(CAP.with_borrow(|slot| slot.as_ref().unwrap().paused));
                    SendMessageW(bar, WM_HOTKEY, 2, 0);
                } else if route == 0 {
                    click(2);
                } else {
                    SendMessageW(bar, WM_CLOSE, 0, 0);
                }
                assert!(!active());
                assert_eq!(IsWindow(bar), 0);
                for (registered, key) in [(stop, VK_F8), (esc, VK_ESCAPE)] {
                    if registered {
                        assert_ne!(RegisterHotKey(null_mut(), 17, MOD_NOREPEAT, key as u32), 0);
                        assert_ne!(UnregisterHotKey(null_mut(), 17), 0);
                    }
                }
                eprintln!("route {route} released F8={stop} Esc={esc}");
                std::fs::write(
                    format!("route-{route}.txt"),
                    format!("{} F8={stop} Esc={esc}", crate::language::text("zh", "en")),
                )
                .unwrap();
            }
            std::fs::remove_file("stage").unwrap();
        }
    }
    #[test]
    #[ignore = "run from verify_recording_receipt.py on a private Win32 desktop"]
    fn gif_save_on_private_desktop() {
        let directory = PathBuf::from(std::env::var_os("FD_GIF_SAVE_DIR").unwrap());
        assert_eq!(
            directory.parent().unwrap(),
            std::env::current_dir().unwrap()
        );
        unsafe {
            let rect = Region {
                x: 100,
                y: 100,
                w: 64,
                h: 48,
            };
            start(
                null_mut(),
                rect.x,
                rect.y,
                rect.w,
                rect.h,
                Mode::Fixed,
                vec![],
            );
            let bar = CAP.with_borrow_mut(|slot| {
                let session = slot.as_mut().unwrap();
                for (time, color) in [(0, [0, 0, 255, 255]), (100, [0, 255, 0, 255])] {
                    session
                        .accept(color.repeat(64 * 48), time, |_| unreachable!())
                        .unwrap();
                }
                session.bar
            });
            crate::panel_fixture::check_desktop(bar);
            let mut bounds: RECT = zeroed();
            assert_ne!(GetWindowRect(bar, &mut bounds), 0);
            let shown = Region {
                x: bounds.left,
                y: bounds.top,
                w: bounds.right - bounds.left,
                h: bounds.bottom - bounds.top,
            };
            let mut affinity = WDA_NONE;
            assert!(
                !shown.intersects(rect)
                    || (GetWindowDisplayAffinity(bar, &mut affinity) != 0
                        && affinity == WDA_EXCLUDEFROMCAPTURE)
            );
            let button = GetDlgItem(bar, 1);
            assert!(!button.is_null());
            SendMessageW(button, 0x00f5, 0, 0); // BM_CLICK
            assert!(!active());
            assert_eq!(IsWindow(bar), 0);
        }
    }
    #[test]
    fn gif_pause_and_dirty_rectangles() {
        let mut m = Movie::new(40, 30).unwrap();
        let base = [0, 0, 255, 255].repeat(1200);
        m.add(&base, 0).unwrap();
        assert!(m.toggle(150));
        m.add(&[0, 255, 0, 255].repeat(1200), 15000).unwrap();
        assert!(!m.toggle(30150));
        let mut changed = base.clone();
        for i in [7 * 40 + 3, 9 * 40 + 8] {
            changed[i * 4..i * 4 + 4].copy_from_slice(&[255, 0, 0, 255]);
        }
        m.add(&changed, 30200).unwrap();
        m.add(&base, 30300).unwrap();
        m.toggle(30400);
        let data = m.finish(90000).unwrap();
        let mut decoder = gif::Decoder::new(&data[..]).unwrap();
        let mut canvas = vec![0; 1200];
        for (i, delay) in [20, 10, 10].into_iter().enumerate() {
            let frame = decoder.read_next_frame().unwrap().unwrap();
            assert_eq!(frame.delay, delay);
            assert_eq!(frame.dispose, gif::DisposalMethod::Keep);
            if i > 0 {
                assert_eq!(
                    (frame.left, frame.top, frame.width, frame.height),
                    (3, 7, 6, 3)
                );
            }
            for (y, row) in frame.buffer.chunks_exact(frame.width as usize).enumerate() {
                let start = (frame.top as usize + y) * 40 + frame.left as usize;
                canvas[start..start + row.len()].copy_from_slice(row);
            }
            for (pos, &px) in canvas.iter().enumerate() {
                assert_eq!(
                    px,
                    if i == 1 && [283, 368].contains(&pos) {
                        5
                    } else {
                        180
                    }
                );
            }
        }
        assert!(decoder.read_next_frame().unwrap().is_none());
    }
    #[test]
    fn gif_editor_fixture() {
        let mut movie = Movie::new(256, 80).unwrap();
        let mut raw = vec![0; 256 * 80 * 4];
        for (i, p) in raw.chunks_exact_mut(4).enumerate() {
            let n = i % 256;
            let rgb = if n < 216 {
                [
                    (n % 6 * 51) as u8,
                    (n / 6 % 6 * 51) as u8,
                    (n / 36 * 51) as u8,
                ]
            } else {
                [((n - 216) * 255 / 39) as u8; 3]
            };
            p[..3].copy_from_slice(&rgb);
            p[3] = 255;
        }
        movie.add(&raw, 0).unwrap();
        for i in 1..=4 {
            for y in 20..50 {
                for x in 42 * i..42 * i + 32 {
                    let pos = (y * 256 + x) * 4;
                    raw[pos..pos + 4].copy_from_slice(&[255, 255, 255, 255]);
                }
            }
            movie.add(&raw, (i * 200) as u64).unwrap();
        }
        let data = movie.finish(1000).unwrap();
        let mut decoder = gif::Decoder::new(&data[..]).unwrap();
        assert_eq!(decoder.read_next_frame().unwrap().unwrap().width, 256);
        assert_eq!(decoder.read_next_frame().unwrap().unwrap().width, 32);
        if let Some(dir) = std::env::var_os("FLOWDECK_GIF_TEST_DIR") {
            let path = std::path::PathBuf::from(dir).join("native.gif");
            let mut file = std::fs::File::create_new(path).unwrap();
            std::io::Write::write_all(&mut file, &data).unwrap();
        }
    }
    #[test]
    fn annotated_gif_frames() {
        use crate::ink::{Mark, Style, Tool};
        for tool in [Tool::Mosaic, Tool::Brush, Tool::Fill] {
            let mut m = Movie::new(64, 48).unwrap();
            let mut expected = Movie::new(64, 48).unwrap();
            let mark = Mark {
                tool,
                points: vec![(12, 12), (45, 32)],
                style: Style::default(),
                text: String::new(),
            };
            m.marks.push(mark.clone());
            for i in 0..4u64 {
                let mut frame = Vec::new();
                for n in 0..64 * 48 {
                    let v = if (n + i) % 2 == 0 { 255 } else { 0 };
                    frame.extend([v, 255 - v, 0, 255]);
                }
                let mut reference = frame.clone();
                crate::ink::apply(&mut reference, 64, 48, &mark);
                assert_ne!(reference, frame);
                m.capture(&mut frame, 100 * i).unwrap();
                expected.add(&reference, 100 * i).unwrap();
                assert_eq!(frame, reference);
            }
            let bytes = m.finish(400).unwrap();
            assert_eq!(bytes, expected.finish(400).unwrap());
            let mut decoder = gif::Decoder::new(&bytes[..]).unwrap();
            let mut count = 0;
            while decoder.read_next_frame().unwrap().is_some() {
                count += 1;
            }
            assert_eq!(count, 4);
        }
    }
    #[test]
    fn gif_roundtrip() {
        let mut m = Movie::new(4, 3).unwrap();
        let red = [0, 0, 255, 255].repeat(12);
        let blue = [255, 0, 0, 255].repeat(12);
        m.add(&red, 0).unwrap();
        m.add(&red, 100).unwrap();
        m.add(&blue, 200).unwrap();
        let data = m.finish(300).unwrap();
        let folder = std::env::temp_dir().join(format!("FlowDeck-测试录像-{}", std::process::id()));
        std::fs::create_dir(&folder).unwrap();
        let output = auto_gif(&folder, &data).unwrap();
        let saved = std::fs::read(&output).unwrap();
        assert_eq!(saved, data);
        let original = folder.join("已有录像.gif");
        std::fs::write(&original, b"original file").unwrap();
        let alternative = save_gif_at(original.clone(), &data).unwrap();
        assert_ne!(alternative, original);
        assert_eq!(alternative.parent(), original.parent());
        assert_eq!(std::fs::read(&original).unwrap(), b"original file");
        assert_eq!(std::fs::read(&alternative).unwrap(), data);
        std::fs::remove_file(&original).unwrap();
        std::fs::remove_file(&alternative).unwrap();
        std::fs::remove_file(&output).unwrap();
        assert_eq!(std::fs::read_dir(&folder).unwrap().count(), 0);
        std::fs::remove_dir(&folder).unwrap();
        let mut d = gif::Decoder::new(&saved[..]).unwrap();
        let first = d.read_next_frame().unwrap().unwrap();
        assert_eq!((first.width, first.height, first.delay), (4, 3, 20));
        assert_eq!(first.buffer[0], 180);
        let second = d.read_next_frame().unwrap().unwrap();
        assert_eq!((second.buffer[0], second.delay), (5, 10));
        assert!(d.read_next_frame().unwrap().is_none());
    }
}
