# 14 OpenVINO 端侧推理后端实测（CPU / iGPU）

> 日期：2026-12-29；机器：RTX 4070 Laptop 8GB + Intel i9-13900H（14 核 20 线程）+ Intel Iris Xe 核显，31.6GB 内存，Windows 11。
> 结论先行：OpenVINO **已在本机加装成功并接入 `ai-service`**，作为 llama.cpp 之外的可选推理后端；用合并后的微调权重导出 int4 模型（1694.4MB），本机 OpenVINO `CPU` 后端完成 20 题评测：**要点 token 命中率 65.2%（10/18 全要点）、四段结构 3.85/4、正文内联引用 20/20（平均 6.55 处）、边界拒答 1/2、平均 44.64 s/题、20/20 成功**。相较 `tuned3b` GGUF（45.6%、7/18、4.0、20/20、2/2、32.37 s/题），事实要点命中更高，但边界拒答和四段格式略弱、平均耗时更长；OpenVINO 不使用 RTX 4070，且本机无 Intel NPU。

---

## 1. 环境与产物

| 项 | 实测值 |
|---|---|
| 独立虚拟环境 | `.runtime\ov-venv`（Python 3.12.8，基于 `D:\program files\python\python.exe` 创建） |
| 安装的包 | `openvino 2026.5.1`、`openvino-genai 2026.5.1.0`、`openvino-tokenizers 2026.5.1.0`、`optimum-intel 2.4.1`、`optimum 2.3.1`、`nncf 3.5.0`（通过 `.pth` 复用 `.runtime\llm-venv` 的 `torch 2.8.0+cu128` / `transformers 5.6.0`，避免重复安装 3.3GB torch） |
| 源模型 | `ai-service\llm_finetune\models\aiops-qwen3b-merged`（QLoRA 合并后的 Qwen2.5-3B-Instruct 权重，见 `docs/13`） |
| 导出命令 | `optimum-cli export openvino --model <merged> --trust-remote-code --task text-generation-with-past --weight-format int4 --group-size 128 --ratio 1.0 <out>` |
| 量化统计 | 252/254 层为 `int4_asym, group size 128`（90% 参数），1 层为 `int8_asym, per-channel`（10% 参数），1 层 float |
| OpenVINO 模型 | `ai-service\llm_finetune\models\aiops-qwen3b-ov-int4\`（`openvino_model.bin` 1672.61MB + tokenizer/detokenizer 等，**总计 1694.4MB**） |
| 推理接口 | `scripts\ov_openai_server.py`（OpenAI 兼容最小服务）监听 `http://127.0.0.1:11435/v1`；支持 `/health`、`/v1/models`、`/v1/chat/completions`（非流式 + SSE 流式） |
| 加载耗时 | CPU 8 线程加载约 **2.67 s**；iGPU 加载约 **19.08 s** |
| 默认设备 | 采用 `CPU`（`-t 8` / `INFERENCE_NUM_THREADS=8`、`NUM_STREAMS=1`）；`GPU`（Iris Xe）冒烟输出出现重复退化，未用于 20 题评测 |

> 导出日志：`.runtime\logs\ov_export.log`；服务日志：`.runtime\logs\ov-server.out.log` / `ov-server.err.log`。

---

## 2. 后端切换与系统集成

