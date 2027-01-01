# 本地大模型自主调教（Qwen2.5-3B-Instruct QLoRA SFT）

本目录是毕设「自主调教本地大模型」实验的可执行资产：把运维知识库切片、故障知识图谱三元组、历史维修工单构造成 **ShareGPT 格式 SFT 数据集**，在 RTX 4070 Laptop（8GB 显存）上用 LLaMA-Factory 做 **4bit QLoRA** 微调，再合并导出 → GGUF F16 → Q4_K_M 量化 → llama-server 本地部署 → 切换 `ai-service/.env` → 用 `scripts/eval_retrieval.py` 做 20 题同口径评测。

> **2026-12-29 状态：已在 RTX 4070 Laptop（8GB）上端到端实跑完成**（训练 30 分 42 秒 / 152 步，无 OOM；合并 5896.9MB → F16 5892.1MB → Q4_K_M 1840.5MB；llama-server 本地部署成功；`tuned3b` 20/20 题成功，要点命中 45.6%、四段 4.0/4、正文内联引用 20/20、边界拒答 2/2、平均 32.37 s/题，详见 `docs/13` 第 6 节）。
> **2026-12-30 续训**：追加 164 条工厂开源数据 → 493 条（3 epochs / 168 步），双后端复评见 `docs/13` §10（边界拒答回归 0/2）。
> **2026-12-31 全本地化 + r3 拒答补训脚本**：`ai-service` 运行配置只连本机推理服务（`LLM_LOCAL_ONLY=true`，非本机地址直接拒绝并回退抽取式），云端 DeepSeek 仅保留为历史对比数据；新增 `build_refusal_samples.py`（493→558 条，追加 65 条拒答）与 r3 流程脚本 `14_train_refusal_r3.ps1` / `15_activate_r3_reeval.ps1`（**已在 RTX 4070 Laptop 上完成训练/导出/双后端复评，见 §11**）。
> **2027-01-02 v2 数据与评测升级（已生成资产，尚未用 data_v2 重训）**：新增 `build_qa_v2.py`（test 68 / dev 36 题，冻结 test）、`build_sft_dataset_v2.py`（`data_v2/` 1002 条，含 251 条 25% 抽检清单）与 `scripts/eval_v2.py`（要点级评分 + bootstrap CI + selftest）；完整说明见 §12 与 `docs/25-v2独立评测集与平衡SFT数据集说明.md`。

> 注意区分：`ai-service/finetune/` 与 `models/lora_adapter*.npz` 是 **Embedding 向量模型** 的 LoRA 适配器；本目录是 **生成式大模型 LLM** 的 SFT/QLoRA，两者不是同一件事。

---

## 1. 目录结构

