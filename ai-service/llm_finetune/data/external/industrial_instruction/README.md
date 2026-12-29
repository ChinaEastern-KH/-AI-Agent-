---
pretty_name: Industrial-Instruction Dataset
language:
- en
license: cc-by-nc-4.0
task_categories:
- question-answering
- text-generation
tags:
- industrial
- rag
- benchmark
- multiple-choice
configs:
- config_name: pana_qa_claude_v1
  data_files:
  - split: train
    path: pana_qa_claude_v1/train-*
  - split: test
    path: pana_qa_claude_v1/test-*
- config_name: pana_qa_v1
  data_files:
  - split: train
    path: pana_qa_v1/train-*
  - split: test
    path: pana_qa_v1/test-*
dataset_info:
- config_name: pana_qa_claude_v1
  features:
  - name: question
    dtype: string
  - name: answer
    list: string
  - name: documents
    list: string
  splits:
  - name: train
    num_bytes: 168144704
    num_examples: 25252
  - name: test
    num_bytes: 6607933
    num_examples: 1000
  download_size: 162307467
  dataset_size: 174752637
---

# Industrial-Instruction Dataset

Industrial-Instruction provides benchmark and training-ready QA instances derived from industrial technical reports, designed to evaluate robustness under realistic retrieval conditions. Samples are grounded in retrieved evidence and include irrelevant retrieval, single-/multi-document support, and single-/multi-document answer settings.

## Configs

- `pana_qa_claude_v1`: train/test QA split generated with Claude-Opus-4.6 (25,252 train / 1,000 test), used for evaluation and fine-tuning.
- `pana_qa_v1`: train/test QA split generated with Qwen3-30B-A3B-Instruct (12,557 train / 1,000 test), used for evaluation and fine-tuning.

## Intended Use

This dataset is for research on industrial retrieval-augmented generation (RAG), evidence integration, and instruction tuning for technical-domain QA.

## Notes

- Derived from publicly available industrial technical documentation.
- Use should follow source-document terms and applicable data-use restrictions.

## Source Code

GitHub repository: https://github.com/parssky/industrial-instruction

## Citation

```latex
@misc{parsa_bakhtiari_2026,
	author       = { Parsa Bakhtiari and Hassan Bashiri and Alireza Khalilipour and Masoud Nasiripour },
	title        = { industrial-instruction-dataset (Revision 7eadea0) },
	year         = 2026,
	url          = { https://huggingface.co/datasets/Parssky/industrial-instruction-dataset },
	doi          = { 10.57967/hf/10098 },
	publisher    = { Hugging Face }
}

```