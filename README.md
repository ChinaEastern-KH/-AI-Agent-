# 基于 AI Agent 的智能设备运维管理系统

软件工程毕业设计 · 2 月 MVP（业务主链路闭环 + AI 最小可用链路）→ 2026-12-24 迭代补齐规则预警引擎、绩效统计、Neo4j 知识图谱增强检索（GraphRAG）、SSE 流式打字机问答、反思生成闭环、工单满意度评价、智能派单推荐、故障热力图、数据库定时备份与并发安全工单号序列

系统由五部分组成：**Spring Boot 后端**（业务与权限、规则预警引擎、绩效统计、智能派单、满意度评价、备份）、**FastAPI + LangChain AI 服务**（知识库 RAG 故障诊断 + 反思闭环 + 流式 SSE + Neo4j 图谱增强检索）、**Neo4j 图谱**（neo4j-harness 内嵌 JVM 跑 Bolt 7687，可选）、**Vue3 + Element Plus 管理后台**、**微信小程序原生端**（扫码报修 / 接单 / 维修 / 流式 AI 诊断 / 满意度评价）。

---

## 一、快速开始（三条命令）

```powershell
cd <项目根目录>

# 1. 停止本项目全部服务（前端 5173 / AI 8000 / 本地大模型 llama.cpp 11434 / OpenVINO 11435 / 后端 8080 / 项目 MySQL 3307 / Neo4j 7687）
powershell -ExecutionPolicy Bypass -File scripts\stop-all.ps1

# 2. 一键启动（自动探测 JDK 17 / Python 虚拟环境 / 便携 MySQL / Redis / Neo4j，按硬件自动选择本地 LLM 后端后拉起并做健康检查；首次缺依赖会尝试创建 .runtime\venv）
powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1

# 3.（可选）重置数据库为初始演示数据；重置后到后台「知识库管理 -> 重建向量索引」点一次
powershell -ExecutionPolicy Bypass -File scripts\init-db.ps1

# 4.（可选）单独执行一次数据库备份（默认保留 14 天，可传 -Keep / -BackupDir）
powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1
```

> **HTTPS 启用（开题报告 2.1 技术指标）**：`application-https.yml` 已内置 HTTPS profile（默认端口 8443，证书路径/密码走环境变量 `SSL_KEY_STORE` / `SSL_KEY_STORE_PASSWORD`）。用 JDK 自带 `keytool` 生成自签名证书后：
> ```powershell
> keytool -genkeypair -alias aiops -keyalg RSA -keysize 2048 -validity 3650 -storetype PKCS12 -keystore backend\config\keystore.p12 -storepass changeit -dname "CN=localhost, OU=SoftwareEngineering, O=CUP, L=Beijing, ST=Beijing, C=CN"
> $env:SPRING_PROFILES_ACTIVE="https"; .\scripts\start-all.ps1
> ```
> 启用后后端地址为 `https://127.0.0.1:8443/api`，将 `miniprogram/utils/request.js` 的 `BASE_URL` 与前端代理目标改为该地址即可；默认仍为 HTTP 8080，不影响本地演示。

> **本地大模型后端自动选择**：`start-all.ps1` 第 5 步调用 `ai-service\llm_finetune\scripts\12_auto_select_backend.ps1`，自动探测硬件：检测到 **NVIDIA GPU → llama.cpp / Qwen CUDA GPU 方案（:11434，`.runtime\llm\llama-cuda`，`-ngl 99`；同时有 Intel 时 NVIDIA 优先）**；无 NVIDIA 但检测到 **Intel CPU/显卡 → OpenVINO（:11435）**；两者都没有回退 llama.cpp CPU（`.runtime\llm\llama-cpu`，`-ngl 0`）。CUDA 版缺失时会提示并回退 CPU 版。对应模型与运行时不随仓库分发（`.gitignore` 忽略），缺失时脚本会提示并回退/跳过，AI 服务按 `ai-service\.env` 配置运行（未配置 Key 则自动回退抽取式生成）。可手动强制或查看判定：`powershell -ExecutionPolicy Bypass -File ai-service\llm_finetune\scripts\12_auto_select_backend.ps1 -CheckOnly`（只探测，含 `llamaGpu` 字段）、`-Backend openvino` / `-Backend llama`（强制切换）、`-SelfTest`（规则自测）。

启动完成后访问：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 管理后台 | http://127.0.0.1:5173 | 账号见下表，密码均为 `123456` |
| 后端接口 | http://127.0.0.1:8080/api/system/health | 返回 mysql / redis / ai 三项状态 |
| AI 服务 | http://127.0.0.1:8000/health | 显示 Embedding 模型、向量库后端（`milvus-lite` 或 `local-numpy-json`）、切片数、LLM 模式、`graph`（Neo4j 连接状态/节点数/关系数） |
| Neo4j 图谱 | bolt://127.0.0.1:7687 | neo4j-harness 内嵌 JVM（无鉴权），默认租户视角 127 节点 / 269 关系（含 Cause/Solution，全图含子租户 167 节点 / 276 关系）；需 `.runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar` 存在（见 §五-4），缺失或未连接时 AI 自动降级、`full_test.py` 自动跳过 N 段 |
| 本地大模型 | http://127.0.0.1:11434/health（llama.cpp）或 http://127.0.0.1:11435/health（OpenVINO） | 由 `12_auto_select_backend.ps1` 按硬件自动选择并启动，OpenAI 兼容接口 `/v1/chat/completions` |
| 微信小程序 | 微信开发者工具导入 `miniprogram/` 目录 | 详情 -> 本地设置 -> 勾选「不校验合法域名…」；2026-12-30 已在本机微信开发者工具模拟器完成 8 页走查（见 `docs\15-微信小程序模拟器验证记录.md`）；后端地址统一由 `miniprogram/config.js` 读取，**真机联调**执行 `powershell -ExecutionPolicy Bypass -File scripts\set-miniprogram-host.ps1`（自动探测局域网 IP 写入 `config.local.js`，可 `-AppId wx...` 写入真实 AppID、`-AddFirewallRule` 放行 8080，`-Reset` 恢复默认） |

### 演示账号

| 用户名 | 姓名 | 角色 | 能做什么 |
| --- | --- | --- | --- |
| admin | 系统管理员 | ADMIN | 全部功能：设备/备件/知识库/用户管理、派单/智能派单、归档、取消、满意度评价、预警评估/处理/忽略/规则阈值、风险提醒转预防性工单、SLA 策略/扫描/值班管理、通知中心发送、绩效统计、重建图谱、手动备份 |
| dispatcher | 李建国 | DISPATCHER | 派单/智能派单、验收归档、取消工单、预警评估/处理/忽略、风险提醒转预防性工单、SLA 扫描/值班增改、绩效统计、重建图谱、查看备份 |
| engineer | 王强 | ENGINEER | 接单、填写维修记录（扣减备件）、提交验收、遥测写入、设备维保登记 |
| engineer2 | 赵敏 | ENGINEER | 同上 |
| operator | 张伟 | OPERATOR | 上报故障、查看本人上报记录、对已归档工单满意度评价 |
| operator2 | 刘洋 | OPERATOR | 同上 |

> 多租户登录：登录页「租户编码」默认 `default`（上述账号均属默认租户）；平台租户 admin 可在「租户管理」创建新租户（自动生成该租户的 ADMIN 账号、9 个设备类别与 17 条预警规则），子租户用户登录时填写对应租户编码即可，数据、看板、AI 问答完全隔离。

---

## 二、本机环境与端口约定

