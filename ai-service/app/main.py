# -*- coding: utf-8 -*-
"""基于 AI Agent 的智能设备运维管理系统 —— AI 诊断服务（FastAPI）
接口：
  GET  /health
  POST /ai/ask                 多 Agent 诊断：查询重写 -> 混合检索 -> 反思生成
  POST /ai/kb/ingest           文档切片、向量化入库
  DELETE /ai/kb/delete/{id}    删除文档向量
  POST /ai/kb/reindex          从 MySQL 重建全部知识索引
  POST /ai/kb/search           纯检索（用于知识库命中测试）
  GET  /ai/stats               运行状态
  GET  /ai/graph/stats         Neo4j 知识图谱统计
  POST /ai/graph/query         图谱检索（实体关联事实 / 关联文档 / 故障 / 备件）
  POST /ai/graph/rebuild       从 MySQL 重建知识图谱
"""
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .agents.generator import ReflectionGenerationAgent
from .agents.query_rewrite import QueryRewriteAgent
from .agents.retriever import HybridRetrievalAgent
from .config import settings
from .db import fetch_device, fetch_docs
from .embeddings import get_embedder
from .graph import get_graph
from .kb import delete_document, index_document, reindex_all, search_chunks
from .llm import get_llm
from .vector_store import get_vector_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger("aiops.main")

query_rewrite_agent = QueryRewriteAgent()
hybrid_retrieval_agent = HybridRetrievalAgent()
generation_agent = ReflectionGenerationAgent()


