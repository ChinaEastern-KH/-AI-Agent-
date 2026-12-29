# 本地大模型自主调教（Qwen2.5-3B-Instruct QLoRA SFT）

本目录是毕设「自主调教本地大模型」实验的可执行资产：把运维知识库切片、故障知识图谱三元组、历史维修工单构造成 **ShareGPT 格式 SFT 数据集**，在 RTX 4070 Laptop（8GB 显存）上用 LLaMA-Factory 做 **4bit QLoRA** 微调，再合并导出 → GGUF F16 → Q4_K_M 量化 → llama-server 本地部署 → 切换 `ai-service/.env` → 用 `scripts/eval_retrieval.py` 做 20 题同口径评测。

> 注意区分：`ai-service/finetune/` 与 `models/lora_adapter*.npz` 是 **Embedding 向量模型** 的 LoRA 适配器；本目录是 **生成式大模型 LLM** 的 SFT/QLoRA，两者不是同一件事。

---

## 1. 目录结构

```text
ai-service/llm_finetune/
├── README.md                         # 本操作手册
├── build_sft_dataset.py              # 数据集构造（LLM 合成 / 规则构造 双模式）
├── data/                             # 已生成的数据集（小文件，随仓库提交）
│   ├── train.json                    # 训练集 297 条（ShareGPT，system+human+gpt）
│   ├── val.json                      # 验证集 32 条（9:1 分层划分）
│   ├── dataset_info.json             # LLaMA-Factory 数据集注册（aiops_sft / aiops_val）
│   ├── dataset_stats.json            # 数据统计（来源构成、去重计数）
│   └── preview.md                    # 可读预览（含推理提示格式与四段式答案）
├── configs/
│   ├── qwen3b_qlora_4070.yaml        # 4bit QLoRA 训练配置（4070 Laptop 8GB）
│   └── qwen3b_export.yaml            # LoRA 合并导出配置
├── scripts/
│   ├── 00_check_env.ps1              # 环境自检（nvidia-smi / torch CUDA / bitsandbytes / 数据）
│   ├── 01_train.ps1                  # 训练 QLoRA
│   ├── 02_export_merge.ps1           # 合并 LoRA 导出完整 HF 模型
│   ├── 03_convert_gguf.ps1           # HF → GGUF F16
│   ├── 04_quantize_gguf.ps1          # GGUF F16 → Q4_K_M
│   ├── 05_start_llama_server.ps1     # 启动 llama-server（OpenAI 兼容 :11434）
│   ├── 06_switch_env_local.ps1       # 备份 .env 并切到本地微调模型，重启 AI 服务
│   ├── 07_switch_env_back.ps1        # 恢复切换前的 .env，重启 AI 服务
│   └── 08_eval_tuned3b.ps1           # 20 题生成 + 自动评分 + 汇总（label=tuned3b）
├── saves/                            # 训练 checkpoint / 日志（.gitignore，不提交）
└── models/                           # 合并模型 / GGUF（.gitignore，不提交）
```

---

## 2. 数据集是怎么来的（已完成）

`build_sft_dataset.py` 从 `ai-service/app` 依赖的 MySQL 读取（`tenant_id=1`）：

| 数据来源 | 用途 | 生成方式（rule 模式） |
|---|---|---|
| 知识切片 `knowledge_chunk` 37 条 | 单故障/设备问答、边界拒答 | 按切片里的“故障类型/原因/方案”行抽成问答，或整段摘要；安全提示固定模板 |
| 故障三元组 `knowledge_triple` 198 条 / 20 类故障 | 因果排查问答、同类故障多原因汇总 | 每条三元组 1~3 个问法 + 每类故障 3 个汇总问法 |
| 已归档且有维修结果的工单 42 条 | 历史案例复盘（现象+处理+工时） | 每条工单 3 个问法（含设备名，避免重复） |
| 边界题（知识库未记载的设备/故障） | 学会拒答，不胡编 | 12 条（覆盖不同文档/设备） |

