# 13 本地大模型 LoRA 调教实验（设计、资产与执行记录）

> 日期：2026-12-29
> 目标：补齐开题承诺中的「自主调教本地大模型」——用项目自有运维知识构造 SFT 数据集，在 RTX 4070 Laptop（8GB 显存）上用 QLoRA 微调 Qwen2.5-3B-Instruct，再经 GGUF 量化部署回 `ai-service`，用统一 20 题评测与抽取式、DeepSeek、原版本地 3B 做四列对比。
> 状态说明：截至本机（AMD 集显、无 NVIDIA GPU、DeepSeek API 余额不足 402）已完成**数据构造、全部配置与脚本、评测接入、文档**；**训练、转换、量化、在线推理与 20 题实测需在 4070 机器执行后填入第 6 节占位数据**。所有数字区分「已实测」与「待实测」，不预填未跑出的结果。

---

## 0. 一页结论（当前可对外表述）

- 已经**真实生成**一套 329 条、与生产 RAG 提示格式完全对齐的四段式 SFT 数据集（train 297 / val 32），来自项目自己的 37 条知识切片、198 条故障三元组、42 条已归档维修工单与 12 条边界拒答样本，不依赖外部数据；脚本内置结构校验、数字防幻觉校验、与评测题去重（防泄漏）与样本去重。
- 已经完成一套**在 8GB 显存上可执行**的 4070 调教流水线：QLoRA 4bit 训练配置 → LoRA 合并导出 → GGUF F16 → Q4_K_M → llama-server（:11434）→ 切 `.env` 重启 AI → `tuned3b` 20 题评测 → 一键切回原环境。
- 原计划用 DeepSeek 批量合成更高多样性的数据，但本机 DeepSeek API 实测返回 **402 Payment Required（余额不足）**；脚本按 `--mode auto` 自动回退到纯本地规则构造（`--mode rule`），零 API 费用、可复现。后续充值后可直接 `--mode llm` 升级数据集，其余流程不变。
- 本机已实测：数据集生成成功、9 个 PowerShell 脚本全部通过语法解析、2 份 YAML 通过解析、`eval_retrieval.py` 已接入 `tuned3b` 且旧 label 评分不报错；本机服务全栈正常（AI `/health` ok、400 项 `full_test.py` 此前通过）。

---

## 1. 实验设计

### 1.1 要回答的问题

> 在同样使用项目 RAG 检索结果（知识片段 + 图谱三元组 + 工单 + 设备信息）的前提下，**用项目自有运维数据做领域 SFT，能否让 3B 本地模型的回答质量（要点命中、四段结构、内联引用、边界拒答）明显超过原版 3B，并在离线/无外网 API 场景下接近 DeepSeek？**

控制变量：
- 同一套 20 题评测集 `.runtime/eval_questions.json`（E01~E18 可答 + B01~B02 边界拒答）；
- 同一套检索、同一套 `/ai/ask` 接口与评测脚本；
- 同一基座 `Qwen2.5-3B-Instruct`（原版 vs 微调版）；
- 唯一变化：是否经过项目 SFT 数据 QLoRA 微调。

### 1.2 对比的四组

| 组别 | Label | 说明 |
|---|---|---|
| 抽取式（无 LLM） | `extractive` | `force_extractive=true` 直接从检索片段拼装，作为兜底基线 |
| DeepSeek 在线 | `deepseek` | 商用大模型 API（旧基线 100%，但依赖网络与费用） |
| 原版本地 3B | `llama3b` | 未微调 Qwen2.5-3B-Instruct GGUF，CPU 推理约 50~70s/题 |
| **微调本地 3B** | `tuned3b` | 本项目 QLoRA 微调 → 合并 → Q4_K_M，同机同设置 |

### 1.3 为什么是 QLoRA 4bit + 3B

- 目标机器 RTX 4070 Laptop 只有 **8GB 显存**：3B 全参训练需 ~36GB 显存不可行；3B 4bit QLoRA 权重 ~2GB + 激活/优化器 ~3~4GB，可在 8GB 内完成，且与旧版本地 3B 对比组基座一致；
- 3B 模型在 20 题里要点命中 78.3%、内联引用仅 4/20、边界仅 1/2，**提示工程已经做过但仍有明显格式与领域事实短板**，适合用 SFT 把「四段式输出 + [1] 引用 + 领域因果排查 + 拒绝编造」固化为模型行为；
- 产出 GGUF Q4_K_M 约 2GB，CPU 可离线部署，符合「本地自主可控」的开题表述。

