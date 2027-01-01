//! UI labels only. Keep action identifiers and serialized settings language-neutral.
use super::*;
use std::{
    cell::Cell,
    fs,
    path::{Path, PathBuf},
};
fn path() -> Option<PathBuf> {
    let root = PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
    root.is_absolute()
        .then(|| root.join("FlowDeck/language.txt"))
}
fn read(p: &Path) -> bool {
    fs::read(p).is_ok_and(|v| v == b"en")
}
thread_local! {static EN:Cell<bool>=Cell::new(path().is_some_and(|p|read(&p)));}
pub fn english() -> bool {
    EN.get()
}
pub fn text(zh: &'static str, en: &'static str) -> &'static str {
    if english() {
        en
    } else {
        zh
    }
}
macro_rules! wide {
    ($zh:literal,$en:literal $(,)?) => {
        if crate::language::english() {
            windows_sys::w!($en)
        } else {
            windows_sys::w!($zh)
        }
    };
}
pub(crate) use wide;
pub unsafe fn append(menu: HMENU) {
    let sub = CreatePopupMenu();
    if sub.is_null() {
        return;
    }
    for (id, label) in [
        (114, windows_sys::w!("简体中文")),
        (115, windows_sys::w!("English")),
    ] {
        AppendMenuW(
            sub,
            if english() == (id == 115) {
                MF_CHECKED
            } else {
                MF_STRING
            },
            id,
            label,
        );
    }
    if AppendMenuW(
        menu,
        MF_POPUP,
        sub as usize,
        windows_sys::w!("界面语言 / Language"),
    ) == 0
    {
        DestroyMenu(sub);
    }
}
fn save(p: &Path, en: bool) -> std::io::Result<()> {
    fs::create_dir_all(p.parent().unwrap())?;
    crate::export::write_atomic(p, if en { b"en" } else { b"zh" })?;
    EN.set(en);
    Ok(())
}
pub unsafe fn choose(h: HWND, id: i32) {
    if !path().is_some_and(|p| save(&p, id == 115).is_ok()) {
        resident::paste_notice(
            h,
            text(
                "无法保存语言设置，已保留原语言。",
                "Could not save the language. Previous setting kept.",
            ),
        );
        return;
    }
    tray(h, NIM_MODIFY);
    InvalidateRect(h, null(), 0);
}

