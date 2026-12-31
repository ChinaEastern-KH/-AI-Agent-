# 22 多 Agent 与全功能落点、公开数据集实验与离线/弱网验证（2026-12-31）

本轮回答三个问题：**多 Agent 与全部功能到底体现在哪**、**有没有可复现实验（尤其真实公开数据集）**、**在离线或弱网状态下还能不能用**。除文档外，本轮同步补齐了 5 处衔接断点并完成回归验证。

---

## 1. 多 Agent 体现在哪

### 1.1 代码与状态机（核心实现）

多 Agent 不是只写在文档里的概念，而是 AI 诊断服务里的显式编排状态机：

- 编排器：`ai-service/app/agents/orchestrator.py`（`AgentOrchestrator`，`prepare()` + `finalize_llm()` / `finalize_extractive()`）
- 查询重写：`ai-service/app/agents/query_rewrite.py`（`QueryRewriteAgent`）
- 混合检索：`ai-service/app/agents/retriever.py`（`HybridRetrievalAgent`）
- 生成与反思：`ai-service/app/agents/generator.py`（`ReflectionGenerationAgent`，`reflect_if_needed()`）
- 入口：`ai-service/app/main.py` 的 `POST /ai/ask`、`POST /ai/ask/stream`

状态机模式：

```
Plan（任务规划 Agent）
  → Rewrite（查询重写 Agent）
  → Route（路由决策 Agent）
  → Hybrid-Retrieve（混合检索 Agent：向量切片 + Neo4j 图谱事实 + MySQL 设备运行参数）
  → Generate（生成 Agent：本地 LLM 初稿；LLM 不可用时抽取式兜底）
  → Review（反思校验 Agent：四段结构 / 引用编号 / 内容长度）
      ├─ 通过 → Audit
      └─ 不通过 → Reflection（反思回炉，最多 1 轮）→ Review → Audit
  → Audit（输出审计 Agent：遗留问题 / 是否需要人工复核）
```

每一步都会生成 `agent_trace`（`seq / agent / action / status / round / duration_ms / summary / decision / details`），整条链同时输出 `orchestration`（`pattern / reflection_rounds / reflection_triggered / fallback / needs_human_review / route_plan / summary`）。

### 1.2 运行时落点（从接口到界面）

| 环节 | 落点 | 说明 |
| --- | --- | --- |
| AI 直连接口 | `POST 127.0.0.1:8000/ai/ask`、`/ai/ask/stream` | 返回 `agent_trace`、`orchestration` |
| 后端透传 | `AiGateway.java`、`AiService.java`、`AiController.java` | `/api/ai/ask`、`/api/ai/ask/stream` 透传；SSE `meta` 先给前 4 步、`done` 给完整 7 步 |
| 对话落库 | `ai_message.agent_trace`、`ai_message.orchestration`（`sql/schema.sql` + `SchemaUpgradeRunner` 自动补列） | **本轮修复**：重新打开历史会话仍能回看 7 步轨迹，不再只保留答案/引用 |
| Web AI 诊断页 | `frontend/src/views/AiDiagnosis.vue` | 每条回答可折叠「Agent 协作链路」；显示反思回炉 / 抽取式降级 / 需人工复核标签；历史会话加载 `agentTrace/orchestration` |
| 工单详情 | `frontend/src/views/WorkOrderDetail.vue` 「AI 诊断建议」弹窗 | **本轮修复**：弹窗内直接展示 7 步 Agent 链路、耗时与降级提示；可跳转 AI 页继续追问 |
| 预警中心 | `frontend/src/views/Alerts.vue` 风险因子明细弹窗 | **本轮修复**：新增「AI 解读此风险」，把设备、风险分、依据、建议作为上下文预填到 AI 诊断页 |
| 小程序 | `miniprogram/pages/ai/ai.js`、`ai.wxml`、`ai.wxss` | **本轮修复**：回答下方新增可展开「诊断过程」（7 步摘要），面向用户不出现测试/内部字段；订单详情「辅助诊断」保留上下文预填 |
| 离线兜底 | `AgentOrchestrator.finalize_extractive()` | LLM 不可用/超时/空输出自动降级为抽取式四段回答，`orchestration.fallback=true`，引用仍可追溯 |
| 自动化验证 | `ai-service/tests/test_orchestrator.py`（8）、`test_reflection.py`（9）、`scripts/offline_selfcheck.py`、`scripts/ui_e2e.py` U30c | 单测 17/17；离线自检验证 7 步轨迹；E2E 验证页面展示链路 |