新增脚本（均位于 `ai-service\llm_finetune\scripts\`，已通过 PowerShell 语法检查并经 UTF-8 BOM 保存）：

| 脚本 | 作用 |
|---|---|
| `09_start_ov_server.ps1` | 启动 OpenVINO OpenAI 兼容服务（默认 model=`models\aiops-qwen3b-ov-int4`，CPU 8 线程，端口 11435），等待 `/health` |
| `10_switch_env_openvino.ps1` | 备份 `.env` → `.env.bak_before_ov`，写入 `LLM_BASE_URL=http://127.0.0.1:11435/v1`、`LLM_MODEL=aiops-qwen3b-ov-int4`、`LLM_API_KEY=sk-local-openvino`、`LLM_TIMEOUT=300`，重启 AI 8000 |
| `11_switch_env_llama.ps1` | 把 `.env` 切回 llama.cpp（`aiops-qwen3b-local@:11434/v1`）；全本地化配置（`LLM_LOCAL_ONLY=true`），不再涉及云端备份 |
| `12_auto_select_backend.ps1` | 自动探测硬件选择后端：NVIDIA GPU → llama.cpp（:11434）、仅 Intel → OpenVINO（:11435）、都无 → llama.cpp；两者都有时 NVIDIA 优先；缺失模型时回退。支持 `-CheckOnly` / `-Backend openvino\|llama` / `-SelfTest`；已接入根目录 `scripts\start-all.ps1` 第 5 步，`stop-all.ps1` 已加入 11435 |

当前状态（2026-12-29 加入自动选择后）：
- 本机同时有 Intel i9-13900H 与 NVIDIA RTX 4070 Laptop，按自动规则 NVIDIA 优先，`.env` 当前指向 **llama.cpp**：`GET :8000/health` 返回 `status=ok`、`chunks=37`、`llm=llm:aiops-qwen3b-local@http://127.0.0.1:11434/v1`。
- OpenVINO 服务（`:11435`）与 llama-server（`:11434`）均保持运行；对比演示或仅 Intel 机器用 `-Backend openvino` / `10_switch_env_openvino.ps1` 切换。
- 自动选择脚本验证：`-SelfTest` 4 条硬件组合 + 手动 openvino 全 PASS；本机自动选 llama、重复运行幂等不重启；`-Backend openvino` 切到 OpenVINO 后再次自动运行成功切回 llama。
- `.env.bak_before_ov` 保存切 OV 前 llama.cpp 本地配置。最初含云端 Key 的 `.env.bak_before_local` 已在 2026-12-31 全本地化时删除；`07_switch_env_back.ps1` 改为兼容别名（等价 `11_switch_env_llama.ps1`），运行期只允许本机 LLM 地址（`LLM_LOCAL_ONLY=true`，见 `docs/13` §10.5）。
- 实测 `POST /ai/ask`、`POST /ai/ask/stream` 均成功（流式事件 `meta/delta/done`，无 error）。

### 流式问答顺带修复

接入过程中测试 `/ai/ask/stream` 发现：当问题含具体设备（数据库行含 `datetime` 字段）时，`app/main.py` 的 SSE `json.dumps` 报 `Object of type datetime is not JSON serializable`，导致流式输出 `error`。已在 `ai-service/app/main.py` 的 `sse()` 中加 `default=str` 修复，并复测流式问答成功（321 字、43 个事件、无 error）。该问题与推理后端无关，llama.cpp 后端同样受益。

---

## 3. 20 题同口径评测（`ov3b`）

评测通过 `scripts/eval_retrieval.py gen --label ov3b` 调用 `POST /ai/ask`，AI 服务指向 OpenVINO；评分/汇总已把 `ov3b` 加入 `scripts/eval_retrieval.py` 固定 label 列表。产物：
- `.runtime\eval_gen_ov3b.json`（20/20 成功，无 error）
- `.runtime\eval_scores.json`（含 `ov3b` 字段）
- `.runtime\logs\eval_ov3b.log`、`eval_ov3b_score.log`、`eval_ov3b_report.txt`

### 3.1 五组对比（与 docs/08、docs/13 同口径）

