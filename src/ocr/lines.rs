//! Join soft wraps without altering measurements or deleting hyphens.
pub(super) fn fragmented(s: &str) -> bool {
    let mut blocks = 0;
    let mut short = 0;
    let mut inside = false;
    for row in s.lines() {
        let row = row.trim();
        if row.is_empty() {
            inside = false;
            continue;
        }
        if !inside {
            blocks += 1;
            inside = true;
        }
        if row.chars().take(16).count() < 16 {
            short += 1;
        }
    }
    blocks >= 3 && short >= 3
}

pub(super) fn columns(rows: &str) -> Option<String> {
    let mut left = Vec::new();
    let mut right = Vec::new();
    for row in rows.lines().map(str::trim).filter(|s| !s.is_empty()) {
        let (a, b) = row.split_once("        ")?;
        let b = b.trim_start();
        if b.contains("        ")
            || [a, b]
                .iter()
                .any(|s| s.chars().filter(|c| c.is_alphabetic()).take(4).count() < 4)
        {
            return None;
        }
        left.push(a);
        right.push(b);
    }
    (left.len() >= 3).then(|| format!("{}\n\n{}", left.join("\n"), right.join("\n")))
}

#[test]
fn ambiguous_columns_stay_intact() {
    assert!(columns("12        14\n23        16\n34        17").is_none());
    assert!(columns("item        price        date\na        b\nc        d").is_none());
    assert!(columns("normal line\nleft        right\nleft        right").is_none());
}

fn marker(s: &str) -> bool {
    if s.starts_with([
        '•', '●', '○', '▪', '■', '◆', '※', '►', '☑', '□', '→', '#', '>',
    ]) || s.starts_with(|c| ('①'..='⑳').contains(&c))
    {
        return true;
    }
    if ["- ", "* ", "+ ", "– ", "— "]
        .iter()
        .any(|m| s.starts_with(m))
    {
        return true;
    }
    let s = s.strip_prefix(['(', '（', '[']).unwrap_or(s);
    let rest = s.trim_start_matches(|c: char| {
        c.is_ascii_digit() || "一二三四五六七八九十百〇零".contains(c)
    });
    if rest.len() == s.len() {
        return s.starts_with(|c: char| c.is_ascii_alphabetic())
            && [". ", ")", "）", "、"]
                .iter()
                .any(|m| s[1..].starts_with(*m));
    }
    rest.starts_with([')', '）', '、', '】', ']', '．'])
        || rest
            .strip_prefix('.')
            .is_some_and(|t| !t.starts_with(|c: char| c.is_ascii_digit()))
}

fn separate(line: &str) -> bool {
    let s = line.trim();
    s.is_empty()
        || line.starts_with("    ")
        || line.contains('\t')
        || s.contains("  ")
        || s.contains('|')
        || s.contains("　　")
        || s.starts_with("\x60\x60\x60")
        || s.ends_with(['：', ':'])
}

fn wide(c: char) -> bool {
    matches!(c as u32,0x3000..=0x30ff|0x3400..=0x9fff|0xac00..=0xd7af|0xf900..=0xfaff|0xff01..=0xff60|0x20000..=0x323af)
}

pub(super) fn merge(source: &str) -> String {
    let newline = if source.contains("\r\n") {
        "\r\n"
    } else {
        "\n"
    };
    let mut out = String::with_capacity(source.len());
    let mut previous: Option<&str> = None;
    let mut fenced = false;
    for raw in source.split('\n') {
        let line = raw.strip_suffix('\r').unwrap_or(raw);
        if let Some(last) = previous {
            if fenced
                || separate(last)
                || separate(line)
                || marker(line)
                || line.starts_with([' ', '　'])
                || last.ends_with(['。', '！', '？', '!', '?', '.'])
            {
                out.push_str(newline);
            } else if let (Some(a), Some(b)) = (last.chars().last(), line.chars().next()) {
                if !a.is_whitespace()
                    && !wide(a)
                    && !wide(b)
                    && !"-/([{‘“".contains(a)
                    && !",.!?:;%)]}’”".contains(b)
                {
                    out.push(' ');
                }
            }
        }
        if line.trim_start().starts_with("\x60\x60\x60") {
            fenced = !fenced;
        }
        out.push_str(line);
        previous = Some(line);
    }
    out
}

#[test]
fn paragraphs_lists_and_boundaries() {
    let input="项目说明：\r\n这一段在中\r\n间换行。\r\n\r\n1. First long\r\nitem\r\n2. Next\r\n• 剂量为\r\n12.5%\r\n（三）另一项\r\n";
    let expected="项目说明：\r\n这一段在中间换行。\r\n\r\n1. First long item\r\n2. Next\r\n• 剂量为12.5%\r\n（三）另一项\r\n";
    assert_eq!(merge(input), expected);
    assert_eq!(merge(expected), expected);
    assert_eq!(
        merge("well-\nknown value\n12.5 mg"),
        "well-known value 12.5 mg"
    );
    assert_eq!(
        merge("列一    列二\nA       1\nB       2\n\n后\n文"),
        "列一    列二\nA       1\nB       2\n\n后文"
    );
    assert_eq!(
        merge("A\tB\nC\tD\n  新段落\n内容"),
        "A\tB\nC\tD\n  新段落内容"
    );
    assert_eq!(merge("甲\n乙\n\n丙\n丁"), "甲乙\n\n丙丁");
}

#[test]
fn two_column_reading_order() {
    if let Some(path) = std::env::var_os("FLOWDECK_COLUMNS_SAMPLE") {
        let raw = super::recognize(std::fs::read(path).unwrap(), false).unwrap();
        let joined = merge(&raw);
        let expected = (100..106)
            .map(|n| format!("Left sample number {n}"))
            .chain((700..706).map(|n| format!("Right column item {n}")))
            .collect::<Vec<_>>();
        assert_eq!(
            raw.lines()
                .filter(|line| !line.trim().is_empty())
                .collect::<Vec<_>>(),
            expected
        );
        assert_eq!(
            joined.split_whitespace().collect::<Vec<_>>().join(" "),
            expected.join(" ")
        );
        for s in [&raw, &joined] {
            let mut cursor = 0;
            for n in (100..106).chain(700..706) {
                cursor += s[cursor..]
                    .find(&n.to_string())
                    .unwrap_or_else(|| panic!("{s}"))
                    + 3;
            }
            let border = &s[s.find("105").unwrap()..s.find("700").unwrap()];
            assert!(border.replace("\r\n", "\n").contains("\n\n"), "{s}");
        }
    }
}
