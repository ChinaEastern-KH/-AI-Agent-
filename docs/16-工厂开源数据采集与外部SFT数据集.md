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

## 3. 执行结果（2026-12-30 已在 AZURE-33A01 / RTX 4070 Laptop 完成）

此前在 AZURE-31A01（AMD 4500U、无 NVIDIA、无模型权重）上的阻塞已解除：仓库与数据同步回 33A01 后，下列步骤**全部实跑完成**：

1. **QLoRA 续训**：493 条（train 445 / val 48）3 epochs / 168 步完成，最优验证 `eval_loss=0.015438380651175976`（saves\qwen3b-aiops-qlora，2026-12-30 03:57）；
2. **合并导出**：`models\aiops-qwen3b-merged`（2026-12-30 03:59）；
3. **GGUF**：F16 5892.1MB（03:59:35）、Q4_K_M 1840.5MB（04:00:11）；
4. **OpenVINO int4**：`models\aiops-qwen3b-ov-int4` 1694.4MB（04:01:28）；
5. **双后端全量测试**：llama.cpp 与 OpenVINO 分别执行 `scripts/full_test.py` **400/400 通过**（日志 `.runtime\logs\full_test_20261230_llama_final.log`、`full_test_20261230_openvino_r4.log`）；浏览器 E2E 73 项、新功能页 13 项、反思 pytest 9 项在 llama 后端通过；
6. **2026-12-30 晚修复回归**：缓存键模式隔离、降级答案不入缓存、小程序派单/智能派单与 prefill 竞态等修复后重跑全量回归（结果见 `docs\17` 与 `.runtime\logs\*fixreg*.log`）。

20 题质量复评（续训权重 tuned3b / ov3b）结果回填于 `docs\13` §10 与 `docs\14` §6。

## 4. 恢复条件与后续命令（历史阻塞期的恢复入口，已于 2026-12-30 在 33A01 实跑）

1. 将本目录的 `data/`、`build_factory_external_dataset.py`、`data/external/`、`SOURCES.md` 与修改后的 `configs/qwen3b_qlora_4070.yaml` 同步到 4070 机器；
2. 运行训练链路（`.runtime/llm-venv` 已存在时）：
   - `scripts\01_train.ps1`
   - `scripts\02_export_merge.ps1`
   - `scripts\03_convert_gguf.ps1 -LlamaCppDir <repo>\.runtime\llm\llama.cpp -PythonExe <repo>\.runtime\llm-venv\Scripts\python.exe`
   - `scripts\04_quantize_gguf.ps1`
   - OpenVINO 导出：`.runtime\ov-venv\Scripts\optimum-cli.exe export openvino --model ai-service\llm_finetune\models\aiops-qwen3b-merged --trust-remote-code --task text-generation-with-past --weight-format int4 --group-size 128 --ratio 1.0 ai-service\llm_finetune\models\aiops-qwen3b-ov-int4`
3. 启动服务并分别切后端跑 `scripts/full_test.py`、`scripts/ui_e2e.py`、`scripts/ui_new_features.py`、`scripts/perf_test.py`。