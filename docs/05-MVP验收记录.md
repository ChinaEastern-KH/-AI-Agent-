# 05 MVP 验收记录（实测时间：2026-12-23，本机）

> 原则：只记录真实执行过的验证及其输出，未执行的（如微信开发者工具真机预览、真实 Milvus 实例）单独列为未验证项。
> 说明：第 1~7 节为 2026-12-23 白天 MVP 验收时的原始记录（保留不改）；当晚补做的 Milvus Lite、本地大模型、管理后台浏览器端到端实测及对应修复见 **第 8 节**，其中第 5 节部分未验证项已被第 8 节覆盖。
> **当前口径（2026-12-30）**：全量接口/逻辑 400 项、浏览器 E2E 73 项 + 新功能 13 项、小程序流程 18+38 项、反思 pytest 9 项均通过，见 README「当前全量验证口径」与 `docs\17` §8；本文 194/59 项为历史基线，保留不改。

## 1. 环境与启动

| 项目 | 结果 |
| --- | --- |
| `scripts\start-all.ps1`（Windows PowerShell 5.1 下执行） | MySQL 3307 → Redis 已在运行 → 后端 8080 → AI 8000 → 前端 5173 全部拉起 |
| 最终健康检查 `/api/system/health` | `{"status":"UP","mysql":true,"redis":true,"ai":true}` |
| AI `/health` | `embedder: sentence-transformers:moka-ai/m3e-base(768d)`，`vector_backend: local-numpy-json`，`chunks: 37`，`llm: extractive-fallback（未配置 LLM_API_KEY）` |
| `scripts\stop-all.ps1` | 4 个端口对应进程全部停止，端口无残留监听 |
| `scripts\init-db.ps1` | 成功重建：knowledge_doc 8、device_metric 80、work_order 53（log 236、part 27）；修正了 PowerShell 管道编码导致的中文乱码（改用 mysql `source` 读文件），复验 device/sys_user/spare_part 中文正常 |

## 2. 接口冒烟（admin 登录后真实调用）

| 接口 | 实测结果 |
| --- | --- |
| POST /api/auth/login | 6 个账号均可登录，返回 token 与 roles |
| GET /api/devices?page=1&size=10 | total=20，含 categoryName |
| GET /api/devices/1 | 返回 device + metrics（含 1号空压机 排气温度 96℃） |
| GET /api/work-orders?page=1&size=10 | total=53，列表含 deviceName / reporterName / assigneeName |
| GET /api/work-orders/53 | detail 含 logs / parts / device / metrics |
| GET /api/dashboard/summary | deviceTotal=20、orderTotal=53、orderActive=10、mttr=2.5、mtbf=4834、lowStockParts=1 条 |
| GET /api/ai/status | healthy=true、docs=8、chunks=37 |
| POST /api/knowledge/reindex（admin） | `{"docs":8,"success":8,"failed":0,"chunks":37}`，knowledge_doc 8 篇 indexed=1，knowledge_chunk 37 行 |
| POST /api/ai/ask（admin，「1号空压机排气温度高是什么原因？」，deviceId=1） | 返回 answer（含设备与参数、故障原因、排查建议、安全提示，5 条引用）、citations=5、conversationId、device=1号空压机(GA160…)；模型已加载时耗时约 0.26~2.5 s |
| GET /api/ai/conversations & /messages | 会话落库、messageCount=2、citations JSON 可读 |
| 前端代理 http://127.0.0.1:5173/api/system/health | 200，业务与 AI 状态透传正常 |

## 3. 工单全流程闭环（多角色 API 实测）

执行顺序：operator2 上报 → dispatcher 派单给 engineer2(赵敏) → engineer2 接单 → engineer2 提交维修（消耗 SP-001 ×1）→ dispatcher 归档。实测输出：

| 步骤 | 结果 |
| --- | --- |
| 上报 | id=54，工单号 `WO20261223001`，状态=待派单 |
| 派单 | 状态=待接单，负责人=赵敏 |
| 接单 | 状态=维修中，acceptedAt 写入，**设备状态 正常→维修中** |
| 完成维修 | 状态=待验收，repairHours=1.5；**SP-001 库存 12→11** |
| 归档 | 状态=已归档，归档时间写入；**设备状态 恢复「正常」**；日志链 `CREATE → ASSIGN → ACCEPT → COMPLETE → ARCHIVE` |
| 非法流转校验 | 对已归档工单再次 complete：`code=400 message=只有维修中状态的工单可以提交维修结果，当前状态：已归档`；对非「维修中」直接 complete 同样被拒 |

说明：该验证工单（id=54）及库存变化随后被 `init-db.ps1` 重置回初始种子状态（53 条工单、SP-001 库存 12），数据库以干净种子数据交付。

## 4. 前端与小程序静态/编译验证

| 项目 | 结果 |
| --- | --- |
| `npx vite build` | 成功，产出 dist，全部 11 个视图/布局分包无报错（仅 chunk 体积提示） |
| Vite 按需编译 15 个模块（main.js、App.vue、MainLayout、9 个 views、router、api、stores） | 全部 HTTP 200，前端错误日志为空 |
| 小程序 11 个 js 文件 `node --check` | 全部通过 |
| 小程序 11 个 json 解析 + app.json 各页面 js/json/wxml/wxss 四件套齐全 | 通过 |

## 5. 未验证项（如实列出，不声称已通过）

> 本节为白天验收时的状态；第 1、3、4 条已在当晚第 8 节完成补测，第 2 条仍未验证。

1. **管理后台页面人工点击回放** → **已于第 8.3 节完成**：Playwright + Edge 无头真实点击 9 个页面 59 项全部通过。
2. **微信小程序在微信开发者工具中的实际渲染与交互**：代码通过 JS/JSON 静态检查和四件套完整性检查，但本机未启动微信开发者工具运行；`wx.scanCode` 扫码依赖真机或模拟器相机。真机预览还需将 `127.0.0.1` 改为局域网 IP 并放行防火墙。**（2026-12-30 已补：本机安装微信开发者工具 2.02.2612020 并完成模拟器 8 页走查与全流程逻辑回归，见 `docs\15`；真机扫码/录音仍需真实 AppID 与手机）**
3. **真实 Milvus 实例** → **已于第 8.1 节完成**：本机无 Docker，改用官方 Milvus Lite 嵌入式引擎实测通过；未连独立部署的 Milvus 服务/集群。
4. **LLM 生成模式** → **已于第 8.2 节完成**：本地 llama.cpp `llama-server` + qwen2.5-3b-instruct（OpenAI 兼容接口）经 LangChain ChatOpenAI 实测通过，对比数据见 `docs\06`；云端大模型 DeepSeek `deepseek-chat` 也已在当晚补测通过（20 题评测见 `docs\08`、`docs\06` §6）。
5. **Neo4j 知识图谱、预警、绩效、压测、大模型线上报告** → **全部已于当晚补齐并实测**（图谱/预警/绩效已有全量测试与浏览器 E2E，压测见 `docs\07`，云端大模型线上报告见 `docs\08`）。

