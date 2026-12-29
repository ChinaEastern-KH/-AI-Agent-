# -*- coding: utf-8 -*-
"""混合检索 Agent：
- 图谱检索（Neo4j GraphRAG）：识别设备/故障/类别/备件实体，召回关联故障、备件与知识文档；
- 文本知识检索：向量召回（Milvus / 本地向量库）+ 关键词重叠重排，图谱关联文档获得加权，返回带来源的切片；
- 结构化数值查询：识别到具体设备后，直接查询 MySQL device_metric 获取设备运行参数；
- 意图路由结果记录在 routes 中，便于前端展示与调试。
"""
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import kb
from ..db import fetch_metrics
from ..graph import get_graph
from .query_rewrite import RewriteResult

logger = logging.getLogger("aiops.agent.retriever")


@dataclass
class RetrievalResult:
    chunks: List[Dict[str, Any]] = field(default_factory=list)
    metrics: List[Dict[str, Any]] = field(default_factory=list)
    device: Optional[Dict[str, Any]] = None
    routes: List[str] = field(default_factory=list)
    graph_facts: List[Dict[str, Any]] = field(default_factory=list)
    graph_docs: List[str] = field(default_factory=list)


class HybridRetrievalAgent:

    def retrieve(self, rewrite: RewriteResult, top_k: int = 5) -> RetrievalResult:
        routes: List[str] = []
        device = rewrite.device

        # 1) Neo4j 知识图谱增强检索（不可用时自动降级为空结果）
        graph_ctx: Dict[str, Any] = {"enabled": False, "facts": [], "docTitles": []}
        try:
            graph_ctx = get_graph().search(rewrite.original, device)
        except Exception as e:  # pragma: no cover - 防御性
            logger.warning("图谱检索异常，跳过：%s", e)
        boost_titles = set(graph_ctx.get("docTitles") or [])
        if graph_ctx.get("enabled"):
            routes.append(
                f"知识图谱检索：Neo4j 关联 {len(graph_ctx.get('facts') or [])} 条图谱事实、{len(boost_titles)} 篇文档加权"
            )
        elif graph_ctx.get("facts"):
            routes.append(
                f"知识图谱三元组：{len(graph_ctx.get('facts') or [])} 条故障原因/维修方案事实（Neo4j 未连接，使用抽取三元组兜底）、{len(boost_titles)} 篇文档加权"
            )

        # 2) 文本知识检索（向量 + 关键词 + 图谱加权）
        chunks = kb.search_chunks(rewrite.rewritten_query, top_k=top_k, boost_titles=boost_titles, mode="hybrid_graph")
        boosted = sum(1 for c in chunks if c.get("graph_boost"))
        routes.append(
            f"文本知识检索：向量召回 + 关键词重排 + 图谱加权 Top-{top_k}，命中 {len(chunks)} 条知识片段"
            + (f"（其中 {boosted} 条来自图谱关联文档）" if boosted else "")
        )

        # 3) 结构化参数查询
        metrics: List[Dict[str, Any]] = []
        if device:
            all_metrics = fetch_metrics(int(device["id"]))
            filters = rewrite.metric_filters
            if filters:
                selected = [
                    m for m in all_metrics
                    if any(f in str(m.get("metric_name", "")) or f in str(m.get("metric_key", "")) for f in filters)
                ]
                if not selected:
                    selected = all_metrics
            else:
                selected = all_metrics
            metrics = selected
            routes.append(
                f"结构化参数查询：MySQL device_metric（{device['name']}，按意图筛选后返回 {len(metrics)} 项运行参数）"
            )
        else:
            routes.append("结构化参数查询：未识别到具体设备，仅执行文本知识检索")

        return RetrievalResult(
            chunks=chunks, metrics=metrics, device=device, routes=routes,
            graph_facts=graph_ctx.get("facts") or [], graph_docs=list(graph_ctx.get("docTitles") or []),
        )