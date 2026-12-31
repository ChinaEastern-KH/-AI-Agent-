# -*- coding: utf-8 -*-
"""知识图谱「故障原因 / 维修方案」三元组抽取（LLM 自动抽取 + 入库 knowledge_triple）。

流程：
1. 读取当前租户的知识切片（knowledge_chunk）与历史工单故障类型词表；
2. 按文档分片批处理调用大模型（DeepSeek 等 OpenAI 兼容接口），要求只输出 JSON：
   [{"fault": "故障类型", "cause": "可能原因", "solution": "维修方案", "evidence": "原文依据"}]
3. 解析（容错 markdown 代码块 / 前后解释文字）、去重、写入 knowledge_triple；
4. graph.py 重建图谱时读取该表，生成 Cause / Solution 节点与 FAULT_CAUSED_BY / FAULT_SOLVED_BY 关系；
   Neo4j 未连接时也直接用该表作为「三元组事实」注入问答。

表由后端 SchemaUpgradeRunner 创建；本模块也会在首次使用时 CREATE TABLE IF NOT EXISTS 兜底。
"""
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .config import settings
from .db import execute, query_all
from .llm import get_llm
from .tenant import current_tenant

logger = logging.getLogger("aiops.triples")

DDL = """
CREATE TABLE IF NOT EXISTS knowledge_triple (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  tenant_id BIGINT NOT NULL DEFAULT 1,
  doc_id BIGINT DEFAULT NULL,
  chunk_id BIGINT DEFAULT NULL,
  fault_name VARCHAR(100) NOT NULL,
  cause VARCHAR(500) DEFAULT NULL,
  solution VARCHAR(500) DEFAULT NULL,
  evidence VARCHAR(500) DEFAULT NULL,
  method VARCHAR(40) DEFAULT 'llm',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_triple_tenant_fault (tenant_id, fault_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱三元组：故障-原因-维修方案（LLM 抽取）'
"""

SYSTEM_PROMPT = (
    "你是工业设备运维知识图谱抽取助手。根据给定的设备手册/检修规程/历史维修案例片段，抽取"
    "「故障现象 → 可能原因 → 维修方案」结构化知识。要求：\n"
    "1. 只输出一个 JSON 数组，不要输出 markdown 代码块、解释或多余文字；\n"
    "2. 数组每个元素形如 {\"fault\":\"故障类型(简短，如 排气温度过高/轴承过热/异响漏油)\","
    "\"cause\":\"一条具体原因(不超过60字)\",\"solution\":\"一条对应维修处理方案(不超过80字)\","
    "\"evidence\":\"原文关键短语(不超过40字)\"}；\n"
    "3. 一个故障可输出多条（每条一个 cause+solution 组合），只抽片段中明确写到的内容，不要编造；\n"
    "4. 尽量把故障类型归到给定的候选故障词表；没有对应项时用简短规范名称；\n"
    "5. 片段若只是纯参数表、点检周期而无故障因果，输出 []。"
)


def ensure_table():
    execute(DDL)


def _parse_items(raw: str) -> List[Dict[str, str]]:
    if not raw:
        return []
    text = raw.strip()
    # 去掉 ```json ... ``` 代码块围栏
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    items = None
    try:
        items = json.loads(text)
    except Exception:
        m = re.search(r"\[[\s\S]*\]", text)
        if m:
            try:
                items = json.loads(m.group(0))
            except Exception:
                items = None
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        fault = str(it.get("fault") or "").strip()[:80]
        cause = str(it.get("cause") or "").strip()[:450]
        solution = str(it.get("solution") or "").strip()[:450]
        evidence = str(it.get("evidence") or "").strip()[:450]
        if fault and (cause or solution):
            out.append({"fault": fault, "cause": cause, "solution": solution, "evidence": evidence})
    return out


def _extract_batch(title: str, chunks: List[Dict[str, Any]], fault_vocab: List[str]) -> List[Dict[str, Any]]:
    llm = get_llm()
    if not llm.available:
        return []
    user_input = (
        f"文档：《{title}》\n"
        f"候选故障词表：{'、'.join(fault_vocab[:40]) if fault_vocab else '（无，可自行归纳）'}\n"
        + "\n".join(f"【片段 {c['chunk_index']}】{c['content']}" for c in chunks)
        + "\n\n请输出 JSON 数组："
    )
    raw = llm.complete_with_prompt(SYSTEM_PROMPT, user_input)
    items = _parse_items(raw or "")
    for it in items:
        it["doc_id"] = chunks[0]["doc_id"]
        it["chunk_id"] = chunks[0]["id"]
    return items


