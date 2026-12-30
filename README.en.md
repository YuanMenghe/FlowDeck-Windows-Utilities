# FlowDeck

**Built for everyday work in the AI era.** A Windows tray toolkit for cleaning up AI responses, pinning prompts, annotating screenshots, recording meetings and renaming files.

[Download Windows x64 beta](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/releases/download/v0.1.0-beta.1/FlowDeck-Windows-x64.zip) · [中文](README.md) · [User guide in Chinese](USER_GUIDE.zh-CN.md)

Extract the entire ZIP, run `FlowDeck.exe` and look for the flower in the system tray. Local clipboard history starts automatically. Pause it from the tray menu. This beta is unsigned.

| Task | Shortcut |
| --- | --- |
| Paste an AI response into a Feishu document | Place the caret and press **Ctrl + Alt + Shift + V**. To adjust headings first, select a clip and press **F2**. |
| Reuse a prompt | Click the tray icon, select a clip and press **Ctrl + P**. Search and double-click to paste. Pinned clips are separate from the default 200 recent items. |
| Explain a workflow | Press **F1** to annotate or redact a region. Record a GIF, choose **Copy GIF** and paste it again from history. |
| Record meetings or organize files | **Middle-click** to open actions for recording, batch rename, folder previews and always-on-top windows. |

The included editor requires WebView2. Audio recording, batch rename and other tools require Python 3.13 and additional dependencies. MP4 recording also needs FFmpeg. [Setup notes](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/releases/tag/v0.1.0-beta.1)

![Adjust heading levels and preserve tables in a sample meeting note](docs/edit.gif)

[Suggest an action](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/issues/new?template=action.yml) · [Report a bug](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/issues/new?template=bug.yml) · [Discussions](https://github.com/YuanMenghe/FlowDeck-Windows-Utilities/discussions) · [Contribute](CONTRIBUTING.md) · [Build](BUILD.md)

FlowDeck's own code will remain open source under [MIT](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md).

[![Made with Slint](MadeWithSlint-logo-whitebg.png)](https://slint.dev/)
