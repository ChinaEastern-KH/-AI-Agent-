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
  POST /ai/graph/extract       调用 LLM 从知识切片抽取「故障原因/维修方案」三元组
  GET  /ai/graph/triples       查看已抽取的原因/维修方案三元组
  POST /ai/asr                 语音转文字（faster-whisper，本地 CPU）
"""
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .agents.generator import ReflectionGenerationAgent
from .agents.orchestrator import AgentOrchestrator
from .agents.query_rewrite import QueryRewriteAgent
from .agents.retriever import HybridRetrievalAgent
from .asr import asr_status, transcribe_bytes
from .config import settings
from .db import fetch_device, fetch_docs
from .embeddings import get_embedder
from .graph import get_graph
from .kb import delete_document, index_document, reindex_all, search_chunks
from .llm import get_llm
from .lora import lora_status
from .tenant import TenantMiddleware, current_tenant
from .triples import extract_triples, list_triples
from .vector_store import get_vector_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger("aiops.main")

query_rewrite_agent = QueryRewriteAgent()
hybrid_retrieval_agent = HybridRetrievalAgent()
generation_agent = ReflectionGenerationAgent()
orchestrator = AgentOrchestrator(query_rewrite_agent, hybrid_retrieval_agent, generation_agent)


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
# 多租户：从 X-Tenant-Id 请求头解析租户，写入 ContextVar，整条请求链路（含 SSE）生效
app.add_middleware(TenantMiddleware)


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
            "asr": asr_status(),
            "lora": lora_status(embedder.dim),
            "offline": {
                "mode": "local-only" if settings.llm_local_only else "standard",
                "llmLocalOnly": settings.llm_local_only,
                "embeddingLocalFilesOnly": settings.embedding_local_files_only,
                "asrLocalOnly": settings.asr_local_only,
                "vectorBackend": store.name,
                "cloudDependencies": [],
            },
            "tenantId": current_tenant(),
        }
    except Exception as e:
        return {"status": "degraded", "error": str(e)}


@app.post("/ai/asr")
async def asr(file: UploadFile = File(...), prompt: str = Form(""), language: str = Form("")):
    """语音转文字：接收 wav/mp3/m4a/webm 等音频，本地 faster-whisper 转写为简体中文。"""
    try:
        data = await file.read()
        result = transcribe_bytes(data, file.filename or "voice.wav", prompt=prompt or "", language=language or None)
        result["filename"] = file.filename
        return result
    except ValueError as e:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        from fastapi import HTTPException
        logger.exception("语音转写失败：%s", e)
        raise HTTPException(status_code=503, detail=f"语音转写服务暂不可用：{e}")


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
            rewrite = query_rewrite_agent.rewrite(req.query, None, use_llm=False)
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
    result = orchestrator.run(question, req.device_id, top_k, force_extractive=req.force_extractive)
    rewrite, retrieval = result.rewrite, result.retrieval
    duration_ms = int((time.perf_counter() - start) * 1000)
    return {
        "question": question,
        "answer": result.answer,
        "citations": result.citations,
        "rewritten_query": rewrite.rewritten_query,
        "route": retrieval.routes,
        "device": retrieval.device,
        "metrics": retrieval.metrics,
        "graph_facts": retrieval.graph_facts,
        "graph_docs": retrieval.graph_docs,
        "mode": result.mode,
        "reflected": result.reflected,
        "duration_ms": duration_ms,
        "top_k": top_k,
        "agent_trace": result.agent_trace,
        "orchestration": result.orchestration,
    }


@app.post("/ai/ask/stream")
def ask_stream(req: AskRequest):
    """SSE 流式诊断问答：先发 meta（引用/路由/参数），再逐 token 发 delta，最后发 done（完整回答与反思标记）。"""
    start = time.perf_counter()
    top_k = req.top_k or settings.default_top_k
    question = req.question.strip()

    def sse(obj: Dict[str, Any]) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False, default=str)}\n\n"

    def event_stream():
        try:
            ctx = orchestrator.prepare(question, req.device_id, top_k, force_extractive=req.force_extractive)
            rewrite, retrieval, citations = ctx.rewrite, ctx.retrieval, ctx.citations
            llm = get_llm()

            base_meta = {
                "question": question,
                "citations": citations,
                "rewritten_query": rewrite.rewritten_query,
                "route": retrieval.routes,
                "device": retrieval.device,
                "metrics": retrieval.metrics,
                "graph_facts": retrieval.graph_facts,
                "graph_docs": retrieval.graph_docs,
                "top_k": top_k,
                "agent_trace": orchestrator.trace_dicts(ctx),
                "orchestration": orchestrator.meta(ctx),
            }

            use_extractive = req.force_extractive or not llm.available
            initial_mode = ("extractive（抽取式流式输出）" if req.force_extractive
                            else ("llm-pending" if llm.available else "extractive-fallback（未配置或不可用 LLM，分片流式）"))
            meta_payload = dict(base_meta)
            meta_payload.update({"type": "meta", "mode": initial_mode})
            yield sse(meta_payload)

            if use_extractive:
                if req.force_extractive:
                    result = orchestrator.finalize_extractive(
                        ctx, mode="extractive（抽取式流式输出）", status="done", reason="force_extractive")
                else:
                    result = orchestrator.finalize_extractive(
                        ctx, mode="extractive-fallback（未配置或不可用 LLM，分片流式）",
                        status="fallback", reason="llm_unavailable")
                full_text = result.answer
                step = 12
                for i in range(0, len(full_text), step):
                    chunk = full_text[i:i + step]
                    yield sse({"type": "delta", "delta": chunk})
                    time.sleep(0.018)
            else:
                user_input = generation_agent.build_llm_input(question, rewrite, retrieval)
                parts: List[str] = []
                for tok in llm.stream_complete(user_input):
                    parts.append(tok)
                    yield sse({"type": "delta", "delta": tok})
                raw = "".join(parts).strip()
                if not raw:
                    result = orchestrator.finalize_extractive(
                        ctx, mode="extractive-fallback（LLM 流式为空，分片输出）",
                        status="fallback", reason="stream_empty")
                    full_text = result.answer
                    for i in range(0, len(full_text), 12):
                        yield sse({"type": "delta", "delta": full_text[i:i + 12]})
                        time.sleep(0.018)
                else:
                    result = orchestrator.finalize_llm(ctx, raw, llm)
                    full_text = result.answer
                    if full_text != raw:
                        yield sse({"type": "replace", "content": full_text})

            duration_ms = int((time.perf_counter() - start) * 1000)
            done_payload = {
                "type": "done",
                "answer": full_text,
                "mode": result.mode,
                "duration_ms": duration_ms,
                "reflected": result.reflected,
                **base_meta,
                "citations": result.citations,
                "agent_trace": result.agent_trace,
                "orchestration": result.orchestration,
            }
            yield sse(done_payload)
        except Exception as e:
            logger.exception("流式问答失败：%s", e)
            yield sse({"type": "error", "message": f"流式生成异常：{e}"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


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


@app.post("/ai/graph/extract")
def graph_extract(max_workers: int = 4):
    """调用 LLM 从当前租户知识切片中抽取「故障原因 / 维修方案」三元组并入库 knowledge_triple。"""
    return extract_triples(max_workers=max_workers)


@app.get("/ai/graph/triples")
def graph_triples(fault: Optional[str] = None):
    return list_triples(fault=fault)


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
            "asr": asr_status(),
            "lora": lora_status(embedder.dim),
            "tenantId": current_tenant(),
        }
    except Exception as e:
        return {"error": str(e)}