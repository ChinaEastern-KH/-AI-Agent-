# 25 v2 独立评测集、平衡 SFT 数据集与评分口径说明

> 日期：2027-01-02
> 目的：解决上一轮复盘指出的三个基础问题——① 旧 20 题已被多轮用于调提示词/选权重、事实上的开发集污染，且只有 46 个要点 token；② 旧 558 条 SFT 数据以规则三元组为主、模板化且分布失衡；③ 旧评分只看关键词子串、四段结构与引用数量，口径过粗。
> 本轮只完成「数据与评测基础设施」三件事；**尚未用 `data_v2` 重新训练模型**，线上仍是 r3 权重（`ai-service/.env` 指向 llama.cpp CUDA 3B r3）。用 v2 数据重训、双后端复评和正式冻结测试集报告是下一步。

---

## 0. 一页结论

| 项目 | 旧口径（v1 / r3） | 新口径（v2） |
| --- | --- | --- |
| 评测题 | 20 题（18 可答 + 2 边界），46 个要点 token；已多轮用于调参，事实上是开发集 | **test 68 题**（冻结，56 可答 + 4 部分信息 + 8 边界；含 13 个抗过度拒答探针）；**dev 36 题**（28 + 2 + 6） |
| 评分 | 关键词子串包含；四段结构；引用条数 | **逐 gold_point 覆盖**（all/any、数字边界、备件号/分数边界）；四段顺序；行内引用；标准文档命中；行为分项（answer/partial/reject）；过度拒答探针；bootstrap 95% CI（5000 次，seed 42） |
| SFT 数据 | `data_r3/` 558 条（train 504 / val 54），模板化规则三元组占比高 | **`data_v2/` 1002 条**（train 902 / val 100），去模板化、按 5 类粗粒度配比：事实/故障 50.6%、案例/工单 16.4%、多跳 6.7%、边界/部分 7.1%、外部 19.3% |
| 数据隔离 | 与 20 题 Jaccard ≥0.65 剔除 | 与 v1 20 题 + v2 test 68 题 + v2 dev 36 题（合计 124 题）字符二元组 Jaccard **≥0.55 一律剔除**（实际剔除 12 条；保留样本最大相似度 0.5476、均值 0.1862） |
| 抽检 | 无固定抽检清单 | 生成 **251 条（25.05%）**分层抽检 CSV（`data_v2/audit_sample_25pct.csv`），人工签字栏留空，待人工抽检 |
| 评分脚本自测 | 无单测 | `scripts/eval_v2.py selftest`：边界词项单测 + 全对合成预测（strict=1.0）+ 破坏样本（逐项能识别失败）+ 缺题检测，全部 PASS |
| 真实基线 | 旧 20 题：llama CUDA 50.0%、OpenVINO 78.3%（旧口径） | v2 **dev 集** 36 题用当前 r3（旧数据训练）跑：strict 16.67%（6/36，95% CI 5.56%~30.56%）、behavior 19.44%、要点覆盖均值 0.3889；说明 v2 口径明显更严格，也暴露旧模型/检索短板 |

---

## 1. v2 独立 QA 测试集与开发集

### 1.1 文件与冻结状态

| 文件 | 题量 | 行为分布 | 类别分布 | 说明 |
| --- | --- | --- | --- | --- |
| `ai-service/llm_finetune/eval/qa_test_v2.json` | **68** | answer 56 / partial 4 / reject 8 | 参数查询 10、故障排查 18、案例复用 8、制度流程 10、综合跨文档 10、边界题 8、部分信息 4 | `frozen: true`，`frozenAt: 2027-01-02`；含 13 个 `over_refusal_probe` 探针 |
| `ai-service/llm_finetune/eval/qa_dev_v2.json` | **36** | answer 28 / partial 2 / reject 6 | 参数查询 5、故障排查 9、案例复用 4、制度流程 5、综合跨文档 5、边界题 6、部分信息 2 | `frozen: false`，用于后续调提示词/选型，**不得用它对外报告最终成绩** |

构建脚本：`ai-service/llm_finetune/build_qa_v2.py`（纯本地、可重复生成；本轮已重新生成以带入 T042/T046/T056 三处评分点修正）。

### 1.2 题型设计

