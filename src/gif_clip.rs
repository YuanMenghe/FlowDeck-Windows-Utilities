use crate::store::Content;
use std::{
    fs,
    io::{self, Cursor, Write},
    path::{Path, PathBuf},
    time::{Duration, SystemTime},
};
use windows_sys::Win32::{
    Foundation::HWND,
    UI::WindowsAndMessaging::{KillTimer, SetTimer},
};

pub const MAX: usize = 64 << 20;
pub const CLEAN: usize = 0x474946;
pub const PLAY: usize = 0x474947;

#[cfg(test)]
mod tests {
    use super::*;
    fn animation() -> Vec<u8> {
        let mut bytes = vec![];
        {
            let mut enc = gif::Encoder::new(&mut bytes, 2, 1, &[255, 0, 0, 0, 255, 0]).unwrap();
            for (left, row) in [(0, vec![0, 0]), (1, vec![1])] {
                enc.write_frame(&gif::Frame {
                    width: row.len() as u16,
                    height: 1,
                    left,
                    buffer: row.into(),
                    delay: 12,
                    dispose: gif::DisposalMethod::Keep,
                    ..Default::default()
                })
                .unwrap();
            }
        }
        bytes
    }
    #[test]
    #[ignore = "overwrites the real clipboard; explicit consent required"]
    fn gif_clipboard_roundtrip() -> io::Result<()> {
        use std::ptr::{null, null_mut};
        use windows_sys::{
            w,
            Win32::{System::DataExchange::*, UI::WindowsAndMessaging::*},
        };
        assert_eq!(
            std::env::var("FD_GIF_CLIPBOARD_TEST").as_deref(),
            Ok("synthetic-only")
        );
        let dir = std::env::temp_dir().join(format!("flowdeck-gif-probe-{}", std::process::id()));
        fs::create_dir(&dir)?;
        let bytes = animation();
        let mut db = crate::store::Store::open(dir.clone())?;
        unsafe {
            let create = || {
                CreateWindowExW(
                    0,
                    w!("STATIC"),
                    w!("FlowDeck synthetic GIF"),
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
            let owner = create();
            let target = create();
            assert!(!owner.is_null() && !target.is_null());
            let seq = GetClipboardSequenceNumber();
            publish(owner, &bytes, || GetClipboardSequenceNumber() == seq).unwrap();
            let check = || {
                assert_eq!(GetClipboardOwner(), owner);
                assert_ne!(
                    IsClipboardFormatAvailable(RegisterClipboardFormatW(w!("image/gif"))),
                    0
                );
                let paths = crate::clipio::drop_paths(target).unwrap();
                assert_eq!(paths.len(), 1);
                let path = PathBuf::from(&paths[0]);
                assert_eq!(path.parent(), folder().as_deref());
                assert_eq!(fs::read(&path).unwrap(), bytes);
                path
            };
            let first = check();
            let seq = GetClipboardSequenceNumber();
            db.insert_gif(&bytes)?;
            drop(db);
            let db = crate::store::Store::open(dir.clone())?;
            let again = db.gif(db.entries[0].id)?.unwrap();
            publish(owner, &again, || GetClipboardSequenceNumber() == seq).unwrap();
            assert_ne!(check(), first);
            DestroyWindow(target);
            DestroyWindow(owner);
            drop(db);
        }
        fs::remove_dir_all(dir)
    }
    #[test]
    fn gif_loop_and_retention() -> io::Result<()> {
        use crate::store::Store;
        let dir = std::env::temp_dir().join(format!(
            "flowdeck-anim-{}-{}",
            std::process::id(),
            SystemTime::now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&dir)?;
        let bytes = animation();
        let mut player = Player::new(bytes.clone(), true)?;
        assert_eq!(player.delay, 120);
        let start = player.pixels.clone();
        player.advance()?;
        assert_eq!(player.pixels, [0, 0, 255, 255, 0, 255, 0, 255]);
        player.advance()?;
        assert_eq!(player.pixels, start);
        let mut db = Store::open(dir.clone())?;
        db.insert_gif(&bytes)?;
        db.insert_gif(&bytes)?;
        assert_eq!(db.entries.len(), 1);
        let id = db.entries[0].id;
        db.toggle(id)?;
        drop(db);
        let mut db = Store::open(dir.clone())?;
        for n in 0..201 {
            db.insert(Content::Text(format!("test {n}")))?;
        }
        assert_eq!(db.entries.len(), 201);
        assert_eq!(db.gif(id)?.unwrap(), bytes);
        let file = stage(&dir, &bytes)?;
        let future = SystemTime::now() + Duration::from_secs(200);
        assert!(prune(&dir, SystemTime::now(), &[]));
        assert!(prune(&dir, future, &[file.to_string_lossy().into_owned()]));
        assert_eq!(fs::read(&file)?, bytes);
        assert!(!prune(&dir, future, &[]));
        assert!(!file.exists());
        let file2 = stage(&dir, &db.gif(id)?.unwrap())?;
        assert_eq!(fs::read(&file2)?, bytes);
        db.toggle(id)?;
        for n in 0..200 {
            db.insert(Content::Text(format!("next {n}")))?;
        }
        assert_eq!(db.entries.len(), 200);
        assert!(!db.is_gif(id));
        assert!(db.gif(id)?.is_none());
        drop(db);
        fs::remove_dir_all(dir)
    }
}

type Decoder = gif::Decoder<Cursor<std::sync::Arc<[u8]>>>;
fn decode(bytes: std::sync::Arc<[u8]>) -> io::Result<Decoder> {
    let mut o = gif::DecodeOptions::new();
    o.set_color_output(gif::ColorOutput::RGBA);
    o.check_frame_consistency(true);
    o.read_info(Cursor::new(bytes)).map_err(io::Error::other)
}

// Only FlowDeck recordings: opaque frames, Keep disposal, partial rectangles.
// Sample each patch directly onto a bounded preview surface.
pub struct Player {
    bytes: std::sync::Arc<[u8]>,
    decoder: Decoder,
    pub width: u32,
    pub height: u32,
    pub pixels: Vec<u8>,
    pub delay: u32,
}
impl Player {
    pub fn new(data: Vec<u8>, small: bool) -> io::Result<Self> {
        let bytes: std::sync::Arc<[u8]> = data.into();
        let decoder = decode(bytes.clone())?;
        let (w, h) = (decoder.width() as u32, decoder.height() as u32);
        if w == 0 || h == 0 || w * h > 24_000_000 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let scale = if small {
            (360.0 / w.max(h) as f64).min(1.)
        } else {
            1.
        };
        let width = ((w as f64 * scale) as u32).max(1);
        let height = ((h as f64 * scale) as u32).max(1);
        let mut p = Self {
            bytes,
            decoder,
            width,
            height,
            pixels: vec![255; (width * height * 4) as usize],
            delay: 0,
        };
        p.advance()?;
        Ok(p)
    }
    pub fn advance(&mut self) -> io::Result<()> {
        if !self.frame()? {
            self.decoder = decode(self.bytes.clone())?;
            if !self.frame()? {
                return Err(io::ErrorKind::InvalidData.into());
            }
        }
        Ok(())
    }
    fn frame(&mut self) -> io::Result<bool> {
        let (w, h) = (self.decoder.width() as u32, self.decoder.height() as u32);
        let Some(f) = self.decoder.read_next_frame().map_err(io::Error::other)? else {
            return Ok(false);
        };
        self.delay = (f.delay as u32 * 10).max(40);
        let (left, top) = (f.left as u32, f.top as u32);
        for y in 0..self.height {
            let sy = y * h / self.height;
            if sy < top || sy >= top + f.height as u32 {
                continue;
            }
            for x in 0..self.width {
                let sx = x * w / self.width;
                if sx < left || sx >= left + f.width as u32 {
                    continue;
                }
                let from = (((sy - top) * f.width as u32 + sx - left) * 4) as usize;
                let to = ((y * self.width + x) * 4) as usize;
                let c = &f.buffer[from..from + 4];
                self.pixels[to..to + 4].copy_from_slice(&[c[2], c[1], c[0], 255]);
            }
        }
        Ok(true)
    }
}
pub fn first(bytes: Vec<u8>) -> io::Result<Content> {
    let p = Player::new(bytes, false)?;
    Ok(Content::Image {
        width: p.width,
        height: p.height,
        bgra: p.pixels,
    })
}
fn folder() -> Option<PathBuf> {
    Some(PathBuf::from(std::env::var_os("LOCALAPPDATA")?).join("FlowDeck/GifTransfer"))
}
fn stage(dir: &Path, data: &[u8]) -> io::Result<PathBuf> {
    fs::create_dir_all(dir)?;
    let stamp = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let path = dir.join(format!("FlowDeck-{stamp:032x}.gif"));
    let mut out = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&path)?;
    if let Err(e) = out.write_all(data) {
        drop(out);
        let _ = fs::remove_file(&path);
        return Err(e);
    }
    Ok(path)
}
fn prune(dir: &Path, now: SystemTime, current: &[String]) -> bool {
    let Ok(files) = fs::read_dir(dir) else {
        return false;
    };
    let mut pending = false;
    for file in files.flatten() {
        let name = file.file_name();
        let Some(key) = name
            .to_str()
            .and_then(|s| s.strip_prefix("FlowDeck-"))
            .and_then(|s| s.strip_suffix(".gif"))
        else {
            continue;
        };
        if key.len() != 32
            || !key.bytes().all(|b| b.is_ascii_hexdigit())
            || !file.file_type().is_ok_and(|t| t.is_file())
        {
            continue;
        }
        let path = file.path();
        if current
            .iter()
            .any(|s| s.eq_ignore_ascii_case(&path.to_string_lossy()))
            || !file.metadata().and_then(|m| m.modified()).is_ok_and(|t| {
                now.duration_since(t).unwrap_or_default() >= Duration::from_secs(120)
            })
            || fs::remove_file(path).is_err()
        {
            pending = true
        }
    }
    pending
}
pub unsafe fn sweep(h: HWND) {
    KillTimer(h, CLEAN);
    if let Some(dir) = folder().filter(|d| d.is_dir()) {
        if crate::clipio::drop_paths(h).map_or(true, |paths| prune(&dir, SystemTime::now(), &paths))
        {
            SetTimer(h, CLEAN, 60000, None);
        }
    }
}
pub unsafe fn publish(
    h: HWND,
    bytes: &[u8],
    current: impl FnOnce() -> bool,
) -> Result<(), &'static str> {
    let dir = folder().ok_or("找不到临时目录")?;
    let path = stage(&dir, bytes).map_err(|_| "无法生成 GIF 临时文件")?;
    SetTimer(h, CLEAN, 60000, None);
    crate::clipio::write_gif(h, &path, bytes, current)
}
