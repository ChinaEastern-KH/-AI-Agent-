# -*- coding: utf-8 -*-
"""嵌入空间 LoRA 低秩适配器（轻量级微调）。

思路与 LoRA 一致：冻结底座 Embedding 模型，只训练两个低秩矩阵 A(dim×r)、B(r×dim)，
对查询向量施加低秩残差：q' = normalize(q + scale · (q·A)·B)，使查询向量向领域文档分布靠拢。
训练脚本见 finetune/train_lora_embedding.py；产出的 npz 由 settings.embedding_lora_path 指定，
仅在 settings.embedding_lora_enabled=true 且维度匹配时启用（默认关闭，避免影响既有评测基线）。
"""
import logging
from typing import Optional

import numpy as np

from .config import settings

logger = logging.getLogger("aiops.lora")


class LoraAdapter:
    def __init__(self, path: str):
        data = np.load(path)
        self.A = data["A"].astype(np.float32)  # dim x r
        self.B = data["B"].astype(np.float32)  # r x dim
        self.scale = float(data["scale"]) if "scale" in data else 1.0
        self.dim = int(self.A.shape[0])
        self.rank = int(self.A.shape[1])

    def apply(self, vecs: np.ndarray) -> np.ndarray:
        x = np.asarray(vecs, dtype=np.float32)
        if x.ndim == 1:
            x = x.reshape(1, -1)
        delta = (x @ self.A) @ self.B * self.scale
        out = x + delta
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (out / norms).astype(np.float32)


_adapter = None
_loaded = False
_load_error: Optional[str] = None


def get_query_adapter(dim: int) -> Optional[LoraAdapter]:
    """按需加载查询侧 LoRA 适配器（未启用 / 文件不存在 / 维度不匹配时返回 None）。"""
    global _adapter, _loaded, _load_error
    if not settings.embedding_lora_enabled:
        return None
    if _loaded:
        return _adapter if (_adapter is not None and _adapter.dim == dim) else None
    _loaded = True
    try:
        import os

        path = settings.embedding_lora_path
        if not os.path.exists(path):
            _load_error = f"适配器文件不存在：{path}"
            logger.warning("LoRA 适配器未加载：%s", _load_error)
            return None
        _adapter = LoraAdapter(path)
        if _adapter.dim != dim:
            _load_error = f"适配器维度 {_adapter.dim} 与当前 Embedding 维度 {dim} 不一致"
            logger.warning("LoRA 适配器未加载：%s", _load_error)
            _adapter = None
            return None
        logger.info("LoRA 查询适配器已加载：dim=%s rank=%s scale=%s path=%s",
                    _adapter.dim, _adapter.rank, _adapter.scale, path)
        return _adapter
    except Exception as e:
        _load_error = str(e)
        logger.warning("LoRA 适配器加载失败：%s", e)
        return None


def lora_status(dim: int) -> dict:
    return {
        "enabled": bool(settings.embedding_lora_enabled),
        "path": settings.embedding_lora_path,
        "active": get_query_adapter(dim) is not None,
        "error": _load_error,
    }