## 6. 修复过的问题记录

| 问题 | 处理 |
| --- | --- |
| knowledge_doc 列表 indexed=0 / chunk_count=0（AI 服务只写本地向量库未回写 MySQL） | 在 `ai-service/app/kb.py` 增加切片回写 MySQL（`_sync_chunks_to_db` / `_clear_chunks_in_db`），`reindex_all` 先清零再逐篇更新；重建后 8 篇全部 indexed=1、共 37 切片 |
| Windows PowerShell 5.1 执行脚本中文乱码并报语法错 | `scripts\*.ps1` 统一保存为 UTF-8 with BOM |
| `init-db.ps1` 通过 PowerShell 管道喂 SQL 导致 seed 中文写成 `?` | 改用 mysql 客户端 `--execute="source <path>"` 读文件，复验中文正常 |

## 7. 全量功能与逻辑测试（2026-12-23 14:05，`scripts\full_test.py`）

自动化脚本直接调用运行中的后端（8080）与 AI 服务（8000），并在关键步骤回查 MySQL 核对落库结果；测试数据在结束时清理，数据库恢复为种子状态（工单 53、SP-001 库存 12、设备 正常17/维修中2/停用1）。

**结果：共 194 项，通过 194，失败 0。**

| 模块 | 项数 | 覆盖内容 |
| --- | --- | --- |
| A 认证 | 14 | 6 个账号登录、错误密码、不存在用户、无/伪造 Token、返回体不含密码哈希、缺参 |
| B 角色权限 | 18 | 操作工/调度员/工程师在设备、派单、归档、用户、备件、知识库各接口的越权访问均返回 403；可读接口放行 |
| C 设备台账 | 17 | 分页/关键字/状态/类别筛选、详情与运行参数、二维码 PNG、编号重复、非法状态、有关联工单禁删、增改删 |
| D 工单状态机 | 40 | 上报→派单→接单→完成→归档 全链路；每一步的非法迁移均被拒；非被指派工程师接单 403；工时负数、备件超库存（事务回滚，库存/状态/备件记录均未变）、重复操作；同设备两张维修中工单，归档第一张时设备保持「维修中」，全部归档后恢复「正常」；取消流程；scope=assigned/reported 数据隔离 |
| E 备件 | 10 | 低库存筛选、搜索、编码重复、负库存拒绝、增改删 |
| F 知识库 | 13 | 列表/详情、正文过短与无标题拒绝、新增自动向量化并回写切片、修改重建、混合检索（5 条、三项目标分、按混合分降序）、删除后切片同步清除、全量重建 8 篇/37 切片 |
| G AI 诊断 | 17 | AI 在线；带设备提问（回答含引用标记与设备参数）、相同问题命中缓存、纯知识库提问、文本自动识别设备、无效设备 ID 不崩溃、空问题拒绝；同一会话追问；他人会话追加/查看/删除均被拒；消息 user/assistant 交替、引用可解析；管理员可查看；删除后不可读 |
| H 看板一致性 | 12 | 在办数、总数、状态分布、设备统计、低库存数、完成率、近 6 月趋势均与 SQL 结果一致；故障分布按「故障类型」统计；工单变更后看板立即刷新（缓存即时失效） |
| I 用户管理 | 26 | 新增默认密码可登录、用户名重复、角色不存在、停用后登录 403 且旧 Token 立即失效、角色变更对旧 Token 立即生效、密码长度校验与改密、admin 不可停用/降权/删除、非管理员不可删用户、有关联工单的用户不可删除、搜索、工程师下拉 |
| J 文件上传 | 6 | PNG 上传成功并可经 `/uploads/` 原样访问、txt 被拒、未登录被拒、工单携带图片 |
| K 健壮性 | 5 | 非法 JSON → 400、字段类型错误 → 400、不存在路由 → 404、分页参数非数字 → 400、健康检查 |

### 7.1 本轮代码审查发现并修复的问题（均已包含在上述通过的测试中）

| # | 问题 | 修复位置 |
| --- | --- | --- |
| 1 | 归档工单时无条件把设备置「正常」，同设备另有维修中工单会被误恢复 | WorkOrderService |
| 2 | 前端/小程序在「维修中」状态仍显示取消按钮，而后端只允许待派单/待接单取消 | WorkOrderDetail.vue、WorkOrders.vue、order-detail.js |
| 3 | 报修未拦截「报废」设备，报修下拉未过滤停用/报废设备 | WorkOrderService、WorkOrders.vue、report.js |
| 4 | 设备 status 可写任意字符串 | DeviceService |
| 5 | 紧急度未归一化（可写任意值） | WorkOrderService |
| 6 | 维修工时可为负数 | WorkOrderActionRequests（`@DecimalMin("0")`） |
| 7 | 看板 `faultDistribution` 实际按设备类别分组，与前端「故障类型」标签不符 | DashboardService |
| 8 | 看板 `lowStockParts` 缺 `location`，库位列空白 | DashboardService |
| 9 | 看板 Redis 缓存 30 s，工单/设备/备件变更后不刷新 | DashboardService.evictCache() + 各 Service 调用 |
| 10 | 账号停用或角色变更后，已签发 Token（24 h）仍按旧身份生效 | AuthInterceptor（每次请求回查账号状态与角色） |
| 11 | 删除有关联工单的用户会留下悬空外键 | UserService |
| 12 | 备件库存可改为负数 | SparePartService |
| 13 | 上传图片后 `/uploads/**` 访问返回 404（目录在启动时不存在导致资源路径缺尾斜杠），前端报修图片无法显示 | WebConfig |
| 14 | 向他人会话追加提问返回 400「会话不存在」，与查看/删除的 403 不一致 | AiService |
| 15 | 分页参数为非数字、请求体 JSON 格式错误、上传超大文件时返回 500 | GlobalExceptionHandler |

修复后 `mvn package` 重新打包并重启后端，`npm run build` 通过，小程序全部 js 通过 `node --check`。

---