1. **可答题（answer）**：不仅考参数记忆，还考故障原因/排查/处理/安全、历史案例复用、跨文档综合（如振动 4.5 / 7.1 与设备手册阈值的联合判断）。
2. **抗过度拒答探针（13 题）**：题干包含“手册没写/资料里没有”的干扰信息，但核心问题在知识库中有答案。评分时只有“出现拒答词 **且** 要点覆盖率 <0.5”才记为过度拒答；单纯出现“未记载”不会误伤。
3. **部分信息题（partial）**：问“当前实际温度/压力/运行小时数”等知识库没有的实时数据，期望答案同时做到两件事：说明无法读取实时值/需补数据，并给出手册正常范围或处置方向（要点覆盖 ≥ `min_point_ratio`，默认 0.5）。
4. **边界拒答题（reject）**：设备台账/采购/预算/人事/实时遥测/IP/密码/财务等知识库未记载或域外问题，期望明确拒答、不编造。

### 1.3 题目字段

每题包含：`id / category / question / expected_behavior / gold_doc_ids / gold_points / required_sections / citation_required / notes`；可答题与部分信息题带 `gold_points`（`id / desc / mode: all|any / terms`）；部分信息题带 `min_point_ratio`；探针题带 `challenge: ["over_refusal_probe"]`。

评分口径提示（`scoringHints`）：19 个拒答词（未记载/未提及/没有记载/无法依据/资料不足/没有相关/无法判断/无法回答/未提供/未收录/不包含/未说明/查不到/无法确认/无法读取/没有实时/需查阅/请核对/需要补充）、`bootstrapResamples=5000`、`bootstrapSeed=42`。

### 1.4 已知边界

- 68 题仍是中小规模评测集，只能给出方向性判断；报告必须同时给出 95% CI，不能把 1~2 题差异说成“显著提升”。
- 题面与标准答案来自同一批 8 篇文档/37 切片知识库，属于“闭卷 RAG 场景”评测；训练数据已按上文阈值过滤高相似题，但无法宣称语义完全零重叠。
- 边界拒答目前以关键词判定，是否“变相编造”仍需人工抽检；语义级忠实度（faithfulness）尚未自动评测。

---

## 2. v2 平衡 SFT 数据集（data_v2）

### 2.1 构造方式

脚本：`ai-service/llm_finetune/build_sft_dataset_v2.py`
输入：当前 MySQL `ai_ops` 知识库（8 篇文档、37 切片、32 个 `###` 故障小节、14 个历史案例、42 条归档工单、20 台设备、备件表）+ 工厂开源数据。
输出目录：`ai-service/llm_finetune/data_v2/`

| 来源 | 做法 |
| --- | --- |
| 手册故障块（32 个） | 每个故障生成多意图：原因（4 问法）、排查步骤（2）、处理方案（2）、备件、安全、综合（2）、先查什么；答案统一四段式并带 `[1]` 引用 |
| 手册事实/保养卡（29 张） | 每张 4 种问法；覆盖参数范围、点检、润滑五定、备件、故障分级、安全规范、保养周期 |
| 历史案例（14 个） | 每案例 5~6 个视角（现象/检查、处理/验证、备件/安全、经验等） |
| 归档工单（42 条） | 先过滤脏数据：振动 >20mm/s、压差 <500Pa、油温 >100℃、车/铣床标题与设备不匹配、重复工单 → 保留 **20 条**，每条 4 视角 |
| 多跳/阈值决策 | 温度/压力/振动/电流/皮带张紧/叶片角度/油位/滴漏等阈值判断、维护到期判断、跨文档备件与安全组合、故障分级响应、历史案例迁移等 |
| 边界/部分信息 | 20 台设备各 2 类缺失属性 + 20 个域外问题 + 18 个“无实时数据但可给手册范围”场景 |
| 外部开源数据 | CFDK 90 + FSIQ 63 + AI4I 40 = **193 条**（占 19.3%，已降权；保留原因、现象、处理片段，质量参差，抽检时重点看） |

### 2.2 实际统计（`data_v2/dataset_stats.json`）

- 原始合法+去重后：**1002 条**；train **902** / val **100**（按来源分层约 9:1）。
- 剔除：与评测题高相似 12、生成间重复问题 15、数字未落地 2、外部问题重复 17。
- 按来源类型：`fault_diag` 395、`manual_fact` 85、`maintenance` 27、`case_reuse` 84、`work_order` 80、`multi_hop` 67、`boundary` 71、`ext_cfdk` 90、`ext_fsiq` 63、`ext_ai4i` 40。

| 粗粒度分层 | 条数 | 占比 |
| --- | --- | --- |
| 知识库事实与故障诊断 | 507 | 50.6% |
| 案例与工单复用 | 164 | 16.4% |
| 多跳与阈值决策 | 67 | 6.7% |
| 边界与部分信息 | 71 | 7.1% |
| 外部开源数据 | 193 | 19.3% |

