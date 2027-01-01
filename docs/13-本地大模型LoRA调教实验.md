# 13 本地大模型 LoRA 调教实验（设计、资产与执行记录）

> 日期：2026-12-29
> 目标：补齐开题承诺中的「自主调教本地大模型」——用项目自有运维知识构造 SFT 数据集，在 RTX 4070 Laptop（8GB 显存）上用 QLoRA 微调 Qwen2.5-3B-Instruct，再经 GGUF 量化部署回 `ai-service`，用统一 20 题评测与抽取式、DeepSeek、原版本地 3B 做四列对比。
> 状态说明：**2026-12-29 已在 RTX 4070 Laptop（8GB 显存，Windows 11 + CUDA 12.8）上完成端到端实测**：QLoRA 4bit 训练 → LoRA 合并 → GGUF F16 → Q4_K_M → llama-server 本地部署 → `ai-service/.env` 切换 → `tuned3b` 20 题评测；第 6 节已回填全部实测数据（训练 30 分 42 秒 / 152 步、最优 eval_loss 0.001475；20 题要点命中 45.6%、四段 4.0/4、正文内联引用 20/20、边界拒答 2/2、平均 32.37 s/题）。前期在无 NVIDIA GPU 的旧机上完成的数据构造、配置、脚本与文档记录保留在 5.1。

---

## 0. 一页结论（当前可对外表述）

- 已经**真实生成**一套 329 条、与生产 RAG 提示格式完全对齐的四段式 SFT 数据集（train 297 / val 32），来自项目自己的 37 条知识切片、198 条故障三元组、42 条已归档维修工单与 12 条边界拒答样本，不依赖外部数据；脚本内置结构校验、数字防幻觉校验、与评测题去重（防泄漏）与样本去重。
- 已经完成一套**在 8GB 显存上可执行**的 4070 调教流水线：QLoRA 4bit 训练配置 → LoRA 合并导出 → GGUF F16 → Q4_K_M → llama-server（:11434）→ 切 `.env` 重启 AI → `tuned3b` 20 题评测 → 一键切回原环境。
- 原计划用 DeepSeek 批量合成更高多样性的数据，但本机 DeepSeek API 实测返回 **402 Payment Required（余额不足）**；脚本按 `--mode auto` 自动回退到纯本地规则构造（`--mode rule`），零 API 费用、可复现。后续充值后可直接 `--mode llm` 升级数据集，其余流程不变。
- 本机已实测：数据集生成成功、9 个 PowerShell 脚本全部通过语法解析、2 份 YAML 通过解析、`eval_retrieval.py` 已接入 `tuned3b` 且旧 label 评分不报错；本机服务全栈正常（AI `/health` ok、400 项 `full_test.py` 此前通过）。
- **2026-12-29 4070 实机结果**：完成 4bit QLoRA 训练（297 train + 32 val，4 epochs，152 步，30 分 42 秒，无 OOM，最优 checkpoint-152，eval_loss 0.001475），合并导出 5896.9MB、GGUF F16 5892.1MB、Q4_K_M 1840.5MB，并成功用 llama-server 本地部署、切换 `/ai/ask` 走 `aiops-qwen3b-local`。
- **20 题 `tuned3b` 实测（与旧基线同口径）**：要点 token 命中率 **45.6%**（7/18 全要点）、四段结构 **4.0/4**、正文内联引用 **20/20（平均 7.85 处）**、边界拒答 **2/2**、平均耗时 **32.37 s/题**（CPU 8 线程）。对比原版 3B（78.3%、14/18、4.0、4/20、1/2、49.93 s）：**格式、内联引用与边界拒答明显提升，但事实要点召回下降**。
- **原因判断（如实记录）**：当前 SFT 数据为 `--mode rule` 规则构造，答案短且模板化（train 答案平均 226.8 字、最长 448 字），4 epochs 后 eval_loss 已降到 0.001475，模型把「四段式 + [1] 引用 + 拒答」格式学得很稳，却学不到评测题需要的具体参数/规程细节（答案平均仅 300.2 字，原版 3B 为 564.1 字）。下一轮优先用 `--mode llm`（DeepSeek 余额恢复后）生成更详细、更多样的答案重新训练，并降低过拟合；当前版本适合作为「格式对齐 + 拒答」的对照实验，事实问答仍以 DeepSeek/抽取式兜底。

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
| 基座模型 | `models/Qwen2.5-3B-Instruct`（本地相对路径，ModelScope 下载的 Qwen2.5-3B-Instruct 权重，等价 `Qwen/Qwen2.5-3B-Instruct`；`trust_remote_code: true`） |
| 阶段 / 方法 | `stage: sft`，`finetuning_type: lora`，`quantization_bit: 4`（bitsandbytes QLoRA） |
| LoRA | `rank 16 / alpha 32 / dropout 0.05`；target = `q_proj,k_proj,v_proj,o_proj,gate_proj,up_proj,down_proj` |
| 模板 | `qwen`（Qwen2.5 对话模板） |
| 序列长度 | `cutoff_len: 1024`（实测数据集最长样本 917 tokens：train 最长 914 / val 最长 917，全部覆盖） |
| 批大小 | `per_device_train_batch_size: 1`，`gradient_accumulation_steps: 8`（等效 batch 8） |
| 优化 | `lr 1e-4`，`cosine`，`warmup_ratio 0.1`，`weight_decay 0.0`，`max_grad_norm 1.0` |
| 轮数 | `num_train_epochs: 4`（297 条 train、batch 1×累积 8 → 38 步/epoch，共 152 步） |
| 精度 | `bf16: true`，梯度检查点开；4070 支持 bf16 |
| 验证/保存 | 逐 epoch 在 `val.json`（`eval_dataset: aiops_val`；LLaMA-Factory 0.9.5 不识别旧键名 `val_dataset`，已修正）上评估 `eval_loss`，`save_strategy: epoch`，`load_best_model_at_end: true`（取验证 loss 最低的 checkpoint） |
| 输出 | `saves/qwen3b-aiops-qlora/`，日志 `saves/train_4070.log`；可训练参数 29,933,568 / 3,115,872,256（0.9607%） |

`configs/qwen3b_export.yaml`：读取 `saves/qwen3b-aiops-qlora`，`export_device: cpu`（避免 8GB 显存加载 3B bf16 时 OOM，需要约 10~12GB 系统内存），`export_size: 2` GB 分片，输出 `models/aiops-qwen3b-merged/`。

### 3.2 实际资源与耗时（RTX 4070 Laptop 8GB，2026-12-29 实测）