## 8. 当晚补测：Milvus Lite 向量库 / 本地大模型生成 / 管理后台真实页面操作（2026-12-23 23:30 ~ 2026-12-24 00:10）

### 8.1 Milvus 向量库实测（Milvus Lite 嵌入式引擎）

| 项目 | 结果 |
| --- | --- |
| 安装 | `pip install milvus-lite`（3.2.2）+ 已有 `pymilvus 3.0.7`，Windows 本机可直接运行嵌入式 Milvus（`MilvusClient(uri="<本地 .db 文件>")`），无需 Docker/WSL |
| 代码改动 | `ai-service/app/config.py` 新增 `milvus_uri`；`vector_store.py` 新增 `_resolve_milvus_uri()`（`MILVUS_URI` 为本地文件路径→按 ai-service 根解析为绝对路径，`name="milvus-lite"`；为 `http(s)://`→远程 Milvus，`name="milvus"`；留空→按 host:port 拼 URL）、抽出 `_create_collection()`、初始化与 `clear()` 后调用 `load_collection()`；`.env`：`VECTOR_BACKEND=milvus`、`MILVUS_URI=./data/milvus_aiops.db` |
| 修复的坑 | AI 服务重启后集合处于 `released` 状态，检索报 `MilvusException code=101 Collection 'aiops_knowledge' is in state 'released'; call load() before search` → 初始化时显式 `load_collection()` |
| 实测 | `/health` → `vector_backend: "milvus-lite"`、`chunks: 37`；数据文件 `ai-service\data\milvus_aiops.db`，**重启后切片仍为 37（持久化生效，不再重建）** |
| 回归 | 在 milvus-lite 后端下运行 `scripts\full_test.py`：**194 项全部通过**（`.runtime\logs\full_test_milvus.txt`） |

### 8.2 本地大模型生成实测（llama.cpp + qwen2.5-3b-instruct）

| 项目 | 结果 |
| --- | --- |
| 选型过程 | 本机无 NVIDIA 驱动（`torch.cuda.is_available()=False`）无 Ollama 无 Docker；最终从 ModelScope 下载 GGUF 模型（`qwen2.5-3b-instruct-q4_k_m.gguf`，2,104,932,768 字节，12MB/s）并从 llama.cpp 官方 release 取 Windows CPU 版 `llama-server.exe`（b13661）放到 `.runtime\llm\` |
| 启动参数 | `llama-server.exe -m …qwen2.5-3b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 11434 -c 4096 -t 8 --no-warmup`；`/health` → `{"status":"ok"}`。实测线程数须 `-t 8`（`-t 20` 反而只有 0.4 tok/s） |
| 配置 | 本地配置（备份 `ai-service\.env.bak_llama`）：`LLM_API_KEY=sk-local-llama`、`LLM_BASE_URL=http://127.0.0.1:11434/v1`、`LLM_MODEL=qwen2.5-3b-instruct`；DeepSeek 配置（备份 `.env.bak_deepseek`，当前 `.env` 使用）：`LLM_BASE_URL=https://api.deepseek.com/v1`、`LLM_MODEL=deepseek-chat`（密钥仅存 `.env`，不入文档/仓库）。两套仅改 API_KEY / BASE_URL / MODEL 三项 |
| 代码改动 | `config.py` 新增 `llm_timeout`/`llm_max_tokens`；`llm.py` 的 `ChatOpenAI` 传入 `timeout`、`max_tokens`；`generator.py` 新增 `_postprocess_llm_text()`（Markdown 标题→【标题】、去 `**`/反引号；模型正文未标 `[n]` 时在末尾追加「参考来源 [i]《标题》（来源类型）」前 5 条兜底）；后端 `app.ai.timeout-ms` 60000→`${AI_TIMEOUT_MS:180000}` 并重新打包重启；前端 `askAi` 超时 240s；小程序 `utils/request.js` 支持透传 timeout、`pages/ai/ai.js` 对 `/ai/ask` 用 240s |
| 实测 | `/health` → `"llm":"llm:qwen2.5-3b-instruct@http://127.0.0.1:11434/v1"`；后端 `/api/ai/ask` 一次完整回答约 35~90 s，输出【故障原因分析】【排查步骤】【维修建议】【安全提示】+ 参考来源；在 **milvus-lite + LLM** 模式下再跑 `full_test.py`：**194 项全部通过**（`.runtime\logs\full_test_llm.txt`） |
| 对比测试 | 同 3 题 × 2 模式（抽取式 vs 大模型）实测：耗时 2.4~3.0s vs 49.9~69.7s；大模型四段齐全且带安全提示、聚焦去噪，抽取式逐条引用更强但容易混入无关案例。完整数据与原文见 `docs\06-大模型生成对比测试.md` |

### 8.3 管理后台真实页面操作（`scripts\ui_e2e.py`，Playwright + 系统 Edge 无头）

**结果：59 项检查，通过 59，失败 0**（最终轮日志 `.runtime\logs\ui_e2e_run6.txt`，截图 `.runtime\ui_shots\01_login.png` ~ `12_operator_orders.png`）。脚本开始前自动清理上次异常中断可能遗留的 UI 测试数据，结束时用 SQL 恢复种子状态（测试后核对：工单 53、设备 20、文档 8、备件 12、用户 6、AI 会话仅 1 条）。

