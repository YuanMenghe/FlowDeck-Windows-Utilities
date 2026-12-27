//! Render Slint labels into coverage masks. Geometry is already in device pixels.
use slint::{Color, Image, Rgba8Pixel, SharedPixelBuffer, SharedString};
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    ptr::null_mut,
};
use windows::{
    core::{w, Error, Result, PCWSTR},
    Win32::{
        Foundation::{E_FAIL, RECT},
        Graphics::{
            Direct2D::{Common::*, *},
            DirectWrite::*,
            Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM,
            Gdi::HDC,
        },
    },
};
use windows_sys::Win32::Graphics::Gdi as gdi;

thread_local! {
    static ENGINE: RefCell<Option<Engine>> = const { RefCell::new(None) };
    static CALLS: Cell<usize> = const { Cell::new(0) };
}

pub fn count() -> usize {
    CALLS.get()
}
pub fn shutdown() {
    ENGINE.with_borrow_mut(|e| drop(e.take()));
}

struct Mask {
    dc: gdi::HDC,
    bitmap: gdi::HBITMAP,
    pixels: *const u32,
    width: i32,
    height: i32,
}

impl Drop for Mask {
    fn drop(&mut self) {
        unsafe {
            gdi::DeleteDC(self.dc);
            if !self.bitmap.is_null() {
                gdi::DeleteObject(self.bitmap);
            }
        }
    }
}

impl Mask {
    unsafe fn new(width: i32, height: i32) -> Result<Self> {
        let dc = gdi::CreateCompatibleDC(null_mut());
        if dc.is_null() {
            return Err(Error::new(E_FAIL, "CreateCompatibleDC"));
        }
        let mut mask = Self {
            dc,
            bitmap: null_mut(),
            pixels: std::ptr::null(),
            width,
            height,
        };
        let mut info: gdi::BITMAPINFO = std::mem::zeroed();
        info.bmiHeader.biSize = std::mem::size_of::<gdi::BITMAPINFOHEADER>() as u32;
        info.bmiHeader.biWidth = width;
        info.bmiHeader.biHeight = -height;
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        let mut bits = null_mut();
        mask.bitmap =
            gdi::CreateDIBSection(dc, &info, gdi::DIB_RGB_COLORS, &mut bits, null_mut(), 0);
        if mask.bitmap.is_null() || bits.is_null() || gdi::SelectObject(dc, mask.bitmap).is_null() {
            return Err(Error::new(E_FAIL, "DIB section initialization"));
        }
        mask.pixels = bits.cast::<u32>();
        Ok(mask)
    }
}

struct Engine {
    // Only known action titles. Never store user queries or clipboard data.
    tiles: HashMap<(String, String, i32, i32, u32, i32, i32, i32), Image>,
    bytes: usize,
    brush: ID2D1SolidColorBrush,
    target: ID2D1DCRenderTarget,
    formats: HashMap<(String, i32, i32), IDWriteTextFormat>,
    writer: IDWriteFactory,
    mask: Option<Mask>,
}