---

## 2. 数据集构造（已实跑）

脚本：`ai-service/llm_finetune/build_sft_dataset.py`；输出目录：`ai-service/llm_finetune/data/`。

### 2.1 数据来源与规模（tenant_id=1 真实库）

| 来源 | 库表/字段 | 原始条数 | 说明 |
|---|---|---|---|
| 知识切片 | `knowledge_chunk` | 37 | 按切片内容解析「故障类型/可能原因/维修方案」行，或整段生成概括问答；答案只取切片原文，不跨文档拼事实 |
| 故障三元组 | `knowledge_triple` | 198（20 类故障） | 每条三元组生成 1~3 个因果排查问法；每类故障按占比抽 3 组多原因汇总问法 |
| 历史工单 | `work_order`（已归档且有 `repair_result`） | 42 | 每条 3 个问法（含设备名），答案包含故障现象、维修结果、维修工时 |
| 边界拒答 | 基于切片构造的未见设备/未见故障 | 12 | 模型应回答「知识库未记载/无法回答」，禁止编造 |

### 2.2 样本格式：与生产推理提示严格对齐

- `system`：直接复用 `ai-service/app/llm.py` 中 `LLMClient.system_prompt` 的完整系统提示；
- `human`：仿照 `generator.build_llm_input` 的拼接结构：
  `【用户问题】…【知识库改写查询】…【设备信息】…【运行参数】…【知识片段】[1] 《文档标题》：…`
- `gpt`：固定四段式
  `【故障原因分析】… [1]` / `【排查步骤】… [1]` / `【维修建议】… [1]` / `【安全提示】… [1]`；
- 输出为 LLaMA-Factory **ShareGPT 格式**（含 `system` 列）+ `dataset_info.json`（注册 `aiops_sft` / `aiops_val`，`tags: role=from, content=value, human/gpt`）。

这样训练分布与线上 `/ai/ask` 的实际输入分布一致，微调后只需切换 `.env` 的 `LLM_BASE_URL/LLM_MODEL` 即可替换生成后端，无需修改 `generator.py` 或系统提示。

### 2.3 质量控制（脚本内置）

1. 结构校验：答案必须含齐四个段落标题、至少 1 个 `[1]` 引用、400~900 字（规则生成校验窗口放宽到 90~650）；
2. 防幻觉数值校验：非边界样本答案中出现的所有数字，必须能在输入上下文（问题 + 知识片段/设备/工单原文）找到，否则拒收（避免模型学到编造温度、工时、压力值）；
3. 边界样本必须包含标准拒答关键词（「未记载 / 未提及 / 无法回答 / 不包含 / 未覆盖 / 无法支持」等）；
4. 评测泄漏检查：与 20 道评测题做字符二元组 Jaccard，≥ 0.65 的样本直接剔除；
5. 样本间去重：问题 Jaccard ≥ 0.78 视为重复剔除；
6. 分层划分：按来源分层 9:1 划分 train/val，固定随机种子 42（可复现）。

### 2.4 实际生成结果（2026-12-29，`--mode rule`）

| 指标 | 数值 |
|---|---|
| 运行模式 | `mode=rule`（DeepSeek 探测 402 后自动回退；`dataset_stats.json` 记录 `"mode": "rule"`） |
| 原始构造样本 | 426 条 |
| 通过结构/数值/防幻觉校验 | 426 条 |
| 与评测题高相似剔除 | 0 条 |
| 样本间重复剔除 | 97 条 |
| **最终保留** | **329 条：train 297 / val 32** |
| 来源构成（全部） | triple 192 / work_order 64 / chunk_section 41 / triple_group 20 / boundary 12 |
| train 构成 | triple 173 / work_order 58 / chunk_section 37 / triple_group 18 / boundary 11 |
| val 构成 | triple 19 / work_order 6 / chunk_section 4 / triple_group 2 / boundary 1 |
| 问题平均长度 | train 33.8 字（max 72） / val 33.2 字（max 49） |
| 答案平均长度 | train 227.0 字（max 448） / val 232.5 字（max 441） |
| 耗时 | 1.4 秒（纯本地 CPU，无网络/API 费用） |

