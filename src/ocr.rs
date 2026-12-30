use super::*;
mod lines;
mod review;
use std::{
    io::Write,
    os::windows::process::CommandExt,
    path::PathBuf,
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
};
use windows_sys::w;
use windows_sys::Win32::System::DataExchange::GetClipboardSequenceNumber;
pub const READY: u32 = WM_APP + 37;
static BUSY: AtomicBool = AtomicBool::new(false);
struct Output {
    text: Result<String, &'static str>,
    copy_sequence: Option<u32>,
}
static OUTPUT: Mutex<Option<Output>> = Mutex::new(None);
fn has_key() -> bool {
    std::env::var("OCR_SPACE_API_KEY").is_ok_and(|s| !s.trim().is_empty())
}
pub enum Choice {
    Brush,
    Translate,
    Local,
    Cloud,
    Table,
    Document,
}
pub unsafe fn choose(h: HWND, keyboard: bool) -> Option<Choice> {
    if BUSY.load(Ordering::Acquire) {
        MessageBoxW(h, w!("上一次识别还在进行中"), w!("识别文字"), MB_OK);
        return None;
    }
    if keyboard && !has_key() {
        return Some(Choice::Local);
    }
    let menu = CreatePopupMenu();
    if menu.is_null() {
        return None;
    }
    AppendMenuW(
        menu,
        MF_STRING,
        1,
        crate::language::wide!("识别全部 · 本机", "Recognize all locally"),
    );
    AppendMenuW(
        menu,
        MF_STRING,
        6,
        crate::language::wide!(
            "涂抹识别局部 · 本机",
            "Brush over text to recognize locally"
        ),
    );
    AppendMenuW(menu, MF_STRING, 5, w!("截图翻译 · 硅基流动…"));
    AppendMenuW(menu, MF_STRING, 4, w!("截图转文档 · 本机…\tCtrl+D"));
    AppendMenuW(menu, MF_STRING, 3, w!("提取表格到 Excel · 本机\tCtrl+E"));
    if has_key() {
        AppendMenuW(menu, MF_STRING, 2, w!("OCR.space · 上传选区…"));
    }
    let mut p = zeroed();
    GetCursorPos(&mut p);
    let choice = TrackPopupMenu(
        menu,
        TPM_RETURNCMD | TPM_RIGHTBUTTON,
        p.x,
        p.y,
        0,
        h,
        null(),
    );
    DestroyMenu(menu);
    match choice {
        1 => Some(Choice::Local),
        6 => Some(Choice::Brush),
        5 => Some(Choice::Translate),
        3 => Some(Choice::Table),
        4 => Some(Choice::Document),
        2 if has_key()
            && MessageBoxW(
                h,
                w!("将当前选区（含批注）发送给 OCR.space 识别。请确认没有敏感信息。继续上传？"),
                w!("云端识别"),
                MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
            ) == IDYES =>
        {
            Some(Choice::Cloud)
        }
        _ => None,
    }
}
fn local() -> Option<Command> {
    if let Some(root) = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.join("ocr")))
    {
        if let Some(cmd) = portable(&root) {
            return Some(cmd);
        }
    }
    let path = std::env::var_os("PATH")?;
    let exe = std::env::split_paths(&path)
        .filter(|p| p.is_absolute())
        .map(|p| p.join("tesseract.exe"))
        .find(|p| p.is_file())?;
    let mut cmd = Command::new(exe);
    cmd.args(["stdin", "stdout", "-l", "chi_sim+eng"])
        .env_remove("OCR_SPACE_API_KEY");
    Some(cmd)
}
fn portable(root: &std::path::Path) -> Option<Command> {
    if ![
        "tesseract.exe",
        "tessdata/chi_sim.traineddata",
        "tessdata/eng.traineddata",
        "tessdata/configs/tsv",
    ]
    .iter()
    .all(|name| root.join(name).is_file())
    {
        return None;
    }
    let mut cmd = Command::new(root.join("tesseract.exe"));
    cmd.current_dir(root)
        .args([
            "stdin",
            "stdout",
            "--tessdata-dir",
            "tessdata",
            "-l",
            "chi_sim+eng",
        ])
        .env_remove("OCR_SPACE_API_KEY")
        .env_remove("TESSDATA_PREFIX");
    Some(cmd)
}
const SCRIPT: &str = r#"
$ErrorActionPreference='Stop'
try {
Add-Type -AssemblyName System.Net.Http
$c=New-Object System.Net.Http.HttpClientHandler
$c.AllowAutoRedirect=$false
$client=[System.Net.Http.HttpClient]::new($c)
$client.Timeout=[TimeSpan]::FromSeconds(25)
$client.DefaultRequestHeaders.Add('apikey',$env:OCR_SPACE_API_KEY)
$content=[System.Net.Http.MultipartFormDataContent]::new()
$m=[IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($m)
$content.Add([System.Net.Http.ByteArrayContent]::new($m.ToArray()),'file','selection.png')
$content.Add([System.Net.Http.StringContent]::new('2'),'OCREngine')
$content.Add([System.Net.Http.StringContent]::new('auto'),'language')
$r=$client.PostAsync('https://api.ocr.space/parse/image',$content).GetAwaiter().GetResult()
if(!$r.IsSuccessStatusCode){exit 2}
$json=$r.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
if($json.IsErroredOnProcessing){exit 3}
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::Write($json.ParsedResults[0].ParsedText)
} catch {exit 4}
"#;
#[cfg(any(feature = "slint-ui", feature = "d2d"))]
fn system_ocr(bytes: &[u8]) -> windows::core::Result<String> {
    use windows::{
        Graphics::Imaging::*,
        Media::Ocr::OcrEngine,
        Storage::Streams::*,
        Win32::System::WinRT::{RoInitialize, RoUninitialize, RO_INIT_MULTITHREADED},
    };
    struct Apartment;
    impl Drop for Apartment {
        fn drop(&mut self) {
            unsafe { RoUninitialize() }
        }
    }
    unsafe { RoInitialize(RO_INIT_MULTITHREADED)? };
    let _guard = Apartment;
    let engine = OcrEngine::TryCreateFromUserProfileLanguages()?;
    let stream = InMemoryRandomAccessStream::new()?;
    let writer = DataWriter::CreateDataWriter(&stream.GetOutputStreamAt(0)?)?;
    writer.WriteBytes(bytes)?;
    writer.StoreAsync()?.get()?;
    writer.FlushAsync()?.get()?;
    stream.Seek(0)?;
    let decoder = BitmapDecoder::CreateAsync(&stream)?.get()?;
    let bitmap = decoder
        .GetSoftwareBitmapConvertedAsync(BitmapPixelFormat::Bgra8, BitmapAlphaMode::Premultiplied)?
        .get()?;
    let lines = engine.RecognizeAsync(&bitmap)?.get()?.Lines()?;
    let mut result = Vec::new();
    for i in 0..lines.Size()? {
        result.push(lines.GetAt(i)?.Text()?.to_string());
    }
    Ok(result.join("\r\n"))
}
#[cfg(all(test, feature = "slint-ui"))]
#[test]
#[ignore = "requires a local Windows OCR language and a synthetic PNG"]
fn system_probe() {
    let data = std::fs::read(std::env::var_os("FD_OCR_FIXTURE").unwrap()).unwrap();
    let text = system_ocr(&data).unwrap();
    assert!(text.contains("12345"), "{text}");
}
pub(crate) fn recognize(bytes: Vec<u8>, cloud: bool) -> Result<String, &'static str> {
    #[cfg(any(feature = "slint-ui", feature = "d2d"))]
    if !cloud {
        if let Ok(text) = system_ocr(&bytes) {
            if !text.trim().is_empty() {
                return Ok(text);
            }
            if local().is_none() {
                return Err("未识别到文字");
            }
        }
    }
    // Screenshots and pins arrive as PNG. Short snippets often lack enough
    // text for automatic block detection. Never retry uploads.
    let auto = !cloud
        && bytes.starts_with(b"\x89PNG\r\n\x1a\n")
        && bytes
            .get(20..24)
            .is_some_and(|h| u32::from_be_bytes(h.try_into().unwrap()) >= 160);
    match run_engine(&bytes, cloud, auto) {
        Ok(s) if auto && s.is_empty() => run_engine(&bytes, false, false),
        Ok(s) if auto && lines::fragmented(&s) => {
            // Repeated narrow text strips can be fragments of the same word.
            // Replace only when a second local pass finds a consistent gutter.
            let repaired = run_engine(&bytes, false, false)
                .ok()
                .and_then(|rows| lines::columns(&rows));
            Ok(repaired.unwrap_or(s))
        }
        result => result,
    }
    .and_then(|s| {
        if s.is_empty() {
            Err("未识别到文字")
        } else {
            Ok(s)
        }
    })
}
fn run_engine(bytes: &[u8], cloud: bool, auto: bool) -> Result<String, &'static str> {
    let mut cmd = if cloud {
        if bytes.len() > 1_000_000 {
            return Err("PNG 超过免费接口的 1 MB 上限，未上传。请缩小选区。");
        }
        if !has_key() {
            return Err("没有配置 OCR.space 密钥");
        }
        let mut c = Command::new(
            PathBuf::from(std::env::var_os("SystemRoot").ok_or("找不到系统目录")?)
                .join(r"System32\WindowsPowerShell\v1.0\powershell.exe"),
        );
        c.args(["-NoProfile", "-NonInteractive", "-Command", SCRIPT]);
        c
    } else {
        let mut c = local().ok_or("本机识别不可用。请检查 Windows OCR 语言包或安装 Tesseract。")?;
        c.args(["--psm", if auto { "3" } else { "6" }]);
        if !auto {
            c.args(["-c", "preserve_interword_spaces=1"]);
        }
        c
    };
    let mut child = cmd
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "无法启动识别程序")?;
    let wrote = child.stdin.take().unwrap().write_all(bytes);
    let out = child.wait_with_output().map_err(|_| "无法读取识别结果")?;
    if wrote.is_err() || !out.status.success() {
        return Err(if cloud {
            "云端识别失败，请检查网络、密钥、额度与图片大小"
        } else {
            "本机识别失败，请检查 Tesseract 及语言包"
        });
    }
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    Ok(text)
}
pub unsafe fn start(h: HWND, width: u32, height: u32, pixels: Vec<u8>, cloud: bool) {
    start_recognition(h, width, height, pixels, cloud, None);
}