def extract_triples(tenant_id: Optional[int] = None, max_workers: int = 4, replace: bool = True) -> Dict[str, Any]:
    """调用 LLM 从当前租户知识切片中抽取故障原因/维修方案三元组并写入 knowledge_triple。"""
    tid = int(tenant_id) if tenant_id else current_tenant()
    start = time.time()
    llm = get_llm()
    if not llm.available:
        return {"ok": False, "error": "LLM 未配置或不可用，无法进行大模型抽取", "tenantId": tid}
    ensure_table()
    chunks = query_all(
        "SELECT c.id, c.doc_id, c.chunk_index, c.content, d.title FROM knowledge_chunk c "
        "JOIN knowledge_doc d ON d.id = c.doc_id WHERE c.tenant_id = %s ORDER BY c.doc_id, c.chunk_index",
        (tid,))
    if not chunks:
        return {"ok": False, "error": "当前租户知识库没有切片，请先重建索引", "tenantId": tid}
    try:
        vocab_rows = query_all(
            "SELECT DISTINCT fault_type FROM work_order WHERE tenant_id = %s AND status = '已归档' "
            "AND fault_type IS NOT NULL AND fault_type <> ''", (tid,))
        vocab = [r["fault_type"] for r in vocab_rows]
    except Exception:
        vocab = []

    # 按文档分组，每 2 个切片组成一个批次
    by_doc: Dict[int, Dict[str, Any]] = {}
    for c in chunks:
        d = by_doc.setdefault(int(c["doc_id"]), {"title": c["title"], "chunks": []})
        d["chunks"].append(c)
    batches = []
    for doc_id, d in by_doc.items():
        cs = d["chunks"]
        for i in range(0, len(cs), 2):
            batches.append((d["title"], cs[i:i + 2]))

    all_items: List[Dict[str, Any]] = []
    failed_batches = 0
    with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as pool:
        futures = [pool.submit(_extract_batch, title, cs, vocab) for title, cs in batches]
        for f in futures:
            try:
                all_items.extend(f.result())
            except Exception as e:
                failed_batches += 1
                logger.warning("三元组批次抽取失败：%s", e)

    # 去重（故障 + 原因 + 方案）
    seen = set()
    rows = []
    for it in all_items:
        key = (it["fault"], it.get("cause", ""), it.get("solution", ""))
        if key in seen:
            continue
        seen.add(key)
        rows.append((tid, it.get("doc_id"), it.get("chunk_id"), it["fault"], it.get("cause") or None,
                     it.get("solution") or None, it.get("evidence") or None, f"llm:{settings.llm_model}"))

    if replace:
        # 保留运维经验案例发布时写入的人工审核三元组（method='工单复盘'），只重建 LLM 抽取的三元组
        execute("DELETE FROM knowledge_triple WHERE tenant_id = %s AND COALESCE(method, '') <> '工单复盘'", (tid,))
    if rows:
        from .db import execute_many
        execute_many(
            "INSERT INTO knowledge_triple (tenant_id, doc_id, chunk_id, fault_name, cause, solution, evidence, method) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", rows)

    faults = sorted({r[3] for r in rows})
    result = {
        "ok": True,
        "tenantId": tid,
        "llm": llm.mode,
        "chunks": len(chunks),
        "batches": len(batches),
        "failedBatches": failed_batches,
        "itemsRaw": len(all_items),
        "triples": len(rows),
        "faults": len(faults),
        "faultNames": faults[:40],
        "durationMs": int((time.time() - start) * 1000),
    }
    logger.info("LLM 三元组抽取完成：%s", result)
    return result


def list_triples(fault: Optional[str] = None, tenant_id: Optional[int] = None) -> Dict[str, Any]:
    tid = int(tenant_id) if tenant_id else current_tenant()
    try:
        ensure_table()
        if fault:
            rows = query_all(
                "SELECT t.id, t.doc_id, t.fault_name, t.cause, t.solution, t.evidence, t.method, t.created_at, "
                "d.title AS doc_title FROM knowledge_triple t LEFT JOIN knowledge_doc d ON d.id = t.doc_id "
                "WHERE t.tenant_id = %s AND (t.fault_name LIKE %s OR t.cause LIKE %s OR t.solution LIKE %s) "
                "ORDER BY t.id", (tid, f"%{fault}%", f"%{fault}%", f"%{fault}%"))
        else:
            rows = query_all(
                "SELECT t.id, t.doc_id, t.fault_name, t.cause, t.solution, t.evidence, t.method, t.created_at, "
                "d.title AS doc_title FROM knowledge_triple t LEFT JOIN knowledge_doc d ON d.id = t.doc_id "
                "WHERE t.tenant_id = %s ORDER BY t.id", (tid,))
        faults = sorted({r["fault_name"] for r in rows})
        return {"tenantId": tid, "total": len(rows), "faults": faults, "items": rows}
    except Exception as e:
        return {"tenantId": tid, "total": 0, "faults": [], "items": [], "error": str(e)}