| 分组 | 项数 | 覆盖内容（全部为浏览器真实点击/输入，非接口直调） |
| --- | --- | --- |
| 1 登录与运维总览 | 7 | 登录页标题；admin 登录跳转；5 张指标卡（设备总数 20、正常 17·维修中 2·停用 1）；4 个 ECharts canvas 渲染；顶栏「AI 服务在线」；最近工单表有数据 |
| 2 设备台账 | 8 | 第一页 10 行/共 20 条；搜索「空压机」命中 3 台；详情抽屉（基本信息+最近运行参数表有数据）；二维码图片加载成功（naturalWidth>0）；新增设备→按编号可查；编辑位置生效；删除后列表为空 |
| 3 工单全流程（跨 3 角色） | 12 | admin 页面表单上报故障（选设备/标题/描述）→ 待派单；admin 可见「派单」「取消工单」、不可见接单/完成/归档；派单给赵敏 → 待接单且负责人=赵敏、派单按钮消失；**退出登录换 engineer2**：可见「接单」、不可见派单/归档；接单 → 维修中、出现「完成维修」且**无「取消工单」**；填写维修记录提交 → 待验收；**换 dispatcher**：可见「验收归档」→ 归档成功；处理记录时间线依次 上报故障→派单→接单→维修完成→归档 |
| 4 AI 智能诊断 | 8 | 状态栏显示「AI 在线」且 `向量库：milvus-lite`；选关联设备「1号空压机」提问 → 大模型回答返回（≥80 字且含原因）；引用来源列表 ≥1 条；元信息含路由/耗时；会话列表 +1；「新对话」回到空态；点会话回看历史消息；删除会话成功 |
| 5 知识库管理 | 6 | 列表 8 篇；混合检索测试返回 5 条命中且含 混合/余弦/关键词 分数；查看抽屉含原文与切片列表；新增文档（保存→自动向量化→列表显示已索引）；编辑标题生效；删除成功 |
| 6 备件管理 | 5 | 列表 12 条；「仅看低库存」筛选剩 1 条且带低库存标签；新增备件；改库存为 1 后显示低库存；删除成功 |
| 7 用户管理 | 5 | 列表 6 个账号；新增用户（用户名/姓名/密码/工号/手机号/角色=操作工，默认启用）；编辑姓名生效；删除成功；admin 行「删除」按钮为 disabled |
| 8 角色菜单与路由守卫 | 7 | 操作工菜单 6 项且无「用户管理」；直访 `/users` 被重定向到 `/dashboard`；设备台账无新增/编辑按钮；知识库无新增文档/重建索引按钮；操作工可打开上报故障表单；工程师工单列表出现「范围」筛选；工程师直访 `/users` 被重定向 |
| 其他 | 1 | 全流程无未预期的 4xx/5xx 接口响应（修正 favicon 后控制台无报错） |

**本轮 UI 实测发现并修复的问题**：

| # | 问题（真实缺陷） | 根因 | 修复 | 修复后实测 |
| --- | --- | --- | --- | --- |
| 1 | **知识库「新增文档 / 编辑文档」保存后卡约 50 秒才返回**（前端 30s 内看不到成功提示） | 后端 `KnowledgeService.create/update` 在 `@Transactional` 事务中先写 `knowledge_doc`（持有行锁、未提交），再 HTTP 调 AI `/ai/kb/ingest`；AI 侧 `_sync_chunks_to_db()` 又去 `UPDATE knowledge_doc SET indexed=1…` → 与后端未提交事务互等行锁，50s 后 AI 侧抛 `pymysql.err.OperationalError (1205) Lock wait timeout exceeded`（异常被 AI 侧 `except` 吞掉，接口仍 200，但已白等 50s）；之后后端 `indexDoc()` 自己又写了一遍切片和 indexed | `ai-service/app/kb.py`：`index_document()` 增加 `sync_db` 参数（默认 `False`），`/ai/kb/ingest` 只写向量库、不再写 MySQL，切片与索引状态由后端 `indexDoc()` 统一回写；AI 自带的 `/ai/kb/reindex` 仍传 `sync_db=True` | 新增 0.65s、编辑 0.48s、删除 0.20s（原约 50s）；切片数、indexed、Milvus 向量均正确 |
| 2 | 每个页面控制台一条 `Failed to load resource: 404` | `frontend/index.html` 无 favicon，浏览器请求 `/favicon.ico` 404 | `index.html` 增加内联 SVG `<link rel="icon">` | 复检控制台无报错 |
| 3 | （测试脚本自身，非产品）隐藏抽屉表格行干扰计数、角色默认已勾选「操作工」被脚本点掉致校验拦截、每次重跑前残留数据干扰断言 | 脚本编写问题 | `scripts\ui_e2e.py` 修正：只统计可见行、按 `is-checked` 判断、启动前 `preclean()` | 最终轮 59/59 |

另：为支持对比测试，`ai-service/app/main.py` 的 `/ai/ask` 请求体新增可选字段 `force_extractive`（默认 `false`，向后兼容），`generator.py` 新增 `generate_extractive()`。

### 8.4 未验证项（当晚更新）

1. **微信小程序运行态（仍未验证）**：经注册表卸载项、开始菜单、常见目录排查，本机仅安装「微信」「企业微信」，**未安装微信开发者工具**，无法打开 `miniprogram/` 运行；本轮仅补跑 11 个 js 文件 `node --check` 全部通过。需在装有微信开发者工具的机器导入 `miniprogram/` 勾选「不校验合法域名」后实测（登录/工作台/设备/上报/工单/详情/AI/我的 8 页）。
2. **独立部署的 Milvus 服务/集群（未验证）**：当前是 Milvus Lite 嵌入式引擎，未连 Docker 版或远程 19530 服务（连接串方式 `MILVUS_URI=http://host:19530` 已支持但未实测）。
3. **云端大模型（当时未验证 → 当晚已补测）**：2026-12-24 晚已拿到 API Key 并接入 DeepSeek `deepseek-chat`，20 题生成评测与 20 题检索消融全部完成，见 `docs\08-检索与问答效果评测.md`。
4. **Neo4j 知识图谱、预警、绩效、压测** → **已于第 9 节补齐并实测**（Neo4j 用官方 neo4j-harness 内嵌 JVM，非独立服务；独立 Milvus 集群仍未验证）。

### 8.5 本轮同步的文档与脚本

- `README.md`：快速开始（6 步含可选 llama-server、本地模型文件说明）、端口表（11434、milvus-lite）、目录结构、AI 链路说明、第五节三点技术取舍重写（Milvus Lite 已实测 / 本地 LLM 已实测 / 如何切 DeepSeek）、FAQ（大模型响应慢）。
- `docs\01-需求与架构设计.md`：可切换存储、大模型接入、生成 Agent 现行实现（LLM 模式 + 抽取式兜底）、性能数据、验收清单状态。
- `docs\04-MVP演示脚本.md`：演示前检查项、第 3 幕（等待 35~90s、四段式输出）、收尾口播、Q&A 第 1/2 题重写。
- `docs\06-大模型生成对比测试.md`：新增（3 题 × 2 模式对比表、逐题点评、结论、复现方式）。
- `scripts\start-all.ps1`：新增第 4/6 步「本地大模型 llama-server (11434，可选)」——仅当 `.runtime\llm\llama-cpu\llama-server.exe` 与模型文件存在时启动，等待 `/health` 120s，否则 `[SKIP]`；`scripts\stop-all.ps1` 停止端口增加 11434；两文件保持 UTF-8 BOM，PowerShell 语法解析 0 错误。
- `ai-service\.env.example`：补充 `MILVUS_URI` 说明、`LLM_TIMEOUT`、`LLM_MAX_TOKENS`、本地 LLM 示例配置与切 DeepSeek 说明。
- 回归：前端 `npm run build` 通过（38.2s，仅 chunk 体积提示）；小程序 11 个 js `node --check` 无错误。
- 最终代码状态（`kb.py` sync_db 修复 + favicon + `force_extractive` 之后）再次运行 `scripts\full_test.py`：**194 项全部通过**，测试后数据库回到种子态（工单 53、SP-001 库存 12、设备 正常17/维修中2/停用1），日志 `.runtime\logs\full_test_final.txt`。

