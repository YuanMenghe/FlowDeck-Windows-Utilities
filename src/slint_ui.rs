//! Software Slint component hosted by the common Win32 event loop.
use crate::paint::{icon, PALETTE};
use slint::{
    platform::{
        self,
        software_renderer::{MinimalSoftwareWindow, PremultipliedRgbaColor, RepaintBufferType, TargetPixel},
        WindowEvent,
    },
    Color, ComponentHandle, Image, ModelRc, PhysicalSize, VecModel,
};
use std::{cell::RefCell, rc::Rc};
use windows_sys::Win32::Graphics::Gdi::*;

// Matches the byte order of a 32-bit BI_RGB DIB passed to GDI.
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct DibPixel {
    blue: u8,
    green: u8,
    red: u8,
    padding: u8,
}

impl TargetPixel for DibPixel {
    fn blend(&mut self, source: PremultipliedRgbaColor) {
        let remaining = u16::from(255 - source.alpha);
        let blend = |old: u8, new: u8| (u16::from(old) * remaining / 255) as u8 + new;
        self.red = blend(self.red, source.red);
        self.green = blend(self.green, source.green);
        self.blue = blend(self.blue, source.blue);
    }

    fn from_rgb(red: u8, green: u8, blue: u8) -> Self {
        Self { blue, green, red, padding: 255 }
    }
}

