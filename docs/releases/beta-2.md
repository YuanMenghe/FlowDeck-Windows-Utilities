## FlowDeck 标准版 · Windows x64

下载 **FlowDeck-Standard-x64.zip**，完整解压到可写目录，运行 **FlowDeck.exe**。这是未签名的公开测试版，可用同名 .sha256 文件核对下载。Source code 仅供开发者使用。

- **按鼠标中键**打开动作盘，试试录音、置顶窗口或批量重命名。
- **按 F1** 截图、批注或录制 GIF。
- **单击托盘花瓣**查看剪贴历史，按 Ctrl + P 固定常用 Prompt。按 Ctrl + Alt + Shift + V 清理并粘贴刚复制的文字。
- 首次启动可选择是否保存剪贴历史和登录启动。历史默认保留最近 200 条，固定另计，记录保存在当前 Windows 用户目录。GIF 再粘贴会产生本地临时文件。私人内容请按需关闭记录。

### 与 Beta 1 相比

已带 Python 3.13.17、录音和批量改名所需组件。缺少 [Microsoft VC++ x64](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) 时请按提示安装。富文本编辑依赖 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

右键托盘 → **组件与更新**，按需下载 MP4 编码器、PDF 引擎、Word / PPT 的 lxml。下载由你确认，适用上游许可。OCR 需另备 Tesseract 和语言数据，未提供完整离线包。录音测试使用模拟设备。未覆盖所有声卡和多显示器组合。

**从旧版升级**　先结束录音、退出原程序，再到新文件夹启动。不要覆盖旧文件夹。使用同一 Windows 账户时沿用原设置与历史。如已设置登录启动，请核对路径。

### English
Download **FlowDeck-Standard-x64.zip**, extract the entire archive and run **FlowDeck.exe**. Unsigned Windows x64 beta. Python and audio tools are included. Install Microsoft VC++ x64 if prompted. The editor needs WebView2. Right-click the tray icon for optional MP4, PDF and Office components. Stop recording and quit the previous version before switching folders.