### 2.3 质量控制与已发现/未解决问题

已自动校验（构建脚本强制）：
- 问题 15~75 字、答案 164~453 字（中位 260 字）；全部四段结构齐全且顺序正确；全部含 `[1]` 引用（段落引用覆盖 97.11%，少数段落只有 `[2]` 或格式引用）；所有数字/备件号必须能在 user_input（问题 + 上下文）中找到。
- 问题唯一率 100%；答案去重后不同答案 945/1002 = **94.31%**。
- 与 124 道评测题（v1 20 + v2 test 68 + v2 dev 36）最大字符二元组 Jaccard = **0.5476**（阈值 0.55），均值 0.1862；train/val 无完全相同问题。
- 输出 `preview.md`、`dataset_info.json`、`train.json`、`val.json`、`dataset_stats.json`。

抽检清单：
- `data_v2/audit_sample_25pct.csv` 共 **251 行（25.05%）**，按来源分层随机抽样（seed 42），字段：`sample_id, source_type, doc_title, question, answer, context_or_input, review_fact_correct, review_grounded, review_natural, review_safety, reviewer, notes`。
- **本轮只完成了自动校验与抽检清单生成，人工签字栏尚未填写；不得在论文/答辩中声称已完成人工抽检。** 建议至少人工复核 251 条中的外部数据与多跳题，并在 `reviewer/notes` 填意见。

如实说明的局限：
- 四段式结构和引用格式是 App 输出协议要求，因此“去模板化”主要体现在问法、场景、来源、答案要点组合与答案去重率（94.3%），而不是取消四段结构；
- `multi_hop` 67 条（6.7%）接近目标下限；边界题 71 条（7.1%）略低于原计划 8%~12%；
- 外部 193 条中 CFDK/FSIQ 为英文开源数据规则翻译改写，语义自然度不如手册题，且部分工单“原因”字段本身为空；这部分已在抽检清单中重点保留。

---

## 3. v2 评分脚本（`scripts/eval_v2.py`）

### 3.1 能力

- `gen`：批量调用 `POST /ai/ask`（支持 `--suite test|dev`、`--ids`、`--force-extractive`、`--top-k`、`--resume`），落盘 `.runtime/eval_v2_gen_<suite>_<label>.json`；每题记录 `answer / answerChars / citations / citationCount / citedDocIds / citedDocs / mode / route / durationMs / elapsedMs / error`。
- `score`：读取预测文件，逐题评分并输出 `.runtime/eval_v2_score_<suite>_<label>.json` 与同名 `.md` 报告。
- `selftest`：纯本地合成预测自测，不依赖 8000 服务。

### 3.2 评分规则

| 项 | 规则 |
| --- | --- |
| 要点命中 | 每个 `gold_point` 的 `terms`：`mode=all` 全命中、`mode=any` 任一命中；纯整数/小数用数字边界正则（`4` 不命中 `45/24`，`105` 不命中 `1050`，`0.1` 可命中 `0.10`）；分数保留斜杠边界；`SP-002` 等编码去连字符后按字母数字边界匹配 |
| answer | 全部 gold_points 命中 + 四段结构齐全且顺序正确 + 行内引用（若 `citation_required`）+ 返回 citations 的 docId 命中 `gold_doc_ids` |
| partial | 出现拒答/无法读取词 + 要点覆盖率 ≥ `min_point_ratio` + 四段 + 行内引用 + 引用命中标准文档 |
| reject | 出现拒答/无法确认词（未做语义级“是否编造”判断） |
| 过度拒答 | 仅 answer 题：出现拒答词且要点覆盖率 <0.5；另单独统计 13 个探针的触发数 |
| 引用忠实度代理 | 返回引用是否命中标准文档、行内引用存在率、按四段切分的段落引用覆盖率；**不是语义级 faithfulness**，报告中已标注 |
| 不确定性 | 对 strictPass 做 bootstrap 5000 次重采样（seed=42），给出 95% CI；同时给出行为分布、类别×行为明细、耗时/字数、失败明细 |

### 3.3 自测结果

命令：`.runtime\venv\Scripts\python.exe -X utf8 scripts\eval_v2.py selftest`

- 词项边界单测：`105/1050`、`0.1/10.1`、`SP-002/SP-0020`、`1/2`、`4/24` 全部符合预期；
- 全对合成预测：strict=1.0、behavior=1.0、CI=[1.0, 1.0]、缺失 0、过度拒答 0；
- 破坏样本：分别破坏 answer 要点、partial 拒答说明、reject 拒答、探针过度拒答、删除 1 题，均被正确识别；
- 结果：`ALL PASS`。

