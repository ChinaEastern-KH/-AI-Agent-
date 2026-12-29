# -*- coding: utf-8 -*-
"""训练嵌入空间 LoRA 低秩适配器（冻结 m3e-base，CPU 可训练）。

原理：对查询向量施加低秩残差 q' = normalize(q + scale·(q·A)·B)，A∈R^{768×r}、B∈R^{r×768}；
用「用户口吻提问（LLM 生成的训练集）→ 对应知识切片」的对比学习（InfoNCE）优化 A、B，
让查询向量靠近领域文档语义，底座模型权重完全冻结。训练数据与 18 题评测集不重叠。

改进版（2026-12-24 晚）：
- InfoNCE 候选池 = 全部知识切片（每个正样本唯一出现，避免旧版「batch 正样本拼接全量切片」造成同一正样本重复出现、标签只指向第一份的噪声梯度）；
- 支持 --pairs 指定训练集（如 4x 扩充集）、--val-ratio 按 query 划分验证集，按验证集 loss 选最优轮次（而非单 batch 训练 loss）；
- 默认参数保持向后兼容，超参可通过命令行覆盖。

用法：
  .runtime\\venv\\Scripts\\python.exe -X utf8 ai-service\\finetune\\train_lora_embedding.py --rank 16 --steps 300 [--pairs train_pairs_4x.jsonl] [--lr 0.005] [--out lora_adapter_x.npz]
产出：ai-service/models/lora_adapter.npz（A, B, scale）与同名前缀 _meta.json
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import DATA_DIR, DEFAULT_ADAPTER, DEFAULT_MODEL_DIR, load_chunks, load_lora_npz  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(DEFAULT_MODEL_DIR))
    ap.add_argument("--pairs", default="train_pairs.jsonl", help="finetune/data 下的训练集文件名")
    ap.add_argument("--val-ratio", type=float, default=0.15, help="验证集比例（按训练对随机划分，0 表示不划分）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--batch-size", type=int, default=24)
    ap.add_argument("--lr", type=float, default=0.02)
    ap.add_argument("--temperature", type=float, default=0.07)
    ap.add_argument("--eval-every", type=int, default=25)
    ap.add_argument("--out", default=str(DEFAULT_ADAPTER))
    args = ap.parse_args()

    pairs_path = Path(args.pairs)
    if not pairs_path.is_absolute():
        pairs_path = DATA_DIR / args.pairs
    if not pairs_path.exists():
        raise SystemExit(f"缺少训练集 {pairs_path}，请先运行 build_dataset.py")
    pairs = [json.loads(l) for l in pairs_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    chunks = load_chunks(1)
    chunk_by_key = {(int(c["doc_id"]), int(c["chunk_index"])): c for c in chunks}
    pairs = [p for p in pairs if (int(p["doc_id"]), int(p["chunk_index"])) in chunk_by_key]
    if not pairs:
        raise SystemExit("训练集过滤后为空，请检查 doc_id/chunk_index 是否与当前知识库匹配")

    rng = random.Random(args.seed)
    order = list(range(len(pairs)))
    rng.shuffle(order)
    n_val = int(round(len(pairs) * max(0.0, min(0.5, args.val_ratio)))) if len(pairs) >= 10 else 0
    val_pos_set = set(order[:n_val])
    train_positions = [i for i in range(len(pairs)) if i not in val_pos_set]
    val_positions = [i for i in range(len(pairs)) if i in val_pos_set]
    print(f"训练对 {len(pairs)} 条（train {len(train_positions)} / val {len(val_positions)}），切片 {len(chunks)} 个，"
          f"rank={args.rank} lr={args.lr} steps={args.steps} batch={args.batch_size}")

    from sentence_transformers import SentenceTransformer
    t0 = time.time()
    model = SentenceTransformer(args.model, device="cpu")
    dim = int(model.get_sentence_embedding_dimension())
    print(f"模型加载完成 dim={dim}（{time.time() - t0:.1f}s）")

    chunk_texts = [f"{c['title']}\n{c['content']}" for c in chunks]
    chunk_vecs = np.asarray(model.encode(chunk_texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False),
                            dtype=np.float32)
    query_texts = [p["query"] for p in pairs]
    query_vecs = np.asarray(model.encode(query_texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False),
                            dtype=np.float32)
    chunk_index = {int(c["id"]): i for i, c in enumerate(chunks)}
    pos_idx = [chunk_index[int(chunk_by_key[(int(p["doc_id"]), int(p["chunk_index"]))]["id"])] for p in pairs]

    q_all = torch.tensor(query_vecs)
    p_all = torch.tensor(chunk_vecs)
    tr_q = q_all[train_positions]
    tr_y = torch.tensor([pos_idx[i] for i in train_positions], dtype=torch.long)
    va_q = q_all[val_positions] if val_positions else None
    va_y = torch.tensor([pos_idx[i] for i in val_positions], dtype=torch.long) if val_positions else None

    torch.manual_seed(args.seed)
    A = torch.nn.Parameter(torch.randn(dim, args.rank) * 0.01)
    B = torch.nn.Parameter(torch.zeros(args.rank, dim))
    opt = torch.optim.Adam([A, B], lr=args.lr, weight_decay=1e-4)

    n_train = len(train_positions)
    bs = min(args.batch_size, n_train)

    def eval_val():
        if va_q is None:
            return None
        with torch.no_grad():
            q2 = F.normalize(va_q + (va_q @ A) @ B, dim=-1)
            logits = (q2 @ p_all.T) / args.temperature
            return float(F.cross_entropy(logits, va_y).item())

    best_metric = 1e9
    best_state = (A.detach().clone(), B.detach().clone())
    best_step = 0
    best_val = None
    best_train_at_best = None
    first_loss = last_loss = None
    for step in range(1, args.steps + 1):
        idx = torch.randint(0, n_train, (bs,))
        q = tr_q[idx]
        q2 = q + (q @ A) @ B
        q2 = F.normalize(q2, dim=-1)
        # 候选池 = 全部知识切片（每个切片只出现一次），标签 = 正样本切片在切片表中的下标
        logits = (q2 @ p_all.T) / args.temperature
        labels = tr_y[idx]
        loss = F.cross_entropy(logits, labels)
        opt.zero_grad()
        loss.backward()
        opt.step()
        lv = float(loss.item())
        if first_loss is None:
            first_loss = lv
        last_loss = lv
        if step == 1 or step % args.eval_every == 0 or step == args.steps:
            val = eval_val()
            metric = val if val is not None else lv
            if metric < best_metric:
                best_metric = metric
                best_state = (A.detach().clone(), B.detach().clone())
                best_step = step
                best_val = val
                best_train_at_best = lv
            if step == 1 or step % 50 == 0 or step == args.steps:
                val_txt = f" val_loss={val:.4f}" if val is not None else ""
                print(f"step {step:4d}/{args.steps} train_loss={lv:.4f}{val_txt} (best={best_metric:.4f} @step {best_step})")

    A_np = best_state[0].numpy().astype(np.float32)
    B_np = best_state[1].numpy().astype(np.float32)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out, A=A_np, B=B_np, scale=np.float32(1.0))
    meta = {
        "model": args.model, "dim": dim, "rank": args.rank, "steps": args.steps,
        "batchSize": bs, "lr": args.lr, "temperature": args.temperature, "evalEvery": args.eval_every,
        "pairsFile": pairs_path.name, "trainPairs": n_train, "valPairs": len(val_positions), "chunks": len(chunks),
        "bestStep": best_step, "firstLoss": round(first_loss, 4), "lastLoss": round(last_loss, 4),
        "trainLossAtBestStep": round(best_train_at_best, 4) if best_train_at_best is not None else None,
        "bestValLoss": round(best_val, 4) if best_val is not None else None,
        "candidatePool": "all_chunks", "seed": args.seed,
        "paramCount": int(A_np.size + B_np.size),
        "trainableRatio": round((A_np.size + B_np.size) / (dim ** 2 + A_np.size + B_np.size), 6),
        "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    meta_path = out.with_name(out.stem + "_meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("适配器已保存：", out, "参数量", meta["paramCount"], "bestValLoss", meta["bestValLoss"], "@step", best_step)
    A2, B2, _ = load_lora_npz(out)
    print("校验加载：A", A2.shape, "B", B2.shape)


if __name__ == "__main__":
    main()