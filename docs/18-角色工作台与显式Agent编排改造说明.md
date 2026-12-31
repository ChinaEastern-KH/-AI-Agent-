# 18 角色工作台与显式 Agent 编排改造说明

> 针对评审反馈「系统像通用 CRUD、每个角色功能太少、难以解释 Agent 怎么轮转」的三项改造：
> 1) 后端按四个角色返回职责、指标、待办、快捷操作与关注清单完全不同的工作台，并收紧工单数据范围；
> 2) 前端 / 小程序按角色隔离菜单与首页，新增「我的工作台」默认首页；
> 3) AI 服务新增显式 `AgentOrchestrator` 状态机，`/ai/ask` 与 `/ai/ask/stream` 返回可展示的 `agent_trace` 与 `orchestration`，前端 AI 诊断页展示「Agent 协作链路」。

---

## 1. 四个角色的职责与工作台

登录后默认进入 `/workbench`（路由名 `workbench`），由 `GET /api/workbench/overview` 按当前用户主角色（优先级 ADMIN > DISPATCHER > ENGINEER > OPERATOR）返回：

| 角色 | 工作台指标卡 | 待办分组 | 快捷操作 | 重点关注清单 | 可见菜单 |
| --- | --- | --- | --- | --- | --- |
| 一线操作工 OPERATOR | 我的报修、处理中的报修、待我评价、可报修设备 | 我的在办工单、待我评价 | 上报故障、我的工单、设备台账、AI 故障自查 | 现场设备关注清单（维修中/停用/维保到期） | 我的工作台、设备台账、工单管理、AI 智能诊断（4 项） |
| 维修工程师 ENGINEER | 待我接单、正在维修、待验收、本月已归档、平均修复时长、服务满意度 | 待我接单、维修中、待验收 | 我的工单、AI 故障诊断、备件库存、维修知识库 | 维保到期设备、维修中设备 | 我的工作台、设备台账、工单管理、预警中心、绩效统计、AI 智能诊断、知识库管理、备件管理 |
| 调度员 DISPATCHER | 待派单、待接单、待验收归档、在办工单、未处理预警、今日已归档 | 待派单池、待验收归档、未处理预警 | 工单调度、应急指挥大屏、预警中心、绩效统计 | 工程师负载（在办数/负载条/负载标签） | 我的工作台、运营分析、应急指挥大屏、设备台账、工单管理、预警中心、绩效统计、AI 智能诊断、知识库管理、备件管理 |
| 系统管理员 ADMIN | 设备总数、在办工单、未处理预警、低库存备件、系统用户、知识文档 | 待派单、待验收、未处理预警 | 用户与角色、设备台账、知识库治理、备件管理、运营分析；**仅平台租户 `default` 追加「租户管理」** | 低库存备件预警 | 全部菜单；子租户管理员不显示「租户管理」 |

### 1.1 接口返回结构

`GET /api/workbench/overview`（需登录，任意角色）返回 `data`：

```json
{
  "role": "ENGINEER",
  "roleName": "维修工程师",
  "userId": 3,
  "realName": "王强",
  "tenantName": "默认租户",
  "greeting": "王强，欢迎回来。以下是分配给您的维修任务、待验收工单与维保提醒。",
  "generatedAt": "2026-12-31 20:00",
  "stats": [{ "key": "waitAccept", "label": "待我接单", "value": 1, "unit": "单", "hint": "已派给我但尚未接单" }],
  "todoGroups": [{ "key": "waitAccept", "title": "待我接单", "subtitle": "...", "path": "/work-orders", "count": 1,
    "items": [{ "id": 12, "orderNo": "WO...", "title": "...", "status": "待接单", "urgency": "高", "deviceId": 1, "deviceName": "...", "assigneeName": "王强", "reporterName": "张伟", "createdAt": "...", "waitingHours": 3 }] }],
  "quickActions": [{ "key": "orders", "label": "我的工单", "desc": "...", "path": "/work-orders", "theme": "primary" }],
  "watchTitle": "工程师负载",
  "watchList": [{ "id": 1, "title": "...", "subtitle": "...", "tag": "维保到期", "tagType": "warning", "path": "/devices" }]
}
```