> 去重剔除 97 条的原因：工单问法（同标题/同故障多张工单）与三元组同因多方案问法共享较多字符二元组；保留下的 329 条已覆盖 20 类故障、37 个切片与代表性工单。重复剔除阈值 0.78 偏保守，保证训练样本多样性而非堆数量。

### 2.5 数据升级路径（可选）

若之后 DeepSeek 账户充值或换有新额度的 Key：
```powershell
cd ai-service
.\.runtime\venv\Scripts\python.exe -X utf8 llm_finetune\build_sft_dataset.py --mode llm
```
LLM 模式仍会经过同一套结构/防幻觉/去重校验；生成后 `dataset_stats.json` 的 `"mode"` 会变为 `"llm"`。当前 329 条 rule 数据完全可用，可先训练一版对比；若效果不足再用 LLM 数据升级重训（约多 15~30 分钟 API 合成时间）。

---

## 3. 训练方案（4070 Laptop 8GB）

### 3.1 配置文件

`ai-service/llm_finetune/configs/qwen3b_qlora_4070.yaml`：

| 超参 | 值 |
|---|---|
| 基座模型 | `Qwen/Qwen2.5-3B-Instruct`（`trust_remote_code: true`） |
| 阶段 / 方法 | `stage: sft`，`finetuning_type: lora`，`quantization_bit: 4`（bitsandbytes QLoRA） |
| LoRA | `rank 16 / alpha 32 / dropout 0.05`；target = `q_proj,k_proj,v_proj,o_proj,gate_proj,up_proj,down_proj` |
| 模板 | `qwen`（Qwen2.5 对话模板） |
| 序列长度 | `cutoff_len: 1024`（生产提示实测最长样本约 700 字，覆盖有余量） |
| 批大小 | `per_device_train_batch_size: 1`，`gradient_accumulation_steps: 8`（等效 batch 8） |
| 优化 | `lr 1e-4`，`cosine`，`warmup_ratio 0.1`，`weight_decay 0.0`，`max_grad_norm 1.0` |
| 轮数 | `num_train_epochs: 4`（297 条 train → 约 37 步/epoch，共约 150 步） |
| 精度 | `bf16: true`，梯度检查点开；4070 支持 bf16 |
| 验证/保存 | 逐 epoch 在 `val.json` 上评估 `eval_loss`，`save_strategy: epoch`，`load_best_model_at_end: true`（取验证 loss 最低的 checkpoint） |
| 输出 | `saves/qwen3b-aiops-qlora/`，日志 `saves/train_4070.log` |

`configs/qwen3b_export.yaml`：读取 `saves/qwen3b-aiops-qlora`，`export_device: cpu`（避免 8GB 显存加载 3B bf16 时 OOM，需要约 10~12GB 系统内存），`export_size: 2` GB 分片，输出 `models/aiops-qwen3b-merged/`。

### 3.2 预期资源与耗时（4070 Laptop 8GB，4bit QLoRA）

| 阶段 | 显存/内存 | 预计耗时 | 备注 |
|---|---|---|---|
| 首次下载基座 | — | 视网络 | 约 6GB 权重；国内可设 `HF_ENDPOINT=https://hf-mirror.com` 或提前 `huggingface-cli download` 后改本地路径 |
| 01 训练（4 epochs，约 150 步） | GPU 约 5.5~6.5GB | 约 20~40 分钟 | 若 OOM → `cutoff_len 768`、`grad_accum 16`、`rank 8` |
| 02 合并导出 | 系统内存约 10~12GB | 约 1~2 分钟 | CPU 导出，不占显存 |
| 03 GGUF F16 转换 | 内存约 8~12GB | 约 2~3 分钟 | 输出约 6GB `.gguf` |
| 04 Q4_K_M 量化 | CPU/内存 | 约 1~2 分钟 | 输出约 2GB `.gguf` |
| 05 llama-server 启动 | 内存约 2~3GB（CPU）| 10~40 秒加载 | `-t 8 -c 4096`；CUDA 版 server 可用 `-NgL 99` |
| 08 20 题评测（CPU 回放） | — | 约 15~25 分钟（50~70s/题） | 若在原 CPU 笔记本评测；在 4070 GPU 上 llama-server 会快很多 |