// User titles and shortcut targets never go through this table.
pub fn action(id: &'static str) -> &'static str {
    match id {
        "置顶窗口" => "Pin window",
        "思源笔记" => "SiYuan",
        "飞书消息切换" => "Feishu alerts",
        "虚拟副屏" => "Virtual display",
        "录音" => "Record audio",
        "防休眠" => "Keep awake",
        "PDF 工具" => "PDF tools",
        "文档转换" => "Convert docs",
        "AI 文档翻译" => "AI translate",
        "批量重命名" => "Batch rename",
        "显隐扩展名" => "Extensions",
        "文件夹预览" => "Folder tree",
        "资源管理器" => "File Explorer",
        "任务管理器" => "Task Manager",
        "记事本" => "Notepad",
        "计算器" => "Calculator",
        "画图" => "Paint",
        "控制面板" => "Control Panel",
        "放大镜" => "Magnifier",
        "设置" => "Settings",
        _ => id,
    }
}
pub fn history_status(value: &str) -> &str {
    if !english() {
        return value;
    }
    match value {
        "请先回到全部并清除搜索" => "Choose All and clear search first",
        "历史库不可用" => "History unavailable",
        "暂无可清空的记录" => "History is empty",
        "已取消清空" => "Clear canceled",
        "记录已变化，请重新确认" => "History changed. Confirm again",
        "没有未固定项" => "No unpinned items",
        "无法读取选中项" => "Cannot read this item",
        "请选择文字记录" => "Select a text item",
        "历史库不可用，请检查其他实例" => "History busy. Check other instances",
        "过期清理失败，请检查磁盘" => "Cleanup failed. Check disk space",
        "再按一次清空未固定项" => "Press again to clear unpinned items",
        "再点删除此固定项" => "Click again to delete this pin",
        "历史更新失败" => "History update failed",
        "已更新，超限旧记录已清理" => "Updated. Older items removed",
        "已更新固定状态" => "Pin status updated",
        "固定顺序未能保存" => "Could not save pin order",
        "已删除" => "Deleted",
        "已清空未固定项" => "Unpinned items cleared",
        "已清空全部历史" => "History cleared",
        "双击或 Enter 粘贴" => "Double-click or Enter to paste",
        "记录已变化，请重新双击" => "Item changed. Double-click again.",
        "记录已变化，请重新点击粘贴" => "Item changed. Click Paste again.",
        "本机目录不可用" => "Local folder unavailable",
        "等待新复制的图文" => "Waiting for new clips",
        "开启后记录新复制的图文" => "Start history to save new clips",
        "没有匹配记录" => "No matches",
        "图片读取失败" => "Cannot load image",
        "正在读取图片预览…" => "Loading image preview…",
        "截图已复制，历史写入失败" => "Screenshot copied. History failed",
        "已保存，已清理旧记录" => "Saved. Older items removed",
        "已保存" => "Saved",
        "保存失败，请检查磁盘" => "Save failed. Check disk space",
        "原窗口已变化，未粘贴" => "Window changed. Not pasted",
        "已复制，原输入框已关闭" => "Copied. Field closed",
        "图片已复制，纯文本框不支持图片" => "Image copied. Text field only",
        "已复制，多行内容未粘贴到单行输入框" => "Copied. Single-line field only",
        "已复制，数字输入框仅接受 0 至 9" => "Copied. Digits only",
        "已复制，输入框会改变字母大小写，未自动粘贴" => {
            "Copied. Field changes letter case"
        }
        "原选区已变化，未复制或粘贴" => "Selection changed. Not copied",
        "未能确认粘贴，请先检查原输入框" => "Check the field before pasting again",
        "已复制，请手动粘贴" => "Copied. Paste manually",
        "已复制，未找到原输入位置" => "Copied. Previous field unknown",
        "已复制，未恢复原输入焦点" => "Copied. Focus could not return",
        "已复制，未能发送粘贴快捷键" => "Copied. Paste shortcut failed",
        "Word 未能回贴图片，请检查原文档" => {
            "Word could not paste the image. Check the document."
        }
        "已复制，无法核实原光标位置，请手动粘贴" => {
            "Copied. Original caret unknown. Paste manually"
        }
        "剪贴板已变化，未自动粘贴" => "Clipboard changed. Not pasted",
        "读取文件大小失败，未修改" => "Cannot check file sizes. No change",
        "记录变化或写入失败，未修改" => "Could not apply. No change",
        "已更新保存设置" => "Retention updated",
        "监听切换失败" => "Cannot switch history mode",
        "已开启 · 本机加密保存" => "On · Encrypted locally",
        "已暂停，历史保留" => "Paused. Saved items kept",
        "纯文本保存将移除格式" => "Saving removes formatting",
        "已替换原记录" => "Original replaced",
        "已保存，不匹配当前搜索" => "Saved · outside search",
        "原记录已移除，未替换" => "Original no longer exists",
        "未保存，请检查容量或存储" => "Not saved · check storage",
        "无法完整载入文字" => "Cannot load the full text",
        "读取文字失败" => "Cannot read text",
        "请输入有效文字" => "Enter valid text",
        "已复制，超过输入框字数限制，未粘贴" => "Copied. Text exceeds field limit",
        "已复制，未能核实输入框容量" => "Copied. Cannot verify field limit",
        _ => value,
    }
}
pub fn panel_notice(value: &str) -> &str {
    if !english() {
        return value;
    }
    match value {
        "开始菜单中未找到匹配的快捷方式" => "No matching Start menu shortcut",
        "无法打开快捷方式，请检查应用是否已安装" => "App shortcut unavailable",
        "未找到 Everything，请安装到默认目录" => "Everything not found",
        "Everything 启动失败，请检查权限" => "Cannot open Everything",
        "打开失败，请右键重新指定目标" => "Right-click to fix target",
        "动作失败，请检查目标窗口和权限" => "Check window permissions",
        "中键注册失败" => "Middle click unavailable",
        "剪贴板监听切换失败" => "Clipboard listener failed",
        "截图启动失败，请检查显示器和权限" => "Cannot start capture",
        "置顶失败，请检查窗口权限" => "Cannot pin window",
        _ => value,
    }
}
pub fn heading((id, title): (String, String)) -> String {
    if english() {
        match (id.as_str(), title.as_str()) {
            ("office", "文件与办公") => return "Office".into(),
            ("files", "文件管理") => return "Files".into(),
            _ => {}
        }
    }
    title
}
#[cfg(test)]
pub fn test_english(en: bool) {
    EN.set(en);
}

#[cfg(test)]
mod tests {
    use super::*;
    unsafe fn labels(menu: HMENU, rows: &mut Vec<(u32, String, u32)>) {
        for i in 0..GetMenuItemCount(menu) {
            let mut buf = [0u16; 256];
            let count = GetMenuStringW(menu, i as u32, buf.as_mut_ptr(), 256, MF_BYPOSITION);
            let sub = GetSubMenu(menu, i);
            let name = String::from_utf16_lossy(&buf[..count as usize]);
            let id = GetMenuItemID(menu, i);
            rows.push((
                id,
                name,
                GetMenuState(menu, i as u32, MF_BYPOSITION) & MF_CHECKED,
            ));
            if !sub.is_null() {
                labels(sub, rows);
            }
        }
    }
    fn snapshot() -> Vec<(u32, String, u32)> {
        unsafe {
            let m = CreatePopupMenu();
            assert!(!m.is_null());
            resident::populate_menu(m, startup::Login::Disabled);
            let mut rows = vec![];
            labels(m, &mut rows);
            assert_ne!(DestroyMenu(m), 0);
            rows
        }
    }
    #[test]
    fn tray_language_roundtrip() {
        let child = "FLOWDECK_LANG_FIXTURE";
        if std::env::var_os(child).is_some() {
            assert!(english());
            assert!(snapshot()
                .iter()
                .any(|(id, t, _)| *id == 6 && t == "Quit FlowDeck"));
            return;
        }
        let root = std::env::temp_dir().join(format!("fd-language-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let p = root.join("FlowDeck/language.txt");
        assert!(!read(&p));
        save(&p, false).unwrap();
        let zh = snapshot();
        save(&p, true).unwrap();
        let en = snapshot();
        assert_eq!(zh.len(), en.len());
        assert!(en.len() >= 35);
        for ((id, cn, a), (key, us, b)) in zh.iter().zip(&en) {
            assert_eq!(id, key);
            if matches!(*id, 114 | 115) {
                assert_eq!(*a == MF_CHECKED, *id == 114);
                assert_eq!(*b == MF_CHECKED, *id == 115);
            } else {
                assert_eq!(a, b);
            }
            if !cn.is_empty() && cn != "简体中文" && cn != "English" && !cn.contains(" / Language")
            {
                assert_ne!(cn, us);
                assert!(!us.chars().any(|c| ('一'..='龥').contains(&c)), "{us}");
            }
        }
        assert!(en
            .iter()
            .any(|(id, t, _)| *id == 100 && t.contains("Ctrl+Alt+Space")));
        let status = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "language::tests::tray_language_roundtrip"])
            .env(child, "1")
            .env("LOCALAPPDATA", &root)
            .output()
            .unwrap();
        assert!(
            status.status.success() && String::from_utf8_lossy(&status.stdout).contains("1 passed")
        );
        assert!(save(&p.join("invalid"), false).is_err());
        assert!(english());
        save(&p, false).unwrap();
        assert_eq!(snapshot(), zh);
        fs::remove_file(p).unwrap();
        fs::remove_dir(root.join("FlowDeck")).unwrap();
        fs::remove_dir(root).unwrap();
    }
}