impl Engine {
    unsafe fn new() -> Result<Self> {
        let factory: ID2D1Factory = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None)?;
        let target = factory.CreateDCRenderTarget(&D2D1_RENDER_TARGET_PROPERTIES {
            r#type: D2D1_RENDER_TARGET_TYPE_SOFTWARE,
            pixelFormat: D2D1_PIXEL_FORMAT {
                format: DXGI_FORMAT_B8G8R8A8_UNORM,
                alphaMode: D2D1_ALPHA_MODE_IGNORE,
            },
            dpiX: 96.,
            dpiY: 96.,
            ..Default::default()
        })?;
        target.SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
        let brush = target.CreateSolidColorBrush(
            &D2D1_COLOR_F {
                r: 1.,
                g: 1.,
                b: 1.,
                a: 1.,
            },
            None,
        )?;
        let writer: IDWriteFactory = DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED)?;
        Ok(Self {
            tiles: HashMap::new(),
            bytes: 0,
            target,
            brush,
            writer,
            formats: HashMap::new(),
            mask: None,
        })
    }

    unsafe fn draw(
        &mut self,
        value: &str,
        family: &str,
        size: i32,
        weight: i32,
        ink: Color,
        w: i32,
        h: i32,
        align: i32,
    ) -> Result<Image> {
        let key = (family.to_owned(), size, weight);
        if !self.formats.contains_key(&key) {
            let name: Vec<_> = family.encode_utf16().chain([0]).collect();
            let f = self.writer.CreateTextFormat(
                PCWSTR(name.as_ptr()),
                None,
                DWRITE_FONT_WEIGHT(weight),
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                size as f32,
                w!("zh-CN"),
            )?;
            f.SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP)?;
            // Ask DirectWrite to fit the final glyph cluster instead of clipping it mid-stroke.
            let ellipsis = self.writer.CreateEllipsisTrimmingSign(&f)?;
            f.SetTrimming(
                &DWRITE_TRIMMING {
                    granularity: DWRITE_TRIMMING_GRANULARITY_CHARACTER,
                    delimiter: 0,
                    delimiterCount: 0,
                },
                &ellipsis,
            )?;
            f.SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER)?;
            if self.formats.len() >= 32 {
                self.formats.clear();
            }
            self.formats.insert(key.clone(), f);
        }
        let format = &self.formats[&key];
        format.SetTextAlignment(match align {
            0 => DWRITE_TEXT_ALIGNMENT_LEADING,
            2 => DWRITE_TEXT_ALIGNMENT_TRAILING,
            _ => DWRITE_TEXT_ALIGNMENT_CENTER,
        })?;
        let (mw, mh) = self
            .mask
            .as_ref()
            .map(|m| (m.width, m.height))
            .unwrap_or((0, 0));
        if mw < w || mh < h {
            let mask = Mask::new(mw.max(w), mh.max(h))?;
            self.target.BindDC(
                HDC(mask.dc),
                &RECT {
                    left: 0,
                    top: 0,
                    right: mask.width,
                    bottom: mask.height,
                },
            )?;
            self.mask = Some(mask);
        }
        let mask = self.mask.as_ref().unwrap();
        let utf16: Vec<_> = value.encode_utf16().collect();
        self.target.BeginDraw();
        self.target.Clear(Some(&D2D1_COLOR_F {
            r: 0.,
            g: 0.,
            b: 0.,
            a: 1.,
        }));
        self.target.DrawText(
            &utf16,
            format,
            &D2D_RECT_F {
                left: 0.,
                top: 0.,
                right: w as f32,
                bottom: h as f32,
            },
            &self.brush,
            D2D1_DRAW_TEXT_OPTIONS_CLIP,
            DWRITE_MEASURING_MODE_NATURAL,
        );
        self.target.EndDraw(None, None)?;
        gdi::GdiFlush();
        let mut out = SharedPixelBuffer::<Rgba8Pixel>::new(w as u32, h as u32);
        for (y, row) in out
            .make_mut_slice()
            .chunks_exact_mut(w as usize)
            .enumerate()
        {
            let src =
                std::slice::from_raw_parts(mask.pixels.add(y * mask.width as usize), w as usize);
            for (dst, &gray) in row.iter_mut().zip(src) {
                let alpha = ((gray & 255) * ink.alpha() as u32 + 127) / 255;
                *dst = Rgba8Pixel::new(ink.red(), ink.green(), ink.blue(), alpha as u8);
            }
        }
        Ok(Image::from_rgba8(out))
    }
}

pub fn raster(
    value: SharedString,
    family: SharedString,
    size: i32,
    weight: i32,
    ink: Color,
    w: i32,
    h: i32,
    align: i32,
) -> Image {
    if value.is_empty() || w <= 0 || h <= 0 {
        return Image::default();
    }
    assert!(
        w <= 4096 && h <= 512 && size > 0,
        "DirectWrite invalid label dimensions"
    );
    ENGINE.with_borrow_mut(|slot| unsafe {
        if slot.is_none() {
            *slot = Some(Engine::new().expect("DirectWrite initialization"));
        }
        let engine = slot.as_mut().unwrap();
        let key = crate::LABELS
            .iter()
            .flatten()
            .any(|&s| s == value.as_str())
            .then(|| {
                (
                    value.to_string(),
                    family.to_string(),
                    size,
                    weight,
                    ink.as_argb_encoded(),
                    w,
                    h,
                    align,
                )
            });
        if let Some(img) = key.as_ref().and_then(|k| engine.tiles.get(k)) {
            return img.clone();
        }
        let result = engine
            .draw(&value, &family, size, weight, ink, w, h, align)
            .expect("DirectWrite label rendering");
        if let Some(key) = key {
            let cost = (w * h * 4) as usize;
            if cost <= 2 * 1024 * 1024 {
                if engine.bytes + cost > 2 * 1024 * 1024 || engine.tiles.len() >= 64 {
                    engine.tiles.clear();
                    engine.bytes = 0;
                }
                engine.tiles.insert(key, result.clone());
                engine.bytes += cost;
            }
        }
        CALLS.set(CALLS.get() + 1);
        result
    })
}