**关键设计**：每条样本的 `system` 与 `user` 提示完全对齐生产 `app/llm.py` 的 `LLMClient.system_prompt` 和 `generator.build_llm_input` 组装格式（`【用户问题】【知识库改写查询】【设备信息】【运行参数】【知识片段 [1]】…`），`assistant` 答案是四段式 `【故障原因分析】【排查步骤】【维修建议】【安全提示】` 且句末带 `[1]` 引用——这样微调后的模型能直接替换 `ai-service` 的生成后端，而不是换一套 prompt 重新适配。

脚本自带校验：四段结构齐全、`[1]` 内联引用、答案 90~650 字、问题 8~95 字、边界题必须含拒答关键词、非边界题中的数字必须能在输入上下文找到（防幻觉）；再与 20 道评测题做 Jaccard 去重（阈值 0.65，防止评测泄漏）、样本间去重（阈值 0.78），最后 9:1 分层划分。

### 当前数据集状态（2026-12-29 实跑）

- 运行命令：`python -X utf8 llm_finetune/build_sft_dataset.py --mode rule`
- 结果：**329 条**（train 297 / val 32），原始 426 条，生成间重复剔除 97 条，与评测题相似剔除 0 条
- 来源构成：triple 192、work_order 64、chunk_section 41、triple_group 20、boundary 12
- `dataset_stats.json` 中 `"mode": "rule"`

**为什么是 rule 模式而不是 LLM 合成？**
脚本默认 `--mode auto`：先探测 `.env` 里的 DeepSeek，可用就用 LLM 批量合成（质量更高、更多样），不可用自动回退 `rule`。本机实测 DeepSeek API 返回 **402 Payment Required（余额不足）**，所以自动回退到纯规则构造——零 API 费用、可复现、所有事实来自项目真实数据，不会引入外部幻觉。

如果后续充值或换了有额度的 Key，可一键升级为 LLM 合成数据（会覆盖 `data/`，建议先备份或改 `--out-dir`）：

```powershell
cd D:\毕设A\newaiagent\-AI-Agent-\ai-service
.\.runtime\venv\Scripts\python.exe -X utf8 llm_finetune\build_sft_dataset.py --mode llm
```

> 换 Key 后要确认 `.env` 的 `LLM_BASE_URL` / `LLM_MODEL` 仍指向 DeepSeek（切回用 `scripts\07_switch_env_back.ps1`）。

---

## 3. 迁移到 RTX 4070 Laptop 机器

把整个仓库拷到新机器（或 `git clone`），以下目录**必须带上**：
- `ai-service/llm_finetune/data/`、`configs/`、`scripts/`（数据集已含，体积极小）
- `ai-service/.env`（读取 MySQL 构造数据需要；训练本身不依赖）
- 可选：`.runtime/llm/llama.cpp` 和 llama.cpp Windows 发行版（也可以到新机器再下载）

在 4070 机器上准备训练环境（建议独立 conda/venv，不要复用本机 `.runtime/venv`，因为那是 CPU 版 torch）：

```powershell
# 1) 驱动：安装 NVIDIA 驱动，nvidia-smi 能看到 RTX 4070 Laptop 8GB
# 2) Python 3.10 或 3.11（建议 conda create -n llm python=3.10 -y && conda activate llm）
# 3) PyTorch CUDA 12.1/12.4（按显卡驱动任选，示例）：
pip install torch --index-url https://download.pytorch.org/whl/cu121
# 4) LLaMA-Factory + bitsandbytes：
pip install llamafactory
# 或源码：git clone https://github.com/hiyouga/LLaMA-Factory && cd LLaMA-Factory && pip install -e .
pip install bitsandbytes
# 5) 可选加速/转换依赖：
pip install transformers accelerate peft sentencepiece protobuf
# 6) llama.cpp Windows 预编译包（CPU 版即可跑 GGUF；想在 GPU 上跑 server 就下 CUDA 版）
#    解压后确保 llama-quantize.exe 与 llama-server.exe 位于 .runtime\llm\llama-cpu\ 或加入 PATH
#    llama.cpp 源码用于 convert_hf_to_gguf.py：git clone https://github.com/ggml-org/llama.cpp .runtime\llm\llama.cpp
```

