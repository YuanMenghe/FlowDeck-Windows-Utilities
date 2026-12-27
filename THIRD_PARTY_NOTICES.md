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
