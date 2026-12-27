//! Policy is committed with the index so a failed setting change never takes effect later.
use super::*;
use std::time::{SystemTime, UNIX_EPOCH};

pub const COUNTS: [usize; 3] = [50, 100, RECENT];
pub const SIZES: [usize; 4] = [0, 128, 512, 1024];
pub const AGES: [usize; 5] = [0, 1, 7, 30, 90];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    pub count: usize,
    pub mib: usize,
    pub days: usize,
}
impl Default for Limits {
    fn default() -> Self {
        Self {
            count: RECENT,
            mib: 0,
            days: 0,
        }
    }
}
impl Limits {
    fn check(self) -> io::Result<Self> {
        if COUNTS.contains(&self.count) && SIZES.contains(&self.mib) && AGES.contains(&self.days) {
            Ok(self)
        } else {
            Err(invalid())
        }
    }
    pub(super) fn decode(r: &mut &[u8]) -> io::Result<Self> {
        let mut number = || take(r).map(u16::from_le_bytes).map(usize::from);
        Self {
            count: number()?,
            mib: number()?,
            days: number()?,
        }
        .check()
    }
    pub(super) fn encode(self, bytes: &mut Vec<u8>) -> io::Result<()> {
        self.check()?;
        for n in [self.count, self.mib, self.days] {
            bytes.extend((n as u16).to_le_bytes());
        }
        Ok(())
    }
}
pub(super) fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

