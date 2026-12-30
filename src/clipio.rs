//! System clipboard boundary. Decode owned copies while handles are locked.
use crate::store::rich::{self, Formats};
use crate::store::Content;
#[cfg(test)]
#[path = "rich_test.rs"]
mod rich_test;
use windows_sys::{
    w,
    Win32::{
        Foundation::{CloseHandle, GlobalFree, HGLOBAL, HWND},
        System::{DataExchange::*, Memory::*, Threading::*},
        UI::WindowsAndMessaging::GetWindowThreadProcessId,
    },
};

const DIB: u32 = 8;
const UNICODE: u32 = 13;
const DIBV5: u32 = 17;
const MAX_IMAGE: usize = 64 << 20;
const MAX_TEXT: usize = 4 << 20;
const PNG_STREAM_THRESHOLD: usize = 16 << 20;
const PNG_INPUT_LIMIT: usize = 32 << 20;
const PNG_OUTPUT_LIMIT: usize = 4 << 20;
const BAD_IMAGE: &str = "图片格式不支持或数据不完整";
const BAD_TEXT: &str = "文字无效或超过 4 MiB";
type ClipResult<T> = Result<T, &'static str>;

fn packed_len(w: u32, h: u32) -> ClipResult<usize> {
    (w as usize)
        .checked_mul(h as usize)
        .and_then(|n| n.checked_mul(4))
        .filter(|&n| n > 0 && n <= MAX_IMAGE)
        .ok_or("图片尺寸无效或超过 64 MiB")
}

/// DIB data has no BMP file header. Accept uncompressed 24/32-bit Windows
/// headers and canonical BGR bitfields. Never treat unused BI_RGB alpha as real.
pub fn decode_dib(data: &[u8]) -> ClipResult<Content> {
    if data.len() < 40 {
        return Err(BAD_IMAGE);
    }
    let word = |i: usize| u32::from_le_bytes(data[i..i + 4].try_into().unwrap());
    let header = word(0) as usize;
    if !matches!(header, 40 | 52 | 56 | 108 | 124) || data.len() < header {
        return Err(BAD_IMAGE);
    }
    let w = word(4) as i32;
    let h = word(8) as i32;
    let bpp = word(12) >> 16;
    let compression = word(16);
    if w <= 0
        || word(12) & 65535 != 1
        || !matches!(bpp, 24 | 32)
        || !matches!(compression, 0 | 3)
        || (header == 124 && word(116) != 0)
    {
        return Err(BAD_IMAGE);
    }
    let width = w as u32;
    let height = h.unsigned_abs();
    let size = packed_len(width, height)?;
    let mut start = header;
    let mut alpha = false;
    if compression == 3 {
        if bpp != 32
            || data.len() < 52
            || word(40) != 0xff0000
            || word(44) != 0xff00
            || word(48) != 0xff
        {
            return Err(BAD_IMAGE);
        }
        start = start.max(52);
        alpha = header >= 56 && word(52) == 0xff000000;
    }
    let colors = word(32) as usize;
    if colors > 65536 {
        return Err(BAD_IMAGE);
    }
    start += colors * 4;
    let bytes = bpp as usize / 8;
    let stride = (width as usize * bytes + 3) & !3;
    let rows = data
        .get(start..start + stride * height as usize)
        .ok_or(BAD_IMAGE)?;
    let mut bgra = vec![0; size];
    for (i, row) in bgra.chunks_exact_mut(width as usize * 4).enumerate() {
        let src = if h > 0 { height as usize - 1 - i } else { i };
        let pixels = &rows[src * stride..(src + 1) * stride];
        if bytes == 4 {
            row.copy_from_slice(pixels);
        } else {
            for (out, pixel) in row.chunks_exact_mut(4).zip(pixels.chunks_exact(3)) {
                out[..3].copy_from_slice(pixel);
            }
        }
        if !alpha {
            for a in row[3..].iter_mut().step_by(4) {
                *a = 255;
            }
        }
    }
    Ok(Content::Image {
        width,
        height,
        bgra,
    })
}

