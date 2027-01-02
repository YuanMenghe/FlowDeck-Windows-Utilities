# FlowDeck

**Built for everyday work in the AI era.** A Windows tray toolkit for cleaning up AI responses, pinning prompts, annotating screenshots, recording meetings and renaming files.

[Download Windows x64 Standard](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/releases/download/v0.1.3/FlowDeck-Standard-x64.zip) · [中文](README.md) · [User guide in Chinese](USER_GUIDE.zh-CN.md)

Extract the entire ZIP, run `FlowDeck.exe` and look for the flower in the system tray. Local clipboard history starts automatically. Pause it from the tray menu. The app is unsigned.

From v0.1.3, right-click the tray icon → **Check for updates** to install a stable release in place and restart. You can disable the daily GitHub check in that dialog. For the first upgrade from older builds, keep the original path.

| Task | Shortcut |
| --- | --- |
| Paste an AI response into a Feishu document | Place the caret and press **Ctrl + Alt + Shift + V**. To adjust headings first, select a clip and press **F2**. |
| Reuse a prompt | Click the tray icon, select a clip and press **Ctrl + P**. Search and double-click to paste. Pinned clips are separate from the default 200 recent items. |
| Explain a workflow | Press **F1** to annotate or redact a region. Record a GIF, choose **Copy GIF** and paste it again from history. |
| Record meetings or organize files | **Middle-click** for Keep awake, recording, batch rename, folder previews and always-on-top windows. |

**Standard** includes Python, meeting recording and batch rename. The editor requires WebView2. Install Microsoft VC++ x64 if prompted. Right-click the tray icon for optional MP4, PDF and Word / PPT components. [Setup notes](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/releases/tag/v0.1.3)

![Adjust heading levels and preserve tables in a sample meeting note](docs/edit.gif)

[Suggest an action](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/issues/new?template=action.yml) · [Report a bug](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/issues/new?template=bug.yml) · [Discussions](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/discussions) · [Contribute](CONTRIBUTING.md) · [Build](BUILD.md)

FlowDeck's own code will remain open source under [MIT](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md).

[![Made with Slint](MadeWithSlint-logo-whitebg.png)](https://slint.dev/)
