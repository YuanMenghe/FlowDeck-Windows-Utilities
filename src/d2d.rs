//! B: Direct2D software DC target. A single UI thread owns device resources.
use crate::paint::{icon, FOG, H, INK, MINT, MUTED, PALETTE, TEAL, W};
use resvg::{tiny_skia, usvg};
use std::{cell::RefCell, collections::HashMap};
use windows::{
    core::{w, Error, Result},
    Win32::{
        Foundation::{E_INVALIDARG, RECT},
        Graphics::{
            Direct2D::{Common::*, *},
            DirectWrite::*,
            Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM,
            Gdi::HDC,
        },
    },
};

thread_local! {
    static PANEL: RefCell<Option<Panel>> = const {RefCell::new(None)};
}
pub fn shutdown() {
    PANEL.with_borrow_mut(|p| drop(p.take()));
}

fn color(value: u32) -> D2D1_COLOR_F {
    let [_, r, g, b] = value.to_be_bytes();
    D2D1_COLOR_F {
        r: r as f32 / 255.,
        g: g as f32 / 255.,
        b: b as f32 / 255.,
        a: 1.,
    }
}

fn rect(x: i32, y: i32, w: i32, h: i32) -> D2D_RECT_F {
    D2D_RECT_F {
        left: x as f32,
        top: y as f32,
        right: (x + w) as f32,
        bottom: (y + h) as f32,
    }
}

struct Panel {
    target: ID2D1DCRenderTarget,
    brush: ID2D1SolidColorBrush,
    title: IDWriteTextFormat,
    normal: IDWriteTextFormat,
    bold: IDWriteTextFormat,
    small: IDWriteTextFormat,
    logo: Vec<(ID2D1PathGeometry, u32)>,
    bitmaps: HashMap<&'static str, ID2D1Bitmap>,
    dpi: u32,
}