### 1.3 一分钟演示路线（答辩可直接照做）

1. 工单详情 → 点击「AI 诊断建议」→ 展示弹窗内的 Agent 协作链路与引用；
2. 点「前往 AI 诊断页继续追问」→ 展示完整 7 步折叠面板、反思/降级标签；
3. 左侧「AI 智能诊断」→ 新建对话提问 → 刷新/切换到旧会话 → 轨迹仍在（已落库）；
4. 预警中心 → 风险因子明细 → 「AI 解读此风险」→ 自动带入设备与风险上下文；
5. 小程序「故障诊断」→ 任意提问 → 展开「诊断过程」；
6. 终端运行 `.runtime\venv\Scripts\python.exe -X utf8 scripts\offline_selfcheck.py` → 展示离线/弱网自检全 PASS。

---

## 2. 全部功能落点矩阵

| 能力域 | 功能 | 后端/服务落点 | Web / 小程序落点 | 数据表 | 验证资产 |
| --- | --- | --- | --- | --- | --- |
| 角色与权限 | 四类角色工作台（管理员/调度员/工程师/操作工）、菜单隔离、工单数据范围、越权 403 | `WorkbenchController`、`AuthController`、`WorkOrderController`、`RequireRole`、`AuthContext` | `Workbench.vue`、`MainLayout.vue`、`router/index.js`；小程序 `home` | `sys_user`、`sys_role`、`sys_user_role` | `full_test.py` B11a~B11i；`ui_e2e.py` 角色菜单；`mp_flow_test.js` R3/R4 |
| 多租户 | 租户隔离、平台/子租户菜单差异、租户内唯一约束 | `TenantController`、`TenantContext`、`MybatisPlusConfig` | `Tenants.vue`；子租户隐藏租户管理 | `sys_tenant`（28 张表含 `tenant_id`） | `full_test.py` P1/P5；`ui_new_features.py` |
| 设备与健康 | 设备分类/台账/运行参数、健康档案、遥测趋势与模拟器、维保登记、RUL/ML/数据质量 | `DeviceController`、`TelemetryController`、`HealthController`、`RiskController`、`TelemetrySimulator` | `Devices.vue`（健康档案三卡）、`Alerts.vue`；小程序 `devices` | `device`、`device_category`、`device_metric`、`device_telemetry`、`device_maintenance_record` | `full_test.py` S3~S5；`ui_e2e.py` U65e~U65k；`experiment_public_datasets.py` |
| 工单闭环 | 报修（文字/语音/图片）、状态机、派单/智能派单、跨部门协作、满意度、取消/归档、SLA 升级 | `WorkOrderController`、`PreventiveService`、`SlaService`、`AiController /asr` | `WorkOrders.vue`、`WorkOrderDetail.vue`；小程序 `orders`、`report`、`order-detail` | `work_order`、`work_order_log`、`work_order_part`、`work_order_collab`、`biz_sequence`、`sla_policy` | `full_test.py` A~O 段；`ui_e2e.py`；`mp_flow_test.js`；AI `pytest` |
| 预警与风险智能 | 规则预警、六因子风险评分、风险提醒、风险转预防工单、权重/阈值配置、误报反馈闭环、预测模型卡 | `AlertController`、`RiskController`、`RiskService`、`RiskModelConfigService`、`RiskMlService`、`DataQualityService`、`RulService` | `Alerts.vue`（P1 面板/模型卡/权重配置/反馈闭环/数据质量/RUL）；`Devices.vue` | `alert_rule`、`alert_record`、`device_risk_alert`、`risk_model_config`、`risk_feedback` | `full_test.py` S1~S48（531 项）；`ui_e2e.py` U65/U70b |
| 通知与值守 | 通知中心、未读汇总、SLA 策略与值班表 | `NotificationController`、`OnCallController`、`SlaController` | `Notifications.vue`、`SlaCenter.vue`、顶栏铃铛 | `notification`、`on_call_schedule`、`sla_policy` | `full_test.py` SLA/通知段；`ui_e2e.py` |
| 备件与知识 | 备件台账/出入库、知识库文档切片/重建、图谱查询/重建/三元组抽取 | `SparePartController`、`KnowledgeController`、`AiController /graph/*`；AI `kb.py`、`vector_store.py`（Milvus Lite）、`triples.py`（Neo4j）、`graph.py` | `SpareParts.vue`、`Knowledge.vue`、`AiDiagnosis.vue` 图谱面板 | `spare_part`、`knowledge_doc`、`knowledge_chunk`、`knowledge_triple` | `full_test.py` P4/图谱段；`ui_new_features.py`；离线自检 |
| AI 本地推理 | 本地 Qwen2.5-3B（llama.cpp / 可选 OpenVINO）、m3e Embedding、faster-whisper ASR、多 Agent 编排、RAG 引用 | `ai-service/app/{llm,embeddings,asr,kb,agents}`、`AiGateway` | `AiDiagnosis.vue`；小程序 `ai`；工单 AI 弹窗；预警风险解读入口 | `ai_conversation`、`ai_message`（含 `agent_trace/orchestration`） | `pytest` 17/17；`offline_selfcheck.py` 7 项；`ui_e2e.py` U30c；历史 `eval_retrieval.py`（docs/08、13、14） |
| 运营与指挥 | 运营看板、绩效统计、故障热力图、应急指挥大屏、数据库备份、系统健康 | `DashboardController`、`StatsController`、`CommandController`、`SystemController`、`HealthController` | `Dashboard.vue`、`Stats.vue`、`CommandCenter.vue` | 聚合查询/备份文件 | `full_test.py` O6/P2；`ui_new_features.py` |
| 离线/弱网 | 本地缓存加载 Embedding/ASR、LLM 仅本机、抽取式兜底、前端 GET 重试、流式超时回退、小程序 GET 重试、问题回填 | `config.py`、`embeddings.py`、`asr.py`、`llm.py`、`main.py /health`；`request.js`、`api/index.js`、`miniprogram/utils/request.js` | 前端与小程序全局生效 | — | `offline_selfcheck.py` 全 PASS；小程序重试实测（GET 1 次重试、POST 不重试） |

