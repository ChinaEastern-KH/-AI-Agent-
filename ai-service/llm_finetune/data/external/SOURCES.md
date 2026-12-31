# 工厂/工业设备开源数据集来源与使用说明

采集日期：2026-12-30。所有原始文件仅用于毕业设计（非商业学术研究），按各自许可证保留署名与来源。

| 数据集 | 内容 | 规模 | 许可证 | 来源 | 本轮用途 |
| --- | --- | --- | --- | --- | --- |
| CFDK（Compressor Fault Diagnosis Knowledge） | 中文空压机维修工单日志；含设备/故障/需求/原因/方案实体标注 | 310 个标注文件（BioNLP standoff 格式），1312 条可配对故障记录 | CC BY-SA 3.0（仓库 README 声明） | https://github.com/chentao1999/CFDK ；论文 DOI 10.1109/ACCESS.2021.3072927 | 转换 80 条中文四段式 SFT 样本（ext_cfdk） |
| FailureSensorIQ | 10 类工业资产（压缩机/泵/风机/电机/汽轮机/燃机/变压器等）失效模式—传感器关系单选 QA，基于 ISO 17359 等资料 | 2667 条单正确项 QA | Apache-2.0 | https://huggingface.co/datasets/ibm-research/FailureSensorIQ （经 hf-mirror 下载）；论文 arXiv:2506.03278 | 翻译转换 60 条中文 SFT 样本（ext_fsiq），覆盖 10 类资产与 4 种关系方向 |
| AI4I 2020 Predictive Maintenance Dataset | 产线旋转设备温度/转速/扭矩/刀具磨损与五类故障标签（TWF/HDF/PWF/OSF/RNF） | 10000 条，339 条故障 | CC BY 4.0 | UCI ML Repository id=601，https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset ，DOI 10.24432/C5HS5C | 按 UCI 公布的失效规则转换 24 条中文诊断 SFT 样本（ext_ai4i） |
| Industrial-Instruction Dataset | 基于 906 份 Panasonic 工业技术报告构建的英文 RAG 多选 QA（问题/答案/证据文档） | 12557 train + 1000 test（pana_qa_v1） | CC BY-NC 4.0 | https://huggingface.co/datasets/Parssky/industrial-instruction-dataset （经 hf-mirror 下载）；DOI 10.57967/hf/10098 | 仅收集原始语料，未混入本轮 SFT（英文长选择题与中文四段式 RAG 目标格式差异大） |
| MaintIE（尝试采集未入库） | 英文维护工单短文本实体/关系标注（MIT） | 1076 gold + 7000 silver | MIT | https://github.com/nlp-tlp/maintie | 因 GitHub raw 下载受限未取得，未使用；CFDK 已提供中文空压机工单数据 |
| NASA C-MAPSS Turbofan Engine Degradation（FD001） | 100 台训练 / 100 台测试涡扇发动机多传感器退化序列 + 官方测试集 RUL 标签 | train_FD001.txt / test_FD001.txt / RUL_FD001.txt（约 5.7MB） | NASA Open Data（学术引用注明 NASA PCoE） | NASA PCoE；本次经公开镜像 https://github.com/edwardzjl/CMAPSSData 下载，原仓库 https://data.nasa.gov/dataset/C-MAPSS-Turbofan-Engine-Degradation-Simulation-Data-/ | 2026-12-31 用于离线 RUL 回归公开基准实验（scripts/experiment_public_datasets.py） |

> 说明：CFDK 原文中包含 `person`/`company`/`none` 等脱敏占位符，转换脚本统一替换为“相关人员/公司/服务人员”并清理空格；FailureSensorIQ 术语为人工整理的简体中文映射；AI4I 规则与数值均引自 UCI 数据集说明，未额外编造参数。