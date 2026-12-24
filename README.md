# 基于 AI Agent 的智能设备运维管理系统

软件工程毕业设计 · 2 月 MVP（业务主链路闭环 + AI 最小可用链路）→ 2026-12-24 迭代补齐规则预警引擎、绩效统计、Neo4j 知识图谱增强检索（GraphRAG）与接口压测

系统由五部分组成：**Spring Boot 后端**（业务与权限、规则预警引擎、绩效统计）、**FastAPI + LangChain AI 服务**（知识库 RAG 故障诊断 + Neo4j 图谱增强检索）、**Neo4j 图谱**（neo4j-harness 内嵌 JVM 跑 Bolt 7687）、**Vue3 + Element Plus 管理后台**、**微信小程序原生端**（扫码报修 / 接单 / 维修 / AI 诊断）。

---

## 一、快速开始（三条命令）

```powershell
cd E:\PythonProject5\-AI-Agent-

# 1. 停止本项目全部服务（前端 5173 / AI 8000 / 本地大模型 11434 / 后端 8080 / 项目 MySQL 3307 / Neo4j 7687）
powershell -ExecutionPolicy Bypass -File scripts\stop-all.ps1

# 2. 一键启动（按序拉起 MySQL -> Redis 检测 -> Neo4j 图谱 -> 后端 -> 本地大模型 llama-server -> AI 服务 -> 前端，并做健康检查）
powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1

# 3.（可选）重置数据库为初始演示数据；重置后到后台「知识库管理 -> 重建向量索引」点一次
powershell -ExecutionPolicy Bypass -File scripts\init-db.ps1
```

