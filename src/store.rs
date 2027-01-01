//! Local, user-bound DPAPI store. Only the searchable summaries stay resident.
use std::{
    collections::{hash_map::DefaultHasher, HashSet, VecDeque},
    fs::{self, File, OpenOptions},
    hash::Hasher,
    io::{self, Error, ErrorKind, Read, Write},
    os::windows::{
        ffi::OsStrExt,
        fs::OpenOptionsExt,
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
    },
    path::{Path, PathBuf},
    ptr::{null, null_mut},
};
use windows_sys::Win32::{
    Foundation::LocalFree,
    Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    },
    Storage::FileSystem::{
        MoveFileExW, FILE_SHARE_DELETE, FILE_SHARE_READ, MOVEFILE_REPLACE_EXISTING,
        MOVEFILE_WRITE_THROUGH,
    },
    System::Memory::{
        CreateFileMappingW, MapViewOfFile, UnmapViewOfFile, FILE_MAP_READ,
        MEMORY_MAPPED_VIEW_ADDRESS, PAGE_READONLY,
    },
};

const RECENT: usize = 200;
const PINS: usize = 1024;
const TEXT: usize = 4 << 20;
#[path = "rich.rs"]
pub mod rich;
use rich::Formats;
const IMAGE: usize = 64 << 20;
const INDEX: &str = "history-v1.bin";
#[path = "retention.rs"]
pub mod retention;
use retention::Limits;

const LARGE_IMAGE: usize = 4 * 1024 * 1024;
const PREVIEW_CAPACITY: usize = 4;
#[derive(Debug, PartialEq, Clone)]
pub enum Content {
    Text(String),
    Image {
        width: u32,
        height: u32,
        bgra: Vec<u8>,
    },
}
#[derive(Clone)]
pub struct Entry {
    saved_at: u64,
    disk: u64,
    pub id: u64,
    pub pinned: bool,
    pub summary: String,
    pub dims: Option<(u32, u32)>,
    fingerprint: u64,
    pub(crate) truncated: bool,
}
#[cfg(test)]
thread_local! {
    pub(crate) static SEARCH_READS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
}
pub struct Store {
    pub limits: Limits,
    pub trimmed: usize,
    pub entries: Vec<Entry>,
    dir: PathBuf,
    next: u64,
    _lock: Option<File>,
    // Most recently used first. Only sampled thumbnails are retained.
    preview: std::cell::RefCell<VecDeque<(u64, Content)>>,
}

#[derive(Clone, PartialEq, Eq)]
pub(crate) struct PreviewFile {
    path: PathBuf,
    pub(crate) id: u64,
    width: u32,
    height: u32,
}

impl PreviewFile {
    pub(crate) fn read(&self) -> io::Result<Content> {
        let size = pixels(self.width, self.height)?;
        let blob = if size >= LARGE_IMAGE {
            decrypt_preview(&self.path, size + 8)?
        } else {
            decrypt(&self.path, size + 8)?
        };
        let mut data = blob.bytes();
        if u64::from_le_bytes(take(&mut data)?) != self.id {
            return Err(invalid());
        }
        sample_image(self.width, self.height, data)
    }
}

fn invalid() -> Error {
    Error::new(ErrorKind::InvalidData, "历史记录格式错误或内容超过上限")
}
fn pixels(w: u32, h: u32) -> io::Result<usize> {
    let n = u64::from(w) * u64::from(h);
    if n == 0 || n > (IMAGE / 4) as u64 {
        return Err(invalid());
    }
    Ok(n as usize * 4)
}

// Same nearest-neighbour coordinates as the tray preview, but sample from
// successive output chunks instead of allocating a full-resolution bitmap.
fn sample_image(width: u32, height: u32, data: &[u8]) -> io::Result<Content> {
    use miniz_oxide::{
        inflate::stream::{inflate, InflateState},
        DataFormat, MZFlush, MZStatus,
    };
    let expected = pixels(width, height)?;
    let scale = (384. / width as f64).min(284. / height as f64).min(1.);
    let w = (width as f64 * scale).round().max(1.) as u32;
    let h = (height as f64 * scale).round().max(1.) as u32;
    let size = pixels(w, h)?;
    let mut bgra = Vec::with_capacity(size);
    let mut offset = 0;
    let mut sample = |chunk: &[u8]| -> io::Result<()> {
        let end = offset + chunk.len();
        if end > expected {
            return Err(invalid());
        }
        while bgra.len() < size {
            let i = bgra.len() / 4;
            let x = (i % w as usize) * width as usize / w as usize;
            let y = (i / w as usize) * height as usize / h as usize;
            let channel = bgra.len() % 4;
            let pos = (y * width as usize + x) * 4 + channel;
            if pos >= end {
                break;
            }
            let n = (4 - channel).min(end - pos);
            bgra.extend_from_slice(&chunk[pos - offset..pos - offset + n]);
        }
        offset = end;
        Ok(())
    };
    if data.len() == expected {
        sample(data)?;
    } else if data.len() < expected && data.starts_with(b"FDZ1") {
        let mut state = InflateState::new_boxed(DataFormat::Zlib);
        let mut input = &data[4..];
        let mut buffer = vec![0; 64 * 1024];
        loop {
            let result = inflate(&mut state, input, &mut buffer, MZFlush::None);
            input = &input[result.bytes_consumed..];
            sample(&buffer[..result.bytes_written])?;
            match result.status {
                Ok(MZStatus::StreamEnd) if input.is_empty() => break,
                Ok(MZStatus::Ok) if result.bytes_consumed + result.bytes_written > 0 => (),
                _ => return Err(invalid()),
            }
        }
    } else {
        return Err(invalid());
    }
    if offset != expected || bgra.len() != size {
        return Err(invalid());
    }
    Ok(Content::Image {
        width: w,
        height: h,
        bgra,
    })
}