> 以上为同类 3B 4bit QLoRA 在 8GB 级显卡的经验区间，最终以 4070 机器实测日志（loss、显存峰值、耗时）为准。

### 3.3 部署与切换链路

```text
ai-service/llm_finetune/
  data/{train,val}.json + dataset_info.json
        │ 01_train.ps1（LLaMA-Factory, QLoRA 4bit）
        ▼
  saves/qwen3b-aiops-qlora/（LoRA adapter）
        │ 02_export_merge.ps1（合并）
        ▼
  models/aiops-qwen3b-merged/（HF bf16）
        │ 03_convert_gguf.ps1（llama.cpp convert_hf_to_gguf.py）
        ▼
  models/aiops-qwen3b-f16.gguf
        │ 04_quantize_gguf.ps1（llama-quantize Q4_K_M）
        ▼
  models/aiops-qwen3b-q4_k_m.gguf（约 2GB）
        │ 05_start_llama_server.ps1（OpenAI 兼容 http://127.0.0.1:11434/v1）
        ▼
ai-service/.env  LLM_BASE_URL=http://127.0.0.1:11434/v1
                 LLM_MODEL=aiops-qwen3b-local
                 LLM_API_KEY=sk-local-llama
                 LLM_TIMEOUT=300
        │ 06_switch_env_local.ps1（备份原 .env → .env.bak_before_local，并重启 AI :8000）
        ▼
scripts/eval_retrieval.py gen --label tuned3b  →  score  →  report
        │ 08_eval_tuned3b.ps1（一键三步）
        ▼
.runtime/eval_gen_tuned3b.json + .runtime/eval_scores.json + .runtime/logs/eval_tuned3b_report.txt
        │ 07_switch_env_back.ps1（恢复原 .env，重启 AI）
```

切换成功的判定：`GET http://127.0.0.1:8000/health` 的 `llm` 字段显示 `aiops-qwen3b-local @ http://127.0.0.1:11434/v1`。`07_switch_env_back.ps1` 恢复 `.env.bak_before_local` 后健康检查回到 DeepSeek/原配置。

### 3.4 工程资产清单（全部已写入仓库）

| 路径 | 作用 | 状态 |
|---|---|---|
| `ai-service/llm_finetune/build_sft_dataset.py` | 数据集构造（LLM/规则双模式、校验、去重、分层划分） | 已实跑（rule：426→329） |
| `ai-service/llm_finetune/data/train.json`、`val.json`、`dataset_info.json`、`dataset_stats.json`、`preview.md` | 实际 SFT 数据集与统计/预览 | 已生成 |
| `ai-service/llm_finetune/configs/qwen3b_qlora_4070.yaml`、`qwen3b_export.yaml` | 训练与合并配置 | 已通过 YAML 解析 |
| `ai-service/llm_finetune/scripts/00_check_env.ps1` | 环境自检 | 已通过 PS 语法校验 |
| `.../01_train.ps1` | 训练 | 已通过 PS 语法校验 |
| `.../02_export_merge.ps1` | 合并导出 | 已通过 PS 语法校验 |
| `.../03_convert_gguf.ps1` | GGUF F16 转换 | 已通过 PS 语法校验 |
| `.../04_quantize_gguf.ps1` | Q4_K_M 量化 | 已通过 PS 语法校验 |
| `.../05_start_llama_server.ps1` | 启动本地模型服务 | 已通过 PS 语法校验 |
| `.../06_switch_env_local.ps1` | 切本地 `.env` + 重启 AI | 已通过 PS 语法校验 |
| `.../07_switch_env_back.ps1` | 恢复 `.env` + 重启 AI | 已通过 PS 语法校验 |
| `.../08_eval_tuned3b.ps1` | 20 题评测（gen/score/report） | 已通过 PS 语法校验 |
| `ai-service/llm_finetune/README.md` | 4070 操作手册（环境、命令、超参、排错、显存/耗时、评测填表说明） | 已编写 |
| `scripts/eval_retrieval.py` | 固定 label 列表加入 `tuned3b` | 已修改并实跑 score 确认不报错 |
| `.gitignore` | 忽略 `llm_finetune/saves/`、`models/`、`data_smoke/` | 已更新 |
| 本文件 `docs/13-本地大模型LoRA调教实验.md` | 实验设计、数据与配置记录、待填实测表 | 已编写 |

