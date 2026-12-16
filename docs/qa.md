# TraceReview 1.0 · 本地验证记录

2026-12-16 PST，macOS 26.6.2，Python 3.11.15、Node 24.14.1、npm 11.12.1。只用合成样课及测试自行构造的资料，没有付费请求。未对真实课程或通用问答准确性作推断。

- `python3 scripts/manage.py schema` 导出成功。`npm ci --no-audit --no-fund`、`npm run build` 成功，PDF.js worker、字形映射与标准字体在本地提供。
- `python3 scripts/manage.py test`：后端 55 passed，Starlette 的 AnyIO 兼容别名有一个弃用警告；TypeScript 严格检查通过；前端 5 个文件 19 passed。npm 对宿主机 `devdir` 环境配置有提示。
- 首轮后端 53 通过、1 失败：对于问第二个压入值的请求，原逻辑套用了最后一次返回值。修正条件判断后复验通过。补充资料替换、旧幂等结果回放测试后过 55 项。
- `npm run test:e2e` 通过。初次脚本将两条引文同时匹配，收窄到教材引文后通过。使用 gstack `/browse`（技能元数据 1.1.0，Chromium headless shell 1208），不走 CDN。桌面手验 1440×900、1024×768 和 390×844 首页无横向溢出。手机宽度的自动检查涵盖样课、首答 2、高自信、教材 PDF 3 / 印刷 1、刷新反馈、选择错误解释及教材证据、复测 1、实线恢复、报告 2/0/1。脚本见 `tests/e2e`。
- `backend/.venv/bin/python evaluation/run.py | backend/.venv/bin/python evaluation/score.py`：回归集 20 题为 6 引文、6 推导、4 缺证、4 冲突；出口和引用可回取性检查无不符。此数值不是人工盲评正确率。脚本输出脱敏 JSONL 到 stdout，不向前端提供题单或评测专用接口。需留存原始结果时将 stdout 重定向到仓库外的批准目录。本次未保存完整终端日志。

其他覆盖来自 `backend/tests` 与组件测试，包括会话隔离、并发状态、超时与坏响应、自建课、替换与重复导入。尚未在浏览器逐条复演全部 E04–E10、真实断网、纯键盘全程、三名用户观察、真实模型 A/B/C 评测、第三方许可逐项终审、Windows 离线安装及公网复查。没有据此声明比赛交付就绪。

截图：[首页](process/04互动/screenshots/home.png)、[窄屏](process/04互动/screenshots/phone.png)、[查证](process/04互动/screenshots/evidence.png)。

## 12:14 PST 复查

`python3 scripts/manage.py test`：57 项后端、20 项前端通过，类型检查通过；`npm run build` 与 `npm run test:e2e` 通过。新增覆盖：事务末端保存失败时仅清理本次生成的 PDF、同键重试、跨时区缓存过期、行内引文重试、窄屏视图选中状态。20 题出口和引文可回取性复验仍无不符。未确认的计费单位继续隐藏；本地模拟推导与测试网关摘录分开验证。

## AI Store 接入 · 模拟验收

协议、配置、授权与路由用模拟 HTTP，不调用付费模型。2026-12-16 13:00 PST：`python3 scripts/manage.py schema && python3 scripts/manage.py test && python3 scripts/manage.py build` 通过。后端 147 passed（Starlette 弃用警告 1 条）；TypeScript 通过；前端 8 个文件 31 passed；生产构建成功。覆盖正常返回、HTTP 200 业务错误、列表不可用、401、429、超时、截断、缺 usage、未知模型 ID、重复提交、公网隔离、保存后不外呼、换地址需重绑密钥、删除后不可调用。离线 E2E 仍走合成样课，服务以 `test` 模式启动且关闭生成。

未验证：真实 AI Store 端点、精确模型 ID、结构化参数、usage 字段、账单与实时生成。没有授权前不得写成接通成功。

## 模型身份诊断 · 离线

2026-12-16 14:15 PST：`python3.11 scripts/manage.py schema`、`test`、`build` 通过。后端 162 passed；TypeScript 通过；前端 8 个文件 34 passed；生产构建成功。新增覆盖精确匹配、未核实的大小写和日期后缀、测试夹具中的单向别名、别名反向与其他地址、截断、错误正文、敏感模型名、HTTP 200 业务错误、401、429、超时、70/0/22 的一次计量、讲解/复核/对齐不符、映射撤销后的缓存失效，以及迟到响应不改写新配置。未再次调用 AI Store。返回模型字段不是服务商底层部署型号的证明。真实映射仍待确认。

同日复查：补上 `backend/prompts/test.v1.txt` 并更新 README / `.env.example` / 交接与第三方登记后，再次运行 `python3.11 scripts/manage.py schema`、`test`、`build`，结果仍为后端 147、前端 31、类型检查与构建通过。`cd frontend && PLAYWRIGHT_BROWSERS_PATH="$HOME/Library/Caches/ms-playwright" npm run test:e2e` 通过。

本机 `http://127.0.0.1:8000/` 用 gstack `/browse` 核对：设置出现「常规 / 模型服务 / 模型路由 / 用量统计」；默认 Base URL 为 `https://aistore.hztele.com.cn/v1`，状态「未配置」，保存、获取列表和测试连接在无密钥时不可用；未输入密钥。窄屏 390×844 设置页无横向溢出。合成样课查证「循环队列到底考不考？」返回资料冲突且模型调用 0 次；引用可打开课件 PDF 第 3 页。生成关闭时「解释栈的出入顺序」走本地摘录，不出现外发确认。课程用量为 0 次。未点击「测试连接」，未调用付费模型。
