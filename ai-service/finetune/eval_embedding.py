# -*- coding: utf-8 -*-
"""LoRA 微调效果评测：用 18 题人工评测集（.runtime/eval_questions.json，训练时未使用）比较
「m3e-base 基线」与「m3e-base + LoRA 查询适配器」的向量检索指标（文档级 Hit@1/3/5、Recall@5、MRR@5）。
用法：
  .runtime\\venv\\Scripts\\python.exe -X utf8 ai-service\\finetune\\eval_embedding.py
产出：.runtime/lora_eval.json
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import (DEFAULT_ADAPTER, DEFAULT_MODEL_DIR, RUNTIME_DIR, apply_adapter, eval_retrieval,  # noqa: E402
                    load_chunks, load_eval_questions, load_lora_npz)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(DEFAULT_MODEL_DIR))
    ap.add_argument("--adapter", default=str(DEFAULT_ADAPTER))
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--out", default="lora_eval.json", help="输出文件名（位于 .runtime/ 下）")
    args = ap.parse_args()

    chunks = load_chunks(1)
    questions = load_eval_questions()
    print(f"切片 {len(chunks)} 个，评测题 {len(questions)} 道")
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(args.model, device="cpu")

    t0 = time.time()
    chunk_texts = [f"{c['title']}\n{c['content']}" for c in chunks]
    chunk_vecs = np.asarray(model.encode(chunk_texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False), dtype=np.float32)
    q_texts = [q["question"] for q in questions]
    q_base = np.asarray(model.encode(q_texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False), dtype=np.float32)
    chunk_doc_ids = [int(c["doc_id"]) for c in chunks]
    chunk_titles = [c["title"] for c in chunks]

    base = eval_retrieval(chunk_vecs, chunk_vecs, chunk_doc_ids, chunk_titles, q_base, questions, top_k=args.top_k)

    out = {"model": args.model, "topK": args.top_k, "n": len(questions), "baseline": base}
    adapter_path = Path(args.adapter)
    if adapter_path.exists():
        A, B, scale = load_lora_npz(adapter_path)
        q_lora = apply_adapter(q_base, A, B, scale)
        lora = eval_retrieval(chunk_vecs, chunk_vecs, chunk_doc_ids, chunk_titles, q_lora, questions, top_k=args.top_k)
        out["lora"] = lora
        out["adapter"] = str(adapter_path)
        out["delta"] = {k: round(lora[k] - base[k], 4) for k in ("hit1", "hit3", "hit5", "recall5", "mrr5")}
        print("\n=== m3e-base 向量检索：基线 vs +LoRA 查询适配器 ===")
        print("配置 | Hit@1 | Hit@3 | Hit@5 | Recall@5 | MRR@5")
        for name, r in (("m3e-base 基线", base), ("m3e-base + LoRA", lora)):
            print(f"{name} | {r['hit1']:.1%} | {r['hit3']:.1%} | {r['hit5']:.1%} | {r['recall5']:.3f} | {r['mrr5']:.3f}")
        print("变化：", out["delta"])
        # 逐题变化
        changed = []
        for a, b in zip(base["rows"], lora["rows"]):
            if a["firstGoldRank"] != b["firstGoldRank"] or a["recall5"] != b["recall5"]:
                changed.append({"id": a["id"], "baseRank": a["firstGoldRank"], "loraRank": b["firstGoldRank"],
                                "baseRecall": a["recall5"], "loraRecall": b["recall5"]})
        out["changed"] = changed
        print("逐题变化：", changed if changed else "无（每题名次与召回完全一致）")
    else:
        print("未找到适配器文件：", adapter_path)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RUNTIME_DIR / args.out
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已写入 {out_path}（{time.time() - t0:.1f}s）")


if __name__ == "__main__":
    main()