impl Store {
    fn prune(&self, entries: &mut Vec<Entry>, limits: Limits, time: u64) -> io::Result<Vec<u64>> {
        limits.check()?;
        let mut removed = Vec::new();
        let mut used = 0u64;
        let mut count = 0;
        let mut full = false;
        for e in entries.iter_mut().filter(|e| !e.pinned) {
            // Legacy records have no trustworthy last-copy time. Start their clock on opt-in.
            if limits.days != 0 && (self.limits.days == 0 || e.saved_at == 0) {
                e.saved_at = time;
            }
            if limits.days != 0 && time.saturating_sub(e.saved_at) >= limits.days as u64 * 86400 {
                removed.push(e.id);
                continue;
            }
            count += 1;
            if limits.mib != 0 && !full {
                if e.disk == 0 {
                    e.disk = fs::metadata(item(&self.dir, e.id))?.len();
                }
                used = used.saturating_add(e.disk);
                full = used > (limits.mib as u64) << 20;
            }
            if full || count > limits.count {
                removed.push(e.id);
            }
        }
        if !removed.is_empty() {
            entries.retain(|e| !removed.contains(&e.id));
        }
        Ok(removed)
    }
    pub fn preview_limits(&self, limits: Limits) -> io::Result<Vec<u64>> {
        self.prune(&mut self.entries.clone(), limits, now())
    }
    pub fn set_limits(&mut self, limits: Limits, expected: &[u64]) -> io::Result<()> {
        let mut entries = self.entries.clone();
        let removed = self.prune(&mut entries, limits, now())?;
        if removed != expected {
            return Err(invalid());
        }
        let previous = std::mem::replace(&mut self.limits, limits);
        if let Err(err) = self.commit(entries, self.next) {
            self.limits = previous;
            return Err(err);
        }
        self.cleanup(removed);
        Ok(())
    }
    pub fn expire(&mut self) -> io::Result<()> {
        if self.limits.days == 0 {
            return Ok(());
        }
        let expired = self.preview_limits(self.limits)?;
        if !expired.is_empty() {
            self.set_limits(self.limits, &expired)?;
        }
        Ok(())
    }
    pub(super) fn cleanup(&mut self, removed: Vec<u64>) {
        self.trimmed = removed.len();
        for id in removed {
            let _ = fs::remove_file(item(&self.dir, id));
        }
    }
    pub(super) fn promote(
        &mut self,
        mut entries: Vec<Entry>,
        mut e: Entry,
        next: u64,
    ) -> io::Result<()> {
        let pins = entries.partition_point(|e| e.pinned);
        let time = now();
        e.saved_at = time;
        let first = e.id;
        entries.insert(if e.pinned { 0 } else { pins }, e);
        let removed = self.prune(&mut entries, self.limits, time)?;
        if removed.contains(&first) {
            return Err(invalid());
        }
        self.commit(entries, next)?;
        self.cleanup(removed);
        Ok(())
    }
    pub(super) fn fits(&self, entries: &mut Vec<Entry>) -> io::Result<bool> {
        Ok(self.prune(entries, self.limits, now())?.is_empty())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!(
            "flowdeck-limits-{name}-{}-{}",
            std::process::id(),
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ))
    }
    #[test]
    fn limit_changes_and_import() -> io::Result<()> {
        let dir = sample("count");
        let mut db = Store::open(dir.clone())?;
        db.insert(Content::Image {
            width: 2,
            height: 2,
            bgra: vec![1; 16],
        })?;
        let pin = db.entries[0].id;
        db.toggle(pin)?;
        for i in 0..54 {
            db.insert(Content::Text(format!("行{i}")))?;
        }
        let mut backup = Vec::new();
        export_stream(&db, 3, &mut backup)?;
        assert_eq!(&decrypt(&dir.join(INDEX), 1 << 20)?.bytes()[..4], b"FDH1");
        drop(db);
        let mut db = Store::open(dir.clone())?;
        let small = Limits {
            count: 50,
            mib: 128,
            days: 7,
        };
        let doomed = db.preview_limits(small)?;
        assert_eq!(doomed.len(), 4);
        assert!(db.set_limits(small, &[]).is_err());
        assert_eq!(db.limits, Limits::default());
        assert_eq!(db.entries.len(), 55);
        db.set_limits(small, &doomed)?;
        assert_eq!(db.trimmed, 4);
        assert!(doomed.iter().all(|id| !item(&dir, *id).exists()));
        assert!(db.entries[1..].iter().all(|e| e.saved_at > 0 && e.disk > 0));
        db.insert(Content::Text("新条目".into()))?;
        assert_eq!(db.trimmed, 1);
        drop(db);
        let mut db = Store::open(dir.clone())?;
        assert_eq!(db.limits, small);
        assert_eq!(db.entries.len(), 51);
        assert_eq!(db.entries[0].id, pin);
        assert_eq!(db.read(db.entries[50].id)?, Content::Text("行5".into()));
        db.clear_history(true)?;
        assert!(restore_stream(&mut db, backup.as_slice()).is_err());
        assert!(db.entries.is_empty());
        db.set_limits(Limits::default(), &[])?;
        restore_stream(&mut db, backup.as_slice())?;
        drop(db);
        let db = Store::open(dir.clone())?;
        assert_eq!(db.entries.len(), 55);
        assert_eq!(db.limits, Limits::default());
        assert_eq!(&decrypt(&dir.join(INDEX), 1 << 20)?.bytes()[..4], b"FDH1");
        drop(db);
        fs::remove_dir_all(dir)
    }
    #[test]
    fn expiration_and_space() -> io::Result<()> {
        let dir = sample("expiry");
        let mut db = Store::open(dir.clone())?;
        for i in 0..4 {
            db.insert(Content::Text(format!("内容{i}")))?;
        }
        db.toggle(db.entries[0].id)?;
        let limits = Limits {
            days: 1,
            mib: 128,
            count: 200,
        };
        db.set_limits(limits, &[])?;
        let mut fake = db.entries.clone();
        for e in &mut fake {
            e.disk = 64 << 20;
        }
        assert_eq!(db.prune(&mut fake, limits, now())?, vec![db.entries[3].id]);
        assert_eq!(fake.len(), 3);
        for e in &mut db.entries {
            e.saved_at = now() - 86401;
        }
        db.commit(db.entries.clone(), db.next)?;
        drop(db);
        let snapshot = Store::load(dir.clone(), true)?;
        assert_eq!(snapshot.entries.len(), 1);
        assert!(snapshot.entries[0].pinned);
        let mut db = Store::open(dir.clone())?;
        assert_eq!(db.entries.len(), 4);
        db.insert(Content::Text("内容1".into()))?;
        assert_eq!(db.entries.len(), 2);
        assert_eq!(db.entries[1].summary, "内容1");
        db.entries[1].saved_at = now() - 86400;
        db.expire()?;
        assert_eq!(db.entries.len(), 1);
        let id = db.entries[0].id;
        db.toggle(id)?;
        db.expire()?;
        assert_eq!(db.read(id)?, Content::Text("内容3".into()));
        drop(db);
        fs::remove_dir_all(dir)
    }
    #[test]
    #[ignore = "writes 136 MiB of synthetic text to a disposable directory"]
    fn real_disk_limit() -> io::Result<()> {
        struct Temp(PathBuf);
        impl Drop for Temp {
            fn drop(&mut self) {
                let _ = fs::remove_dir_all(&self.0);
            }
        }
        let path = sample("disk");
        fs::create_dir(&path)?;
        let tmp = Temp(path);
        let mut db = Store::open(tmp.0.clone())?;
        let settings = Limits {
            mib: 128,
            ..Limits::default()
        };
        db.set_limits(settings, &[])?;
        let sample = |n: usize| Content::Text(format!("{n:03}{}", "x".repeat(TEXT - 3)));
        db.insert(sample(0))?;
        let pin = db.entries[0].id;
        db.toggle(pin)?;
        for i in 1..=33 {
            db.insert(sample(i))?;
        }
        assert_eq!(db.trimmed, 1);
        drop(db);
        let db = Store::open(tmp.0.clone())?;
        let bytes = |e: &Entry| fs::metadata(item(&tmp.0, e.id)).unwrap().len();
        let recent: u64 = db.entries.iter().skip(1).map(bytes).sum();
        let bound = 128u64 << 20;
        assert!(recent <= bound && recent + bytes(&db.entries[0]) > bound);
        assert_eq!(db.entries.len(), 32);
        assert_eq!(db.read(pin)?, sample(0));
        assert_eq!(db.read(db.entries[1].id)?, sample(33));
        assert_eq!(db.read(db.entries[31].id)?, sample(3));
        assert_eq!(
            fs::read_dir(&tmp.0)?
                .flatten()
                .filter(|f| f.file_name().to_string_lossy().starts_with("clip-"))
                .count(),
            32
        );
        println!(
            "recent bytes {recent}, pinned bytes {}",
            bytes(&db.entries[0])
        );
        Ok(())
    }
    #[test]
    fn failed_commit_keeps_policy() -> io::Result<()> {
        let dir = sample("failure");
        let mut db = Store::open(dir.clone())?;
        db.insert(Content::Text("未丢失".into()))?;
        fs::create_dir(dir.join(INDEX).with_extension("new"))?;
        assert!(db
            .set_limits(
                Limits {
                    days: 7,
                    ..Limits::default()
                },
                &[]
            )
            .is_err());
        assert_eq!(db.limits, Limits::default());
        drop(db);
        let db = Store::open(dir.clone())?;
        assert_eq!(db.limits, Limits::default());
        assert_eq!(db.read(db.entries[0].id)?, Content::Text("未丢失".into()));
        drop(db);
        fs::remove_dir_all(dir)
    }
}