> 字段按角色复用：`watchTitle` + `watchList` 通用；调度员的 `watchList` 是工程师负载项（`userId/name/workerNo/activeCount/waitAccept/repairing/loadPercent/loadLabel`）且附加 `"watchType": "load"`。不同角色的 `stats` / `todoGroups` / `quickActions` / `watchList` 结构一致但内容不同；前端 `Workbench.vue` 渲染角色徽章、快捷操作卡、指标卡、待办列表（含超时/已等待小时标记）与右侧关注清单。

### 1.2 工单数据范围隔离

| 角色 | `GET /api/work-orders` 列表范围 | `GET /api/work-orders/{id}` 详情 |
| --- | --- | --- |
| ADMIN / DISPATCHER | 保持原租户内全量（支持原 `scope` 等过滤） | 租户内可见 |
| 纯 ENGINEER | 默认 `assigneeId = 本人`；显式 `scope=reported` 时看本人上报 | 必须是上报人或被指派工程师，否则 403 |
| OPERATOR | 强制 `reporterId = 本人`，忽略前端传入的 `assigneeId/reporterId` | 必须是本人上报，否则 403 |

---

## 2. 前端角色工作台与菜单隔离

- 新增 `frontend/src/views/Workbench.vue`：角色徽章、欢迎语、快捷操作卡、角色指标卡、待办卡片/列表、右侧重点关注清单（工单/预警通用项、超时标记、已等待小时；负载项展示负载条与负载标签）；点击待办/清单可跳转对应页面（`WorkOrders.vue` 支持路由 query：`status`、`scope`、`create=1` 自动打开上报表单）。
- `router/index.js`：根路径 `/` 与兜底重定向 `/workbench`；新增 `workbench` 路由；`/dashboard`（运营分析）仅 ADMIN/DISPATCHER；`/alerts`、`/knowledge`、`/spare-parts` 仅 ADMIN/DISPATCHER/ENGINEER；`/users`、`/tenants` 仅 ADMIN；无权访问统一重定向 `/workbench`；非平台租户访问 `/tenants` 也回 `/workbench`。
- `MainLayout.vue`：菜单按角色过滤，操作工只有 4 项菜单；子租户管理员顶部菜单不显示「租户管理」。
- `Login.vue`：登录成功跳转 `/workbench`。
- `AiDiagnosis.vue`：在 AI 助手消息气泡中新增可折叠「Agent 协作链路」面板，逐条展示步骤序号、Agent、动作、状态、轮次、耗时、摘要、决策依据，以及编排摘要与「触发反思回炉 / 抽取式降级 / 需人工复核」徽章；SSE 的 `meta` 与 `done` 事件均更新轨迹（meta 先展示前 4 步，done 替换为完整 7 步）。
- 小程序 `miniprogram/pages/home` 改为角色化首页：调用 `/workbench/overview` 展示前 3 个角色指标卡、按角色生成的快捷入口（操作工：扫码报修/故障上报/我的工单/设备台账；工程师：我的工单/故障上报/设备台账/故障诊断；调度员与管理员：工单调度/设备台账/代报故障/故障诊断）、第一组待办与 AI 诊断入口；不显示任何测试内容。

---

## 3. 显式 Agent 编排（`ai-service/app/agents/orchestrator.py`）

### 3.1 状态机

```
Plan（任务规划Agent）
  → Rewrite（查询重写Agent：设备实体对齐 / 参数过滤 / 检索改写）
  → Route（路由决策Agent：有设备 → Graph+Vector+SQL 参数三路；无设备 → Graph+Vector 两路）
  → Hybrid-Retrieve（混合检索Agent：向量切片 + Neo4j 图谱事实 + SQL 设备参数）
  → Generate（生成Agent：LLM 初稿 / 抽取式降级）
  → Review（反思校验Agent：结构、引用、防幻觉校验）
      ├─ 通过 → Audit
      └─ 不通过且未超轮次 → Reflection（反思回炉，max_reflection_rounds=1，轮次 round+1）→ Review
  → Audit（输出审计Agent：遗留问题 / 是否需要人工复核）
```

`prepare()` 生成初始 4 步轨迹（Plan / Rewrite / Route / Hybrid-Retrieve）；`finalize_llm()` 追加 LLM 生成、反思校验、必要时回炉与输出审计步；`finalize_extractive()` 覆盖 `force_extractive=true`、LLM 不可用/空输出降级路径，记录抽取式生成（done 或 fallback）、校验跳过、输出审计。