```text
ai-service/llm_finetune/
├── README.md                         # 本操作手册
├── build_sft_dataset.py              # 数据集构造 v1（LLM 合成 / 规则构造 双模式，329 条）
├── build_refusal_samples.py          # r3 拒答补训数据：在 data/ 493 条上追加 65 条拒答 → data_r3/ 558 条
├── build_qa_v2.py                     # v2 独立评测集：test 68 题（冻结）+ dev 36 题 → eval/qa_test_v2.json / qa_dev_v2.json
├── build_sft_dataset_v2.py            # v2 平衡去模板化 SFT 数据构造：1002 条（train 902 / val 100）→ data_v2/
├── data/                             # v2 数据集 493 条（含工厂开源 164 条，随仓库提交）
├── data_r3/                          # r3 拒答补训数据集 558 条（train 504 / val 54）
├── data_v2/                          # 2027-01-02 v2 平衡数据集 1002 条 + 统计 + preview + 25% 抽检 CSV
├── eval/                             # 旧 20 题 .runtime 外的新评测资产：qa_test_v2.json（冻结）/ qa_dev_v2.json
├── configs/
│   ├── qwen3b_qlora_4070.yaml        # v1/v2 4bit QLoRA 训练配置（4070 Laptop 8GB）
│   ├── qwen3b_export.yaml            # v1/v2 LoRA 合并导出配置
│   ├── qwen3b_qlora_4070_r3.yaml     # r3 拒答补训配置（以 r2 合并权重为基座、2 epochs、lr 5e-5）
│   └── qwen3b_export_r3.yaml         # r3 合并导出配置
├── scripts/
│   ├── 00_check_env.ps1              # 环境自检（nvidia-smi / torch CUDA / bitsandbytes / 数据）
│   ├── 01_train.ps1                  # 训练 QLoRA
│   ├── 02_export_merge.ps1           # 合并 LoRA 导出完整 HF 模型
│   ├── 03_convert_gguf.ps1           # HF → GGUF F16
│   ├── 04_quantize_gguf.ps1          # GGUF F16 → Q4_K_M
│   ├── 05_start_llama_server.ps1     # 启动 llama-server（OpenAI 兼容 :11434）
│   ├── 06_switch_env_local.ps1       # 备份 .env 并切到本地微调模型，重启 AI 服务
│   ├── 07_switch_env_back.ps1        # 兼容别名：等价于 11（全本地化后不再恢复云端配置）
│   ├── 08_eval_tuned3b.ps1           # 20 题生成 + 自动评分 + 汇总（label=tuned3b）
│   ├── 09_start_ov_server.ps1        # 启动 OpenVINO OpenAI 兼容服务（:11435，见 docs/14）
│   ├── 10_switch_env_openvino.ps1    # 切 .env 到 OpenVINO 并重启 AI（备份 .env.bak_before_ov）
│   ├── 11_switch_env_llama.ps1       # 切回 llama.cpp 本地微调模型（:11434）并重启 AI
│   ├── 12_auto_select_backend.ps1    # 自动探测硬件选择后端（NVIDIA→llama.cpp / 仅 Intel→OpenVINO），已被 start-all 第 5 步接入；支持 -CheckOnly / -Backend / -SelfTest
│   ├── 13_reeval_both_backends.ps1   # 双后端 20 题复评（tuned3b → ov3b → 切回 llama → score/report）
│   ├── 14_train_refusal_r3.ps1       # r3 拒答补训全流程：数据→训练→合并→GGUF→量化→OpenVINO 导出
│   ├── 15_activate_r3_reeval.ps1     # r3 激活（归档 r2）→ 重启双后端 → 13 复评
│   └── ov_openai_server.py           # OpenVINO GenAI 的 OpenAI 兼容最小服务（/v1/chat/completions）
├── saves/                            # 训练 checkpoint / 日志（.gitignore，不提交）
└── models/                           # 合并模型 / GGUF / OpenVINO IR（.gitignore，不提交）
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

> **已废弃（2026-12-31 起）**：`--mode llm` 依赖云端 API，当前运行配置已全面本地化（`LLM_LOCAL_ONLY=true` 拒绝非本机地址），请用默认的 `--mode rule` 或 `build_refusal_samples.py`（r3）生成数据；`07_switch_env_back.ps1` 现在只是 `11_switch_env_llama.ps1` 的兼容别名。

---

## 3. 在 RTX 4070 Laptop 机器上的环境准备（2026-12-29 已实跑）

实测环境（已装好并留存于 `.runtime\llm-venv`，下次可直接复用）：
- GPU：RTX 4070 Laptop 8GB（8188MiB，驱动 596.36，CUDA 13.2）；Windows 11；Python 3.12.8。
- `.runtime\llm-venv`：`torch 2.8.0+cu128`（`cuda.is_available()=True`）、`torchvision 0.23.0+cu128`、`torchaudio 2.8.0+cu128`、`transformers 5.6.0`、`peft 0.18.1`、`trl 0.24.0`、`bitsandbytes 0.51.0`、`accelerate 1.11.0`、`datasets 4.0.0`、`llamafactory 0.9.5`、`sentencepiece 0.2.3`、`protobuf 7.37.1`、`gguf 0.19.0`。
- 基座模型：HuggingFace 直连报 `WinError 10061`，改用 ModelScope 下载到 `ai-service\llm_finetune\models\Qwen2.5-3B-Instruct\`（5.75GiB）；两份 YAML 的 `model_name_or_path` 已改为该本地路径。
- llama.cpp：源码 `.runtime\llm\llama.cpp`（用于 `convert_hf_to_gguf.py`）；CPU 可执行文件 `.runtime\llm\llama-cpu\`（`llama-server.exe` 1.2.0-dev build 13661，用于 `05_start_llama_server.ps1` 与 `04_quantize_gguf.ps1`）；CUDA 版 llama-server 尚未下载/构建。
- AI 服务 venv：`.runtime\venv`（由本机 Python 3.12 `--system-site-packages` 创建，复用系统 fastapi/sentence-transformers/pymilvus/neo4j 等；**已安装 `python-multipart 0.0.37`**，否则 `/ai/ask` 的 Form 路由报错）。
- 数据库：MySQL 8.0 运行在 3307（用户名为中文的机器须用 `C:\Users\Public\aiops-mysql-*` 纯 ASCII 联结，见 `scripts\start-all.ps1` 已修正）；已执行 `sql\migration_20261224_multi_tenant.sql`；`POST :8000/ai/kb/reindex` 恢复 37 切片。
- 训练前关闭占显存程序（本机实测《崩坏：星穹铁道》占约 7GB 显存，退出后训练才跑得动）。

如需从头装环境：
```powershell
# 1) 驱动：安装 NVIDIA 驱动，nvidia-smi 能看到 RTX 4070 Laptop 8GB
# 2) Python 3.10+（本机用 3.12.8）
# 3) PyTorch CUDA 12.8（本机实测版本，可按驱动改 cu121/cu124）：
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
# 4) LLaMA-Factory + bitsandbytes（本机实测 llamafactory 0.9.5 / bitsandbytes 0.51.0）：
pip install llamafactory bitsandbytes
# 5) 可选加速/转换依赖：
pip install transformers accelerate peft sentencepiece protobuf gguf
# 6) llama.cpp 源码与 Windows 预编译包：
#    git clone https://github.com/ggml-org/llama.cpp .runtime\llm\llama.cpp
#    解压 CPU release 到 .runtime\llm\llama-cpu\（含 llama-quantize.exe、llama-server.exe）
```

> 基座下载：本机用 ModelScope 下载 `Qwen/Qwen2.5-3B-Instruct` 到 `ai-service\llm_finetune\models\Qwen2.5-3B-Instruct`（训练 307.9 秒）；若用 HuggingFace 直连，国内可设 `$env:HF_ENDPOINT='https://hf-mirror.com'`，或提前 `huggingface-cli download` 后把两份 YAML 的 `model_name_or_path` 改成该本地路径。

---

## 4. 完整执行流程（2026-12-29 在 RTX 4070 Laptop 实跑路径与耗时）

所有脚本在项目任意目录执行均可（脚本内部自己定位路径），先让训练 venv 生效（`torch`/`llamafactory` 在里面），以下以本机 `E:\PythonProject5\-AI-Agent-` 为例：

```powershell
$Repo = 'E:\PythonProject5\-AI-Agent-'
$env:Path = "$Repo\.runtime\llm-venv\Scripts;$env:Path"
$env:PYTHONUTF8 = '1'; $env:PYTHONUNBUFFERED = '1'
cd "$Repo\ai-service\llm_finetune"