/// Bottom-up 32-bit BI_RGB for broad Windows application compatibility.
pub fn encode_dib(width: u32, height: u32, bgra: &[u8]) -> ClipResult<Vec<u8>> {
    let mut data = vec![0; dib_len(width, height, bgra)?];
    fill_dib(width, height, bgra, &mut data);
    Ok(data)
}

fn dib_len(width: u32, height: u32, bgra: &[u8]) -> ClipResult<usize> {
    let size = packed_len(width, height)?;
    if bgra.len() != size {
        return Err(BAD_IMAGE);
    }
    Ok(40 + size)
}

fn fill_dib(width: u32, height: u32, bgra: &[u8], data: &mut [u8]) {
    let (header, pixels) = data.split_at_mut(40);
    let words = [
        40u32,
        width,
        height,
        (32 << 16) | 1,
        0,
        bgra.len() as u32,
        0,
        0,
        0,
        0,
    ];
    for (dest, word) in header.chunks_exact_mut(4).zip(words) {
        dest.copy_from_slice(&word.to_le_bytes());
    }
    let stride = width as usize * 4;
    for (dest, row) in pixels
        .chunks_exact_mut(stride)
        .zip(bgra.rchunks_exact(stride))
    {
        dest.copy_from_slice(row);
    }
}

struct Open;
impl Open {
    unsafe fn acquire(owner: HWND) -> ClipResult<Self> {
        if owner.is_null() || OpenClipboard(owner) == 0 {
            Err("剪贴板繁忙")
        } else {
            Ok(Self)
        }
    }
}
impl Drop for Open {
    fn drop(&mut self) {
        unsafe {
            CloseClipboard();
        }
    }
}
struct Lock(HGLOBAL);
impl Drop for Lock {
    fn drop(&mut self) {
        unsafe {
            GlobalUnlock(self.0);
        }
    }
}

unsafe fn with_bytes<T>(
    format: u32,
    limit: usize,
    parse: impl FnOnce(&[u8]) -> ClipResult<T>,
) -> ClipResult<T> {
    let mem = GetClipboardData(format);
    with_handle(mem, limit, parse)
}
unsafe fn with_handle<T>(
    mem: HGLOBAL,
    limit: usize,
    parse: impl FnOnce(&[u8]) -> ClipResult<T>,
) -> ClipResult<T> {
    if mem.is_null() {
        return Err("剪贴板数据不可用");
    }
    let len = GlobalSize(mem);
    if len == 0 || len > limit {
        return Err("剪贴板数据大小超限");
    }
    let ptr = GlobalLock(mem);
    if ptr.is_null() {
        return Err("剪贴板读取失败");
    }
    let _lock = Lock(mem);
    parse(std::slice::from_raw_parts(ptr.cast::<u8>(), len))
}

unsafe fn excluded(owner: HWND, manual: bool) -> bool {
    let source = GetClipboardOwner();
    if source == owner && !manual {
        return true;
    }
    for name in [
        w!("ExcludeClipboardContentFromMonitorProcessing"),
        w!("Clipboard Viewer Ignore"),
        w!("application/x-copyq-secret"),
        w!("Password Safe"),
        w!("KeePassXC.KeePassXC.Clipboard"),
    ] {
        let id = RegisterClipboardFormatW(name);
        if id == 0 || IsClipboardFormatAvailable(id) != 0 {
            return true;
        }
    }
    if !manual && restricted_history() {
        return true;
    }
    if !source.is_null() {
        let mut pid = 0;
        GetWindowThreadProcessId(source, &mut pid);
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if process.is_null() {
            return true;
        }
        let mut path = [0u16; 1024];
        let mut len = path.len() as u32;
        let ok = QueryFullProcessImageNameW(process, 0, path.as_mut_ptr(), &mut len);
        CloseHandle(process);
        if ok == 0 {
            return true;
        }
        let path = String::from_utf16_lossy(&path[..len as usize]).to_ascii_lowercase();
        if matches!(
            path.rsplit('\\').next(),
            Some(
                "keepass.exe"
                    | "keepassxc.exe"
                    | "1password.exe"
                    | "bitwarden.exe"
                    | "dashlane.exe"
                    | "enpass.exe"
                    | "protonpass.exe"
                    | "lastpass.exe"
            )
        ) {
            return true;
        }
    }
    false
}

