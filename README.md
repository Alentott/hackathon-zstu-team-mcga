# TraceReview · 可追溯复习

上传一章教材，查到原文和页码，再用一道变式题检查自己是否真正掌握。**无需 API Key 即可体验本地复习。**

| 选择版本 | 下载运行包 | 适合谁 | 源码 |
| --- | --- | --- | --- |
| **v0.00.3 · AI 导图** | [下载本地运行包](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/download/v0.00.3/TraceReview-v0.00.3-Local.zip) | 独立体验版 · 双模式对话、思维导图、证据核验。默认端口 8034 | [源码](https://github.com/Alentott/hackathon-zstu-team-mcga/tree/v0.00.3) · [版本说明](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v0.00.3) |
| **V1 正式版** | [下载 V1 · 1.0.0](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/download/v1.0.0/TraceReview-v1.0.0-Local.zip) | 首次体验、手动关联教材与练习、错题复测 | [V1 源码](https://github.com/Alentott/hackathon-zstu-team-mcga/tree/v1.0.0) |
| **V2 Beta** | [下载 V2 · 2.0.0-beta.3](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/download/v2.0.0-beta.3/TraceReview-v2.0.0-beta.3-Local.zip) | 导入 PDF、Word 和 PowerPoint，批量确认知识点。Office 需 LibreOffice | [V2 源码](https://github.com/Alentott/hackathon-zstu-team-mcga/tree/v2.0.0-beta.3) |

体验导图时请选择 **v0.00.3** 并打开 [8034](http://127.0.0.1:8034/)，进入课程后点击「AI 导图 → 查看示例」。独立数据目录为 `~/.local/share/TraceReview/v003`。

当前代码为 **v1.0.0**。正式版 · 本地查证、手动关联知识点、错题换题复测。

## 三步启动

1. 安装 [Python 3.11](https://www.python.org/downloads/)。选择上表的 **Local.zip**，完整解压到可写目录。包中已构建前端，首次安装 Python 依赖需要联网。
2. macOS 双击 **Start.command**，或在包含 `start.py` 的目录打开终端执行以下命令。Linux 需要 venv 支持。原生 Windows 暂不支持 PDF 工作进程，可尝试 WSL2 Ubuntu。当前仅在 macOS 验证。
3. 等待自动打开浏览器。选「体验示例课程」→「5 分钟」→ 提交答案 → 查看教材引文 → 换题验证。示例为自编素材。按 Ctrl+C 停止，下次用相同命令启动。

```sh
python3.11 start.py
```

| 版本 | 本机地址 | 默认数据目录 |
| --- | --- | --- |
| V1 | [打开 V1](http://127.0.0.1:8021) | `~/.local/share/TraceReview/v1` |
| V2 Beta | [打开 V2](http://127.0.0.1:8022) | `~/.local/share/TraceReview/v2-beta` |

各版可以并存。请保留原始教材，**浏览器会话有效期约 24 小时，过期后课程可能被清理**。请勿将两个版本的 `DATA_DIR` 指向同一目录。回退到 V1 时打开 V1 原目录即可。

- 端口被占用时执行 `python3.11 start.py --port 8030`。后台终端可加 `--no-browser`。
- 安装中断可执行 `python3.11 start.py --repair --install-only`，完成后正常启动。
- 只导入有权使用的文字版 PDF，建议先试一章。每份最多 10 MiB、100 页。扫描件暂不支持 OCR。V2 的页码、候选概念和题目需要对照原文确认。
- 在线讲解可选。在本机「设置 → 模型服务」填写自己的 OpenAI 兼容 Base URL 和密钥，检查路由后按提示逐次授权。请勿提交密钥或公开个人教材。仅在本机使用此启动器。

## 本地 API 与开发

在运行服务后，另开终端查看状态和版本。各版均使用 `/api/v1`。

```sh
curl -fsS http://127.0.0.1:8021/api/v1/health
```

[接口契约](https://github.com/Alentott/hackathon-zstu-team-mcga/blob/v1.0.0/contracts/openapi.json) · [开发指南](https://github.com/Alentott/hackathon-zstu-team-mcga/blob/v1.0.0/DEVELOPMENT.md) · [第三方说明](https://github.com/Alentott/hackathon-zstu-team-mcga/blob/v1.0.0/THIRD_PARTY_NOTICES.md)

开发者可下载对应源码，安装 Python 3.11 和 Node.js 24。在干净源码目录运行 `python3.11 start.py` 会自动构建缺失的前端。修改前端后请重新构建。开发测试使用以下命令。

```sh
python3.11 scripts/manage.py init
python3.11 scripts/manage.py test
python3.11 scripts/manage.py build
```

## 历史版本

[Beta 2 运行包](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v2.0.0-beta.2)

[Beta 1](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v2.0.0-beta.1) · [Beta 3 更新记录](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v2.0.0-beta.3)

[全部发行记录与 SHA-256 文件](https://github.com/Alentott/hackathon-zstu-team-mcga/releases) · [v0.00.2](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v0.00.2) · [v0.00.1](https://github.com/Alentott/hackathon-zstu-team-mcga/releases/tag/v0.00.1)
