//! Explicit system mix or one process tree. No endpoint fallback for app streams.
mod recorder;
use std::{
    io::{Read, Write},
    sync::mpsc,
    thread,
    time::Duration,
};
use windows::{
    core::{implement, Interface, HRESULT, PROPVARIANT},
    Win32::{
        Foundation::*,
        Media::Audio::*,
        System::{Com::*, Threading::*},
    },
};

#[implement(IActivateAudioInterfaceCompletionHandler)]
struct Ready(mpsc::Sender<()>);
impl IActivateAudioInterfaceCompletionHandler_Impl for Ready_Impl {
    fn ActivateCompleted(
        &self,
        _: Option<&IActivateAudioInterfaceAsyncOperation>,
    ) -> windows::core::Result<()> {
        let _ = self.0.send(());
        Ok(())
    }
}

// VT_BLOB borrows the activation parameters until completion. Do not clear it as
// an owned PROPVARIANT (the blob points into the stack, not CoTaskMemAlloc).
#[repr(C)]
struct BorrowedBlob {
    header: [u16; 4],
    len: u32,
    data: *const AUDIOCLIENT_ACTIVATION_PARAMS,
}
const _: () = assert!(std::mem::size_of::<BorrowedBlob>() == std::mem::size_of::<PROPVARIANT>());
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
struct Process(HANDLE);
impl Drop for Process {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}
impl Process {
    fn alive(&self) -> bool {
        unsafe { WaitForSingleObject(self.0, 0) == WAIT_TIMEOUT }
    }
}

unsafe fn capture(pid: u32, born: u64, probe: bool) -> Result<()> {
    let stream = process_stream(pid, born)?;
    if probe {
        return Ok(());
    }
    let done = start_signal()?;
    let mut output = std::io::stdout().lock();
    pump(
        stream,
        || done.try_recv().is_ok(),
        |packet| {
            output.write_all(packet)?;
            output.flush()
        },
    )
}
unsafe fn process_stream(pid: u32, born: u64) -> Result<(Process, Output)> {
    let target = Process(OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE,
        false,
        pid,
    )?);
    let mut times = [FILETIME::default(); 4];
    let [a, b, c, d] = &mut times;
    GetProcessTimes(target.0, a, b, c, d)?;
    if ((a.dwHighDateTime as u64) << 32 | a.dwLowDateTime as u64) != born || !target.alive() {
        return Err("application changed".into());
    }
    let args = AUDIOCLIENT_ACTIVATION_PARAMS {
        ActivationType: AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
        Anonymous: AUDIOCLIENT_ACTIVATION_PARAMS_0 {
            ProcessLoopbackParams: AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS {
                TargetProcessId: pid,
                ProcessLoopbackMode: PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE,
            },
        },
    };
    let blob = BorrowedBlob {
        header: [65, 0, 0, 0],
        len: std::mem::size_of_val(&args) as u32,
        data: &args,
    };
    let (tx, rx) = mpsc::channel();
    let handler: IActivateAudioInterfaceCompletionHandler = Ready(tx).into();
    let op = ActivateAudioInterfaceAsync(
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
        &IAudioClient::IID,
        Some((&blob as *const BorrowedBlob).cast()),
        &handler,
    )?;
    rx.recv_timeout(Duration::from_secs(8))?;
    let mut hr = HRESULT(0);
    let mut obj = None;
    op.GetActivateResult(&mut hr, &mut obj)?;
    hr.ok()?;
    let client: IAudioClient = obj.ok_or("missing client")?.cast()?;
    let format = WAVEFORMATEX {
        wFormatTag: 1,
        nChannels: 2,
        nSamplesPerSec: 44100,
        nAvgBytesPerSec: 176400,
        nBlockAlign: 4,
        wBitsPerSample: 16,
        cbSize: 0,
    };
    client.Initialize(
        AUDCLNT_SHAREMODE_SHARED,
        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
        200000,
        0,
        &format,
        None,
    )?;
    let reader: IAudioCaptureClient = client.GetService()?;
    if !target.alive() {
        return Err("application exited".into());
    }
    Ok((target, Output { client, reader }))
}
pub(crate) fn start_signal() -> Result<mpsc::Receiver<()>> {
    // A positive start handshake is required, and closing stdin stops the stream.
    let mut command = [0u8; 1];
    std::io::stdin().read_exact(&mut command)?;
    if command != [1] {
        return Err("start cancelled".into());
    }
    let (end, done) = mpsc::channel();
    thread::spawn(move || {
        let _ = std::io::stdin().read(&mut [0u8; 1]);
        let _ = end.send(());
    });
    Ok(done)
}
unsafe fn pump(
    (target, stream): (Process, Output),
    stop: impl Fn() -> bool,
    mut write: impl FnMut(&[u8]) -> std::io::Result<()>,
) -> Result<()> {
    if !target.alive() || stop() {
        return Err("start cancelled".into());
    }
    stream.client.Start()?;
    while !stop() {
        if !target.alive() {
            return Err("application exited".into());
        }
        match read_output(&stream.reader)? {
            Some(packet) => write(&packet)?,
            None => thread::sleep(Duration::from_millis(4)),
        }
    }
    Ok(())
}