> 首次运行 `01_train.ps1` 会自动从 HuggingFace 下载 `Qwen/Qwen2.5-3B-Instruct`（约 6GB）。国内网络可先设 `$env:HF_ENDPOINT='https://hf-mirror.com'`，或手动 `huggingface-cli download Qwen/Qwen2.5-3B-Instruct --local-dir D:\models\Qwen2.5-3B-Instruct` 后把 `configs\qwen3b_qlora_4070.yaml` 与 `qwen3b_export.yaml` 里的 `model_name_or_path` 改成该本地路径。

---

## 4. 完整执行流程（在 4070 机器上按顺序）

所有脚本在项目任意目录执行均可（脚本内部自己定位路径），以下以 `ai-service/llm_finetune` 为例：

```powershell
cd D:\毕设A\newaiagent\-AI-Agent-\ai-service\llm_finetune

# 0) 环境自检：看 GPU、torch cuda、bitsandbytes、数据文件是否齐全
powershell -ExecutionPolicy Bypass -File scripts\00_check_env.ps1

# 1) 训练 QLoRA（约 20~40 分钟，显存约 5.5~6.5GB；日志 saves\train_4070.log）
powershell -ExecutionPolicy Bypass -File scripts\01_train.ps1

# 2) 合并 LoRA → 完整 HF 权重（CPU 导出，约 1~2 分钟；输出 models\aiops-qwen3b-merged\）
powershell -ExecutionPolicy Bypass -File scripts\02_export_merge.ps1

# 3) 转 GGUF F16（需要 llama.cpp 源码；约 2~3 分钟；输出 models\aiops-qwen3b-f16.gguf，约 6GB）
powershell -ExecutionPolicy Bypass -File scripts\03_convert_gguf.ps1 `
    -LlamaCppDir "D:\llama.cpp" -PythonExe "C:\Users\你\miniconda3\envs\llm\python.exe"

# 4) 量化 Q4_K_M（约 1~2 分钟；输出 models\aiops-qwen3b-q4_k_m.gguf，约 2GB）
powershell -ExecutionPolicy Bypass -File scripts\04_quantize_gguf.ps1 `
    -LlamaBinDir "D:\llama-b5000-bin-win-cpu-x64"

# 5) 启动 llama-server（:11434，等待 /health 就绪）
powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1
#    4070 机器若用 CUDA 版 llama-server（放在 .runtime\llm\llama-cpu\ 或 -LlamaBinDir 同目录）：
#    powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1 -NgL 99

# 6) 把 ai-service\.env 切到本地微调模型（自动备份原 .env → .env.bak_before_local 并重启 AI 8000）
powershell -ExecutionPolicy Bypass -File scripts\06_switch_env_local.ps1

# 7) 20 题评测（调用 /ai/ask，结果 .runtime\eval_gen_tuned3b.json，自动 score + report）
powershell -ExecutionPolicy Bypass -File scripts\08_eval_tuned3b.ps1

# 8) 恢复原 .env（如 DeepSeek）并重启 AI（演示前切回，或继续用本地模型展示）
powershell -ExecutionPolicy Bypass -File scripts\07_switch_env_back.ps1
```

> 前置提醒：`06/07/08` 会重启/调用 `:8000` 的 AI 服务和 MySQL。在 4070 机器上跑评测时，先把 `scripts\start-all.ps1` 所需依赖（MySQL 3307、Redis 6379、Neo4j 7687、后端 8080）启动好，或只启动 AI 服务（`06_switch_env_local.ps1` 会帮你重启 8000，但 `/ai/ask` 还需要 MySQL 与后端在线）。如果只把训练结果拿回原 CPU 机器做最终评测，直接把 `models\aiops-qwen3b-q4_k_m.gguf` 拷回原机器的同路径，然后运行 05 → 06 → 08 即可（原机器 CPU 推理约 50~70s/题，20 题约 15~25 分钟）。

