# -*- coding: utf-8 -*-
"""生成 LoRA 训练集：调用 DeepSeek 为每个知识切片（直接取 MySQL knowledge_chunk，与向量库切片一一对应）
生成 N 条贴近真实用户口吻的运维提问（默认每切片 2 条，可用 --per-chunk 调整）。

产出 finetune/data/train_pairs.jsonl（或 --out 指定文件，字段 query, doc_id, chunk_index, title）。
训练集只基于知识切片生成，与 18 题人工评测集（.runtime/eval_questions.json）完全独立，避免测试泄漏。
用法（在 .runtime\\venv 下运行，带 DeepSeek Key）：
  .runtime\\venv\\Scripts\\python.exe -X utf8 ai-service\\finetune\\build_dataset.py [--per-chunk 4] [--out train_pairs_4x.jsonl]
"""
import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import DATA_DIR, load_chunks  # noqa: E402
from app.config import settings  # noqa: E402

SYSTEM_PROMPT_TMPL = (
    "你是设备运维领域的数据标注员。给定一篇设备手册/检修规程/历史案例文档的若干片段，请为每个片段生成 {n} 条"
    "一线操作工或维修工程师可能会问的自然中文问题（15~40 字，口语化、不要照抄原文整句、不要编号、各问题角度尽量不同）。"
    "只输出 JSON 数组：[{{\"chunk\": 片段在本次输入中的序号(从0开始), \"queries\": [{example}]}}]，不要输出任何解释或 markdown。"
)


def system_prompt(n: int) -> str:
    example = ", ".join(f'"问题{i + 1}"' for i in range(n))
    return SYSTEM_PROMPT_TMPL.format(n=n, example=example)


def call_llm(user_input: str, per_chunk: int) -> str:
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "temperature": 0.5,
        "max_tokens": 2400,
        "messages": [{"role": "system", "content": system_prompt(per_chunk)}, {"role": "user", "content": user_input}],
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}
    r = requests.post(url, json=payload, headers=headers, timeout=120)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def parse_json_array(raw: str):
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    s, e = text.find("["), text.rfind("]")
    if s >= 0 and e > s:
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            return []
    return []


def gen_for_doc(doc_id: int, title: str, chunks, per_chunk: int):
    pairs = []
    for start in range(0, len(chunks), 8):
        part = chunks[start:start + 8]
        user_input = f"文档标题：《{title}》\n" + "\n".join(
            f"【片段 {i}】{c['content'][:420]}" for i, c in enumerate(part)) + f"\n\n请为每个片段生成 {per_chunk} 条问题并输出 JSON："
        items = []
        for attempt in range(3):
            try:
                items = parse_json_array(call_llm(user_input, per_chunk))
                if items:
                    break
            except Exception as e:
                print(f"  文档 {doc_id} 批次 {start} 调用失败：{e}")
                time.sleep(2)
        for it in items:
            if not isinstance(it, dict):
                continue
            idx = it.get("chunk")
            if not isinstance(idx, int) or idx < 0 or idx >= len(part):
                continue
            target = part[idx]
            for q in (it.get("queries") or [])[:per_chunk]:
                q = str(q).strip()
                if 5 <= len(q) <= 60:
                    pairs.append({"query": q, "doc_id": int(doc_id), "chunk_index": int(target["chunk_index"]),
                                  "title": title})
    return pairs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-chunk", type=int, default=2, help="每个切片生成的问题数（默认 2）")
    ap.add_argument("--out", default="train_pairs.jsonl", help="输出文件名（位于 finetune/data/ 下）")
    args = ap.parse_args()
    per = max(1, int(args.per_chunk))
    chunks = load_chunks(1)
    by_doc = defaultdict(list)
    titles = {}
    for c in chunks:
        by_doc[int(c["doc_id"])].append(c)
        titles[int(c["doc_id"])] = c["title"]
    print(f"加载 {len(by_doc)} 篇文档 / {len(chunks)} 个切片，每切片生成 {per} 条问题")
    all_pairs = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(gen_for_doc, did, titles[did], cs, per) for did, cs in by_doc.items()]
        for f in futures:
            all_pairs.extend(f.result())
    seen, rows = set(), []
    for p in all_pairs:
        key = (p["query"], p["doc_id"], p["chunk_index"])
        if key in seen:
            continue
        seen.add(key)
        rows.append(p)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out = DATA_DIR / args.out
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"已生成训练对 {len(rows)} 条 → {out}")
    print("按文档分布：", dict(Counter(r["doc_id"] for r in rows)))


if __name__ == "__main__":
    main()