# 16 工厂开源数据采集与外部 SFT 数据集构建（2026-12-30）

## 1. 本轮已完成：全网检索并下载工厂/工业开源数据

原始数据与许可说明位于 `ai-service/llm_finetune/data/external/SOURCES.md`，实际下载到的数据集：

| 数据集 | 规模 | 许可 | 处理结果 |
| --- | --- | --- | --- |
| CFDK（中文空压机维修工单） | 310 个 BioNLP standoff 标注文件，1312 条可配对故障记录（506 条含原因、742 条含方案） | CC BY-SA 3.0 | 转换为 **80 条**中文四段式 SFT 样本（`ext_cfdk`） |
| FailureSensorIQ（10 类工业资产失效模式—传感器关系） | 2667 条单正确项 QA | Apache-2.0 | 转换为 **60 条**中文四段式 SFT 样本（`ext_fsiq`），覆盖相关/不相关 × 故障→传感器/传感器→故障四个方向 |
| AI4I 2020 Predictive Maintenance（UCI id=601） | 10000 条，339 条故障（TWF/HDF/PWF/OSF/RNF） | CC BY 4.0 | 按 UCI 公布失效规则转换为 **24 条**中文诊断 SFT 样本（`ext_ai4i`） |
| Industrial-Instruction（Panasonic 工业技术报告 QA） | 12557 train + 1000 test | CC BY-NC 4.0 | 已下载原始 parquet（英文长选择题，与中文四段式 RAG 目标差异大），**未混入本轮 SFT**，保留供后续检索评测 |
| MaintIE（英文维护工单） | 1076 gold + 7000 silver | MIT | GitHub raw 下载受限，未取得、未使用 |

## 2. 已生成的数据集

- 转换脚本：`ai-service/llm_finetune/build_factory_external_dataset.py`（纯标准库，可重复运行）
- 外部样本：`ai-service/llm_finetune/data/external_sft.json`（164 条，全部通过四段结构、`[1]` 引用、答案 80~650 字、数值防幻觉校验）
- 原 329 条数据已备份到 `ai-service/llm_finetune/data/base_329/`
- 合并后数据集：`train.json` **445 条**、`val.json` **48 条**，合计 **493 条**；`dataset_stats.json` 记录了 base/external 明细；`preview.md` 已刷新
- 数据来源构成（合并后）：原 triple 192 / work_order 64 / chunk_section 41 / triple_group 20 / boundary 12 + 外部 ext_cfdk 80 / ext_fsiq 60 / ext_ai4i 24
- 训练配置 `configs/qwen3b_qlora_4070.yaml` 已将 `num_train_epochs` 由 4 调为 3（增加外部数据后约 445/8×3≈168 步，降低模板过拟合风险）

## 3. 当前阻塞（未完成项）

本轮在同步后的 AZURE-31A01 机器上继续执行时发现：

- 该机器硬件为 **AMD Ryzen 5 4500U + AMD Radeon Graphics，无 NVIDIA GPU**（`nvidia-smi` 不存在，`Win32_VideoController` 无 NVIDIA），内存 15.4GB；
- 同步后的仓库中不含 `.runtime/llm-venv`、`.runtime/ov-venv`、`llama-server.exe`，也不含 `ai-service/llm_finetune/models/` 下任何基座/合并/GGUF/OpenVINO 权重；
- 原 RTX 4070 Laptop 机器（AZURE-33A01）在 2026-12-30 02:10 左右离线，无法继续在其上完成 QLoRA 训练与双后端实测。

因此以下步骤**尚未执行完成，不能声称已通过**：
1. 用新 493 条数据重跑 QLoRA（3 epochs）与 LoRA 合并；
2. 重新导出 GGUF F16 / Q4_K_M；
3. 重新导出 OpenVINO int4；
4. 分别在 llama.cpp(Qwen) 与 OpenVINO 后端运行全量全功能测试。

## 4. 恢复条件与后续命令（在 RTX 4070 机器或具备 CUDA 的环境）

1. 将本目录的 `data/`、`build_factory_external_dataset.py`、`data/external/`、`SOURCES.md` 与修改后的 `configs/qwen3b_qlora_4070.yaml` 同步到 4070 机器；
2. 运行训练链路（`.runtime/llm-venv` 已存在时）：
   - `scripts\01_train.ps1`
   - `scripts\02_export_merge.ps1`
   - `scripts\03_convert_gguf.ps1 -LlamaCppDir <repo>\.runtime\llm\llama.cpp -PythonExe <repo>\.runtime\llm-venv\Scripts\python.exe`
   - `scripts\04_quantize_gguf.ps1`
   - OpenVINO 导出：`.runtime\ov-venv\Scripts\optimum-cli.exe export openvino --model ai-service\llm_finetune\models\aiops-qwen3b-merged --trust-remote-code --task text-generation-with-past --weight-format int4 --group-size 128 --ratio 1.0 ai-service\llm_finetune\models\aiops-qwen3b-ov-int4`
3. 启动服务并分别切后端跑 `scripts/full_test.py`、`scripts/ui_e2e.py`、`scripts/ui_new_features.py`、`scripts/perf_test.py`。