pub unsafe fn start_copy(h: HWND, width: u32, height: u32, pixels: Vec<u8>) {
    start_recognition(
        h,
        width,
        height,
        pixels,
        false,
        Some(GetClipboardSequenceNumber()),
    );
}

unsafe fn start_recognition(
    h: HWND,
    width: u32,
    height: u32,
    pixels: Vec<u8>,
    cloud: bool,
    copy_sequence: Option<u32>,
) {
    if BUSY.swap(true, Ordering::AcqRel) {
        MessageBoxW(h, w!("上一次识别还在进行中"), w!("识别文字"), MB_OK);
        return;
    }
    let owner = h as usize;
    std::thread::spawn(move || {
        let text = export::png(width, height, &pixels)
            .map_err(|_| "选区编码失败")
            .and_then(|bytes| recognize(bytes, cloud));
        *OUTPUT.lock().unwrap() = Some(Output {
            text,
            copy_sequence,
        });
        if PostMessageW(owner as HWND, READY, 0, 0) == 0 {
            OUTPUT.lock().unwrap().take();
            BUSY.store(false, Ordering::Release);
        }
    });
}
pub unsafe fn result(h: HWND) {
    let r = OUTPUT.lock().unwrap().take();
    BUSY.store(false, Ordering::Release);
    let Some(output) = r else { return };
    let msg = match output.text {
        Ok(s) if output.copy_sequence.is_some() && s.trim().is_empty() => language::text(
            "选区内未识别到文字。",
            "No text was recognized in the selection.",
        ),
        Ok(s) => {
            if let Some(sequence) = output.copy_sequence {
                let item = store::Content::Text(s);
                if clipio::write_if(h, &item, &store::rich::Formats::default(), || {
                    sequence != 0 && GetClipboardSequenceNumber() == sequence
                })
                .is_ok()
                {
                    history::record_own(h, item);
                    resident::paste_notice(h, language::text("已复制全部文字", "Text copied"));
                    return;
                }
                let store::Content::Text(s) = item else {
                    unreachable!()
                };
                if review::open(&s, true).is_some() {
                    resident::paste_notice(
                        h,
                        language::text(
                            "剪贴板已变化或正忙，请在识别结果中复制。",
                            "Clipboard changed or is busy. Copy from the OCR result.",
                        ),
                    );
                    return;
                }
            } else if review::open(&s, true).is_some() {
                return;
            }
            language::text(
                "无法完整显示识别结果，请缩小选区再试。",
                "The OCR result could not be displayed. Try a smaller selection.",
            )
        }
        Err(e) => e,
    };
    let wide: Vec<_> = msg.encode_utf16().chain([0]).collect();
    MessageBoxW(
        h,
        wide.as_ptr(),
        w!("FlowDeck · 识别文字"),
        MB_TOPMOST | MB_OK | MB_ICONWARNING,
    );
}
#[test]
fn limit() {
    assert!(recognize(vec![0; 1_000_001], true)
        .unwrap_err()
        .contains("未上传"))
}
#[test]
fn sample() {
    if let Ok(path) = std::env::var("FLOWDECK_TEST_OCR_SAMPLE") {
        let r = recognize(std::fs::read(path).unwrap(), false).unwrap();
        println!("{r}");
        assert!(r.contains("2026") && r.replace(' ', "").contains("文字"))
    }
}