| 阶段 | 实测资源 | 实测耗时 | 备注 |
|---|---|---|---|
| 基座模型下载 | — | 307.9 秒 | ModelScope 下载 `Qwen/Qwen2.5-3B-Instruct` 到 `models/Qwen2.5-3B-Instruct`（两个 safetensors 共 5.75GiB）；本机 Python 直连 HuggingFace 报 `WinError 10061`，改用 ModelScope |
| 01 训练（4 epochs，152 步） | `nvidia-smi` 总占用 7910~7926MiB / 8188MiB（含桌面约 1.0GB，训练进程增量约 6.9GB） | **30 分 42 秒**（21:12:34–21:43:16；`train_runtime` 1826.95 s，平均约 12.0 s/步） | 一次跑通，无 OOM、未触发降级回退；启动前需关闭占显存游戏（实测《崩坏：星穹铁道》占约 7GB，退出后 free 6969MiB） |
| 02 合并导出 | 系统内存（CPU 导出） | 约 13 秒 | `models/aiops-qwen3b-merged` 共 5896.9MB（4 个 safetensors 分片 + tokenizer） |
| 03 GGUF F16 转换 | 系统内存 | 约 17 秒 | `models/aiops-qwen3b-f16.gguf` 5892.1MB |
| 04 Q4_K_M 量化 | CPU/内存 | 31.24 秒 | `models/aiops-qwen3b-q4_k_m.gguf` 1840.5MB（4.99 BPW） |
| 05 llama-server 启动 | 常驻内存约 3.3GB（CPU 版） | 约 2.1 秒模型加载完成 | `-t 8 -c 4096 -ngl 0`（CPU llama.cpp 1.2.0-dev）；CUDA 版 server 未构建，`-NgL 99` 未实测 |
| 06 切换 `.env` + 启动 AI | — | 成功，`/health` 返回 `llm=llm:aiops-qwen3b-local@http://127.0.0.1:11434/v1`、`chunks=37` | 需先确保 `.runtime/venv` 可用（见 5.2 环境说明） |
| 08 20 题评测（CPU 回放） | — | **10 分 30 秒**（21:56:24–22:06:54），平均 32.37 s/题 | CPU 8 线程、`-ngl 0`；比旧基线 `llama3b` 49.93 s/题快，但设备不同不可直接横比 |

> 实测数据来源：`saves/train_4070.log`、`train_results.json`、`eval_results.json`、`trainer_state.json`、`export_merge.log`、`convert_gguf.log`、`quantize_gguf.log`、`eval_tuned3b.log`、`eval_tuned3b_report.txt`。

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

切换成功的判定：`GET http://127.0.0.1:8000/health` 的 `llm` 字段显示 `aiops-qwen3b-local @ http://127.0.0.1:11434/v1`。`07_switch_env_back.ps1` 恢复 `.env.bak_before_local` 后健康检查回到 DeepSeek/原配置。（以上为 2026-12-29 首次调教时的历史流程；2026-12-31 全本地化后 `.env.bak_before_local` 已删除、`07` 改为兼容别名，以 §10.5 为准。）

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
| 本文件 `docs/13-本地大模型LoRA调教实验.md` | 实验设计、数据与配置记录、实测结果（第 6 节已回填） | 已更新 |

> 2026-12-29 追加：同一份合并权重还导出了 OpenVINO int4 版本并接入 `ai-service`（可选后端，脚本 `09~11`，`ov3b` 20 题结果与对比见 `docs/14-OpenVINO端侧推理后端实测.md`）。

> 4070 机器实测后新增产物（均被 `.gitignore` 忽略，不入库）：`.runtime\llm-venv`（训练 venv：torch 2.8.0+cu128 / LLaMA-Factory 0.9.5 / bitsandbytes 0.51.0 / transformers 5.6.0 / peft 0.18.1）、`.runtime\wheels\`（torch 等离线 wheel 缓存）、`ai-service\llm_finetune\models\Qwen2.5-3B-Instruct\`（ModelScope 基座）、`models\aiops-qwen3b-merged\`、`models\aiops-qwen3b-f16.gguf`、`models\aiops-qwen3b-q4_k_m.gguf`、`saves\qwen3b-aiops-qlora\`（含 checkpoint-114/152、adapter、trainer_log）、`.runtime\eval_gen_tuned3b.json`、`.runtime\eval_scores.json`、`.runtime\logs\eval_tuned3b*.log/txt`。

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

### 5.1 旧机前期准备（2026-12-29，已完成并保留记录）

- 环境确认：本机 GPU 为 AMD Radeon 集显（512MB），无 NVIDIA/CUDA，因此本机无法训练；`.runtime` 无 llama.cpp / GGUF 权重；
- DeepSeek API 探测：`.env` 中 `LLM_API_KEY` 请求返回 **402 Payment Required（Insufficient Balance）**；`build_sft_dataset.py --smoke` 失败后改为 `--mode auto` 自动回退规则模式（并支持显式 `--mode rule|llm`）；
- 数据集：`--mode rule` 实跑成功，426 原始 → 329 保留（train 297 / val 32），统计见 2.4，预览 `data/preview.md` 已检查四段式与引用格式；
- 脚本/配置校验：9 个 `.ps1`（UTF-8 with BOM）在 Windows PowerShell 5.1 与 PowerShell 7 下 AST 解析全部通过（无语法错误）；2 份 YAML 使用 PyYAML 解析通过；`eval_retrieval.py score` 在无 `eval_gen_*.json` 时正常写出空结果不报错；`00_check_env.ps1` 在 5.1 下实跑可输出数据文件/磁盘/内存检查；
- 环境切换实测（仅改 `.env`，加 `-NoRestart` 不重启 AI）：`06_switch_env_local.ps1 -NoRestart` 正确备份 `.env` → `.env.bak_before_local` 并把四项切成 `sk-local-llama / http://127.0.0.1:11434/v1 / aiops-qwen3b-local / LLM_TIMEOUT=300`；`07_switch_env_back.ps1 -NoRestart` 恢复后 `.env` SHA256 与切换前**完全一致**、备份文件删除；
- 旧服务仍运行正常：`/health` 显示 `hashing-384d`、`GRAPH_ENABLED=true`、`lora.enabled=false`；
- 注意：本机 `.env` 仍保持 DeepSeek 配置，没有切换到本地模型（因为没有 llama-server 和微调模型）；06/07 中「杀 8000 进程 → uvicorn 重启 → 轮询 `/health`」分支与 `08_eval_tuned3b.ps1` 的完整链路需在 4070 机器（或已有 llama-server 的环境）实测。

### 5.2 4070 实机执行记录（2026-12-29）

