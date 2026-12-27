//! Optional formats accompany plain UTF-8 text. Never render them in previews.
use super::{invalid, take, TEXT};
use std::io;

const MAGIC: &[u8] = b"\xffFDR1"; // impossible UTF-8 prefix in legacy text
pub const PART: usize = 4 << 20;
pub const MAX: usize = TEXT + 2 * PART + 17;

#[derive(Default, Debug, PartialEq)]
pub struct Formats {
    pub html: Vec<u8>,
    pub rtf: Vec<u8>,
}

pub fn html_valid(bytes: &[u8]) -> bool {
    if bytes.len() > PART || bytes.contains(&0) || !bytes.starts_with(b"Version:") {
        return false;
    }
    let Ok(text) = std::str::from_utf8(bytes) else {
        return false;
    };
    // CF_HTML offsets count UTF-8 bytes. Do not normalize the original payload.
    let mut fields = [None; 4];
    let mut end_header = 0;
    for line in text.split_inclusive(['\r', '\n']).take(24) {
        end_header += line.len();
        if line.contains('<') || !line.ends_with(['\r', '\n']) {
            return false;
        }
        let Some((key, value)) = line.split_once(':') else {
            continue;
        };
        let index = match key {
            "StartHTML" => 0,
            "EndHTML" => 1,
            "StartFragment" => 2,
            "EndFragment" => 3,
            _ => continue,
        };
        if fields[index].replace(value.trim()).is_some() {
            return false;
        }
        if fields.iter().all(Option::is_some) {
            break;
        }
    }
    let [Some(start), Some(end), Some(first), Some(last)] = fields else {
        return false;
    };
    let (Ok(c), Ok(d)) = (first.parse::<usize>(), last.parse::<usize>()) else {
        return false;
    };
    if c >= d || text.get(c..d).is_none() {
        return false;
    }
    // With no surrounding context both fields must be -1. A fragment may
    // still be wrapped in StartFragment / EndFragment comments.
    if (start, end) == ("-1", "-1") {
        return end_header <= c;
    }
    let (Ok(a), Ok(b)) = (start.parse::<usize>(), end.parse::<usize>()) else {
        return false;
    };
    end_header <= a && a <= c && d <= b && text.get(a..b).is_some() && !text[..a].contains('<')
}
pub fn rtf_valid(bytes: &[u8]) -> bool {
    bytes.len() <= PART
        && bytes.starts_with(b"{\\rtf")
        && !bytes.contains(&0)
        && bytes.trim_ascii_end().ends_with(b"}")
}
impl Formats {
    pub fn empty(&self) -> bool {
        self.html.is_empty() && self.rtf.is_empty()
    }
    pub fn valid(&self) -> bool {
        (self.html.is_empty() || html_valid(&self.html))
            && (self.rtf.is_empty() || rtf_valid(&self.rtf))
    }
    pub fn pack(&self, text: String) -> io::Result<Vec<u8>> {
        if text.is_empty() || text.len() > TEXT || text.contains('\0') || !self.valid() {
            return Err(invalid());
        }
        if self.empty() {
            return Ok(text.into_bytes());
        }
        let parts = [text.as_bytes(), self.html.as_slice(), self.rtf.as_slice()];
        let mut out = Vec::with_capacity(17 + text.len() + self.html.len() + self.rtf.len());
        out.extend_from_slice(MAGIC);
        for part in parts {
            out.extend((part.len() as u32).to_le_bytes());
        }
        for part in parts {
            out.extend_from_slice(part);
        }
        Ok(out)
    }
    pub fn unpack(raw: &[u8]) -> io::Result<(String, Self)> {
        let mut formats = Self::default();
        let plain = if let Some(mut r) = raw.strip_prefix(MAGIC) {
            let [t, h, f] = [
                u32::from_le_bytes(take(&mut r)?) as usize,
                u32::from_le_bytes(take(&mut r)?) as usize,
                u32::from_le_bytes(take(&mut r)?) as usize,
            ];
            if t > TEXT || h > PART || f > PART || h + f == 0 || t + h + f != r.len() {
                return Err(invalid());
            }
            formats.html = r[t..t + h].to_vec();
            formats.rtf = r[t + h..].to_vec();
            if !formats.valid() {
                return Err(invalid());
            }
            &r[..t]
        } else {
            raw
        };
        if plain.is_empty() || plain.len() > TEXT || plain.contains(&0) {
            return Err(invalid());
        }
        Ok((
            String::from_utf8(plain.to_vec()).map_err(|_| invalid())?,
            formats,
        ))
    }
}