> 本地大模型（llama.cpp `llama-server` + qwen2.5-3b-instruct，约 2.1GB GGUF）不随仓库分发，放在 `.runtime\llm\` 下；文件不存在时 `start-all.ps1` 会跳过该步，AI 服务按 `ai-service\.env` 的配置运行（未配置 Key 则自动回退抽取式生成）。

启动完成后访问：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 管理后台 | http://127.0.0.1:5173 | 账号见下表，密码均为 `123456` |
| 后端接口 | http://127.0.0.1:8080/api/system/health | 返回 mysql / redis / ai 三项状态 |
| AI 服务 | http://127.0.0.1:8000/health | 显示 Embedding 模型、向量库后端（milvus-lite）、切片数、LLM 模式、`graph`（Neo4j 连接状态/节点数/关系数） |
| Neo4j 图谱 | bolt://127.0.0.1:7687 | neo4j-harness 内嵌 JVM（无鉴权），71 节点 / 202 关系；也可 `GET /api/ai/graph/stats` 查看 |
| 本地大模型 | http://127.0.0.1:11434/health | llama.cpp `llama-server`，OpenAI 兼容接口 `/v1/chat/completions`（可选） |
| 微信小程序 | 微信开发者工具导入 `miniprogram/` 目录 | 详情 -> 本地设置 -> 勾选「不校验合法域名…」 |

### 演示账号

| 用户名 | 姓名 | 角色 | 能做什么 |
| --- | --- | --- | --- |
| admin | 系统管理员 | ADMIN | 全部功能：设备/备件/知识库/用户管理、派单、归档、取消、预警评估/处理/忽略/规则阈值、绩效统计、重建图谱 |
| dispatcher | 李建国 | DISPATCHER | 派单、验收归档、取消工单、预警评估/处理/忽略、绩效统计、重建图谱 |
| engineer | 王强 | ENGINEER | 接单、填写维修记录（扣减备件）、提交验收 |
| engineer2 | 赵敏 | ENGINEER | 同上 |
| operator | 张伟 | OPERATOR | 上报故障、查看本人上报记录 |
| operator2 | 刘洋 | OPERATOR | 同上 |

---

## 二、本机环境与端口约定

| 组件 | 端口 | 说明 |
| --- | --- | --- |
| 项目 MySQL 8.0.43 | 3307 | 独立实例，数据目录 `.runtime\mysql\data`，root 空密码，库 `ai_ops`（系统自带 3306 实例不动） |
| Redis | 6379 | 复用本机已有 Redis，无密码，database 5；后端缓存（看板 30s、AI 回答 10min） |
| Spring Boot 3.2.6 | 8080 | 产物 `backend\target\aiops-backend-1.0.0.jar` |
| FastAPI (uvicorn) | 8000 | `ai-service/app/main.py`；向量库默认 `VECTOR_BACKEND=milvus` + `MILVUS_URI=./data/milvus_aiops.db`（Milvus Lite 嵌入式引擎，数据文件 `ai-service\data\milvus_aiops.db`） |
| Neo4j 5.26（neo4j-harness 内嵌 JVM） | 7687 | `.runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar`（shade 140MB），数据持久化到 `.runtime\neo4j\data`，无鉴权；`java -Xms256m -Xmx768m -jar <jar> <dataDir> 7687` |
| llama.cpp `llama-server`（可选） | 11434 | `.runtime\llm\llama-cpu\llama-server.exe` + `.runtime\llm\models\qwen2.5-3b-instruct-q4_k_m.gguf`，CPU 推理，OpenAI 兼容接口 |
| Vite 开发服务器 | 5173 | 代理 `/api` 与 `/uploads` 到 8080 |

依赖路径（脚本内已自动探测，均不可用时回退 PATH）：
JDK 17 `D:\program files\jdk17`，Maven 3.9.10，Python 3.12 `D:\program files\python\python.exe`，Node v22 / npm 10，MySQL 客户端/服务端 `C:\Program Files\MySQL\MySQL Server 8.0\bin`。

日志统一在 `.runtime\logs\`：`mysql.*.log`、`backend.out/err.log`、`ai.out/err.log`、`frontend.out/err.log`、`llama-server.out/err.log`、`neo4j.out/err.log`；测试证据：`full_test_*.txt`、`ui_e2e_run*.txt`、`compare_gen.txt`。

---

## 三、目录结构

```
E:\PythonProject5\-AI-Agent-\
├─ backend\            Spring Boot 3.2.6 + MyBatis-Plus 3.5.7 + JJWT + ZXing（包名 com.cup.aiops）
│  ├─ src\main\java\com\cup\aiops\{common, controller, dto, entity, mapper, service}
│  └─ target\aiops-backend-1.0.0.jar
├─ ai-service\         FastAPI + LangChain
│  └─ app\ config.py db.py chunking.py embeddings.py vector_store.py kb.py llm.py graph.py main.py
│     └─ agents\ query_rewrite.py retriever.py generator.py
│  └─ data\milvus_aiops.db  Milvus Lite 持久化文件（集合 aiops_knowledge，37 个切片，768 维 m3e-base 向量）
│     └─ data\vectors.json   旧的本地 numpy 向量库（VECTOR_BACKEND=local 时使用）
├─ frontend\           Vue3.5 + Vite6 + Element Plus 2.9 + Pinia + Vue Router + ECharts + Axios
│  └─ src\{api, layout, router, stores, styles, views}
├─ miniprogram\        微信小程序原生（无框架）
│  └─ pages\{login, home, devices, report, orders, order-detail, ai, mine}
├─ knowledge_base\     8 份知识文档（设备手册 / 点检润滑规程 / 14 条历史故障案例汇编）
├─ sql\                schema.sql（16 张表）· seed_base.sql（角色/用户/设备/备件/15 条预警规则）
├─ scripts\            seed_extra.py · start-all / stop-all / init-db · full_test.py（接口级全量测试）· ui_e2e.py（管理后台浏览器端到端测试，Playwright + Edge 无头）· perf_test.py（并发压测）
├─ docs\               01 需求与架构 · 02 数据库设计 · 03 接口文档 · 04 演示脚本 · 05 MVP 验收记录 · 06 大模型生成对比测试 · 07 压测与性能报告
└─ .runtime\           MySQL 数据目录、llama.cpp 与模型（llm\）、Neo4j harness 工程与数据（neo4j-server\、neo4j\）、UI 测试截图（ui_shots\）与全部服务日志
```

---

## 四、功能清单（2 月 MVP 范围）

**业务主链路（已实现并实测走通）**

- 登录鉴权：JWT + RBAC 四角色（ADMIN / DISPATCHER / ENGINEER / OPERATOR），接口级 `@RequireRole` + 数据归属校验。
- 设备台账：分页检索、类别/状态筛选、CRUD、设备二维码 PNG（ZXing，编码为设备编号如 `DEV-KY-001`）、运行参数（80 条指标）、删除前校验关联工单。
- 工单闭环：`上报(待派单) → 派单(待接单) → 接单(维修中，设备置维修中) → 完成维修(待验收，校验并扣减备件库存) → 验收归档(已归档，设备恢复正常)`，以及 `取消`；全流程写 `work_order_log`，非法状态流转被拒绝；支持现场照片上传。
- 备件管理：库存/安全库存、低库存预警、出入库随工单完成自动扣减。
- 知识库管理：文档 CRUD，保存即切片向量化入库，支持全文查看切片、重建向量索引、混合检索测试面板。
- 运维总览看板：设备/工单统计、**未处理预警数（严重/警告）**、MTTR、MTBF、完成率、状态分布、类别分布、故障分布、近 6 月趋势、最近工单、低库存备件、**未处理预警 Top5**（ECharts 可视化，Redis 30 秒缓存）。
- 用户与角色管理（管理员）。

**2026-12-24 迭代新增（原 3–4 月后移项，均已实现并实测）**

- **规则预警引擎**：`alert_rule` 15 条规则（振动/排气温度/轴承温度/油温/电机温度/减速机温度/柜温/母排温度/压差/油压/出口压力/冷凝压力/冷冻水温度/关节温度 14 条阈值规则 + 维保逾期 1 条），`alert_record` 预警记录；应用启动评估一次 + 每 60 秒定时评估 + `POST /api/alerts/evaluate` 手动评估；同设备同规则仅一条未处理、警告→严重原地升级、已忽略同级不重复、已处理仅在新读数/逾期加剧时复发；预警中心页面（列表/筛选/汇总 5 卡/处理/忽略/规则编辑启停）+ 看板预警卡 + AI/告警缓存联动失效。
- **绩效统计**：`GET /api/stats/performance` 按工程师聚合被派单/归档/在办/完成率/平均维修工时/累计工时/平均响应时长（上报→接单）/平均闭环时长（上报→归档）/8 小时内完成率/紧急度分布/近 6 月归档，另含全局概览、近 6 月趋势、故障类型 TOP8；前端「绩效统计」页 6 卡 + 3 图 + 明细表（仅 ADMIN/DISPATCHER 可见，路由守卫 + 接口双层校验）。
- **Neo4j 知识图谱增强检索（GraphRAG）**：图谱 71 节点（Fault 22 / Device 20 / Part 12 / DeviceCategory 9 / Document 8）、202 关系（MENTIONS 109 / HAS_FAULT 30 / OCCURS_ON 22 / RESOLVED_BY 21 / BELONGS_TO 20）；混合检索先查图得事实与关联文档，再给关联文档切片 +0.06 重排加权；回答带【知识图谱关联（Neo4j）】段与 `graph_facts/graph_docs`，AI 页展示图谱节点数与事实标签；知识库增删改/重建索引自动重建图谱；Neo4j 不可用自动降级。
- **性能压测与扩规模对比**：`scripts\perf_test.py` 覆盖 11 个场景（并发 2~10，1518 请求 0 错误）；种子规模（20 设备 / 53 工单）与扩规模（`scripts\scale_seed.py` 追加到 200 设备 / 745 指标 / 530 工单）对比见 `docs\07-压测与性能报告.md` §7。
- **检索消融与问答效果评测**：`POST :8000/ai/kb/search` 新增可选 `mode`（`vector` / `hybrid` / `hybrid_graph`，默认 `hybrid` 兼容旧调用）；`scripts\eval_retrieval.py` 在 18 道可答题 + 2 道边界题上评测：纯向量 Hit@1 94.4% → 混合检索 100%（+11 ms）；图谱加权无排序增益（648 ms），价值在关系事实注入；生成对比：抽取式 63.0%（6/18 全要点、0.59 s）、本地 3B 78.3%（14/18、49.93 s）、DeepSeek 100%（18/18 全要点、边界拒答 2/2、2.89 s），详见 `docs\08-检索与问答效果评测.md`。
- **DeepSeek 云端大模型实测**：`ai-service\.env` 已切到 `deepseek-chat`（`https://api.deepseek.com/v1`），20 题平均 2.89 s/题（2.28~3.63 s）；本地 llama 配置备份在 `ai-service\.env.bak_llama`（切回只需覆盖 `.env` 并重启 AI 服务）。
- **论文与答辩材料**：`docs\09-毕业论文初稿骨架.md`（摘要、7 章骨架、参考文献）、`docs\10-中期检查与进度报告.md`（含 2027-05 进度表与 2027-02 软件基本正常运行节点）、`docs\11-终期答辩PPT逐页大纲.md`（14 页逐页要点 + 讲稿 + 12 条答辩问答）。