> 说明：上表覆盖当前系统全部对外能力；接口以 `docs/03-接口文档.md` 和各 Controller 为准，28 张表以 `sql/schema.sql` 为准。

---

## 3. 本轮发现并修复的 5 处「衔接不畅」

| # | 问题 | 影响 | 修复 |
| --- | --- | --- | --- |
| 1 | 工单详情「AI 诊断建议」只展示答案和引用，看不到 Agent 步骤 | 答辩时从工单入口看不到多 Agent 轮转 | 弹窗新增 Agent 协作链路区（7 步、状态、耗时）+ 离线降级提示 |
| 2 | 预警中心风险明细与 AI 诊断割裂 | 风险预测不能直接追问原因/排查步骤 | 风险明细新增「AI 解读此风险」，携带 `deviceId + 风险分 + 依据 + 建议` 预填到 AI 页 |
| 3 | 历史会话重新打开后，`agent_trace/orchestration` 丢失 | 只有当轮能看到多 Agent，历史记录退化成普通问答 | `ai_message` 新增两列持久化；`AiService.messages()` 反序列化返回；`AiDiagnosis.openConv()` 恢复轨迹 |
| 4 | 小程序诊断页只显示最终答案 | 微信端完全看不出多 Agent / 诊断步骤 | 新增「诊断过程」折叠面板（7 步摘要、降级说明），保持交付版观感 |
| 5 | Embedding/ASR 缓存缺失时可能联网下载；弱网请求一失败就报错 | 断网/弱网时可能卡住或丢失输入 | Embedding 与 Whisper 增加 `local_files_only` 开关（缓存缺失快速失败/回退哈希）；前端 GET 失败自动重试一次、流式加 240s 超时；小程序 GET 重试一次、POST 不重试、AI 失败把问题回填输入框 |

---

## 4. 公开数据集离线实验（2026-12-31）

P1 的 12 维运行时模型使用半合成物理仿真数据，这是为了匹配系统实时特征口径；为解决“没有真实公开数据集实验”的问题，本轮下载公开数据并在本地完成两组独立实验（脚本 `scripts/experiment_public_datasets.py`，结果 `docs/experiments/public_datasets_metrics.json`，seed=42，全程离线训练）。

### 4.1 UCI AI4I 2020 Predictive Maintenance（真实产线表格数据）