| 组件 | 端口 | 说明 |
| --- | --- | --- |
| 项目 MySQL 8.0.43 | 3307 | 独立实例，数据目录 `.runtime\mysql\data`（或脚本自动探测的便携 MySQL），root 空密码，库 `ai_ops`（系统自带 3306 实例不动） |
| Redis | 6379 | 复用本机已有 Redis 或 `.runtime\tools\redis\redis-server.exe`，无密码，database 5；后端缓存（看板 30s、AI 回答 10min） |
| Spring Boot 3.2.6 | 8080（HTTPS profile 8443） | 产物 `backend\target\aiops-backend-1.0.0.jar`；`SPRING_PROFILES_ACTIVE=https` 时启用 `application-https.yml` |
| FastAPI (uvicorn) | 8000 | `ai-service/app/main.py`；向量库默认 `VECTOR_BACKEND=milvus` + `MILVUS_URI=./data/milvus_aiops.db`（Milvus Lite 嵌入式引擎）；无 milvus-lite 环境可用 `VECTOR_BACKEND=local`（`data/vectors.json`） |
| Neo4j 5.26（neo4j-harness 内嵌 JVM，可选） | 7687 | `.runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar`（shade 140MB），数据持久化到 `.runtime\neo4j\data`，无鉴权；`java -Xms256m -Xmx768m -jar <jar> <dataDir> 7687` |
| llama.cpp `llama-server`（可选） | 11434 | `llama-server.exe`（路径见 `ai-service\llm_finetune\scripts\05_start_llama_server.ps1`）+ 默认模型 `ai-service\llm_finetune\models\aiops-qwen3b-q4_k_m.gguf`（SFT 续训版 Q4_K_M，1840.5MB）；原版 `qwen2.5-3b-instruct-q4_k_m.gguf` 保留在 `.runtime\llm\models\` 供对比，CPU 推理，OpenAI 兼容接口 |
| Vite 开发服务器 | 5173 | 代理 `/api` 与 `/uploads` 到 8080 |

依赖路径（`start-all.ps1` 已自动探测 `.runtime\tools\` 下的便携 JDK 17 / Maven 3.9.9 / MySQL / Redis，以及 `.runtime\venv` 或 `.runtime\venv-lite` 的 Python 环境；均不可用时回退 PATH）。本地 `ai-service\.env` 不入库（`.gitignore` 已忽略 `.env` 与 `.env.bak*`），首次启动可从 `.env.example` 复制后填写 `LLM_API_KEY`；不填 Key 自动回退抽取式生成。

日志统一在 `.runtime\logs\`：`mysql.*.log`、`backend.out/err.log`、`ai.out/err.log`、`frontend.out/err.log`、`llama-server.out/err.log`、`neo4j.out/err.log`；测试证据：`full_test_*.txt`、`ui_e2e_run*.txt`、`compare_gen.txt`。

---

## 三、目录结构

```
-AI-Agent-\（项目根目录，可放任意路径）
├─ backend\            Spring Boot 3.2.6 + MyBatis-Plus 3.5.7 + JJWT + ZXing（包名 com.cup.aiops）
│  ├─ src\main\java\com\cup\aiops\{common, controller, dto, entity, mapper, service}
│  ├─ src\main\resources\application.yml / application-https.yml（HTTPS profile）
│  └─ target\aiops-backend-1.0.0.jar
├─ ai-service\         FastAPI + LangChain
│  └─ app\ config.py db.py chunking.py embeddings.py vector_store.py kb.py llm.py graph.py main.py
│     └─ asr.py triples.py lora.py tenant.py（语音识别 / 三元组抽取 / LoRA 适配器 / 多租户上下文）
│     └─ agents\ query_rewrite.py retriever.py generator.py（含 validate_draft / reflect_if_needed）
│  └─ finetune\ common.py build_dataset.py train_lora_embedding.py eval_embedding.py（嵌入空间 LoRA 微调）
│  └─ llm_finetune\ build_sft_dataset.py · build_factory_external_dataset.py · configs\ · scripts\00~12 · data\ · README.md（本地生成式大模型 Qwen2.5-3B QLoRA 调教流水线；data 已含 493 条 SFT 数据 = 基线 329 + 工厂开源 164，saves/models 不入库）
│  └─ models\ m3e-base\ · whisper\ · lora_adapter.npz（本地模型与适配器，已被 .gitignore 忽略）
│  └─ tests\test_reflection.py  反思闭环单元测试（pytest，9 项）
│  └─ data\milvus_aiops.db  Milvus Lite 持久化文件（集合 aiops_knowledge，37 个切片，768 维 m3e-base 向量；已被 .gitignore 忽略）
│     └─ data\vectors.json   本地 numpy 向量库（VECTOR_BACKEND=local 时使用）
├─ frontend\           Vue3.5 + Vite6 + Element Plus 2.9 + Pinia + Vue Router + ECharts + Axios
│  └─ src\{api, layout, router, stores, styles, views}
├─ miniprogram\        微信小程序原生（无框架）
│  └─ pages\{login, home, devices, report, orders, order-detail, ai, mine}
├─ knowledge_base\     8 份知识文档（设备手册 / 点检润滑规程 / 14 条历史故障案例汇编）
├─ sql\                schema.sql（32 张表，含 biz_sequence / sys_tenant / work_order_collab / knowledge_triple / device_risk_alert / device_telemetry / device_maintenance_record / sla_policy / on_call_schedule / notification / risk_model_config / risk_feedback / ops_case / ai_feedback / learning_sample / model_iteration）· seed_base.sql（角色/用户/设备/备件/17 条预警规则）· migration_20261224.sql · migration_20261224_multi_tenant.sql（老库手动迁移脚本）
├─ scripts\            seed_extra.py · start-all / stop-all / init-db / backup-db · full_test.py（接口级全量测试）· ui_e2e.py（管理后台浏览器端到端测试，Playwright + Edge 无头）· ui_stream_fault_test.py（Web SSE 故障注入专项）· ui_new_features.py · telemetry_simulator.py（设备遥测模拟器，normal/degrade/spike）· train_fault_model.py（P1 故障预测/RUL 离线训练与规则基线对比实验）· experiment_public_datasets.py（UCI AI4I 2020 + NASA C-MAPSS FD001 公开数据集离线实验）· offline_selfcheck.py（离线/弱网自检）· mp_flow_test.js（小程序流程测试）· logic_closure_audit.py（逻辑与闭环专项探针）· learning_closure_test.py（运维经验沉淀 + 反馈学习闭环端到端测试，132 项）· ui_learning_pages.py（经验案例库/学习闭环页面浏览器冒烟）· perf_test.py（并发压测）· eval_retrieval.py（检索消融与问答评测）
├─ docs\               01 需求与架构 · 02 数据库设计 · 03 接口文档 · 04 演示脚本 · 05 MVP 验收记录 · 06 大模型生成对比测试 · 07 压测与性能报告 · 08 检索与问答效果评测 · 09 毕业论文初稿骨架 · 10 中期检查与进度报告 · 11 终期答辩 PPT 逐页大纲 · 12 开题承诺补齐实现与验证报告 · 13 本地大模型 LoRA 调教实验 · 14 OpenVINO 端侧推理后端实测 · 15 微信小程序模拟器验证记录 · 16 工厂开源数据采集与外部 SFT 数据集 · 17 全量功能与逻辑检查报告 · 18 角色工作台与显式 Agent 编排改造说明 · 19 设备风险预测与潜在需求规划 · 20 智能运维 P0 能力补齐说明 · 21 智能运维 P1 能力补齐说明 · 22 多Agent全功能落点、公开数据集实验与离线弱网验证 · 23 运维经验沉淀与反馈学习闭环说明 · experiments\fault_model_metrics.json（P1 离线实验指标产物）· experiments\public_datasets_metrics.json（AI4I 2020 / C-MAPSS FD001 公开数据集实验指标）
└─ .runtime\           本地运行时（已被 .gitignore 忽略）：便携工具（tools\）、MySQL 数据目录、llama.cpp 与模型（llm\）、Neo4j harness 工程与数据（neo4j-server\、neo4j\）、UI 测试截图（ui_shots\）与全部服务日志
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