# 0) 环境自检：看 GPU、torch cuda、bitsandbytes、数据文件是否齐全（可选）
powershell -ExecutionPolicy Bypass -File scripts\00_check_env.ps1

# 1) 训练 QLoRA（实测 30 分 42 秒 / 152 步，显存约 6.9GB 增量；日志 saves\train_4070.log）
powershell -ExecutionPolicy Bypass -File scripts\01_train.ps1

# 2) 合并 LoRA → 完整 HF 权重（实测约 13 秒，5896.9MB；输出 models\aiops-qwen3b-merged\）
powershell -ExecutionPolicy Bypass -File scripts\02_export_merge.ps1

# 3) 转 GGUF F16（实测约 17 秒，5892.1MB；输出 models\aiops-qwen3b-f16.gguf）
powershell -ExecutionPolicy Bypass -File scripts\03_convert_gguf.ps1 `
    -LlamaCppDir "$Repo\.runtime\llm\llama.cpp" `
    -PythonExe "$Repo\.runtime\llm-venv\Scripts\python.exe"

# 4) 量化 Q4_K_M（实测 31.24 秒，1840.5MB；输出 models\aiops-qwen3b-q4_k_m.gguf）
powershell -ExecutionPolicy Bypass -File scripts\04_quantize_gguf.ps1

# 5) 启动 llama-server（:11434，实测约 2.1 秒加载完成；CPU 8 线程 -t 8 -c 4096 -ngl 0）
powershell -ExecutionPolicy Bypass -File scripts\05_start_llama_server.ps1
#    若以后下载/构建 CUDA 版 llama-server 并放到 .runtime\llm\llama-cpu\，可试 -NgL 99（尚未实测）

# 6) 启动本地 llama 后把 ai-service\.env 指向本地微调模型并重启 AI 8000（06 切模型名/地址；若已是全本地默认配置可只重启）
powershell -ExecutionPolicy Bypass -File scripts\06_switch_env_local.ps1

# 7) 20 题评测（实测 10 分 30 秒；调用 /ai/ask，结果 .runtime\eval_gen_tuned3b.json，自动 score + report）
powershell -ExecutionPolicy Bypass -File scripts\08_eval_tuned3b.ps1