**环境**：RTX 4070 Laptop GPU（8188MiB，驱动 596.36，CUDA 13.2）；独立 venv `.runtime\llm-venv`（Python 3.12.8）：`torch 2.8.0+cu128`（`cuda.is_available()=True`）、`transformers 5.6.0`、`peft 0.18.1`、`trl 0.24.0`、`bitsandbytes 0.51.0`、`llamafactory 0.9.5`、`sentencepiece 0.2.3`、`protobuf 7.37.1`、`gguf 0.19.0`；基座 `Qwen2.5-3B-Instruct` 经 ModelScope 下载到 `ai-service\llm_finetune\models\Qwen2.5-3B-Instruct`；llama.cpp 源码克隆到 `.runtime\llm\llama.cpp`，量化/服务使用 `.runtime\llm\llama-cpu\` 的 Windows CPU 版二进制（`llama-server` 1.2.0-dev，build 13661）。训练前检测到《崩坏：星穹铁道》占用约 7GB 显存，退出后空闲 6969MiB 才开始训练。

**实跑顺序与结果**（命令见第 8 节）：

1. `01_train.ps1`：`saves\qwen3b-aiops-qlora\` 生成 `checkpoint-114`、`checkpoint-152` 与根目录适配器（`adapter_model.safetensors` 119.8MB）；4 个 epoch 的 `eval_loss` 为 0.06208 → 0.002831 → 0.001486 → 0.001475，`best_model_checkpoint=checkpoint-152`；`train_loss` 平均 0.1815；`train_runtime=1826.95s`（21:12:34–21:43:16）。
2. `02_export_merge.ps1`：合并为 `models\aiops-qwen3b-merged`（4 分片，总 5896.9MB），约 13 秒。
3. `03_convert_gguf.ps1 -PythonExe .runtime\llm-venv\Scripts\python.exe`：`models\aiops-qwen3b-f16.gguf` 5892.1MB，约 17 秒。
4. `04_quantize_gguf.ps1`：`models\aiops-qwen3b-q4_k_m.gguf` 1840.5MB（Q4_K_M，4.99 BPW），量化 31.24 秒。
5. `05_start_llama_server.ps1`：llama-server 监听 11434，约 2.1 秒加载模型；`GET /health` 返回 `{"status":"ok"}`。
6. `06_switch_env_local.ps1`：备份 `.env` → `.env.bak_before_local`，切为 `LLM_MODEL=aiops-qwen3b-local` / `LLM_BASE_URL=http://127.0.0.1:11434/v1` / `LLM_API_KEY=sk-local-llama` / `LLM_TIMEOUT=300`，重启 AI 服务；`GET :8000/health` 返回 `status=ok`、`llm=llm:aiops-qwen3b-local@http://127.0.0.1:11434/v1`、`embedder=sentence-transformers:moka-ai/m3e-base(768d)`、`vector_backend=milvus-lite`、`chunks=37`。
7. `08_eval_tuned3b.ps1`：20/20 题成功（无 error），`.runtime\eval_gen_tuned3b.json`、`.runtime\eval_scores.json`、`.runtime\logs\eval_tuned3b_report.txt` 已生成；结果见第 6 节。

**执行中修复的工程问题（均已回写仓库）**：

1. `configs\qwen3b_qlora_4070.yaml` 中验证集键名写成 `val_dataset`，LLaMA-Factory 0.9.5 报 `ValueError: Some keys are not used by the HfArgumentParser: ['val_dataset']` → 改为 `eval_dataset: aiops_val`。
2. `data\train.json` / `val.json` 的 `meta.sourceId` 混合了数字与字符串（如 `31` 与 `"..."`），`datasets` 用 pyarrow 读 JSON 报 `ArrowInvalid: Column(/meta/sourceId) changed from number to string in row 45` → 把全部 `meta` 字段统一转为字符串，并同步修正 `build_sft_dataset.py` 的 `to_record`。
3. 本机 Windows 用户名为中文（`你爹`），`scripts\start-all.ps1` 原先把 MySQL 的 ASCII 目录联接建在 `%LOCALAPPDATA%\Temp\...` 下，路径仍含中文，`my.ini` 写 ASCII 后变成 `??`，MySQL 无法启动 → 改用 `C:\Users\Public\aiops-mysql-junction-*` 与 `C:\Users\Public\aiops-mysql-home`（纯 ASCII），并已修正 `start-all.ps1`。
4. 本地 `.runtime\mysql\data` 缺少 2026-12-24 多租户迁移列（`tenant_id`），`/ai/kb/reindex` 与 `/ai/ask` 均报 `Unknown column 'tenant_id' in 'where clause'` → 先 `mysqldump` 备份到 `.runtime\backup_before_migration.sql`，再执行 `sql\migration_20261224_multi_tenant.sql`。
5. 首次 `/ai/ask` 报 `Form data requires "python-multipart"` → 用 `.runtime\venv`（以 `D:\program files\python\python.exe` 为基座加 `--system-site-packages` 创建，复用已有 fastapi/sentence-transformers/pymilvus/neo4j 等）安装 `python-multipart 0.0.37`，并已补入 `ai-service\requirements.txt`；随后 `POST /ai/kb/reindex` 恢复 8 篇文档 / 37 切片（11.4 秒）。
6. 本机未安装 `.runtime\tools\mysql-*` 便携包，MySQL 改用已安装的 `C:\Program Files\MySQL\MySQL Server 8.0`；Milvus Lite DB 目录初始为空集合，通过 `/ai/kb/reindex` 从 MySQL 重新索引恢复。

### 5.3 4070 实测后仍未验证/受限项

- `llama-server` 的 CUDA/GPU 卸载构建（`-NgL 99`）未做，本次推理为 CPU 8 线程（`-ngl 0`）；若做 GPU 推理耗时需另测，不能与本次 CPU 耗时直接比较；
- 原版 3B `llama3b` 未在 4070 同机重跑，表 6.2 的 49.93 s/题与 78.3% 来自旧机基线（CPU），耗时只作参考；
- `--mode llm` 的高质量 SFT 数据合成仍因 DeepSeek API 402 余额不足未执行；
- 微调模型的 GPU 推理速度/显存占用、以及与 7B 级模型的对比未测（本实验只针对 3B + 8GB 显存约束）；
- 其余遗留项（小程序开发者工具运行、真实物理麦克风等）与本实验无关，见 README 受限项清单。

---

## 6. 实测结果记录（2026-12-29，RTX 4070 Laptop 8GB）

### 6.1 训练与转换实测

| 指标 | 实测值 | 来源 |
|---|---|---|
| 训练设备 / 显存峰值 | RTX 4070 Laptop GPU 8GB（8188MiB）；训练期 `nvidia-smi` 总占用 7910~7926MiB（含桌面约 1.0GB，训练进程增量约 6.9GB） | `nvidia-smi` / 训练日志 |
| 训练耗时（4 epochs，152 步） | **30 分 42 秒**（21:12:34–21:43:16；`train_runtime=1826.95s`，平均约 12.0 s/步） | `train_results.json` / `saves/train_4070.log` |
| 最终 train_loss / 各 epoch eval_loss | 平均 train_loss **0.1815**；eval_loss：0.06208 → 0.002831 → 0.001486 → **0.001475**（epoch 4 最优） | `train_results.json` / `eval_results.json` |
| 最优 checkpoint（epoch） | `saves/qwen3b-aiops-qlora/checkpoint-152`（epoch 4，`best_model_checkpoint`，已合并进根目录 adapter） | `trainer_state.json` |
| 可训练参数 | 29,933,568 / 3,115,872,256（0.9607%） | `saves/train_4070.log` |
| 合并导出耗时 / 产物大小 | 约 **13 秒** / `models/aiops-qwen3b-merged` 共 **5896.9MB**（4 个 safetensors 分片 + tokenizer） | `export_merge.log` / 文件 |
| GGUF F16 / Q4_K_M 大小 | F16 **5892.1MB**（转换约 17 秒）；Q4_K_M **1840.5MB**（31.24 秒，4.99 BPW） | `convert_gguf.log` / `quantize_gguf.log` |
| 是否触发回退方案（OOM/Windows bitsandbytes/WSL2/1.5B） | **未触发**；Windows + bitsandbytes 4bit 一次性跑通（训练前需关闭占显存游戏，本机实测《崩坏：星穹铁道》占约 7GB 显存） | 训练记录 |
| 20 题评测总耗时 | **10 分 30 秒**（21:56:24–22:06:54），平均 32.37 s/题；llama-server CPU 8 线程、`-t 8 -c 4096 -ngl 0` | `eval_tuned3b.log` |

