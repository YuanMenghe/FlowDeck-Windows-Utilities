//! Quick recording. The tray owns the stop pipe. No network, scripting host or audio
//! device is involved in --synthetic-check.
use super::*;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, File, OpenOptions},
    io::{self, Seek, SeekFrom},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::Instant,
};
use windows::{
    core::{PCWSTR, PWSTR},
    Win32::{
        Storage::FileSystem::GetDiskFreeSpaceExW,
        System::{Diagnostics::ToolHelp::*, SystemInformation::GetLocalTime},
    },
};
const RATE: u64 = 44100;
const TOTAL: &str = "系统输出（含提示音和应用）";
const MIC: &str = "麦克风";
const REPORT: &str = "录音说明.txt";
const MARK: &str = ".flowdeck-live-v1";
const CAP: u64 = 3 * 3600 * RATE;
const RESERVE: u64 = 256 * 1024 * 1024;
// An app joining late must not allocate hours of zero samples on NTFS.
fn sparse(file: &File) {
    use std::os::windows::io::AsRawHandle;
    #[link(name = "kernel32")]
    extern "system" {
        fn DeviceIoControl(
            h: *mut std::ffi::c_void,
            code: u32,
            input: *const u8,
            il: u32,
            output: *mut u8,
            ol: u32,
            written: *mut u32,
            overlap: *mut std::ffi::c_void,
        ) -> i32;
    }
    // Unsupported filesystems still get an ordinary WAV.
    unsafe {
        DeviceIoControl(
            file.as_raw_handle(),
            0x900c4,
            std::ptr::null(),
            0,
            std::ptr::null_mut(),
            0,
            &mut 0,
            std::ptr::null_mut(),
        );
    }
}
fn publish_new(from: &Path, to: &Path) -> io::Result<()> {
    use windows::Win32::Storage::FileSystem::MoveFileW;
    let name = |p: &Path| {
        p.as_os_str()
            .encode_wide()
            .chain(Some(0))
            .collect::<Vec<_>>()
    };
    let (a, b) = (name(from), name(to));
    unsafe { MoveFileW(PCWSTR(a.as_ptr()), PCWSTR(b.as_ptr()))? }
    Ok(())
}
fn frames(d: Duration) -> u64 {
    ((d.as_nanos() * u128::from(RATE)) / 1_000_000_000).min(u128::from(CAP)) as u64
}
fn header(n: u64) -> [u8; 44] {
    let mut h = *b"RIFF____WAVEfmt \x10\0\0\0\x01\0\x02\0________\x04\0\x10\0data____";
    let bytes = (n * 4) as u32;
    for (i, v) in [
        (4, bytes + 36),
        (24, RATE as u32),
        (28, RATE as u32 * 4),
        (40, bytes),
    ] {
        h[i..i + 4].copy_from_slice(&v.to_le_bytes());
    }
    h
}
struct Wave {
    file: File,
    path: PathBuf,
    n: u64,
    received: u64,
    heard: bool,
    last: u64,
}
impl Wave {
    fn create(dir: &Path, name: &str) -> io::Result<Self> {
        let path = dir.join(format!("{name}.wav"));
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .share_mode(1)
            .open(&path)?;
        sparse(&file);
        file.write_all(&header(0))?;
        Ok(Self {
            file,
            path,
            n: 0,
            received: 0,
            heard: false,
            last: 0,
        })
    }
    fn checkpoint(&mut self) -> io::Result<()> {
        self.file.seek(SeekFrom::Start(0))?;
        self.file.write_all(&header(self.n))?;
        self.file.seek(SeekFrom::Start(44 + 4 * self.n))?;
        self.last = self.n;
        Ok(())
    }
    fn pad(&mut self, to: u64) -> io::Result<()> {
        if to > self.n {
            self.file.set_len(44 + 4 * to)?;
            self.file.seek(SeekFrom::End(0))?;
            self.n = to;
        }
        Ok(())
    }
    fn packet(&mut self, data: &[u8], at: u64) -> io::Result<()> {
        if data.len() % 4 != 0 {
            return Err(io::Error::other("unaligned PCM"));
        }
        let start = at.min(CAP).saturating_sub(data.len() as u64 / 4);
        if self.n == 0 || start > self.n + RATE / 12 {
            self.pad(start)?
        }
        let size = data.len().min(((CAP - self.n) * 4) as usize);
        let slice = &data[..size];
        self.file.write_all(slice)?;
        self.heard |= slice
            .chunks_exact(2)
            .any(|s| i16::from_le_bytes([s[0], s[1]]).unsigned_abs() > 1);
        self.n += size as u64 / 4;
        self.received += size as u64 / 4;
        if self.n - self.last >= RATE {
            self.checkpoint()?
        }
        Ok(())
    }
    fn finish(&mut self, end: u64) -> io::Result<()> {
        self.pad(end)?;
        self.file.set_len(44 + 4 * end)?;
        self.n = end;
        self.checkpoint()?;
        self.file.sync_data()
    }
}
fn directory() -> Result<PathBuf> {
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        if let Ok(p) = fs::read_to_string(PathBuf::from(local).join("FlowDeck/audio-directory.txt"))
        {
            let path = PathBuf::from(p.trim());
            if path.is_absolute() {
                return Ok(path);
            }
        }
    }
    Ok(
        PathBuf::from(std::env::var_os("USERPROFILE").ok_or("missing profile")?)
            .join("Documents/会议录音"),
    )
}
fn free(dir: &Path) -> io::Result<u64> {
    let path: Vec<_> = dir.as_os_str().encode_wide().chain(Some(0)).collect();
    let mut bytes = 0;
    unsafe {
        GetDiskFreeSpaceExW(PCWSTR(path.as_ptr()), Some(&mut bytes), None, None)?;
    }
    Ok(bytes)
}
fn session(dir: &Path) -> io::Result<(PathBuf, File)> {
    let t = unsafe { GetLocalTime() };
    let salt = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .subsec_nanos()
        ^ std::process::id();
    for i in 0..32 {
        let p = dir.join(format!(
            "{:04}{:02}{:02}-{:02}{:02}{:02}-{:08x}",
            t.wYear,
            t.wMonth,
            t.wDay,
            t.wHour,
            t.wMinute,
            t.wSecond,
            salt.wrapping_add(i)
        ));
        match fs::create_dir(&p) {
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            r => r?,
        }
        let mut lock = OpenOptions::new()
            .create_new(true)
            .write(true)
            .share_mode(0)
            .open(p.join(MARK))?;
        lock.write_all(b"FlowDeck PCM16 44100 2\n")?;
        lock.sync_data()?;
        return Ok((p, lock));
    }
    Err(io::Error::other("session name collision"))
}
fn plain(p: &Path, dir: bool) -> bool {
    p.symlink_metadata().is_ok_and(|m| {
        m.file_attributes() & 0x400 == 0 && if dir { m.is_dir() } else { m.is_file() }
    })
}
// Repair only files listed by this session. Never scan arbitrary WAVs or
// modify originals. An active writer owns the marker exclusively.
fn recover(dir: &Path) -> io::Result<bool> {
    let marker = dir.join(MARK);
    if !plain(dir, true) || !plain(&marker, false) {
        return Ok(false);
    }
    let lock = OpenOptions::new().read(true).share_mode(0).open(&marker)?;
    let mut index = String::new();
    (&lock).take(65536).read_to_string(&mut index)?;
    let mut rows = index.lines();
    if rows.next() != Some("FlowDeck PCM16 44100 2") {
        return Ok(false);
    }
    let mut found = false;
    for name in rows {
        if name.contains(['\\', '/', ':']) || !name.ends_with(".wav") || name.len() > 240 {
            continue;
        }
        let p = dir.join(name);
        if !plain(&p, false) {
            continue;
        }
        let mut file = OpenOptions::new()
            .read(true)
            .custom_flags(0x00200000)
            .open(&p)?;
        let size = file.metadata()?.len();
        if !(48..=44 + 4 * CAP).contains(&size) {
            continue;
        }
        let n = (size - 44) / 4;
        let mut h = [0; 44];
        file.read_exact(&mut h)?;
        let expect = header(n);
        if h[..4] != expect[..4] || h[8..40] != expect[8..40] {
            continue;
        }
        if h != expect || size % 4 != 0 {
            let mut out = File::create_new(dir.join(format!("恢复-{name}")))?;
            out.write_all(&expect)?;
            if io::copy(&mut file.take(n * 4), &mut out)? != n * 4 {
                return Err(io::ErrorKind::UnexpectedEof.into());
            }
            out.sync_data()?;
        }
        found = true;
    }
    drop(lock);
    if found {
        publish_new(&marker, &dir.join(".flowdeck-recovered"))?;
    }
    Ok(found)
}
fn recover_previous(dir: &Path) -> bool {
    let Ok(entries) = fs::read_dir(dir) else {
        return false;
    };
    let mut found = false;
    for entry in entries.flatten() {
        let name = entry.file_name();
        let s = name.to_string_lossy();
        if s.len() == 24
            && s.as_bytes().get(8) == Some(&b'-')
            && s.as_bytes().get(15) == Some(&b'-')
        {
            found |= recover(&entry.path()).unwrap_or(false);
        }
    }
    found
}
fn register(lock: &mut File, w: &Wave) -> io::Result<()> {
    writeln!(lock, "{}", w.path.file_name().unwrap().to_string_lossy())?;
    lock.sync_data()
}
fn encoder() -> Option<PathBuf> {
    let local = std::env::current_exe().ok()?.with_file_name("ffmpeg.exe");
    if local.is_file() {
        return Some(local);
    }
    std::env::split_paths(&std::env::var_os("PATH")?)
        .filter(|p| p.is_absolute() && !p.to_string_lossy().starts_with(r"\\"))
        .map(|p| p.join("ffmpeg.exe"))
        .find(|p| p.is_file())
}
fn mux(exe: &Path, paths: &[PathBuf], dest: &Path) -> io::Result<()> {
    let mut cmd = Command::new(exe);
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(0x08000000)
        .args(["-v", "error", "-xerror", "-nostdin", "-n"]);
    let mut streams = Vec::new();
    for (i, p) in paths.iter().enumerate() {
        cmd.arg("-i").arg(p);
        streams.push((
            format!("{i}:a:0"),
            p.file_stem().unwrap().to_string_lossy().into_owned(),
        ));
    }
    if streams.len() > 1 && streams[0].1 == TOTAL && streams[1].1 == MIC {
        cmd.args(["-filter_complex","[1:a:0]highpass=f=80,agate=threshold=0.008:range=0.32:ratio=2:attack=3:release=220:knee=3[voice];[0:a:0][voice]amix=inputs=2:duration=longest:weights='1 2':normalize=0,alimiter=limit=0.95:level=0:latency=1[mix]"]);
        streams.insert(0, ("[mix]".into(), "会议混音（系统输出 + 麦克风）".into()));
    }
    for (i, (source, label)) in streams.iter().enumerate() {
        cmd.args([
            "-map",
            source,
            &format!("-metadata:s:a:{i}"),
            &format!("title={label}"),
            &format!("-disposition:a:{i}"),
            if i == 0 { "default" } else { "0" },
        ]);
    }
    let mut child = cmd
        .args(["-c:a", "flac", "-compression_level", "3"])
        .arg(dest)
        .spawn()?;
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait()? {
            if status.success() && dest.metadata()?.len() > 64 {
                File::options().write(true).open(dest)?.sync_all()?;
                return Ok(());
            }
            return Err(io::Error::other("encoding failed"));
        }
        if start.elapsed() > Duration::from_secs(600) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(io::ErrorKind::TimedOut.into());
        }
        thread::sleep(Duration::from_millis(80))
    }
}

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct App {
    pid: u32,
    born: u64,
    image: String,
}
fn identify(pid: u32) -> Result<App> {
    unsafe {
        let process = Process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid)?);
        let mut times = [FILETIME::default(); 4];
        let [a, b, c, d] = &mut times;
        GetProcessTimes(process.0, a, b, c, d)?;
        let mut buf = vec![0; 32768];
        let mut len = buf.len() as u32;
        QueryFullProcessImageNameW(
            process.0,
            PROCESS_NAME_FORMAT(0),
            PWSTR(buf.as_mut_ptr()),
            &mut len,
        )?;
        Ok(App {
            pid,
            born: ((a.dwHighDateTime as u64) << 32) | a.dwLowDateTime as u64,
            image: String::from_utf16_lossy(&buf[..len as usize]).to_lowercase(),
        })
    }
}
fn parents() -> Result<BTreeMap<u32, u32>> {
    unsafe {
        let snap = Process(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)?);
        let mut item = PROCESSENTRY32W {
            dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
            ..Default::default()
        };
        Process32FirstW(snap.0, &mut item)?;
        let mut tree = BTreeMap::new();
        loop {
            tree.insert(item.th32ProcessID, item.th32ParentProcessID);
            if Process32NextW(snap.0, &mut item).is_err() {
                break;
            }
        }
        Ok(tree)
    }
}
fn apps() -> Result<(BTreeSet<App>, bool)> {
    let rows = unsafe { session_rows()? };
    let tree = parents().unwrap_or_default();
    let mut roots = BTreeSet::new();
    let mut unavailable = false;
    for (pid, system) in rows {
        if system || pid == 0 {
            continue;
        }
        let Ok(mut app) = identify(pid) else {
            unavailable = true;
            continue;
        };
        let mut seen = BTreeSet::new();
        while seen.insert(app.pid) {
            let Some(&p) = tree.get(&app.pid) else { break };
            let Ok(parent) = identify(p) else { break };
            if parent.born > app.born || parent.image != app.image {
                break;
            }
            app = parent;
        }
        roots.insert(app);
    }
    Ok((roots, unavailable))
}
struct Apartment;
impl Apartment {
    fn enter() -> Result<Self> {
        unsafe { CoInitializeEx(None, COINIT_MULTITHREADED).ok()? }
        Ok(Self)
    }
}
impl Drop for Apartment {
    fn drop(&mut self) {
        unsafe { CoUninitialize() }
    }
}
type Flag = Arc<AtomicBool>;
fn observer(stop: Flag) -> mpsc::Receiver<(BTreeSet<App>, bool)> {
    let (tx, rx) = mpsc::sync_channel(1);
    thread::spawn(move || {
        let Ok(_com) = Apartment::enter() else { return };
        while !stop.load(Ordering::Relaxed) {
            if tx
                .send(apps().unwrap_or_else(|_| (BTreeSet::new(), true)))
                .is_err()
            {
                break;
            }
            thread::sleep(Duration::from_millis(600));
        }
    });
    rx
}
enum Source {
    System,
    Mic,
    Application(App),
}
impl Source {
    fn title(&self, serial: usize) -> String {
        match self {
            Self::System => TOTAL.into(),
            Self::Mic => MIC.into(),
            Self::Application(app) => {
                let stem = Path::new(&app.image)
                    .file_stem()
                    .unwrap_or_default()
                    .to_string_lossy();
                let safe: String = stem
                    .chars()
                    .filter(|x| x.is_alphanumeric() || " -_.".contains(*x))
                    .take(48)
                    .collect();
                format!("{serial:02}-{safe}-{}", app.pid)
            }
        }
    }
    fn collect(&self, w: &mut Wave, start: Instant, stop: &AtomicBool) -> Result<bool> {
        let _com = Apartment::enter()?;
        let stopped = || stop.load(Ordering::Acquire);
        let write = |data: &[u8]| w.packet(data, frames(start.elapsed()));
        unsafe {
            match self {
                Self::Application(app) => {
                    let stream = process_stream(app.pid, app.born)?;
                    pump(stream, stopped, write)?;
                    Ok(false)
                }
                _ => follow_endpoint(
                    CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?,
                    matches!(self, Self::Mic),
                    stopped,
                    write,
                ),
            }
        }
    }
}
struct Task {
    app: Option<App>,
    worker: thread::JoinHandle<(Wave, bool)>,
}
struct Batch {
    dir: PathBuf,
    lock: File,
    start: Instant,
    stop: Flag,
    tasks: Vec<Task>,
    completed: Vec<Wave>,
    notes: BTreeSet<String>,
    serial: usize,
}
impl Batch {
    fn create(root: &Path) -> Result<Self> {
        fs::create_dir_all(root)?;
        if free(root)? < RESERVE {
            return Err("insufficient disk space".into());
        }
        let (dir, lock) = session(root)?;
        Ok(Self {
            dir,
            lock,
            start: Instant::now(),
            stop: Arc::default(),
            tasks: vec![],
            completed: vec![],
            notes: BTreeSet::new(),
            serial: 0,
        })
    }
    fn launch(&mut self, source: Source) -> io::Result<()> {
        let title = source.title(self.serial);
        let app = if let Source::Application(a) = &source {
            Some(a.clone())
        } else {
            None
        };
        let mut w = Wave::create(&self.dir, &title)?;
        register(&mut self.lock, &w)?;
        let start = self.start;
        let stop = self.stop.clone();
        let worker = thread::Builder::new().spawn(move || {
            let changed = source.collect(&mut w, start, &stop).unwrap_or(true);
            (w, changed)
        })?;
        self.tasks.push(Task { app, worker });
        Ok(())
    }
    fn reap(&mut self) {
        let mut i = 0;
        while i < self.tasks.len() {
            if !self.tasks[i].worker.is_finished() {
                i += 1;
                continue;
            }
            let task = self.tasks.remove(i);
            match task.worker.join() {
                Ok((mut w, changed)) => {
                    if changed {
                        self.notes.insert(format!(
                            "{} 设备切换、应用退出或音源中断，请检查分轨。",
                            title(&w.path)
                        ));
                    }
                    if w.checkpoint().is_err() {
                        self.notes.insert("写入中断，请检查磁盘空间。".into());
                    }
                    self.completed.push(w)
                }
                Err(_) => {
                    self.notes
                        .insert("部分录音线程异常退出，已保留现场。".into());
                }
            }
        }
    }
    fn run(mut self, commands: mpsc::Receiver<()>) -> Result<i32> {
        self.launch(Source::System)?;
        if self.launch(Source::Mic).is_err() {
            self.notes.insert("麦克风无法启动。".into());
        }
        let scans = observer(self.stop.clone());
        let mut attempts = BTreeMap::new();
        let mut space = Instant::now();
        let prior = self.dir.parent().unwrap().to_owned();
        let repair = thread::spawn(move || recover_previous(&prior));
        loop {
            if !matches!(
                commands.recv_timeout(Duration::from_millis(40)),
                Err(mpsc::RecvTimeoutError::Timeout)
            ) {
                break;
            }
            if frames(self.start.elapsed()) >= CAP {
                self.notes.insert("已达到三小时录音时限。".into());
                break;
            }
            if Instant::now() >= space {
                if free(&self.dir).unwrap_or(0) < RESERVE {
                    self.notes.insert("可用空间不足，已提前保存。".into());
                    break;
                }
                space = Instant::now() + Duration::from_secs(1);
            }
            self.reap();
            if let Ok((apps, missing)) = scans.try_recv() {
                if missing {
                    self.notes
                        .insert("部分软件音源不可读，请查看系统总轨。".into());
                }
                for app in apps {
                    if self.tasks.iter().any(|t| t.app.as_ref() == Some(&app)) {
                        continue;
                    }
                    if self.tasks.iter().filter(|t| t.app.is_some()).count() >= 16
                        || self.serial >= 64
                    {
                        self.notes
                            .insert("超过分轨数量上限，其他软件请查看总轨。".into());
                        break;
                    }
                    let n = attempts.entry(app.clone()).or_insert(0);
                    if *n >= 3 {
                        continue;
                    }
                    *n += 1;
                    self.serial += 1;
                    if self.launch(Source::Application(app)).is_err() {
                        self.notes.insert("无法建立部分软件分轨。".into());
                    }
                }
            }
        }
        self.stop.store(true, Ordering::Release);
        let end = frames(self.start.elapsed());
        let deadline = Instant::now() + Duration::from_secs(10);
        while !self.tasks.is_empty() && Instant::now() < deadline {
            self.reap();
            thread::sleep(Duration::from_millis(10))
        }
        if !self.tasks.is_empty() {
            self.notes.insert("部分音源停止超时，保留临时文件。".into());
        }
        if repair.is_finished() && repair.join().unwrap_or(false) {
            self.notes
                .insert("已检查之前中断的录音，请查看原日期目录。".into());
        }
        let name = title(&self.dir);
        let status = self.publish(end, encoder().as_deref())?;
        let _ = writeln!(io::stdout(), "{name}");
        Ok(status)
    }
    fn publish(self, end: u64, encoder: Option<&Path>) -> Result<i32> {
        let Self {
            dir,
            lock,
            completed,
            mut notes,
            tasks,
            ..
        } = self;
        let mut paths = vec![];
        let mut report = String::from("\u{feff}音轨检查（有效信号不等同于人声清晰）\r\n");
        let mut incomplete = !tasks.is_empty();
        let mut received = false;
        for mut w in completed {
            let name = title(&w.path);
            if w.received == 0 && name != TOTAL {
                notes.insert(format!("{name} 未收到音频数据。"));
                if w.n == 0 {
                    let path = w.path.clone();
                    drop(w);
                    let _ = fs::remove_file(path);
                }
                continue;
            }
            if w.finish(end).is_err() {
                notes.insert(format!("{name} 写入失败，已保留原始数据。"));
                incomplete = true;
                continue;
            }
            received |= w.received > 0;
            if name == MIC && !w.heard {
                notes.insert("麦克风未检测到有效声音，请检查静音和默认输入。".into());
            }
            report.push_str(&format!(
                "{name}    收到 {:.2} 秒    {}\r\n",
                w.received as f64 / RATE as f64,
                if w.heard { "有信号" } else { "静音" }
            ));
            paths.push(w.path);
        }
        paths.sort_by_key(|p| match title(p).as_str() {
            TOTAL => 0,
            MIC => 1,
            _ => 2,
        });
        report.push_str("\r\n默认播放系统和麦克风的混音。单独编辑分轨时请静音混音轨。父进程可能包含子进程声音，新应用开头可能只出现在系统轨。\r\n");
        for note in &notes {
            report.push_str(note);
            report.push_str("\r\n");
        }
        let mut info = File::create_new(dir.join(REPORT))?;
        info.write_all(report.as_bytes())?;
        info.sync_all()?;
        drop(info);
        drop(lock);
        if !received || end == 0 {
            return Err("no audio packets".into());
        }
        if incomplete {
            return Ok(2);
        }
        fs::remove_file(dir.join(MARK))?;
        let Some(exe) = encoder else { return Ok(3) };
        let pending = dir.join("recording.mka");
        let final_path = dir
            .parent()
            .unwrap()
            .join(format!("录音-{}.mka", title(&dir)));
        if mux(exe, &paths, &pending).is_err() || publish_new(&pending, &final_path).is_err() {
            return Ok(3);
        }
        if notes.is_empty() {
            let _ = fs::remove_file(dir.join(REPORT));
        } else {
            let _ = publish_new(&dir.join(REPORT), &final_path.with_extension("txt"));
        }
        for p in paths {
            let _ = fs::remove_file(p);
        }
        let _ = fs::remove_dir(dir);
        Ok(if notes.is_empty() { 0 } else { 2 })
    }
}
fn title(p: &Path) -> String {
    p.file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}