| 指标 | 抽取式 `extractive` | DeepSeek `deepseek` | 原版 3B `llama3b` | 微调 3B `tuned3b`（llama.cpp GGUF） | **微调 3B `ov3b`（OpenVINO int4）** |
|---|---|---|---|---|---|
| 要点 token 命中率 | 63.04% | 100% | 78.26% | 45.65% | **65.22%** |
| 全要点答全 | 6/18 | 18/18 | 14/18 | 7/18 | **10/18** |
| 四段结构均值（/4） | 0.6 | 4.0 | 4.0 | 4.0 | **3.85** |
| 正文内联引用题数（/20） | 20/20（均 9.05 处） | 20/20（均 19.8 处） | 4/20（均 0.5 处） | 20/20（均 7.85 处） | **20/20（均 6.55 处）** |
| 边界拒答 | 0/2 | 2/2 | 1/2 | 2/2 | **1/2** |
| 平均耗时（端到端） | 593.9 ms | 2887.9 ms | 49930.1 ms | 32371.3 ms | **44642.3 ms** |
| 平均答案字数 | 840.9 | 786.0 | 564.1 | 300.2 | **340.1** |
| 运行形态 | 无 LLM | 在线 API | 未微调 3B GGUF（旧机 CPU） | 微调 3B Q4_K_M GGUF（本机 CPU 8 线程） | 微调 3B OpenVINO int4（本机 CPU 8 线程） |

> 注：`ov3b` 与 `tuned3b` 使用同一份合并后的微调权重，仅推理后端/量化格式与提示拼接实现不同；评测为端到端后端对比，不是严格控制变量的模型单因素实验。`ov3b` 平均耗时 44.64 s 含反思校验触发二次生成的题（如 E01、E10、E14 约 87~90 s）。

### 3.2 `ov3b` 失分与边界明细

- 未答全 8 题：E01（漏 `75`/`95`/`105`）、E02（漏 `回油管`/`油封`）、E06（漏 `润滑油路`）、E08（漏 `0.05`）、E10（漏 `3个月`）、E14（漏 `制冷剂`/`蒸发器`）、E15（漏 `维修工程师`/`7.1`）、E16（漏 `定点`/`定量`/`定期`/`定人`）。
- 四段结构未满的 3 题：E02、E07、E14 使用了「处理或整改方案 / 处理方案」而没写「维修建议」，按关键词口径记 3/4。
- 边界题：B02（光伏发电量与补贴政策）正确拒答「现有资料未记载…无法依据资料判断」；B01（GA160 变频器品牌/固件版本）未拒答，从设备手册切片拼出了无关回答，边界拒答 1/2。
- iGPU 冒烟：加载 19.08 s、单次 128 token 约 5.97 s，但输出出现重复退化，且加载明显慢于 CPU，因此本次不改用 iGPU；Iris Xe 共享内存上的完整 20 题未测。

---

## 4. 操作命令

```powershell
$Repo = 'E:\PythonProject5\-AI-Agent-'
cd "$Repo\ai-service\llm_finetune"

# 1) 启动 OpenVINO 服务（:11435）
powershell -ExecutionPolicy Bypass -File scripts\09_start_ov_server.ps1

# 2) 切换 AI 服务 .env 到 OpenVINO 并重启（备份 .env.bak_before_ov）
powershell -ExecutionPolicy Bypass -File scripts\10_switch_env_openvino.ps1

# 3) 验证
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:11435/health

# 4) 20 题评测（AI 服务需已切到 ov3b）
& "$Repo\.runtime\venv\Scripts\python.exe" -X utf8 "$Repo\scripts\eval_retrieval.py" gen --label ov3b
& "$Repo\.runtime\venv\Scripts\python.exe" -X utf8 "$Repo\scripts\eval_retrieval.py" score
& "$Repo\.runtime\venv\Scripts\python.exe" -X utf8 "$Repo\scripts\eval_retrieval.py" report

# 5) 切回 llama.cpp 后端（:11434）
powershell -ExecutionPolicy Bypass -File scripts\11_switch_env_llama.ps1

# 6) 按硬件自动选择后端（NVIDIA 优先 llama.cpp，仅 Intel 用 OpenVINO；可用 -CheckOnly 只看判定）
powershell -ExecutionPolicy Bypass -File scripts\12_auto_select_backend.ps1
# 本机（同时有 Intel 与 NVIDIA）强制演示 OpenVINO：
powershell -ExecutionPolicy Bypass -File scripts\12_auto_select_backend.ps1 -Backend openvino
```

