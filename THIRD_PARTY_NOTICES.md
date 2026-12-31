# 第三方声明

FlowDeck 自有代码按 [MIT 许可证](LICENSE) 发布。第三方材料保留各自的许可条件。

| 组件 | 用途及许可 |
| --- | --- |
| Slint 1.13.1 | Rust 界面组件。FlowDeck 使用 [Slint Royalty-free 2.0](https://slint.dev/legal/royalty-free/) 的桌面应用署名方式，仓库首页展示上游提供的徽章。再分发应用时请按所选 Slint 许可保留对应署名和声明。 |
| epub2mobi | 仓库内的固定版本转换器由 Andrea Baresi 编写，按 MIT 使用。[上游源码](https://github.com/hyle/epub2mobi/tree/5aea31b59fa486344c18f4e3184a76c156d0ddaf) · [许可原文](src/epub2mobi.LICENSE) |
| Rust 依赖 | 主程序与录音助手使用锁定的依赖版本。原文和来源索引见 [third_party/rust](third_party/rust) 与构建生成的 `FlowDeck-Rust-notices.zip`。 |
| PyMuPDF | 可选的 PDF 处理依赖，按 [AGPL 或商业许可](https://pymupdf.readthedocs.io/en/latest/about.html) 提供。源码仓库不包含它的二进制。另行分发包含该依赖的组合包时，需满足适用的许可义务。 |
| FFmpeg | 录屏使用用户提供的独立程序。实际构建配置决定 [FFmpeg 的许可条件](https://ffmpeg.org/legal.html)。仓库不分发现有便携包里的 FFmpeg。 |
| 富文本编辑 | 可选组件使用 [WebView2 SDK](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3405.78)、[Marked](https://github.com/markedjs/marked)、[DOMPurify](https://github.com/cure53/DOMPurify) 及构建工具 [esbuild](https://github.com/evanw/esbuild)。构建输出附带 WebView2、Marked 和 DOMPurify 的许可文件。 |

Everything、Microsoft Office、Tesseract、思源、可选云翻译等集成使用本机程序或服务接口。使用这些集成时请遵守各自的许可和服务条款。

## Windows 标准版 v0.1.0 可选组件

Pillow 13.0.0 与 Mistune 3.4.0 分别随图片处理和思源网页组件按需安装。基础包保留对应许可证文本。

私人迁移（cryptography、cffi、pycparser）与 Office 文档（python-docx、python-pptx、openpyxl、et_xmlfile、XlsxWriter、共享 lxml）改为用户按需安装。版本和上游下载摘要见 optional-wheels.json。各组件沿用各自许可证。

## Windows 标准版 v0.1.0 运行环境

包内 CPython 3.13.17 取自 Python Software Foundation 的 Windows x64 发布，保留用于工具窗口的标准库子集、Tk 和扩展，使用独立的 python313._pth 搜索路径。许可见 runtime/LICENSE.txt。Python 自带的 OpenSSL、Tcl/Tk、Expat、zlib 和 bzip2 等声明见 runtime/notices 和 tcl/tk8.6。录音使用 PyAudioWPatch、PyAudio 及 PortAudio，参见 pyaudiowpatch 源文件、对应 dist-info 和 runtime/notices。Pillow、Mistune 许可单列在 runtime 下，其他 Python 依赖保留各自 dist-info 内的许可。

微软 VC++ 运行库由系统提供。标准版不分发 lxml、FFmpeg、PyMuPDF、Tesseract 或翻译模型。额外下载由用户发起，各组件适用各自的许可。