### 6.2 20 题生成对比（与 `docs/08` 同口径）

| 指标 | 抽取式 `extractive` | DeepSeek `deepseek` | 原版本地 3B `llama3b` | **微调本地 3B `tuned3b`** |
|---|---|---|---|---|
| 要点 token 命中率 `factTokenHit` | 63.0% | 100% | 78.3% | **45.6%** ↓ |
| 全要点答全 `fullHitQuestions / answerableQuestions` | 6/18 | 18/18 | 14/18 | **7/18** ↓ |
| 四段结构均值 `avgSectionCount`（/4） | 0.6 | 4.0 | 4.0 | **4.0** = |
| 内联引用 `[1]` 题数（/20） | 20/20（平均 9.05 处） | 20/20（平均 19.8 处） | 4/20（平均 0.5 处） | **20/20（平均 7.85 处）** ↑ |
| 边界拒答 `boundaryRejected / boundaryTotal` | 0/2 | 2/2 | 1/2 | **2/2** ↑ |
| 平均耗时 `avgElapsedMs`（ms） | 593.9 | 2887.9 | 49930.1 | **32371.3** |
| 平均答案字数（`eval_gen_*.json`） | 840.9 | 786.0 | 564.1 | **300.2** |
| 运行形态 | 无 LLM | 在线 API | 未微调 3B GGUF（旧机 CPU） | QLoRA 4bit → Q4_K_M GGUF（本机 CPU 8 线程） |
| 是否有 API 费用 / 是否离线可用 | 免费 / 离线 | 付费 / 需联网 | 免费 / 离线 | 免费 / 离线 |

> 数据来源：`.runtime\eval_scores.json`（`tuned3b` 字段由 `eval_retrieval.py score` 写入）、`.runtime\eval_gen_tuned3b.json`（20/20 成功、无 error，`generatedAt=2026-12-29 22:06:54`）与 `.runtime\logs\eval_tuned3b_report.txt`；内联引用统计按 `docs/08` 口径排除回答末尾「参考来源」列表。评测设备为 RTX 4070 Laptop 的 CPU（8 线程，`-ngl 0`），旧基线 `llama3b` 来自旧机 CPU（49.93 s/题），两者耗时不同机、只作参考；`tuned3b` 与旧基线使用同一 `/ai/ask` 入口、同一 37 切片 Milvus Lite 知识库、同一 prompt 与评分脚本。

### 6.3 `tuned3b` 失分明细与原因分析

- 7 道全要点答全：E01、E02、E03、E05、E12、E13、E18；11 道未全要点：E04（漏 `SP-002`）、E06（漏 `导轨`/`铁屑`/`润滑油路`）、E07（漏 `润滑`）、E08（漏 `0.05`）、E09（漏 `张紧`）、E10（漏 `80`/`3个月`）、E11（漏 `冷却`/`滤芯`/`46`）、E14（漏 `制冷剂`/`蒸发器`）、E15（漏 `操作工`/`维修工程师`/`7.1`）、E16（`定点`/`定质`/`定量`/`定期`/`定人` 与 `46` 全漏）、E17（漏 `15`/`2小时`）。
- **提升项**：四段结构 4.0/4；正文内联 `[1]` 从原版 4/20 提到 20/20（平均 7.85 处）；边界题 B01/B02 均明确拒答（2/2，原版 1/2）。
- **短板**：答案明显变短（平均 300.2 字 vs 原版 564.1 字），规程/参数类细节（五定、7.1 mm/s、2 小时、3 个月、46 等）大量漏答。训练数据为 `--mode rule` 构造，train 答案平均仅 226.8 字（max 448 字）且高度模板化（297/297 都包含四段与 `[1]`），4 epochs 后 eval_loss 降到 0.001475，模型主要学会了模板与引用格式，对具体事实的召回反而不如未微调 3B。
- **下一步**：(1) DeepSeek 恢复余额后执行 `build_sft_dataset.py --mode llm` 生成 400~900 字、问法更丰富的样本重训；(2) 降低过拟合（如 2 epochs / rank 8 / dropout 0.1）并在独立测试集做模型选择；(3) 在 4070 同机同参数下重跑原版 3B 做公平耗时对比；(4) 当前 `tuned3b` 可保留用于「格式对齐 + 边界拒答」演示，线上事实问答仍可切回 DeepSeek 或 `force_extractive` 抽取式兜底（`.env` 恢复见 `07_switch_env_back.ps1`）。

---

## 7. 风险、局限与应对

| 风险/局限 | 具体表现 | 应对 |
|---|---|---|
| Windows 下 bitsandbytes 4bit | 加载时报 DLL 缺失 / 不支持（本次未发生） | **已在 RTX 4070 Laptop + Windows 11 实测通过**；其他机器若失败可升级 bitsandbytes；转 WSL2 Ubuntu；或 Qwen2.5-1.5B-Instruct bf16 LoRA（去掉 `quantization_bit` 两行） |
| 4070 Laptop 8GB 显存不足 / 被桌面占用 | 训练中途 CUDA OOM 或显存被游戏占满无法启动 | 实测训练占用约 6.9GB（`nvidia-smi` 总占用 7910~7926MiB），启动前关闭占显存游戏/应用；若 OOM 可降 `cutoff_len 768`、`gradient_accumulation_steps 16`、`lora_rank 8` |
| 规则数据多样性与答案长度有限（**已实测暴露**） | 329 条 rule 答案平均 226.8 字，模型学会四段/引用/拒答但要点命中 45.6% 低于原版 78.3%，答案平均仅 300.2 字 | 全本地化后不再用云端 `--mode llm`；改用 r3 拒答补训 + 工厂开源数据扩充（见 §10.5/`docs/16`）；事实问答可用 `force_extractive` 抽取式兜底 |
| 数据量小（297 train）与过拟合 | 4 epochs 后 eval_loss 0.001475、train_loss 平均 0.1815，训练分布内拟合很好但跨问法泛化下降 | 降低 epochs（2~3）/ rank 8 / dropout 0.1，按独立验证或小测试集选 checkpoint；当前按 `eval_loss` 选出的 checkpoint-152 已如实记录其外推短板 |
| 训练/推理同机对比设备差异 | 旧基线 `llama3b` 49.93 s/题、本次 `tuned3b` 32.37 s/题均在不同机器 CPU 上测得 | 同时报告设备与参数；需公平耗时对比时在 4070 上用相同 llama-server 参数重跑原版 `llama3b` |
| 本地模型仍可能答非所问 | 3B 容量有限，复杂多跳/规程细节不如更大模型；本次 tuned3b 事实召回低于原版 | 保留抽取式回退与 `force_extractive` 开关；全本地化后运行期只用本地模型/抽取式，不接云端；文档如实记录短板不夸大 |
| GGUF 转换依赖 | llama.cpp 的 convert 脚本需 transformers/torch/sentencepiece/protobuf | 在训练环境 Python 安装并 `-PythonExe` 指定；或直接用 LLaMA-Factory 导出及 llama.cpp 发行版 |
| 后端选错（llama / OpenVINO） | 演示若想切后端却仍跑原后端 | `12_auto_select_backend.ps1` 自动探测；`10_switch_env_openvino.ps1` / `11_switch_env_llama.ps1` 手动切换并重启 AI；`07` 为 11 的兼容别名 |