### 训练超参说明（`configs/qwen3b_qlora_4070.yaml`）

| 项 | 值 | 说明 |
|---|---|---|
| 基座 | `Qwen/Qwen2.5-3B-Instruct` | 与旧版本地 3B 对比一致，只变微调 |
| 量化 | 4bit（bitsandbytes，QLoRA） | 8GB 显存可训练 |
| LoRA | rank 16 / alpha 32 / dropout 0.05 | 全部 7 个线性层（q,k,v,o,gate,up,down） |
| cutoff_len | 1024 | 覆盖生产最长提示（实测样本 <700 字） |
| batch / 梯度累积 | 1 / 8 | 等效 batch=8 |
| 学习率 / 轮数 | 1e-4 cosine，warmup 0.1，4 epochs | 297 条 train → 每 epoch 约 37 步，共约 150 步；逐 epoch 用 val 评估，`load_best_model_at_end` 取 eval_loss 最低 |
| bf16 | true | 4070 支持 bf16；若报错改 `fp16: true, bf16: false` |

**显存预期**：4bit 3B 权重约 2GB + LoRA 优化器/激活/梯度约 3~4GB，合计约 **5.5~6.5GB**（随 cutoff_len 与批次波动），8GB 显存有余量但不要同时开游戏/浏览器大模型。OOM 时按 `01_train.ps1` 末尾提示调低 `cutoff_len: 768`、`gradient_accumulation_steps: 16`、`lora_rank: 8`。

**关于 bitsandbytes 在 Windows 的坑**：如果 `01_train.ps1` 报 `bitsandbytes` 无法加载 4bit / `libbitsandbytes_cuda...dll` 缺失：
1. 确认装的是 `pip install bitsandbytes`（0.43+ 已带 Windows wheel）；仍失败则进 WSL2（Ubuntu）装 CUDA torch 后跑同一配置；
2. 应急方案：改用 `Qwen2.5-1.5B-Instruct`，把配置里 `quantization_bit` / `quantization_method` 两行删掉，`bf16: true` 直接 LoRA 也能在 8GB 上跑（数据、脚本不变）。

---

## 5. 环境切换与回退细节

- `06_switch_env_local.ps1` 修改 `ai-service/.env` 四项：
  - `LLM_API_KEY=sk-local-llama`（llama-server 不校验）
  - `LLM_BASE_URL=http://127.0.0.1:11434/v1`
  - `LLM_MODEL=aiops-qwen3b-local`
  - `LLM_TIMEOUT=300`（CPU 长生成留足超时）
- 首次运行会把原 `.env` 完整备份到 `ai-service/.env.bak_before_local`（重复运行不覆盖）；`07_switch_env_back.ps1` 恢复后删除该备份。
- 脚本重启 AI 服务的方式：结束 8000 端口进程 → 用 `.runtime\venv\Scripts\python.exe -m uvicorn app.main:app` 在 `ai-service` 下后台启动 → 轮询 `/health`。若你的部署方式不同（如 IDE 启动），可加 `-NoRestart` 只改 `.env`，手动重启。
- 验证切换成功的标志：`GET http://127.0.0.1:8000/health` 中 `llm` 字段为 `aiops-qwen3b-local @ http://127.0.0.1:11434/v1`（不是 `deepseek-chat`）。

---

## 6. 评测与实验记录

`scripts\08_eval_tuned3b.ps1` 依次调用（均已在 `scripts\eval_retrieval.py` 的固定 label 列表中接入 `tuned3b`）：
1. `eval_retrieval.py gen --label tuned3b` → `.runtime\eval_gen_tuned3b.json`（20 题：E01~E18 可答 + B01~B02 边界，每题记录 answer / 字数 / 引用数 / 耗时 / llmMode）
2. `eval_retrieval.py score` → 自动算要点 token 命中率、全要点题数、四段结构数、内联引用、边界拒答、平均耗时，写 `.runtime\eval_scores.json`
3. `eval_retrieval.py report` → 打印检索 + 生成汇总并保存 `.runtime\logs\eval_tuned3b_report.txt`