---

## 4. 评测口径（沿用 `scripts/eval_retrieval.py`）

`08_eval_tuned3b.ps1` 调用 `eval_retrieval.py` 完成三步：

1. **生成**：`gen --label tuned3b` → 对 `.runtime/eval_questions.json` 20 题逐题调用现有 `POST /ai/ask`（与 `deepseek/extractive/llama3b` 完全同一入口），写入 `.runtime/eval_gen_tuned3b.json`，每题记录 `answerChars / citationCount / citedDocs / elapsedMs` 与 `llmMode`。
2. **自动评分**：`score` → 写入 `.runtime/eval_scores.json`，指标口径与 `docs/08` 完全一致：
   - `factTokenHit`：可答题的**要点 token 命中率**（每个要点 token 是文档中关键短语，做空格与全半角规范化后子串匹配）；
   - `fullHitQuestions / answerableQuestions`：**全要点答全的题数**；
   - `avgSectionCount`：答案中四段结构（故障原因分析、排查步骤、维修建议、安全提示）平均出现段数（满分 4.0）；
   - `boundaryRejected / boundaryTotal`：边界题是否出现拒答关键词（2 题 B01/B02）；
   - `avgElapsedMs`：端到端平均耗时；`citationCount` 内联引用数（是否带 `[1]`）。
3. **汇总**：`report` → 打印检索 + 四个 label 的生成汇总，同时保存 `.runtime/logs/eval_tuned3b_report.txt`。

评测守则：
- 微调数据构造已与评测题做相似去重（0 条高相似），避免「背答案」；
- 评测时只切换 `ai-service/.env` 的 LLM 三要素，检索、重排、提示模板、图谱开关保持与旧基线一致；
- 若 llama-server 使用 GPU 卸载（`-NgL 99`），耗时不能与旧 CPU `llama3b` 直接横比，需要在报告里注明运行设备；建议至少在**同一台 4070 机器**上再用 `llama3b` 原始 GGUF 重跑一次 `gen --label llama3b` 作为同机对照（或直接引用旧基线并注明 CPU 差异）。

---

## 5. 在本机与 4070 机器上的执行记录

### 5.1 本机已完成并验证（2026-12-29）

- 环境确认：本机 GPU 为 AMD Radeon 集显（512MB），无 NVIDIA/CUDA，因此本机无法训练；`.runtime` 无 llama.cpp / GGUF 权重；
- DeepSeek API 探测：`.env` 中 `LLM_API_KEY` 请求返回 **402 Payment Required（Insufficient Balance）**；`build_sft_dataset.py --smoke` 失败后改为 `--mode auto` 自动回退规则模式（并支持显式 `--mode rule|llm`）；
- 数据集：`--mode rule` 实跑成功，426 原始 → 329 保留（train 297 / val 32），统计见 2.4，预览 `data/preview.md` 已检查四段式与引用格式；
- 脚本/配置校验：9 个 `.ps1`（UTF-8 with BOM）在 Windows PowerShell 5.1 与 PowerShell 7 下 AST 解析全部通过（无语法错误）；2 份 YAML 使用 PyYAML 解析通过；`eval_retrieval.py score` 在无 `eval_gen_*.json` 时正常写出空结果不报错；`00_check_env.ps1` 在 5.1 下实跑可输出数据文件/磁盘/内存检查；
- 环境切换实测（仅改 `.env`，加 `-NoRestart` 不重启 AI）：`06_switch_env_local.ps1 -NoRestart` 正确备份 `.env` → `.env.bak_before_local` 并把四项切成 `sk-local-llama / http://127.0.0.1:11434/v1 / aiops-qwen3b-local / LLM_TIMEOUT=300`；`07_switch_env_back.ps1 -NoRestart` 恢复后 `.env` SHA256 与切换前**完全一致**、备份文件删除；
- 旧服务仍运行正常：`/health` 显示 `hashing-384d`、`GRAPH_ENABLED=true`、`lora.enabled=false`；
- 注意：本机 `.env` 仍保持 DeepSeek 配置，没有切换到本地模型（因为没有 llama-server 和微调模型）；06/07 中「杀 8000 进程 → uvicorn 重启 → 轮询 `/health`」分支与 `08_eval_tuned3b.ps1` 的完整链路需在 4070 机器（或已有 llama-server 的环境）实测。