- **规则预警引擎**：`alert_rule` 17 条规则（振动/排气温度/轴承温度/油温/电机温度/减速机温度/柜温/母排温度/压差/油压/出口压力/冷凝压力/冷冻水温度/关节温度 14 条指标阈值 + 维保逾期 1 条 + 累计运行时长 `run_hours`（16000/20000h）+ 近 30 天故障频次 `fault_freq`（8/12 次）），`alert_record` 预警记录；应用启动评估一次（晚于 `SchemaUpgradeRunner` 自动结构升级）+ 每 60 秒定时评估 + `POST /api/alerts/evaluate` 手动评估；同设备同规则仅一条未处理、警告→严重原地升级、已忽略同级不重复、已处理仅在新读数/逾期加剧时复发；预警中心页面（列表/筛选/汇总 5 卡/处理/忽略/规则编辑启停）+ 看板预警卡 + AI/告警缓存联动失效。
- **绩效统计**：`GET /api/stats/performance` 按工程师聚合被派单/归档/在办/完成率/平均维修工时/累计工时/平均响应时长（上报→接单）/平均闭环时长（上报→归档）/8 小时内完成率/满意度均分与评价数/紧急度分布/近 6 月归档，另含全局概览（含 `avgSatisfaction` / `ratedCount` / `satisfactionRate`）、近 6 月趋势、故障类型 TOP8；前端「绩效统计」页 6 卡 + 3 图 + 明细表（仅 ADMIN/DISPATCHER 可见，路由守卫 + 接口双层校验）。
- **工单满意度评价**：已归档工单可由上报人本人或 ADMIN 一次性评价 1~5 星 + ≤200 字评语（`POST /api/work-orders/{id}/rate`），写 `RATE` 日志并同步进绩效与派单推荐权重；重复评价返回 400、越权返回 403。Web 工单详情与小程序工单详情均已接入。
- **智能派单推荐**：`GET /api/work-orders/{id}/dispatch-recommend` 按「在办负载 40 + 同类设备维修经验 35 + 同类故障经验 15 + 历史满意度 10」打分排序并给出推荐理由；`POST /api/work-orders/{id}/auto-assign` 一键派给第 1 名（仅「待派单」可执行）。Web 与小程序均支持。
- **故障热力图**：看板新增 `faultHeatmap`（设备类别 × 近 6 月已归档工单数），前端 ECharts 热力图展示。
- **SSE 流式打字机问答（开题报告 2.1 指标）**：`POST /api/ai/ask/stream` 按 `meta → delta… → (replace) → done → saved` 推送事件；Web AI 页可切换流式/非流式，小程序用 `wx.request` `enableChunked` + `onChunkReceived` + 自研增量 UTF-8 解码器实现流式渲染，流失败自动回退 `/ai/ask`。
- **生成反思闭环**：`validate_draft` 校验长度、引用编号范围、四段式结构与 `[n]` 引用，问题清单驱动 LLM 单次修复，仅问题数不增加才采纳，最后剥离越界引用；`ai-service/tests/test_reflection.py` 9 项 pytest 全通过。
- **数据库定时备份**：`DatabaseBackupService` 每日 02:30 自动备份（`mysqldump` 优先、失败回退 JDBC 逻辑导出），保留 14 天；`POST /api/system/backup`（ADMIN）手动备份，`GET /api/system/backups`（ADMIN/DISPATCHER）查看配置与历史文件；另提供独立脚本 `scripts\backup-db.ps1`。
- **并发安全工单号序列**：`biz_sequence` 计数器表原子 UPSERT 发号（非事务方法先取号、再进业务事务），Hikari 连接池上限 20；50 线程并发上报 0 错误、工单号 50/50 唯一、100% 在 1 秒内完成（最大 962.8ms）。
- **自动结构升级与 HTTPS profile**：`SchemaUpgradeRunner` 启动时幂等补齐满意度列、`biz_sequence` 表与 2 条新规则（老库免手工迁移，同时保留 `sql\migration_20261224.sql`）；`application-https.yml` 提供开箱即用 HTTPS 配置。
- **Neo4j 知识图谱增强检索（GraphRAG）**：图谱默认租户视角 127 节点 / 269 关系（Fault / Device / Part / DeviceCategory / Document 基础图 + Cause/Solution 原因方案实体，子租户节点隔离，全图 167 节点 / 276 关系）；混合检索先查图得事实与关联文档，再给关联文档切片 +0.06 重排加权；回答带【知识图谱关联（Neo4j）】段与 `graph_facts/graph_docs`，AI 页展示图谱节点数与事实标签；知识库增删改/重建索引自动重建图谱；Neo4j 不可用自动降级。
- **性能压测与扩规模对比**：`scripts\perf_test.py` 当前覆盖 16 个场景（新增 50 并发看板/设备/工单读与 50 线程小程序并发写库），实测 **3068 次请求、0 错误**；50 并发读 P95 460~510 ms，50 并发上报写库平均 481.3 ms、P95 852.5 ms、最大 962.8 ms，**100% ≤1s 且工单号零重号**（满足开题报告 ≥50 节点并发与移动端入库 ≤1s 指标）。早期 11 场景 1518 请求基线与扩规模（200 设备 / 745 指标 / 530 工单）对比见 `docs\07-压测与性能报告.md` §7（历史数据，保留原口径）。
- **检索消融与问答效果评测**：`POST :8000/ai/kb/search` 新增可选 `mode`（`vector` / `hybrid` / `hybrid_graph`，默认 `hybrid` 兼容旧调用）；`scripts\eval_retrieval.py` 在 18 道可答题 + 2 道边界题上评测：纯向量 Hit@1 94.4% → 混合检索 100%（+11 ms）；图谱加权无排序增益（648 ms），价值在关系事实注入；生成对比：抽取式 63.0%（6/18 全要点、0.59 s）、本地 3B 78.3%（14/18、49.93 s）、DeepSeek 100%（18/18 全要点、边界拒答 2/2、2.89 s），详见 `docs\08-检索与问答效果评测.md`。
- **大模型全面本地化（2026-12-31）**：运行期只使用本机推理服务（llama.cpp `127.0.0.1:11434/v1` 或仅 Intel 机器的 OpenVINO `127.0.0.1:11435/v1`），`ai-service\.env` 与 `.env.example` 默认均为本机 llama 并新增 `LLM_LOCAL_ONLY=true`（`app/llm.py` 对非 127.0.0.1/localhost/::1 地址直接拒绝并回退 `extractive-fallback`）；含云端 Key 的旧备份 `.env.bak_before_local` 已删除，`07_switch_env_back.ps1` 改为兼容别名（等价切回本地 llama）。**历史对照数据保留**：`deepseek-chat`（`https://api.deepseek.com/v1`）曾实测 20 题平均 2.89 s/题（`docs\06`、`docs\08`），仅作为论文中的云端对比基线，配置已不支持切回云端；`.env` 与 `.env.bak*` 均已加入 `.gitignore`，仅本地保存。当前 `.env` 由 `12_auto_select_backend.ps1` 自动维护：本机指向 llama.cpp 本地微调模型 `aiops-qwen3b-local@http://127.0.0.1:11434/v1`；可用 `-Backend openvino`（或 `10_switch_env_openvino.ps1`）手动强制 OpenVINO 做对比演示，`11_switch_env_llama.ps1` 切回 llama。
- **多租户数据隔离（2026-12-24 补齐）**：新增 `sys_tenant`，16 张业务表加 `tenant_id`、6 个全局唯一索引迁移为租户内唯一（老库由 `SchemaUpgradeRunner` 启动时幂等迁移，旧数据回填默认租户 1）；MyBatis-Plus `TenantLineInnerInterceptor` 自动过滤/写入，JWT 携带 `tenantId/tenantCode/tenantName`，登录支持可选 `tenantCode`（缺省 `default`，兼容旧端）；看板缓存键按租户区分、`AiGateway`（含 SSE）加 `X-Tenant-Id`、AI 服务 ASGI 中间件 + ContextVar 对 db/kb/vector_store/graph/triples 全链路租户过滤；`/api/tenants` 列表/创建（复制默认租户 9 个设备类别 + 17 条预警规则 + 建租户管理员）/启停/current，仅平台租户 ADMIN 可管理（子租户管理员越权被拒，前端菜单与路由同步隐藏拦截）；前端新增「租户管理」页。边界路径已补测：子租户上传知识文档→索引→仅本租户可检索/问答、子租户工单全流程（上报→派单→接单→完成→归档）、子租户预警编号 `ALT{租户ID}-yyyyMMddNNN` 与每 60 s 定时评估逐租户执行（不串默认租户）。
- **可视化应急指挥大屏 + 跨部门调度（2026-12-24 补齐）**：新表 `work_order_collab`；`GET /api/command/overview` 聚合 KPI、严重预警、24 h 预警趋势、在办工单（含协作待处理数）、工程师负载、设备状态、故障热力图、协作任务；`/api/command/depts`、`GET/POST /api/work-orders/{id}/collabs`、`PUT /api/command/collabs/{id}/status`（待响应→处理中→已完成，写 `COLLAB` 处理记录并联动看板缓存失效）；前端 `/command` 深色全屏大屏（10 s 自动刷新、ECharts、一键智能派单、新建/推进协作）+ 工单详情「跨部门协作调度」卡片。
- **语音上报 ASR（2026-12-24 补齐）**：AI 服务 `app/asr.py` 懒加载 `faster-whisper base` int8（CPU，缓存在 `ai-service\models\whisper`，中文 `initial_prompt` + VAD + `zhconv` 繁转简）；`POST /ai/asr` / `POST /api/ai/asr`（multipart 字段 `file`，任意登录角色）；Web 工单上报弹窗「🎤 语音输入」（MediaRecorder → 转文字追加描述），小程序 `report` 页 `wx.getRecorderManager()` 录音 mp3 + `wx.uploadFile` 上传。实测：5.94 s 合成语音约 1.1~1.5 s 转出「3号空压机排气温度过高报警,请尽快安排维修。」；WAV/MP3/WebM(Opus)/M4A(AAC)/OGG(Vorbis) 5 种格式结果一致；Edge 无头假麦克风（`--use-fake-device-for-media-stream` 喂 WAV）走通「点击语音输入→MediaRecorder 录音→停止→自动转写回填故障描述」全链路。
- **知识图谱「故障原因 / 维修方案」+ LLM 自动抽取（2026-12-24 补齐）**：新表 `knowledge_triple`；`POST /ai/graph/extract`（ADMIN/DISPATCHER）按文档每 2 个切片一批、4 线程调用 DeepSeek 抽取 JSON 三元组并去重入库（实测 37 切片 / 19 批 / 15.1 s → 198 条、20 类故障）；`GET /ai/graph/triples?fault=` 查询；`graph.py` 重建时生成 `Cause/Solution` 节点与 `FAULT_CAUSED_BY/FAULT_SOLVED_BY` 关系；Neo4j 连接态重建实测 **434 节点 / 598 关系**（基础图 71/202 + Cause 181 + Solution 182 节点 + FAULT_CAUSED_BY 198 + FAULT_SOLVED_BY 198 关系，图谱查询/问答返回「可能原因/维修方案」事实），Neo4j 不可用时自动降级为 MySQL 三元组兜底；知识库页新增「LLM 抽取原因/方案」「查看三元组」。`.runtime\neo4j-server` 已重建 Maven 工程并打包 `neo4j-harness-server-1.0.0.jar`（146.9 MB，`start-all.ps1` 可自动拉起）。
- **轻量级微调 LoRA 适配器（2026-12-24 补齐，当日晚间重跑）**：冻结 `m3e-base`（768 维，`ai-service\models\m3e-base`），只训练查询侧低秩矩阵 `q'=normalize(q+scale·(q·A)·B)`（rank 16，24,576 参数，底座冻结）；`finetune\` 四个脚本：`build_dataset.py`（DeepSeek 为每个切片生成口吻自然提问，`--per-chunk 2` 产出 74 条、`--per-chunk 4` 产出 148 条）、`train_lora_embedding.py`（PyTorch InfoNCE，候选池=全部 37 切片，按验证集 loss 早停选优，输出默认适配器 + `lora_adapter_meta.json`）、`eval_embedding.py`（18 题对比，产出 `.runtime\lora_eval.json`）；`app/lora.py` + `embeddings.encode_query()` 运行时接入，默认 `EMBEDDING_LORA_ENABLED=false`。**如实结果**：改进后重跑 3 组配置（v2_2x / v2_4x / v2_4x_r8），验证集最优的 v2_4x 设为默认适配器（bestValLoss 2.8919 @step 375），其 18 题评测 Hit@1 83.3%（基线 94.4%）、Hit@3/5 100%、Recall@5 0.972、MRR 0.917；E04 主文档名次 3→1 修复，但 E07/E11/E16 从第 1 降至第 2、E06 次文档跌出 Top-5，**整体仍低于基线**。另以 `EMBEDDING_BACKEND=sentence_transformers + 本地 m3e + LoRA=true` 实测在线检索链路（`/health` embedder 768d、lora.active=true、E04/E16/E02/E18 Top1 均命中），随后已恢复 hashing 基线与原向量库。默认关闭不影响基线，详见 `docs\12` §5。
- **自主调教本地生成式大模型（QLoRA SFT，2026-12-29 补齐工程与数据）**：`ai-service\llm_finetune\` 提供一整套可执行资产——`build_sft_dataset.py` 从真实库（37 切片 / 198 三元组 / 42 条归档工单）构造 **329 条 ShareGPT 格式 SFT 数据**（train 297 / val 32；4 类来源 + 12 条边界拒答；提示与 `app/llm.py` + `generator.build_llm_input` 的生产 RAG 输入完全对齐，答案四段式并带 `[1]` 引用；内置结构/数字防幻觉/评测题去重/样本去重校验）。原设计调用 DeepSeek 合成更高质量数据，但本机 DeepSeek 实测 **402 余额不足**，脚本自动回退纯本地规则模式（`--mode auto|rule|llm`，零 API 费用，`dataset_stats.json` 如实记录 `mode=rule`）。配套 `configs\qwen3b_qlora_4070.yaml`（4bit QLoRA，rank 16/alpha 32，cutoff 1024，batch1×累积8，4 epochs，逐 epoch 验证选最优，面向 RTX 4070 Laptop 8GB 显存）、`qwen3b_export.yaml`（CPU 合并导出）、`scripts\00~08`（环境自检→训练→合并→GGUF F16→Q4_K_M→llama-server→切 `.env` 重启 AI→`tuned3b` 20 题评测→切回原环境，全部通过 PowerShell 语法校验）；`scripts\eval_retrieval.py` 固定 label 已加入 `tuned3b`，与抽取式/DeepSeek/原版 3B 同口径四列对比。**2026-12-29 已在 RTX 4070 Laptop（8GB）上端到端实跑**：训练 4 epochs / 152 步 / 30 分 42 秒（显存约 6.9GB 增量，无 OOM；eval_loss 0.001475，最优 checkpoint-152），合并 5896.9MB → GGUF F16 5892.1MB → Q4_K_M 1840.5MB（均成功），llama-server 本地部署并切换 `.env`（`/health` 显示 `llm:aiops-qwen3b-local@http://127.0.0.1:11434/v1`、`chunks=37`），`tuned3b` 20/20 题成功：**要点命中 45.6%（7/18 全要点）、四段结构 4.0/4、正文内联引用 20/20（平均 7.85 处）、边界拒答 2/2、平均 32.37 s/题**；如实结论是格式/引用/拒答明显提升，但规则数据短且模板化导致事实要点召回低于原版 3B（78.3%），改进方向见 `docs\13` 第 6.3 节（`--mode llm` 更详细数据重训、降过拟合）。评测为 CPU 8 线程（`-ngl 0`），GPU 版 llama-server 未构建。**2026-12-30 续训更新**：合并工厂开源三数据集 164 条（CFDK 空压机维修工单 80 / FailureSensorIQ 60 / AI4I 2020 24，见 `docs\16`）后共 **493 条**（train 445 / val 48），4070 上续训 3 epochs / 168 步（`eval_loss=0.015438380651175976`），重新合并导出 GGUF Q4_K_M 与 OpenVINO int4（12-30 03:59~04:01），双后端接口级全量各 400/400 通过；续训权重 20 题复评见 `docs\13` §10 与 `docs\14`（`scripts\13_reeval_both_backends.ps1` 一键复评）。**2026-12-31 拒答补训（r3）已在本机 RTX 4070 Laptop 8GB 实跑完成**：`build_refusal_samples.py` 在 493 条上追加 65 条拒答样本 → `data_r3\` 558 条（train 504 / val 54，与评测集零泄漏）；`configs\qwen3b_qlora_4070_r3.yaml`（以 r2 合并权重为基座、2 epochs、lr 5e-5、`optim=paged_adamw_8bit`）训练 2 epochs / 126 步 / 4022 s（67 分钟，train_loss 0.0878，eval_loss 0.0544→0.0308，best checkpoint-126）；`scripts\14_train_refusal_r3.ps1` 完成合并（5896.9MB）→ GGUF F16（5892.1MB）→ Q4_K_M（1840.5MB）→ OpenVINO int4（1694.4MB）；`scripts\15_activate_r3_reeval.ps1` 归档 r2 到 `models\archive_r2_20261230_2344\` 并激活 r3；20 题双后端复评（`scripts\13_reeval_both_backends.ps1`）**20/20 成功**：tuned3b r3 要点 45.6%（7/18）、四段 4.0/4、内联 20/20（4.65 处）、边界关键词 **1/2**、35.96s、255 字；ov3b r3 要点 **69.6%（11/18）**、四段 3.7/4、内联 20/20（4.65 处）、边界 **1/2**、134.95s、884 字。如实结论：拒答 0/2→1/2（B02 明确拒答，B01 llama 软拒答/OV 未声明），OV 事实要点 +4 题全要点，但 llama 事实要点 9/18→7/18 回退、OV 输出变长耗时上升；r2 可回退（把归档目录权重移回 `models\` 重启双后端），详见 `docs\13` §10.6、`docs\14` §7。
- **OpenVINO 端侧推理后端（2026-12-29 加装并实测）**：新建独立 `.runtime\ov-venv`（`openvino 2026.5.1` / `openvino-genai 2026.5.1.0` / `optimum-intel 2.4.1` / `nncf 3.5.0`，通过 `.pth` 复用训练环境 torch/transformers），用 `optimum-cli export openvino --weight-format int4 --group-size 128 --ratio 1.0` 把合并后的 `aiops-qwen3b-merged` 导出为 `models\aiops-qwen3b-ov-int4`（1694.4MB，90% 层 int4_asym）；新增 `scripts\ov_openai_server.py`（OpenAI 兼容 :11435）及 `09_start_ov_server.ps1` / `10_switch_env_openvino.ps1` / `11_switch_env_llama.ps1` / `12_auto_select_backend.ps1`（按硬件自动选择：NVIDIA→llama.cpp、仅 Intel→OpenVINO、两者都无→llama.cpp，NVIDIA 与 Intel 同时存在时 NVIDIA 优先；`start-all.ps1` 第 5 步已接入，`stop-all.ps1` 已补 11435；`-SelfTest` 4 条规则用例全通过，实测 `-Backend openvino` 与自动切回 llama 均成功）。实测 AI `/health` 切到 `aiops-qwen3b-ov-int4`，`/ai/ask` 与 `/ai/ask/stream` 均成功；`ov3b` 20 题：**要点命中 65.2%（10/18 全要点）、四段 3.85/4、正文内联引用 20/20（均 6.55 处）、边界拒答 1/2、平均 44.64 s/题、平均 340.1 字、20/20 成功**，高于 `tuned3b`（45.6%/7/18），但边界拒答和耗时弱于 `tuned3b`。另修复 `/ai/ask/stream` 在识别到设备时因 `datetime` 不可 JSON 序列化报错的 Bug（`sse()` 加 `default=str`）。OpenVINO 只用 Intel CPU/Iris Xe（不用 RTX 4070，本机无 NPU），iGPU 冒烟输出退化未用于正式评测；详见 `docs\14-OpenVINO端侧推理后端实测.md`。
- **角色工作台与显式 Agent 编排（2026-12-31 改造）**：新增 `GET /api/workbench/overview` 与前端「我的工作台」默认首页，四类角色（一线操作工/维修工程师/调度员/系统管理员）看到不同的职责、指标卡、待办分组、快捷入口与关注清单（操作工 4 项菜单；调度员/管理员有运营分析与指挥大屏；子租户管理员无租户管理）；工单列表按角色隔离（工程师默认只看指派给本人，操作工只看本人上报），工单详情非上报人/被指派工程师返回 403。AI 服务新增 `AgentOrchestrator` 显式状态机：`Plan → Rewrite → Route → Hybrid-Retrieve → Generate → Review ⇄ Reflection(最多1轮) → Audit`，`/ai/ask` 与 `/ai/ask/stream` 返回完整 `agent_trace`（每步 Agent、动作、状态、轮次、耗时、摘要、决策依据）与 `orchestration` 摘要，AI 诊断页展示「Agent 协作链路」面板；小程序首页同步改为按角色展示指标卡/待办/快捷入口。详见 `docs\18-角色工作台与显式Agent编排改造说明.md`。
- **设备风险预测与主动提醒（2026-12-31 补齐）**：新增 `RiskService`/`RiskController` 与表 `device_risk_alert`（`SchemaUpgradeRunner` 自动建表，加入租户白名单），启动后、每 60 秒定时与 `POST /api/risk/evaluate`（ADMIN/DISPATCHER）对正常/维修中设备做多因子可解释风险评分（指标逼近阈值 35 + 劣化趋势 10 + 维保倒计时 15 + 近30天故障频次 20 + 累计运行时长 10 + 当前异常状态 10，0-100 分，分紧急≥70 / 高风险≥55 / 中风险≥35 / 低风险，附未来 24-72 小时 / 3-7 天 / 7 天内预测窗口与处置建议）；高风险及以上自动生成风险提醒（编号 `RK+日期+流水`，子租户 `RKT{id}-` 前缀），同设备未处理提醒幂等更新/升级，已处理或已忽略后仅当等级升级或分数再涨≥5 分才复发；接口 `GET /api/risk/overview`（登录可读）、`GET /api/risk/alerts`、`POST /api/risk/alerts/{id}/handle`、`POST /api/risk/alerts/{id}/ignore`；前端预警中心新增「设备风险预测与主动提醒」面板（5 概览格、评分表、风险提醒表、因子明细弹窗、立即扫描），工作台顶部新增风险提醒条。种子库实测：监控 19 台（排除停用 1 台）、高风险 2 台（2号离心泵 65.5、3号空压机 64.6）、中风险 6 台、低风险 11 台，自动生成 2 条未处理风险提醒。当前为可解释规则加权模型（非黑盒深度学习，单次快照时趋势因子记 0 并标注样本不足），后续时序 ML、实时遥测、推送等潜在需求见 `docs\19-设备风险预测与潜在需求规划.md`。
- **智能运维 P0 能力补齐（2026-12-31，评审需求「先补上 P0」）**：在全本地大模型/角色工作台/设备风险预测基础上一次补齐四段运维闭环——① **遥测时序与模拟器**：新表 `device_telemetry`，`POST /api/telemetry/ingest`（ADMIN/DISPATCHER/ENGINEER，写入同时同步 `device_metric` 最新快照）、`GET /api/devices/{id}/telemetry?metricKey=&hours=24`（分指标点数/统计/变化率/匹配阈值）、`GET /api/telemetry/overview`（近 24h 点数/在线/离线设备），`scripts\telemetry_simulator.py` 支持 `normal|degrade|spike` 场景并可 `--evaluate` 触发风险扫描；风险模型趋势因子优先读取近 72h 遥测最近两点，实测劣化场景趋势因子 0→10 满分。② **健康档案与全生命周期时间线**：`GET /api/devices/{id}/health-profile` 聚合设备/风险分与健康分/最新指标/工单统计/维保计划/近期遥测/最多 120 条倒序时间线（建档、购置、工单全状态、维保、规则预警、风险提醒）；`GET/POST /api/devices/{id}/maintenance-records` 登记保养/点检/维修/换件并联动设备维保日期与周期；工单归档自动沉淀维保记录；设备详情抽屉新增健康分卡 + SVG 折线趋势 + 维保记录与登记弹窗 + 时间线。③ **风险提醒一键转预防性工单**：`POST /api/risk/alerts/{id}/to-work-order`（ADMIN/DISPATCHER），生成标题 `【预防性检修】...`、`faultType=预防性维护`、`source_type=RISK_ALERT`、来源标签与 `CREATE` 日志；已转提醒幂等返回原工单；已忽略/人工已处理无工单拒绝；预警中心支持按钮转工单并显示可跳转工单号，工单列表/详情展示来源与 SLA；预防性工单不回流计入故障频次与风险模型，避免循环提醒。④ **SLA 超时升级 + 值班 + 统一通知中心**：新表 `sla_policy / on_call_schedule / notification`，启动为各租户预置高 15/120、中 60/480、低 240/1440 分钟策略；`SlaService` 计算响应/解决截止与 `正常/即将超时/响应超时/解决超时/已完成/已取消`、超时≥一个周期为严重；应用启动后 75s 起每 60s 逐租户扫描并支持 `POST /api/sla/evaluate`，向负责人 + ADMIN/DISPATCHER + 当班值班人发通知并按 `SLA:{阶段}:{工单}:{级别}` 去重、升级再次发送；`GET/PUT /api/sla/overview|policies`、`GET/POST/PUT/DELETE /api/oncall`、`GET /api/notifications`（列表/汇总/单条已读/全部已读/手动发送）；前端新增「SLA 与值班」页（5 KPI/工单 SLA 表/策略编辑/今日值班与值班 CRUD/立即扫描）、「通知中心」页与顶栏通知铃铛（30s 未读角标，操作工菜单仍保持 4 项），工单列表/详情补 SLA 状态。5 张新表均加入租户插件白名单。详见 `docs\20-智能运维P0能力补齐说明.md`。
- **智能运维 P1 能力补齐（2026-12-31，需求「再补上 P1」）**：对应 `docs\19` §6 四项——① **故障预测实验与模型卡**：`scripts\train_fault_model.py` 用可复现半合成物理仿真数据（1200 样本 = 训练 960 / 测试 240，seed 42，12 维时序/维保/运行/覆盖度特征）训练 `LogisticRegression(24h/72h) + Ridge(RUL)`，产出 `backend\src\main\resources\models\fault_model.json` 与 `docs\experiments\fault_model_metrics.json`；测试集 24h Accuracy 0.9000 / Precision 0.8734 / Recall 0.8313 / F1 0.8519 / ROC-AUC 0.9698 / 平均提前 12.31h，72h Accuracy 0.9375 / Precision 0.9484 / Recall 0.9545 / F1 0.9515 / ROC-AUC 0.9864 / 提前 27.82h；RUL MAE 131.24h / RMSE 174.41h；相对规则加权基线 24h ROC-AUC +0.1384、F1 +0.0714，72h ROC-AUC +0.0997、F1 +0.0412，RUL MAE 改善 94.81h。Java `RiskMlService` 启动加载模型并标准库推理（不外呼云服务），ML 只作辅助字段附加到风险评分，告警仍由可解释六因子规则分决定；`GET /api/risk/model-card` 返回模型卡/特征/基线对比。② **RUL 剩余寿命**：`RulService` 取趋势外推/维保窗口/20000h 运行参考/ML 岭回归四边界最小，输出剩余小时/天数、紧急/偏高/中/充足、置信度、限制因素、维护建议与推荐维保日期；`GET /api/risk/rul` 按剩余小时升序返回排程与汇总（工程估计，不替代现场检测）。③ **误报反馈闭环与权重可配置**：新表 `risk_feedback` 记处理/忽略动作、误报标记、原因与操作人；`GET /api/risk/feedback/stats` 返回误报率、按等级分桶、调整建议与最近反馈；新表 `risk_model_config` 持久化六因子权重与三级阈值并递增版本，`GET/PUT /api/risk/model-config`（写仅 ADMIN，校验权重合计=100 与 中<高<紧急）；处理/忽略接口支持 `falsePositive` 标记。④ **数据质量监测**：`DataQualityService` 检测无数据（风险等级「数据不足」不判低风险）/超过24h、72h未上报（封顶35分）/近24h缺指标/近72h突变（SPIKE -20）/缓慢漂移（DRIFT -15），输出 0–100 质量分、问题清单与置信度；`GET /api/risk/data-quality`；风险总览 summary 增加 `insufficientData/staleDevices/poorQualityDevices/avgDataQuality`，风险摘要标注数据质量。前端预警中心新增 P1 指标条、模型卡与 12 维特征表、数据质量/RUL 排程卡片、误报反馈闭环卡片、因子明细 ML/RUL/数据质量卡片和管理员「权重配置」弹窗；设备详情健康档案新增 RUL/ML 故障概率/数据质量三张卡片。两张新表均加入租户插件白名单（schema 28 张表）。详见 `docs\21-智能运维P1能力补齐说明.md`。