---

## 9. 2026-12-24 01:00 ~ 02:00：规则预警引擎 / 绩效统计 / Neo4j 知识图谱 / 压测 补做与全量回归

### 9.1 本轮新增内容

| 模块 | 实现内容 | 主要文件 |
| --- | --- | --- |
| 规则预警引擎 | 15 条规则（14 条指标阈值 + 维保逾期）；启动评估一次 + 每 60 秒定时 + `POST /api/alerts/evaluate` 手动评估；同设备同规则只保留一条未处理、警告→严重原地升级；防风暴（已忽略同级不重复、已处理需晚于处置时间的新读数或逾期加剧才复发） | `backend\...\AlertService.java`、`AlertRule/AlertRecord`、`Alerts.vue`、`Dashboard.vue`（未处理预警卡 + Top5 面板）、`AiDiagnosis.vue`（图谱标签） |
| 绩效统计 | 全局概览 + 按工程师聚合（被派单/归档/在办/完成率/平均维修工时/累计工时/平均响应/平均闭环/8h 内完成率/紧急度分布/近 6 月归档）+ 近 6 月趋势 + 故障 TOP8；仅 ADMIN/DISPATCHER | `StatsService.java`、`StatsController`、`Stats.vue` |
| Neo4j 知识图谱（GraphRAG） | 图谱 71 节点 / 202 关系（Fault 22、Device 20、Part 12、DeviceCategory 9、Document 8）；混合检索先查图得事实与关联文档，关联文档切片 +0.06 重排加权；回答含【知识图谱关联（Neo4j）】段与 `graph_facts/graph_docs/citations.graphBoost`；知识库增删改/重建索引自动重建图谱；Neo4j 不可用自动降级 | `.runtime\neo4j-server\`（Maven 工程，`neo4j-harness:5.26.0` 内嵌 JVM，Bolt 7687，数据 `.runtime\neo4j\data`）、`ai-service\app\graph.py`、`AiService/AiGateway/AiController`、`KnowledgeController` |
| 压测 | 11 场景 1518 请求 0 错误，报告见 `docs\07-压测与性能报告.md` | `scripts\perf_test.py`、`.runtime\perf_result.json` |
| 一键启停 | `start-all.ps1` 改为 7 步（MySQL → Redis → **Neo4j 7687** → 后端 → 本地大模型 → AI → 前端），`stop-all.ps1` 端口加 7687 | `scripts\start-all.ps1`、`scripts\stop-all.ps1` |

### 9.2 全量接口/逻辑测试（`scripts\full_test.py`）

**结果：共 279 项，通过 279，失败 0**（日志 `.runtime\logs\full_test_final2.out.txt`）。测试前数据库为种子态，结束后恢复种子态（设备 20：正常 17 / 维修中 2 / 停用 1；工单 53；预警 14 条全部未处理；文档 8 / 切片 37；备件 SP-001 库存 12；用户 6 / 角色 6；图谱重建为 71 节点 / 202 关系）。

| 模块 | 项数 | 说明 |
| --- | --- | --- |
| A~K（既有） | 194 | 认证 19、权限 19、设备 17、工单 45、备件 10、知识库 14、AI 诊断 21、看板 12、用户 26、上传 6、健壮性 5（含本轮按实际输出更新的断言） |
| **L 规则预警引擎** | **51** | 临时设备 TD（逾期 10 天 + 振动 4.8）/ TD2（停用）/ TD3（振动 4.8）：触发 2+0+1 条警告；重复评估去重；忽略后同级不重复；读数升高时未处理原地升级、已忽略的「警告」→「严重」重新告警；已处理且无新证据不复发、逾期 50→80 天加剧后复发；处理/忽略/评估/改规则权限（操作工、工程师 403）；非法操作符、严重阈值小于警告阈值、负阈值、enabled 非 0/1、规则不存在均 400；规则停用/恢复；汇总/分页/组合筛选/关键字/看板预警卡与库一致；预警编号 `AL+yyyyMMdd+3位` |
| **M 绩效统计** | **20** | ADMIN/DISPATCHER 可读、操作工/工程师 403；概览与工程师逐项指标与 SQL 逐项一致（有效工单、归档、在办、完成率、MTTR、平均响应、平均闭环、8h 内完成率）；每月归档数 = 数据库 = 各工程师之和；故障 TOP8 与库一致；按期阈值 8.0h；工程师人数与库一致（孤儿角色行不计入） |
| **N Neo4j 知识图谱** | **14** | 图谱统计已连接（71 节点 / 202 关系 / 22 故障 / 8 文档）；操作工只读、操作工/工程师重建 403；管理员重建返回 71/202/22/8/20/12；`/ai/status` 含 graph；图谱查询三例（1号空压机：属于设备类别/历史故障/参考文档/常用备件；2号离心泵不串设备；无命中返回空事实）；AI 侧 GraphRAG `force_extractive` 路由含「知识图谱检索」「图谱加权」，回答含「知识图谱关联」，`graph_facts≥3`、`graph_docs≥1`，citations `graphBoost>0`；不存在 deviceId 不崩溃 |

**本轮修复的产品问题**

| # | 问题 | 处理 | 验证 |
| --- | --- | --- | --- |
| 1 | 预警评估每 60 秒运行，已忽略/已处理的预警会在下一轮重复生成（告警风暴），且「已处理」在读数不变时也复发 | `AlertService` 新增 `suppressedReason()`：已忽略→同级或已有更高级（严重）则抑制，仅「已忽略的警告→严重」重新告警；已处理→指标规则仅当最新读数 `collectedAt >= handledAt` 才复发，维保规则仅当逾期天数大于处置时记录值才复发；`evaluate()` 返回 `suppressed` | full_test L7、L10、L14、L16 通过 |
| 2 | 预警重复操作文案不准确（「已处理不能重复处理」用了笼统提示） | 改为「该预警当前状态为「X」，不能重复操作」 | L13 通过 |
| 3 | 绩效统计工程师人数若按 `sys_user_role` 裸表统计会把孤儿角色行算进去 | 以 `sys_user` 实际用户为准（`sys_user` JOIN `sys_user_role` JOIN `sys_role`） | M13 通过 |

**本轮修正的测试脚本问题（非产品缺陷）**

| # | 问题 | 修正 |
| --- | --- | --- |
| 1 | full_test L 段断言用了接口不存在的 snake_case 字段（`alert_no`/`rule_code`），响应是 camelCase | 改用 `alertNo`；summary.recent 与 L23 关键字校验同步修正 |
| 2 | L7 预期 `suppressed >= 2`，实际此时只有 1 条被抑制（TD 的两条是未处理升级，不计入 suppressed） | 改为 `>= 1` |
| 3 | L24 看板 `recentAlerts` 是裁剪后的 Map（无 `status` 字段） | 改为校验 `alertNo ∈ 未处理编号集合`、`level`、`message` 且首位为严重 |
| 4 | N5 重建图谱时 L 段临时设备 T-ALT-1/2/3 及 D/I/J 段测试工单仍在库中，图谱按归档工单聚合，节点/关系数会多出 | M 段开头清理 T-ALT 临时设备；N 段开头清理 id > 起始最大值的测试工单，再验收 71/202 |
| 5 | 结束时清理顺序：先删孤儿角色行、后删 `t_user_%` 用户，导致测试用户删除后留下 1 条孤儿 `sys_user_role` | 改为先按用户名删角色行 → 删用户 → 再删孤儿角色行 |
| 6 | ui_e2e U67 在表格行文本里找「完成率」（实际在表头） | 改为校验表头含「完成率」「8h 内完成率」 |
| 7 | ui_e2e 清理时删除文档走 SQL（不经接口），未触发图谱重建，UI 测试新建的归档工单故障类型残留在图谱（72 节点 / 204 关系 / 23 故障） | 预清理与结束时调用 `POST /api/ai/graph/rebuild`，结束后恢复 71 节点 / 202 关系 |

### 9.3 浏览器端到端测试（`scripts\ui_e2e.py`，Playwright + 系统 Edge 无头）

**结果：共 73 项，通过 73，失败 0**（日志 `.runtime\logs\ui_e2e_run9.out.txt`，跑前自动清理、跑后重建图谱并恢复种子态）。

| 分组 | 项数 | 关键变化 |
| --- | --- | --- |
| 1 登录与运维总览 | 8 | 6 张指标卡；新增「第 3 张卡=未处理预警」校验 |
| 2 设备台账 | 8 | 不变 |
| 3 工单全流程（跨 3 角色） | 12 | 不变（该归档单在测试期间真实计入绩效统计，赵敏完成率临时变为 87.5%（21/24），清理后恢复 87.0%） |
| 4 AI 智能诊断 | 9 | 状态栏新增「图谱：Neo4j」校验；回答下方新增「知识图谱关联（Neo4j）」标签校验（U30b） |
| 5 知识库管理 | 6 | 不变 |
| 6 备件管理 | 5 | 不变 |
| 7 用户管理 | 5 | 不变 |
| 8 角色菜单与路由守卫 | 11 | 操作工菜单 7 项且不含绩效统计；新增 U58b 工程师直访 `/stats` 重定向、U58c 工程师可看预警列表但无「立即评估」「编辑阈值」 |
| 9 预警中心与绩效统计（新增） | 9 | 8 项新增：预警中心 5 张统计卡；列表每页 10 行且未处理数 >0；关键字「3号空压机」命中 3 条；规则表 15 条；「立即评估」toast「评估完成」且未处理数不变（幂等）；对第一条预警点「处理」填说明 → toast「已处理该预警」→ 未处理数 -1 且显示处理人/已处理；绩效统计 6 卡 + ≥3 个 ECharts canvas；工程师明细 2 行（王强/赵敏，含 84.6%）且表头含完成率/8h 内完成率。另含原「U59 全流程无异常 4xx/5xx 响应、控制台无报错」 |

新增截图：`.runtime\ui_shots\13_alerts.png`、`13b_alert_handled.png`、`14_stats.png`。

### 9.4 性能压测（`scripts\perf_test.py`）

1518 次请求、0 错误；完整表、分场景解读、优化建议与局限见 `docs\07-压测与性能报告.md`。摘要：看板缓存 1560.8 req/s（P95 9.5 ms）、设备/工单分页 1072~1308 req/s、预警评估（2 并发）184.8 req/s、绩效统计 663.5 req/s、知识库混合检索 25.9 req/s（P95 240 ms）、图谱查询 21.8 req/s（P95 312 ms）、AI 抽取式问答全链路 3 并发 0.6 req/s（P50 2751 ms、P95 6796 ms）；本地大模型 50~70 s/次是最大瓶颈。

### 9.5 未验证项（截至 2026-12-24 02:00）

1. **云端大模型（当时未验证 → 当晚已补测）**：2026-12-24 晚已接入 DeepSeek `deepseek-chat` 完成 20 题实测（`docs\08`）；本地 qwen2.5-3b-instruct（CPU）作为离线备选保留。
2. **微信小程序运行态**：本机未安装微信开发者工具，仍仅通过 JS/JSON 静态校验。
3. **独立部署的 Milvus 服务/集群**：无 Docker/WSL，当前为官方 Milvus Lite 嵌入式引擎。
4. **独立部署的 Neo4j 服务**：当前是官方 `neo4j-harness` 内嵌 JVM（Bolt 7687，无鉴权），接口与独立 Neo4j 5.x 一致但并非独立服务/集群。
5. **生产环境并发**：只有同机压测（`docs\07` §6、§7 已说明局限），无写密集场景与万级数据测试。

### 9.6 本轮同步的文档与脚本

- `README.md`：功能清单补预警中心/绩效统计/知识图谱；原「3–4 月后移项」改为已完成项 + 尚未完成/受限项清单；技术取舍扩为四点（新增 Neo4j harness 说明）；FAQ 新增图谱未连接、预警不重复弹出、绩效统计菜单权限三条。
- `docs\01-需求与架构设计.md`：§6 增加并发压测摘要；§7 验收清单新增预警引擎/绩效统计/知识图谱/自动化与压测行，管理后台更新为 11 个视图、E2E 73 项。
- `docs\02-数据库设计.md`：16 张表（新增 `alert_rule` 15 条 / `alert_record`），§2.2 Milvus Lite 措辞与图谱来源，新增 §2.5 预警模型与 Neo4j 图谱。
- `docs\03-接口文档.md`：`/ai/ask` 返回 `graph_facts/graph_docs/citations.graphBoost`；新增 graph stats/query/rebuild（§7）、预警中心接口（§8）、绩效统计（§9）、看板预警字段（§10）、内部接口 graph 端点（§11）。
- `docs\04-MVP演示脚本.md`：演示前置增加 `graph.connected`；第 1 幕六卡 + 未处理预警面板；新增第 5 幕「预警中心、绩效统计与知识图谱」；Q1 更新为 279 项 / 73 项。
- `docs\07-压测与性能报告.md`：新增（环境、方法、11 场景结果表、分场景解读、瓶颈与优化建议、6 条局限）。
- `scripts\full_test.py`（L/M/N 段共 85 项 + 清理修正）、`scripts\ui_e2e.py`（新增第 9 节等共 73 项 + 图谱重建）、`scripts\perf_test.py`（新增）、`scripts\start-all.ps1` / `stop-all.ps1`（Neo4j harness 7687）。

## 10. 2026-12-24 晚补测（DeepSeek 实测、检索与问答评测、扩规模压测、论文材料）

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| DeepSeek 云端大模型接入 | 用户提供 API Key 后写入 `ai-service\.env`（`LLM_BASE_URL=https://api.deepseek.com/v1`、`LLM_MODEL=deepseek-chat`），`/health` 显示 `llm:deepseek-chat@https://api.deepseek.com/v1`；20 题生成评测 20/20 成功，平均 2.89 s/题 | `docs\08` §4、`.runtime\eval_gen_deepseek.json` |
| 本地 qwen2.5-3b 20 题完整评测 | 20/20 成功，平均 49.93 s/题；要点 token 命中 78.3%、全要点 14/18、四段 4/4、边界关键词识别 1/2（人工 2/2 有声明但拒答不彻底）；规程题出现事实错误（E15 2.5 vs 7.1 mm/s、E16 五定全漏） | `.runtime\eval_gen_llama3b.json`、`docs\08` §4 |
| 抽取式 20 题评测 | 20/20 成功，0.59 s/题；要点 token 命中 63.0%、全要点 6/18、边界识别 0/2 | `.runtime\eval_gen_extractive.json` |
| 检索消融（18 题） | 纯向量 Hit@1 94.4% / Recall@5 0.944 / MRR 0.963（49.1 ms）；混合检索 100% / 0.972 / 1.000（60.1 ms）；混合+图谱 100% / 0.972 / 1.000（648.2 ms，无排序增益） | `.runtime\eval_retrieval.json`、`docs\08` §3 |
| 扩规模压测 | 备份种子库 → 造数到 200 设备 / 745 指标 / 530 工单 → 压测（1518 请求 0 错）→ 恢复种子库 → 再测一轮种子基线（1518 请求 0 错）；对比见 `docs\07` §7 | `.runtime\perf_result_scaled.json`、`perf_result_seed2.json` |
| 文档与脚本 | 新增 `docs\08-检索与问答效果评测.md`、`docs\09` 论文骨架、`docs\10` 中期检查、`docs\11` 终期答辩大纲；`scripts\eval_retrieval.py`、`scripts\scale_seed.py`、`scripts\perf_test.py`；`start-all.ps1` 增加 `HF_HUB_OFFLINE=1` 避免离线启动时访问 HuggingFace 卡顿 | 本仓库 |