- 来源：UCI Machine Learning Repository id=601，DOI 10.24432/C5HS5C，许可 CC BY 4.0；本地 `ai-service/llm_finetune/data/external/ai4i2020/ai4i2020.csv`
- 规模：10,000 条，339 条故障（3.39%）；五类故障汇总为二分类 `Machine failure`
- 特征（10 维）：空气温度、过程温度、转速、扭矩、刀具磨损、类型 L/M/H one-hot、估算功率、温差
- 划分：按类别分层 80% 训练（8,000，故障 271）/ 20% 测试（2,000，故障 68）

| 模型 | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
| --- | --- | --- | --- | --- | --- | --- |
| 规则阈值基线（UCI 失效机理近似） | 0.9535 | 0.4074 | 0.8088 | 0.5419 | 0.8731 | 0.2757 |
| 逻辑回归（类别权重平衡） | 0.8350 | 0.1553 | 0.8676 | 0.2634 | 0.9263 | 0.5061 |
| **随机森林（类别权重平衡）** | **0.9900** | **0.9286** | **0.7647** | **0.8387** | **0.9718** | **0.8720** |

结论：随机森林相对规则阈值基线 F1 提升 **+0.2968**、ROC-AUC 提升 **+0.0987**、PR-AUC 提升 **+0.5963**；召回 0.7647 低于规则基线，说明高精度预测仍会漏掉部分故障，这与系统“规则为主、ML 辅助、数据质量封顶”的设计口径一致。

### 4.2 NASA C-MAPSS FD001 涡扇发动机退化公开基准

- 来源：NASA PCoE Turbofan Engine Degradation Simulation Data Set（FD001），经公开镜像 `https://github.com/edwardzjl/CMAPSSData` 下载；本地 `ai-service/llm_finetune/data/external/cmapss/`；说明见 `SOURCES.md`
- 规模：100 台训练发动机 / 100 台测试发动机，单工况单故障模式；删除常数列后保留 14 个有效传感器
- 特征：30 周期滑动窗口，每传感器取均值/标准差/末值/斜率（56 维）
- 划分：训练集 80 台发动机（约 1.4 万窗口）训练、20 台发动机分组验证、官方 100 台测试集每台最后窗口评估；训练 RUL 标签截断 125 周期，测试按官方 `RUL_FD001.txt` 评估

| 模型 | MAE（周期） | RMSE（周期） | R² | ±10 周期 | ±15 周期 | ±20 周期 | RUL≤30 风险 F1 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 岭回归基线 | 12.850 | 16.326 | 0.8457 | 54% | 67% | 80% | 0.7500 |
| **随机森林回归** | **10.163** | **13.786** | **0.8899** | **61%** | **75%** | **83%** | **0.8696** |

结论：随机森林较岭回归基线 MAE 降低 **2.687 周期**、RMSE 降低 **2.540 周期**，75% 的测试发动机 RUL 预测误差在 ±15 周期内；RUL≤30 风险分类 F1 0.8696、ROC-AUC 0.9936。

### 4.3 实验落点与真实边界

- 结果已通过 `publicExperiments` 字段进入后端 `GET /api/risk/model-card`，在 `Alerts.vue` 「P1 故障预测实验与模型卡」底部展示；数据文件随 jar 打包：`backend/src/main/resources/models/public_dataset_metrics.json`
- **如实说明**：AI4I 2020 是真实产线表格数据但非连续时序；C-MAPSS FD001 是公开的退化仿真基准而非真实航发试车数据；两者特征口径与系统 Java 侧 12 维运行时模型不同，因此作为**独立公开基准验证**与模型卡证据，不替换主评分模型；系统线上推理仍为“六因子规则为主 + 12 维 ML/RUL 辅助”。
- 多 Agent / RAG 侧既有实验资产：`docs/08`（18 道可答检索题 Hit@1/Recall@5/MRR 三模式对比 + 20 题生成评测）、`docs/13`/`docs/14`（本地 Qwen3B tuned3b 与 OpenVINO ov3b 复评）、`ai-service/tests/`（17 项编排与反思单测）。本轮新增 `offline_selfcheck.py` 验证离线抽取式 7 步链路（耗时约 0.1~0.3s）。

---

## 5. 离线 / 弱网适配与自检

### 5.1 运行前提（全部本机/局域网）

