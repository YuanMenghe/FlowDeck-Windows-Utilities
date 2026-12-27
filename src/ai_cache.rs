//! Per-process FIFO of successful, validated text responses. No prompts, files or secrets.
use std::{
    collections::{hash_map::RandomState, VecDeque},
    hash::BuildHasher,
};

const COUNT: usize = 50;
const MAX_ENTRY: usize = 64 * 1024;
const MAX_BYTES: usize = 1024 * 1024;

#[derive(Clone, Copy, PartialEq, Eq)]
pub struct CacheKey([u64; 2]);

#[derive(Default)]
pub struct AiCache {
    salts: [RandomState; 2],
    entries: VecDeque<(CacheKey, Option<Box<str>>)>,
    bytes: usize,
    generation: u64,
}

impl AiCache {
    /// Input covers the complete ordered blocks. Settings must include provider,
    /// task, target, model, prompt version and all other output-affecting options.
    pub fn key(&self, input: &[u8], settings: &str) -> CacheKey {
        let parts = (input, settings);
        CacheKey(self.salts.each_ref().map(|salt| salt.hash_one(parts)))
    }

    /// Hits do not affect the age of an entry.
    pub fn get(&self, key: &CacheKey) -> Option<&str> {
        self.entries
            .iter()
            .rev()
            .find(|(k, _)| k == key)?
            .1
            .as_deref()
    }

    /// Call only after validation. Oversize successes count towards the 50-call
    /// window, but their payloads are never retained.
    pub fn record_success(&mut self, key: CacheKey, result: &str) {
        let value = (!result.trim().is_empty() && result.len() <= MAX_ENTRY)
            .then(|| Box::<str>::from(result));
        let len = value.as_ref().map_or(0, |v| v.len());
        while self.entries.len() >= COUNT || self.bytes + len > MAX_BYTES {
            if let Some((_, Some(old))) = self.entries.pop_front() {
                self.bytes -= old.len();
            }
        }
        self.bytes += len;
        self.entries.push_back((key, value));
    }

    pub fn generation(&self) -> u64 {
        self.generation
    }

    pub fn clear(&mut self) {
        self.generation = self.generation.wrapping_add(1);
        self.entries.clear();
        self.bytes = 0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fifo_and_exact_context() {
        let mut c = AiCache::default();
        let first = c.key(b"hello", "en:test");
        c.record_success(first, "world");
        for i in 1..COUNT {
            c.record_success(c.key(&[i as u8], "en:test"), "out");
        }
        assert_eq!(c.get(&first), Some("world"));
        assert_eq!(c.get(&c.key(b"hello ", "en:test")), None);
        assert_eq!(c.get(&c.key(b"hello", "en:other")), None);
        c.record_success(c.key(b"new", "en:test"), "success");
        assert_eq!(c.get(&first), None);
        assert_eq!(c.entries.len(), COUNT);
    }

    #[test]
    fn limits_and_clear() {
        let mut c = AiCache::default();
        let k = c.key(b"id", "zh");
        let response = "x".repeat(MAX_ENTRY);
        for _ in 0..COUNT {
            c.record_success(k, &response);
        }
        assert_eq!(c.bytes, MAX_BYTES);
        assert_eq!(c.entries.len(), MAX_BYTES / MAX_ENTRY);
        c.record_success(k, &(response + "x"));
        assert!(c.get(&k).is_none());
        c.clear();
        assert!(c.entries.is_empty());
        assert_eq!(c.bytes, 0);
    }
}