pub(super) fn quick() -> Result<i32> {
    let commands = start_signal()?;
    let batch = Batch::create(&directory()?)?;
    batch.run(commands)
}

// Test entry point intentionally cannot open any devices. It only generates
// known samples under an exclusive temporary directory.
pub(super) fn synthetic_tray() -> Result<i32> {
    let commands = start_signal()?;
    let cwd = std::env::current_dir()?;
    if std::env::var_os("LOCALAPPDATA").map(PathBuf::from).as_ref() != Some(&cwd)
        || !cwd.join("native-test.marker").is_file()
    {
        return Err("requires isolated fixture".into());
    }
    let mut batch = Batch::create(&cwd.join("FlowDeck/Recordings"))?;
    let name = title(&batch.dir);
    for n in [TOTAL, MIC] {
        let mut w = Wave::create(&batch.dir, n)?;
        register(&mut batch.lock, &w)?;
        w.packet(&[0; 400], 100)?;
        batch.completed.push(w)
    }
    File::create_new("ready")?;
    commands.recv_timeout(Duration::from_secs(8))?;
    let end = frames(batch.start.elapsed());
    let code = batch.publish(end, None)?;
    writeln!(io::stdout(), "{name}")?;
    Ok(code)
}
pub(super) fn synthetic() -> Result<()> {
    let root = std::env::temp_dir().join(format!(
        "FlowDeck-probe-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_nanos()
    ));
    fs::create_dir(&root)?;
    let check = fixture(&root);
    let _ = fs::remove_dir_all(&root);
    check
}
fn fixture(root: &Path) -> Result<()> {
    let mut batch = Batch::create(root)?;
    for (name, at) in [(TOTAL, RATE / 4), (MIC, RATE / 2), ("01-App", RATE)] {
        let mut w = Wave::create(&batch.dir, name)?;
        register(&mut batch.lock, &w)?;
        w.packet(&[0x33; 400], at)?;
        batch.completed.push(w);
    }
    let dir = batch.dir.clone();
    if recover(&dir).unwrap_or(false) {
        return Err("active recording touched".into());
    }
    if batch.publish(RATE, None)? != 3 {
        return Err("missing fallback".into());
    }
    for (name, at) in [(TOTAL, RATE / 4), (MIC, RATE / 2), ("01-App", RATE)] {
        let data = fs::read(dir.join(format!("{name}.wav")))?;
        let i = 44 + 4 * at as usize;
        if data.len() != 44 + 4 * RATE as usize
            || data[..44] != header(RATE)
            || data[i - 400..i] != [0x33; 400]
            || data[44..i - 400]
                .iter()
                .chain(data[i..].iter())
                .any(|b| *b != 0)
        {
            return Err("misaligned tracks".into());
        }
    }
    let mut batch = Batch::create(root)?;
    let mut w = Wave::create(&batch.dir, MIC)?;
    register(&mut batch.lock, &w)?;
    w.packet(&[9; 400], 100)?;
    let dir = batch.dir.clone();
    drop(w);
    drop(batch);
    if !recover(&dir)?
        || fs::read(dir.join("恢复-麦克风.wav"))?[..44] != header(100)
        || fs::read(dir.join("麦克风.wav"))?[..44] != header(0)
    {
        return Err("recovery failed".into());
    }
    println!("PASS native PCM, aligned WAV, live lock and crash recovery");
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    #[ignore = "requires ffmpeg and ffprobe on PATH; synthetic PCM only"]
    fn multitrack() {
        let base = std::env::temp_dir().join(format!(
            "fd-mux-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir(&base).unwrap();
        let mut batch = Batch::create(&base).unwrap();
        let output = base.join(format!("录音-{}.mka", title(&batch.dir)));
        for (i, name) in [MIC, TOTAL, "01-App"].iter().enumerate() {
            let mut w = Wave::create(&batch.dir, name).unwrap();
            register(&mut batch.lock, &w).unwrap();
            w.packet(&vec![i as u8 + 2; RATE as usize * 4], RATE)
                .unwrap();
            batch.completed.push(w);
        }
        assert_eq!(batch.publish(RATE, Some(&encoder().unwrap())).unwrap(), 0);
        let probe = Command::new("ffprobe.exe")
            .args([
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name:stream_disposition=default:stream_tags=title:format=duration",
            ])
            .arg(&output)
            .output()
            .unwrap();
        assert!(probe.status.success());
        let data = String::from_utf8(probe.stdout).unwrap();
        println!("{data}");
        assert_eq!(data.matches("codec_name=flac").count(), 4);
        assert_eq!(data.matches("default=1").count(), 1);
        assert!(
            data.contains("会议混音") && data.contains("01-App") && data.contains("duration=1.00")
        );
        let mut fallback = Batch::create(&base).unwrap();
        let mut w = Wave::create(&fallback.dir, MIC).unwrap();
        w.packet(&[3; 400], 100).unwrap();
        let path = w.path.clone();
        fallback.completed.push(w);
        assert_eq!(
            fallback
                .publish(100, Some(&base.join("missing.exe")))
                .unwrap(),
            3
        );
        assert_eq!(fs::read(path).unwrap()[44..], [3; 400]);
        fs::remove_dir_all(base).unwrap();
    }
    #[test]
    fn synthetic_capture() {
        synthetic().unwrap()
    }
    #[test]
    fn limit_and_gap() {
        assert_eq!(frames(Duration::from_secs(4 * 3600)), CAP);
        assert_eq!(header(CAP).len(), 44);
        assert_eq!(
            u32::from_le_bytes(header(CAP)[40..].try_into().unwrap()),
            1905120000
        );
    }
}
