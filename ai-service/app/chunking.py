# -*- coding: utf-8 -*-
"""中文文本切片：按段落聚合到目标长度，相邻块保留重叠字符"""
from typing import List

from .config import settings


def split_text(text: str, chunk_size: int = None, overlap: int = None) -> List[str]:
    chunk_size = chunk_size or settings.chunk_size
    overlap = overlap or settings.chunk_overlap
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    paragraphs: List[str] = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if len(line) <= chunk_size:
            paragraphs.append(line)
        else:
            # 超长段落（如无换行的长文本）按定长切分，保留重叠
            start = 0
            while start < len(line):
                paragraphs.append(line[start:start + chunk_size])
                start += chunk_size - overlap

    chunks: List[str] = []
    buf = ""
    for p in paragraphs:
        candidate = (buf + "\n" + p).strip() if buf else p
        if len(candidate) <= chunk_size:
            buf = candidate
        else:
            if buf:
                chunks.append(buf)
                tail = buf[-overlap:] if overlap > 0 else ""
                buf = (tail + "\n" + p).strip() if len(tail) + len(p) + 1 <= chunk_size else p
            else:
                buf = p
    if buf:
        chunks.append(buf)

    result = []
    for c in chunks:
        c = c.strip()
        if len(c) >= 10:
            result.append(c)
    return result