- **运维经验沉淀与反馈学习闭环（2026-12-31，需求「把 P0P1 全都补了」）**：新增 4 张表 `ops_case / ai_feedback / learning_sample / model_iteration`（`SchemaUpgradeRunner` 自动建表 + 租户白名单 + `ai_conversation.order_id` 索引）与 `OpsCaseService/Controller`、`LearningService/Controller`。**P0**：工单验收归档事务内自动生成结构化运维经验卡草稿（故障现象 / 关联工单 AI 诊断快照 / 从维修记录正则抽取根因 / 维修步骤 / 备件工时 / 满意度 / 可复用建议），工程师编辑补根因、提交审核，管理员/调度员退回或通过发布；发布后写入 `knowledge_doc`（来源「工单复盘」）并向量化、写 `knowledge_triple`（method=工单复盘）并重建 Neo4j 图谱，可被 `/ai/ask` 检索并引用，已发布修订同步重写文档/三元组/样本，满意度同步到经验卡。**P1**：Web AI 页与小程序新增回答反馈（有帮助 / 纠正 / 无帮助及原因），`POST /api/ai/messages/{id}/feedback` 按“同一消息+用户”唯一入库并映射为 `sft / refusal / negative` 样本；风险处理/忽略反馈自动生成 `risk` 校准样本；统一 `learning_sample` 样本池支持人工编辑、采纳、驳回、幂等同步；`POST /api/learning/export` 导出 ShareGPT 格式 `sft/拒答` JSONL 与风险校准 JSONL 到 `ai-service/llm_finetune/data/feedback_export`（gitignore，可下载）；`model_iteration` 模型迭代台账支持登记、指标 JSON 校验、标记待发布、发布（唯一生效）、回滚到历史发布版本并记审计——**如实边界：发布/回滚只维护版本台账，真实权重仍由离线脚本人工切换部署，不做运行时在线改参**。Web 新增「经验案例库」「学习闭环」页，工单详情与小程序工单详情显示只读运维经验卡；小程序保持交付版风格无测试字样。详见 `docs\23-运维经验沉淀与反馈学习闭环说明.md`。

