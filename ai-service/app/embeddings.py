# -*- coding: utf-8 -*-
"""Embedding 模型封装：优先 sentence-transformers（m3e/acge），不可用时回退字符 n-gram 哈希向量"""
import hashlib
import logging
from typing import List

import numpy as np

from .config import settings

logger = logging.getLogger("aiops.embeddings")


def _apply_lora_query(vecs: np.ndarray, dim: int) -> np.ndarray:
    from .lora import get_query_adapter

    adapter = get_query_adapter(dim)
    if adapter is None:
        return vecs
    return adapter.apply(vecs)


class HashingEmbedder:
    """无外部模型依赖的回退向量器：字符 1/2/3-gram 哈希到固定维度，L2 归一化"""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.name = f"hashing-char-ngram({dim}d)"

    def encode(self, texts: List[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            s = (text or "").lower()
            for n in (1, 2, 3):
                for j in range(max(0, len(s) - n + 1)):
                    gram = s[j:j + n]
                    h = int(hashlib.md5(gram.encode("utf-8")).hexdigest(), 16)
                    out[i, h % self.dim] += 1.0 if (h >> 8) & 1 else -1.0
            norm = np.linalg.norm(out[i])
            if norm > 0:
                out[i] /= norm
        return out

    def encode_query(self, texts: List[str]) -> np.ndarray:
        return _apply_lora_query(self.encode(texts), self.dim)


class SentenceTransformerEmbedder:
    """m3e / acge 等中文 Embedding 模型（本地 CPU 推理）"""

    def __init__(self):
        from sentence_transformers import SentenceTransformer

        logger.info("正在加载 Embedding 模型：%s（local_files_only=%s）", settings.embedding_model, settings.embedding_local_files_only)
        kwargs = {"device": settings.embedding_device}
        # 离线/弱网：强制只从本地缓存加载，避免缓存缺失时卡在联网下载
        if getattr(settings, "embedding_local_files_only", True):
            kwargs["local_files_only"] = True
        self.model = SentenceTransformer(settings.embedding_model, **kwargs)
        self.dim = int(self.model.get_sentence_embedding_dimension())
        self.name = f"sentence-transformers:{settings.embedding_model}({self.dim}d)"
        logger.info("Embedding 模型加载完成：%s", self.name)

    def encode(self, texts: List[str]) -> np.ndarray:
        vecs = self.model.encode(
            texts,
            normalize_embeddings=True,
            batch_size=16,
            show_progress_bar=False,
        )
        return np.asarray(vecs, dtype=np.float32)

    def encode_query(self, texts: List[str]) -> np.ndarray:
        return _apply_lora_query(self.encode(texts), self.dim)


_embedder = None


def get_embedder():
    global _embedder
    if _embedder is not None:
        return _embedder
    backend = settings.embedding_backend.lower()
    if backend != "hashing":
        try:
            _embedder = SentenceTransformerEmbedder()
            return _embedder
        except Exception as e:  # 模型下载失败 / 无网络等
            if backend == "sentence_transformers":
                raise
            logger.warning("sentence-transformers 不可用，回退哈希向量：%s", e)
    _embedder = HashingEmbedder(settings.embedding_dim)
    logger.info("使用回退向量器：%s", _embedder.name)
    return _embedder