### 5.2 未验证项（如实列出，等待 4070 机器）

- `01_train.ps1`：LLaMA-Factory 4bit QLoRA 在 Windows + 4070 8GB 上能否一次跑通（bitsandbytes Windows 兼容性存在不确定性，已准备 WSL2 与 1.5B bf16 两条回退）；
- 实际训练耗时、显存峰值、train_loss / eval_loss 曲线（待填 6.1）；
- `02~05` 合并/GGUF/量化/启动在 4070 机器上的实际耗时与内存占用；
- `06/07` 重启 AI 服务的分支（杀 8000 → uvicorn → `/health`）以及 `08_eval_tuned3b.ps1` 在真实 llama-server + 微调模型上的在线切换、`/health` 验证与 20 题 `tuned3b` 评测结果（待填 6.2；`.env` 切换/恢复本身已用 `-NoRestart` 实测哈希一致）；
- 若改用 GPU 版 llama-server（`-NgL 99`），CPU 回放耗时数字不再适用，需要重新记录。

---

## 6. 实测结果记录表（待 4070 机器回填）

### 6.1 训练与转换（运行后从 `saves/train_4070.log` 与脚本输出填入）

| 指标 | 实测值 | 来源 |
|---|---|---|
| 训练设备 / 显存峰值 | 待实测（预期 RTX 4070 Laptop 8GB，约 5.5~6.5GB） | `nvidia-smi` / 训练日志 |
| 训练耗时（4 epochs，约 150 步） | 待实测（预期约 20~40 分钟） | `saves/train_4070.log` |
| 最终 train_loss / 最优 eval_loss | 待实测 | `saves/train_4070.log` |
| 最优 checkpoint（epoch） | 待实测 | `load_best_model_at_end` 输出 |
| 合并导出耗时 / 产物大小 | 待实测（预期约 6GB） | `02_export_merge.ps1` 输出 |
| GGUF F16 / Q4_K_M 大小 | 待实测（预期约 6GB / 约 2GB） | `03/04` 输出 |
| 是否触发回退方案（OOM/Windows bitsandbytes/WSL2/1.5B） | 待实测 | 训练记录 |

### 6.2 20 题生成对比（与 `docs/08` 同口径；`tuned3b` 待实测）

| 指标 | 抽取式 `extractive` | DeepSeek `deepseek` | 原版本地 3B `llama3b` | **微调本地 3B `tuned3b`** |
|---|---|---|---|---|
| 要点 token 命中率 `factTokenHit` | 63.0% | 100% | 78.3% | **待实测** |
| 全要点答全 `fullHitQuestions / answerableQuestions` | —（见 docs/08） | 18/18 | 14/18 | **待实测** |
| 四段结构均值 `avgSectionCount`（/4） | —（见 docs/08） | 4.0 | 4.0 | **待实测** |
| 内联引用 `[1]` 题数（/20） | —（见 docs/08） | 20/20 | 4/20 | **待实测** |
| 边界拒答 `boundaryRejected / boundaryTotal` | —（见 docs/08） | 2/2 | 1/2 | **待实测** |
| 平均耗时 `avgElapsedMs`（ms） | —（见 docs/08） | 约 2890 | 约 49930 | **待实测** |
| 运行形态 | 无 LLM | 在线 API | 未微调 3B GGUF | QLoRA 4bit → Q4_K_M GGUF |
| 是否有 API 费用 / 是否离线可用 | 免费 / 离线 | 付费 / 需联网 | 免费 / 离线 | 免费 / 离线 |

> 填表时把 `.runtime/eval_scores.json` 的 `tuned3b` 字段与 `.runtime/logs/eval_tuned3b_report.txt` 原文一并存档到 `.runtime/logs/`；若在本机（CPU）评测，在表下补充「评测设备：CPU / 耗时 50~70s 题」；若在 4070 CUDA llama-server 上评测，注明 GPU offload 与线程数。

---

## 7. 风险、局限与应对