- **工程收尾与专项测试补充（2027-01-02）**：① `sql\seed_base.sql` 中设备 5 状态与在办待验收工单对齐为“维修中”；用临时库 `ai_ops_initcheck` 从 `schema.sql` + `seed_base.sql` + `seed_extra.py` 全新初始化核对：32 表 / 20 设备（正常 16·维修中 3·停用 1）/ 53 工单 / 8 知识文档 / 17 条预警规则，与运行基线一致。② 新增后端单测 `AiControllerStreamTest`（2 项）+ `KnowledgeServiceTest`（4 项），覆盖 SSE 异常补发 `error` 事件、不泄露内部异常、知识索引/重建失败清理旧切片与旧向量、删除清理三元组/案例引用；`scripts\logic_closure_audit.py` 扩展到 **60/60**（新增 I 段知识库删除闭环：切片/三元组/`ops_case.kb_doc_id`/AI 计数清理且 30s 内完成）；新增 `scripts\ui_stream_fault_test.py` **7/7**（浏览器 `page.route` 注入 SSE error/补发 done、仅 error 自动回退、双通道失败回滚气泡）；`scripts\mp_flow_test.js readonly` 扩展运行时模拟至 **28/28**（R12g~R12i）。③ Neo4j harness 关闭使用数据收集 UDC（`GraphDatabaseSettings.udc_enabled=false`），避免离线环境自动外连 443，重启并重建图谱后维持 127 节点 / 269 关系，`offline_selfcheck.py` 恢复 **7/7 PASS**；`scripts\start-all.ps1` 从全停状态实测拉起 MySQL、Neo4j、后端、llama.cpp、AI 服务（Vite 5173 随后以同一 npm 命令启动验证）。最终回归：`full_test.py` **533/533**、`mvn test` **6/6**、`logic_closure_audit.py` **60/60**、`ui_stream_fault_test.py` **7/7**、`mp_flow_test.js readonly` **28/28**、`offline_selfcheck.py` **7/7**；测试后基线保持 53 工单 / 设备 16·3·1 / 文档 8·切片 37·三元组 29 / Neo4j 127·269。
- **全量逻辑与闭环检测（2026-12-31，需求「那之后进行全量检测，重点是逻辑 流程和功能闭环」）**：新增 `docs\24-全量逻辑与闭环检测报告.md` 与专项探针 `scripts\logic_closure_audit.py`（53/53 通过），修复 14 类逻辑/闭环缺陷，详见该报告。最终验证口径：`logic_closure_audit.py` **53/53**、`full_test.py` **533/533**（新增 D39b/D39c，并修正多工单设备状态机期望）、`learning_closure_test.py` **132/132**、`ui_e2e.py` **100/100**、`ui_new_features.py` **13/13**、`ui_learning_pages.py` **9/9**、`mp_flow_test.js readonly` **25/25**（新增 R12e/R12f）、`ai-service pytest` **17/17**、`offline_selfcheck.py` **7/7**；日志 `.runtime\logs\*_audit.log` 与 `.runtime\logs\logic_closure_audit.log`。测试后基线：work_order 53 / device 20（正常 16·维修中 3·停用 1，device5 种子待验收单与状态对齐）/ knowledge_doc 8 / knowledge_chunk 37 / knowledge_triple 29 / ops_case·ai_feedback·learning_sample·model_iteration·ai_conversation 全 0 / device_risk_alert 2 条未处理 / Neo4j 127 节点 269 关系。