| 依赖 | 地址 / 路径 | 离线保障 |
| --- | --- | --- |
| MySQL / Redis | 127.0.0.1:3307 / 6379 | 本机服务 |
| 后端 Spring Boot | 0.0.0.0:8080（API `/api`） | 局域网/本机可达 |
| AI 服务 FastAPI | 127.0.0.1:8000 | 本机回环 |
| 本地 LLM | 127.0.0.1:11434（llama.cpp）/ 可选 11435（OpenVINO） | `LLM_LOCAL_ONLY=true` 拒绝非本机地址 |
| Embedding | 本地缓存 m3e-base（`~/.cache/huggingface`） | `EMBEDDING_LOCAL_FILES_ONLY=true`，只读本地缓存，缺失自动回退哈希向量 |
| ASR | `ai-service/models/whisper` 缓存 faster-whisper base | `ASR_LOCAL_ONLY=true`，只读本地缓存，实测本地转写成功 |
| 向量库 / 图谱 | `./data/milvus_aiops.db`（Milvus Lite）/ bolt://127.0.0.1:7687（neo4j-harness） | 本地嵌入式/本机进程 |
| 前端 | Vite 127.0.0.1:5173；打包 `dist` 无 CDN/外链字体 | 静态资源全本地 |
| 小程序 | `miniprogram/config.local.js` 指向 `http://192.168.71.164:8080/api`（随 `scripts/set-miniprogram-host.ps1` 更新） | 同一局域网真机可用 |

`GET http://127.0.0.1:8000/health` 新增 `offline` 字段：`mode=local-only`、`llmLocalOnly=true`、`embeddingLocalFilesOnly=true`、`asrLocalOnly=true`、`cloudDependencies=[]`。

### 5.2 弱网行为设计

- **Web**：所有 GET 请求遇到断网或 502/503/504 自动延迟 600ms 重试 1 次；POST/PUT/DELETE 不自动重试，避免重复建单；流式问答 `AbortController` 240s 超时后自动回退普通 `/api/ai/ask`；网络错误统一提示“网络不可用或服务响应超时，请检查局域网连接后重试”；AI 服务不可用时提示业务功能不受影响。
- **小程序**：`wx.request` GET 失败自动重试 1 次；POST 不重试；AI 流式失败自动回退非流式，最终失败时把用户问题回填输入框并提示“网络不稳定，问题已保留，请稍后重试”；局域网地址由 `config.local.js` 环境化生成。
- **AI 服务**：Embedding/ASR 只读本地缓存；LLM 不可用/超时/空输出时自动走抽取式模板（同一 7 步轨迹、引用可追溯、`fallback=true`）；`force_extractive=true` 可作为离线对比/降级演练。

### 5.3 自检结果（2026-12-31 实跑）

命令：`.runtime\venv\Scripts\python.exe -X utf8 scripts\offline_selfcheck.py`（结果 `.runtime\offline_selfcheck.json`，**7/7 通过**）

| 检查项 | 结果 |
| --- | --- |
| 1 源码静态扫描（frontend/src、miniprogram、backend/src/main、ai-service/app） | 无云端 URL/CDN 外链；仅允许小程序局域网地址 `192.168.71.164:8080` |
| 2 AI `/health` | `local-only`；m3e 本地缓存加载成功（768d）；Milvus Lite 37 切片；Neo4j 127 节点/269 关系；ASR 加载成功 |
| 3 本地 LLM | `127.0.0.1:11434/health` HTTP 200 |
| 4 多 Agent 离线抽取式链路 | 7 步完整、引用 5 条、耗时约 0.1~0.3s |
| 5a 后端健康 | 8080 UP，MySQL/Redis/AI 全 true |
| 5b 模型卡公开实验 | `publicExperiments` 与本地 `public_datasets_metrics.json` 指标一致（AI4I RF F1 0.8387；C-MAPSS RF MAE 10.163） |
| 5c Agent 轨迹历史持久化 | 经后端 `/api/ai/ask` 提问后，`/api/ai/conversations/{id}/messages` 返回 7 步 `agentTrace` 与 `orchestration` |
| 6 服务网络连接 | 8000/8080/11434/7687/3307/6379 的 6 个服务进程全部 ESTABLISHED 连接均为 127.0.0.1 回环（24 条），无外网连接 |