fn decode_text(bytes: &[u8]) -> ClipResult<Option<Content>> {
    let mut out = String::new();
    let mut terminated = false;
    let units = bytes
        .chunks_exact(2)
        .map(|b| u16::from_le_bytes([b[0], b[1]]))
        .take_while(|&v| {
            terminated = v == 0;
            !terminated
        });
    for ch in char::decode_utf16(units) {
        out.push(ch.map_err(|_| BAD_TEXT)?);
        if out.len() > MAX_TEXT {
            return Err(BAD_TEXT);
        }
    }
    if !terminated {
        return Err(BAD_TEXT);
    }
    Ok((!out.is_empty()).then_some(Content::Text(out)))
}

pub unsafe fn read(owner: HWND) -> ClipResult<Option<Content>> {
    read_full(owner, false).map(|v| v.map(|p| p.0))
}
unsafe fn extra(name: *const u16, check: fn(&[u8]) -> bool) -> Vec<u8> {
    let id = RegisterClipboardFormatW(name);
    if id == 0 || IsClipboardFormatAvailable(id) == 0 {
        return vec![];
    }
    with_bytes(id, rich::PART + 4096, |b| Ok(decode_extra(b, check))).unwrap_or_default()
}
fn decode_extra(b: &[u8], check: fn(&[u8]) -> bool) -> Vec<u8> {
    let data = b.split(|&x| x == 0).next().unwrap_or_default();
    if check(data) {
        data.to_vec()
    } else {
        vec![]
    }
}
pub unsafe fn read_full(
    owner: HWND,
    capture_formats: bool,
) -> ClipResult<Option<(Content, Formats)>> {
    let _open = Open::acquire(owner)?;
    if excluded(owner, false) {
        return Ok(None);
    }
    let png_format = RegisterClipboardFormatW(w!("PNG"));
    select_content(
        png_format,
        |id| IsClipboardFormatAvailable(id) != 0,
        || with_bytes(UNICODE, MAX_TEXT * 2 + 4096, decode_text),
        |id| {
            if id == png_format {
                with_bytes(id, MAX_IMAGE + 1024 * 1024, decode_png)
            } else {
                with_bytes(id, MAX_IMAGE + 1024 * 1024, decode_dib)
            }
        },
        || {
            if capture_formats {
                Formats {
                    html: extra(w!("HTML Format"), rich::html_valid),
                    rtf: extra(w!("Rich Text Format"), rich::rtf_valid),
                }
            } else {
                Formats::default()
            }
        },
    )
}

unsafe fn restricted_history() -> bool {
    [
        w!("CanIncludeInClipboardHistory"),
        w!("CanUploadToCloudClipboard"),
    ]
    .into_iter()
    .any(|name| {
        let id = RegisterClipboardFormatW(name);
        id == 0
            || (IsClipboardFormatAvailable(id) != 0
                && !with_bytes(id, 1024, |b| Ok(b.starts_with(&1u32.to_le_bytes())))
                    .unwrap_or(false))
    })
}

// Explicit one-shot paste only. Do not send this result through the history store.
pub unsafe fn clean_input(owner: HWND) -> ClipResult<(String, Formats, bool)> {
    let _open = Open::acquire(owner)?;
    if excluded(owner, true) {
        return Err("受保护的剪贴板内容，未清理");
    }
    let missing = "当前剪贴板没有可清理的文字";
    if IsClipboardFormatAvailable(UNICODE) == 0 {
        return Err(missing);
    }
    let Some(Content::Text(text)) = with_bytes(UNICODE, MAX_TEXT * 2 + 4096, decode_text)? else {
        return Err(missing);
    };
    let formats = Formats {
        html: extra(w!("HTML Format"), rich::html_valid),
        rtf: Vec::new(),
    };
    Ok((text, formats, restricted_history()))
}

