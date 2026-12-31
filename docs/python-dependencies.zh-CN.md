# FlowDeck 的 Python 依赖与可选组件

适用于原生录音改造后的标准版源码。官网 Beta 2 的录音仍由 Python 调度。下表保留拆分前的体积基线，私人迁移和 Office 文档已改为按需安装。

## 哪些操作可以独立运行

只保留 FlowDeck.exe 和 tools/flowdeck-audio.exe 时，动作盘录音可写分轨 WAV。可选的 FFmpeg 负责封装和混音。两者都不需要 Python 或 pip。默认 Windows 构建用系统文件夹对话框选录音目录。托盘、动作盘唤起、普通剪贴历史和固定、基本截图标注、贴图、窗口置顶及 Windows OCR 也不依赖 Python。普通目录扫描依赖主程序及 Windows Forms 助手。富文本编辑器另需 WebView2，不能由此推断所有文本处理入口都已原生化。

## 体积估算

用 Python 3.13 执行 `python -B audit_python.py FlowDeck-Standard-x64.zip`。脚本对 ZIP 中每个成员按路径归组，统计压缩和展开数据，不包括 ZIP 头。对 53 份运行脚本逐个解析直接导入，包含条件导入，不执行脚本。动态加载、外部程序及系统组件还需按入口核对。下表按本机标准版构建四舍五入，单位 MiB。

|分组|压缩|展开|建议|
|---|---:|---:|---|
|CPython、标准库、原生 DLL 和其余公共文件|9.60|27.34|与 Tk 共享，最后再拆|
|Tk / Tcl|2.45|6.51|保留，现有编辑窗口依赖|
|Pillow|6.78|14.15|候选图像扩展，多个入口共用，先保证缺件提示和恢复|
|cryptography、cffi、pycparser|3.83|10.95|私人迁移扩展，导入和导出一起提供|
|pywin32|1.15|3.48|保留，资源管理器预填、Office 自动化需要|
|docx、pptx、openpyxl、et_xmlfile、xlsxwriter|1.03|4.35|Office 文档扩展，安装时补齐共享 lxml|
|PyAudioWPatch|0.09|0.24|保留为录屏的设备兼容后备|
|Mistune|0.06|0.20|可随思源模块走，单独下载收益小|
|应用 Python 源码|0.43|1.32|随主程序做版本匹配，避免只升级脚本|

单独拆私人迁移和 Office 库理论上可少约 4.85 MiB。移走 Pillow 后合计约 11.64 MiB，但必须先覆盖图片收藏、截图转文档、翻译和录屏的缺件场景。以上是归组估算，未计新增的安装器、签名或清单。保留当前重命名编辑器意味着默认提供完整重命名时仍要携带 Python 和 Tk，不能直接删除 runtime。

## 入口及归属

|功能|脚本或外部依赖|建议|
|---|---|---|
|公共窗口和分发|notes_ui、ui_theme、versions、file_formats|保留。notes_ui 在启动时就导入 Tk、siyuan 和 ui_theme，拆思源前要先解开公共导入|
|动作盘编辑、拖放和选中文本处理|layout_ui、layout_drop、slot_grid、text_flow|保留。使用已有动作和修改布局是不同路径|
|批量重命名、目录高级导出及旧版选区|rename_ui、tree_ui、selection、pywin32|保留原有可撤销编辑、异常恢复和选区保护|
|程序设置、依赖检查、普通配置迁移|doctor_ui、portable_ui|保留。检查组件缺失的入口需能独立启动|
|私人剪贴历史、截图与贴图导入导出|private_history、visual_transfer、cryptography、Pillow|加密库按需安装，可预先导出离线组件，缺件时不退回明文|
|录屏、录屏声音、录制后处理|video_record、app_audio、Pillow、PyAudioWPatch、FFmpeg|和动作盘录音分离。MP4 已可按需安装编码器，保留录屏的共享采集接口|
|飞书通知与虚拟副屏|desktop_ui、vdd、FeishuBanner.exe|专用扩展候选，状态与提权逻辑一起验收|
|思源及网页收藏、检索和导出|siyuan、note_import、note_export、note_search、webclip_ui、sharehtml、result_note、Mistune|按需加载网络和导出功能。密钥只留本机|
|PDF、Office、电子书与文档转换|pdf_local、convert_ui、convert_local、epub2mobi、office_current、office_parts、office_pdf、word_layout、word_reader、word_visibility|PDF 引擎和 lxml 已可选。Office、Pandoc、calibre 等沿用外部能力|
|表格、扫描、截图转文档|capture_doc、scan_local、scan_reader、scan_table、table_ui、table_review、cell_review|与 Pillow、Tesseract 及语言数据配套。图片文字识别和复杂文档识别分开处理|
|截图翻译、文档翻译与外部助手|capture_translate、overlay、codex_translate、doc_translate、document_handoff、harness、local_translate、text_translate、translate_ui、translation_draft|适合独立扩展。离线模型、CTranslate2、SentencePiece 不放标准包。外部服务保留用户确认|

## 拆包验收

1. 离线启动，无解释器时仍可停止录音并保存 WAV。已装 FFmpeg 时检查默认混音及各原轨时长。
2. 断网或取消安装后，原始文件、选区、草稿和密钥不变。不因缺件自动上传图片或文档。
3. 共享依赖只安装一次。卸载前核对使用方及文件摘要，不能误删其他组件的库。先验证新版 ZIP 可恢复，再发布新清单。
4. 分别测试干净安装、同目录已有组件、旧版配置迁移和缺件补装。只在实际测量下载体积与冷启动后再决定是否拆下一组。