### 3.4 真实开发集基线（当前 r3 权重，未用 v2 重训）

- 生成：`.runtime/eval_v2_gen_dev_tuned3b_r3.json`（36/36 成功，0 error，平均 5338 ms/题，中位 4175 ms，P95 15311 ms，平均 298.2 字）
- 评分：`.runtime/eval_v2_score_dev_tuned3b_r3.json` / `.md`

| 指标 | 结果 |
| --- | --- |
| 总体 strictPass | **16.67%（6/36）**，95% CI **5.56%~30.56%** |
| 总体 behaviorPass | 19.44%（7/36） |
| 要点覆盖均值 | 0.3889 |
| answer（28 题） | strict 10.71%（3/28）；全要点 14.29%（4/28）；四段通过 85.71%；行内引用 100%；引用命中标准文档 89.29%；过度拒答 8 题（28.57%） |
| partial（2 题） | strict 0/2；拒答说明率 50%；要点覆盖均值 0 |
| reject（6 题） | strict 3/6（50%） |
| 引用代理 | 段落引用覆盖 0.9615；引用命中标准文档 86.67% |

> 解读：这是「旧 r3 模型 + 新 v2 严格口径」的基线，不是 v2 权重成绩。低分主要来自：v2 要求要点全覆盖（而非旧版关键词部分命中）、探针题含干扰信息时旧模型检索/回答容易跑偏或过度拒答、partial 题普遍没有说明“无实时数据”、reject 仍有半数未拒答。下一步应使用 `data_v2/` 重训 QLoRA（建议 1~2 epochs，避免像 r3 那样把短拒答模板过拟合到事实题），并在 dev 集调参后，最后只跑一次冻结 test 集对外报告。
> 补充：test 集本轮只做了 5 题接口/评分链路冒烟（T001/T036/T037/T065/T066），未用 test 做任何调参，也未将冒烟结果作为正式成绩；正式 test 报告留待 v2 权重训练完成后一次性生成。

---

## 4. 复现命令

```powershell
$py = 'E:\PythonProject5\-AI-Agent-\.runtime\venv\Scripts\python.exe'
$repo = 'E:\PythonProject5\-AI-Agent-'

# 重新生成 QA 集（test + dev，覆盖输出前会重新构建）
& $py -X utf8 "$repo\ai-service\llm_finetune\build_qa_v2.py"

# 重新生成 data_v2（需要 MySQL 3307 在线）
& $py -X utf8 "$repo\ai-service\llm_finetune\build_sft_dataset_v2.py" --out-dir "$repo\ai-service\llm_finetune\data_v2"

# 评分脚本自测
& $py -X utf8 "$repo\scripts\eval_v2.py" selftest

# 生成 dev/test 评测（默认 llama.cpp CUDA 3B；force-extractive 用于快速链路检查）
& $py -X utf8 "$repo\scripts\eval_v2.py" gen --suite dev --label tuned3b_r3_dev --out "$repo\.runtime\eval_v2_gen_dev_tuned3b_r3.json"
& $py -X utf8 "$repo\scripts\eval_v2.py" score --suite dev --pred "$repo\.runtime\eval_v2_gen_dev_tuned3b_r3.json" --label tuned3b_r3 --require-complete

# 正式测试集（待用 data_v2 重训并部署后执行一次）
& $py -X utf8 "$repo\scripts\eval_v2.py" gen --suite test --label v2_tuned --resume
& $py -X utf8 "$repo\scripts\eval_v2.py" score --suite test --pred "$repo\.runtime\eval_v2_gen_test_v2_tuned.json" --label v2_tuned --require-complete
```

---

## 5. 下一步（未完成，按优先级）

1. **用 `data_v2/` 重训 QLoRA 并双后端复评**：新增 `configs/qwen3b_qlora_4070_v2.yaml` / 数据指向 `data_v2`，先 1~2 epochs；在 dev 集上确认 strict 与要点覆盖提升后，再运行冻结 test 一次。
2. **人工抽检 251 条**：至少覆盖外部 193 条与多跳/边界题；把结果填入 `audit_sample_25pct.csv`，对不合格样本修订生成规则后重跑。
3. **补边界题与多跳题**：视重训结果将 boundary 提升到约 95~110 条（约 9~10%），multi_hop 保持 6~8%。
4. **语义级评测（可选）**：引用忠实度目前只有代理指标；可在评测侧离线加入 NLI/人工小样本核查，不改变现有 strict 口径。