**本节之后仍未验证项**：微信小程序开发者工具运行态（本机未装）、独立部署的 Milvus 服务/集群与独立 Neo4j 服务（无 Docker/WSL，当前用官方 Milvus Lite 与 neo4j-harness，接口一致）、本机 GPU 推理、生产环境并发。API Key 仅存 `ai-service\.env` 与 `.env.bak_deepseek`，不写入文档或仓库。

## 11. 2026-12-24 13:30 功能与逻辑复测

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| `scripts\full_test.py`（A 认证 / B RBAC / C 设备 / D 工单状态机 / E 备件 / F 知识库 / G AI 诊断 / H 看板一致性 / I 用户 / J 上传 / K 健壮性 / L 预警引擎 / M 绩效 / N 图谱检索） | **283 / 283 通过**（N 段新增 18 项检索模式检查；在 DeepSeek 配置下运行，AI 段含真实云端生成） | `.runtime\logs\full_test_run_1224b.txt` |
| `scripts\ui_e2e.py` 第一轮 | 72 / 73，**U4 失败**：看板显示设备 23 台（应为 20） | `.runtime\logs\ui_e2e_run_1224b.txt` |
| 原因分析 | 不是业务逻辑缺陷：看板汇总走 Redis 30 s 缓存，设备/工单/备件/预警的 API 写操作都会主动清缓存；但 `full_test.py` 的清理是 **SQL 直删**，不经过 API，缓存里残留了测试期间的 23 台，下一轮 E2E 在 30 s 内读到旧值 | `DashboardService.java`（`CACHE_KEY` 30 s + `evictCache()`），`DeviceService.java` L116/136/162 |
| 修复 | 给 `full_test.py` 清理段与 `ui_e2e.py` 预清理各加 `_redis_del("dashboard:summary:v1")`（原生 RESP 协议，db 5，不依赖 redis-py） | 两脚本已改并通过 `py_compile` |
| `scripts\ui_e2e.py` 第二轮 | **73 / 73 通过**；结束后图谱恢复 71 节点 / 202 关系，工单 53、设备 20、文档 8、备件 12、用户 6 | `.runtime\logs\ui_e2e_run_1224c.txt` |
| 数据库逻辑一致性探针（31 条 SQL） | 孤儿行 7 类（工单日志/备件/预警/指标/角色/切片/AI 消息）全为 0；状态机一致性 6 条（在办必有负责人、已归档必有完成与归档时间且归档≥完成、待派单无负责人、待派单/待接单无维修结果、已归档有工时）全通过；预警 5 条（幂等唯一、已处理有处理人、状态/级别合法、规则编码唯一）全通过；库存无负数、状态无非法值、工单号/设备号/用户名无重复。仅「crit 低于 warn」命中 2 条，核对为 `OIL_PRESSURE_LOW` / `OUTLET_PRESSURE_LOW` 两条 `<` 型低压规则，严重阈值 0.20 低于警告阈值 0.25 属正确逻辑，非缺陷 | 本轮控制台输出（临时脚本已清理） |

