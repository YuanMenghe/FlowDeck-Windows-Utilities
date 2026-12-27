//! Lossless top-down BGRA export. No desktop access, no clipboard access.
use std::{
    ffi::OsString,
    fs::{self, OpenOptions},
    io::{self, Error, ErrorKind, Write},
    mem::{size_of, zeroed},
    os::windows::ffi::OsStringExt,
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
};
use windows_sys::{
    w,
    Win32::{Foundation::HWND, System::SystemInformation::GetLocalTime, UI::Controls::Dialogs::*},
};

const CRC_TABLE: [u32; 256] = {
    let mut table = [0; 256];
    let mut i = 0;
    while i < 256 {
        let mut n = i as u32;
        let mut j = 0;
        while j < 8 {
            n = (n >> 1) ^ if n & 1 != 0 { 0xedb88320 } else { 0 };
            j += 1;
        }
        table[i] = n;
        i += 1;
    }
    table
};

fn crc32(bytes: &[u8]) -> u32 {
    !bytes.iter().fold(!0u32, |crc, &b| {
        CRC_TABLE[((crc as u8) ^ b) as usize] ^ (crc >> 8)
    })
}

fn chunk(output: &mut Vec<u8>, kind: &[u8; 4], data: &[u8]) {
    output.extend_from_slice(&(data.len() as u32).to_be_bytes());
    let start = output.len();
    output.extend_from_slice(kind);
    output.extend_from_slice(data);
    let crc = crc32(&output[start..]);
    output.extend_from_slice(&crc.to_be_bytes());
}

fn validate(w: u32, h: u32, bytes: &[u8]) -> io::Result<()> {
    let pixels = w as u64 * h as u64;
    if w == 0
        || h == 0
        || w > 32767
        || h > 32767
        || pixels > 48 * 1024 * 1024
        || bytes.len() != pixels as usize * 4
    {
        return Err(Error::new(ErrorKind::InvalidInput, "图片尺寸或数据无效"));
    }
    Ok(())
}

pub fn png(w: u32, h: u32, bgra: &[u8]) -> io::Result<Vec<u8>> {
    validate(w, h, bgra)?;
    let mut rows = Vec::new();
    rows.try_reserve_exact(bgra.len() + h as usize)
        .map_err(Error::other)?;
    for row in bgra.chunks_exact(w as usize * 4) {
        rows.push(0); // PNG filter None
        for px in row.chunks_exact(4) {
            rows.extend_from_slice(&[px[2], px[1], px[0], px[3]]);
        }
    }
    let compressed = miniz_oxide::deflate::compress_to_vec_zlib(&rows, 1);
    drop(rows);
    let mut output = Vec::new();
    output
        .try_reserve_exact(compressed.len() + 57)
        .map_err(Error::other)?;
    output.extend_from_slice(b"\x89PNG\r\n\x1a\n");
    let mut header = [0; 13];
    header[..4].copy_from_slice(&w.to_be_bytes());
    header[4..8].copy_from_slice(&h.to_be_bytes());
    header[8] = 8;
    header[9] = 6;
    chunk(&mut output, b"IHDR", &header);
    chunk(&mut output, b"IDAT", &compressed);
    chunk(&mut output, b"IEND", &[]);
    Ok(output)
}

pub(crate) fn write_atomic(path: &Path, bytes: &[u8]) -> io::Result<()> {
    write_then_publish(path, bytes, |temp| fs::rename(temp, path))
}

pub(crate) fn publish_new(temp: &Path, path: &Path) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::{MoveFileExW, MOVEFILE_WRITE_THROUGH};
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<_>>();
    if unsafe {
        MoveFileExW(
            wide(temp).as_ptr(),
            wide(path).as_ptr(),
            MOVEFILE_WRITE_THROUGH,
        )
    } == 0
    {
        return Err(Error::last_os_error());
    }
    Ok(())
}

pub(crate) fn write_then_publish<T>(
    path: &Path,
    bytes: &[u8],
    publish: impl FnOnce(&Path) -> io::Result<T>,
) -> io::Result<T> {
    static SEQ: AtomicU64 = AtomicU64::new(0);
    let temp = path.with_file_name(format!(
        ".flowdeck-{}-{}.tmp",
        std::process::id(),
        SEQ.fetch_add(1, Ordering::Relaxed)
    ));
    let mut handle = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&temp)?;
    let write = handle.write_all(bytes).and_then(|_| handle.sync_all());
    drop(handle);
    let result = write.and_then(|_| publish(&temp));
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