导出 OpenVINO 模型（如需重做）：

```powershell
$ov = "$Repo\.runtime\ov-venv\Scripts"
$env:HF_HUB_OFFLINE='1'; $env:CUDA_VISIBLE_DEVICES=''
& "$ov\optimum-cli.exe" export openvino `
  --model "$Repo\ai-service\llm_finetune\models\aiops-qwen3b-merged" `
  --trust-remote-code --task text-generation-with-past `
  --weight-format int4 --group-size 128 --ratio 1.0 `
  "$Repo\ai-service\llm_finetune\models\aiops-qwen3b-ov-int4"
```

---

## 5. 如实说明的局限

- OpenVINO 只使用 Intel CPU / Iris Xe 核显，**不用 RTX 4070**；本机无 Intel NPU（13 代酷睿）。
- `ov3b` 20 题平均耗时（44.64 s）比 `tuned3b` GGUF（32.37 s）更长；虽然答案更长（340.1 字 vs 300.2 字）且要点命中更高（65.2% vs 45.6%），但端到端耗时并不占优。
- 线程数只做了短问答冒烟对比（4/8/12/16/20 线程分别约 7.87/6.54/6.04/6.46/5.47 s，20 线程略快），20 题正式评测固定用 8 线程；重新用 20 线程评测可能改变耗时但未重跑。
- iGPU 未完整评测，不声称 iGPU 可用性；`openvino_genai` 流式为“整段生成后按字符切片 SSE”，非逐 token 真流式（前端打字机效果可用）。
- 与开题报告/开题答辩 PPT 的关系：本后端属于实现阶段新增的可选对比后端，不改动已提交开题材料中的主技术路线与承诺；仅供中期/终期材料与论文补充。

---

## 6. 2026-12-30 续训权重重新导出与复评

- **重新导出**：续训（493 条 / 3 epochs / 168 步 / eval_loss 0.015438）合并权重于 12-30 04:01 重新导出 int4（`models\aiops-qwen3b-ov-int4`，1694.4MB，90% 层 int4_asym），导出命令与 §2 相同；双后端接口级全量 400/400（`full_test_20261230_openvino_r4.log`）。
- **20 题复评（ov3b 续训）**：20/20 成功（E01 客户端 240s 读超时后以 420s 上限单独重跑并入）；要点命中 **63.0%**、全要点 **7/18**、四段 **3.7/4**、边界关键词 **0/2**（人工 1/2，B02 有「该信息未出现在…」声明）、内联引用 20/20（均 5.25 处）、平均 **107.11 s/题**、平均 **611.1 字**。原始结果 `.runtime/eval_gen_ov3b.json`、日志 `.runtime/logs/reeval_ov3b_*.log`。
- **与首轮（8 线程 / 44.64s / 65.2% / 10/18 / 340.1 字）对比的如实结论**：续训后输出显著变长、反思二次修复触发率上升（多题 100~230s），要点命中与全要点数反而下降；本轮服务为 **14 线程**（含 E-core），与首轮 8 线程不同，是耗时混杂因素之一，但 2 倍以上差距主要由长生成的反思双调用解释（单段冒烟仍约 47s，见 12-30 19:16 `smoke2_switch_ov.log`）。
- **定位不变**：OpenVINO 仍为「仅 Intel 机器」的可选端侧对比后端（`12_auto_select_backend.ps1` 自动选择）；边界拒答回归与耗时回归见 `docs/13` §10.3 的改进方向；不改开题承诺。

---

## 7. 2026-12-31 r3 拒答补训权重导出与复评（OpenVINO 侧）