| 风险/局限 | 具体表现 | 应对 |
|---|---|---|
| Windows 下 bitsandbytes 4bit | 加载时报 DLL 缺失 / 不支持 | 升级 bitsandbytes；转 WSL2 Ubuntu；或 Qwen2.5-1.5B-Instruct bf16 LoRA（去掉 `quantization_bit` 两行） |
| 4070 Laptop 8GB 显存 OOM | 训练中途 CUDA OOM | `cutoff_len 768`、`gradient_accumulation_steps 16`、`lora_rank 8`；关闭后台占显存程序 |
| 规则数据多样性有限 | 329 条、模板化问法，可能导致回答略模板化 | 先训练一版验证；DeepSeek 充值后 `--mode llm` 生成更自然多样数据重训；评测用事实要点+结构指标，不追求文风 |
| 数据量小（297 train） | 过拟合风险 | 逐 epoch 在独立 val 上选 `eval_loss` 最低 checkpoint；训练 4 epochs；可观察 train/val loss 差距 |
| 训练/推理同机对比设备差异 | 4070 GPU server 推理耗时会远低于旧 CPU 基线 | 同时报告设备与参数；需要公平耗比时在 4070 上用 CUDA server 重跑原版 `llama3b` |
| 本地模型仍可能答非所问 | 3B 容量有限，复杂多跳问题不如 DeepSeek | 保留抽取式回退与 `force_extractive` 开关；文档如实记录短板，不夸大 |
| GGUF 转换依赖 | llama.cpp 的 convert 脚本需 transformers/torch/sentencepiece/protobuf | 在训练环境 Python 安装并 `-PythonExe` 指定；或直接用 LLaMA-Factory 导出及 llama.cpp 发行版 |
| 切换 `.env` 后忘了切回 | 演示/后续测试继续走本地模型很慢 | `07_switch_env_back.ps1` 一键恢复并重启；或直接覆盖 `.env.bak_deepseek` |

---

## 8. 复现命令速查（4070 机器）

```powershell
cd <repo>\ai-service\llm_finetune
powershell -ExecutionPolicy Bypass -File scripts\00_check_env.ps1
powershell -ExecutionPolicy Bypass -File scripts\01_train.ps1
powershell -ExecutionPolicy Bypass -File scripts\02_export_merge.ps1
powershell -ExecutionPolicy Bypass -File scripts\03_convert_gguf.ps1 -LlamaCppDir <llama.cpp源码> -PythonExe <训练环境python>
powershell -ExecutionPolicy Bypass -File scripts\04_quantize_gguf.ps1 -LlamaBinDir <llama.cpp win 发行版目录>
powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1
powershell -ExecutionPolicy Bypass -File scripts\06_switch_env_local.ps1
powershell -ExecutionPolicy Bypass -File scripts\08_eval_tuned3b.ps1
powershell -ExecutionPolicy Bypass -File scripts\07_switch_env_back.ps1
```

数据重新生成（可选，本机已生成 329 条）：
```powershell
cd <repo>\ai-service
.\.runtime\venv\Scripts\python.exe -X utf8 llm_finetune\build_sft_dataset.py --mode rule   # 已实跑
.\.runtime\venv\Scripts\python.exe -X utf8 llm_finetune\build_sft_dataset.py --mode llm    # 需 DeepSeek 余额
```

---

## 9. 与开题承诺的对应

| 开题/任务要求 | 本实验的落实 |
|---|---|
| 自主调教本地大模型 | 用项目自有切片/三元组/工单构造 329 条 SFT 数据，在本地 QLoRA 微调 Qwen2.5-3B-Instruct，不依赖在线 API 完成训练与推理（DeepSeek 仅作可选数据合成与对比组） |
| 本地部署与系统集成 | GGUF Q4_K_M + llama-server（OpenAI 兼容 :11434），`ai-service/.env` 切换后 `/ai/ask` 全链路直接使用 |
| 有对比、可量化 | 统一 20 题评测脚本固有四列（抽取式 / DeepSeek / 原版 3B / 微调 3B），指标包括要点命中、四段结构、内联引用、边界拒答、耗时 |
| 可复现、可交接 | 数据与统计脚本、两份配置、9 个 PowerShell 脚本、README 操作手册、本实验记录（含待填表模板）均已入库；`docs/12` 已区分 Embedding LoRA 与 LLM SFT 两类微调 |
| 实事求是 | DeepSeek 402 回退、本机无 NVIDIA GPU 导致训练未在本机执行、bitsandbytes Windows 兼容性风险与回退方案均如实写明；实测数字待 4070 机器回填 |