**尚未做 / 受限项（如实列出）**：微信开发者工具运行验证（本机未安装该工具）、独立部署的 Milvus / Neo4j 服务（本机无 Docker/WSL，当前用官方 Milvus Lite 嵌入式引擎与 Neo4j harness，同一套 API）、本地 3B 模型 GPU 推理（本机无 GPU）、毕业设计正式答辩与查重提交（需本人完成）。

**AI 最小可用链路（已实现并实测走通）**

- `POST /api/ai/ask`：查询重写 Agent → 混合检索 Agent（文本知识库 + 若识别到设备则联查 MySQL 实时运行参数）→ 生成 Agent（带 [n] 引用与安全提示）；回答落库 `ai_conversation` / `ai_message`，Redis 10 分钟缓存重复问题。
- 生成 Agent **已接入真实大模型**：LangChain `ChatOpenAI` 走 OpenAI 兼容接口，当前 `.env` 指向 DeepSeek `deepseek-chat`（约 2.9 s/题），输出【故障原因分析】【排查步骤】【维修建议】【安全提示】四段式并带正文内联 `[n]` 引用；也可改 `.env` 三项切回本地 llama.cpp `llama-server`（qwen2.5-3b-instruct，约 50 s/题，模型漏标 `[n]` 时由 `_postprocess_llm_text` 追加末尾参考来源兜底）；LLM 不可用或调用超时时自动回退知识库抽取式生成 `extractive-fallback`，业务不中断。
- 对比开关：`POST /ai/ask` 加 `"force_extractive": true` 可跳过 LLM 走抽取式生成，用于同题对比（见 `docs\06-大模型生成对比测试.md`）。
- AI 不可用时后端返回 503 并提示「已降级为传统工单流转模式」，不影响业务功能；后台顶栏与小程序「我的」均有 AI 在线状态指示。