### 3.2 轨迹与编排元信息

每个步骤 `AgentStep` 包含：`seq`、`agent`、`action`、`status`（`done`/`retry`/`fallback`/`skipped`）、`round`、`duration_ms`、`summary`、`decision`、`details`。

`orchestration` 包含：`pattern`（如 `Plan→Rewrite→Route→Hybrid-Retrieve→Generate→Review⇄Reflection→Audit`）、`max_reflection_rounds`、`reflection_rounds`、`reflection_triggered`、`fallback`、`needs_human_review`、`route_plan`、`summary`。

- 非流式 `POST /ai/ask`：响应新增 `reflected`、`agent_trace`、`orchestration`（后端 `AiService.ask()` 原样透传，缓存命中也保留）。
- 流式 `POST /ai/ask/stream`：`meta` 事件携带初始 4 步 `agent_trace` 与 `orchestration`；`done` 事件携带最终完整 `agent_trace`（通常 7 步）与 `orchestration`；后端 `AiService.askStream()` 透传。

---

## 4. 测试资产同步

- `ai-service/tests/test_orchestrator.py`：8 个编排器场景单测；`tests/test_reflection.py` 9 个，合计 17 passed。
- `scripts/full_test.py`：新增 B11a~B11i（工作台角色指标、工程师/调度员/管理员工作台、操作工/工程师工单范围、操作工访问他人工单 403 等）。
- `scripts/ui_e2e.py`：登录等待改为 `/workbench`；新增管理员工作台、操作工 4 菜单与重定向、工程师工作台/菜单/范围筛选、U30c Agent 协作链路 7 步展示等断言。
- `scripts/ui_new_features.py`：登录与子租户重定向改为 `/workbench`，校验子租户无「租户管理」菜单/快捷入口。
- `scripts/mp_flow_test.js`：R3/R4/R4b 校验角色首页指标卡、待办与快捷操作。

---

## 5. 本轮验证结果（2026-12-31）

| 验证项 | 结果 |
| --- | --- |
| `pytest tests/test_orchestrator.py tests/test_reflection.py` | 17 passed |
| `scripts/ui_e2e.py`（Playwright + Edge 无头） | 80/80 通过 |
| `scripts/ui_new_features.py` | 13/13 通过 |
| `scripts/mp_flow_test.js readonly` | 19/19 通过 |
| 本地 llama.cpp r3 模型 `POST /ai/ask` 实测 | 成功，返回 7 步完整轨迹，单次约 77 s |
| 后端 `/api/ai/ask/stream`（forceExtractive 对比） | 事件顺序 meta(4 步) → delta… → done(7 步) → saved |
| `scripts/full_test.py` | **409/409 通过**（含新增 B11a~B11i；Neo4j 连接态 0 跳过；日志 `.runtime\logs\full_test_latest.log`） |
| 后端 `mvn package` / 前端 `npm run build` | 通过 |

### 全量回归结果

`scripts/full_test.py` 共执行 **409 项，通过 409，失败 0**，测试后数据已清理恢复（工单总数 53 与起始一致，设备状态分布 停用 1 / 正常 17 / 维修中 2，SP-001 库存 12，Redis 看板缓存键已清除，测试上传文件已删除）。日志：`.runtime\logs\full_test_latest.log`。

---

## 6. 答辩口径（一句话版）

- **角色分工**：不是同一套 CRUD 换皮——四类角色登录后分别看到「我报的 / 我修的 / 我派的 / 我管的」指标、待办、快捷入口和风险清单，菜单与工单数据范围同步隔离，权限在路由、接口、详情三层校验。
- **Agent 怎么轮转**：`AgentOrchestrator` 用显式状态机编排任务规划、查询重写、路由决策、混合检索、生成、反思校验、输出审计 7 个 Agent 角色；校验不通过会触发最多 1 轮反思回炉（Review ⇄ Reflection），每次运行的每一步都有 `agent_trace`（谁、做了什么、耗时、依据、结果）和 `orchestration` 摘要，前端「Agent 协作链路」可直接展示，因此轮转过程可解释、可观测、可复核。
