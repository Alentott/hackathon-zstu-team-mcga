> 历史开发指南。下文的端口和环境适用于开发脚本。日常启动和当前版本请看 [首页](README.md)。

# TraceReview · 可追溯复习

本地中文学习工具。在教材、课件和作业之间查证原文，用不同题目复测同一概念。结果不是正式成绩。演示课程是自编合成素材，不代表真实教学要求。

## 启动

从本目录执行。需要 Python 3.11（含 SQLite JSON 支持）和 Node 22.12+ / 24。首次安装需要联网下载锁定的依赖。macOS 26.6.2 上以 Python 3.11.15、Node 24.14.1、npm 11.12.1 验证了本地应用；本次安装 Python 依赖使用 uv。

```sh
python3.11 scripts/manage.py init
python3.11 scripts/manage.py build
python3.11 scripts/manage.py start
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。已安装并构建后，只需第三条命令。停止用 Ctrl+C。开发时保持后端开启，在第二个终端运行 `python3.11 scripts/manage.py dev`，打开 [http://localhost:5173](http://localhost:5173)。不要在一次演示中交替使用 localhost 和 127.0.0.1，浏览器会将它们视为不同站点。

Windows 候选命令：`py -3.11 scripts/manage.py init`、`py -3.11 scripts/manage.py build`、`py -3.11 scripts/manage.py start`。**未验证 Windows**，当前 PDF 工作进程使用 Unix `resource`，该平台尚需资源限制适配，不能作为 Windows 安装包交付。

## 使用

- 体验示例课程 → 5 分钟 → 开始复习 → 选 2、很确定 → 提交答案。点击教材引文，核对 PDF 第 3 页、印刷页 1；Esc 关闭。找错挑战可选。换题验证 → 选 1、很确定 → 继续 → 报告。15 分钟最多三站。
- 导入我的资料 → 命名课程 → 上传可复制文字的 PDF（每份 ≤10 MiB、100 页，每课最多 10 份），作业也可粘贴 ≤2 万字。只使用有权处理的资料。不支持加密、纯扫描件和 OCR。
- 查找原文 → 确认关联（勾选可信片段）→ 添加练习（2–6 项单选，确认正确项、依据与解析），保存首题后可在同一表单继续保存变式。自建题按录入答案判定。资料变更后需要重建路线；替换使受影响的题目和概念退役，需重新确认和录题。
- 工作台查证支持原文、局部规则推演、范围冲突和缺证提示，并非通用问答系统。示例可问「循环队列到底考不考？」。默认只用本地规则。无外链字体、CDN 或在线 PDF 服务。
- 本机打开右上角「设置」，可管理「模型服务 / 模型路由 / 用量统计」。保存密钥不会向服务商发请求。启用远程生成后，每次在线讲解或对齐仍需单独同意外发；取消则继续使用本地结果。公网模式不提供可编辑密钥入口。

## 模型配置

默认关闭远程生成。AI Store 按 OpenAI 兼容协议接入，默认 Base URL 为 `https://aistore.hztele.com.cn/v1`（已含 `/v1`，不要再拼一层）。短讲、对齐与检索改写使用 `Qwen3.8-flash`，复杂多前提题使用 `qwen3.7-plus`；独立复核默认关闭，拟用 `Deepseek-v4.1-flash`。这些模型 ID、端点和计费字段**尚未经授权实测**。

优先级：进程环境变量 > 本机已保存值 > 默认值。环境覆盖项在界面标为只读。程序不自动加载 `.env` 或 `.env.example`。macOS / Linux 示例：

```sh
export GENERATION_ENABLED=false
export MODEL_BASE_URL=https://aistore.hztele.com.cn/v1
export MODEL_API_KEY=
export FAST_MODEL_ID=Qwen3.8-flash
export REASONING_MODEL_ID=qwen3.7-plus
export REVIEW_MODEL_ID=Deepseek-v4.1-flash
export REVIEW_ENABLED=false
export MAX_TOKENS_PER_REQUEST=2800
export SESSION_DAILY_LIMIT=100
export GLOBAL_DAILY_LIMIT=1000
python3.11 scripts/manage.py start
```

本机也可不设环境变量，启动后在设置中填写 HTTPS 地址、模型和限额并保存。新密钥输入后保存即清空；系统凭据库可用时写入凭据库，否则仅本次进程内存有效并会提示。更换地址必须重新输入密钥。删除密钥后远程生成停止，本地查证和练习仍可用。

建议限额单位：`MAX_TOKENS_PER_REQUEST` 为单次请求预估 Token 预算（输入+输出，上限 2800）；`SESSION_DAILY_LIMIT` / `GLOBAL_DAILY_LIMIT` 为 UTC 自然日的外部调用次数。任一额度为 0 时远程生成不可用。关闭「启用远程生成」或删除密钥即回到离线模式。报价单位、货币和折扣时区未确认，界面不显示金额。