**3–4 月后移项（有意不在 2 月做）**：知识图谱（Neo4j）、主动预警/规则引擎、绩效统计、压测与性能报告、大模型线上报告等。**（已全部于 2026-12-24 补齐：前四项见上一节；「大模型线上报告」DeepSeek 云端对比见 `docs\08`，扩规模压测见 `docs\07` §7，论文/中期/答辩材料见 `docs\09`~`11`。）**

---

## 五、必须如实说明的四点技术取舍（答辩时可直接讲）

1. **向量库：双实现，当前运行在真实 Milvus 引擎（Milvus Lite）上**：`vector_store.py` 同时实现 `LocalVectorStore`（`data/vectors.json` 持久化）与 `MilvusVectorStore`（`pymilvus.MilvusClient`）。本机无 Docker，采用官方 `milvus-lite`（`pip install milvus-lite`，嵌入式单文件引擎，与远程 Milvus 共用同一套 `MilvusClient` API）：`VECTOR_BACKEND=milvus` + `MILVUS_URI=./data/milvus_aiops.db`，集合 `aiops_knowledge` 已持久化 37 个切片，重启不丢；填 `http://host:19530` 即可切远程 Milvus 服务。283 项全量测试（2026-12-24 13:40 复测，A~N 段）与 73 项浏览器 E2E 均在 milvus-lite 下通过。注意：是 Milvus Lite 嵌入式引擎，不是独立部署的 Milvus 集群。
2. **Embedding 用真实模型 m3e-base**：`moka-ai/m3e-base`（768 维）经 hf-mirror 下载后本地加载，检索是真实向量语义检索；若模型下载失败，`embeddings.py` 会自动降级为 384 维字符 n-gram 哈希向量（`EMBEDDING_BACKEND=auto` 可改为 `hashing` 强制走降级）。当前运行状态见 `http://127.0.0.1:8000/health`。
3. **大模型：本地 llama.cpp 与云端 DeepSeek 均已实测，当前 `.env` 指向 DeepSeek**：本机无 NVIDIA GPU，本地用 llama.cpp CPU 版 `llama-server.exe` 跑 `qwen2.5-3b-instruct-q4_k_m.gguf`（2.1GB，`-t 8`，20 线程反而只有 0.4 tok/s），20 题实测平均 49.93 秒/题（20.4~74.9 s），要点 token 命中 78.3%（14/18），规程题会编数字；已切换 DeepSeek `deepseek-chat`（`LLM_BASE_URL=https://api.deepseek.com/v1`，`LLM_TIMEOUT=180`、`LLM_MAX_TOKENS=900`），20 题平均 2.89 s/题、要点 100%（18/18）、四段式结构完整、逐句 `[n]` 引用、边界题拒答 2/2（`docs\06`、`docs\08`）。**切换方式**：改 `ai-service\.env` 的 `LLM_API_KEY`/`LLM_BASE_URL`/`LLM_MODEL` 三项并重启 AI 服务；本地 llama 三项备份在 `ai-service\.env.bak_llama`，DeepSeek 配置备份在 `ai-service\.env.bak_deepseek`（密钥仅存 `.env`，不写入文档/仓库）。未配置或调用失败自动回退 `extractive-fallback`。
4. **知识图谱：Neo4j 5.26 用 neo4j-harness 内嵌 JVM 运行，不是独立安装的 Neo4j 服务**：本机无 Docker/WSL，且 `dist.neo4j.org` 对任何版本下载均返回 403；改从 Maven 中央仓库取官方 `org.neo4j.test:neo4j-harness:5.26.0`，在 `.runtime\neo4j-server\` 建小 Maven 工程、shade 打成 `neo4j-harness-server-1.0.0.jar`，启动时以 Bolt 协议监听 `127.0.0.1:7687`（无鉴权），数据目录 `.runtime\neo4j\data` 持久化；AI 服务用官方 `neo4j` Python 驱动连接，接口与独立 Neo4j 5.x 完全一致（换 `NEO4J_URI` 即可连独立服务）。如实说明：是内嵌 JVM 形态，不是独立集群。

---

## 六、常见问题

- **前端提示网络异常 / 后端没起**：看 `.runtime\logs\backend.err.log`；8080 被占用先跑 `stop-all.ps1`。
- **页面显示 AI 离线**：AI 服务首次启动要加载 m3e-base（约 15–60 秒），稍等刷新；失败看 `.runtime\logs\ai.err.log`。业务功能不依赖 AI。
- **AI 诊断回答慢（30~90 秒）或提示超时**：说明当前走的是本地 3B 模型（CPU 推理本身较慢），确认 `http://127.0.0.1:11434/health` 返回 `{"status":"ok"}`（`start-all.ps1` 会自动拉起 `llama-server`）；若 11434 未启动，AI 服务等待 LLM 超时（180s）后自动回退抽取式生成（秒级），不会报错。**当前 `.env` 已指向 DeepSeek 云端（2~4 秒/题），一般不会遇到慢响应**；切换到本地模型后才会出现 50~70 秒等待。若 DeepSeek 调用失败同样自动回退抽取式。
- **知识库「已索引」为 0**：执行过 `init-db.ps1` 重置后需要重建索引——管理员登录后台「知识库管理 -> 重建向量索引」，或 `POST /api/knowledge/reindex`（需 ADMIN Token）；AI 服务重启时若发现向量库为空也会自动重建。
- **小程序请求失败**：确认已勾选「不校验合法域名」；真机预览需把 `miniprogram/utils/request.js` 里的 `127.0.0.1` 换成电脑局域网 IP，并确认 Windows 防火墙允许 8080 端口入站。此真机场景本机未实测，仅开发者工具模拟器路径已验证可行。
- **上传的图片在哪**：`backend/uploads/`，经后端静态映射 `/uploads/**` 访问，前端 Vite 已代理 `/uploads`。
- **AI 诊断页显示「图谱：未连接（已降级）」**：Neo4j 未启动（7687 未监听）；执行 `scripts\start-all.ps1` 会自动拉起 harness（约 5~15 秒），或手动 `java -Xms256m -Xmx768m -jar .runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar <绝对路径>\.runtime\neo4j\data 7687`；图谱不可用时问答自动降级为纯向量检索，不影响业务。
- **预警数一直不变 / 不新增**：规则引擎启动评估一次后每 60 秒自动评估，也可在「预警中心」点「立即评估」；同一设备同一规则只保留一条未处理，已忽略的同级预警不会重复生成，已处理预警需有晚于处置时间的新读数才会复发（防止告警风暴）。
- **绩效统计菜单看不到**：该页仅 ADMIN / DISPATCHER 可见（路由守卫 + 接口 `@RequireRole` 双重校验），用 `admin` 或 `dispatcher` 登录。