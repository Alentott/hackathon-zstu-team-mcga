# TraceReview v0.00.3 · 依赖与素材登记（本地运行包）

下列均为本次引入，未修改上游源码。版本以 `backend/requirements.txt`、`frontend/package-lock.json` 为准。许可凭证是对应发行包的许可文件和上游声明；本清单不是逐项法律审查。对外分发前需附完整许可证、版权声明、间接依赖及二进制资源清单。

- [FastAPI 0.168.3](https://pypi.org/project/fastapi/0.168.3/) · MIT · HTTP 接口。
- [Pydantic 2.14.4](https://pypi.org/project/pydantic/2.14.4/) · MIT · 数据校验。
- [Uvicorn 0.58.0](https://pypi.org/project/uvicorn/0.58.0/) · BSD-3-Clause · 服务启动。
- [python-multipart 0.0.37](https://pypi.org/project/python-multipart/0.0.37/) · Apache-2.0 · 表单上传。
- [pypdf 7.4.1](https://pypi.org/project/pypdf/7.4.1/) · BSD-3-Clause · PDF 解析。
- [ReportLab 4.4.5](https://pypi.org/project/reportlab/4.4.5/) · BSD · 合成 PDF 制作。使用标准 CID 字体引用 STSong-Light，未复制系统字体文件。
- [HTTPX 0.28.1](https://pypi.org/project/httpx/0.28.1/) · BSD-3-Clause · OpenAI 兼容模型请求。禁止自动重试和跟随跨域重定向。
- [keyring 25.6.0](https://pypi.org/project/keyring/25.6.0/) · MIT · 本机系统凭据库。不可用时不回退到明文文件。
- [pytest 9.2.0](https://pypi.org/project/pytest/9.2.0/) · MIT · 测试。
- [React 与 React DOM 19.2.4](https://github.com/facebook/react) · MIT · 前端。
- [Lucide React 0.562.0](https://lucide.dev/license) · ISC、部分 Feather 图标 MIT · 界面图标。
- [PDF.js 5.4.624](https://github.com/mozilla/pdf.js) · Apache-2.0 · PDF 读取、worker。CMaps、standard_fonts、WASM 和 ICC 资源以 `pdfjs-dist` 对应目录随附的独立许可为准，构建时复制到 `/pdfjs/`。
- [Vite 7.3.8](https://vite.dev/)、[@vitejs/plugin-react 5.1.2](https://github.com/vitejs/vite-plugin-react)、[openapi-typescript 7.10.1](https://openapi-ts.dev/)、[Vitest 4.1.12](https://vitest.dev/)、[jsdom 27.3.0](https://github.com/jsdom/jsdom)、[React Testing Library 16.3.1](https://testing-library.com/)、[类型声明](https://github.com/DefinitelyTyped/DefinitelyTyped) · MIT · 开发与测试。
- [TypeScript 5.9.3](https://www.typescriptlang.org/) · Apache-2.0 · 编译检查。
- [Mind Elixir 6.0.3](https://github.com/SSShooter/mind-elixir-core) · MIT · Copyright (c) 2019 DjZhou · 导图树布局、折叠、缩放与选中。引入日期 2026-12-20。仅使用 npm 发行包，未 fork 引擎。
- [ebook-to-mindmap](https://github.com/SSShooter/ebook-to-mindmap) 提交 `eda553a09649ac73158465a6df4e05e0446e4e6c` · MIT · Copyright (c) 2025 Dexter Chow · 仅参考初始化、选中事件与下载交互，未引入其密钥处理、整书上传或前端框架。引入日期 2026-12-20。

本地 Python 包许可位于相应 `*.dist-info`，前端许可位于 `node_modules` 对应包内。系统 SQLite 经 Python 标准库调用。gstack `/browse` 为外部测试工具，不随应用分发。

品牌标记、资料拆解图、空态图为本项目自绘 SVG。样课来自用户提供的 v1 合成资料区，未引入外部课件、公开数据集、其他产品源码或截图。实际授权归属与参赛署名待团队确认。

运行时可按用户配置调用 AI Store（`https://aistore.hztele.com.cn/v1`，OpenAI 兼容）。该服务不随应用分发，密钥由操作者本机保存。本次交付未获授权做真实联调，端点、模型权限和计费字段仍待确认。

Office 导入扩展调用用户本机安装的 [LibreOffice](https://www.libreoffice.org/about-us/licenses/) 命令行工具（MPL 2.0 等），不随包分发其二进制或系统字体。