---

## 8. 复现命令速查（4070 机器，2026-12-29 实跑）

前置：RTX 4070 Laptop（或 >=8GB 显存 NVIDIA GPU）、Windows 11；训练 venv `.runtime\llm-venv`（`torch 2.8.0+cu128`、`llamafactory 0.9.5`、`bitsandbytes 0.51.0`、`transformers 5.6.0`）；基座下载到 `ai-service\llm_finetune\models\Qwen2.5-3B-Instruct`；llama.cpp 源码在 `.runtime\llm\llama.cpp`、CPU 工具在 `.runtime\llm\llama-cpu\`；AI 服务 venv `.runtime\venv`（基于本机 Python 3.12 + 系统依赖，需含 `python-multipart`）；MySQL 3307 已启动并完成 `sql\migration_20261224_multi_tenant.sql`；Milvus 索引 37 切片；训练/评测前关闭占显存游戏。

```powershell
$Repo = 'E:\PythonProject5\-AI-Agent-'
$env:Path = "$Repo\.runtime\llm-venv\Scripts;$env:Path"
$env:PYTHONUTF8 = '1'; $env:PYTHONUNBUFFERED = '1'
cd "$Repo\ai-service\llm_finetune"
# （首次）把 06/08 依赖的 AI 服务 venv 建好（复用系统已装 fastapi 等）；若缺失则安装 requirements.txt + python-multipart
#   & 'D:\program files\python\python.exe' -m venv --system-site-packages "$Repo\.runtime\venv"
powershell -ExecutionPolicy Bypass -File scripts\01_train.ps1
powershell -ExecutionPolicy Bypass -File scripts\02_export_merge.ps1
powershell -ExecutionPolicy Bypass -File scripts\03_convert_gguf.ps1 -PythonExe "$Repo\.runtime\llm-venv\Scripts\python.exe"
powershell -ExecutionPolicy Bypass -File scripts\04_quantize_gguf.ps1
powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1
powershell -ExecutionPolicy Bypass -File scripts\06_switch_env_local.ps1
powershell -ExecutionPolicy Bypass -File scripts\08_eval_tuned3b.ps1
# 切回本地 llama.cpp（等价 11_switch_env_llama.ps1；全本地化后不再切回云端）：
powershell -ExecutionPolicy Bypass -File scripts\07_switch_env_back.ps1
```

数据重新生成（可选，当前为 329 条 `rule`，2026-12-29 实跑）：
```powershell
cd <repo>\ai-service
.\.runtime\venv\Scripts\python.exe -X utf8 llm_finetune\build_sft_dataset.py --mode rule   # 已实跑
.\.runtime\venv\Scripts\python.exe -X utf8 llm_finetune\build_sft_dataset.py --mode llm    # 需 DeepSeek 余额（当前 402）
```

> 实测记录：训练日志 `saves\train_4070.log`、`saves\qwen3b-aiops-qlora\{train_results,eval_results,trainer_state}.json`、`models\aiops-qwen3b-q4_k_m.gguf`（1840.5MB）、`.runtime\eval_gen_tuned3b.json`、`.runtime\eval_scores.json`、`.runtime\logs\eval_tuned3b_report.txt`。若重跑 `06` 报 `python-multipart` 缺失，在 `.runtime\venv` 中 `pip install python-multipart`；若 `reindex`/`ask` 报 `Unknown column 'tenant_id'`，说明数据库需执行 `sql\migration_20261224_multi_tenant.sql`（先备份）。

---

## 9. 与开题承诺的对应

| 开题/任务要求 | 本实验的落实 |
|---|---|
| 自主调教本地大模型 | 用项目自有切片/三元组/工单构造 329 条 SFT 数据，在本地 QLoRA 微调 Qwen2.5-3B-Instruct，不依赖在线 API 完成训练与推理（DeepSeek 仅作可选数据合成与对比组） |
| 本地部署与系统集成 | GGUF Q4_K_M + llama-server（OpenAI 兼容 :11434），`ai-service/.env` 切换后 `/ai/ask` 全链路直接使用 |
| 有对比、可量化 | 统一 20 题评测脚本固有四列（抽取式 / DeepSeek / 原版 3B / 微调 3B），指标包括要点命中、四段结构、内联引用、边界拒答、耗时 |
| 可复现、可交接 | 数据与统计脚本、两份配置、9 个 PowerShell 脚本、README 操作手册、本实验记录（含 4070 实测数据与排错记录）均已入库；`docs/12` 已区分 Embedding LoRA 与 LLM SFT 两类微调 |
| 实事求是 | DeepSeek 402 回退、旧机无 NVIDIA GPU 的历史限制均如实保留；4070 实测结果（包括要点命中 45.6% 低于原版 78.3% 的负向结论与原因分析）如实记录，不夸大、不预填 |

---

## 10. 2026-12-30 续训（493 条含工厂开源数据）与双后端 20 题复评

### 10.1 续训与导出（RTX 4070 Laptop）

- 数据：基线 329 + 工厂开源 164（CFDK 80 / FailureSensorIQ 60 / AI4I 2020 24，见 `docs/16`）= **493 条**（train 445 / val 48）；`configs/qwen3b_qlora_4070.yaml` epochs 4→3。
- 训练：3 epochs / 168 步完成，最优验证 **eval_loss=0.015438380651175976**（saves\qwen3b-aiops-qlora，12-30 03:57）；首轮（329 条 / 4 epochs / 152 步 / 0.001475）权重归档于 `models/archive_20261229`。
- 导出：merged（03:59）→ GGUF F16 5892.1MB → Q4_K_M 1840.5MB（04:00）→ OpenVINO int4 1694.4MB（04:01）。
- 双后端接口级全量：llama 400/400、OpenVINO 400/400（`full_test_20261230_llama_final.log` / `full_test_20261230_openvino_r4.log`）。

### 10.2 20 题复评（12-30 晚，`scripts/13_reeval_both_backends.ps1`）

| 指标 | 抽取式 | 原版 3B | tuned3b 首轮(12-29) | **tuned3b 续训(12-30)** | ov3b 首轮(12-29) | **ov3b 续训(12-30)** |
| --- | --- | --- | --- | --- | --- | --- |
| 要点 token 命中 | 63.0% | 78.3% | 45.6% | **63.0%** | 65.2% | **63.0%** |
| 全要点答全(18 题) | 6/18 | 14/18 | 7/18 | **9/18** | 10/18 | **7/18** |
| 四段结构均值 | 0.6/4 | 4/4 | 4.0/4 | **4/4** | 3.85/4 | **3.7/4** |
| 边界拒答（关键词） | 0/2 | 1/2 | 2/2 | **0/2** | 1/2 | **0/2** |
| 边界拒答（人工读全文） | 0/2 | 2/2 | 2/2 | **0/2** | 1/2 | **1/2**（B02 有「该信息未出现在…」声明） |
| 正文内联引用覆盖 | — | — | 20/20（均 7.85 处） | **20/20（均 5.10 处）** | 20/20（均 6.55 处） | **20/20（均 5.25 处）** |
| 平均耗时 | 0.59s | 49.93s | 32.37s | **38.13s** | 44.64s | **107.11s** |
| 平均字数 | — | — | 300.2 | **254** | 340.1 | **611.1** |
| 成功题数 | 20/20 | 20/20 | 20/20 | **20/20** | 20/20 | **20/20**（E01 首轮客户端 240s 读超时，420s 上限单独重跑成功并入，`rerun=true`） |

运行配置：tuned3b = llama-server CPU 8 线程（:11434）；ov3b = OpenVINO CPU **14 线程**（:11435，首轮为 8 线程，线程差异是耗时对比的混杂因素之一）。原始结果 `.runtime/eval_gen_tuned3b.json`、`eval_gen_ov3b.json`、`eval_scores.json`；日志 `.runtime/logs/reeval_*.log`。

### 10.3 如实结论与改进方向

1. **正向**：续训后 llama 端要点命中 45.6%→63.0%、全要点 7/18→9/18，开源工厂数据补充了规程/备件类事实；四段结构与内联引用覆盖保持 20/20。
2. **负向（不回避）**：① 边界拒答回归——tuned3b 续训版对两道知识库外问题不再声明「未记载」，而是用相近手册内容套四段式作答（人工 0/2），比首轮 2/2 退步；ov3b 续训版仅 B02 保留声明（1/2）。② ov3b 续训版平均耗时 44.64s→107.11s、字数 340→611：输出变长触发反思二次修复的比例显著上升（E05/E06/E08/E13 约 100~130s，E07/E10/B02 约 206~230s），14 线程含 E-core 亦可能劣化延迟。③ 内联引用密度下降（7.85→5.10 处）。
3. **原因分析**：外部开源样本（尤其 CFDK 工单改写）答案偏长、且不含边界拒答范式，3 epochs 续训使模型向「长答 + 套模板」漂移；首轮 12 条边界样本占比被稀释（12/493 vs 12/329）。
4. **改进方向**：SFT 增补边界拒答与长度约束样本（拒答范式对齐 `app/llm.py` 提示）、按来源加权采样、epochs 回调 2 并早停；或以 `archive_20261229` 首轮权重作为边界敏感演示的回退选项（切换仅改 llama-server `-m` 参数）。
5. **答辩口径**：本地续训模型自主可控、格式/引用稳定，要点覆盖较首轮提升；边界拒答与 OV 耗时回归如实说明，云端 DeepSeek（100% / 2/2 / 2.89s）与抽取式兜底仍为高时效与拒答对照组。

### 10.4 本轮排错记录

- Windows PowerShell 5.1 以 GBK 读无 BOM 的 UTF-8 脚本 → 中文注释乱码破坏字符串终止符；新增脚本统一加 UTF-8 BOM。
- `Start-Process -Wait` 在重定向 stdout 时会因孙进程（uvicorn）持有管道写端而永久挂起；`13_reeval_both_backends.ps1` 改为 detached 启动 + 轮询 `/health` 的 llm 字段确认切换。
- `eval_retrieval.py gen` 客户端读超时 240s 小于反思双次生成最坏耗时 → 调整为 420s（与后端 `AI_TIMEOUT_MS` 对齐）；ov3b E01 据此单独重跑并入。

### 10.5 拒答补训（r3）脚本与运行全本地化（2026-12-31 已在 RTX 4070 Laptop 上训练/导出/复评，结果见 §10.6）

- **数据**：新增 `ai-service/llm_finetune/build_refusal_samples.py`（纯本地规则、无任何云端调用、seed 42），在既有 493 条（data/）上追加 **65 条拒答样本** → `data_r3/` 共 **558 条**（train 504 / val 54；新增构成：设备台账/采购/维保属性类 52、公司级统计 4、域外问题 9）。仍沿用生产 `SYSTEM_PROMPT` 与 `build_rag_user_input` 格式、四段式拒答答案（4 种模板，均含「未记载 / 未提及 / 不包含 / 无法判断 / 不属于…」等标准拒答词）；部分样本带 2 条知识片段（模拟 top_k=5 多片段上下文）；与 20 题评测集 Jaccard≥0.65 的候选 **0 条**（零泄漏），样本间重复剔除 2 条。原 `data/` 不动；`data_r3/` 另含 `dataset_stats.json`、`refusal_samples.json`、`refusal_preview.md`。
- **训练配置**：`configs/qwen3b_qlora_4070_r3.yaml`——以 r2 合并权重 `models/aiops-qwen3b-merged` 为基座重新训练 LoRA（rank 16 / alpha 32 / 4bit QLoRA / cutoff_len 800 / batch 1×8 / **2 epochs** / **lr 5e-5** / 逐 epoch 验证选优），输出 `saves/qwen3b-aiops-qlora-r3/`；`configs/qwen3b_export_r3.yaml` 合并导出到 `models/aiops-qwen3b-merged-r3`。
- **一键脚本**：`scripts/14_train_refusal_r3.ps1` = 数据 → 训练 → 合并 → GGUF F16 → Q4_K_M → OpenVINO int4（产物均带 `-r3` 后缀，不覆盖线上 r2，可选 `-SkipData/-SkipTrain/-SkipExport/-SkipGguf/-SkipOv`）；`scripts/15_activate_r3_reeval.ps1` = 先停 11434/11435 → 归档 r2 线上权重到 `models/archive_r2_<时间戳>/`（含 manifest）→ 复制 r3 为线上文件名 → 启动 llama（8 线程）与 OpenVINO（8 线程）→ 调 `13_reeval_both_backends.ps1` 复评（`-SkipEval` 可只激活）。回退：把归档目录内 `aiops-qwen3b-q4_k_m.gguf` 与 `aiops-qwen3b-ov-int4` 移回 `models\` 后重启双后端。
- **本机实跑（2026-12-31，本机即 RTX 4070 Laptop 8GB：`NVIDIA GeForce RTX 4070 Laptop GPU` / 8188 MiB / 驱动 596.36，`.runtime\llm-venv` 的 torch 2.8.0+cu128 报告 `cuda.is_available()=True`）**：
  - 数据脚本重跑通过（`data_r3/` 558 条，train 504 / val 54）；训练 **2 epochs / 126 步**，耗时 **4022.2 s（67.0 分钟）**，`train_loss=0.08777`；验证 `eval_loss`：epoch1 `0.05443` → epoch2 `0.03083`，最优/最终 `checkpoint-126`（adapter 119.8 MB）。
  - 合并 `models/aiops-qwen3b-merged-r3`（5896.9 MB）→ GGUF F16 `aiops-qwen3b-f16-r3.gguf`（5892.1 MB）→ Q4_K_M `aiops-qwen3b-q4_k_m-r3.gguf`（1840.5 MB）→ OpenVINO int4 `aiops-qwen3b-ov-int4-r3`（1694.4 MB，int4_asym 90% 层）全部成功。
  - **显存/内存排错（可复现）**：本机桌面基础占用约 1.9GB 显存；首跑训练到第 6 步后因显存/内存换页从 15s/it 退化为 120s/it（RAM 仅剩 3.2GB、pagefile 用量 9GB），中止后临时停掉 11434/11435 两个本地推理服务（释放约 1.4GB 显存 + 约 10GB 内存），并在 `qwen3b_qlora_4070_r3.yaml` 增加 `optim: paged_adamw_8bit`（8bit 分页优化器），重跑后稳定在约 26~30s/it（后半段约 40s/it）完成 126 步。若再遇慢速：先停双后端并确认 `nvidia-smi` 显存空闲 >7GB、系统空闲内存 >10GB。脚本默认 8 线程 llama/OV 服务也会占显存/内存，训练前建议先停。
  - **脚本修复**：① 14 脚本第 4 步原写成 `(Join-Path $convertPy)` 缺 ChildPath 导致 GGUF 转换前报错退出 → 改为直接传 `$convertPy` 后 `-SkipData -SkipTrain -SkipExport` 续跑成功；② 15 脚本同步 `& powershell.exe -File 05/09` 在本机 pwsh 管道下因孙进程句柄挂起 → 改为 `Start-Process` detached 启动 + 轮询 `/health`（`11434/11435` 与 AI `/health`），并直接调用 13 脚本，不再嵌套 `powershell.exe`；已重新加 BOM 并通过语法解析。
  - 激活：r2 线上权重归档于 `models\archive_r2_20261230_2344\`（含 `manifest.json`）；当前 11434 llama 与 11435 OpenVINO 均为 r3（AI `/health` = `aiops-qwen3b-local@http://127.0.0.1:11434/v1`）。
