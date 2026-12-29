# -*- coding: utf-8 -*-
"""知识库：切片向量化入库、删除、重建索引、混合检索（向量余弦 + 关键词重叠重排）

多租户：向量切片带 tenant_id 元数据，检索/重建/删除均按当前租户隔离。
"""
import logging
import re
from typing import Any, Dict, List, Optional, Set

import numpy as np

from .chunking import split_text
from .db import execute, execute_many, fetch_docs
from .embeddings import get_embedder
from .tenant import current_tenant
from .vector_store import get_vector_store

logger = logging.getLogger("aiops.kb")


def _sync_chunks_to_db(doc_id: int, chunks: List[str], tenant_id: Optional[int] = None):
    """把切片回写到 MySQL knowledge_chunk，并更新 knowledge_doc 的索引状态，便于后台展示。"""
    tid = int(tenant_id) if tenant_id else current_tenant()
    try:
        execute("DELETE FROM knowledge_chunk WHERE doc_id = %s", (int(doc_id),))
        rows = [(int(doc_id), tid, i, c, len(c)) for i, c in enumerate(chunks)]
        execute_many(
            "INSERT INTO knowledge_chunk (doc_id, tenant_id, chunk_index, content, char_count) VALUES (%s, %s, %s, %s, %s)",
            rows,
        )
        execute(
            "UPDATE knowledge_doc SET indexed = 1, chunk_count = %s WHERE id = %s AND tenant_id = %s",
            (len(chunks), int(doc_id), tid),
        )
    except Exception:
        logger.exception("切片回写 MySQL 失败 doc_id=%s", doc_id)


def _clear_chunks_in_db(doc_id: int, mark_unindexed: bool = True):
    try:
        execute("DELETE FROM knowledge_chunk WHERE doc_id = %s", (int(doc_id),))
        if mark_unindexed:
            execute("UPDATE knowledge_doc SET indexed = 0, chunk_count = 0 WHERE id = %s", (int(doc_id),))
    except Exception:
        logger.exception("清理 MySQL 切片失败 doc_id=%s", doc_id)


def _bigrams(text: str) -> Set[str]:
    s = re.sub(r"\s+", "", (text or "").lower())
    if not s:
        return set()
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


def index_document(doc_id: int, title: str, source_type: str, content: str, replace: bool = True,
                   sync_db: bool = False, tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """切片并向量化入库。

    sync_db=False（默认，供后端 /ai/kb/ingest 调用）：只写向量库，不写 MySQL。
    切片与 knowledge_doc 索引状态由后端在接收本接口返回后统一回写——后端创建/编辑文档时处于
    数据库事务中，若这里再 UPDATE knowledge_doc 会与后端事务互相等待行锁（实测卡 50s 锁超时）。
    sync_db=True：AI 服务独立重建索引（/ai/kb/reindex）时顺带回写 MySQL。
    """
    tid = int(tenant_id) if tenant_id else current_tenant()
    chunks = split_text(content)
    if not chunks:
        return []
    embedder = get_embedder()
    store = get_vector_store()
    texts = [f"{title}\n{c}" for c in chunks]
    vectors = embedder.encode(texts)
    items = []
    for i, (chunk, vec) in enumerate(zip(chunks, vectors)):
        items.append({
            "id": f"{int(doc_id)}:{i}",
            "doc_id": int(doc_id),
            "chunk_index": i,
            "title": title,
            "source_type": source_type or "设备手册",
            "content": chunk,
            "tenant_id": tid,
            "vector": [float(x) for x in np.asarray(vec, dtype=np.float32).tolist()],
        })
    if replace:
        store.delete_doc(doc_id)
    store.upsert(items)
    if sync_db:
        _sync_chunks_to_db(doc_id, chunks, tid)
    return [{"chunk_index": i, "content": c, "char_count": len(c)} for i, c in enumerate(chunks)]


def delete_document(doc_id: int):
    get_vector_store().delete_doc(doc_id)
    _clear_chunks_in_db(doc_id)


def reindex_all() -> Dict[str, Any]:
    """重建当前租户的知识索引（不影响其他租户的文档与向量）。"""
    tid = current_tenant()
    docs = fetch_docs(tid)
    store = get_vector_store()
    # 只清理当前租户的旧向量（其他租户的向量保留）
    for d in docs:
        try:
            store.delete_doc(int(d["id"]))
        except Exception:
            pass
    # 重建前先把当前租户的文档标记为未索引并清空其切片，避免残留旧的 chunk_count
    execute("UPDATE knowledge_doc SET indexed = 0, chunk_count = 0 WHERE tenant_id = %s", (tid,))
    execute("DELETE FROM knowledge_chunk WHERE tenant_id = %s", (tid,))
    indexed_docs, total_chunks, errors = 0, 0, []
    for d in docs:
        try:
            result = index_document(
                int(d["id"]), d["title"], d.get("source_type") or "设备手册", d.get("content") or "",
                replace=False, sync_db=True, tenant_id=tid
            )
            total_chunks += len(result)
            indexed_docs += 1
        except Exception as e:
            logger.exception("文档 %s 索引失败", d.get("id"))
            errors.append(f"{d.get('title')}: {e}")
    out = {
        "docs": len(docs),
        "indexed": indexed_docs,
        "chunks": total_chunks,
        "tenantId": tid,
        "embedder": get_embedder().name,
        "vector_backend": store.name,
    }
    if errors:
        out["errors"] = errors[:5]
    return out


def search_chunks(query: str, top_k: int = 5, boost_titles: set = None, mode: str = "hybrid",
                  tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """混合检索（支持三种打分模式，便于消融评测）：
    - vector：仅按向量余弦相似度排序；
    - hybrid：0.75×余弦 + 0.25×关键词 bigram 重叠；
    - hybrid_graph：hybrid + 图谱关联文档 +0.06 加权（需传 boost_titles）。
    """
    tid = int(tenant_id) if tenant_id else current_tenant()
    embedder = get_embedder()
    store = get_vector_store()
    if store.count() == 0:
        return []
    if hasattr(embedder, "encode_query"):
        qvec = embedder.encode_query([query])[0]
    else:
        qvec = embedder.encode([query])[0]
    candidates = store.search(qvec, top_k=max(top_k * 3, 12), tenant_id=tid)
    qb = _bigrams(query)
    for c in candidates:
        cb = _bigrams(c.get("content", "") + " " + c.get("title", ""))
        overlap = len(qb & cb) / max(1, len(qb))
        cos = float(c.get("score", 0.0))
        c["keyword_overlap"] = round(overlap, 4)
        if mode == "vector":
            score = cos
        else:
            score = 0.75 * cos + 0.25 * overlap
            # 知识图谱增强：被 Neo4j 图谱关联到的文档切片获得小权重加权
            if mode == "hybrid_graph" and boost_titles and c.get("title") in boost_titles:
                c["graph_boost"] = 0.06
                score += 0.06
        c["hybrid_score"] = round(score, 4)
    candidates.sort(key=lambda x: x["hybrid_score"], reverse=True)
    return candidates[:top_k]