fn decode_png(bytes: &[u8]) -> ClipResult<Content> {
    use png::{BitDepth, ColorType};

    let mut decoder = png::Decoder::new(std::io::Cursor::new(bytes));
    decoder.set_limits(png::Limits { bytes: 16 << 20 });
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    decoder.set_ignore_text_chunk(true);
    decoder.set_ignore_iccp_chunk(true);
    let header = decoder.read_header_info().map_err(|_| BAD_IMAGE)?;
    let (width, height) = (header.width, header.height);
    let size = packed_len(width, height)?;
    let mut reader = decoder.read_info().map_err(|_| BAD_IMAGE)?;
    let decoded_size = reader
        .output_buffer_size()
        .filter(|&n| n <= size)
        .ok_or(BAD_IMAGE)?;
    let mut decoded = vec![0; decoded_size];
    let frame = reader.next_frame(&mut decoded).map_err(|_| BAD_IMAGE)?;
    if frame.width != width || frame.height != height || frame.bit_depth != BitDepth::Eight {
        return Err(BAD_IMAGE);
    }
    reader.finish().map_err(|_| BAD_IMAGE)?;
    let bgra = if frame.color_type == ColorType::Rgba {
        for pixel in decoded.chunks_exact_mut(4) {
            pixel.swap(0, 2);
        }
        decoded
    } else {
        let mut bgra = Vec::with_capacity(size);
        match frame.color_type {
            ColorType::Rgb => {
                for pixel in decoded.chunks_exact(3) {
                    bgra.extend_from_slice(&[pixel[2], pixel[1], pixel[0], 255]);
                }
            }
            ColorType::Grayscale => {
                for gray in decoded {
                    bgra.extend_from_slice(&[gray, gray, gray, 255]);
                }
            }
            ColorType::GrayscaleAlpha => {
                for pixel in decoded.chunks_exact(2) {
                    bgra.extend_from_slice(&[pixel[0], pixel[0], pixel[0], pixel[1]]);
                }
            }
            _ => return Err(BAD_IMAGE),
        }
        bgra
    };
    if bgra.len() != size {
        return Err(BAD_IMAGE);
    }
    Ok(Content::Image {
        width,
        height,
        bgra,
    })
}

fn select_content(
    png_format: u32,
    available: impl Fn(u32) -> bool,
    text: impl FnOnce() -> ClipResult<Option<Content>>,
    image: impl Fn(u32) -> ClipResult<Content>,
    rich: impl FnOnce() -> Formats,
) -> ClipResult<Option<(Content, Formats)>> {
    let mut result = if available(UNICODE) {
        // An empty or malformed text representation must not hide a valid image.
        match text() {
            Ok(Some(content)) => return Ok(Some((content, rich()))),
            Ok(None) => Ok(None),
            Err(error) => Err(error),
        }
    } else {
        Ok(None)
    };
    for format in [DIBV5, DIB, png_format] {
        if format != 0 && available(format) {
            result = image(format).map(Some);
            if result.is_ok() {
                break;
            }
        }
    }
    result.map(|v| v.map(|c| (c, Formats::default())))
}

pub unsafe fn write(owner: HWND, content: &Content) -> ClipResult<()> {
    write_if(owner, content, &Formats::default(), || true)
}

pub unsafe fn write_if(
    owner: HWND,
    content: &Content,
    formats: &Formats,
    still_current: impl FnOnce() -> bool,
) -> ClipResult<()> {
    write_paste(owner, content, formats, false, still_current)
}

