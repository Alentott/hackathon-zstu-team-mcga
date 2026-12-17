# TraceReview 1.0 · 首次交接

2026-12-16 11:57–12:11 PST；基线为 `docs/spec` v1 和 `docs/fixtures` 合成样课。项目目录独立，原任务书目录未改动。Git 初始化时沙箱两次拒绝 `.git/info` 写入，尚无可引用提交；未发布、未推送。

本轮按用户“Build an app”请求并行完成本地可用链路：

- S00–06：`backend/app`、`backend/migrations/001…003`、`backend/fixtures/demo` 与 `scripts/build_demo.py`。`create_app()` 注入配置、时钟与测试网关。`seed_demo` 按文件摘要、页序和精确原句建课；每次创建新 ID，不能复用旧浏览器中的示例 ID。`services.runs.current` 和 `services.report.report` 为状态与报告来源。
- S07–08 部分：`services/router.py`、`evidence_gate.py` 等仅启用本地检索与可核算推演。测试适配器检验限额、计量、严格摘录和缓存。平台协议、在线重写、远程对齐、多模型复核及真实报价未联调。
- S09–12：`frontend/src`，同源 REST、课程导入、题目、PDF 原页、轴测图与清单、复测、查证、用量和删除。正式运行未开放外发授权入口。变式需在保存首题后于当前编辑器继续添加。无 WebGL 自由旋转。
- S13–15 部分：`scripts/manage.py`、`.github/workflows/check.yml`、`evaluation`、`tests/e2e` 和本地交付记录。未在托管 CI 执行，未制作比赛文档、安装包或视频。

接口索引：`contracts/openapi.json` → `frontend/src/api/schema.d.ts`。保留 v1 字段，扩充 `feedback.choice_id/choice_text`、`run.has_retest`、`report.stale`、可选的上传 `revision`；旧版证据回放返回 409。替换材料时旧概念变为 proposed、关联失效，同名重新确认产生新 ID，历史作答不沿用。数据目录不可置于 public。

运行：已安装依赖时 `python3.11 scripts/manage.py start` → [本机入口](http://127.0.0.1:8000) → 体验示例课程 → 5 分钟。初装、验证和限制见 [README](../README.md) 和 [QA](qa.md)。下一步需要人工确认协议脱敏样例、模型 ID/价格/配额、目标系统、发布许可、赛事材料与署名。勿提供密钥或真实个人作业。

## AI Store 接入 · 2026-12-16 PST

本轮在原仓库补上 OpenAI 兼容适配、本机配置、同意外发、计量与降级，未重建项目。本地默认关闭远程生成；无 Key、开关关闭或拒绝外发时，查证、判题和复测走本地路径。

- 配置：`backend/app/settings.py`、`services/model_config.py`，本机 `GET/PUT /api/v1/settings/models`、`DELETE .../key`、`POST .../discover` 与 `.../test`。密钥只进系统凭据库或进程内存，不回传、不写入 `models.json`、日志或幂等结果。`public` 不注册这些接口。`test` 不读取真实 Key。
- 适配：`providers/platform.py` 复用 `httpx`，`POST /chat/completions`、Bearer、非流式、`max_tokens`。HTTP 200 且业务 `code` 非成功记为失败，不能据此判定密钥有效。列表失败仍可手填模型。
- 学习：`consent.py`、`remote_alignment.py`、`router.py`。本地能回答则零调用；短讲/对齐/改写用 Flash，复杂题直达 Plus；复核默认关；每次提问最多两次外呼。授权令牌绑定会话、课程、版本、片段和幂等键。取消同意后不复用远程缓存。模型只选片段 ID，服务端回取原句。
- 计量：失败尝试也记录；缺字段记未知，不记 0。`prompt_tokens` 含缓存命中，只加一次。报价表可配置但 `confirmed=false`，不显示金额。
- 界面：设置增加模型服务、模型路由、连接测试用量；查证与对齐增加本次外发确认。OpenAPI 与 `frontend/src/api/schema.d.ts` 已更新。

本机配置步骤与回到离线的方法见 README「模型配置」。真实验收**未验证**：未获授权，未调用付费模型，未使用真实课件。不要把本机 `http://127.0.0.1:8000/` 当作公网作品地址。

## 模型身份校验 · 2026-12-16 PST

2026-12-16 的一次本机连接测试返回 HTTP 200、`code=model_mismatch`，并记入 70 输入、0 命中、22 输出。返回的模型 ID 和结束原因当时没有展示，因此不能判断是大小写、别名还是实际换模。本轮只做离线修复，没有再次请求 AI Store。

- `services/model_identity.py` 的 `classify_model_match` 只接受精确相等，或当前 Base URL 上已核实的单向映射。目前仅有一条：`https://aistore.hztele.com.cn/v1` 上请求 `Qwen3.8-flash` 可对应返回 `qwen3.8-flash`。反向、其他地址和版本后缀仍然拒绝。其余模型的真实映射待确认。
- 连接测试在同一次结果上返回 `requested_model`、`actual_model`、`match_kind`、`finish_reason`。配置中途变化、列表请求和无有效身份时不把旧结果写成已验证。
- 讲解、复核、对齐和连接测试共用该判断。身份不符、截断或正文不是 OK 都不会标为 verified，课程端回到原文，不缓存生成稿，也不自动重试。
- 失败仍计一次。用量字段缺失记未知。无法确认的返回 ID 不按另一个型号估价。22 与请求上限 16 的差异未核实，未改预算。

下一步如需看到真实返回 ID，必须另行同意一次不含课件的最小探针。未核准映射时失败是预期结果。

## 讲解证据核验 · 2026-12-16 PST

离线补上 explain/complex 的窄解析。复核、改写、对齐和缓存仍走原来的 `parse_object`，不接受围栏，也不把失败草稿当成通过。

- `parse_lecture_draft` 只接受一个 JSON 对象。允许首字符 BOM、外层空白，或唯一完整的 `json` 围栏。前后说明、多个对象、重复键、NaN/Infinity、数组根和尾逗号都拒绝，不截取第一个大括号，也不再请求模型修 JSON。
- 顶层只有两种：带严格 claims 的 `derived`，或恰好 `{"status":"insufficient","claims":[]}`。后者记为 `model_insufficient`，展示已授权原文，不复核、不写成功缓存，但仍计这一次调用。空 derived 和多字段缺证是契约失败，不会改成缺证。
- 原文照录由服务端标成 quote。证据必须与本次教材片段一一对应，顺序可以不同。一次失败只给一个主因。除 `public` 外，响应可带 `diagnosis`；公网不返回该字段。普通提示区分格式无法核对、第几条依据未核实，以及模型主动缺证。
- 缓存键改为 `grounded-v3`。提示词在原有输入预算内写明只输出一个 JSON 对象；为了不抬高 1000 字节的短讲估算，出入顺序的长示例改成了整句改写。校验器里的整句规则没有增删。超时和复核上限没改。274/0/1504 只作为合成计量夹具，不是这次的真实账单。

先前那次「比较栈与普通队列」没有留下模型原文，失败原因仍是未确认。本轮没有请求 AI Store，也没有重启 `127.0.0.1:8000`。真机复测需要另行授权。
