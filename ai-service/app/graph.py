# -*- coding: utf-8 -*-
"""Neo4j 知识图谱（GraphRAG 增强检索）：
- 从 MySQL 的设备台账、设备类别、历史已归档工单（故障类型 + 备件消耗）、知识文档、备件构建实体关系图；
- 节点：DeviceCategory / Device / Fault / Part / Document
- 关系：BELONGS_TO、HAS_FAULT、OCCURS_ON、RESOLVED_BY、MENTIONS
- 检索：识别问题中的设备 / 故障 / 类别 / 备件实体，沿 1~2 跳关系召回关联故障、备件与知识文档，
  为向量检索提供文档加权（graph boost）并把结构化图谱事实注入生成上下文。
- Neo4j 不可用时自动降级：图谱增强静默关闭，不影响原有 RAG 链路。
"""
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .config import settings
from .db import query_all

logger = logging.getLogger("aiops.graph")

# 设备类别 -> 文档中常见叫法（用于 Document -[:MENTIONS]-> DeviceCategory）
CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "COMPRESSOR": ["空压机", "螺杆式空压机"],
    "MACHINE": ["数控车床", "数控铣床", "机床"],
    "PUMP": ["离心泵", "循环泵"],
    "CONVEYOR": ["皮带输送机", "输送带", "输送机"],
    "INJECTION": ["注塑机"],
    "FAN": ["冷却塔风机", "冷水机组", "风机"],
    "ROBOT": ["机器人"],
    "ELECTRIC": ["配电柜", "低压配电"],
    "ENVIRONMENT": ["布袋除尘器", "除尘器"],
}

# 故障类型词表：用于把「风机异响」「主轴异响」「异响漏油」等拆成可匹配的领域词
FAULT_TERMS = [
    "排气温度", "油温", "轴承", "振动", "高压", "压差", "跑偏", "打滑", "主轴", "伺服",
    "喷嘴", "密封", "流量", "异响", "漏油", "跳闸", "风机", "托辊", "锁模", "精度",
    "关节", "碰撞", "皮带", "温度", "压力",
]

# 个别故障类型的语义别名（命中任意一个词即认为文档/问题与该故障相关）
FAULT_ALIASES: Dict[str, List[str]] = {
    "温度异常": ["排气温度", "温度过高", "超温", "排气温度过高"],
    "加工精度": ["加工尺寸", "加工精度", "尺寸超差", "表面粗糙度"],
    "轴承过热": ["轴承过热", "轴承温度", "轴承发热"],
    "高压报警": ["高压报警", "冷凝压力"],
    "振动大": ["振动", "振动烈度", "振动超标"],
    "压差异常": ["压差"],
}


def _fault_terms(name: str) -> Tuple[List[str], bool]:
    """返回 (匹配词列表, 是否为别名规则)。别名规则命中任意词即可；普通规则要求全部词同时出现。"""
    if name in FAULT_ALIASES:
        return FAULT_ALIASES[name], True
    terms = [t for t in FAULT_TERMS if t in name]
    if not terms:
        return [name], True
    return terms, False


def fault_matches_text(name: str, text: str) -> bool:
    if not text:
        return False
    if name in text:
        return True
    terms, is_alias = _fault_terms(name)
    if is_alias:
        return any(t in text for t in terms)
    return all(t in text for t in terms)


def question_faults(name: str, question: str) -> bool:
    if not question:
        return False
    if name in question:
        return True
    terms, _ = _fault_terms(name)
    return any(t in question for t in terms)