#[test]
fn large_preview_lifetime() {
    let dir = std::env::temp_dir().join(format!(
        "fd-large-preview-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir(&dir).unwrap();
    let mut db = Store::open(dir.clone()).unwrap();
    let mut seed = 526u32;
    let bgra: Vec<u8> = (0..3840 * 2160 * 4)
        .map(|i| {
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            if i % 4 == 3 {
                255
            } else {
                (seed >> 24) as u8
            }
        })
        .collect();
    let expected = sample_image(3840, 2160, &bgra).unwrap();
    db.insert(Content::Image {
        width: 3840,
        height: 2160,
        bgra,
    })
    .unwrap();
    let id = db.entries[0].id;
    assert_eq!(db.preview.borrow().front().unwrap().0, id);
    let measure = |store: &Store| {
        let t = std::time::Instant::now();
        let image = store.preview_image(id).unwrap();
        let ms = t.elapsed().as_secs_f64() * 1000.;
        assert_eq!(image, expected);
        ms
    };
    let fresh = measure(&db);
    drop(db);
    let mut db = Store::open(dir.clone()).unwrap();
    assert!(db.preview.borrow().is_empty());
    let cold = measure(&db);
    let repeat = measure(&db);
    println!("4K preview ms: after copy={fresh:.3}, after restart={cold:.3}, repeated={repeat:.3}");
    db.insert(Content::Image {
        width: 1024,
        height: 1024,
        bgra: vec![245; LARGE_IMAGE],
    })
    .unwrap();
    let other = db.entries[0].id;
    assert_ne!(other, id);
    assert_eq!(db.preview.borrow().len(), 2);
    let alternating = |db: &mut Store, single: bool| {
        db.preview.get_mut().clear();
        let _ = db.preview_image(other).unwrap();
        measure(db);
        let start = std::time::Instant::now();
        for _ in 0..4 {
            if single {
                db.trim_previews();
            }
            db.preview_image(other).unwrap();
            if single {
                db.trim_previews();
            }
            measure(db);
        }
        start.elapsed().as_secs_f64() * 1000.
    };
    let single = alternating(&mut db, true);
    let cached = alternating(&mut db, false);
    println!("4K + 1024px, four round trips ms: one cached={single:.3}, both cached={cached:.3}");
    assert_eq!(db.preview.borrow().front().unwrap().0, id);
    db.remove(other).unwrap();
    assert_eq!(db.preview.borrow().len(), 1);
    for value in 1..=PREVIEW_CAPACITY as u8 {
        db.insert(Content::Image {
            width: 1024,
            height: 1024,
            bgra: vec![value; LARGE_IMAGE],
        })
        .unwrap();
    }
    assert_eq!(db.preview.borrow().len(), PREVIEW_CAPACITY);
    assert!(!db.preview.borrow().iter().any(|(key, _)| *key == id));
    db.trim_previews();
    assert_eq!(db.preview.borrow().len(), 1);
    db.clear().unwrap();
    assert!(db.preview.borrow().is_empty() && db.preview_image(id).is_err());
    drop(db);
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn preview_stream_matches_pixels() {
    for (w, h, a, b) in [
        (1, 1, 1, 1),
        (128, 128, 128, 128),
        (641, 357, 384, 214),
        (3840, 2160, 384, 216),
        (1, 100000, 1, 284),
        (100000, 1, 384, 1),
    ] {
        let mut raw = vec![0; pixels(w, h).unwrap()];
        for (i, p) in raw.chunks_exact_mut(4).enumerate() {
            p.copy_from_slice(&[i as u8, (i / w as usize) as u8, (i >> 12) as u8, 255]);
        }
        raw[..4].copy_from_slice(b"FDZ1");
        let mut expected = Vec::new();
        for y in 0..b {
            for x in 0..a {
                let idx = ((y * h / b) * w + x * w / a) as usize * 4;
                expected.extend_from_slice(&raw[idx..idx + 4]);
            }
        }
        let image = Content::Image {
            width: a,
            height: b,
            bgra: expected,
        };
        assert_eq!(sample_image(w, h, &raw).unwrap(), image);
        if raw.len() == 4 {
            continue;
        }
        let mut packed = b"FDZ1".to_vec();
        packed.extend(miniz_oxide::deflate::compress_to_vec_zlib(&raw, 1));
        assert_eq!(sample_image(w, h, &packed).unwrap(), image);
        assert!(sample_image(w, h, &packed[..packed.len() - 1]).is_err());
        assert!(sample_image(w, h + 1, &packed).is_err());
        if h > 1 {
            assert!(sample_image(w, h - 1, &packed).is_err());
        }
    }
}

struct Blob(CRYPT_INTEGER_BLOB);
impl Drop for Blob {
    fn drop(&mut self) {
        unsafe {
            LocalFree(self.0.pbData.cast());
        }
    }
}
impl Blob {
    fn bytes(&self) -> &[u8] {
        // Both DPAPI calls return a LocalAlloc buffer valid until LocalFree.
        unsafe { std::slice::from_raw_parts(self.0.pbData, self.0.cbData as usize) }
    }
    fn convert(buf: &[u8], protect: bool) -> io::Result<Self> {
        let input = CRYPT_INTEGER_BLOB {
            cbData: buf.len().try_into().map_err(|_| invalid())?,
            pbData: buf.as_ptr().cast_mut(),
        };
        let mut out = CRYPT_INTEGER_BLOB {
            cbData: 0,
            pbData: null_mut(),
        };
        let ok = unsafe {
            if protect {
                CryptProtectData(
                    &input,
                    null(),
                    null(),
                    null(),
                    null(),
                    CRYPTPROTECT_UI_FORBIDDEN,
                    &mut out,
                )
            } else {
                CryptUnprotectData(
                    &input,
                    null_mut(),
                    null(),
                    null(),
                    null(),
                    CRYPTPROTECT_UI_FORBIDDEN,
                    &mut out,
                )
            }
        };
        if ok == 0 {
            return Err(Error::last_os_error());
        }
        if out.pbData.is_null() {
            return Err(invalid());
        }
        Ok(Self(out))
    }
}
fn decrypt(path: &Path, max: usize) -> io::Result<Blob> {
    decrypt_buffered(File::open(path)?, max)
}

fn decrypt_buffered(file: File, max: usize) -> io::Result<Blob> {
    let limit = max + 65536;
    let mut bytes = Vec::new();
    file.take(limit as u64 + 1).read_to_end(&mut bytes)?;
    if bytes.len() > limit {
        return Err(invalid());
    }
    decrypt_bytes(&bytes, max)
}

fn decrypt_bytes(bytes: &[u8], max: usize) -> io::Result<Blob> {
    let out = Blob::convert(bytes, false)?;
    if out.bytes().len() > max {
        return Err(invalid());
    }
    Ok(out)
}

struct PreviewView(MEMORY_MAPPED_VIEW_ADDRESS);

impl Drop for PreviewView {
    fn drop(&mut self) {
        unsafe { UnmapViewOfFile(self.0) };
    }
}

fn decrypt_preview(path: &Path, max: usize) -> io::Result<Blob> {
    // Deny in-place writes while the mapping is used, but allow rename and delete.
    let file = match OpenOptions::new()
        .read(true)
        .share_mode(FILE_SHARE_READ | FILE_SHARE_DELETE)
        .open(path)
    {
        Ok(file) => file,
        Err(e) if e.raw_os_error() == Some(32) => return decrypt(path, max),
        Err(e) => return Err(e),
    };
    let size = file.metadata()?.len();
    if size > (max + 65536) as u64 {
        return Err(invalid());
    }
    if size < LARGE_IMAGE as u64 {
        return decrypt_buffered(file, max);
    }
    let size = size as usize;
    let view = unsafe {
        let raw = CreateFileMappingW(file.as_raw_handle(), null(), PAGE_READONLY, 0, 0, null());
        if raw.is_null() {
            return decrypt_buffered(file, max);
        }
        let mapping = OwnedHandle::from_raw_handle(raw);
        let address = MapViewOfFile(mapping.as_raw_handle(), FILE_MAP_READ, 0, 0, size);
        if address.Value.is_null() {
            return decrypt_buffered(file, max);
        }
        PreviewView(address)
    };
    // The bounded, read-only view stays live during DPAPI; the returned Blob owns its own memory.
    decrypt_bytes(
        unsafe { std::slice::from_raw_parts(view.0.Value.cast(), size) },
        max,
    )
}
fn save(path: &Path, data: &[u8]) -> io::Result<()> {
    // A scanner can hold a just-written Windows file across replacement.
    // Retry only transient access/sharing errors and leave the old index intact.
    for delay in [8, 20, 50, 100] {
        match save_once(path, data) {
            Err(e) if matches!(e.raw_os_error(), Some(5 | 32 | 33)) => {
                std::thread::sleep(std::time::Duration::from_millis(delay))
            }
            result => return result,
        }
    }
    save_once(path, data)
}
fn save_once(path: &Path, data: &[u8]) -> io::Result<()> {
    let tmp = path.with_extension("new");
    let blob = Blob::convert(data, true)?;
    let mut file = File::create(&tmp)?;
    file.write_all(blob.bytes())?;
    file.sync_all()?;
    drop(file);
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<u16>>();
    if unsafe {
        MoveFileExW(
            wide(&tmp).as_ptr(),
            wide(path).as_ptr(),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
        )
    } == 0
    {
        return Err(Error::last_os_error());
    }
    Ok(())
}
fn item(dir: &Path, id: u64) -> PathBuf {
    dir.join(format!("clip-{id:016x}.bin"))
}
fn take<const N: usize>(r: &mut &[u8]) -> io::Result<[u8; N]> {
    let mut out = [0; N];
    r.read_exact(&mut out)?;
    Ok(out)
}
impl Store {
    pub fn open(dir: PathBuf) -> io::Result<Self> {
        Self::load(dir, false)
    }
    fn load(dir: PathBuf, snapshot: bool) -> io::Result<Self> {
        let lock = if snapshot {
            None
        } else {
            fs::create_dir_all(&dir)?;
            Some(
                OpenOptions::new()
                    .create(true)
                    .truncate(false)
                    .write(true)
                    .share_mode(0)
                    .open(dir.join("history.lock"))?,
            )
        };
        let mut s = Self {
            limits: Limits::default(),
            trimmed: 0,
            entries: Vec::new(),
            dir,
            next: 1,
            _lock: lock,
            preview: Default::default(),
        };
        let path = s.dir.join(INDEX);
        if !path.try_exists()? {
            if snapshot {
                return Ok(s);
            }
            // Never discard data if the index went missing.
            for file in fs::read_dir(&s.dir)? {
                let name = file?.file_name();
                let name = name.to_string_lossy();
                if name.starts_with("clip-") && name.ends_with(".bin") {
                    return Err(invalid());
                }
            }
            s.commit(vec![], 1)?;
            return Ok(s);
        }
        let blob = decrypt(&path, 1 << 20)?;
        let mut r = blob.bytes();
        let extended = match &take::<4>(&mut r)? {
            b"FDH1" => false,
            b"FDH2" => {
                s.limits = Limits::decode(&mut r)?;
                true
            }
            _ => return Err(invalid()),
        };
        s.next = u64::from_le_bytes(take(&mut r)?);
        if s.next == 0 {
            return Err(invalid());
        }
        let mut ids = HashSet::new();
        let mut pins = 0;
        while !r.is_empty() {
            let saved_at = if extended {
                u64::from_le_bytes(take(&mut r)?)
            } else {
                0
            };
            let id = u64::from_le_bytes(take(&mut r)?);
            let flags = take::<1>(&mut r)?[0];
            let pinned = flags & 1 != 0;
            if id == 0
                || id >= s.next
                || !ids.insert(id)
                || flags > 3
                || (pinned && pins != s.entries.len())
            {
                return Err(invalid());
            }
            pins += usize::from(pinned);
            if pins > PINS || ids.len() - pins > RECENT {
                return Err(invalid());
            }
            let fingerprint = u64::from_le_bytes(take(&mut r)?);
            let w = u32::from_le_bytes(take(&mut r)?);
            let h = u32::from_le_bytes(take(&mut r)?);
            let dims = if (w, h) == (0, 0) {
                None
            } else {
                pixels(w, h)?;
                Some((w, h))
            };
            let n = u16::from_le_bytes(take(&mut r)?) as usize;
            if n > 400 || n > r.len() {
                return Err(invalid());
            }
            let summary = std::str::from_utf8(&r[..n])
                .map_err(|_| invalid())?
                .to_owned();
            r = &r[n..];
            s.entries.push(Entry {
                saved_at,
                disk: 0,
                id,
                pinned,
                dims,
                summary,
                fingerprint,
                truncated: flags & 2 != 0,
            });
        }
        if snapshot {
            if s.limits.days != 0 {
                let expired = s.preview_limits(s.limits)?;
                s.entries.retain(|e| !expired.contains(&e.id));
            }
            return Ok(s);
        }
        // Interrupted inserts and post-commit deletes may leave encrypted orphans.
        for file in fs::read_dir(&s.dir)? {
            let file = file?;
            let name = file.file_name();
            let Some(name) = name.to_str() else { continue };
            let Some(stem) = name
                .strip_prefix("clip-")
                .and_then(|v| v.strip_suffix(".bin").or_else(|| v.strip_suffix(".new")))
            else {
                continue;
            };
            if stem.len() == 16 {
                if let Ok(id) = u64::from_str_radix(stem, 16) {
                    if (id <= s.next && !ids.contains(&id)) || name.ends_with(".new") {
                        let _ = fs::remove_file(file.path());
                    }
                }
            }
        }
        Ok(s)
    }
    fn commit(&mut self, entries: Vec<Entry>, next: u64) -> io::Result<()> {
        if self._lock.is_none() {
            return Err(invalid());
        }
        let extended = self.limits != Limits::default();
        let mut bytes = if extended {
            b"FDH2".to_vec()
        } else {
            b"FDH1".to_vec()
        };
        if extended {
            self.limits.encode(&mut bytes)?;
        }
        bytes.extend(next.to_le_bytes());
        for e in &entries {
            if extended {
                bytes.extend(e.saved_at.to_le_bytes());
            }
            bytes.extend(e.id.to_le_bytes());
            bytes.push(e.pinned as u8 | ((e.truncated as u8) << 1));
            bytes.extend(e.fingerprint.to_le_bytes());
            let (w, h) = e.dims.unwrap_or_default();
            bytes.extend(w.to_le_bytes());
            bytes.extend(h.to_le_bytes());
            bytes.extend((e.summary.len() as u16).to_le_bytes());
            bytes.extend(e.summary.as_bytes());
        }
        save(&self.dir.join(INDEX), &bytes)?;
        self.preview
            .get_mut()
            .retain(|(id, _)| entries.iter().any(|e| e.id == *id));
        self.entries = entries;
        self.next = next;
        Ok(())
    }
    pub fn read(&self, id: u64) -> io::Result<Content> {
        self.read_full(id).map(|pair| pair.0)
    }
    pub fn trim_previews(&mut self) {
        self.preview.get_mut().truncate(1);
    }

    pub(crate) fn cache_preview(&self, id: u64, image: Content) {
        let mut cache = self.preview.borrow_mut();
        cache.retain(|(key, _)| *key != id);
        cache.push_front((id, image));
        cache.truncate(PREVIEW_CAPACITY);
    }

    pub(crate) fn cached_preview(&self, id: u64) -> Option<Content> {
        let mut cache = self.preview.borrow_mut();
        let at = cache.iter().position(|(key, _)| *key == id)?;
        let entry = cache.remove(at)?;
        let preview = entry.1.clone();
        cache.push_front(entry);
        Some(preview)
    }

    fn preview_file(&self, id: u64) -> io::Result<PreviewFile> {
        let (width, height) = self
            .entries
            .iter()
            .find(|e| e.id == id)
            .and_then(|entry| entry.dims)
            .ok_or_else(invalid)?;
        Ok(PreviewFile {
            path: item(&self.dir, id),
            id,
            width,
            height,
        })
    }

    pub(crate) fn large_preview_file(&self, id: u64) -> Option<PreviewFile> {
        let source = self.preview_file(id).ok()?;
        (pixels(source.width, source.height).ok()? >= LARGE_IMAGE).then_some(source)
    }

    pub fn preview_image(&self, id: u64) -> io::Result<Content> {
        if let Some(preview) = self.cached_preview(id) {
            return Ok(preview);
        }
        let source = self.preview_file(id)?;
        let small = source.read()?;
        if pixels(source.width, source.height)? >= LARGE_IMAGE {
            self.cache_preview(id, small.clone());
        }
        Ok(small)
    }
    pub fn read_full(&self, id: u64) -> io::Result<(Content, Formats)> {
        if let Some(bytes) = self.gif(id)? {
            return Ok((crate::gif_clip::first(bytes)?, Formats::default()));
        }
        let entry = self
            .entries
            .iter()
            .find(|e| e.id == id)
            .ok_or_else(invalid)?;
        let max = match entry.dims {
            Some((w, h)) => pixels(w, h)?,
            None => rich::MAX,
        };
        let blob = decrypt(&item(&self.dir, id), max + 8)?;
        let mut r = blob.bytes();
        if u64::from_le_bytes(take(&mut r)?) != id {
            return Err(invalid());
        }
        let image = match entry.dims {
            Some((width, height)) if r.len() == max => Ok(Content::Image {
                width,
                height,
                bgra: r.to_vec(),
            }),
            Some((width, height)) if r.len() < max && r.starts_with(b"FDZ1") => {
                let bgra = miniz_oxide::inflate::decompress_to_vec_zlib_with_limit(&r[4..], max)
                    .map_err(|_| invalid())?;
                if bgra.len() != max {
                    return Err(invalid());
                }
                Ok(Content::Image {
                    width,
                    height,
                    bgra,
                })
            }
            Some(_) => Err(invalid()),
            None => return Formats::unpack(r).map(|(t, f)| (Content::Text(t), f)),
        }?;
        Ok((image, Formats::default()))
    }
    #[cfg(test)]
    pub fn matches(&self, id: u64, query: &str) -> bool {
        let Some(e) = self.entries.iter().find(|e| e.id == id) else {
            return false;
        };
        self.matches_terms(e, &[query.to_lowercase().as_str()])
            .unwrap_or(false)
    }
    pub fn matches_terms(&self, e: &Entry, terms: &[&str]) -> io::Result<bool> {
        let contains_all = |text: &str| {
            let lower = text.to_lowercase();
            terms.iter().all(|term| lower.contains(*term))
        };
        if terms.is_empty() || contains_all(&e.summary) {
            return Ok(true);
        }
        if e.dims.is_some() || !e.truncated {
            return Ok(false);
        }
        #[cfg(test)]
        SEARCH_READS.set(SEARCH_READS.get() + 1);
        Ok(matches!(self.read(e.id)?,Content::Text(t) if contains_all(&t)))
    }
    pub fn insert(&mut self, content: Content) -> io::Result<()> {
        self.insert_full(content, Formats::default(), false)
    }
    // One encrypted blob per animation, using the same commit, pin and eviction
    // paths as all other history items. No persistent plaintext or sidecar.
    pub fn is_gif(&self, id: u64) -> bool {
        self.entries
            .iter()
            .any(|e| e.id == id && e.dims.is_some() && e.summary.starts_with("GIF "))
    }
    pub fn gif(&self, id: u64) -> io::Result<Option<Vec<u8>>> {
        if !self.is_gif(id) {
            return Ok(None);
        }
        let blob = decrypt(&item(&self.dir, id), crate::gif_clip::MAX + 8)?;
        let mut r = blob.bytes();
        if u64::from_le_bytes(take(&mut r)?) != id || !r.starts_with(b"GIF89a") {
            return Err(invalid());
        }
        Ok(Some(r.to_vec()))
    }
    pub fn insert_gif(&mut self, data: &[u8]) -> io::Result<()> {
        if data.len() > crate::gif_clip::MAX || !data.starts_with(b"GIF89a") {
            return Err(invalid());
        }
        let mut header = &data[6..];
        let w = u16::from_le_bytes(take(&mut header)?) as u32;
        let h = u16::from_le_bytes(take(&mut header)?) as u32;
        pixels(w, h)?;
        let mut hash = DefaultHasher::new();
        hash.write(data);
        let fingerprint = hash.finish();
        let mut entries = self.entries.clone();
        for i in 0..entries.len() {
            let e = &entries[i];
            if e.fingerprint == fingerprint && self.gif(e.id)?.as_deref() == Some(data) {
                if e.pinned {
                    return Ok(());
                }
                let e = entries.remove(i);
                return self.promote(entries, e, self.next);
            }
        }
        let id = self.next;
        let next = id.checked_add(1).ok_or_else(invalid)?;
        let path = item(&self.dir, id);
        if path.try_exists()? {
            return Err(invalid());
        }
        let mut payload = Vec::with_capacity(data.len() + 8);
        payload.extend(id.to_le_bytes());
        payload.extend(data);
        save(&path, &payload)?;
        let result = self.promote(
            entries,
            Entry {
                saved_at: 0,
                disk: 0,
                id,
                summary: format!("GIF {w} × {h}"),
                dims: Some((w, h)),
                pinned: false,
                truncated: false,
                fingerprint,
            },
            next,
        );
        if result.is_err() {
            let _ = fs::remove_file(path);
        }
        result
    }
    pub fn insert_full(
        &mut self,
        content: Content,
        formats: Formats,
        pinned: bool,
    ) -> io::Result<()> {
        self.write_entry(content, formats, pinned, None)
    }

    pub fn replace_text(&mut self, id: u64, text: String, formats: Formats) -> io::Result<u64> {
        if text.trim().is_empty() || text.contains('\0') {
            return Err(invalid());
        }
        let slot = self
            .entries
            .iter()
            .position(|e| e.id == id && e.dims.is_none())
            .ok_or_else(invalid)?;
        let new_id = self.next;
        self.write_entry(
            Content::Text(text),
            formats,
            self.entries[slot].pinned,
            Some(slot),
        )?;
        Ok(new_id)
    }

    fn write_entry(
        &mut self,
        content: Content,
        formats: Formats,
        pinned: bool,
        replacing: Option<usize>,
    ) -> io::Result<()> {
        if !formats.empty() && !matches!(content, Content::Text(_)) {
            return Err(invalid());
        }
        let (summary, dims, truncated, raw) = match &content {
            Content::Text(t) => {
                if t.is_empty() || t.len() > TEXT {
                    return Err(invalid());
                }
                let summary: String = t.chars().take(100).collect();
                let cut = summary.len() < t.len();
                (summary, None, cut, t.as_bytes())
            }
            Content::Image {
                width,
                height,
                bgra,
            } => {
                if pixels(*width, *height)? != bgra.len() {
                    return Err(invalid());
                }
                (
                    format!("图片 {width} × {height}"),
                    Some((*width, *height)),
                    false,
                    bgra.as_slice(),
                )
            }
        };
        let mut hasher = DefaultHasher::new();
        hasher.write(raw);
        if !formats.empty() {
            hasher.write_usize(formats.html.len());
            hasher.write(&formats.html);
            hasher.write(&formats.rtf);
        }
        let fingerprint = hasher.finish();
        let mut entries = self.entries.clone();
        if replacing.is_none() {
            if let Some(i) = entries.iter().position(|e| {
                e.dims == dims
                    && e.fingerprint == fingerprint
                    && self
                        .read_full(e.id)
                        .is_ok_and(|(old, extra)| old == content && extra == formats)
            }) {
                if entries[i].pinned {
                    // Copying a fixed item again must respect its manual position.
                    return Ok(());
                }
                let e = entries.remove(i);
                return self.promote(entries, e, self.next);
            }
        }
        let id = self.next;
        let next = id.checked_add(1).ok_or_else(invalid)?;
        let preview = dims
            .filter(|_| raw.len() >= LARGE_IMAGE)
            .and_then(|(w, h)| sample_image(w, h, raw).ok());
        let mut bytes = match content {
            Content::Text(t) => formats.pack(t)?,
            Content::Image { bgra, .. } => {
                // Fixed-size legacy pixels remain unambiguous, even if they start with FDZ1.
                if bgra.len() >= 1024 {
                    let packed = miniz_oxide::deflate::compress_to_vec_zlib(&bgra, 1);
                    if packed.len() + 4 < bgra.len() {
                        let mut out = Vec::with_capacity(packed.len() + 12);
                        out.extend_from_slice(b"FDZ1");
                        out.extend_from_slice(&packed);
                        out
                    } else {
                        bgra
                    }
                } else {
                    bgra
                }
            }
        };
        bytes.extend(id.to_le_bytes());
        bytes.rotate_right(8);
        let path = item(&self.dir, id);
        if path.try_exists()? {
            return Err(invalid());
        }
        save(&path, &bytes)?;
        let mut entry = Entry {
            saved_at: 0,
            disk: 0,
            id,
            summary,
            dims,
            pinned,
            truncated,
            fingerprint,
        };
        // Stage the encrypted body under a fresh ID. Only the index commit
        // makes it visible. An edit must never evict a different record.
        let result = if let Some(slot) = replacing {
            let old = entries[slot].id;
            entry.saved_at = entries[slot].saved_at;
            entries[slot] = entry;
            self.fits(&mut entries).and_then(|fits| {
                if !fits {
                    return Err(invalid());
                }
                self.commit(entries, next)?;
                let _ = fs::remove_file(item(&self.dir, old));
                Ok(())
            })
        } else {
            self.promote(entries, entry, next)
        };
        if result.is_err() {
            let _ = fs::remove_file(path);
        } else if let Some(small) = preview {
            if self.entries.iter().any(|e| e.id == id) {
                self.cache_preview(id, small);
            }
        }
        result
    }
    pub fn toggle(&mut self, id: u64) -> io::Result<()> {
        let mut entries = self.entries.clone();
        let i = entries
            .iter()
            .position(|e| e.id == id)
            .ok_or_else(invalid)?;
        let mut e = entries.remove(i);
        e.pinned = !e.pinned;
        if e.pinned && entries.partition_point(|e| e.pinned) >= PINS {
            return Err(Error::other("固定条目已达上限"));
        }
        self.promote(entries, e, self.next)
    }
    pub fn move_pin(&mut self, id: u64, movement: PinMove) -> io::Result<bool> {
        let count = self.entries.partition_point(|entry| entry.pinned);
        let pins = &self.entries[..count];
        let from = pins
            .iter()
            .position(|entry| entry.id == id)
            .ok_or_else(invalid)?;
        let to = match movement {
            PinMove::Top => 0,
            PinMove::Bottom => count - 1,
            PinMove::Up => from.saturating_sub(1),
            PinMove::Down => (from + 1).min(count - 1),
            PinMove::To(anchor) => pins
                .iter()
                .position(|entry| entry.id == anchor)
                .ok_or_else(invalid)?,
        };
        if from == to {
            return Ok(false);
        }
        let mut entries = self.entries.clone();
        let entry = entries.remove(from);
        entries.insert(to, entry);
        self.commit(entries, self.next)?;
        Ok(true)
    }
    pub fn remove(&mut self, id: u64) -> io::Result<()> {
        let mut entries = self.entries.clone();
        entries.retain(|e| e.id != id);
        self.commit(entries, self.next)?;
        fs::remove_file(item(&self.dir, id))
    }
    pub fn clear(&mut self) -> io::Result<()> {
        self.clear_history(false)
    }
    pub fn clear_history(&mut self, include_pinned: bool) -> io::Result<()> {
        let ids = self
            .entries
            .iter()
            .filter(|e| include_pinned || !e.pinned)
            .map(|e| e.id)
            .collect::<Vec<_>>();
        let pinned = self
            .entries
            .iter()
            .filter(|e| !include_pinned && e.pinned)
            .cloned()
            .collect();
        self.commit(pinned, self.next)?;
        let mut error = None;
        for id in ids {
            if let Err(err) = fs::remove_file(item(&self.dir, id)) {
                error = Some(err)
            }
        }
        error.map_or(Ok(()), Err)
    }
}

pub enum PinMove {
    Top,
    Bottom,
    Up,
    Down,
    To(u64),
}

// Only private pipes carry plaintext. The helper authenticates the complete
// archive before sending a restore. Newest entries are inserted last.
fn export_stream(s: &Store, mask: u8, mut out: impl Write) -> io::Result<()> {
    // Legacy callers select recent and/or pinned as whole groups.
    // The tagged mask selects individual text and image categories instead.
    let categories = match mask {
        1 => 3,
        2 => 12,
        3 => 15,
        0x11..=0x1f | 0x31..=0x3f => mask & 15,
        _ => return Err(invalid()),
    };
    let plain = mask & 0x20 != 0;
    let mut rows: Vec<_> = s
        .entries
        .iter()
        .rev()
        .filter(|e| {
            let index = 2 * u8::from(e.pinned) + u8::from(e.dims.is_some());
            categories & (1 << index) != 0
        })
        .collect();
    if plain {
        // Stripping HTML/RTF can make different entries identical. Restore
        // requires unique items. Prefer a pin, then the newest selected copy.
        // Keep only IDs between reads and confirm every fingerprint match.
        let mut seen = std::collections::HashMap::<u64, Vec<u64>>::new();
        let mut duplicates = std::collections::HashSet::new();
        for pinned in [true, false] {
            for e in rows
                .iter()
                .rev()
                .filter(|e| e.pinned == pinned && e.dims.is_none())
            {
                let Content::Text(text) = s.read(e.id)? else {
                    return Err(invalid());
                };
                let mut hash = DefaultHasher::new();
                hash.write(text.as_bytes());
                let ids = seen.entry(hash.finish()).or_default();
                for &id in ids.iter() {
                    if matches!(s.read(id)?, Content::Text(other) if other == text) {
                        duplicates.insert(e.id);
                        break;
                    }
                }
                if !duplicates.contains(&e.id) {
                    ids.push(e.id);
                }
            }
        }
        rows.retain(|e| !duplicates.contains(&e.id));
    }
    out.write_all(&(rows.len() as u32).to_le_bytes())?;
    for e in rows {
        let (w, h) = e.dims.unwrap_or_default();
        let (content, formats) = s.read_full(e.id)?;
        let bytes = match content {
            Content::Text(t) if plain => Formats::default().pack(t)?,
            Content::Text(t) => formats.pack(t)?,
            Content::Image { bgra, .. } => bgra,
        };
        out.write_all(&[e.pinned as u8])?;
        for n in [w, h, bytes.len() as u32] {
            out.write_all(&n.to_le_bytes())?;
        }
        out.write_all(&bytes)?;
    }
    Ok(())
}

fn restore_stream(s: &mut Store, mut input: impl Read) -> io::Result<()> {
    if !s.entries.is_empty() {
        return Err(invalid());
    }
    let mut n = [0; 4];
    input.read_exact(&mut n)?;
    let count = u32::from_le_bytes(n) as usize;
    if !(1..=RECENT + PINS).contains(&count) {
        return Err(invalid());
    }
    let dir = s
        .dir
        .join(format!("restore-{}-{}", std::process::id(), s.next));
    fs::create_dir(&dir)?;
    let mut moved = Vec::new();
    let result = (|| {
        let mut stage = Store::open(dir.clone())?;
        stage.next = s.next;
        let mut pins = 0;
        for i in 0..count {
            let mut header = [0; 13];
            input.read_exact(&mut header)?;
            let mut r = &header[1..];
            let w = u32::from_le_bytes(take(&mut r)?);
            let h = u32::from_le_bytes(take(&mut r)?);
            let len = u32::from_le_bytes(take(&mut r)?) as usize;
            let text = (w, h) == (0, 0);
            if header[0] > 1
                || len == 0
                || (text && len > rich::MAX)
                || (!text && pixels(w, h)? != len)
            {
                return Err(invalid());
            }
            let mut data = vec![0; len];
            input.read_exact(&mut data)?;
            let mut formats = Formats::default();
            let content = if text {
                let (plain, extra) = Formats::unpack(&data)?;
                formats = extra;
                Content::Text(plain)
            } else {
                Content::Image {
                    width: w,
                    height: h,
                    bgra: data,
                }
            };
            if header[0] == 1 {
                pins += 1;
            }
            if pins > PINS || i + 1 - pins > RECENT {
                return Err(invalid());
            }
            // Make room for a new pinned item even when all recent slots are full.
            stage.insert_full(content, formats, header[0] == 1)?;
            if stage.entries.len() != i + 1 {
                return Err(invalid());
            }
        }
        if input.read(&mut [0])? != 0 {
            return Err(invalid());
        }
        for e in &stage.entries {
            let dest = item(&s.dir, e.id);
            fs::rename(item(&dir, e.id), &dest)?;
            moved.push(dest);
        }
        if !s.fits(&mut stage.entries)? {
            return Err(invalid());
        }
        s.commit(stage.entries, stage.next)
    })();
    if result.is_err() {
        for p in moved {
            let _ = fs::remove_file(p);
        }
    }
    let _ = fs::remove_dir_all(dir);
    result
}

pub fn transfer(export: bool) -> i32 {
    let Some(root) = std::env::var_os("LOCALAPPDATA") else {
        return 2;
    };
    let dir = PathBuf::from(root).join("FlowDeck/HistoryLab");
    let Ok(mut store) = Store::load(dir, export) else {
        return 3;
    };
    let mut input = io::stdin().lock();
    let result = if export {
        let mut mask = [0];
        if input.read_exact(&mut mask).is_err() {
            return 2;
        }
        export_stream(&store, mask[0], io::stdout().lock())
    } else {
        if !store.entries.is_empty() {
            return 4;
        }
        restore_stream(&mut store, input)
    };
    if result.is_ok() {
        0
    } else {
        5
    }
}

#[test]
fn private_transfer_roundtrip() -> io::Result<()> {
    let root = std::env::temp_dir().join(format!(
        "flowdeck-transfer-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&root)?;
    let mut source = Store::open(root.join("source"))?;
    source.insert_full(
        Content::Text("bold".into()),
        Formats {
            html: vec![],
            rtf: br"{\rtf1\b bold}".to_vec(),
        },
        false,
    )?;
    source.insert(Content::Text("私人样本".into()))?;
    source.toggle(source.entries[0].id)?;
    source.insert(Content::Image {
        width: 1,
        height: 1,
        bgra: vec![1, 2, 3, 255],
    })?;
    let snapshot = Store::load(root.join("source"), true)?;
    let mut bytes = vec![];
    export_stream(&snapshot, 1, &mut bytes)?;
    assert!(!bytes.windows(12).any(|w| w == "私人样本".as_bytes()));
    bytes.clear();
    export_stream(&snapshot, 3, &mut bytes)?;
    assert!(bytes.windows(5).any(|w| w == br"{\rtf"));
    let mut dest = Store::open(root.join("dest"))?;
    assert!(restore_stream(&mut dest, &bytes[..bytes.len() - 1]).is_err());
    assert!(dest.entries.is_empty());
    restore_stream(&mut dest, &bytes[..])?;
    assert!(restore_stream(&mut dest, &bytes[..]).is_err());
    drop(dest);
    let dest = Store::open(root.join("dest"))?;
    let mut again = vec![];
    export_stream(&dest, 3, &mut again)?;
    assert_eq!(bytes, again);
    drop(dest);
    drop(source);
    fs::remove_dir_all(root)
}

#[test]
fn store_restart_dedup_and_search() -> io::Result<()> {
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "flowdeck-history-test-{}-{stamp}",
        std::process::id()
    ));
    fs::create_dir(&dir)?;
    let mut s = Store::open(dir.clone())?;
    assert!(Store::open(dir.clone()).is_err());
    let text = "图".repeat(120) + "AfterPreview";
    s.insert(Content::Text(text.clone()))?;
    let id = s.entries[0].id;
    s.toggle(id)?;
    s.insert(Content::Text(text.clone()))?;
    assert_eq!(s.entries.len(), 1);
    s.insert(Content::Image {
        width: 1,
        height: 1,
        bgra: vec![1, 2, 3, 255],
    })?;
    let image = s.entries[1].id;
    drop(s);
    let mut s = Store::open(dir.clone())?;
    assert!(s.matches(id, "afterpreview"));
    assert!(s.matches(image, "图片"));
    assert!(s.entries[0].pinned);
    assert_eq!(s.read(id)?, Content::Text(text));
    assert_eq!(
        s.read(image)?,
        Content::Image {
            width: 1,
            height: 1,
            bgra: vec![1, 2, 3, 255]
        }
    );
    s.remove(image)?;
    let pixels = vec![43u8; 256 * 256 * 4];
    s.insert(Content::Image {
        width: 256,
        height: 256,
        bgra: pixels.clone(),
    })?;
    let compressed_id = s.entries[1].id;
    assert!(fs::metadata(item(&dir, compressed_id))?.len() < pixels.len() as u64);
    assert_eq!(
        s.read(compressed_id)?,
        Content::Image {
            width: 256,
            height: 256,
            bgra: pixels
        }
    );
    let mut legacy = compressed_id.to_le_bytes().to_vec();
    legacy.extend_from_slice(&[70, 68, 90, 49].repeat(256 * 256));
    save(&item(&dir, compressed_id), &legacy)?;
    assert_eq!(
        s.read(compressed_id)?,
        Content::Image {
            width: 256,
            height: 256,
            bgra: legacy[8..].to_vec()
        }
    );
    for i in 0..4 {
        let value = format!("保留记录 {i}");
        s.insert(Content::Text(value.clone()))?;
        let new = s
            .entries
            .iter()
            .find(|e| s.matches(e.id, &value))
            .unwrap()
            .id;
        s.toggle(new)?;
    }
    let ordered = |store: &Store| store.entries.iter().map(|e| e.id).collect::<Vec<_>>();
    let before = ordered(&s);
    let first = before[0];
    let second = before[1];
    let third = before[2];
    assert!(s.move_pin(first, PinMove::Bottom)?);
    assert_eq!(
        ordered(&s),
        [second, third, before[3], id, first, compressed_id]
    );
    assert!(s.move_pin(first, PinMove::Top)?);
    assert_eq!(ordered(&s), before);
    assert!(s.move_pin(first, PinMove::Down)?);
    assert!(s.move_pin(third, PinMove::Up)?);
    assert!(s.move_pin(second, PinMove::To(third))?);
    assert_eq!(
        ordered(&s),
        [third, second, first, before[3], id, compressed_id]
    );
    assert!(!s.move_pin(third, PinMove::Top)?);
    assert!(s.move_pin(id, PinMove::To(compressed_id)).is_err());
    let expected = ordered(&s)[..5].to_vec();
    s.insert(s.read(id)?)?;
    assert_eq!(ordered(&s)[..5], expected);
    s.clear()?;
    drop(s);
    let mut s = Store::open(dir.clone())?;
    assert_eq!(s.entries.len(), 5);
    assert_eq!(ordered(&s), expected);
    assert!(s.entries.iter().all(|e| e.pinned && s.read(e.id).is_ok()));
    assert!(!item(&dir, compressed_id).exists());
    for e in s.entries.clone() {
        s.remove(e.id)?;
    }
    drop(s);
    fs::remove_file(dir.join(INDEX))?;
    fs::remove_file(dir.join("history.lock"))?;
    fs::remove_dir(dir)
}