// One device can disappear between enumeration and activation. Preserve
// results from other devices, including those earlier in the same scan.
fn available_items<I, T, E>(
    items: I,
    mut read: impl FnMut(I::Item) -> std::result::Result<T, E>,
) -> impl Iterator<Item = T>
where
    I: IntoIterator,
{
    items.into_iter().filter_map(move |item| read(item).ok())
}

unsafe fn sessions() -> Result<()> {
    for (pid, system) in session_rows()? {
        println!("{} {}", pid, if system { "system" } else { "app" });
    }
    Ok(())
}
unsafe fn session_rows() -> Result<std::collections::BTreeSet<(u32, bool)>> {
    let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
    let outputs = devices.EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)?;
    let mut rows = std::collections::BTreeSet::new();
    let count = outputs.GetCount()?;
    let mut scanned = false;
    for (_manager, list, size) in available_items(0..count, |i| -> windows::core::Result<_> {
        let manager = outputs
            .Item(i)?
            .Activate::<IAudioSessionManager2>(CLSCTX_ALL, None)?;
        let list = manager.GetSessionEnumerator()?;
        let size = list.GetCount()?;
        Ok((manager, list, size))
    }) {
        scanned = true;
        for row in available_items(0..size, |j| -> windows::core::Result<_> {
            let session = list.GetSession(j)?;
            let detail = session.cast::<IAudioSessionControl2>()?;
            let pid = detail.GetProcessId()?;
            let system = detail.IsSystemSoundsSession() == S_OK;
            Ok((system || session.GetState()? == AudioSessionStateActive).then_some((pid, system)))
        })
        .flatten()
        {
            rows.insert(row);
        }
    }
    if count > 0 && !scanned {
        return Err("no readable output device".into());
    }
    Ok(rows)
}

#[test]
fn session_scan_keeps_devices_before_and_after_disconnect() {
    let rows = available_items(0..4, |index| match index {
        1 | 2 => Err("device removed"),
        _ => Ok(index),
    })
    .collect::<Vec<_>>();
    assert_eq!(rows, [0, 3]);
}

struct Output {
    client: IAudioClient,
    reader: IAudioCaptureClient,
}

impl Drop for Output {
    fn drop(&mut self) {
        unsafe {
            let _ = self.client.Stop();
        }
    }
}

fn endpoint(mic: bool) -> (EDataFlow, u32) {
    if mic {
        (eCapture, AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM)
    } else {
        (
            eRender,
            AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
        )
    }
}
#[test]
fn mic_never_uses_loopback() {
    assert!(endpoint(true).0 == eCapture && endpoint(true).1 & AUDCLNT_STREAMFLAGS_LOOPBACK == 0);
    assert!(endpoint(false).0 == eRender && endpoint(false).1 & AUDCLNT_STREAMFLAGS_LOOPBACK != 0);
}
unsafe fn default_endpoint(
    devices: &IMMDeviceEnumerator,
    mic: bool,
) -> Result<(String, IMMDevice)> {
    let device = devices.GetDefaultAudioEndpoint(endpoint(mic).0, eMultimedia)?;
    let raw = device.GetId()?;
    let id = raw.to_string();
    CoTaskMemFree(Some(raw.0.cast()));
    Ok((id?, device))
}

unsafe fn open_endpoint(device: IMMDevice, start: bool, mic: bool) -> Result<Output> {
    let client = device.Activate::<IAudioClient>(CLSCTX_ALL, None)?;
    // Windows converts each endpoint to the same stereo PCM timeline.
    let format = WAVEFORMATEX {
        wFormatTag: 1,
        nChannels: 2,
        nSamplesPerSec: 44100,
        nAvgBytesPerSec: 176400,
        nBlockAlign: 4,
        wBitsPerSample: 16,
        cbSize: 0,
    };
    client.Initialize(
        AUDCLNT_SHAREMODE_SHARED,
        endpoint(mic).1,
        500000,
        0,
        &format,
        None,
    )?;
    let reader = client.GetService()?;
    if start {
        client.Start()?;
    }
    Ok(Output { client, reader })
}

// A missing or failed endpoint must be dropped even if its old stream is alive.
fn follow<T, D>(
    active: &mut Option<(String, T)>,
    next: Option<(String, D)>,
    open: impl FnOnce(D) -> Option<T>,
) -> bool {
    if active.as_ref().map(|v| &v.0) == next.as_ref().map(|v| &v.0) {
        return false;
    }
    let changed = active.take().is_some();
    if let Some((id, device)) = next {
        *active = open(device).map(|stream| (id, stream));
    }
    changed
}