# 8) 确认仍在本地模型（全本地化后 07 等价于切回 llama 本地配置，不再恢复云端）
powershell -ExecutionPolicy Bypass -File scripts\07_switch_env_back.ps1
```

> 前置提醒：`06/07/08` 会重启/调用 `:8000` 的 AI 服务和 MySQL。实测时先保证 MySQL 3307 已启动、`sql\migration_20261224_multi_tenant.sql` 已执行、Milvus 索引已有 37 切片（`/ai/kb/reindex`）；`scripts\start-all.ps1` 已改为使用 `C:\Users\Public\aiops-mysql-*` ASCII 路径，可一键拉起 MySQL/Redis/Neo4j/后端/前端。`05` 脚本会留一个 PowerShell 后台任务句柄（因 llama-server 子进程仍在跑），属正常，不要强杀；`06` 同理。

### 训练超参说明（`configs/qwen3b_qlora_4070.yaml`）

| 项 | 值 | 说明 |
|---|---|---|
| 基座 | `models/Qwen2.5-3B-Instruct`（本地权重） | 与旧版本地 3B 对比一致，只变微调 |
| 量化 | 4bit（bitsandbytes，QLoRA） | 8GB 显存可训练，实测通过 |
| LoRA | rank 16 / alpha 32 / dropout 0.05 | 全部 7 个线性层（q,k,v,o,gate,up,down）；可训练参数 29,933,568（0.9607%） |
| cutoff_len | 1024 | 实测训练样本最长 914、验证 917 tokens，全部覆盖 |
| batch / 梯度累积 | 1 / 8 | 等效 batch=8；297 条 → 38 步/epoch，4 epochs 共 152 步 |
| 学习率 / 轮数 | 1e-4 cosine，warmup 0.1，4 epochs | 实测 `train_runtime` 1826.95s（30 分 42 秒，平均约 12.0 s/步）；逐 epoch 用 val 评估，`load_best_model_at_end` 取 eval_loss 最低（epoch 4 `checkpoint-152`，eval_loss 0.001475） |
| bf16 | true | 4070 支持 bf16，实测无报错 |

**显存实测**：`nvidia-smi` 训练期总占用 7910~7926MiB / 8188MiB（含桌面约 1.0GB，训练进程增量约 6.9GB）；比早期预估的 5.5~6.5GB 略高，8GB 卡需关闭游戏/其他占显存程序。OOM 时按 `01_train.ps1` 末尾提示调低 `cutoff_len: 768`、`gradient_accumulation_steps: 16`、`lora_rank: 8`。

**关于 bitsandbytes 在 Windows 的坑**：如果 `01_train.ps1` 报 `bitsandbytes` 无法加载 4bit / `libbitsandbytes_cuda...dll` 缺失：
1. 确认装的是 `pip install bitsandbytes`（0.43+ 已带 Windows wheel）；仍失败则进 WSL2（Ubuntu）装 CUDA torch 后跑同一配置；
2. 应急方案：改用 `Qwen2.5-1.5B-Instruct`，把配置里 `quantization_bit` / `quantization_method` 两行删掉，`bf16: true` 直接 LoRA 也能在 8GB 上跑（数据、脚本不变）。

---

## 5. 环境切换与回退细节

- `06_switch_env_local.ps1` 修改 `ai-service/.env` 四项（`LLM_LOCAL_ONLY=true` 保持为 true，仅允许本机 127.0.0.1 / localhost / ::1）：
  - `LLM_API_KEY=sk-local-llama`（llama-server 不校验）
  - `LLM_BASE_URL=http://127.0.0.1:11434/v1`
  - `LLM_MODEL=aiops-qwen3b-local`
  - `LLM_TIMEOUT=300`（CPU 长生成留足超时）
- 全本地化（2026-12-31 起）：初始的云端 `.env` 备份（`.env.bak_before_local`，含 DeepSeek Key）已删除；`07_switch_env_back.ps1` 改为兼容别名，直接转调 `11_switch_env_llama.ps1` 切回本地 llama。`app/llm.py` 对非本机 LLM 地址直接拒绝并回退抽取式。
- 脚本重启 AI 服务的方式：结束 8000 端口进程 → 用 `.runtime\venv\Scripts\python.exe -m uvicorn app.main:app` 在 `ai-service` 下后台启动 → 轮询 `/health`。若你的部署方式不同（如 IDE 启动），可加 `-NoRestart` 只改 `.env`，手动重启。
- 验证切换成功的标志：`GET http://127.0.0.1:8000/health` 中 `llm` 字段为本机 `127.0.0.1:11434`（llama.cpp）或 `127.0.0.1:11435`（OpenVINO）的 `llm:...`，且 `.env` 中 `LLM_LOCAL_ONLY=true`。

---

## 6. 评测与实验记录

`scripts\08_eval_tuned3b.ps1` 依次调用（均已在 `scripts\eval_retrieval.py` 的固定 label 列表中接入 `tuned3b`）：
1. `eval_retrieval.py gen --label tuned3b` → `.runtime\eval_gen_tuned3b.json`（20 题：E01~E18 可答 + B01~B02 边界，每题记录 answer / 字数 / 引用数 / 耗时 / llmMode）
2. `eval_retrieval.py score` → 自动算要点 token 命中率、全要点题数、四段结构数、内联引用、边界拒答、平均耗时，写 `.runtime\eval_scores.json`
3. `eval_retrieval.py report` → 打印检索 + 生成汇总并保存 `.runtime\logs\eval_tuned3b_report.txt`

评测已完成（2026-12-29，`.runtime\eval_gen_tuned3b.json` / `.runtime\eval_scores.json` / `.runtime\logs\eval_tuned3b_report.txt`），结果已回填 `docs/13` 第 6 节：
- 训练：`train_loss` 平均 0.1815、各 epoch `eval_loss` 0.06208 → 0.002831 → 0.001486 → 0.001475，最优 `checkpoint-152`；训练耗时 30 分 42 秒，显存增量约 6.9GB。
- `tuned3b`：`factTokenHit=45.6%`（7/18 全要点）、`avgSectionCount=4.0`、正文内联引用 20/20（平均 7.85 处）、边界拒答 2/2、`avgElapsedMs=32371.3`、平均字数 300.2、20/20 成功。
- 旧版基线（`docs/08`）：抽取式 63.0%（6/18、0.59s/题、内联 20/20）；原版本地 3B 78.3%（14/18 全要点、49.93s/题、四段 4.0、内联引用 4/20、边界 1/2、平均 564.1 字）；DeepSeek 100%（18/18、2.89s/题、四段 4.0、内联 20/20、边界 2/2）。
- **如实结论**：微调版把四段格式、正文内联 `[1]` 与边界拒答学到了（4.0 / 20/20 / 2/2，均优于原版 3B），但事实要点命中率从 78.3% 降到 45.6%，原因判断是规则数据答案短且模板化（train 平均 226.8 字）、4 epochs 过拟合模板；改进方向：`--mode llm` 生成更详细多样的答案重训、降低轮数/rank 防过拟合、同机重跑原版 3B 对照、事实问答保留 DeepSeek/抽取式兜底。详见 `docs/13` 6.3。