- **多 Agent / 全功能落点、公开数据集实验与离线弱网（2026-12-31）**：新增 `docs\22-多Agent全功能落点、公开数据集实验与离线弱网验证.md`，逐项给出 7 个角色 Agent（规划→重写→路由→混合检索→生成→反思校验→输出审计）和全部功能域在后端/Web/小程序/数据表/测试中的落点；补齐 5 处衔接断点：① 工单详情「AI 诊断建议」弹窗展示 7 步 Agent 链路；② 预警中心风险明细新增「AI 解读此风险」预填上下文到 AI 页；③ `ai_message` 新增 `agent_trace / orchestration` 持久化，历史会话重新打开仍可回看链路；④ 小程序诊断页新增可展开「诊断过程」；⑤ Embedding/ASR 增加 `local_files_only` 离线加载（缓存缺失快速失败/回退哈希），前端 GET 弱网重试 1 次、流式 240s 超时回退，小程序 GET 重试 1 次、POST 不重试、AI 失败回填问题。公开数据集实验：`scripts\experiment_public_datasets.py` 离线跑 UCI AI4I 2020（10,000 条，随机森林 F1 0.8387 / ROC-AUC 0.9718，规则阈值基线 F1 0.5419）与 NASA C-MAPSS FD001（随机森林 RUL MAE 10.163 周期 / RMSE 13.786 / ±15 周期命中 75%，岭回归基线 MAE 12.850），结果写入 `docs\experiments\public_datasets_metrics.json` 并随 jar 加载进 `GET /api/risk/model-card` 的 `publicExperiments`，在预警中心模型卡展示；`scripts\offline_selfcheck.py` 7 项全 PASS（静态无云端依赖、本地推理配置、llama 健康、7 步抽取式链路、后端健康、模型卡公开实验、轨迹持久化、服务连接全回环），`GET /ai/health` 新增 `offline=local-only` 字段，`ai-service\tests` 17/17、`ui_e2e.py` 100/100、`ui_new_features.py` 13/13、`mp_flow_test.js readonly` 19/19。
- **论文与答辩材料**：`docs\09-毕业论文初稿骨架.md`（摘要、7 章骨架、参考文献）、`docs\10-中期检查与进度报告.md`（含 2027-05 进度表与 2027-02 软件基本正常运行节点）、`docs\11-终期答辩PPT逐页大纲.md`（14 页逐页要点 + 讲稿 + 12 条答辩问答）、`docs\12-开题承诺补齐实现与验证报告.md`（本轮 5 项功能的实现细节、验证数据与如实局限）。

**尚未做 / 受限项（如实列出）**：微信小程序真机预览与扫码（2026-12-30 已在微信开发者工具模拟器验证登录/工作台/设备/上报/工单/详情/AI 流式/我的 8 页并修复设备台账空列表问题，游客 AppID 下 MCP 自动化工具不可用，扫码与录音需真机）、真实物理麦克风与小程序的语音上报真机验证（浏览器链路已用假麦克风 WAV 实测通过）、独立部署的 Milvus / Neo4j 服务（本机无 Docker/WSL，当前用官方 Milvus Lite / local 向量库与 Neo4j harness 内嵌 JVM，同一套 Bolt/API）、10 万设备与百万向量规模实测、本地生成式 3B 模型 GPU 推理（llama-server 为 CPU 版 `-ngl 0`，CUDA 版 server 未构建；训练已用 4070 GPU）、原版 3B 在 4070 同机重跑对照、`--mode llm` 高质量 SFT 数据（DeepSeek 402 余额不足，当前为 493 条规则+开源数据；续训版要点命中 63.0%/9/18 较首轮 45.6%/7/18 提升，但边界拒答回归 0/2、OV 端耗时升至 107s/题，如实结论与改进方向见 `docs\13` §10）、LoRA 在 74/148 条合成数据与多组超参下仍未超过 18 题 m3e-base 基线（Hit@1 83.3%~88.9% vs 94.4%，默认关闭，见 `docs\12`）、毕业设计正式答辩与查重提交（需本人完成）。