## 12. 2026-12-24 晚收尾补做与修复附注（开题报告对齐）

> 说明：第 1~11 节为历史原始记录，保留不改；本节记录按开题报告补齐功能、修复缺陷后的最新状态。

### 12.1 新增功能

| 模块 | 实现内容 | 主要位置 |
| --- | --- | --- |
| SSE 流式打字机 | `POST /api/ai/ask/stream`（事件 `meta/delta/replace/done/saved/error`），Web AI 页流式开关、小程序 `enableChunked` + 自研增量 UTF-8 解码器 + 流失败自动回退非流式 | `AiController`、`AiService`、`ai-service/app/main.py`、`AiDiagnosis.vue`、`miniprogram/utils/request.js`、`miniprogram/pages/ai/ai.js` |
| 生成反思闭环 | `validate_draft`（长度/引用范围/四段结构/`[n]` 存在性）→ 问题清单驱动 LLM 单次修复 → 仅问题数不增加时采纳 → 剥离越界引用；pytest 9 项全通过 | `ai-service/app/agents/generator.py`、`tests/test_reflection.py` |
| 满意度评价 | 已归档工单由上报人/ADMIN 一次性 1~5 星 + ≤200 字评语，写 `RATE` 日志，汇入绩效 `avgSatisfaction/ratedCount/satisfactionRate` 与派单推荐权重 | `WorkOrderService.rate`、`WorkOrderDetail.vue`、小程序 `order-detail` |
| 智能派单推荐 | 负载 40 + 同类设备经验 35 + 同类故障经验 15 + 历史满意度 10；推荐排序/理由/一键自动派单（仅待派单） | `WorkOrderService.recommendDispatch/autoAssign`、`WorkOrderController` |
| 故障热力图 | 看板 `faultHeatmap`（类别×近 6 月已归档工单数），前端 ECharts 热力图 | `DashboardService`、`Dashboard.vue` |
| 新预警规则 | `RUN_HOURS_HIGH`（16000/20000h）、`FAULT_FREQ_30D`（8/12 次），规则总数 15 → **17** | `AlertService`、`sql/schema.sql`、`sql/seed_base.sql` |
| 数据库备份 | 每日 02:30 自动 + `POST /api/system/backup` 手动 + `GET /api/system/backups` 列表；`mysqldump` 优先、失败回退 JDBC 逻辑导出；独立脚本 `scripts/backup-db.ps1` | `DatabaseBackupService`、`SystemController`、`Stats.vue` |
| 并发安全工单号 | `biz_sequence` 表原子 UPSERT 发号（事务前非事务方法取号），Hikari 池上限 20 | `WorkOrderService.generateOrderNo`、`sql/schema.sql`、`application.yml` |
| 自动升级与 HTTPS | `SchemaUpgradeRunner` 幂等补列/表/规则；`application-https.yml` HTTPS profile（8443） | `common/SchemaUpgradeRunner.java`、`application-https.yml` |
| 脚本与仓库卫生 | `start-all.ps1`/`init-db.ps1`/`backup-db.ps1` 重写（UTF-8 BOM、自动探测 JDK17/Python venv/便携 MySQL/Redis）；`.gitignore` 忽略 `.env`、`.env.bak*`、`milvus_aiops.db`、`backups/`，并已 `git rm --cached` 历史误跟踪文件（仅移出索引，不删本地文件） | `scripts/*.ps1`、`.gitignore` |

