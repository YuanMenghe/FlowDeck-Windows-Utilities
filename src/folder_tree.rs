use std::{
    fs,
    io::{self, Read, Write},
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
};

const LIMIT: usize = 8 * 1024 * 1024;
const REPARSE: u32 = 0x400;
#[derive(PartialEq, Clone, Copy)]
enum Mode {
    All,
    Dirs,
    Paths,
}
#[derive(Default)]
struct Report {
    text: String,
    details: String,
    dirs: usize,
    files: usize,
    skipped: usize,
}
impl Report {
    fn emit(&mut self, s: &str) -> Result<(), &'static str> {
        if self.text.len() + s.len() + 2 > LIMIT {
            return Err("超过 8 MiB，请使用高级窗口的大目录导出。");
        }
        if !self.text.is_empty() {
            self.text.push_str("\r\n")
        }
        self.text.push_str(s);
        Ok(())
    }
    fn skip(&mut self, relative: &Path, why: &str) {
        self.skipped += 1;
        if self.skipped <= 1000 && self.details.len() < 512 * 1024 {
            self.details
                .push_str(&format!("{}    {}\r\n", why, relative.display()));
        }
    }
}
fn directory(p: &Path) -> bool {
    fs::symlink_metadata(p).is_ok_and(|m| m.is_dir() && m.file_attributes() & REPARSE == 0)
}
struct Node {
    path: PathBuf,
    dir: bool,
    link: bool,
}
fn sorted(paths: &mut [Node]) {
    paths.sort_by_cached_key(|n| {
        (
            !n.dir,
            n.path
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase(),
        )
    });
}
fn scan(paths: &[PathBuf], mode: Mode) -> Result<Report, &'static str> {
    if paths.is_empty()
        || paths.len() > 512
        || paths.iter().any(|p| !p.is_absolute() || !directory(p))
    {
        return Err("请选择可读取的文件夹，不能选择链接或重解析点。");
    }
    let multi = paths.len() > 1;
    let root = if multi {
        paths[0].parent().ok_or("请选择同级文件夹")?
    } else {
        paths[0].as_path()
    };
    if multi
        && (!directory(root)
            || paths
                .iter()
                .enumerate()
                .any(|(i, p)| p.parent() != Some(root) || paths[..i].contains(p)))
    {
        return Err("请重新选择同级文件夹。");
    }
    let mut r = Report::default();
    if mode != Mode::Paths {
        r.emit(
            &root
                .file_name()
                .unwrap_or(root.as_os_str())
                .to_string_lossy(),
        )?;
    }
    let mut stack = vec![(
        Node {
            path: root.to_owned(),
            dir: true,
            link: false,
        },
        std::rc::Rc::new(String::new()),
        true,
    )];
    while let Some((node, mut prefix, last)) = stack.pop() {
        let path = node.path;
        let rel = path.strip_prefix(root).map_err(|_| "无效路径")?;
        let top = path == root;
        if !top {
            if mode != Mode::Paths {
                r.emit(&format!(
                    "{}{}{}{}",
                    prefix,
                    if last { "└── " } else { "├── " },
                    path.file_name().unwrap_or_default().to_string_lossy(),
                    if node.link { "  [跳过链接]" } else { "" }
                ))?;
                if node.dir {
                    std::rc::Rc::make_mut(&mut prefix).push_str(if last {
                        "    "
                    } else {
                        "│   "
                    })
                }
            }
            if node.link {
                r.skip(rel, "链接或重解析点");
                continue;
            }
            if !node.dir {
                r.files += 1;
                if mode == Mode::Paths {
                    r.emit(&rel.to_string_lossy())?;
                }
                continue;
            }
            r.dirs += 1;
        }
        let mut children = Vec::new();
        if top && multi {
            children.extend(paths.iter().map(|p| Node {
                path: p.clone(),
                dir: true,
                link: false,
            }));
        } else if let Some(entries) = directory(&path).then(|| fs::read_dir(&path).ok()).flatten() {
            for entry in entries {
                if children.len() + stack.len() >= 200000 {
                    return Err("待扫描条目超过 20 万项，请选择较小的子目录。");
                }
                let Ok(e) = entry else {
                    r.skip(rel, "目录未完整读取");
                    continue;
                };
                let Ok(meta) = e.metadata() else {
                    r.skip(rel, "部分条目无法读取");
                    continue;
                };
                if mode != Mode::Dirs || meta.is_dir() {
                    children.push(Node {
                        path: e.path(),
                        dir: meta.is_dir(),
                        link: meta.file_attributes() & REPARSE != 0,
                    });
                }
            }
        } else if top {
            return Err("目录不可读，请检查路径与权限。");
        } else {
            r.skip(rel, "不可读或路径已改变");
            if mode != Mode::Paths {
                r.emit(&format!("{prefix}└── [无法读取，已跳过]"))?;
            }
            continue;
        }
        sorted(&mut children);
        let count = children.len();

        for (i, n) in children.into_iter().enumerate().rev() {
            stack.push((n, prefix.clone(), i + 1 == count))
        }
    }
    Ok(r)
}
pub fn worker() -> i32 {
    let mut input = String::new();
    if io::stdin()
        .take(2_000_001)
        .read_to_string(&mut input)
        .is_err()
        || input.len() > 2_000_000
    {
        return 2;
    }
    let mut lines = input.trim_start_matches('\u{feff}').lines();
    let mode = match lines.next() {
        Some("0") => Mode::All,
        Some("1") => Mode::Dirs,
        Some("2") => Mode::Paths,
        _ => return 2,
    };
    let paths: Vec<_> = lines.map(PathBuf::from).collect();
    match scan(&paths, mode) {
        Ok(r) => {
            let mut out = io::stdout().lock();
            if write!(
                out,
                "{} 个文件夹    {} 个文件    跳过 {} 项\n{}\0{}",
                r.dirs, r.files, r.skipped, r.text, r.details
            )
            .is_ok()
            {
                0
            } else {
                1
            }
        }
        Err(msg) => {
            let _ = write!(io::stdout(), "{msg}");
            1
        }
    }
}
#[test]
fn preview_modes_and_selection() {
    let root = std::env::temp_dir().join(format!(
        "FlowDeck-tree-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir(&root).unwrap();
    for dir in ["甲", "乙", "其他"] {
        fs::create_dir(root.join(dir)).unwrap();
        fs::write(root.join(dir).join("a.txt"), b"x").unwrap();
    }
    let selection = [root.join("甲"), root.join("乙")];
    let all = scan(&selection, Mode::All).unwrap();
    assert_eq!((all.dirs, all.files, all.skipped), (2, 2, 0));
    assert!(!all.text.contains("其他"));
    assert!(!scan(&selection, Mode::Dirs).unwrap().text.contains("a.txt"));
    assert_eq!(
        scan(&selection, Mode::Paths).unwrap().text,
        "乙\\a.txt\r\n甲\\a.txt"
    );
    assert!(scan(&[root.clone(), selection[0].clone()], Mode::All).is_err());
    assert!(scan(&[root.join("甲/a.txt")], Mode::All).is_err());
    fs::remove_dir_all(root).unwrap();
}