- **全本地化**：`ai-service/.env` / `.env.example` 默认均为本机 llama（`http://127.0.0.1:11434/v1`，`aiops-qwen3b-local`，`LLM_TIMEOUT=300`）；`app/config.py` 默认 `llm_local_only=True`，`.env` 增加 `LLM_LOCAL_ONLY=true`；`app/llm.py` 初始化时校验 `LLM_BASE_URL` 主机名，非 `127.0.0.1 / localhost / ::1` 直接拒绝并回退 `extractive-fallback`（已用 `LLM_BASE_URL=https://api.deepseek.com/v1` 实测：`available=False`，mode 为 `extractive-fallback（LLM_LOCAL_ONLY 拒绝非本机地址）`）；含云端 Key 的旧备份 `.env.bak_before_local` 已删除；`07_switch_env_back.ps1` 改为兼容别名（转调 `11_switch_env_llama.ps1`）；`eval_retrieval.py` 的 `deepseek` label 仅保留历史结果，不再调用。

### 10.6 r3 拒答补训权重双后端 20 题复评（2026-12-31 首次，`scripts/13_reeval_both_backends.ps1`）

> 说明：本节为 2026-12-31 首次 r3 复评（CPU llama）的历史记录；2027-01-02 启用 llama.cpp CUDA 后已按相同 r3 权重与同一 20 题重跑，最新结果见 §10.7（llama 50.0% / 7/18 / 4.67s；OpenVINO 78.3% / 13/18 / 118.14s，两端边界拒答均 2/2）。