**经验沉淀与反馈学习闭环验证口径（2026-12-31 最新）**：新增 `scripts\learning_closure_test.py` **132/132 通过**（工单归档→经验卡→编辑/退回重提→审核→发布知识库/Milvus/图谱→AI 检索引用→已发布修订同步→满意度同步；AI 反馈采纳/纠正/无用、风险反馈、样本池权限与去重重建、三类 JSONL 导出、模型迭代发布/回滚/历史只读、概览统计），日志 `.runtime\logs\learning_closure_test.log`；新增 `scripts\ui_learning_pages.py` **9/9 通过**（新页面与权限、无控制台/坏响应）。回归口径：`scripts\full_test.py` **531/531 通过**（`.runtime\logs\full_test_after_learning.log`）、`scripts\ui_e2e.py` **100/100**（`.runtime\logs\ui_e2e_after_learning.log`）、`scripts\ui_new_features.py` **13/13**（`.runtime\logs\ui_new_features_after_learning.log`）、`scripts\mp_flow_test.js readonly` **23/23**（`.runtime\logs\mp_flow_after_learning.log`）、`ai-service` `pytest` **17 passed**（`.runtime\logs\ai_pytest_after_learning.log`）、`scripts\offline_selfcheck.py` **7/7 PASS**（`.runtime\logs\offline_selfcheck_after_learning.log`）；前后端构建均通过。测试后数据库/AI 基线：work_order 53 / knowledge_doc 8 / knowledge_chunk 37 / knowledge_triple 29 / ops_case·ai_feedback·learning_sample·model_iteration·ai_conversation 全 0 / device_risk_alert 2 条未处理 / Neo4j 127 节点 269 关系。本轮日志均为 `*_after_learning.log`，历史日志保留不改。

**当前全量验证口径（2026-12-31 多 Agent 落点 + 公开数据集 + 离线弱网回归）**：`scripts\experiment_public_datasets.py` 离线实验产出 AI4I 2020 RF F1 0.8387 / AUC 0.9718、C-MAPSS FD001 RF MAE 10.163 / RMSE 13.786；`scripts\offline_selfcheck.py` **7/7 PASS**（`.runtime\offline_selfcheck.json`、`.runtime\logs\offline_selfcheck.log`）；`scripts\full_test.py` **531/531 通过**（exit=0，A~S 段全部通过，测试后恢复基线 work_order 53 等，日志 `.runtime\logs\full_test_offline.log`、`.runtime\logs\full_test_offline_exit.txt`）；`scripts\ui_e2e.py` **100/100 通过**（日志 `.runtime\logs\ui_e2e_offline.log`）；`scripts\ui_new_features.py` **13/13**；`scripts\mp_flow_test.js readonly` **19/19**；`ai-service` `pytest tests -q` **17 passed**；前端 `npm run build`、后端 `mvn -q -DskipTests package` 均通过；`.runtime\test_mp_retry.js` 弱网单测 PASS。本轮工作区改动以实际提交为准，日志均在 `.runtime\logs\*_offline.log`。

**P1 阶段验证口径（2026-12-31 智能运维 P1 能力补齐回归）**：`scripts\full_test.py` **531/531 通过**（A~S 段；新增 S1~S48：模型卡指标与仓库产物一致、权重阈值配置校验/权限/持久化/生效与恢复、数据质量无数据/良好/突变/漂移/滞后/缺指标、RUL 排序与字段、误报反馈落库与统计、操作工只读权限；Neo4j 连接态 0 跳过）；`scripts\ui_e2e.py` **100/100 通过**（新增 U65e~U65k 风险面板 P1 指标条/模型卡与 12 维特征表/数据质量与 RUL 卡片/反馈闭环/评分表 ML·RUL 列/因子明细增强/权重配置弹窗，U70b 设备健康档案 RUL·ML·数据质量三卡；无坏响应与控制台错误）；`scripts\ui_new_features.py` **13/13**；`scripts\mp_flow_test.js readonly` **19/19**；`ai-service/tests`（`test_orchestrator.py` 8 + `test_reflection.py` 9）**17/17**；离线实验 `scripts\train_fault_model.py` 产出 1200 样本模型与 `docs\experiments\fault_model_metrics.json`；`frontend` `npm run build` 通过（16.93s）。测试后数据库恢复基线：`work_order 53 / device 20 / device_telemetry 0 / device_maintenance_record 0 / on_call_schedule 0 / device_risk_alert 2 条未处理 / notification 21 / spare_part SP-001 stock 12 / risk_model_config 0 / risk_feedback 0`。日志 `.runtime\logs\full_test_p1_latest.log`、`.runtime\logs\ui_e2e_p1_latest.log`、`.runtime\logs\ui_new_features_p1_latest.log`、`.runtime\logs\mp_flow_p1_latest.log`、`.runtime\logs\ai_pytest_p1_latest.log`。历史 483 项（P0，`full_test_p0_latest.log`、`ui_e2e_p0_latest.log`）/ 429 项（设备风险预测，`full_test_risk_latest.log`）/ 409 项（角色工作台 + 显式 Agent 编排，`full_test_latest.log`、`ui_e2e` 80/80）/ 400 项 / 358 项 / 302 项 / 283 项 / 194 项 / 11 场景 1518 请求 / 59 项浏览器 E2E 记录保留在 `docs\05`、`docs\07`、`docs\08`、`docs\12`、`docs\20`、`docs\21` 等报告中，不篡改旧日志。

**AI 最小可用链路（已实现并实测走通）**

- `POST /api/ai/ask`（及流式 `POST /api/ai/ask/stream`）：查询重写 Agent → 混合检索 Agent（文本知识库 + 若识别到设备则联查 MySQL 实时运行参数）→ 生成 Agent（带 [n] 引用与安全提示）→ 反思校验与单次修复；回答落库 `ai_conversation` / `ai_message`，Redis 10 分钟缓存重复问题。流式模式以 SSE 事件 `meta/delta/replace/done/saved/error` 推送，Web 与小程序均支持打字机效果。
- 生成 Agent **已接入真实大模型**：LangChain `ChatOpenAI` 走 OpenAI 兼容接口，`.env` 由 `12_auto_select_backend.ps1` 按硬件自动选择（本机 NVIDIA 优先 → llama.cpp 微调模型 `aiops-qwen3b-local@:11434/v1`；仅 Intel 机器自动走 OpenVINO `aiops-qwen3b-ov-int4@:11435/v1`），也可用 `-Backend openvino|llama` 或 `10/11` 脚本强制切换；输出【故障原因分析】【排查步骤】【维修建议】【安全提示】四段式并带正文内联 `[n]` 引用；OpenVINO 续训版复评平均约 107.1 s/题（首轮 44.6 s，14 线程+长答反思触发率上升），llama.cpp Q4_K_M 续训版复评平均 38.1 s/题（首轮 32.4 s），DeepSeek 约 2.9 s/题；LLM 不可用或调用超时时自动回退知识库抽取式生成 `extractive-fallback`（降级答案不入缓存），业务不中断。
- 对比开关：`POST /ai/ask` 加 `"force_extractive": true` 可跳过 LLM 走抽取式生成，用于同题对比（见 `docs\06-大模型生成对比测试.md`）。
- AI 不可用时后端返回 503 并提示「已降级为传统工单流转模式」，不影响业务功能；后台顶栏与小程序「我的」均有 AI 在线状态指示。

**3–4 月后移项（有意不在 2 月做）**：知识图谱（Neo4j）、主动预警/规则引擎、绩效统计、压测与性能报告、大模型线上报告等。**（已全部于 2026-12-24 补齐：前四项见上一节；「大模型线上报告」DeepSeek 云端对比见 `docs\08`，扩规模压测见 `docs\07` §7，论文/中期/答辩材料见 `docs\09`~`11`。）**

---

## 五、必须如实说明的四点技术取舍（答辩时可直接讲）