---

## 7. 常见问题排查

| 现象 | 处理 |
|---|---|
| `01_train.ps1` 报 `Some keys are not used by the HfArgumentParser: ['val_dataset']` | LLaMA-Factory 0.9.5 不识别 `val_dataset`，把配置里改成 `eval_dataset: aiops_val`（已修正）；`dataset_info.json` 的 `aiops_val` 会映射到 `data/val.json` |
| `datasets`/pyarrow 报 `ArrowInvalid: Column(/meta/sourceId) changed from number to string` | JSONL 中 `meta` 字段必须全部同类型；本仓库已把 `train.json`/`val.json` 的 `meta` 全转字符串，`build_sft_dataset.py` 的 `to_record` 也已 `str(...)` 修正 |
| 下载 Qwen 报 `WinError 10061` 或很慢 | HuggingFace 直连被拒；用 ModelScope 下载到 `ai-service\llm_finetune\models\Qwen2.5-3B-Instruct`，两份 YAML 的 `model_name_or_path` 改本地路径（本机已改好） |
| `01_train.ps1` OOM / 启动即爆显存 | 关闭游戏（本机《崩坏：星穹铁道》占约 7GB 显存）与浏览器大模型；仍 OOM 调低 `cutoff_len: 768`、`gradient_accumulation_steps: 16`、`lora_rank: 8` |
| bitsandbytes 报错 / 4bit 加载失败 | 实测 0.51.0 在 Windows 11 + 4070 可用；若其他机器失败升级 `pip install -U bitsandbytes` 或转 WSL2 Ubuntu/1.5B bf16 LoRA |
| 训练 loss 不降 / NaN | 确认数据 `dataset_info.json` 的 `system` 列生效（本仓库已配好）；降低 lr 到 5e-5 |
| `03_convert_gguf.ps1` 报缺依赖 | 在训练环境 Python 里 `pip install transformers torch sentencepiece protobuf gguf`，`-PythonExe` 指向 `.runtime\llm-venv\Scripts\python.exe` |
| `04_quantize_gguf.ps1` 找不到量化器 | 下载 llama.cpp release 解压到 `.runtime\llm\llama-cpu\`，或 `-LlamaBinDir` 指定；本机用 CPU 版 1.2.0-dev build 13661 |
| `05_start_llama_server.ps1` 启动慢 | 实测约 2.1 秒加载 1.84GB GGUF；若异常看 `.runtime\logs\llama-server.err.log` 与 11434 是否被占 |
| `06_switch_env_local.ps1` 后 AI 起不来 / `/ai/ask` 报 `Form data requires "python-multipart"` | 在 AI 服务 venv 中 `pip install python-multipart`（`.runtime\venv` 已装 0.0.37，`requirements.txt` 已补）；确认 `.runtime\venv\Scripts\python.exe` 存在 |
| `/ai/kb/reindex` 或 `/ai/ask` 报 `Unknown column 'tenant_id'` | 本地 MySQL 未执行多租户迁移：备份后执行 `sql\migration_20261224_multi_tenant.sql`（本机已执行），再 `POST /ai/kb/reindex`（实测恢复 8 文档 / 37 切片） |
| MySQL 3307 在中文用户名 Windows 上启动失败 | `my.ini` 的 ASCII 路径把中文用户名写成 `??`；用 `C:\Users\Public\aiops-mysql-*` 纯 ASCII 联结（`start-all.ps1` 已修正） |
| 训练/评测时显存被占但 GPU 空闲内存很小 | `nvidia-smi` 看进程，关闭游戏/桌面占用；训练前空闲应 >7GB |
| `06_switch_env_local.ps1` 后 AI `/health` 仍是旧模型 | 旧进程没杀掉：结束占用 8000 的 python，再重跑 06/11；或检查 `.env` 的 `LLM_*` 是否被覆盖（`LLM_LOCAL_ONLY=true` 时非本机地址会回退 `extractive-fallback`） |
| 问答超时 | 确认 `LLM_TIMEOUT=300`；确认 llama-server 端口 11434 在监听；本机 CPU 8 线程实测平均 32.4s/题（20 题 10 分 30 秒） |
| 想要无模型兜底 | 停掉 llama-server（或让 `.env` 的 `LLM_BASE_URL` 指向无法连接的本机端口），AI 服务自动回退 `extractive-fallback` 抽取式生成；不再提供切云端入口 |

---

## 8. 交付清单对照（开题/论文可写）

已完成并在 RTX 4070 Laptop 实跑验证（2026-12-29）：
- `build_sft_dataset.py` 与 329 条实际数据集（`data/train.json`、`val.json`、`dataset_info.json`、`dataset_stats.json`、`preview.md`）
- 两份 LLaMA-Factory 配置（训练 / 导出；已改本地基座路径与 `eval_dataset`）
- 13 个 PowerShell 脚本（`00~12`：自检 → 训练 → 合并 → GGUF → 量化 → 启动 → 切 env → 评测 → 切回 → OpenVINO → 自动选择后端；另有 `13` 双后端复评与 `14/15` r3 拒答补训，最新清单见 §1 与 §11）
- `scripts/eval_retrieval.py` 已接入 `tuned3b` 对比列
- 训练产物 `saves/qwen3b-aiops-qlora/`（adapter、checkpoint-114/152、`train_4070.log`、`train_results.json`、`eval_results.json`、`trainer_state.json`、loss 曲线图）
- 导出产物 `models/aiops-qwen3b-merged/`（5896.9MB）、`aiops-qwen3b-f16.gguf`（5892.1MB）、`aiops-qwen3b-q4_k_m.gguf`（1840.5MB）
- 评测产物 `.runtime/eval_gen_tuned3b.json`、`.runtime/eval_scores.json`（含 `tuned3b`）、`.runtime/logs/eval_tuned3b_report.txt`
- 本 README 与 `docs/13-本地大模型LoRA调教实验.md`（设计、数据、配置、步骤、第 6 节实测结果与 6.3 原因分析）

尚未完成/受条件限制：
- `llama-server` 的 CUDA/GPU 版构建与 `-NgL 99` 实测（当前为 CPU 8 线程 `-ngl 0`）
- 在 4070 同机同参数重跑原版 3B 公平耗时对照
- `--mode llm` 高质量 SFT 数据合成（旧版 DeepSeek API 402 余额不足；运行配置已全面本地化，不再使用云端 API 合成）与据此重训提升事实召回
- OpenVINO iGPU 完整 20 题评测（仅冒烟，输出重复退化未采用）、OpenVINO 20 线程重评（仅短问答冒烟）
- 小程序开发者工具真机/模拟器运行（与本实验无关的遗留项）

---

## 9. OpenVINO 端侧推理后端（2026-12-29 加装，详见 `docs/14-OpenVINO端侧推理后端实测.md`）

同一份合并权重 `models/aiops-qwen3b-merged` 可再导出 OpenVINO int4 模型，走 `CPU`（i9-13900H，8 线程）推理；RTX 4070 不参与 OpenVINO，本机无 Intel NPU。

- 环境：`.runtime\ov-venv`（`openvino 2026.5.1`、`openvino-genai 2026.5.1.0`、`openvino-tokenizers 2026.5.1.0`、`optimum-intel 2.4.1`、`nncf 3.5.0`，用 `.pth` 复用 `.runtime\llm-venv` 的 torch 2.8.0+cu128 / transformers 5.6.0）。
- 导出：`optimum-cli export openvino -m models/aiops-qwen3b-merged --trust-remote-code --task text-generation-with-past --weight-format int4 --group-size 128 --ratio 1.0 models/aiops-qwen3b-ov-int4` → 1694.4MB（252/254 层 int4_asym，1 层 int8_asym）。
- 启动/切换：`09_start_ov_server.ps1`（:11435）→ `10_switch_env_openvino.ps1`（重启 AI，备份 `.env.bak_before_ov`）；切回 llama.cpp 用 `11_switch_env_llama.ps1`。
- 20 题 `ov3b` 实测（`eval_retrieval.py` 已加入 `ov3b` label）：要点命中 **65.2%（10/18 全要点）**、四段 3.85/4、正文内联引用 20/20（均 6.55 处）、边界拒答 1/2、平均 **44.64 s/题**、平均 340.1 字、20/20 成功；产物 `.runtime/eval_gen_ov3b.json`、`eval_scores.json`（含 `ov3b`）、`.runtime/logs/eval_ov3b_report.txt`。
- 如实结论：相比 `tuned3b` GGUF（45.6%、7/18、4.0、20/20、2/2、32.37 s/题），`ov3b` 事实要点更高、引用/结构基本保持，但边界拒答 1/2、平均耗时更长；iGPU（Iris Xe）冒烟输出重复退化，未用于正式评测。
- 另修复 `/ai/ask/stream`：设备行含 `datetime` 时 SSE `json.dumps` 报不可序列化的既有 Bug（`app/main.py` 的 `sse()` 加 `default=str`）。

---

## 10. 按硬件自动选择本地推理后端（2026-12-29 新增）

`12_auto_select_backend.ps1` 已接入根目录 `scripts\start-all.ps1` 第 5 步：启动时自动探测 CPU/GPU 硬件并选择/启动对应后端、维护 `.env`、必要时重启 AI 服务（`stop-all.ps1` 已加入 11435 端口）。

规则（同时有 Intel 与 NVIDIA 时 NVIDIA 优先）：

| 硬件条件 | 选择后端 | 端口 / 模型 |
|---|---|---|
| 有 NVIDIA GPU | llama.cpp / Qwen（**CUDA GPU**） | `:11434`，优先 `.runtime\llm\llama-cuda\llama-server.exe`（`-ngl 99`）；CUDA 版不可用时回退 `llama-cpu` 并提示 |
| 无 NVIDIA、有 Intel CPU 或显卡 | OpenVINO | `:11435`，`models\aiops-qwen3b-ov-int4`（缺失则回退 llama.cpp） |
| 两者都无 | llama.cpp CPU 兜底 | `:11434`，`.runtime\llm\llama-cpu\llama-server.exe`（`-ngl 0`） |

> CUDA 版部署（2027-01-02 补齐）：官方 `llama-b13885-bin-win-cuda-12.4-x64.zip` 解压到 `.runtime\llm\llama-cuda\`，并从 `.runtime\llm-venv\Lib\site-packages\torch\lib` 复制 `cudart64_12.dll` / `cublas64_12.dll` / `cublasLt64_12.dll` 到同目录；`llama-server.exe --list-devices` 列出 `CUDA0: NVIDIA GeForce RTX 4070 Laptop GPU` 即就绪。`05_start_llama_server.ps1` 默认 `-Device auto`：检测到可用 CUDA 版自动 `-ngl 99`，否则回退 CPU `-ngl 0`。

常用命令（项目根目录执行，脚本位于 `ai-service\llm_finetune\scripts\`）：

```powershell
$s = 'ai-service\llm_finetune\scripts\12_auto_select_backend.ps1'
# 只探测不启动，显示硬件/判定依据并输出 JSON
powershell -ExecutionPolicy Bypass -File $s -CheckOnly
# 自动选择并应用（重复运行幂等：AI 已在目标后端时不重启）
powershell -ExecutionPolicy Bypass -File $s
# 强制切换（对比演示 OpenVINO 用）
powershell -ExecutionPolicy Bypass -File $s -Backend openvino
powershell -ExecutionPolicy Bypass -File $s -Backend llama
# 规则自测（4 条硬件组合 + 手动指定，不依赖真实硬件）
powershell -ExecutionPolicy Bypass -File $s -SelfTest
```

验证记录（2026-12-29，本机 Intel i9-13900H + RTX 4070 Laptop）：
- `-SelfTest` 4 条组合 + 手动 `openvino` 全部 PASS；
- 自动探测本机同时有 Intel+NVIDIA → 选择 `llama`，两次连续运行第二次提示「AI 服务已在 llama 后端上，无需重启」；
- 强制 `-Backend openvino` 成功切到 `aiops-qwen3b-ov-int4@:11435`，再自动运行无参数成功切回 `aiops-qwen3b-local@:11434`；
- PowerShell 语法检查 0 错误，文件以 UTF-8 BOM 保存（Windows PowerShell 5.1 中文兼容）。

2027-01-02 补齐 CUDA GPU 实测（本机 Intel i9-13900H + RTX 4070 Laptop）：
- `-CheckOnly` 输出 `llamaGpu=true`、`llamaCudaReady=true`、`llamaExe=...\.runtime\llm\llama-cuda\llama-server.exe`；
- 停掉旧 CPU 版后由 `05_start_llama_server.ps1 -Device cuda -NgL 99` 启动，`nvidia-smi --query-compute-apps` 可见 `llama-server.exe`（PID 41356），显存占用由约 1.5GB 升至 3.87GB；
- 同一问题 64 tokens：CPU 版热身后 3.87s → CUDA 版 0.95~1.09s；流式 32 tokens 0.49s；AI `/ai/ask` 5.96s、`/ai/ask/stream` 153 个 SSE 事件 3.95s，`mode=llm:aiops-qwen3b-local@http://127.0.0.1:11434/v1`；
- `12_auto_select_backend.ps1` 再次运行提示「AI 服务已在 llama 后端上，无需重启」，幂等。