- 运行口径：tuned3b r3 = llama-server CPU 8 线程（:11434，Q4_K_M-r3）；ov3b r3 = OpenVINO CPU 8 线程（:11435，int4-r3，`+反思修正`）；均 20/20 请求成功，AI 服务经真实 `/ai/ask` 调用。原始结果 `.runtime/eval_gen_tuned3b.json`、`.runtime/eval_gen_ov3b.json`、`.runtime/eval_scores.json`，日志 `.runtime\logs\reeval_{tuned3b,ov3b}_20261230_2347.log`。
- 复评命令：训练导出用 `scripts\14_train_refusal_r3.ps1`；激活与复评用 `scripts\15_activate_r3_reeval.ps1`（本次因 15 挂起改为依次运行 `05`/`09` 后直接 `13_reeval_both_backends.ps1`，脚本已在之后修复）。

| 指标 | tuned3b r2（12-30 续训） | **tuned3b r3（拒答补训）** | ov3b r2（12-30 续训） | **ov3b r3（拒答补训）** |
| --- | --- | --- | --- | --- |
| 要点 token 命中 | 63.0% | **45.6%** | 63.0% | **69.6%** |
| 全要点答全(18 题) | 9/18 | **7/18** | 7/18 | **11/18** |
| 四段结构均值 | 4/4 | **4.0/4** | 3.7/4 | **3.7/4** |
| 边界拒答（关键词） | 0/2 | **1/2** | 0/2 | **1/2** |
| 边界拒答（人工读全文） | 0/2 | **1/2**（B01 声明「未提供具体品牌型号…应查阅台账」，B02 明确「未记载/不属于」） | 1/2 | **1/2**（B02 明确「不属于…未记载」，B01 为套模板答非所问） |
| 正文内联引用覆盖 | 20/20（均 5.10 处） | **20/20（均 4.65 处）** | 20/20（均 5.25 处） | **20/20（均 4.65 处）** |
| 平均耗时 | 38.13s | **35.96s** | 107.11s | **134.95s** |
| 平均字数 | 254 | **255.4** | 611.1 | **883.8** |
| 成功题数 | 20/20 | **20/20** | 20/20 | **20/20** |

