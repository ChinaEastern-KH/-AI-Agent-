# -*- coding: utf-8 -*-
"""嵌入空间 LoRA 微调 —— 公共工具（读取知识切片、训练对、18 题检索评测）。"""
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pymysql
from pymysql.cursors import DictCursor

FINETUNE_DIR = Path(__file__).resolve().parent
AI_SERVICE_DIR = FINETUNE_DIR.parent
PROJECT_ROOT = AI_SERVICE_DIR.parent
RUNTIME_DIR = PROJECT_ROOT / ".runtime"
DATA_DIR = FINETUNE_DIR / "data"
DEFAULT_MODEL_DIR = AI_SERVICE_DIR / "models" / "m3e-base"
DEFAULT_ADAPTER = AI_SERVICE_DIR / "models" / "lora_adapter.npz"


def _db_conf() -> Dict[str, Any]:
    env = {}
    env_file = AI_SERVICE_DIR / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return {
        "host": env.get("DB_HOST", "127.0.0.1"),
        "port": int(env.get("DB_PORT", "3307")),
        "user": env.get("DB_USER", "root"),
        "password": env.get("DB_PASSWORD", ""),
        "database": env.get("DB_NAME", "ai_ops"),
    }


def db_conn():
    return pymysql.connect(**{**_db_conf(), "charset": "utf8mb4", "cursorclass": DictCursor, "autocommit": True})


def load_chunks(tenant_id: int = 1) -> List[Dict[str, Any]]:
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT c.id, c.doc_id, c.chunk_index, c.content, d.title FROM knowledge_chunk c "
                "JOIN knowledge_doc d ON d.id = c.doc_id WHERE c.tenant_id = %s ORDER BY c.doc_id, c.chunk_index",
                (tenant_id,))
            return list(cur.fetchall())
    finally:
        conn.close()


def load_docs(tenant_id: int = 1) -> List[Dict[str, Any]]:
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title, source_type, content FROM knowledge_doc WHERE tenant_id = %s ORDER BY id", (tenant_id,))
            return list(cur.fetchall())
    finally:
        conn.close()


def load_eval_questions() -> List[Dict[str, Any]]:
    path = RUNTIME_DIR / "eval_questions.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return [q for q in data["questions"] if q.get("goldDocIds")]


def l2norm(x: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(x, axis=-1, keepdims=True)
    n[n == 0] = 1.0
    return x / n


def load_lora_npz(path: Path):
    d = np.load(str(path))
    A = d["A"].astype(np.float32)
    B = d["B"].astype(np.float32)
    scale = float(d["scale"]) if "scale" in d else 1.0
    return A, B, scale


def apply_adapter(vecs: np.ndarray, A: np.ndarray, B: np.ndarray, scale: float = 1.0) -> np.ndarray:
    x = np.asarray(vecs, dtype=np.float32)
    out = x + ((x @ A) @ B) * scale
    return l2norm(out).astype(np.float32)


def eval_retrieval(doc_vecs: np.ndarray, chunk_vectors: np.ndarray, chunk_doc_ids: List[int],
                   chunk_titles: List[str], query_vecs: np.ndarray, questions: List[Dict[str, Any]],
                   top_k: int = 5) -> Dict[str, Any]:
    """与 scripts/eval_retrieval.py 相同的文档级口径：切片 Top-K 按文档首次出现顺序聚合为文档排序。"""
    hit1 = hit3 = hit5 = 0
    recall_sum = mrr_sum = 0.0
    rows = []
    for qi, q in enumerate(questions):
        sims = chunk_vectors @ query_vecs[qi]
        order = np.argsort(-sims)
        seen, ranked_docs = set(), []
        # 取前 top_k 个切片，按首次出现聚合文档；为兼容切片级 top_k 语义，按切片名次累加直到覆盖 top_k 个切片对应的文档
        for idx in order[:max(top_k, 20)]:
            did = int(chunk_doc_ids[idx])
            if did not in seen:
                seen.add(did)
                ranked_docs.append(did)
            if len(ranked_docs) >= top_k:
                break
        gold = q["goldDocIds"]
        first_rank = None
        for i, did in enumerate(ranked_docs, 1):
            if did in gold:
                first_rank = i
                break
        found = [d for d in gold if d in ranked_docs[:top_k]]
        recall5 = len(found) / len(gold)
        mrr = (1.0 / first_rank) if first_rank else 0.0
        if first_rank == 1:
            hit1 += 1
        if first_rank and first_rank <= 3:
            hit3 += 1
        if first_rank and first_rank <= 5:
            hit5 += 1
        recall_sum += recall5
        mrr_sum += mrr
        rows.append({"id": q["id"], "firstGoldRank": first_rank, "recall5": round(recall5, 4), "mrr": round(mrr, 4),
                     "topDocs": ranked_docs[:top_k]})
    n = len(questions)
    return {
        "n": n,
        "hit1": round(hit1 / n, 4), "hit3": round(hit3 / n, 4), "hit5": round(hit5 / n, 4),
        "recall5": round(recall_sum / n, 4), "mrr5": round(mrr_sum / n, 4),
        "rows": rows,
    }