评测完成后，把以下实测数字填入 `docs/13-本地大模型LoRA调教实验.md` 的四列对比表（目前为“待实测”占位）：
- 训练日志里的最终 `train_loss` / 最优 `eval_loss`、显存峰值、训练耗时（看 `saves\train_4070.log` 首尾行）
- `eval_scores.json` 中 `tuned3b` 的 `factTokenHit`、`fullHitQuestions`、`avgSectionCount`、边界拒答、`avgElapsedMs`
- `eval_gen_tuned3b.json` 的 `avgCitations`（内联引用 [1] 出现率）与 `llmMode`

旧版基线（`docs/08`）：抽取式 63.0%、原版本地 3B 78.3%（14/18 全要点、49.93s/题、四段 4.0、内联引用 4/20、边界 1/2）、DeepSeek 100%（18/18、2.89s/题、边界 2/2）。微调目标：不显著增加耗时的前提下，把 3B 的要点命中率、全要点题数、内联引用率与边界拒答提到接近 DeepSeek。

---

## 7. 常见问题排查

| 现象 | 处理 |
|---|---|
| `01_train.ps1` OOM | `cutoff_len: 768`、`gradient_accumulation_steps: 16`、`lora_rank: 8`；关闭其他占显存程序 |
| bitsandbytes 报错 / 4bit 加载失败 | 升级 `pip install -U bitsandbytes`；仍失败转 WSL2 Ubuntu；或改 1.5B bf16 LoRA |
| 训练 loss 不降 / NaN | 确认数据 `dataset_info.json` 的 `system` 列生效（本仓库已配好）；降低 lr 到 5e-5 |
| `03_convert_gguf.ps1` 报缺依赖 | 在训练环境 Python 里 `pip install transformers torch sentencepiece protobuf`，`-PythonExe` 指向该 python |
| `04_quantize_gguf.ps1` 找不到量化器 | 下载 llama.cpp release（`llama-b*-bin-win-cpu-x64.zip` 或 `cuda`），解压到 `.runtime\llm\llama-cpu\` 或 `-LlamaBinDir` 指定目录 |
| `05_start_llama_server.ps1` 启动慢 | 首次加载 2GB GGUF 需 10~40 秒；看 `.runtime\logs\llama-server.err.log` |
| `06_switch_env_local.ps1` 后 AI `/health` 仍显示 deepseek | 旧进程没杀掉：任务管理器结束占用 8000 的 python，再重跑 06；或检查 `.env` 是否被别的脚本覆盖 |
| 问答超时 | 确认 `LLM_TIMEOUT=300`；确认 llama-server 端口 11434 在监听；CPU 推理每题 50~70s 属正常 |
| 想彻底放弃本地模型 | 跑 `scripts\07_switch_env_back.ps1`，或把 `ai-service\.env.bak_deepseek` 覆盖回 `.env` |

---

## 8. 交付清单对照（开题/论文可写）

已完成并且本机已实跑验证：
- `build_sft_dataset.py` 与 329 条实际数据集（`data/train.json`、`val.json`、`dataset_info.json`、`dataset_stats.json`、`preview.md`）
- 两份 LLaMA-Factory 配置（训练 / 导出）
- 9 个 PowerShell 脚本（自检 → 训练 → 合并 → GGUF → 量化 → 启动 → 切 env → 评测 → 切回），全部通过 PowerShell 语法解析校验
- `scripts/eval_retrieval.py` 已接入 `tuned3b` 对比列
- 本 README 与 `docs/13-本地大模型LoRA调教实验.md`（设计、数据、配置、步骤、占位结果表）

待 4070 机器执行后产出：
- `saves/qwen3b-aiops-qlora/` 训练适配器与 `train_4070.log` 实测 loss/显存/耗时
- `models/aiops-qwen3b-merged/`、`aiops-qwen3b-f16.gguf`、`aiops-qwen3b-q4_k_m.gguf`
- `eval_gen_tuned3b.json` / `eval_scores.json` 与四列对比表实测值