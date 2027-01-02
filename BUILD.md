# Windows x64 构建与本地复核

## 从源码构建 Connect

在源码根目录使用 PowerShell 7、Python 3.13 x64（含 Tk）、Rust stable MSVC、rustfmt、Visual Studio C++ 构建工具和 .NET Framework 4.x。先按[构建与复现](USER_GUIDE.zh-CN.md#构建与复现)安装 requirements-ci.txt，再运行 `./ci.ps1`。已有 Cargo 依赖缓存时可用 `./ci.ps1 -Offline`。成品放在 target/packages。构建和测试不会发布版本。

录屏测试需要 PATH 中有支持 libx264 和 AAC 的 [FFmpeg](https://ffmpeg.org/download.html)。GitHub Actions 在运行器临时目录安装并核对固定版本，Connect 构建产物仍由使用者另备 FFmpeg。

## 可选富文本编辑器

在 Windows x64 上准备 Node.js 18 或更新版本、PowerShell 7 和系统 WebView2 Runtime。在源码根目录运行下方命令。脚本会下载并核验 WebView2 SDK，按锁文件安装 JavaScript 依赖，然后生成编辑器。

~~~powershell
./editor/build.ps1
~~~

把生成的整个 editor 目录复制到 FlowDeck.exe 同一级。打开剪贴历史，选中文字后按 F2 编辑排版好的副本，按 Shift+F2 打开纯文本编辑器。富文本组件按需启动。缺少组件或启动失败时，F2 会使用纯文本编辑器。

常规构建提供纯文本编辑入口。上述脚本单独构建富文本组件，源码归档也包含脚本及锁文件。

## 标准版、完整版与组件中心

组装公开标准版及下述四个离线 ZIP 后，用 `python -B verify_extensions.py target/packages/public/FlowDeck-Standard-x64.zip OUTPUT` 在临时目录验证取消补装、加密组件和三种 Office 文件往返。仅使用本地可信构建产物。

[运行时依赖盘点与拆包建议](docs/python-dependencies.zh-CN.md) 列出标准包的脚本、体积和可选组件。独立录音组件可用 `cargo test --manifest-path audio/Cargo.toml --locked` 验证。若 PATH 提供 ffmpeg 和 ffprobe，另运行 `cargo test --manifest-path audio/Cargo.toml --locked multitrack -- --ignored --nocapture`，只处理合成数据。

公开标准版需在下述本地组装后另运行 `python -B public_standard.py target/packages INPUT`，只使用 public 子目录中的 ZIP。INPUT 下放置 python.org/ftp/python/3.13.17/amd64/ 的 core、exe、lib、tcltk 四个 MSI，确认签名属于 Python Software Foundation 后用 msiexec /a 管理解包到全新的 INPUT/files。INPUT/notices 按脚本列出的上游地址及文件名准备。脚本校验输入归档和许可摘要，重新生成内置组件清单。不得直接发布本地组装版。

先用 ci.ps1 构建 Connect，再构建富文本编辑器。以下命令从同一版本的产物组装三个独立目录式 ZIP。标准版和完整版还需要本机准备与 compact-dependencies.json 完全匹配的离线组件源。

~~~powershell
python -B bundle_editor.py target/packages target/rich-editor/editor
python -B build_editions.py target/packages ../compact-dependencies-x64.zip
~~~

标准版包含工具运行环境、录音和文档编辑，完整版额外提供私人迁移、Office 文档、lxml、FFmpeg、Tesseract 中英文数据和 PyMuPDF。两版仅供本地组装测试，未自动上传。公开分发前应更新受维护的运行时，并逐个核对组件许可、对应源码和声明。构建不会搜集个人历史、账户或设置。

将 optional-wheels.json 中的 wheel 按原文件名放进 WHEELS 目录，运行 `python -B build_editions.py --test --extensions WHEELS OUTPUT`。测试在临时目录检查下载包摘要和组件文件清单，验证安装、导出、卸载、离线恢复及共享依赖保护，并在 OUTPUT 生成配套的四个离线 ZIP。不要直接把 wheel 全部解压进 runtime。

新组合包首次启动时可选择是否保存剪贴历史、是否登录启动。右键花瓣打开「组件与更新」，可校验、从匹配的离线包导入、卸载可选组件。FFmpeg 和 PyMuPDF 的下载由用户确认，分别从 GitHub 的 GyanD 构建和 PyPI 获取，按 SHA-256 校验。OCR 目前需要从配套完整 ZIP 导入。不同版本或已被改动的文件不会自动覆盖。

v0.1.3 起，Rust 托盘每天首次启动调用一次 Setup 查询 GitHub Releases，可在更新窗口关闭。只接受匹配版型、版本更高且带 SHA-256 的非草稿正式版。用户确认后 Setup 校验 ZIP、解压到安装目录内的独立暂存区。Rust 再检查占用，临时复制自身作为更新器，备份同名文件、最后替换主程序，等待新版托盘的版本回执。未覆盖的可选组件保留。启动失败时回退文件；突然断电或回退期间磁盘故障可能需要从暂存区的 backup 手动恢复。不会重建登录任务或重置用户资料。

发版要同步 Cargo.toml、Cargo.lock、src/FlowDeckSetup.cs 的 Version、版本测试以及下载链接。保留稳定版 ZIP 名和 edition.txt。保持 src/updates/install.rs 的启动回执协议向后兼容，更新器来自升级前的版本。可用 `python -B build_editions.py --test --stage-package PATH_TO_STANDARD_ZIP` 验证完整标准包解压。

## 从 Connect 和独立组件组装 Compact

先运行上面的 Connect 构建。准备可信的 Windows x64 组件目录或仅含组件的 ZIP，根层包括 runtime、ocr 和 tools。这些第三方文件需另备，源码包只附 compact-dependencies.json 清单。清单按文件记录长度和 SHA256。目录模式只读取清单中的文件，ZIP 模式还拒绝额外成员。不要把个人数据放入构建目录。此流程不依赖上一版 FlowDeck，不安装本地翻译模型。

在源码根目录使用装有 pywin32、Pillow 和打包依赖的 Python。先核对 Connect 的 SHA256 与本次构建记录一致。以下示例使用已有的 target/packages 目录和源码目录外的独立组件包。

~~~powershell
$core = "target/packages/FlowDeck-Connect.zip"
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $core).Hash
python -B -X utf8 portable_compact.py --components ../compact-dependencies-x64.zip --connect $core --connect-sha256 $hash --out target/packages/FlowDeck-Compact.zip
~~~

输出路径和同名 JSON 必须为空。构建后会自动解压临时副本，运行 OCR、PDF、文档、截图校对、合成录屏和内存检查。组件缺失或摘要不符时先修复输入，无需修改校验清单来绕过检查。升级组件时请先核实来源与许可，再更新清单并复验。

## 直接组装 Personal 个人包

用本地已核实的组件从新编译的主程序直接组装，无需早期 FlowDeck 成品或补丁。先完成上面的 Connect 构建。选用完整安装的 Windows x64 CPython 3.13，需含 Tk、DLLs 和标准库。在同一 Python 环境安装 Pillow 13.0.0、pywin32 312、ctranslate2 4.8.2、PyMuPDF 1.27.2.3、numpy 2.5.5、PyYAML 6.0.3、openpyxl 3.1.2、et_xmlfile 2.0.0、python-pptx 1.0.2、xlsxwriter 3.2.9。保留安装元数据与许可证文件。

在 PATH 中提供 Tesseract、objdump 和 Rust 工具链。Tesseract 同目录应含所需 DLL、doc/LICENSE 及 tessdata 下的 chi_sim、eng 和 configs/tsv。以下示例用源码目录旁的 local-components 存放本地输入。路径也可显式指定到其他磁盘。

- wheels 放置 portable_basic.py 中 WHEELS 列出的七个原版 wheel 和 mistune-3.4.0-py3-none-any.whl，构建时核对摘要。
- translation 放置双向模型、词表、SentencePiece 绑定及许可文件。使用 package.py 的 add_models 所列布局，zh-en 子目录对应中译英。
- ffmpeg 目录内需要 bin/ffmpeg.exe、LICENSE 和 README.txt。使用支持 libx264 与 AAC 的 Windows x64 版本。
- audio 是 Windows Python 3.13 x64 的 PyAudioWPatch 0.2.12.9 安装目录，应包含扩展、包目录以及 dist-info/RECORD。

```powershell
$parts = (Resolve-Path ../local-components).Path
python -B -X utf8 portable_personal.py --exe ./target/release/flowdeck-abc.exe --wheels "$parts/wheels" --models "$parts/translation" --ffmpeg-root "$parts/ffmpeg" --audio-runtime "$parts/audio" --out ../FlowDeck-Personal.zip
```

选择尚未使用的输出路径。构建会在临时目录运行新程序及本地组件，做隔离启动、录屏、PDF、OCR 和翻译检查，成功后保存 ZIP 和同名 JSON。工具不下载依赖，不从用户配置读取 API 密钥。个人包仅供自用，第三方组件与模型的再分发条件需要分别审核。

### 一次构建三个候选包

在上方组件齐备后，可改用以下命令。输出位置必须是尚不存在的目录，父目录需要可写。

```powershell
python -B -X utf8 portable_personal.py --exe ./target/release/flowdeck-abc.exe --wheels "$parts/wheels" --models "$parts/translation" --ffmpeg-root "$parts/ffmpeg" --audio-runtime "$parts/audio" --suite --out ../RC449
```

此模式保留同一次构建的源码包、Connect 和 Personal。通过内置样本、共享文件和许可材料检查，生成 distribution.json、notices.json 和换机脚本后，才将临时成品目录改名为目标名称。无需重复执行生成清单、脚本的命令。完整回归和第三方许可审核仍需单独完成。

## 新电脑上实跑离线样本

维护者核对三包并生成 distribution.json 后，在源码根目录执行 `python -B make_move_check.py ../RC442`，最后一项改为实际成品目录。脚本从构建工具提取相同的测试用例，生成与本次 Personal 摘要绑定的 FlowDeck-MoveCheck.ps1，已有文件不会覆盖。

将可信的 FlowDeck-MoveCheck.ps1 和 FlowDeck-Personal.zip 两个文件放在新电脑同一目录下。在该目录运行 `powershell.exe -NoProfile -File .\FlowDeck-MoveCheck.ps1`。无需 Python、Office 或管理员权限。若设备策略禁止运行脚本，请保留现有策略。脚本使用临时解压副本及隔离配置，运行合成视频、静音混音、扫描 PDF、双向文档翻译和格式回读。结束清理，成功返回 0，失败返回非零。请留约 1 GB 临时空间。当前测试不覆盖全局热键、实际录音设备、Office 原生排版或 NAS。

## 维护者完整回归

在成品目录的 FlowDeckHistory 子目录解开相应源码，从这个子目录执行测试。上级需有匹配的 FlowDeck-Personal.zip 和构建产生的 FlowDeck-Personal.json。迁移测试还会运行可信的历史版本 FlowDeck-Basic.zip 和 FlowDeck-Basic-MSVC.zip，需放在上级目录。复查迁移报告时仍需这两个文件。它们仅用于跨版本测试，个人使用和从零构建均不需要。

先确认当前窗口能运行 `cargo test --release --offline --no-run`，两项缓存验证需要 Rust 测试程序。完整测试还使用本机浏览器、文档转换工具、模型与 CLI。请在专用测试环境中运行。最后两行用于安装了 Word、PowerPoint 和 Excel 的电脑，倒数第二行会启动 Office 处理样本。只执行最后一行会检查现有证据，不会生成缺少的测试数据。

```powershell
python -B -X utf8 verify_personal_release.py --run all
python -B -X utf8 verify_office_roundtrip.py --personal --office
python -B -X utf8 verify_personal_release.py --check-office
```

若仅缓存测试缺少工具，请配置好当前窗口的 Cargo 环境后执行 `python -B -X utf8 verify_personal_release.py --run cache local-cache`，之后再核对 Office。缓存测试分别使用模拟服务和真实离线模型。思源与外部 AI 调用使用本机模拟服务。

## 复核 439 个人包

个人包含第三方运行库、OCR、离线模型和录屏组件。仅使用自己已核实来源的文件。下述步骤复用已有本地组件，不能单靠源码还原这些组件。不要将这些包或用户数据放进 Git 仓库。

在源码目录的上一级准备 RC435、RC439 两个目录，分别存放 435 完整包和 439 累计更新。合并工具会执行生成包中的程序进行隔离测试，须使用可信的原件和校验值。需要安装 pywin32 和 Pillow。请使用新的输出名。

```powershell
python -B -X utf8 portable_personal.py --base ../RC435/FlowDeck-Personal.zip --sha256 1ec8d716af6824a613cfcf69ada76480af07f00293ba8fe942d3fed47497c9f5 --patch ../RC439/FlowDeck-435-to-439.zip --patch-sha256 cf2a79ae0ce9beccbd066a27805f771add80c3cf7083b571a058745c2a261eb9 --out ../RC439/FlowDeck-Personal.zip
```

脚本核对输入摘要、更新清单和许可文件，逐个验证合并后的成员，再测试录屏、启动和翻译进程退出。参考成品 SHA256 为 `1dab0410e360e9df47dde6433350deb796cd0acdc94f923213b0d24e6013231f`。不同 Python 或压缩库版本可能生成不同的 ZIP 字节，差异须另行查明。

## 离线校验

如果交付目录只有源码、Personal、Compact 三个 ZIP 及其 distribution.json，请在带新版核验脚本的源码根目录运行 `python -B audit_release.py ../RC523 --portable-pair --report ../RC524/report.json`。替换为实际路径，报告目录须存在，报告文件须为新文件。此模式不需要 Connect 运行包。对照本地锁文件、许可文件和内嵌截图脚本时允许 Windows 换行差异，包间共享文件和依赖声明仍按原始字节核对。清单本身应来自可信渠道，检查无法证明二进制来源或再分发权限。

在首次验证新版三个包并保存 distribution.json 后，使用 `python -B audit_release.py ../RC444` 生成 notices.json。将最后一项改成实际成品目录。该检查按 Windows MSVC 完整包核对共享声明、Rust 依赖清单、CTranslate2、PyAudioWPatch、FFmpeg、OCR、PDF 和模型文件。旧版不含新增的署名文件，不能套用新版检查。核对文件不能证明已取得再分发授权。

发布前应在公开页面复核 [Slint 署名](https://slint.dev/legal/royalty-free/)，另外核对 [PyMuPDF 许可选项](https://pymupdf.readthedocs.io/en/latest/about.html)、[FFmpeg 构建与对应源码](https://ffmpeg.org/legal.html)、运行库、模型和其他第三方依赖。自有代码的 MIT 声明不改变这些条件。个人包不自动上传。

把 FlowDeck-Connect-source.zip、FlowDeck-Connect.zip 和 FlowDeck-Personal.zip 放进同一目录。以下命令仅使用 Python 标准库读取文件，不解压或运行包中程序。

```powershell
python -I -B -X utf8 verify_distribution.py ../RC439 --check ../RC439/distribution.json
```

维护者可在首次独立核实三个包后，使用 `--create 新清单.json` 保存摘要，已有文件不会覆盖。注意保留可信清单原件。同目录的清单用于排查损坏与版本混用，无法证明文件来源。脚本逐文件比较三个包的共享内容，检查 Personal 是否包含同版主程序和助手。源码 ZIP 不含三个编译后的 EXE，源码与二进制对应关系还需结合构建记录核对。第三方分发条件需单独审查。