def init_runtime():
    embedder = get_embedder()
    store = get_vector_store()
    logger.info("Embedder=%s, VectorStore=%s, LLM=%s", embedder.name, store.name, get_llm().mode)
    need_reindex = False
    if store.count() == 0:
        need_reindex = True
    elif store.name == "local-numpy-json":
        try:
            dim = store.matrix.shape[1] if store.matrix.ndim == 2 else 0
            if dim and dim != embedder.dim:
                logger.warning("向量维度不一致（库=%s，模型=%s），自动重建索引", dim, embedder.dim)
                need_reindex = True
        except Exception:
            need_reindex = True
    if need_reindex:
        try:
            docs = fetch_docs()
            if docs:
                result = reindex_all()
                logger.info("启动时自动构建知识索引：%s", result)
        except Exception as e:
            logger.exception("自动构建知识索引失败：%s", e)
    # Neo4j 知识图谱：连接成功但图为空时自动构建
    try:
        graph = get_graph()
        if graph.connected:
            st = graph.brief()
            if int(st.get("nodes") or 0) == 0:
                logger.info("启动时自动构建知识图谱：%s", graph.rebuild())
            else:
                logger.info("Neo4j 知识图谱已加载：nodes=%s relationships=%s", st.get("nodes"), st.get("relationships"))
    except Exception as e:
        logger.warning("启动时初始化知识图谱失败（自动降级）：%s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_runtime()
    yield


app = FastAPI(
    title="基于 AI Agent 的智能设备运维管理系统 · AI 诊断服务",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AskRequest(BaseModel):
    question: str
    device_id: Optional[int] = None
    top_k: Optional[int] = None
    force_extractive: bool = False  # True 时跳过 LLM，走知识库抽取式生成（用于同题对比）


class IngestRequest(BaseModel):
    doc_id: int
    title: str
    source_type: str = "设备手册"
    content: str


class SearchRequest(BaseModel):
    query: str
    top_k: Optional[int] = None
    mode: str = "hybrid"  # vector / hybrid / hybrid_graph（消融评测用；默认 hybrid）


class GraphQueryRequest(BaseModel):
    question: str = ""
    device_id: Optional[int] = None


@app.get("/health")
def health():
    try:
        embedder = get_embedder()
        store = get_vector_store()
        return {
            "status": "ok",
            "service": "aiops-ai-service",
            "embedder": embedder.name,
            "vector_backend": store.name,
            "chunks": store.count(),
            "llm": get_llm().mode,
            "graph": get_graph().brief(),
        }
    except Exception as e:
        return {"status": "degraded", "error": str(e)}


@app.post("/ai/kb/ingest")
def kb_ingest(req: IngestRequest):
    chunks = index_document(req.doc_id, req.title, req.source_type or "设备手册", req.content)
    return {"doc_id": req.doc_id, "count": len(chunks), "chunks": chunks}


@app.delete("/ai/kb/delete/{doc_id}")
def kb_delete(doc_id: int):
    delete_document(doc_id)
    graph_result = None
    try:
        graph_result = get_graph().rebuild()
    except Exception as e:  # 文档已删除，图谱重建失败不影响主流程
        logger.warning("删除文档后重建知识图谱失败：%s", e)
    return {"deleted": True, "doc_id": doc_id, "graph": graph_result}


@app.post("/ai/kb/reindex")
def kb_reindex():
    res = reindex_all()
    try:
        res["graph"] = get_graph().rebuild()
    except Exception as e:
        res["graph"] = {"rebuilt": False, "error": str(e)}
    return res


@app.post("/ai/kb/search")
def kb_search(req: SearchRequest):
    top_k = req.top_k or settings.default_top_k
    mode = req.mode if req.mode in ("vector", "hybrid", "hybrid_graph") else "hybrid"
    start = time.perf_counter()
    boost_titles = None
    if mode == "hybrid_graph":
        try:
            rewrite = query_rewrite_agent.rewrite(req.query, None)
            boost_titles = set(get_graph().search(req.query, rewrite.device).get("docTitles") or [])
        except Exception as e:  # 图谱不可用时退化为纯 hybrid
            logger.warning("检索评测模式图谱增强失败，退化为 hybrid：%s", e)
            boost_titles = set()
    results = search_chunks(req.query, top_k, boost_titles=boost_titles, mode=mode)
    return {
        "query": req.query,
        "mode": mode,
        "graphBoostTitles": sorted(boost_titles or []),
        "topK": top_k,
        "durationMs": int((time.perf_counter() - start) * 1000),
        "results": [
            {
                "rank": i + 1,
                "docId": r.get("doc_id"),
                "title": r.get("title"),
                "sourceType": r.get("source_type"),
                "chunkIndex": r.get("chunk_index"),
                "content": r.get("content"),
                "score": round(float(r.get("score", 0.0)), 4),
                "keywordOverlap": r.get("keyword_overlap"),
                "hybridScore": r.get("hybrid_score"),
                "graphBoost": r.get("graph_boost", 0),
            }
            for i, r in enumerate(results)
        ],
    }


@app.post("/ai/ask")
def ask(req: AskRequest):
    start = time.perf_counter()
    top_k = req.top_k or settings.default_top_k
    question = req.question.strip()
    rewrite = query_rewrite_agent.rewrite(question, req.device_id)
    retrieval = hybrid_retrieval_agent.retrieve(rewrite, top_k)
    if req.force_extractive:
        generation = generation_agent.generate_extractive(question, retrieval)
    else:
        generation = generation_agent.generate(question, rewrite, retrieval)
    duration_ms = int((time.perf_counter() - start) * 1000)
    return {
        "question": question,
        "answer": generation.answer,
        "citations": generation.citations,
        "rewritten_query": rewrite.rewritten_query,
        "route": retrieval.routes,
        "device": retrieval.device,
        "metrics": retrieval.metrics,
        "graph_facts": retrieval.graph_facts,
        "graph_docs": retrieval.graph_docs,
        "mode": generation.mode,
        "duration_ms": duration_ms,
        "top_k": top_k,
    }


@app.get("/ai/graph/stats")
def graph_stats():
    return get_graph().stats()


@app.post("/ai/graph/query")
def graph_query(req: GraphQueryRequest):
    device = fetch_device(int(req.device_id)) if req.device_id else None
    return get_graph().search(req.question, device)


@app.post("/ai/graph/rebuild")
def graph_rebuild():
    return get_graph().rebuild()


@app.get("/ai/stats")
def stats() -> Dict[str, Any]:
    try:
        embedder = get_embedder()
        store = get_vector_store()
        docs = fetch_docs()
        return {
            "embedder": embedder.name,
            "vectorBackend": store.name,
            "chunks": store.count(),
            "docs": len(docs),
            "llm": get_llm().mode,
            "topK": settings.default_top_k,
            "graph": get_graph().brief(),
        }
    except Exception as e:
        return {"error": str(e)}