此外实测：离线 ASR（`POST /ai/asr` 上传 `.runtime/asr_test.wav`）返回“3号空压机排气温度过高报警,请尽快安排维修。”（888ms）；小程序请求层 Node 模拟测试：GET 第 1 次失败自动重试成功（2 次尝试），POST 失败不重试且仅提示一次弱网 toast。

> 说明：本轮未物理断开 Wi-Fi，而是通过“静态扫描无云端依赖 + 服务仅监听/连接回环 + 本地缓存实测 + LLM 抽取式降级链路”证明离线/弱网可用；真机断网演示可关闭外网/Wi-Fi 后重跑 `offline_selfcheck.py`，全部本地服务仍走 127.0.0.1/局域网。

---

## 6. 本轮回归结果汇总

| 验证项 | 结果 | 日志/产物 |
| --- | --- | --- |
| 公开数据集离线实验 | AI4I RF F1 0.8387 / AUC 0.9718；C-MAPSS RF MAE 10.163 / RMSE 13.786 | `docs/experiments/public_datasets_metrics.json` |
| 离线/弱网自检 | 7 项全 PASS | `.runtime/offline_selfcheck.json` |
| 小程序请求弱网单测 | PASS（GET 重试、POST 不重试） | `.runtime/test_mp_retry.js` |
| AI 编排单测 `pytest` | 17/17 passed | `.runtime/logs/ai_pytest_offline.log` |
| 浏览器 E2E `ui_e2e.py` | 100/100 通过 | `.runtime/logs/ui_e2e_offline.log` |
| 新功能页 `ui_new_features.py` | 13/13 通过 | `.runtime/logs/ui_new_features_offline.log` |
| 小程序只读流程 `mp_flow_test.js readonly` | 19/19 通过 | `.runtime/logs/mp_flow_offline.log` |
| 后端/前端构建 | `mvn -DskipTests package` 通过；`npm run build` 通过 | `.runtime/logs/backend_offline_build.log`、`frontend_build_offline.log` |
| 接口全量回归 `full_test.py` | **531/531 通过，失败 0，exit=0**（A~S 段；测试后恢复基线 work_order 53 / device 20 / SP-001 stock 12） | `.runtime/logs/full_test_offline.log`、`.runtime/logs/full_test_offline_exit.txt` |
| 公开实验模型卡与轨迹持久化 | 后端 `/api/risk/model-card` 返回 `publicExperiments`；`/api/ai/conversations/{id}/messages` 返回 `agentTrace` / `orchestration`；`GET /ai/health` 返回 `offline=local-only` | `scripts/offline_selfcheck.py` 5b/5c/2 |

---

## 7. 答辩口径（可直接背）

1. **多 Agent 在哪**：AI 诊断服务 `AgentOrchestrator` 显式编排 7 个角色 Agent（规划→重写→路由→混合检索→生成→反思校验→输出审计），检索同时走 Milvus 向量切片、Neo4j 图谱事实和 MySQL 设备参数；每一步都有 `agent_trace`（谁、做了什么、耗时、依据），反思不通过最多回炉 1 轮；Web、工单弹窗、预警风险解读、小程序都能看到过程，历史会话也持久化。
2. **全功能在哪**：四条角色工作台 + 设备/遥测/健康档案 + 工单/SLA/通知 + 规则预警/风险评分/误报反馈/RUL + 备件/知识库/图谱 + 本地大模型 RAG/ASR + 看板/大屏/多租户，对应服务、页面、表和测试都在第 2 节矩阵里。
3. **有没有实验**：P1 有半合成 12 维运行时模型对比；本轮另做真实公开数据集：UCI AI4I 2020 真实故障表格（RF F1 0.8387、AUC 0.9718，较规则基线 F1 +0.2968）和 NASA C-MAPSS FD001 公开退化基准（RUL MAE 10.163 周期、±15 周期命中 75%），结果已进模型卡接口与页面；多 Agent/RAG 有 17 项单测 + 历史 20 题评测 + 离线 7 步链路自检。
4. **离线和弱网如何保证**：所有推理服务只连 127.0.0.1，Embedding/ASR 只读本地缓存，LLM 拒绝非本机地址；LLM 挂掉/超时自动抽取式兜底；前端与小程序 GET 自动重试一次、POST 不重试、AI 失败保留问题；自检脚本证明服务网络连接全部回环。