连接测试会区分三种身份结果。「精确匹配」表示返回 ID 与请求 ID 完全相同。「已核准别名」只在服务端已经核实该 Base URL 下的单向映射时出现，界面同时保留两个名字。「未启用此映射」表示服务有响应，但名字不同且没有这条映射：请到「模型路由」改成服务商的准确 ID。大小写、日期后缀和厂商前缀不会自动通过，应用也不会改写已保存的模型 ID。映射表在 `backend/app/services/model_identity.py`，仅对 https://aistore.hztele.com.cn/v1 启用用户核准的单向映射：请求 `Qwen3.8-flash`（大写 Q）→ 返回 `qwen3.8-flash`。请在模型路由中保持请求 ID 的大写 Q。该映射不适用于其他地址或版本，不会绕过结束原因、正文或证据校验。更改映射后重启后端。遇到格式错误请按测试提示核对 JSON、choices、正文、model 或 finish_reason。映射表仅在服务端维护；它不接受浏览器提交。更换地址或撤销映射后，旧的在线回答不再命中缓存。输出 Token 与请求上限不一致时，保留平台返回的用量，不据此提高预算。

## 数据与配置

独立复核使用 Deepseek-v4.1-flash 或其 -1017 版本时，默认请求 `thinking: {"type":"disabled"}`。这只是请求参数，AI Store 是否支持须实测；如平台拒绝该参数，启动前设 `DISABLE_REVIEW_THINKING=false`，程序不会自动重发。其他模型不传此参数。仅验收最终正文，不保存推理文本。

复核输出上限 `REVIEW_OUTPUT_TOKENS` 默认 256（可配 128–512）。先结算前一步输入及输出，已包含的推理 Token 不重复累加；若供应商报告更高总量，按较高值占用预算。缺少完整用量时保留预留量。扣除复核消息 UTF-8 字节估算后，剩余不足 128 则跳过请求、退回原文。总预算是本地调度限制，不保证网关严格执行输出上限。

在线复杂讲解的网络超时默认 45 秒，独立复核默认 30 秒，短讲与检索改写保持 15 秒。可在启动前设置进程环境变量 `COMPLEX_TIMEOUT_SECONDS`、`REVIEW_TIMEOUT_SECONDS`（各 1–120 秒）。这是各阶段的网络超时，不是整次问答的总时限。超时不自动重试，未核验的讲解不展示。

默认 `~/.local/share/TraceReview/`，内含 SQLite 及按随机文件名保存的 PDF。匿名会话有效期 24 小时，超期数据由后续请求或重启清理；清除浏览器 Cookie 会失去访问权。不要把它当作长期资料库。最近课程或课程页的垃圾桶按钮需再次确认，删除课程会移除该课文件、关联、作答、进度和用量。只有地图显示偏好保存在 localStorage。

`.env.example` 为字段参考，程序读取进程环境，不自动加载该文件。`APP_MODE=local` 默认，`desktop` 限本地主机，`test` 供隔离测试并忽略真实 Key，`public` 需明确 HTTPS `ALLOWED_ORIGINS`，禁止用户上传，且不注册模型管理接口。`DATA_DIR` 可指定仓库以外的持久目录。请勿提交密钥、学习资料或数据库。

## 开发与验证

`backend/app` 为 FastAPI 服务；`backend/migrations` 使用编号 SQL；`frontend/src` 为 React 19 + TypeScript；`scripts/build_demo.py` 只构建允许检索的资料，服务端题库独立。前端类型从 `contracts/openapi.json` 生成。修改接口后重新运行 schema 并审核差异。

```sh
python3.11 scripts/manage.py schema
python3.11 scripts/manage.py test
python3.11 scripts/manage.py build
backend/.venv/bin/python evaluation/run.py | backend/.venv/bin/python evaluation/score.py
cd frontend
npm run test:e2e
```

端到端使用 gstack `/browse` 本地二进制，可通过 `GSTACK_BROWSE` 指定路径。需已安装 Chromium 和已构建的 `frontend/dist`。缺少依赖会失败，不跳过。macOS 上若运行器改写了浏览器缓存路径，可设置 `PLAYWRIGHT_BROWSERS_PATH="$HOME/Library/Caches/ms-playwright"`。E2E 启动独立的回环服务并创建临时数据目录，不依赖常驻服务。

详见 [验收记录](docs/qa.md)、[运行与恢复](docs/runbook.md)、[项目交接](docs/handoff.md)。尚未发布公网版本或桌面安装包。
