# -*- coding: utf-8 -*-
"""向量存储：
- LocalVectorStore：本地 numpy 检索 + JSON 持久化（开箱即用，适合单机演示）
- MilvusVectorStore：pymilvus 客户端，配置 VECTOR_BACKEND=milvus 且部署 Milvus 服务后启用
两种实现遵循同一接口，业务层无需改动。
"""
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from .config import settings

logger = logging.getLogger("aiops.vector_store")


class LocalVectorStore:
    name = "local-numpy-json"

    def __init__(self, data_dir: str):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "vectors.json"
        self.items: List[Dict[str, Any]] = []
        self.matrix: np.ndarray = np.zeros((0, 0), dtype=np.float32)
        self._load()

    def _load(self):
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.items = data.get("items", [])
                self._rebuild_matrix()
                logger.info("本地向量库已加载：%d 条切片", len(self.items))
            except Exception as e:
                logger.warning("本地向量库文件损坏，将重建：%s", e)
                self.items = []

    def _rebuild_matrix(self):
        if self.items:
            self.matrix = np.asarray([it["vector"] for it in self.items], dtype=np.float32)
        else:
            self.matrix = np.zeros((0, 0), dtype=np.float32)

    def _save(self):
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"items": self.items}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def upsert(self, items: List[Dict[str, Any]]):
        ids = {it["id"] for it in items}
        self.items = [it for it in self.items if it["id"] not in ids]
        self.items.extend(items)
        self._rebuild_matrix()
        self._save()

    def delete_doc(self, doc_id: int):
        before = len(self.items)
        self.items = [it for it in self.items if int(it["doc_id"]) != int(doc_id)]
        if len(self.items) != before:
            self._rebuild_matrix()
            self._save()

    def clear(self):
        self.items = []
        self.matrix = np.zeros((0, 0), dtype=np.float32)
        self._save()

    def count(self) -> int:
        return len(self.items)

    def search(self, vector: np.ndarray, top_k: int = 5, tenant_id: int = None) -> List[Dict[str, Any]]:
        if not self.items:
            return []
        q = np.asarray(vector, dtype=np.float32).reshape(-1)
        scores = self.matrix @ q
        order = np.argsort(-scores)
        results = []
        for idx in order:
            item_src = self.items[idx]
            if tenant_id is not None and int(item_src.get("tenant_id", 1)) != int(tenant_id):
                continue
            item = {k: v for k, v in item_src.items() if k != "vector"}
            item["score"] = float(scores[idx])
            results.append(item)
            if len(results) >= top_k:
                break
        return results


def _resolve_milvus_uri() -> str:
    """解析 Milvus 连接地址：milvus_uri 优先；本地文件路径（Milvus Lite）按项目根目录解析为绝对路径。"""
    uri = (settings.milvus_uri or "").strip()
    if not uri:
        return f"http://{settings.milvus_host}:{settings.milvus_port}"
    if uri.startswith("http://") or uri.startswith("https://") or uri.startswith("unix:"):
        return uri
    p = Path(uri)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent.parent / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)


class MilvusVectorStore:
    """Milvus 向量库实现。
    - MILVUS_URI 为本地 .db 文件：走 Milvus Lite（pymilvus 内置的嵌入式 Milvus 引擎，无需 Docker）；
    - MILVUS_URI 为 http://host:port 或留空：连接 Milvus 2.4+ 服务端。
    """

    def __init__(self, dim: int):
        from pymilvus import MilvusClient

        self.dim = dim
        self.collection = settings.milvus_collection
        self.uri = _resolve_milvus_uri()
        self.name = "milvus-lite" if not self.uri.startswith("http") else "milvus"
        self.client = MilvusClient(uri=self.uri)
        if not self.client.has_collection(self.collection):
            self._create_collection()
        else:
            try:
                desc = self.client.describe_collection(self.collection)
                for f in desc.get("fields", []):
                    ftype = str(f.get("type", "")).upper()
                    if "VECTOR" in ftype and "SPARSE" not in ftype and "BINARY" not in ftype:
                        cdim = int(f.get("params", {}).get("dim") or f.get("dimension") or 0)
                        if cdim and cdim != self.dim:
                            raise ValueError(f"Milvus 集合维度 {cdim} 与当前 Embedding 维度 {self.dim} 不一致")
            except ValueError:
                raise
            except Exception as e:
                logger.warning("读取 Milvus 集合维度失败（跳过维度检查）：%s", e)
        # Milvus 重启/重连后集合处于 released 状态，必须先 load 才能检索
        self.client.load_collection(self.collection)
        logger.info("Milvus 已连接：%s，集合=%s", self.uri, self.collection)

    def _create_collection(self):
        self.client.create_collection(
            collection_name=self.collection,
            dimension=self.dim,
            metric_type="COSINE",
            auto_id=False,
            enable_dynamic_field=True,
        )

    @staticmethod
    def _pk(doc_id: int, chunk_index: int) -> int:
        return int(doc_id) * 10000 + int(chunk_index)

    def upsert(self, items: List[Dict[str, Any]]):
        if not items:
            return
        rows = []
        for it in items:
            rows.append({
                "id": self._pk(it["doc_id"], it["chunk_index"]),
                "vector": list(map(float, it["vector"])),
                "doc_id": int(it["doc_id"]),
                "chunk_index": int(it["chunk_index"]),
                "title": it["title"],
                "source_type": it["source_type"],
                "content": it["content"],
                "tenant_id": int(it.get("tenant_id", 1)),
            })
        self.client.upsert(collection_name=self.collection, data=rows)

    def delete_doc(self, doc_id: int):
        self.client.delete(collection_name=self.collection, filter=f"doc_id == {int(doc_id)}")

    def clear(self):
        if self.client.has_collection(self.collection):
            self.client.drop_collection(self.collection)
        self._create_collection()
        self.client.load_collection(self.collection)

    def count(self) -> int:
        try:
            stats = self.client.get_collection_stats(self.collection)
            return int(stats.get("row_count", 0))
        except Exception:
            return 0

    def search(self, vector: np.ndarray, top_k: int = 5, tenant_id: int = None) -> List[Dict[str, Any]]:
        kwargs = dict(
            collection_name=self.collection,
            data=[list(map(float, vector))],
            limit=top_k,
            output_fields=["doc_id", "chunk_index", "title", "source_type", "content", "tenant_id"],
        )
        if tenant_id is not None:
            kwargs["filter"] = f"tenant_id == {int(tenant_id)}"
        hits = self.client.search(**kwargs)
        results = []
        for hit in hits[0] if hits else []:
            entity = hit.get("entity", {})
            results.append({
                "id": hit.get("id"),
                "doc_id": entity.get("doc_id"),
                "chunk_index": entity.get("chunk_index"),
                "title": entity.get("title"),
                "source_type": entity.get("source_type"),
                "content": entity.get("content"),
                "tenant_id": entity.get("tenant_id", 1),
                "score": float(hit.get("distance", 0.0)),
            })
        return results


_store = None


def get_vector_store():
    global _store
    if _store is not None:
        return _store
    backend = settings.vector_backend.lower()
    if backend == "milvus":
        from .embeddings import get_embedder

        dim = get_embedder().dim
        try:
            _store = MilvusVectorStore(dim)
        except Exception as e:
            logger.warning("Milvus 不可用（%s），自动回退本地向量库 local-numpy-json（不影响问答）", e)
            _store = LocalVectorStore(settings.data_dir)
    else:
        _store = LocalVectorStore(settings.data_dir)
    return _store