unsafe fn read_output(reader: &IAudioCaptureClient) -> windows::core::Result<Option<Vec<u8>>> {
    if reader.GetNextPacketSize()? == 0 {
        return Ok(None);
    }
    let (mut data, mut frames, mut flags) = (std::ptr::null_mut(), 0, 0);
    reader.GetBuffer(&mut data, &mut frames, &mut flags, None, None)?;
    let bytes = frames as usize * 4;
    let samples = if data.is_null() || flags & AUDCLNT_BUFFERFLAGS_SILENT.0 as u32 != 0 {
        vec![0; bytes]
    } else {
        std::slice::from_raw_parts(data, bytes).to_vec()
    };
    reader.ReleaseBuffer(frames)?;
    Ok(Some(samples))
}

unsafe fn system_output(probe: bool, mic: bool) -> Result<()> {
    let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
    if probe {
        let _prepared = open_endpoint(default_endpoint(&devices, mic)?.1, false, mic)?;
        return Ok(());
    }
    let done = start_signal()?;
    let mut output = std::io::stdout().lock();
    if follow_endpoint(
        devices,
        mic,
        || done.try_recv().is_ok(),
        |packet| {
            output.write_all(packet)?;
            output.flush()
        },
    )? {
        eprintln!(
            "{}",
            if mic {
                "input-changed"
            } else {
                "output-changed"
            }
        );
    }
    Ok(())
}
unsafe fn follow_endpoint(
    devices: IMMDeviceEnumerator,
    mic: bool,
    stop: impl Fn() -> bool,
    mut write: impl FnMut(&[u8]) -> std::io::Result<()>,
) -> Result<bool> {
    use std::time::Instant;
    let mut active = None;
    let mut next = Instant::now();
    let mut changed = false;
    while !stop() {
        if Instant::now() >= next {
            changed |= follow(&mut active, default_endpoint(&devices, mic).ok(), |d| {
                open_endpoint(d, true, mic).ok()
            });
            changed |= active.is_none();
            next = Instant::now() + Duration::from_millis(200);
        }
        if let Some((_, stream)) = &active {
            match read_output(&stream.reader) {
                Ok(Some(packet)) => {
                    write(&packet)?;
                    continue;
                }
                Ok(None) => (),
                Err(_) => {
                    active = None;
                    changed = true;
                }
            }
        }
        thread::sleep(Duration::from_millis(if active.is_some() { 4 } else { 25 }));
    }
    if active.is_none() {
        return Err("output unavailable".into());
    }
    Ok(changed)
}

#[test]
fn follow_live_output_and_retry_without_restarting_same_device() {
    let mut state = Some(("speaker".to_owned(), 1));
    let target = |id: &str, n| Some((id.to_owned(), n));
    assert!(!follow(&mut state, target("speaker", 2), |_| panic!()));
    assert!(follow(&mut state, target("headset", 3), Some));
    assert_eq!(state.as_ref().unwrap().1, 3);
    assert!(follow(&mut state, None, Some));
    assert!(state.is_none());
    follow(&mut state, target("speaker", 4), |_| None);
    assert!(state.is_none());
    follow(&mut state, target("speaker", 5), Some);
    assert_eq!(state.unwrap().1, 5);
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let test = match args.next().as_deref() {
        Some("--quick") => {
            let code = recorder::quick()?;
            std::process::exit(code)
        }
        Some("--synthetic-check") => return recorder::synthetic(),
        Some("--synthetic-tray") => {
            let code = recorder::synthetic_tray()?;
            std::process::exit(code)
        }
        Some("--probe-self") => true,
        Some(mode @ ("--follow-output" | "--probe-output" | "--follow-mic" | "--probe-mic")) => unsafe {
            CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
            let result = system_output(mode.starts_with("--probe-"), mode.ends_with("-mic"));
            CoUninitialize();
            return result;
        },
        Some("--sessions") => unsafe {
            CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
            let result = sessions();
            CoUninitialize();
            return result;
        },
        Some("--stream") => false,
        _ => return Err("expected --probe-self or --stream".into()),
    };
    let (pid, born) = if test {
        let mut t = [FILETIME::default(); 4];
        let [a, b, c, d] = &mut t;
        unsafe {
            GetProcessTimes(GetCurrentProcess(), a, b, c, d)?;
        }
        (
            std::process::id(),
            ((a.dwHighDateTime as u64) << 32) | a.dwLowDateTime as u64,
        )
    } else {
        (
            args.next().ok_or("pid")?.parse()?,
            args.next().ok_or("creation time")?.parse()?,
        )
    };
    unsafe {
        CoInitializeEx(None, COINIT_MULTITHREADED).ok()?;
        let result = capture(pid, born, test);
        CoUninitialize();
        result
    }
}
