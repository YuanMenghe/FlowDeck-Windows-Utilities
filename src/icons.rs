//! Original 24-unit vector glyphs. Shared gradient and highlight treatment.
macro_rules! glyph {
    (sky,$s:literal,$l:literal) => { glyph!("#91BCF2","#648ED9",$s,$l) };
    (mint,$s:literal,$l:literal) => { glyph!("#87CFBB","#4AA597",$s,$l) };
    (peach,$s:literal,$l:literal) => { glyph!("#F6B89C","#E58B80",$s,$l) };
    (lilac,$s:literal,$l:literal) => { glyph!("#B3B2ED","#8985D4",$s,$l) };
    (honey,$s:literal,$l:literal) => { glyph!("#F8D991","#E6AF57",$s,$l) };
    ($a:literal,$b:literal,$shape:literal,$line:literal) => {
        concat!(r##"<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 24 24"><defs><linearGradient id="g" x2="65%" y2="100%"><stop stop-color=""##,$a,r##""/><stop offset="1" stop-color=""##,$b,r##""/></linearGradient></defs><path fill="url(#g)" fill-rule="evenodd" d=""##,$shape,r##""/><path fill="none" stroke="white" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.65" d=""##,$line,r##""/></svg>"##).as_bytes()
    }
}
pub fn svg(label: &str) -> &'static [u8] {
    match label {
        "置顶窗口" => glyph!(sky,"M14 2Q15 1 17 3L22 8Q23 10 20 10L16 15Q17 18 15 20L4 9Q6 7 9 8ZM8 14L10 16L2 22Z","M12 9l3-3"),
        "Everything" => glyph!(mint,"M16 18A9 9 0 1 1 18 16L22 20Q23 23 20 22Z M15.5 11A4.5 4.5 0 1 0 6.5 11A4.5 4.5 0 1 0 15.5 11","M0 0"),
        "批量重命名" => glyph!(peach,"M2 6Q2 3 5 3H14L8 10L6 17L13 15L19 9V18Q19 21 16 21H5Q2 21 2 18ZM9 14L10 11L19 2Q22 1 22 5L13 13Z","M0 0"),
        "显隐扩展名" => glyph!(lilac,"M4 5Q4 2 7 2H14L20 8V19Q20 22 17 22H7Q4 22 4 19Z","M14 3v5h5M8 15h.1M12 15h.1M16 15h.1"),
        "资源管理器" => glyph!(honey,"M1 6Q1 3 4 3H10L13 6H20Q23 6 23 9V17Q23 21 19 21H5Q1 21 1 17Z","M3 9H21"),
        "任务管理器" => glyph!(mint,"M2 6Q2 2 6 2H18Q22 2 22 6V18Q22 22 18 22H6Q2 22 2 18Z","M4 13H8L11 7L14 17L17 11H20"),
        "记事本" => glyph!(sky,"M4 5Q4 2 7 2H17Q20 2 20 5V16L14 22H7Q4 22 4 19Z","M8 8H16M8 12H14M15 20V16H19"),
        "计算器" => glyph!(lilac,"M4 5Q4 2 7 2H17Q20 2 20 5V19Q20 22 17 22H7Q4 22 4 19Z","M8 7H16M8 12H11M9.5 10.5V13.5M14 12H16M8 17H10M14 17H16"),
        "画图" => glyph!(peach,"M2 13A10 10 0 1 1 22 12Q22 16 17 15Q13 14 14 18Q16 23 10 22Q2 20 2 13Z","M6 13h.3M8 8h.3M13 6h.3M17 10h.3"),
        "控制面板" => glyph!(sky,"M2 5Q2 2 5 2H19Q22 2 22 5V19Q22 22 19 22H5Q2 22 2 19Z","M6 9H18M6 15H18M10 7V11M15 13V17"),
        "放大镜" => glyph!(mint,"M16 18A9 9 0 1 1 18 16L22 20Q23 23 20 22Z","M7 11H15M11 7V15"),
        "设置" => glyph!(lilac,"M9 2H15L16 5L19 5L22 10L20 12L22 15L19 20L16 19L15 22H9L8 19L5 20L2 15L4 12L2 10L5 5L8 5ZM16 12A4 4 0 1 0 8 12A4 4 0 1 0 16 12Z","M0 0"),
        "显示设置" => glyph!(sky,"M1 6Q1 3 4 3H20Q23 3 23 6V14Q23 17 20 17H14V19H18V21H6V19H10V17H4Q1 17 1 14Z","M15 6h3v3M9 14H6v-3"),
        "声音设置" => glyph!(mint,"M2 10Q2 8 4 8H7L12 4Q14 3 14 6V18Q14 21 12 20L7 16H4Q2 16 2 14ZM16 8Q20 12 16 16L16 13Q17 12 16 11ZM18 5Q26 12 18 19L18 16Q22 12 18 8Z","M0 0"),
        "蓝牙设备" => glyph!(sky,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M7 7L17 15L12 19V5L17 9L7 17"),
        "网络状态" => glyph!(lilac,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M3 12H21M12 3Q4 12 12 21Q20 12 12 3"),
        "存储空间" => glyph!(mint,"M2 14L5 5Q6 3 8 3H16Q18 3 19 5L22 14V18Q22 21 19 21H5Q2 21 2 18Z","M4 13H20M16 17H18"),
        "已装应用" => glyph!(sky,"M2 5Q2 2 5 2H10V10H2ZM14 2H19Q22 2 22 5V10H14ZM2 14H10V22H5Q2 22 2 19ZM14 14H22V19Q22 22 19 22H14Z","M0 0"),
        "默认应用" => glyph!(mint,"M2 7Q2 2 7 2H17Q22 2 22 7V17Q22 22 17 22H7Q2 22 2 17Z","M6 12L10 16L18 8"),
        "启动应用" => glyph!(peach,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z M10 7L17 12L10 17Z","M0 0"),
        "鼠标设置" => glyph!(lilac,"M4 10A8 8 0 0 1 20 10V14A8 8 0 0 1 4 14Z","M12 6V10"),
        "打印机" => glyph!(sky,"M6 2H18V6H6ZM2 10Q2 7 5 7H19Q22 7 22 10V18H18V22H6V18H2Z","M7 15H17V20H7ZM17 11H18"),
        "字符映射" => glyph!(peach,"M2 7Q2 2 7 2H17Q22 2 22 7V17Q22 22 17 22H7Q2 22 2 17Z","M7 17L12 7L17 17M9 14H15"),
        "屏幕键盘" => glyph!(mint,"M1 8Q1 5 4 5H20Q23 5 23 8V16Q23 19 20 19H4Q1 19 1 16Z","M5 10h.2M10 10h.2M14 10h.2M19 10h.2M8 14h8"),
        "个性化" => glyph!(peach,"M3 21Q6 19 5 16Q7 12 11 15Q14 19 9 21ZM9 12L18 3Q23 1 21 6L13 16Z","M15 8L17 10"),
        "通知设置" => glyph!(honey,"M2 18Q6 13 5 10Q5 4 10 4Q12 0 14 4Q19 4 19 10Q18 13 22 18ZM9 19H15Q12 25 9 19Z","M0 0"),
        "时间日期" => glyph!(sky,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M12 6V12L16 15"),
        "系统信息" => glyph!(mint,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M12 7h.1M11 11H12V17H14M10 17H12"),
        "桌面" => glyph!(sky,"M1 6Q1 3 4 3H20Q23 3 23 6V14Q23 17 20 17H14V19H18V21H6V19H10V17H4Q1 17 1 14Z","M6 7H11M6 10H9"),
        "下载" => glyph!(mint,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M12 6V17M7 12L12 17L17 12"),
        "文档" => glyph!(sky,"M4 5Q4 2 7 2H14L20 8V19Q20 22 17 22H7Q4 22 4 19Z","M8 10H15M8 14H16M8 18H13"),
        "图片" => glyph!(mint,"M2 7Q2 2 7 2H17Q22 2 22 7V17Q22 22 17 22H7Q2 22 2 17Z","M5 17L10 11L14 15L17 12L20 16M15 7h.4"),
        "音乐" => glyph!(peach,"M9 5L21 2V16A4 3 0 1 1 18 13V7L11 9V18A4 3 0 1 1 8 15V5Z","M0 0"),
        "视频" => glyph!(lilac,"M2 8Q2 5 5 5H13Q16 5 16 8V16Q16 19 13 19H5Q2 19 2 16ZM18 10L23 6V18L18 14Z","M0 0"),
        "收藏夹" => glyph!(honey,"M12 1L15.5 8L23 9L17.5 14.5L19 22L12 18.5L5 22L6.5 14.5L1 9L8.5 8Z","M0 0"),
        "最近访问" => glyph!(sky,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M12 6V12L16 15"),
        "此电脑" => glyph!(lilac,"M1 6Q1 3 4 3H20Q23 3 23 6V14Q23 17 20 17H14V19H18V21H6V19H10V17H4Q1 17 1 14Z","M9 10H15"),
        "回收站" => glyph!(mint,"M3 5H9V3H15V5H21V7H3ZM5 9H19L18 20Q18 22 16 22H8Q6 22 6 20Z","M10 12V18M14 12V18"),
        "用户目录" => glyph!(sky,"M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z","M6 18Q12 11 18 18M15 9A3 3 0 1 1 9 9A3 3 0 1 1 15 9"),
        "公共目录" => glyph!(mint,"M1 6Q1 3 4 3H10L13 6H20Q23 6 23 9V17Q23 21 19 21H5Q1 21 1 17Z","M6 16Q9 12 12 16M13 16Q16 12 19 16M9 11h.2M16 11h.2"),
        "PDF 工具" => glyph!(peach,"M4 5Q4 2 7 2H14L20 8V19Q20 22 17 22H7Q4 22 4 19Z","M7 17Q14 12 12 7Q10 13 17 15Q13 13 7 17"),
        "思源笔记" => glyph!(mint,"M6 2H19Q21 2 21 5V20Q21 22 18 22H6Q3 22 3 19V5Q3 2 6 2Z","M8 3V21M12 8H17M12 12H16"),
        "文档转换" => glyph!(sky,"M4 4H18Q21 4 21 7V18Q21 21 18 21H4Q2 21 2 18V7Q2 4 4 4Z","M6 9H17L14 6M17 15H6L9 18"),
        "AI 文档翻译" => glyph!(lilac,"M2 3H16V17H2Z","M5 7H13M9 5V7M6 10L12 14M12 8Q10 13 5 14M13 21L17 11L21 21M15 18H19"),
        "文件夹预览" => glyph!(honey,"M1 6Q1 3 4 3H10L13 6H20Q23 6 23 9V17Q23 21 19 21H5Q1 21 1 17Z","M7 10V16H11M7 12H11M14 12H18M14 16H18"),
        "飞书消息切换" => glyph!(sky,"M3 4Q3 2 6 2H18Q21 2 21 5V15Q21 18 18 18H12L6 22V18Q3 18 3 15Z","M7 8H16L14 6M16 12H7L9 14"),
        "虚拟副屏" => glyph!(lilac,"M2 4H18Q20 4 20 6V15H2Z","M6 19H14M10 15V19M14 10H22V20H17"),
        "防休眠" => glyph!(honey,"M2 8H18V13Q18 20 10 20Q2 20 2 13ZM18 9H20A3 3 0 0 1 20 15H18Z","M6 11H14M7 5V2M12 5V2M4 22H18"),
        "录音" => glyph!(peach,"M2 7Q2 2 7 2H17Q22 2 22 7V17Q22 22 17 22H7Q2 22 2 17Z","M6 11V13M9 8V16M12 5V19M15 9V15M18 10V14"),
        _ => include_bytes!("../icons/new.svg"),
    }
}
