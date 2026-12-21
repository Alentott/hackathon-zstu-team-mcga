# TraceReview · 可追溯复习

上传一章教材，查到原文和页码，再用一道变式题检查自己是否真正掌握。**无需 API Key 即可体验本地复习。**

| 选择版本 | 下载运行包 | 适合谁 | 源码 |
| --- | --- | --- | --- |
| **v0.00.3 · AI 导图** | [下载本地运行包](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/download/v0.00.3/TraceReview-v0.00.3-Local.zip) | 独立体验版 · 双模式对话、思维导图、证据核验。默认端口 8034 | [源码](https://github.com/Alentott/hackathon-zstu-team-mcga/tree/v0.00.3) · [版本说明](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v0.00.3) |
| **V1 正式版** | [下载 V1 · 1.0.0](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/download/v1.0.0/TraceReview-v1.0.0-Local.zip) | 首次体验、手动关联教材与练习、错题复测 | [V1 源码](https://github.com/Alentott/hackathon-zstu-team-mcga/tree/v1.0.0) |
| **V2 Beta** | [下载 V2 · 2.0.0-beta.3](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/download/v2.0.0-beta.3/TraceReview-v2.0.0-beta.3-Local.zip) | 导入 PDF、Word 和 PowerPoint，批量确认知识点。Office 需 LibreOffice | [V2 源码](https://github.com/Alentott/hackathon-zstu-team-mcga/tree/v2.0.0-beta.3) |

体验导图时请选择 **v0.00.3** 并打开 [8034](http://127.0.0.1:8034/)，进入课程后点击「AI 导图 → 查看示例」。独立数据目录为 `~/.local/share/TraceReview/v003`。

当前代码为 **v0.00.3**。支持逐步授权的 AI 导图、课程对话及来源核对。详见 [完整更新说明](CHANGELOG-v0.00.3.md)。

## Beta 3 · 导入 Office 资料

教材、课件和作业均可以上传 .pdf、.ppt、.pptx、.doc 和 .docx。作业仍可粘贴文字。

- 原生 PDF 不需要 Office 软件。Word 和 PowerPoint 需在运行后端的电脑安装 [LibreOffice](https://www.libreoffice.org/download/download-libreoffice/)（Writer 和 Impress）及合适的中文字体。支持系统 PATH、macOS 标准安装位置、或设置环境变量 TRACEREVIEW_SOFFICE 为 soffice 可执行文件的绝对路径。macOS 的 Start.command 也可复用已安装的本地 Codex 运行环境中的转换器。
- 使用本机临时目录转为 PDF，原文件请自行保留。按原始文件内容去重。引用、高亮和页序指向 PDF 预览。字体替换、分页、隐藏幻灯片、备注、动画和公式可能与原件不同，版式敏感时请从原软件导出 PDF。
- 原文件及转换结果各限 10 MiB，最多 100 个 PDF 页面，超时 40 秒。仅处理可信文档，转换进程并非安全沙箱。加密、宏文件和纯图片扫描件请先处理成文字版 PDF。文件转换不使用在线模型。公网模式保持仅样课。

## 三步启动

1. 安装 [Python 3.11](https://www.python.org/downloads/)。选择上表的 **Local.zip**，完整解压到可写目录。包中已构建前端，首次安装 Python 依赖需要联网。
2. macOS 双击 **Start.command**，或在包含 `start.py` 的目录打开终端执行以下命令。Linux 需要 venv 支持。原生 Windows 暂不支持 PDF 工作进程，可尝试 WSL2 Ubuntu。当前仅在 macOS 验证。
3. 等待自动打开浏览器。选「体验示例课程」→「5 分钟」→ 提交答案 → 查看教材引文 → 换题验证。示例为自编素材。按 Ctrl+C 停止，下次用相同命令启动。

```sh
python3.11 start.py
```

| 版本 | 本机地址 | 默认数据目录 |
| --- | --- | --- |
| v0.00.3 | [打开 AI 导图版](http://127.0.0.1:8034) | `~/.local/share/TraceReview/v003` |
| V1 | [打开 V1](http://127.0.0.1:8021) | `~/.local/share/TraceReview/v1` |
| V2 Beta | [打开 V2](http://127.0.0.1:8022) | `~/.local/share/TraceReview/v2-beta` |

各版可以并存。请保留原始教材，**浏览器会话有效期约 24 小时，过期后课程可能被清理**。请勿将两个版本的 `DATA_DIR` 指向同一目录。回退到 V1 时打开 V1 原目录即可。

- 端口被占用时执行 `python3.11 start.py --port 8030`。后台终端可加 `--no-browser`。
- 安装中断可执行 `python3.11 start.py --repair --install-only`，完成后正常启动。
- 只导入可信且有权使用的文字版 PDF、Word 或 PowerPoint，建议先试一章。每份最多 10 MiB、100 页。扫描件暂不支持 OCR。V2 的页码、候选概念和题目需要对照原文确认。
- 在线讲解可选。在本机「设置 → 模型服务」填写自己的 OpenAI 兼容 Base URL 和密钥，检查路由后按提示逐次授权。请勿提交密钥或公开个人教材。仅在本机使用此启动器。

## 本地 API 与开发

在运行服务后，另开终端查看状态和版本。各版均使用 `/api/v1`。

```sh
curl -fsS http://127.0.0.1:8034/api/v1/health
```

[接口契约](https://github.com/Alentott/hackathon-zstu-team-mcga/blob/v0.00.3/contracts/openapi.json) · [开发指南](https://github.com/Alentott/hackathon-zstu-team-mcga/blob/v0.00.3/DEVELOPMENT.md) · [第三方说明](https://github.com/Alentott/hackathon-zstu-team-mcga/blob/v0.00.3/THIRD_PARTY_NOTICES.md)

开发者可下载对应源码，安装 Python 3.11 和 Node.js 24。在干净源码目录运行 `python3.11 start.py` 会自动构建缺失的前端。修改前端后请重新构建。开发测试使用以下命令。

```sh
python3.11 scripts/manage.py init
python3.11 scripts/manage.py test
python3.11 scripts/manage.py build
```

## 历史版本

[Beta 2 运行包](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v2.0.0-beta.2)

[Beta 1](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v2.0.0-beta.1) · Beta 2 修复了候选知识点的章节分组与跨页选择，并支持在找原文和讲解模式下本地回答「栈在书里是怎么定义的？」。

[全部发行记录与 SHA-256 文件](https://github.com/Alentott/hackathon-zstu-team-mcga/releases) · [v0.00.2](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v0.00.2) · [v0.00.1](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v0.00.1)