impl Panel {
    unsafe fn new(dpi: u32) -> Result<Self> {
        let factory: ID2D1Factory = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None)?;
        let target = factory.CreateDCRenderTarget(&D2D1_RENDER_TARGET_PROPERTIES {
            r#type: D2D1_RENDER_TARGET_TYPE_SOFTWARE,
            pixelFormat: D2D1_PIXEL_FORMAT {
                format: DXGI_FORMAT_B8G8R8A8_UNORM,
                alphaMode: D2D1_ALPHA_MODE_IGNORE,
            },
            dpiX: dpi as f32,
            dpiY: dpi as f32,
            ..Default::default()
        })?;
        let brush = target.CreateSolidColorBrush(&color(INK), None)?;
        let writer: IDWriteFactory = DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED)?;
        let font = |name: windows::core::PCWSTR, size, weight| -> Result<IDWriteTextFormat> {
            let f = writer.CreateTextFormat(
                name,
                None,
                weight,
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                size,
                w!("zh-CN"),
            )?;
            f.SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP)?;
            f.SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER)?;
            Ok(f)
        };
        let family = w!("Microsoft YaHei UI");
        let mut logo = Vec::new();
        for (y, ink) in [(35., 0x3F82EE), (30., 0x1BB7A2), (25., TEAL)] {
            for (y, ink) in [(y + 2., 0xffffff), (y, ink)] {
                let shape = factory.CreatePathGeometry()?;
                let sink = shape.Open()?;
                sink.BeginFigure(D2D_POINT_2F { x: 22., y }, D2D1_FIGURE_BEGIN_FILLED);
                for (x, y) in [(35., y - 6.), (48., y), (35., y + 6.)] {
                    sink.AddLine(D2D_POINT_2F { x, y });
                }
                sink.EndFigure(D2D1_FIGURE_END_CLOSED);
                sink.Close()?;
                logo.push((shape, ink));
            }
        }
        Ok(Self {
            target,
            brush,
            title: font(w!("Segoe UI"), 21., DWRITE_FONT_WEIGHT_BOLD)?,
            normal: font(family, 14., DWRITE_FONT_WEIGHT_NORMAL)?,
            bold: font(family, 14., DWRITE_FONT_WEIGHT_BOLD)?,
            small: font(family, 13., DWRITE_FONT_WEIGHT_NORMAL)?,
            logo,
            bitmaps: HashMap::new(),
            dpi,
        })
    }

    unsafe fn cache_icon(&mut self, name: &'static str) -> Result<()> {
        if self.bitmaps.contains_key(name) {
            return Ok(());
        }
        let svg = usvg::Tree::from_data(crate::icons::svg(name), &usvg::Options::default())
            .map_err(|_| Error::from_hresult(E_INVALIDARG))?;
        let n = (24 * self.dpi + 48) / 96;
        let mut pixels =
            tiny_skia::Pixmap::new(n, n).ok_or_else(|| Error::from_hresult(E_INVALIDARG))?;
        let transform = tiny_skia::Transform::from_scale(
            n as f32 / svg.size().width(),
            n as f32 / svg.size().height(),
        );
        resvg::render(&svg, transform, &mut pixels.as_mut());
        // tiny-skia returns premultiplied RGBA. The DC target uses BGRA.
        for pixel in pixels.data_mut().chunks_exact_mut(4) {
            pixel.swap(0, 2);
        }
        let bitmap = self.target.CreateBitmap(
            D2D_SIZE_U {
                width: n,
                height: n,
            },
            Some(pixels.data().as_ptr().cast()),
            n * 4,
            &D2D1_BITMAP_PROPERTIES {
                pixelFormat: D2D1_PIXEL_FORMAT {
                    format: DXGI_FORMAT_B8G8R8A8_UNORM,
                    alphaMode: D2D1_ALPHA_MODE_PREMULTIPLIED,
                },
                dpiX: self.dpi as f32,
                dpiY: self.dpi as f32,
            },
        )?;
        self.bitmaps.insert(name, bitmap);
        Ok(())
    }

    unsafe fn pill(&self, b: D2D_RECT_F, r: f32, c: u32) {
        self.brush.SetColor(&color(c));
        self.target.FillRoundedRectangle(
            &D2D1_ROUNDED_RECT {
                rect: b,
                radiusX: r,
                radiusY: r,
            },
            &self.brush,
        );
    }

    unsafe fn text(
        &self,
        f: &IDWriteTextFormat,
        b: D2D_RECT_F,
        value: &str,
        c: u32,
        align: DWRITE_TEXT_ALIGNMENT,
    ) {
        self.brush.SetColor(&color(c));
        let _ = f.SetTextAlignment(align);
        let u: Vec<_> = value.encode_utf16().collect();
        self.target.DrawText(
            &u,
            f,
            &b,
            &self.brush,
            D2D1_DRAW_TEXT_OPTIONS_CLIP,
            DWRITE_MEASURING_MODE_NATURAL,
        );
    }

    unsafe fn frame(
        &mut self,
        dc: HDC,
        page: usize,
        hover: i32,
        middle: bool,
        clip: bool,
        count: u32,
        notice: &str,
    ) -> Result<()> {
        let px = |v: i32| (v * self.dpi as i32 + 48) / 96;
        self.target.BindDC(
            dc,
            &RECT {
                left: 0,
                top: 0,
                right: px(W),
                bottom: px(H),
            },
        )?;
        for label in crate::LABELS[page] {
            self.cache_icon(label)?;
        }
        let center = DWRITE_TEXT_ALIGNMENT_CENTER;
        let left = DWRITE_TEXT_ALIGNMENT_LEADING;
        let right = DWRITE_TEXT_ALIGNMENT_TRAILING;
        self.target.BeginDraw();
        self.target.Clear(Some(&color(0xffffff)));
        for (shape, c) in &self.logo {
            self.brush.SetColor(&color(*c));
            self.target.FillGeometry(shape, &self.brush, None);
        }
        self.text(&self.title, rect(57, 11, 118, 37), "FlowDeck", INK, left);
        let (hint, c) = if notice.is_empty() {
            ("滚轮翻页   ·   Esc 收起", MUTED)
        } else {
            (notice, 0xA54B0C)
        };
        self.text(&self.small, rect(175, 12, 261, 36), hint, c, right);
        for (i, name) in ["常用", "编辑", "工具", "动作"].into_iter().enumerate() {
            let b = rect(20 + i as i32 * 44, 59, if i == 3 { 64 } else { 42 }, 30);
            if i == page {
                self.pill(b, 10., MINT);
                self.text(&self.bold, b, name, TEAL, center);
            } else {
                if hover == 20 + i as i32 {
                    self.pill(b, 10., FOG);
                }
                self.text(&self.normal, b, name, MUTED, center);
            }
        }
        self.text(
            &self.small,
            rect(322, 59, 114, 30),
            &format!("0{}  /  03", page + 1),
            MUTED,
            right,
        );
        for (i, name) in crate::LABELS[page].into_iter().enumerate() {
            let i = i as i32;
            let x = 20 + (i % 4) * 106;
            let y = 99 + (i / 4) * 90;
            if hover == i {
                self.pill(rect(x, y, 100, 86), 14., FOG);
            }
            self.pill(rect(x + 27, y + 8, 46, 43), 14., PALETTE[icon(name).1].0);
            let mut dst = rect(x + 38, y + 18, 24, 24);
            // Align the rasterized edges to physical pixels at fractional DPI.
            let scale = self.dpi as f32 / 96.;
            dst.left = (dst.left * scale).round() / scale;
            dst.top = (dst.top * scale).round() / scale;
            dst.right = dst.left + 24.;
            dst.bottom = dst.top + 24.;
            self.target.DrawBitmap(
                &self.bitmaps[name],
                Some(&dst),
                1.,
                D2D1_BITMAP_INTERPOLATION_MODE_LINEAR,
                None,
            );
            self.text(&self.normal, rect(x, y + 54, 100, 25), name, INK, center);
        }
        self.pill(rect(20, 377, W - 40, 1), 0., 0xE2E9ED);
        for (i, (x, w, on)) in [(16, 110, middle), (132, 220, clip), (376, 66, false)]
            .into_iter()
            .enumerate()
        {
            let b = rect(x, 390, w, 34);
            if hover == 30 + i as i32 {
                self.pill(b, 9., FOG);
            }
            if i == 2 {
                self.text(&self.small, b, "退出", MUTED, center);
                continue;
            }
            self.pill(
                rect(x + 6, 399, 30, 16),
                8.,
                if on { TEAL } else { 0xC3CFDA },
            );
            self.pill(rect(x + if on { 22 } else { 8 }, 401, 12, 12), 6., 0xffffff);
            let label = match i {
                0 => "中键".to_string(),
                _ if clip => format!("剪贴监听  ·  {count} 次"),
                _ => "剪贴监听".to_string(),
            };
            self.text(
                &self.small,
                rect(x + 44, 390, w - 44, 34),
                &label,
                if on { TEAL } else { MUTED },
                left,
            );
        }
        self.target.EndDraw(None, None)
    }
}

pub unsafe fn draw(
    dc: windows_sys::Win32::Graphics::Gdi::HDC,
    page: usize,
    hover: i32,
    middle: bool,
    clip: bool,
    count: u32,
    notice: &str,
    dpi: u32,
) {
    let result = PANEL.with_borrow_mut(|slot| -> Result<()> {
        if slot.as_ref().map(|p| p.dpi) != Some(dpi) {
            *slot = Some(Panel::new(dpi)?);
        }
        slot.as_mut()
            .unwrap()
            .frame(HDC(dc as _), page, hover, middle, clip, count, notice)
    });
    if let Err(err) = result {
        PANEL.with_borrow_mut(|slot| *slot = None);
        eprintln!("Direct2D failed: {err:?}");
        let msg: Vec<u16> = format!("Direct2D error {err:?}").encode_utf16().collect();
        windows_sys::Win32::Graphics::Gdi::TextOutW(dc, 8, 12, msg.as_ptr(), msg.len() as i32);
        if std::env::args_os().nth(1).is_some() {
            std::process::exit(2);
        }
    }
}