pub(crate) fn recordings_dir() -> Option<PathBuf> {
    use windows_sys::Win32::{
        System::Com::CoTaskMemFree,
        UI::Shell::{FOLDERID_Videos, SHGetKnownFolderPath, KF_FLAG_DONT_VERIFY},
    };
    unsafe {
        let mut raw = std::ptr::null_mut();
        let result = SHGetKnownFolderPath(
            &FOLDERID_Videos,
            KF_FLAG_DONT_VERIFY as u32,
            std::ptr::null_mut(),
            &mut raw,
        );
        let known = if result >= 0 && !raw.is_null() {
            let len = (0..32768).find(|&i| *raw.add(i) == 0);
            len.map(|n| PathBuf::from(OsString::from_wide(std::slice::from_raw_parts(raw, n))))
        } else {
            None
        };
        CoTaskMemFree(raw.cast());
        known
            .filter(|path| path.is_absolute())
            .or_else(|| {
                std::env::var_os("USERPROFILE")
                    .map(PathBuf::from)
                    .filter(|path| path.is_absolute())
                    .map(|path| path.join("Videos"))
            })
            .map(|path| path.join("FlowDeck"))
    }
}

/// The owner may receive activation messages while the dialog pumps messages.
pub unsafe fn save(owner: HWND, w: u32, h: u32, bgra: &[u8]) -> io::Result<bool> {
    validate(w, h, bgra)?;
    let mut t = zeroed();
    GetLocalTime(&mut t);
    let name = format!(
        "FlowDeck-{:04}{:02}{:02}-{:02}{:02}{:02}-{:03}.png",
        t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, t.wMilliseconds
    );
    let mut path = vec![0u16; 32768];
    for (dst, ch) in path.iter_mut().zip(name.encode_utf16()) {
        *dst = ch;
    }
    let mut dlg: OPENFILENAMEW = zeroed();
    dlg.lStructSize = size_of::<OPENFILENAMEW>() as u32;
    dlg.hwndOwner = owner;
    dlg.lpstrTitle = w!("保存截图");
    dlg.lpstrFilter = w!("PNG 图片 (*.png)\0*.png\0");
    dlg.nFilterIndex = 1;
    dlg.lpstrDefExt = w!("png");
    dlg.lpstrFile = path.as_mut_ptr();
    dlg.nMaxFile = path.len() as u32;
    dlg.Flags = OFN_NOCHANGEDIR | OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_DONTADDTORECENT;
    if GetSaveFileNameW(&mut dlg) == 0 {
        let code = CommDlgExtendedError();
        return if code == 0 {
            Ok(false)
        } else {
            Err(Error::other(format!("保存对话框错误 {code}")))
        };
    }
    let end = path.iter().position(|&v| v == 0).unwrap_or(path.len());
    let target = PathBuf::from(OsString::from_wide(&path[..end]));
    if !target
        .extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case("png"))
    {
        return Err(Error::new(ErrorKind::InvalidInput, "请使用 .png 扩展名"));
    }
    write_atomic(&target, &png(w, h, bgra)?)?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn png_pixels_and_crc() {
        assert_eq!(crc32(b"123456789"), 0xcbf43926);
        let buf = png(1, 2, &[1, 2, 3, 255, 4, 5, 6, 127]).unwrap();
        assert_eq!(&buf[..8], b"\x89PNG\r\n\x1a\n");
        assert_eq!(&buf[16..26], &[0, 0, 0, 1, 0, 0, 0, 2, 8, 6]);
        assert_eq!(&buf[37..41], b"IDAT");
        let data = miniz_oxide::inflate::decompress_to_vec_zlib(&buf[41..buf.len() - 16]).unwrap();
        assert_eq!(data, [0, 3, 2, 1, 255, 0, 6, 5, 4, 127]);
        assert!(buf.ends_with(b"IEND\xaeB\x60\x82"));
    }
    #[test]
    fn invalid_png_dimensions() {
        assert!(png(1, 1, &[0; 3]).is_err());
        assert!(png(0, 0, &[]).is_err());
        assert!(png(u32::MAX, u32::MAX, &[]).is_err());
    }
}