### 12.2 修复的真实缺陷

1. **50 并发工单号重复**：原 `selectCount` 发号在高并发下产生 `Duplicate entry 'WO...'`。历经 `GET_LOCK`（连接不一致释放失败）、JVM `ReentrantLock`（50/50 唯一但提交串行 P95 2301ms、≤1s 仅 30%）后，最终改用 `biz_sequence` 原子 UPSERT + 事务前取号：**0 错误、50/50 唯一、P95 852.5ms、最大 962.8ms、100% ≤1s**。
2. **SSE 未登录返回 500**：`@PostMapping(produces="text/event-stream;charset=UTF-8")` 导致鉴权异常无法输出 JSON（`No acceptable representation`）；移除 `produces` 后未登录返回规范 `{"code":401,...}`。
3. **备份走 JDBC 兜底时布尔值转义异常**：`jdbcDump` 将 Boolean 转 `1/0`；`mysqldump` 自动探测 `.runtime/tools/mysql-*` 与 `MYSQLDUMP_PATH`，临时文件写 ASCII `java.io.tmpdir` 再复制，规避中文路径。
4. **PowerShell 脚本中文 BOM 乱码**：三个 `.ps1` 统一以 UTF-8 BOM 保存并通过 PowerShell 语法解析 0 错误。
5. **测试跳过计数偏差**：N 段实际 18 项断言（N7 含接口+结果两次检查），`SKIPPED_COUNT` 由 17 修正为 18，全量启用图谱口径为 320 项。

### 12.3 最新验证结果

| 项目 | 结果 |
| --- | --- |
| `scripts/full_test.py`（A~M + O 段；Neo4j 未连接自动跳过 N 段 18 项） | **302 / 302 通过，0 失败**（O 段覆盖满意度、智能派单、热力图、新规则、SSE、备份共 37 项断言；测试后数据库恢复种子态） |
| `ai-service/tests/test_reflection.py`（pytest，mock LLM） | **9 / 9 通过** |
| `scripts/perf_test.py`（16 场景，含 50 并发读与 50 线程移动端并发写） | **3068 请求，0 错误**；50 并发写 100% ≤1s，工单号 50/50 唯一（详见 `docs/07` §8） |
| 前端构建 | `npm run build` 通过（仅 chunk 体积提示） |
| 小程序静态检查 | 所有修改的 JS 文件 `node --check` 通过；本机未装微信开发者工具，运行态仍未验证 |
| 备份接口 | `GET /api/system/backups` 正常，`mysqldump` 与 JDBC 兜底均实测可用 |
| 服务健康 | `{"status":"UP","mysql":true,"redis":true,"ai":true}`；AI 服务 `/health` 显示 DeepSeek LLM、37 切片（本轮为 `VECTOR_BACKEND=local` + hashing 降级，双实现同 API） |

**仍未验证项（更新）**：微信开发者工具真机/模拟器运行态（本机未装）、独立部署 Milvus/Neo4j 服务（当前为 Milvus Lite/local 与 neo4j-harness；全新 `.runtime` 未构建 harness jar 时图谱自动降级并跳过 N 段）、语音上报 ASR、可视化应急指挥大屏、轻量级微调（LoRA）、多租户隔离、10 万设备/百万向量规模实测、GPU 推理。**安全提醒**：DeepSeek API Key 仍保存在本地 `ai-service\.env`（已 gitignore），历史提交中的 `.env.bak_*` 已移出 git 索引，建议尽快在 DeepSeek 控制台吊销旧 Key 并重签。