---

## 11. 拒答补训 r3 与全本地化（2026-12-31 已在 RTX 4070 Laptop 8GB 实跑完成）

针对 `docs/13` §10.3 的「边界拒答回归」（12-30 续训后 tuned3b 0/2、ov3b 0/2），补齐并执行了 r3 流程（本机即 RTX 4070 Laptop 8GB，CUDA 可用；训练前需临时停 11434/11435 释放约 1.4GB 显存与约 10GB 内存，配置已加 `optim: paged_adamw_8bit`）：

```powershell
cd E:\PythonProject5\-AI-Agent-\ai-service\llm_finetune
# 1) 数据→训练→合并→GGUF F16→Q4_K_M→OpenVINO int4（不覆盖线上 r2 权重）
powershell -ExecutionPolicy Bypass -File scripts\14_train_refusal_r3.ps1
# 2) 归档 r2 线上权重（models\archive_r2_<时间戳>）→ 激活 r3 → 重启 11434/11435 → 13 复评
powershell -ExecutionPolicy Bypass -File scripts\15_activate_r3_reeval.ps1
```

- **数据**（`build_refusal_samples.py`，纯本地规则、seed 42）：493 → **558 条**（train 504 / val 54），新增 **65 条拒答**（设备/台账/采购/维保属性类 52、公司级统计 4、域外问题 9）；含 4 种拒答答案模板、部分样本带 2 条知识片段（贴近生产多片段上下文），与 20 题评测集 Jaccard ≥0.65 的样本 0 条（防泄漏），与既有样本重复剔除 2 条。产物 `data_r3/`（`train.json`、`val.json`、`dataset_info.json`、`dataset_stats.json`、`refusal_samples.json`、`refusal_preview.md`），原 `data/` 不动。
- **训练**（`configs/qwen3b_qlora_4070_r3.yaml`）：以 r2 合并权重 `models/aiops-qwen3b-merged` 为基座重新训练 LoRA（rank 16，2 epochs，lr 5e-5，cutoff_len 800，4bit QLoRA），输出 `saves/qwen3b-aiops-qlora-r3/`；导出 `configs/qwen3b_export_r3.yaml` → `models/aiops-qwen3b-merged-r3` → `aiops-qwen3b-f16-r3.gguf` → `aiops-qwen3b-q4_k_m-r3.gguf` → `aiops-qwen3b-ov-int4-r3/`。
- **激活与复评**（`15_activate_r3_reeval.ps1`）：先停 11434/11435 再归档 r2 线上权重（`models\archive_r2_<时间戳>\` + `manifest.json`），复制 r3 为线上文件名，启动 llama（8 线程）与 OpenVINO（8 线程），再调用 `13_reeval_both_backends.ps1` 得到 tuned3b/ov3b 结果；回退时把归档目录里的 `aiops-qwen3b-q4_k_m.gguf` 与 `aiops-qwen3b-ov-int4` 移回 `models\` 并重启两个服务即可。**实跑修正**：14 脚本原 `(Join-Path $convertPy)` 缺 ChildPath 已修；15 脚本同步调用 `powershell.exe -File 05/09` 在 pwsh 管道下会挂起，已改为 detached `Start-Process` + 轮询 `/health`。
- **实跑结果（2026-12-31）**：数据 558 条；训练 2 epochs / 126 步 / **4022.2 s（67.0 分钟）**，train_loss 0.08777，eval_loss 0.05443→**0.03083**（best checkpoint-126）；合并 5896.9MB → F16 5892.1MB → Q4_K_M 1840.5MB → OV int4 1694.4MB；r2 归档 `models\archive_r2_20261230_2344`。20 题双后端：**tuned3b r3** 要点 45.6%（7/18）、四段 4.0/4、内联 20/20（4.65）、边界关键词 **1/2**、35.96s、255 字；**ov3b r3** 要点 **69.6%（11/18）**、四段 3.7/4、内联 20/20（4.65）、边界 **1/2**、134.95s、884 字（均 20/20 成功）。如实结论：拒答由 0/2 升到 1/2（B02 明确、B01 llama 软拒答/OV 未声明）；OV 事实要点 +4 题全要点，但 llama 9/18→7/18 回退、OV 耗时与字数上升；详见 `docs/13` §10.6、`docs/14` §7。
- **全本地化**：`ai-service/.env` 与 `.env.example` 默认均为本机 llama（`127.0.0.1:11434/v1`），新增 `LLM_LOCAL_ONLY=true`——`app/llm.py` 检测到非本机地址（127.0.0.1 / localhost / ::1 之外）会拒绝并回退 `extractive-fallback`；含云端 Key 的旧备份 `.env.bak_before_local` 已删除；`07_switch_env_back.ps1` 改为兼容别名（等价 11）。

---

## 12. v2 独立评测集、平衡 SFT 数据集与评分升级（2027-01-02 已生成，待重训）

详细说明与局限见 `docs/25-v2独立评测集与平衡SFT数据集说明.md`；`docs/13` §11 有摘要。要点：

- **QA**：`eval/qa_test_v2.json` = 68 题（answer 56 / partial 4 / reject 8；13 个抗过度拒答探针，`frozen: true`），`eval/qa_dev_v2.json` = 36 题（28 / 2 / 6，非冻结）。每题带 `gold_doc_ids`、`gold_points`（`id/desc/mode/terms`）、`required_sections`、`citation_required`、`expected_behavior`、`challenge`、`min_point_ratio`。
- **SFT**：`data_v2/` 共 **1002 条**（train 902 / val 100），`fault_diag` 395 + `manual_fact` 85 + `maintenance` 27 + `case_reuse` 84 + `work_order` 80 + `multi_hop` 67 + `boundary` 71 + 外部 193（CFDK 90 / FSIQ 63 / AI4I 40）。粗粒度配比：事实/故障 50.6%、案例/工单 16.4%、多跳 6.7%、边界/部分 7.1%、外部 19.3%；答案去重率 94.3%；与 124 道评测题最大相似度 0.5476（阈值 0.55）；`audit_sample_25pct.csv` 251 条待人工抽检。
- **评分**：`scripts/eval_v2.py gen/score/selftest`，支持数字/备件号边界、逐要点覆盖、四段顺序、行内引用、标准文档命中、过度拒答探针、bootstrap 95% CI；自测 `ALL PASS`。当前 r3 权重跑 dev 36 题基线：strict 16.67%（6/36，95% CI 5.56%~30.56%）、behavior 19.44%、覆盖均值 0.3889（`.runtime/eval_v2_gen_dev_tuned3b_r3.json` / `eval_v2_score_dev_tuned3b_r3.json/.md`）。正式 test 集留待用 `data_v2/` 重训并部署后一次性运行。