fn clipboard_png(content: &Content) -> Option<Vec<u8>> {
    let Content::Image {
        width,
        height,
        bgra,
    } = content
    else {
        return None;
    };
    if bgra.len() > PNG_INPUT_LIMIT {
        return None;
    }
    if bgra.len() > PNG_STREAM_THRESHOLD {
        return stream_clipboard_png(*width, *height, bgra);
    }
    crate::export::png(*width, *height, bgra)
        .ok()
        .filter(|png| png.len() <= PNG_OUTPUT_LIMIT)
}

struct BoundedPng(Vec<u8>);

impl std::io::Write for BoundedPng {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        if bytes.len() > PNG_OUTPUT_LIMIT - self.0.len() {
            return Err(std::io::Error::other("剪贴板 PNG 超过大小限制"));
        }
        self.0
            .try_reserve(bytes.len())
            .map_err(std::io::Error::other)?;
        self.0.extend_from_slice(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

fn stream_clipboard_png(width: u32, height: u32, bgra: &[u8]) -> Option<Vec<u8>> {
    use std::io::Write;

    if width > 32767 || height > 32767 || packed_len(width, height).ok()? != bgra.len() {
        return None;
    }
    let mut output = BoundedPng(Vec::new());
    let mut encoder = png::Encoder::new(&mut output, width, height);
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    encoder.set_compression(png::Compression::Fast);
    let mut writer = encoder.write_header().ok()?;
    let stride = width as usize * 4;
    let mut rgba = vec![0; stride];
    {
        let mut stream = writer.stream_writer().ok()?;
        for row in bgra.chunks_exact(stride) {
            for (src, dst) in row.chunks_exact(4).zip(rgba.chunks_exact_mut(4)) {
                dst.copy_from_slice(&[src[2], src[1], src[0], src[3]]);
            }
            stream.write_all(&rgba).ok()?;
        }
        stream.finish().ok()?;
    }
    writer.finish().ok()?;
    Some(output.0)
}

fn picture_rtf(width: u32, height: u32, png: &[u8]) -> Vec<u8> {
    let mut bytes =
        format!("{{\\rtf1\\ansi{{\\pict\\pngblip\\picw{width}\\pich{height} ").into_bytes();
    bytes.reserve(png.len() * 2 + 2);
    const HEX: &[u8] = b"0123456789abcdef";
    for &x in png {
        bytes.push(HEX[(x >> 4) as usize]);
        bytes.push(HEX[(x & 15) as usize]);
    }
    bytes.extend_from_slice(b"}}");
    bytes
}

#[cfg(test)]
pub(crate) fn rich_picture(content: &Content) -> Option<Vec<u8>> {
    let Content::Image { width, height, .. } = content else {
        return None;
    };
    Some(picture_rtf(*width, *height, &clipboard_png(content)?))
}

#[test]
fn rich_picture_roundtrip() {
    let item = Content::Image {
        width: 2,
        height: 1,
        bgra: vec![15, 20, 75, 255, 0, 128, 80, 255],
    };
    let rtf = String::from_utf8(rich_picture(&item).unwrap()).unwrap();
    assert!(rtf.starts_with(r"{\rtf1\ansi{\pict\pngblip\picw2\pich1 89504e470d0a1a0a"));
    assert!(rtf.ends_with("49454e44ae426082}}"));
    assert!(rich_picture(&Content::Text("plain".into())).is_none());
    let png = unsafe { RegisterClipboardFormatW(w!("PNG")) };
    let rtf = unsafe { RegisterClipboardFormatW(w!("Rich Text Format")) };
    assert_eq!(prepared_formats(&item, &Formats::default()), vec![png, DIB]);
    assert_eq!(
        unsafe { prepare(&item, &Formats::default(), true).unwrap() }
            .into_iter()
            .map(|(id, _)| id)
            .collect::<Vec<_>>(),
        vec![rtf, png, DIB]
    );
}

#[test]
fn rich_picture_keeps_full_resolution_at_4k() {
    let (width, height) = (3840, 2160);
    let mut bgra = vec![255; width as usize * height as usize * 4];
    for row in bgra.chunks_exact_mut(width as usize * 4) {
        row[..4].copy_from_slice(&[46, 105, 180, 96]);
    }
    let item = Content::Image {
        width,
        height,
        bgra,
    };
    let mut formats = unsafe { prepare(&item, &Formats::default(), true).unwrap() };
    let png_id = unsafe { RegisterClipboardFormatW(w!("PNG")) };
    let rtf_id = unsafe { RegisterClipboardFormatW(w!("Rich Text Format")) };
    assert_eq!(
        formats.iter().map(|(id, _)| *id).collect::<Vec<_>>(),
        vec![rtf_id, png_id, DIB]
    );
    let (_, png) = formats.remove(1);
    unsafe {
        let header = GlobalLock(png.0).cast::<u8>();
        assert!(!header.is_null());
        let header = std::slice::from_raw_parts(header, 24);
        assert_eq!(header[16..20], width.to_be_bytes());
        assert_eq!(header[20..24], height.to_be_bytes());
        GlobalUnlock(png.0);
        let decoded = with_handle(png.0, PNG_OUTPUT_LIMIT, decode_png).unwrap();
        assert_eq!(decoded, item);
    }
    assert_eq!(
        prepared_formats(&item, &Formats::default()),
        vec![png_id, DIB]
    );
}

#[test]
fn oversized_streamed_png_leaves_dib_available() {
    let (width, height) = (3840, 2160);
    let mut bgra = vec![0; packed_len(width, height).unwrap()];
    let mut state = 0xa8a8_a8a8u32;
    for pixel in bgra.chunks_exact_mut(4) {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        pixel.copy_from_slice(&state.to_le_bytes());
    }
    let image = Content::Image {
        width,
        height,
        bgra,
    };
    assert_eq!(prepared_formats(&image, &Formats::default()), vec![DIB]);
}

#[test]
#[ignore = "exports synthetic image data for a private native RichEdit fixture"]
fn export_rich_import_fixture() {
    use windows_sys::Win32::System::Memory::GlobalSize;

    let folder = std::path::PathBuf::from(std::env::var_os("FD_RICH_IMPORT_FIXTURE").unwrap());
    assert!(folder.is_absolute() && folder.is_dir());
    for (size, width, height) in [("small", 20, 12), ("4k", 3840, 2160)] {
        let item = Content::Image {
            width,
            height,
            bgra: [36, 120, 230, 255].repeat((width * height) as usize),
        };
        unsafe {
            let rtf = RegisterClipboardFormatW(w!("Rich Text Format"));
            let png = RegisterClipboardFormatW(w!("PNG"));
            let formats = prepare(&item, &Formats::default(), true).unwrap();
            assert_eq!(formats.len(), 3);
            for (id, block) in formats {
                let format = if id == rtf {
                    "rtf"
                } else if id == png {
                    "png"
                } else {
                    assert_eq!(id, DIB);
                    "dib"
                };
                let bytes = GlobalLock(block.0).cast::<u8>();
                assert!(!bytes.is_null());
                let result = std::fs::write(
                    folder.join(format!("{size}.{format}")),
                    std::slice::from_raw_parts(bytes, GlobalSize(block.0)),
                );
                GlobalUnlock(block.0);
                result.unwrap();
            }
        }
    }
}

#[test]
#[ignore = "samples a separate process while it holds synthetic 4K image buffers"]
fn dib_buffer_profile_fixture() {
    use std::io::{Read, Write};

    let mode = std::env::var("FD_DIB_BUFFER_PROFILE").unwrap();
    assert!(matches!(mode.as_str(), "before" | "direct"));
    let mut input = std::io::stdin().lock();
    let mut gate = [0];
    println!("FLOWDECK PROFILE READY");
    std::io::stdout().flush().unwrap();
    input.read_exact(&mut gate).unwrap();
    let item = Content::Image {
        width: 3840,
        height: 2160,
        bgra: [36, 120, 230, 255].repeat(3840 * 2160),
    };
    let mut temporary = None;
    let blocks = unsafe {
        if mode == "before" {
            let Content::Image {
                width,
                height,
                bgra,
            } = &item
            else {
                unreachable!();
            };
            let dib = encode_dib(*width, *height, bgra).unwrap();
            let block = Block::new(&dib, 0).unwrap();
            temporary = Some(dib);
            vec![(DIB, block)]
        } else {
            let Content::Image {
                width,
                height,
                bgra,
            } = &item
            else {
                unreachable!();
            };
            vec![(DIB, Block::dib(*width, *height, bgra).unwrap())]
        }
    };
    assert_eq!(blocks.len(), 1);
    println!("FLOWDECK PROFILE STAGED");
    std::io::stdout().flush().unwrap();
    input.read_exact(&mut gate).unwrap();
    std::hint::black_box((item, temporary, blocks));
}

pub unsafe fn write_paste(
    owner: HWND,
    content: &Content,
    formats: &Formats,
    rich: bool,
    still_current: impl FnOnce() -> bool,
) -> ClipResult<()> {
    let blocks = prepare(content, formats, rich)?;
    commit(owner, blocks, still_current, false)
}

pub unsafe fn write_private_paste(
    owner: HWND,
    content: &Content,
    formats: &Formats,
    still_current: impl FnOnce() -> bool,
) -> ClipResult<()> {
    let mut blocks = Vec::new();
    for name in [
        w!("CanIncludeInClipboardHistory"),
        w!("CanUploadToCloudClipboard"),
    ] {
        let id = RegisterClipboardFormatW(name);
        if id == 0 {
            return Err("无法保留隐私标记，已取消粘贴");
        }
        blocks.push((id, Block::new(&[0; 4], 0)?));
    }
    blocks.extend(prepare(content, formats, false)?);
    commit(owner, blocks, still_current, true)
}
#[cfg(test)]
pub(crate) fn prepared_formats(content: &Content, formats: &Formats) -> Vec<u32> {
    unsafe {
        prepare(content, formats, false)
            .unwrap()
            .into_iter()
            .map(|(id, _)| id)
            .collect()
    }
}
unsafe fn prepare(
    content: &Content,
    formats: &Formats,
    rich: bool,
) -> ClipResult<Vec<(u32, Block)>> {
    if !formats.valid() || (!formats.empty() && !matches!(content, Content::Text(_))) {
        return Err(BAD_TEXT);
    }
    let mut blocks = Vec::with_capacity(3);
    if let Content::Image { width, height, .. } = content {
        if let Some(png) = clipboard_png(content) {
            // RichEdit considers formats in clipboard order. Applications
            // that prefer the named PNG format can preserve alpha.
            if rich {
                push_optional(
                    &mut blocks,
                    w!("Rich Text Format"),
                    &picture_rtf(*width, *height, &png),
                    1,
                );
            }
            push_optional(&mut blocks, w!("PNG"), &png, 0);
        }
    }
    for (name, bytes) in [
        (w!("HTML Format"), &formats.html),
        (w!("Rich Text Format"), &formats.rtf),
    ] {
        if !bytes.is_empty() {
            let id = RegisterClipboardFormatW(name);
            if id == 0 {
                return Err("无法注册剪贴板格式");
            }
            blocks.push((id, Block::new(bytes, 1)?));
        }
    }
    // Encode the large DIB after dropping the PNG compressor's temporary rows.
    let (format, block) = match content {
        Content::Image {
            width,
            height,
            bgra,
        } => (DIB, Block::dib(*width, *height, bgra)?),
        Content::Text(value) => {
            if value.len() > MAX_TEXT || value.is_empty() || value.contains('\0') {
                return Err(BAD_TEXT);
            }
            let bytes = value
                .encode_utf16()
                .chain([0])
                .flat_map(u16::to_le_bytes)
                .collect::<Vec<_>>();
            (UNICODE, Block::new(&bytes, 0)?)
        }
    };
    blocks.push((format, block));
    Ok(blocks)
}

fn gif_drop(path: &std::path::Path) -> Vec<u8> {
    use std::os::windows::ffi::OsStrExt;
    let mut b = vec![0; 20];
    b[0] = 20;
    b[16] = 1;
    b.extend(
        path.as_os_str()
            .encode_wide()
            .chain([0, 0])
            .flat_map(u16::to_le_bytes),
    );
    b
}
pub unsafe fn write_gif(
    owner: HWND,
    path: &std::path::Path,
    data: &[u8],
    current: impl FnOnce() -> bool,
) -> ClipResult<()> {
    let mut blocks = vec![(15, Block::new(&gif_drop(path), 0)?)];
    push_optional(&mut blocks, w!("image/gif"), data, 0);
    commit(owner, blocks, current, false)
}
pub unsafe fn drop_paths(owner: HWND) -> ClipResult<Vec<String>> {
    let _open = Open::acquire(owner)?;
    if IsClipboardFormatAvailable(15) == 0 {
        return Ok(vec![]);
    }
    with_bytes(15, 1 << 20, |b| {
        if b.len() < 20 || b[16] != 1 {
            return Err("未知文件格式");
        }
        let pos = u32::from_le_bytes(b[..4].try_into().unwrap()) as usize;
        let raw = b.get(pos..).ok_or("未知文件格式")?;
        let wide: Vec<_> = raw
            .chunks_exact(2)
            .map(|v| u16::from_le_bytes([v[0], v[1]]))
            .collect();
        Ok(wide
            .split(|&c| c == 0)
            .take_while(|v| !v.is_empty())
            .map(String::from_utf16_lossy)
            .collect())
    })
}
unsafe fn push_optional(
    blocks: &mut Vec<(u32, Block)>,
    name: *const u16,
    bytes: &[u8],
    terminator: usize,
) {
    let id = RegisterClipboardFormatW(name);
    if id != 0 {
        if let Ok(block) = Block::new(bytes, terminator) {
            blocks.push((id, block));
        }
    }
}
unsafe fn commit(
    owner: HWND,
    blocks: Vec<(u32, Block)>,
    still_current: impl FnOnce() -> bool,
    private: bool,
) -> ClipResult<()> {
    let _open = Open::acquire(owner)?;
    if !still_current() {
        return Err("窗口或剪贴板已变化，未写入");
    }
    if EmptyClipboard() == 0 {
        return Err("剪贴板写入失败");
    }
    let mut failed = false;
    for (id, mut block) in blocks {
        if SetClipboardData(id, block.0).is_null() {
            if private {
                return Err("部分格式写入失败，未自动粘贴");
            }
            failed = true;
        } else {
            block.0 = std::ptr::null_mut();
        }
    }
    if failed {
        return Err("部分格式写入失败，未自动粘贴");
    }
    Ok(())
}
struct Block(HGLOBAL);
impl Drop for Block {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe {
                GlobalFree(self.0);
            }
        }
    }
}
impl Block {
    unsafe fn dib(width: u32, height: u32, bgra: &[u8]) -> ClipResult<Self> {
        let len = dib_len(width, height, bgra)?;
        Self::fill(len, |data| fill_dib(width, height, bgra, data))
    }

    unsafe fn new(data: &[u8], padding: usize) -> ClipResult<Self> {
        Self::fill(data.len() + padding, |out| {
            out[..data.len()].copy_from_slice(data)
        })
    }

    unsafe fn fill(len: usize, fill: impl FnOnce(&mut [u8])) -> ClipResult<Self> {
        let block = Block(GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, len));
        if block.0.is_null() {
            return Err("剪贴板内存不足");
        }
        let ptr = GlobalLock(block.0);
        if ptr.is_null() {
            return Err("剪贴板写入失败");
        }
        let lock = Lock(block.0);
        fill(std::slice::from_raw_parts_mut(ptr.cast::<u8>(), len));
        drop(lock);
        Ok(block)
    }
}
