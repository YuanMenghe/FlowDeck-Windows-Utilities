# FlowDeck

**为 AI 时代的日常办公而生。** 一套常驻 Windows 托盘的开源办公工具，整理 AI 回答、固定常用 Prompt，也能截图标注、录音录屏和批量改名。

[下载 Windows x64 标准版](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/releases/download/v0.1.3/FlowDeck-Standard-x64.zip) · [使用手册](USER_GUIDE.zh-CN.md) · [English](README.en.md)

完整解压后运行 `FlowDeck.exe`，在任务栏右下角找花瓣图标。首次运行会开启本机剪贴历史，可从托盘菜单暂停。程序未签名。

从 v0.1.3 起，右键花瓣 → **检查更新**，确认后原位升级并重启。默认每天首次启动查询 GitHub 正式版，可在更新窗口关闭。旧版首次升级请保留原路径。

| 想做什么 | 怎么用 |
| --- | --- |
| 把 AI 回答放进飞书文档 | 复制后点好插入位置，按 **Ctrl + Alt + Shift + V** 清理格式并粘贴。想细调就选中历史记录按 **F2**。 |
| 反复使用同一条 Prompt | 左键点花瓣，选中记录按 **Ctrl + P** 固定。下次搜关键词，双击粘贴。默认保留最近 200 条，固定项另计。 |
| 给同事演示一个操作 | 按 **F1** 框选，画箭头、编号或打码。录 GIF 后点「结束复制」，可从历史预览和重贴。 |
| 开会或整理文件 | 按**鼠标中键**打开动作盘，选择防休眠、录音、批量重命名、文件夹预览或窗口置顶。 |

**标准版**　已带 Python、录音和批量改名。富文本编辑需要 WebView2。按提示补齐微软 VC++ x64 运行库，右键托盘「组件与更新」可安装 MP4、PDF 和 Word / PPT 组件。[安装说明](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/releases/tag/v0.1.3)

![用合成会议纪要演示统一调整标题层级、转为加粗正文并保留表格](docs/edit.gif)

[提议动作](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/issues/new?template=action.yml) · [报告问题](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/issues/new?template=bug.yml) · [讨论](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/discussions) · [贡献指南](CONTRIBUTING.md) · [构建](BUILD.md)

项目自有代码永久开源，采用 [MIT](LICENSE) 许可。组件见[第三方声明](THIRD_PARTY_NOTICES.md)。

[![Made with Slint](MadeWithSlint-logo-whitebg.png)](https://slint.dev/)