slint::slint! {
    export global DeckColors {
        in property <bool> dark;
        out property <color> canvas: dark ? #19212c : #ffffff;
        out property <color> ink: dark ? #edf3fb : #182532;
        out property <color> heading: dark ? #edf3fb : #253752;
        out property <color> caption: dark ? #d1ddea : #475569;
        out property <color> hint: dark ? #b1c2d6 : #607591;
        out property <color> muted: dark ? #b1c2d6 : #64748b;
        out property <color> edge: dark ? #435469 : #e2e8f0;
        out property <color> blue: dark ? #aacbff : rgb(37,99,235);
        out property <color> hover: dark ? #293e58 : #eff6ff;
        out property <color> mint: dark ? #1e403f : #e7f5f1;
        out property <color> teal: dark ? #88e0cf : #007f73;
        out property <color> soft: dark ? #273544 : #f0f5f6;
        out property <color> disabled: dark ? #8899ac : #99a6ac;
    }
    export struct ActionData { title: string, glyph: image, chip: color, feishu: bool, awake: bool }

    export global NativeText {
        in property <bool> english;
        in property <float> scale: 1;
        pure callback raster(string, string, int, int, color, int, int, int) -> image;
    }
    component Label inherits Image {
        in property <string> text;
        in property <string> font-family: "Microsoft YaHei UI";
        in property <length> font-size: 14px;
        in property <int> font-weight: 400;
        in property <color> ink: DeckColors.ink;
        in property <TextHorizontalAlignment> label-align: center;
        image-fit: fill;
        source: NativeText.raster(text, font-family, round(font-size / 1px * NativeText.scale),
            font-weight, ink, round(self.width / 1px * NativeText.scale), round(self.height / 1px * NativeText.scale),
            label-align == TextHorizontalAlignment.left ? 0 : (label-align == TextHorizontalAlignment.right ? 2 : 1));
    }

    component ActionTile inherits Rectangle {
        in property <ActionData> action;
        in property <bool> hot;
        in property <bool> recommended;
        in property <string> badge;
        width: 100px; height: 86px;
        background: hot ? DeckColors.hover : (recommended ? DeckColors.mint : transparent);
        border-radius: 12px;
        if root.hot && root.action.title == "" : Label {
            width: parent.width; height: parent.height; text: NativeText.english ? "Right-click +" : "右键添加";
            font-size: 12px; ink: DeckColors.hint;
        }
        Rectangle {
            x: (parent.width - 40px)/2; y: 1px; width: 40px; height: 30px;
            Image {
                width: 24px; height: self.width;
                source: root.action.glyph;
            }
        }
        Label {
            x: 0px; y: 30px; width: parent.width; height: 20px;
            text: root.action.title; font-size: 12px;
            font-weight: 400; ink: root.hot ? DeckColors.blue : DeckColors.caption;
        }
        if root.badge != "" : Label {
            x: 0px; y: 46px; width: parent.width; height: 10px;
            text: root.badge; font-size: 10px; ink: DeckColors.teal;
        }
    }


    // HISTORY_COMPONENT
    export component Panel inherits Window {
        in property <bool> show-history;
        in property <bool> editing-history;
        in property <[HistoryRow]> records;
        in property <int> cursor-index;
        in property <int> history-hover: -1;
        in property <int> history-drop: -1;
        in property <bool> preview-picture: root.is-image;
        in property <bool> history-preview-actions;
        in property <int> kind;
        in property <int> amount;
        in property <string> paging;
        in property <string> feedback;
        in property <image> thumbnail;
        in property <[string]> preview-lines;
        in property <bool> is-image;
        in property <bool> is-fixed;
        width: root.show-history ? 458px : 400px;
        height: root.show-history ? 440px : 500px;
        background: DeckColors.canvas;
        in property <[ActionData]> fixed-items;
        in property <[ActionData]> items;
        in property <image> brand;
        in property <int> page;
        in property <int> page-count;
        in property <string> heading;
        in property <string> suggestion;
        in property <string> awake-state;
        in property <string> feishu-state;
        in property <int> recommended: -1;
        in property <int> hovered;
        in property <bool> middle;
        in property <bool> listening;
        in property <string> notice;
        Label{x:20px;y:7px;width:104px;height:34px;text:NativeText.english ? "Favorites" : "常用动作";font-size:13px;font-weight:500;ink:DeckColors.heading;label-align:left;}
        Label{x:125px;y:7px;width:55px;height:34px;text:NativeText.english ? "Edit" : "编辑";font-size:12px;ink:root.hovered==52?DeckColors.blue:DeckColors.hint;}
        Rectangle{x:186px;y:10px;width:200px;height:28px;border-radius:14px;border-width:1px;border-color:DeckColors.edge;
            Label{x:4px;y:0px;width:42px;height:28px;text:NativeText.english ? "Find" : "搜索";font-size:12px;ink:DeckColors.muted;}
        }
        for entry[i] in root.fixed-items: ActionTile {
            x:10px+mod(i,4)*96px;y:46px+floor(i/4)*60px;width:92px;height:56px;
            action:entry;hot:root.hovered==i;
            recommended:root.recommended==i;
            badge:entry.awake ? root.awake-state : entry.feishu ? root.feishu-state : "";
        }
        Rectangle{x:0px;y:224px;width:400px;height:32px;
            Label{x:20px;width:root.page<0?360px:root.suggestion==""?210px:105px;height:32px;label-align:left;font-weight:500;font-size:13px;
              text:root.notice!="" ? root.notice : root.heading;ink:DeckColors.heading;}
            if root.suggestion!="": Rectangle {
                x:128px;y:3px;width:105px;height:26px;border-radius:13px;
                background:root.hovered==54?(DeckColors.dark ? #295553 : #ccebe4):DeckColors.mint;
                Label{width:parent.width;height:parent.height;font-size:12px;font-weight:500;ink:DeckColors.dark ? DeckColors.teal : #236b62;text:root.suggestion;}
            }
            if root.page>=0: Label{x:235px;width:55px;height:32px;text:NativeText.english ? "Edit" : "编辑";font-size:12px;ink:root.hovered==53?DeckColors.blue:DeckColors.hint;}
            if root.page>=0 && root.page-count>1: Rectangle {
            for title[i] in ["01","02"]:Rectangle{
               x:296px+i*48px;y:3px;width:44px;height:26px;
               background:(root.page-count==2 && root.page==i)||root.hovered==50+i?(DeckColors.dark ? DeckColors.hover : #eaf2ff):transparent;border-radius:13px;
               Label{width:parent.width;height:parent.height;text:root.page-count>2?(i==0?"←":"→"):title;font-weight:500;ink:(root.page-count==2 && root.page==i)||root.hovered==50+i?DeckColors.blue:DeckColors.muted;font-size:root.page-count>2?16px:12px;}
            }
            }
        }
        if root.page<0 && root.items.length==0 : Rectangle{x:0px;y:256px;width:400px;height:242px;background:DeckColors.canvas;
            Label{width:parent.width;height:parent.height;text:NativeText.english ? "No matching action. Press Enter to find apps." : "没有匹配的动作，按回车查找应用";ink:DeckColors.muted;}
        }
        for entry[i] in root.items: ActionTile {
            x: 10px + mod(i,4)*96px;
            y: 258px + floor(i/4)*60px;
            width:92px;height:56px;
            action: entry; hot: root.hovered == i+12;
            recommended:root.recommended==i+12;
            badge:entry.awake ? root.awake-state : entry.feishu ? root.feishu-state : "";
        }
        if root.show-history : History {
            editing: root.editing-history;
            x:0px; y:0px; width:458px; height:440px;
            rows:root.records; selected:root.cursor-index; filter-index:root.kind;
            total:root.amount; page-label:root.paging; recording:root.listening;
            status:root.feedback; preview:root.thumbnail; lines:root.preview-lines;
            picture:root.is-image; pinned:root.is-fixed;
            preview-picture:root.preview-picture; hovered:root.history-hover; drop-row:root.history-drop;
            preview-actions:root.history-preview-actions;
        }
    }
}

struct Host(Rc<MinimalSoftwareWindow>);

#[test]
fn history_preview_composites_alpha_in_both_themes() {
    UI.with_borrow_mut(|ui| {
        ui.window.set_size(PhysicalSize::new(458, 440));
        ui.panel.set_show_history(true);
        ui.panel.set_editing_history(false);
        ui.panel.set_records(ModelRc::new(VecModel::from(vec![HistoryRow {
            title: "透明度样例.png".into(), picture: true, pinned: false,
        }])));
        ui.panel.set_cursor_index(0);
        ui.panel.set_amount(1);
        ui.panel.set_paging("1 / 1".into());
        ui.panel.set_is_image(true);
        let pixels = [[96, 110, 19, 255], [96, 110, 19, 128], [96, 110, 19, 0]];
        let mut row = Vec::new();
        for pixel in pixels {
            row.extend(pixel.repeat(30));
        }
        let raw = row.repeat(30);
        let preview = crate::history::thumbnail(90, 30, &raw);
        let render = || {
            let mut pixels = vec![DibPixel::default(); 458 * 440];
            platform::update_timers_and_animations();
            ui.window.request_redraw();
            ui.window.draw_if_needed(|r| { r.render(&mut pixels, 458); });
            pixels
        };
        let at = |frame: &[DibPixel], x: usize| {
            let p = frame[195usize * 458 + x];
            [p.red, p.green, p.blue]
        };
        for dark in [false, true] {
            ui.panel.global::<DeckColors>().set_dark(dark);
            ui.panel.set_thumbnail(Image::default());
            let base = render();
            ui.panel.set_thumbnail(preview.clone());
            let rendered = render();
            assert_eq!(at(&rendered, 290), [19, 110, 96]);
            assert_eq!(at(&rendered, 401), at(&base, 401));
            for ((actual, fill), ink) in at(&rendered, 346)
                .into_iter()
                .zip(at(&base, 346))
                .zip([19u8, 110, 96])
            {
                let half = (u16::from(fill) + u16::from(ink)) / 2;
                assert!((i32::from(actual) - i32::from(half)).abs() <= 2);
            }
            if let Some(dir) = std::env::var_os("FLOWDECK_TOOLBAR_PREVIEW") {
                let bgra: Vec<_> = rendered.into_iter()
                    .flat_map(|p| [p.blue, p.green, p.red, 255]).collect();
                let name = if dark { "history-alpha-dark.png" } else { "history-alpha-light.png" };
                std::fs::write(std::path::PathBuf::from(dir).join(name),
                    crate::export::png(458, 440, &bgra).unwrap()).unwrap();
            }
        }
    });
}

#[cfg(test)]
pub(crate) fn render_fixture(name:&str,dark:bool) {
    UI.with_borrow_mut(|ui|{
        ui.panel.global::<DeckColors>().set_dark(crate::theme::dark());
        ui.sync_language();
        ui.set_page(usize::from(name=="english-files"));
        ui.panel.set_hovered(1);
        ui.panel.set_recommended(-1);
        ui.panel.set_records(ModelRc::new(VecModel::from(vec![
            HistoryRow{title:"项目摘要 · 第三版".into(),pinned:true,picture:false},
            HistoryRow{title:crate::language::text("图片  640 × 320","Image 640 × 320").into(),pinned:false,picture:true},
        ])));
        ui.panel.set_cursor_index(0);
        ui.panel.set_is_fixed(true);
        ui.panel.set_amount(2);
        ui.panel.set_paging("1 / 1".into());
        ui.panel.set_preview_lines(ModelRc::new(VecModel::from(vec!["项目摘要 · 第三版".into()])));
        ui.panel.set_listening(true);
        for (step,history) in [false,true,true].into_iter().enumerate() {
            ui.panel.set_editing_history(step==2);
            ui.panel.set_feedback(crate::language::history_status(if step==2{"只改副本 · Enter 换行"}else{"双击或 Enter 粘贴"}).into());
            ui.panel.set_show_history(history);
            let (w,h,kind)=if step==2{(458,440,"draft")}else if history{(458,440,"history")}else{(400,500,"panel")};
            ui.window.set_size(PhysicalSize::new(w as u32, h as u32));
            let mut pixels=vec![slint::Rgb8Pixel::default();w*h];
            platform::update_timers_and_animations();
            ui.window.request_redraw();
            ui.window.draw_if_needed(|r|{r.render(&mut pixels,w);});
            let mut dib=vec![DibPixel::default();w*h];
            ui.window.request_redraw();
            ui.window.draw_if_needed(|r|{r.render(&mut dib,w);});
            assert!(pixels.iter().zip(&dib).all(|(a,b)| [a.r,a.g,a.b]==[b.red,b.green,b.blue]));
            let p=pixels[0];
            assert_eq!([p.r,p.g,p.b],if dark{[25,33,44]}else{[255,255,255]});
            let bgra=pixels.iter().flat_map(|p|[p.b,p.g,p.r,255]).collect::<Vec<_>>();
            std::fs::write(format!("{name}-{kind}.png"),crate::export::png(w as u32,h as u32,&bgra).unwrap()).unwrap();
        }
    });
}

impl platform::Platform for Host {
    fn create_window_adapter(
        &self,
    ) -> Result<Rc<dyn platform::WindowAdapter>, slint::PlatformError> {
        Ok(self.0.clone())
    }
}

struct Renderer {
    window: Rc<MinimalSoftwareWindow>,
    panel: Panel,
    models: [Option<ModelRc<ActionData>>; crate::layout::MAX_PAGES],
    active: Option<usize>,
    last_results: Vec<&'static str>,
    dpi: u32,
    dib: Vec<DibPixel>,
}

impl Renderer {
    fn sync_language(&mut self){
        let en=crate::language::english();
        if self.panel.global::<NativeText>().get_english()==en {return;}
        self.panel.global::<NativeText>().set_english(en);
        self.panel.set_fixed_items(tiles(0..12));
        self.models=Default::default();
        self.active=None;
        self.last_results.clear();
        self.panel.set_page(0);
    }
    fn new() -> Self {
        let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
        platform::set_platform(Box::new(Host(window.clone()))).expect("Slint platform");
        let panel = Panel::new().expect("Slint component");
        panel
            .global::<NativeText>()
            .on_raster(crate::dwrite::raster);
        let logo = br##"<svg xmlns="http://www.w3.org/2000/svg" width="26" height="22" viewBox="0 0 26 22">
            <path d="M0 16L13 10L26 16L13 22Z" fill="#3f82ee"/>
            <path d="M0 11L13 5L26 11L13 17Z" fill="#1bb7a2" stroke="white" stroke-width="1.5"/>
            <path d="M0 6L13 0L26 6L13 12Z" fill="#007f73" stroke="white" stroke-width="1.5"/>
        </svg>"##;
        panel.set_brand(Image::load_from_svg_data(logo).expect("brand SVG"));
        panel.set_fixed_items(tiles(0..12));
        panel.show().expect("Slint offscreen window");
        Self {
            window,
            panel,
            models: Default::default(),
            active: None,
            last_results: Vec::new(),
            dpi: 0,
            dib: Vec::new(),
        }
    }

    fn set_page(&mut self, page: usize) {
        if crate::search::active(){
            let results = crate::search::results();
            if self.active.is_none() && self.panel.get_page() == -1 && self.last_results == results {
                return;
            }
            let data = results
                .iter()
                .map(|&title| {
                    let (caption,symbol)=crate::layout::display(title);
                    let (bg, _) = PALETTE[icon(symbol).1];
                    ActionData {
                        feishu:title == "飞书消息切换",
                        awake:title == "防休眠",
                        title: caption.into(),
                        glyph: Image::load_from_svg_data(crate::icons::svg(symbol)).expect("SVG"),
                        chip: Color::from_argb_encoded(0xff000000 | bg),
                    }
                })
                .collect::<Vec<_>>();
            self.panel.set_items(ModelRc::new(VecModel::from(data)));
            self.panel.set_page(-1);
            self.last_results = results;
            self.active = None;
            return;
        }
        if self.active == Some(page) {
            return;
        }
        let model = self.models[page].get_or_insert_with(|| {
            tiles(12+16*page..28+16*page)
        });
        self.panel.set_items(model.clone());
        let n=crate::layout::count();
        let mut heading=crate::language::heading(crate::layout::page(page));
        if n>2 {heading.push_str(&format!("   {:02} / {:02}",page+1,n));}
        self.panel.set_heading(heading.into());
        self.panel.set_page_count(n as i32);
        self.panel.set_page(page as i32);
        self.active = Some(page);
    }
}

thread_local! {
    static UI: RefCell<Renderer> = RefCell::new(Renderer::new());
    static HAS_FRAME: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// The software renderer uses NewBuffer, so no previous pixels are needed
/// to repaint. Avoid creating the Slint platform when hiding a cold window.
pub fn release_frame() {
    if HAS_FRAME.get() {
        UI.with(|renderer| {
            if let Ok(mut ui) = renderer.try_borrow_mut() {
                // WM_SHOWWINDOW has already closed the history session.
                // A hidden window may not paint again for hours.
                if !crate::history::active() {
                    crate::history::sync(&ui.panel);
                }
                ui.dib = Vec::new();
                HAS_FRAME.set(false);
            }
        });
    }
}

pub(crate) fn history_frame_state() -> (bool, usize, usize, u32, usize) {
    use slint::Model;
    UI.with_borrow(|ui| (
        ui.panel.get_show_history(),
        ui.panel.get_records().row_count(),
        ui.panel.get_preview_lines().row_count(),
        ui.panel.get_thumbnail().size().width,
        ui.dib.capacity(),
    ))
}

fn tiles(range:std::ops::Range<usize>)->ModelRc<ActionData>{
    let items=range.map(|slot|{
        let Some(action)=crate::layout::item(slot) else {return ActionData::default();};
        let (title,symbol)=crate::layout::display(action);
        let (bg,_) = PALETTE[icon(symbol).1];
        ActionData{awake:action == "防休眠",feishu:action == "飞书消息切换",title:title.into(),glyph:Image::load_from_svg_data(crate::icons::svg(symbol)).expect("SVG"),chip:Color::from_argb_encoded(0xff000000|bg)}
    }).collect::<Vec<_>>();
    ModelRc::new(VecModel::from(items))
}
#[cfg(test)]
pub fn slot_titles(start:usize,count:usize)->Vec<String>{
    use slint::Model;
    tiles(start..start+count).iter().map(|tile|tile.title.to_string()).collect()
}
pub fn reload(){
    UI.with_borrow_mut(|ui|{
        ui.panel.set_fixed_items(tiles(0..12));
        ui.models=Default::default();ui.active=None;ui.last_results.clear();ui.panel.set_page(0);
    });
}
pub unsafe fn draw(
    dc: HDC,
    page: usize,
    hover: i32,
    middle: bool,
    clip: bool,
    _count: u32,
    notice: &str,
    dpi: u32,
) {
    UI.with_borrow_mut(|ui| {
        let (w, h) = crate::view::size(dpi);
        let (w, h) = (w as u32, h as u32);
        // The action grid and history share a renderer and can switch at the same DPI.
        if ui.dpi != dpi {
            ui.panel.global::<NativeText>().set_scale(dpi as f32 / 96.);
            ui.window.dispatch_event(WindowEvent::ScaleFactorChanged {
                scale_factor: dpi as f32 / 96.,
            });
            ui.dpi = dpi;
        }
        let size = PhysicalSize::new(w, h);
        ui.panel.global::<DeckColors>().set_dark(crate::theme::dark());
        ui.sync_language();
        ui.set_page(page);
        crate::history::sync(&ui.panel);
        if ui.panel.window().size() != size {
            ui.window.set_size(size);
        }
        if ui.dib.len() != (w * h) as usize {
            ui.dib = vec![DibPixel::default(); (w * h) as usize];
            HAS_FRAME.set(true);
        }
        ui.panel.set_hovered(hover);
        ui.panel.set_recommended(crate::suggest::visible(page));
        ui.panel.set_feishu_state(crate::notes::feishu_recent().into());
        ui.panel.set_awake_state(crate::awake::status().into());
        let suggestion = match crate::suggest::shortcut(page) {
            Some(crate::suggest::Shortcut::Action(a)) => format!("{} ↗", crate::layout::display(a).0),
            Some(crate::suggest::Shortcut::Page(p)) => format!("{} ↗", crate::language::heading(crate::layout::page(p))),
            None => String::new(),
        };
        ui.panel.set_suggestion(suggestion.into());
        ui.panel.set_middle(middle);
        ui.panel.set_listening(clip);
        ui.panel
            .set_notice(if notice.is_empty() && crate::search::active() {
                crate::language::text("Shift+Enter 查应用    Ctrl+Enter 搜文件    Esc 清空","Shift+Enter Apps    Ctrl+Enter Files    Esc Clear").into()
            } else {
                crate::language::panel_notice(notice).into()
            });
        platform::update_timers_and_animations();
        ui.window.request_redraw();
        ui.window.draw_if_needed(|renderer| {
            renderer.render(&mut ui.dib, w as usize);
        });
        let mut info: BITMAPINFO = std::mem::zeroed();
        info.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
        info.bmiHeader.biWidth = w as i32;
        info.bmiHeader.biHeight = -(h as i32);
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        SetDIBitsToDevice(
            dc,
            0,
            0,
            w,
            h,
            0,
            0,
            0,
            h,
            ui.dib.as_ptr().cast(),
            &info,
            DIB_RGB_COLORS,
        );
    });
}