class KnowledgeGraph:

    def __init__(self):
        self.enabled = bool(settings.graph_enabled)
        self.uri = settings.neo4j_uri
        self.driver = None
        self.error: Optional[str] = None
        self.backend = "neo4j-harness" if "7687" in self.uri or "127.0.0.1" in self.uri or "localhost" in self.uri else "neo4j"
        if not self.enabled:
            return
        try:
            from neo4j import GraphDatabase

            auth = (settings.neo4j_user, settings.neo4j_password) if settings.neo4j_password else None
            self.driver = GraphDatabase.driver(self.uri, auth=auth, connection_timeout=3)
            self.driver.verify_connectivity()
            logger.info("Neo4j 知识图谱已连接：%s", self.uri)
        except Exception as e:
            logger.warning("Neo4j 不可用，知识图谱增强降级关闭：%s", e)
            self.error = str(e)
            self.driver = None

    @property
    def connected(self) -> bool:
        return self.driver is not None

    # ------------------------------------------------------------------ 状态
    def brief(self) -> Dict[str, Any]:
        if not self.connected:
            return {"enabled": self.enabled, "connected": False, "backend": self.backend, "uri": self.uri, "error": self.error}
        try:
            with self.driver.session() as s:
                nodes = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]
                rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            return {"enabled": True, "connected": True, "backend": self.backend, "uri": self.uri, "nodes": nodes, "relationships": rels}
        except Exception as e:
            return {"enabled": True, "connected": False, "backend": self.backend, "uri": self.uri, "error": str(e)}

    def stats(self) -> Dict[str, Any]:
        if not self.connected:
            return {"enabled": self.enabled, "connected": False, "backend": self.backend, "uri": self.uri, "error": self.error}
        try:
            with self.driver.session() as s:
                labels = {r["label"]: r["c"] for r in s.run(
                    "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS c ORDER BY c DESC")}
                types = {r["t"]: r["c"] for r in s.run(
                    "MATCH ()-[r]->() UNWIND type(r) AS t RETURN t, count(*) AS c ORDER BY c DESC")}
            out = self.brief()
            out.update({"labels": labels, "relationTypes": types,
                        "nodes": sum(labels.values()), "relationships": sum(types.values())})
            return out
        except Exception as e:
            return {"enabled": True, "connected": False, "backend": self.backend, "uri": self.uri, "error": str(e)}

    # ------------------------------------------------------------------ 构建
    def rebuild(self) -> Dict[str, Any]:
        if not self.connected:
            return {"rebuilt": False, "reason": "Neo4j 未连接", "error": self.error}
        docs = query_all("SELECT id, title, source_type, content FROM knowledge_doc ORDER BY id")
        categories = query_all("SELECT id, code, name FROM device_category ORDER BY id")
        devices = query_all(
            "SELECT id, device_no, name, model, location, status, category_id FROM device ORDER BY id")
        parts = query_all("SELECT id, part_no, name, model FROM spare_part ORDER BY id")
        dev_faults = query_all(
            "SELECT device_id, fault_type, COUNT(*) AS c FROM work_order "
            "WHERE status = '已归档' AND fault_type IS NOT NULL AND fault_type <> '' "
            "GROUP BY device_id, fault_type")
        fault_parts = query_all(
            "SELECT wo.fault_type AS fault_type, wp.part_id AS part_id, wp.part_name AS part_name, COUNT(*) AS c "
            "FROM work_order wo JOIN work_order_part wp ON wp.order_id = wo.id "
            "WHERE wo.status = '已归档' AND wo.fault_type IS NOT NULL AND wo.fault_type <> '' "
            "GROUP BY wo.fault_type, wp.part_id, wp.part_name")

        dev_cat = {int(d["id"]): int(d["category_id"]) for d in devices}
        fault_names = sorted({r["fault_type"] for r in dev_faults})
        fault_set = set(fault_names)

        # 文档提及的故障：按故障词表匹配（排除“历史案例汇编”式全命中导致的噪声由匹配规则本身控制）
        doc_texts = {int(d["id"]): (d.get("title") or "") + "\n" + (d.get("content") or "") for d in docs}
        doc_fault_rows = []
        for d in docs:
            text = doc_texts[int(d["id"])]
            for f in fault_names:
                if fault_matches_text(f, text):
                    doc_fault_rows.append({"doc_id": int(d["id"]), "fault": f})

        doc_cat_rows = []
        cat_kw = {}
        for c in categories:
            kws = CATEGORY_KEYWORDS.get(c["code"], []) + [c["name"]]
            cat_kw[int(c["id"])] = kws
        for d in docs:
            text = doc_texts[int(d["id"])]
            for c in categories:
                if any(kw and kw in text for kw in cat_kw[int(c["id"])]):
                    doc_cat_rows.append({"doc_id": int(d["id"]), "category_id": int(c["id"])})

        doc_part_rows = []
        for d in docs:
            text = doc_texts[int(d["id"])]
            for p in parts:
                name = p.get("name") or ""
                model = p.get("model") or ""
                if (name and name in text) or (model and len(model) >= 3 and model in text):
                    doc_part_rows.append({"doc_id": int(d["id"]), "part_id": int(p["id"])})

        fault_cat_rows = []
        seen = set()
        for r in dev_faults:
            key = (r["fault_type"], dev_cat.get(int(r["device_id"])))
            if key[1] is None or key in seen:
                continue
            seen.add(key)
            fault_cat_rows.append({"fault": key[0], "category_id": key[1]})

        fp_rows = [{"fault": r["fault_type"], "part_id": int(r["part_id"]), "count": int(r["c"])} for r in fault_parts
                   if r["fault_type"] in fault_set]

        with self.driver.session() as s:
            s.run("MATCH (n) DETACH DELETE n")
            if categories:
                s.run("UNWIND $rows AS r CREATE (:DeviceCategory {id: r.id, code: r.code, name: r.name})", rows=[
                    {"id": int(c["id"]), "code": c["code"], "name": c["name"]} for c in categories])
            if devices:
                s.run("UNWIND $rows AS r CREATE (:Device {id: r.id, device_no: r.device_no, name: r.name, "
                      "model: r.model, location: r.location, status: r.status})", rows=[
                    {"id": int(d["id"]), "device_no": d["device_no"], "name": d["name"], "model": d.get("model"),
                     "location": d.get("location"), "status": d.get("status")} for d in devices])
            if docs:
                s.run("UNWIND $rows AS r CREATE (:Document {id: r.id, title: r.title, source_type: r.source_type})", rows=[
                    {"id": int(d["id"]), "title": d["title"], "source_type": d.get("source_type")} for d in docs])
            if fault_names:
                s.run("UNWIND $rows AS r CREATE (:Fault {name: r.name})", rows=[{"name": n} for n in fault_names])
            if parts:
                s.run("UNWIND $rows AS r CREATE (:Part {id: r.id, part_no: r.part_no, name: r.name, model: r.model})", rows=[
                    {"id": int(p["id"]), "part_no": p["part_no"], "name": p["name"], "model": p.get("model")} for p in parts])
            if devices:
                s.run("UNWIND $rows AS r MATCH (d:Device {id: r.device_id}), (c:DeviceCategory {id: r.category_id}) "
                      "CREATE (d)-[:BELONGS_TO]->(c)", rows=[
                    {"device_id": int(d["id"]), "category_id": int(d["category_id"])} for d in devices])
            if dev_faults:
                s.run("UNWIND $rows AS r MATCH (d:Device {id: r.device_id}), (f:Fault {name: r.fault}) "
                      "CREATE (d)-[:HAS_FAULT {count: r.count}]->(f)", rows=[
                    {"device_id": int(r["device_id"]), "fault": r["fault_type"], "count": int(r["c"])} for r in dev_faults])
            if fault_cat_rows:
                s.run("UNWIND $rows AS r MATCH (f:Fault {name: r.fault}), (c:DeviceCategory {id: r.category_id}) "
                      "CREATE (f)-[:OCCURS_ON]->(c)", rows=fault_cat_rows)
            if fp_rows:
                s.run("UNWIND $rows AS r MATCH (f:Fault {name: r.fault}), (p:Part {id: r.part_id}) "
                      "CREATE (f)-[:RESOLVED_BY {count: r.count}]->(p)", rows=fp_rows)
            if doc_fault_rows:
                s.run("UNWIND $rows AS r MATCH (d:Document {id: r.doc_id}), (f:Fault {name: r.fault}) "
                      "CREATE (d)-[:MENTIONS {kind: '故障'}]->(f)", rows=doc_fault_rows)
            if doc_cat_rows:
                s.run("UNWIND $rows AS r MATCH (d:Document {id: r.doc_id}), (c:DeviceCategory {id: r.category_id}) "
                      "CREATE (d)-[:MENTIONS {kind: '设备类别'}]->(c)", rows=doc_cat_rows)
            if doc_part_rows:
                s.run("UNWIND $rows AS r MATCH (d:Document {id: r.doc_id}), (p:Part {id: r.part_id}) "
                      "CREATE (d)-[:MENTIONS {kind: '备件'}]->(p)", rows=doc_part_rows)

        brief = self.brief()
        result = {
            "rebuilt": True,
            "nodes": brief.get("nodes", 0),
            "relationships": brief.get("relationships", 0),
            "faults": len(fault_names),
            "documents": len(docs),
            "devices": len(devices),
            "parts": len(parts),
            "docFaultLinks": len(doc_fault_rows),
            "docCategoryLinks": len(doc_cat_rows),
            "docPartLinks": len(doc_part_rows),
        }
        logger.info("Neo4j 知识图谱重建完成：%s", result)
        return result

    # ------------------------------------------------------------------ 检索
    def search(self, question: str, device: Optional[Dict[str, Any]] = None, max_faults: int = 6) -> Dict[str, Any]:
        """图谱增强检索：返回图谱事实（facts）、关联文档标题（docTitles）、故障、备件。"""
        empty = {"enabled": bool(self.connected), "facts": [], "docTitles": [], "faults": [], "parts": []}
        if not self.connected:
            return empty
        q = (question or "").strip()
        try:
            with self.driver.session() as s:
                facts: List[Dict[str, str]] = []
                doc_titles: List[str] = []
                fault_names: List[str] = []
                part_names: List[str] = []

                def add_fact(subject: str, relation: str, obj: str):
                    if obj and obj not in (None, "None") and len(facts) < 14:
                        facts.append({"subject": subject, "relation": relation, "object": obj})

                def collect_fault(fname: str, prefix: str = ""):
                    if fname in fault_names:
                        return
                    fault_names.append(fname)
                    rec = s.run(
                        "MATCH (f:Fault {name: $name}) "
                        "OPTIONAL MATCH (doc:Document)-[:MENTIONS]->(f) "
                        "OPTIONAL MATCH (f)-[:RESOLVED_BY]->(p:Part) "
                        "RETURN collect(DISTINCT doc.title) AS docs, collect(DISTINCT p.name) AS parts",
                        name=fname).single()
                    docs = [d for d in (rec["docs"] or []) if d] if rec else []
                    ps = [p for p in (rec["parts"] or []) if p] if rec else []
                    for t in docs:
                        if t not in doc_titles:
                            doc_titles.append(t)
                    for p in ps:
                        if p not in part_names:
                            part_names.append(p)
                    if docs:
                        add_fact(prefix + fname, "参考文档", "《" + "》《".join(docs[:3]) + "》")
                    if ps:
                        add_fact(prefix + fname, "常用备件", "、".join(ps[:4]))

                # 1) 设备种子：设备 -> 类别 / 历史故障；类别 -> 常见故障
                if device and device.get("device_no"):
                    rec = s.run(
                        "MATCH (d:Device {device_no: $no})-[:BELONGS_TO]->(c:DeviceCategory) "
                        "OPTIONAL MATCH (d)-[h:HAS_FAULT]->(f:Fault) "
                        "OPTIONAL MATCH (c)<-[:OCCURS_ON]-(cf:Fault) "
                        "RETURN d.name AS dname, c.name AS cname, "
                        "collect(DISTINCT {name: f.name, count: h.count}) AS dfaults, "
                        "collect(DISTINCT cf.name) AS cfaults",
                        no=device["device_no"]).single()
                    if rec:
                        dname = rec["dname"]
                        add_fact(dname, "属于设备类别", rec["cname"])
                        df = [x for x in (rec["dfaults"] or []) if x and x.get("name")]
                        df.sort(key=lambda x: -(x.get("count") or 0))
                        for x in df[:4]:
                            add_fact(dname, "历史故障", f"{x['name']}（{x.get('count') or 0} 次）")
                            collect_fault(x["name"])
                        for n in (rec["cfaults"] or []):
                            if n and n not in fault_names and len(fault_names) < max_faults:
                                collect_fault(n)

                # 2) 问题中直接提到的故障 / 类别
                all_faults = [r["name"] for r in s.run("MATCH (f:Fault) RETURN f.name AS name")]
                for f in all_faults:
                    if question_faults(f, q):
                        collect_fault(f)

                cats = s.run("MATCH (c:DeviceCategory) RETURN c.code AS code, c.name AS name").data()
                for c in cats:
                    kws = CATEGORY_KEYWORDS.get(c["code"], []) + [c["name"]]
                    if any(k and k in q for k in kws):
                        recs = s.run(
                            "MATCH (f:Fault)-[:OCCURS_ON]->(c:DeviceCategory {code: $code}) "
                            "OPTIONAL MATCH (f)<-[h:HAS_FAULT]-(:Device) "
                            "RETURN f.name AS name, count(h) AS c ORDER BY c DESC LIMIT 3",
                            code=c["code"]).data()
                        for r in recs:
                            if r["name"] not in fault_names and len(fault_names) < max_faults:
                                collect_fault(r["name"], prefix="")

                # 3) 问题中提到的备件
                for p in s.run("MATCH (p:Part) RETURN p.name AS name, p.model AS model").data():
                    if p["name"] and p["name"] in q:
                        if p["name"] not in part_names:
                            part_names.append(p["name"])
                        linked = s.run(
                            "MATCH (f:Fault)-[:RESOLVED_BY]->(p:Part {name: $name}) RETURN f.name AS f LIMIT 3",
                            name=p["name"]).data()
                        for r in linked:
                            add_fact(p["name"], "可处理故障", r["f"])

                # 4) 同类设备活跃告警? 不查 MySQL，保持图谱纯图查询
                return {
                    "enabled": True,
                    "facts": facts,
                    "docTitles": doc_titles,
                    "faults": fault_names,
                    "parts": part_names,
                }
        except Exception as e:
            logger.warning("Neo4j 图谱检索失败，本次跳过图谱增强：%s", e)
            return {"enabled": False, "facts": [], "docTitles": [], "faults": [], "parts": [], "error": str(e)}


_graph: Optional[KnowledgeGraph] = None


def get_graph() -> KnowledgeGraph:
    global _graph
    if _graph is None:
        _graph = KnowledgeGraph()
    return _graph