1. **向量库：双实现，默认可运行在官方 Milvus Lite 嵌入式引擎上，也可切本地向量库**：`vector_store.py` 同时实现 `LocalVectorStore`（`data/vectors.json` 持久化）与 `MilvusVectorStore`（`pymilvus.MilvusClient`）。本机无 Docker，采用官方 `milvus-lite`（`pip install milvus-lite`，嵌入式单文件引擎，与远程 Milvus 共用同一套 `MilvusClient` API）：`VECTOR_BACKEND=milvus` + `MILVUS_URI=./data/milvus_aiops.db`，集合 `aiops_knowledge` 持久化 37 个切片；填 `http://host:19530` 即可切远程 Milvus 服务。历史 283 项全量测试与 73 项浏览器 E2E 均在 milvus-lite 下通过；轻量环境无 milvus-lite 时设 `VECTOR_BACKEND=local` 自动使用本地向量库（2026-12-24 复测 302 项全量测试即在此配置下通过）。注意：是嵌入式 Milvus Lite，不是独立部署的 Milvus 集群。
2. **Embedding 支持真实模型 m3e-base，失败自动降级哈希向量**：`moka-ai/m3e-base`（768 维）经 hf-mirror 下载后本地加载，检索是真实向量语义检索；若模型下载失败，`embeddings.py` 会自动降级为 384 维字符 n-gram 哈希向量（`EMBEDDING_BACKEND=auto` 可改为 `hashing` 强制走降级）。当前运行状态见 `http://127.0.0.1:8000/health`。
3. **大模型：全部使用本地推理（llama.cpp 微调版 / OpenVINO 微调版；历史曾与云端 DeepSeek 对比留档），后端由 `12_auto_select_backend.ps1` 按硬件自动选择（NVIDIA 优先 llama.cpp，仅 Intel 走 OpenVINO）**：本机无 NVIDIA GPU 时本地用 llama.cpp CPU 版 `llama-server.exe` 跑原版 `qwen2.5-3b-instruct-q4_k_m.gguf`（2.1GB，`-t 8`，20 线程反而只有 0.4 tok/s），20 题平均 49.93 秒/题、要点 token 命中 78.3%（14/18）；2026-12-29 在 RTX 4070 Laptop 上 QLoRA 微调得到 `aiops-qwen3b-q4_k_m.gguf`（1840.5MB），部署后 20 题平均 32.37 秒/题、要点命中 45.6%（7/18 全要点），但四段 4.0/4、正文内联引用 20/20、边界拒答 2/2 均优于原版，详见 `docs\13` 第 6 节。另将同一合并权重导出 OpenVINO int4（1694.4MB）部署在 CPU 8 线程 `:11435`，20 题平均 44.64 秒/题、要点命中 **65.2%（10/18 全要点）**、四段 3.85/4、正文内联 20/20、边界拒答 1/2，详见 `docs\14`。（历史对比基线，仅留档 `docs\06`、`docs\08`、`docs\13`、`docs\14`，运行期不再作为后端：DeepSeek `deepseek-chat` 20 题平均 2.89 s/题、要点 100%（18/18）、边界 2/2）。**2026-12-30 续训复评**：tuned3b 要点 63.0%（9/18）、四段 4/4、内联 20/20、38.13 s/题，但边界拒答 0/2（回归）；ov3b 要点 63.0%（7/18）、107.11 s/题（14 线程+长答反思）；首轮权重归档 `models/archive_20261229` 可回退，详见 `docs\13` §10。**2026-12-31 r3 拒答补训（2 epochs / 126 步，4070 实跑 67 分钟）双后端复评**：tuned3b r3 要点 45.6%（7/18）、四段 4.0/4、内联 20/20（4.65 处）、边界关键词 1/2、35.96 s/题、255 字；ov3b r3 要点 69.6%（11/18）、四段 3.7/4、内联 20/20（4.65 处）、边界 1/2、134.95 s/题、884 字；r2 归档在 `models\archive_r2_20261230_2344`，详见 `docs\13` §10.6 与 `docs\14` §7。**全本地化（2026-12-31）**：`.env`/`.env.example` 默认只指向本机 llama（`:11434`），新增 `LLM_LOCAL_ONLY=true`（`app/llm.py` 拒绝非本机地址并回退抽取式）；含云端 Key 的旧备份 `.env.bak_before_local` 已删除，`07_switch_env_back.ps1` 改为兼容别名（等价切回本地 llama）。**切换方式**：启动脚本自动探测（同时有 NVIDIA 与 Intel 时 NVIDIA 优先；仅 Intel 用 OpenVINO；都没有回退 llama.cpp），也可用 `12_auto_select_backend.ps1 -Backend openvino|llama` 或 `10/11` 在 OpenVINO/llama.cpp 间切换。未配置或调用失败自动回退 `extractive-fallback`。
4. **知识图谱：Neo4j 5.26 用 neo4j-harness 内嵌 JVM 运行，不是独立安装的 Neo4j 服务**：本机无 Docker/WSL，且 `dist.neo4j.org` 对任何版本下载均返回 403；改从 Maven 中央仓库取官方 `org.neo4j.test:neo4j-harness:5.26.0`，在 `.runtime\neo4j-server\` 建小 Maven 工程、shade 打成 `neo4j-harness-server-1.0.0.jar`，启动时以 Bolt 协议监听 `127.0.0.1:7687`（无鉴权），数据目录 `.runtime\neo4j\data` 持久化；AI 服务用官方 `neo4j` Python 驱动连接，接口与独立 Neo4j 5.x 完全一致（换 `NEO4J_URI` 即可连独立服务）。如实说明：是内嵌 JVM 形态，不是独立集群；若 `.runtime` 为全新环境且未构建该 harness jar，图谱默认不可用并自动降级，需在 `.runtime\neo4j-server` 下执行 Maven 打包后重启。

---

## 六、常见问题

- **前端提示网络异常 / 后端没起**：看 `.runtime\logs\backend.err.log`；8080 被占用先跑 `stop-all.ps1`。
- **页面显示 AI 离线**：AI 服务首次启动要加载 m3e-base（约 15–60 秒），稍等刷新；失败看 `.runtime\logs\ai.err.log`。业务功能不依赖 AI。
- **AI 诊断回答慢或提示超时**：确认对应 `/health` 返回 `{"status":"ok"}`。含 NVIDIA 的机器自动用 CUDA 版 llama-server（`.runtime\llm\llama-cuda`，`-ngl 99`），本机实测 64 tokens 约 1 秒、`/ai/ask` 约 6 秒；仅 Intel 机器自动用 OpenVINO CPU（较慢），没有 NVIDIA/Intel 时回退 llama.cpp CPU。若 CUDA 版缺失会回退 CPU 版并给出提示；本地推理服务未启动或超时则自动回退抽取式生成（秒级），不会报错。切到 OpenVINO 做对比时为本地 CPU 推理（约 45 秒/题）。运行配置已全面本地化（`LLM_LOCAL_ONLY=true`），不再接入云端大模型。
- **知识库「已索引」为 0**：执行过 `init-db.ps1` 重置后需要重建索引——管理员登录后台「知识库管理 -> 重建向量索引」，或 `POST /api/knowledge/reindex`（需 ADMIN Token）；AI 服务重启时若发现向量库为空也会自动重建。
- **小程序请求失败**：确认已勾选「不校验合法域名」；真机联调运行 `scripts\set-miniprogram-host.ps1`（自动把电脑局域网 IP 写入 `miniprogram\config.local.js`，默认留空走 `127.0.0.1`；可 `-HostIp` 手动指定、`-Reset` 恢复、`-AppId wx...` 写入真实 AppID），并确认 Windows 防火墙允许 8080 端口入站（`-AddFirewallRule` 可由管理员终端自动放行）。本机已安装微信开发者工具 `2.02.2612020`，并已在模拟器验证 8 页（登录、工作台、设备台账、故障上报、工单、工单详情、AI 流式问答、我的）；若设备台账为空，检查是否把空关键字当作 `keyword=undefined` 传给 `/api/devices`（2026-12-30 已修复）。
- **上传的图片在哪**：`backend/uploads/`，经后端静态映射 `/uploads/**` 访问，前端 Vite 已代理 `/uploads`。
- **AI 诊断页显示「图谱：未连接（已降级）」**：Neo4j 未启动（7687 未监听）；执行 `scripts\start-all.ps1` 会自动拉起 harness（约 5~15 秒），或手动 `java -Xms256m -Xmx768m -jar .runtime\neo4j-server\target\neo4j-harness-server-1.0.0.jar <绝对路径>\.runtime\neo4j\data 7687`；图谱不可用时问答自动降级为纯向量检索，不影响业务。
- **预警数一直不变 / 不新增**：规则引擎启动评估一次后每 60 秒自动评估，也可在「预警中心」点「立即评估」；同一设备同一规则只保留一条未处理，已忽略的同级预警不会重复生成，已处理预警需有晚于处置时间的新读数才会复发（防止告警风暴）。
- **绩效统计菜单看不到**：该页仅 ADMIN / DISPATCHER 可见（路由守卫 + 接口 `@RequireRole` 双重校验），用 `admin` 或 `dispatcher` 登录。
- **数据库备份在哪 / 怎么手动备份**：默认在 `backend/backups/`（`app.backup.dir` 可配），每日 02:30 自动执行并保留 14 天；也可在后台「绩效统计 → 数据库备份」点「立即备份」，或调用 `POST /api/system/backup`（仅 ADMIN），或执行 `scripts\backup-db.ps1`。备份优先走 `mysqldump`（脚本会自动探测 `.runtime\tools\mysql-*` 或 `MYSQLDUMP_PATH`），找不到时回退 JDBC 逻辑导出。
- **如何开启 HTTPS**：见 §一「HTTPS 启用」说明，`application-https.yml` 已配置好，只需生成 keystore 并设置 `SPRING_PROFILES_ACTIVE=https`；默认 HTTP 8080 不受影响。
- **老数据库升级报字段/表不存在**：后端启动时 `SchemaUpgradeRunner` 会自动补齐满意度字段、`biz_sequence` 表与 2 条新预警规则；也可手工执行 `sql\migration_20261224.sql`。