**如实结论**：
1. **拒答目标部分达成**：两个后端的边界拒答关键词命中均从 r2 的 **0/2 → 1/2**；B02（域外：厂区光伏发电量/补贴）两端均能明确声明「未记载/不属于」；B01（设备台账缺失属性：变频器品牌型号）llama 端为软拒答（「未提供具体品牌型号，应查阅设备铭牌/台账」），OpenVINO 端仍答非所问。
2. **双后端分化**：OpenVINO 端事实要点 **63.0%→69.6%（7/18→11/18 全要点）** 提升明显，但输出变长（611→884 字）、平均耗时升到 **135.0s/题**（8 线程口径）；llama 端事实要点 **63.0%→45.6%（9/18→7/18）**、全要点下降 2 题，耗时 35.96s、字数基本不变。两端平均全要点 (7+11)/36=50.0% vs r2 (9+7)/36=44.4% 略升，但 llama 端回退明显，不能宣称全面优于 r2。
3. **原因判断**：r3 在 r2 权重上继续 2 epochs 追加训练，65 条拒答样本以短答/模板化为主，模型对部分事实题也变短、细节召回下降（E01 缺 75/95/105、E03/E04/E06/E07/E08/E10/E16/E17 丢关键词）；llama 端 3B 容量下拒答与事实覆盖存在权衡，20 题样本小、生成随机性下也有波动，需如实看待。
4. **线上状态与回退**：当前生产权重已切到 r3（11434/11435 均 r3，AI `/health` 指向 llama 本地）；r2 完整权重在 `models\archive_r2_20261230_2344\`。如答辩演示更看重 llama 端事实要点覆盖，可把归档内 `aiops-qwen3b-q4_k_m.gguf` 与 `aiops-qwen3b-ov-int4` 移回 `models\` 后按 `05/09` 重启双后端（回退即可）；若演示「知识库外拒答」，保留 r3 更合适。后续若再迭代：只对 65 条拒答样本训练 1 epoch（lr 2e-5）或按来源降权事实样本，避免全量重训冲淡事实分布。

### 10.7 2027-01-02 双后端全量 + 20 题复评重跑（CUDA llama / OpenVINO CPU）

- 背景：`05_start_llama_server.ps1` 与 `12_auto_select_backend.ps1` 已支持 NVIDIA 机器自动启用 `.runtime\llm\llama-cuda\llama-server.exe -ngl 99`；在 4070 Laptop 上用同一 r3 权重重跑双后端 `full_test.py`（各 533/533：llama CUDA 72.5s、OpenVINO CPU 8 线程 385.8s）与 20 题复评（`eval_retrieval.py gen --label tuned3b/ov3b` + `score`/`report`）。
- 复评口径：llama CUDA（r3 `aiops-qwen3b-q4_k_m.gguf`，:11434）20/20 成功、用时 103.9s；OpenVINO CPU 8 线程（默认目录 `aiops-qwen3b-ov-int4` 经 SHA256 核对与 `-r3` 目录一致，:11435）20/20 成功、用时 2373.3s（约 39.6 分钟）。原始结果 `.runtime/eval_gen_tuned3b.json`、`.runtime/eval_gen_ov3b.json`、`.runtime/eval_scores.json`；日志 `.runtime\logs\dual_20270102\`。

| 指标 | tuned3b r3（12-31 CPU） | **tuned3b r3（01-02 CUDA）** | ov3b r3（12-31 CPU） | **ov3b r3（01-02 CPU）** |
| --- | --- | --- | --- | --- |
| 要点 token 命中 | 45.6% | **50.0%** | 69.6% | **78.3%** |
| 全要点答全(18 题) | 7/18 | **7/18** | 11/18 | **13/18** |
| 四段结构均值 | 4.0/4 | **3.95/4** | 3.7/4 | **3.8/4** |
| 边界拒答（关键词） | 1/2 | **2/2** | 1/2 | **2/2** |
| 正文内联引用覆盖 | 20/20（均 4.65 处） | **20/20（均 4.85 处）** | 20/20（均 4.65 处） | **20/20（均 4.95 处）** |
| 平均耗时 | 35.96s | **4.67s** | 134.95s | **118.14s** |
| 平均字数 | 255.4 | **299.1** | 883.8 | **781.5** |
| 成功题数 | 20/20 | **20/20** | 20/20 | **20/20** |

- 结论：本次重跑两端边界拒答关键词均达 2/2；llama 端 CUDA 加速后单题从 35.96s 降到 4.67s、要点命中 45.6%→50.0%；OpenVINO CPU 端要点命中 69.6%→78.3%（全要点 11/18→13/18）、平均耗时 134.95s→118.14s，答案长度 883.8→781.5 字，但速度仍明显慢于 CUDA llama。20 题样本小且生成具随机性，仅作工程回归口径，不宣称统计显著。
- 双后端测试期间 `.env` 临时切到 OpenVINO，结束后已由 `11_switch_env_llama.ps1` 切回 llama 并停止 :11435；随后在 llama CUDA 后端完成全量大回归（见 `docs/24` §7）。

## 11. 2027-01-02 v2 数据与评测口径升级（尚未用 data_v2 重训）

> 本节只记录与旧 20 题/558 条口径不同的新增资产与基线，完整说明见 **`docs/25-v2独立评测集与平衡SFT数据集说明.md`**。

- **评测集 v2**：`ai-service/llm_finetune/eval/qa_test_v2.json`（冻结 68 题：answer 56 / partial 4 / reject 8，13 个抗过度拒答探针）与 `qa_dev_v2.json`（36 题：28 / 2 / 6）；构建脚本 `build_qa_v2.py`。
- **SFT v2**：`ai-service/llm_finetune/build_sft_dataset_v2.py` → `data_v2/` 共 **1002 条**（train 902 / val 100；事实/故障 50.6%、案例/工单 16.4%、多跳 6.7%、边界/部分 7.1%、外部 19.3%）；答案去重率 94.3%，与 124 道评测题最大字符二元组 Jaccard 0.5476（阈值 0.55），并生成 251 条（25.05%）分层抽检 CSV（人工签字栏待填）。
- **评分脚本**：`scripts/eval_v2.py`（gen/score/selftest），支持逐要点覆盖、数字/备件号边界、四段结构、行内引用、标准文档命中、过度拒答探针、bootstrap 95% CI（5000 次，seed 42）；`selftest` 全 PASS。
- **dev 基线（旧 r3 权重，仅作基线，不是 v2 成绩）**：36/36 成功，strict 16.67%（6/36，95% CI 5.56%~30.56%）、behavior 19.44%、要点覆盖均值 0.3889；产物 `.runtime/eval_v2_gen_dev_tuned3b_r3.json`、`.runtime/eval_v2_score_dev_tuned3b_r3.json/.md`。正式 test 集留待用 `data_v2` 重训后一次性运行（本轮仅 5 题冒烟，不作结论）。
- **当前状态**：线上仍为 r3 权重；尚未用 `data_v2` 重新训练、导出或做双后端 v2 评测。旧 20 题结果（§10.7）继续作为历史口径保留，不再作为“准确率非常高”的依据。