- **权重与导出**：r3 合并权重 `models\aiops-qwen3b-merged-r3`（基于 r2 合并权重、data_r3 558 条、2 epochs / 126 步、eval_loss 0.03083）经 `scripts\14_train_refusal_r3.ps1` 重新导出 `models\aiops-qwen3b-ov-int4-r3`（1694.4 MB，int4_asym 90% 层，与首轮/续训练相同参数），激活脚本 `15_activate_r3_reeval.ps1` 将其复制为线上 `models\aiops-qwen3b-ov-int4`，r2 权重归档到 `models\archive_r2_20261230_2344\`。
- **ov3b r3 20 题复评（CPU 8 线程 / `+反思修正`）**：20/20 成功；要点命中 **69.6%（11/18 全要点）**、四段 **3.7/4**、正文内联引用 **20/20（均 4.65 处）**、边界关键词 **1/2**（B02 明确「不属于…未记载」，B01 仍套模板未声明）、平均 **134.95 s/题**、平均 **883.8 字**。
- **与 ov3b r2 对比**：要点命中 63.0%→69.6%（全要点 7/18→11/18，+4 题）、拒答关键词 0/2→1/2；代价是平均字数 611.1→883.8、耗时 107.11→134.95 s/题（本轮 8 线程口径；r2 为 14 线程，线程差异需注意，但长生成+反思仍是主因）。完整双后端对照与结论见 `docs/13` §10.6，日志 `.runtime\logs\reeval_ov3b_20261230_2347.log`。
- **说明**：本机同时有 RTX 4070 Laptop 与 Intel Iris Xe；OpenVINO 后端仍按设计只用 Intel CPU（`--device CPU`），自动选择规则保持 NVIDIA 优先 llama.cpp。训练/导出期间曾临时停 11434/11435 释放显存与内存，完成后已恢复双后端运行（r3）。

---

## 8. 2027-01-02 双后端全量与 20 题复评重跑（OpenVINO CPU 侧）

- **模型口径核对**：`models\aiops-qwen3b-ov-int4` 与 `models\aiops-qwen3b-ov-int4-r3` 的 `openvino_model.xml`（SHA256 前 16 位 `C7F01CB72B3F4536`，3,634,942 字节）及 `openvino_model.bin`（`B609F965DED10FB3`，1,753,859,808 字节）完全一致，确认线上默认目录即 r3 int4 权重；09 脚本以 CPU 8 线程在 `:11435` 加载成功（加载约 3.05s）。
- **接口级全量**：切到 OpenVINO 后 `scripts\full_test.py` **533/533 通过**，耗时 385.8s（约 6.4 分钟），日志 `.runtime\logs\dual_20270102\full_test_openvino.log`；测试后数据库保持基线。
- **20 题复评**：`eval_retrieval.py gen --label ov3b` 20/20 成功，耗时 2373.3s（约 39.6 分钟，平均 118.14s/题）；要点命中 **78.3%**（13/18 全要点）、四段 **3.8/4**、边界拒答关键词 **2/2**、正文内联引用 20/20（均 4.95 处）、平均 781.5 字。与 12-31 首次 r3 复评（69.6% / 11/18 / 3.7 / 1/2 / 134.95s / 883.8 字）相比，要点覆盖、边界拒答与耗时均有改善，但仍显著慢于启用 CUDA 的 llama.cpp（4.67s/题）。逐题结果见 `.runtime/eval_gen_ov3b.json`、`.runtime/eval_scores.json`，日志 `.runtime\logs\dual_20270102\eval_gen_openvino.log`。
- **后续状态**：完成 OpenVINO 全量与复评后已由 `11_switch_env_llama.ps1` 切回 llama CUDA，并停止 `:11435` 释放 CPU/内存；最终 AI `/health` 为 `llm:aiops-qwen3b-local@http://127.0.0.1:11434/v1`，Neo4j 127 节点 / 269 关系、chunks=37。后续最终全量大回归（逻辑/功能/语法/流程）见 `docs/24` §7。
- **边界不变**：OpenVINO 仅使用 Intel CPU 8 线程，未使用 RTX 4070 / iGPU / NPU；`openvino_genai` 流式仍为整段生成后切片。