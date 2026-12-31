# -*- coding: utf-8 -*-
"""
运维经验沉淀（P0）与反馈驱动学习闭环（P1）端到端测试。

覆盖：
  A. 工单归档自动生成经验卡 -> 工程师补充根因/步骤 -> 提交 -> 退回重提 -> 审核发布到知识库与图谱
     -> 已发布案例自动进入样本池（自动采纳）-> AI 问答可检索引用 -> 已发布修订同步知识库/样本
  B. AI 回答反馈（采纳 / 纠正 / 无用-拒答 / 无用-待改进 / 同消息重复反馈更新）与权限
  C. 风险提醒处理/忽略 -> 风险校准样本
  D. 样本池审核（采纳/驳回/编辑重置）与离线导出 SFT / 拒答 / 风险 JSONL 校验
  E. 模型迭代版本台账：登记 -> 评测指标 -> 待发布 -> 发布 -> 发布新版本 -> 回滚 -> 历史只读
  F. 概览统计与角色权限

用法：python scripts/learning_closure_test.py
测试结束后会清理全部新增数据（含知识库文档/Milvus 向量、Neo4j 图谱重建、导出文件），恢复基线。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pymysql

BASE = "http://127.0.0.1:8080"
API = BASE + "/api"
PWD = "123456"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFUSAL_ANSWER = "当前知识库没有可核实的依据，无法给出可靠处理结论。请补充设备手册、检修规程或咨询现场专业工程师后再操作。"

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f"  -- {detail}" if detail and not cond else ""))


def call(method, path, token=None, body=None, timeout=240, accept="application/json"):
    url = API + urllib.parse.quote(path, safe="/?=&,")
    data = None
    headers = {"Accept": accept}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "json" in ctype:
                j = json.loads(raw.decode("utf-8"))
                return j.get("code"), j.get("message"), j.get("data")
            return resp.status, ctype, raw
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw.decode("utf-8"))
            return j.get("code"), j.get("message"), j.get("data")
        except Exception:
            return e.code, raw.decode("utf-8", "ignore")[:200], None


def ok(name, r, cond=None):
    code, msg, data = r
    passed = code == 200 and (cond is None or cond(data))
    check(name, passed, f"code={code} msg={msg}")
    return data


def err(name, r, expect=None):
    code, msg, data = r
    passed = code != 200 and code != 0 and (expect is None or code == expect)
    check(name, passed, f"期望失败(码{expect or '非200'}) 实际 code={code} msg={msg}")
    return code, msg


def login(u, p=PWD):
    return call("POST", "/auth/login", None, {"username": u, "password": p})


def db():
    return pymysql.connect(host="127.0.0.1", port=3307, user="root", password="", database="ai_ops",
                           charset="utf8mb4", autocommit=True)


def q_all(sql, args=None):
    conn = db()
    try:
        cur = conn.cursor(pymysql.cursors.DictCursor)
        cur.execute(sql, args or ())
        return cur.fetchall()
    finally:
        conn.close()


def q_one(sql, args=None):
    rows = q_all(sql, args)
    return rows[0] if rows else None


def q_exec(sql, args=None):
    conn = db()
    try:
        cur = conn.cursor()
        cur.execute(sql, args or ())
    finally:
        conn.close()


def _redis_del(key, host="127.0.0.1", port=6379, dbid=5):
    try:
        import socket
        with socket.create_connection((host, port), timeout=3) as s:
            def cmd(*parts):
                buf = f"*{len(parts)}\r\n".encode()
                for p in parts:
                    b = str(p).encode("utf-8")
                    buf += f"${len(b)}\r\n".encode() + b + b"\r\n"
                s.sendall(buf)
                return s.recv(256)
            cmd("SELECT", dbid)
            cmd("DEL", key)
    except Exception:
        pass


def max_id(table):
    row = q_one(f"SELECT COALESCE(MAX(id),0) AS m FROM {table}")
    return int(row["m"]) if row else 0


# ---------- 测试前快照 ----------
T = {}
for u in ["admin", "dispatcher", "engineer", "engineer2", "operator", "operator2"]:
    code, msg, data = login(u)
    if code != 200 or not data:
        print(f"登录失败 {u}: {code} {msg}")
        sys.exit(1)
    T[u] = data["token"]
ADM, DIS, ENG, ENG2, OPR, OPR2 = (T[u] for u in ["admin", "dispatcher", "engineer", "engineer2", "operator", "operator2"])

START = {t: max_id(t) for t in [
    "work_order", "notification", "device", "device_risk_alert", "risk_feedback",
    "knowledge_doc", "knowledge_chunk", "knowledge_triple", "ai_conversation", "ai_message",
    "ops_case", "ai_feedback", "learning_sample", "model_iteration", "alert_record",
    "device_metric", "device_telemetry"
]}
BASE_DEV5_STATUS = q_one("SELECT status FROM device WHERE id=5")["status"]
st0 = call("GET", "/ai/status", ADM)[2] or {}
BASE_CHUNKS = st0.get("chunks")
BASE_DOCS = st0.get("docs")
BASE_GRAPH = st0.get("graph") or {}
print(f"基线: docs={BASE_DOCS} chunks={BASE_CHUNKS} graph={BASE_GRAPH.get('nodes')}/{BASE_GRAPH.get('relationships')}")

STATE = {
    "order_id": None, "order_no": None, "case_id": None, "kb_doc_id": None,
    "conv_id": None, "risk_device_ids": [], "risk_alert_ids": [], "export_files": [],
    "iteration_ids": []
}
STAMP = time.strftime("%H%M%S") + str(int(time.time() * 1000) % 1000)
TITLE = f"LC经验验证-主轴异响{STAMP}"


def cleanup():
    print("\n========== 清理测试数据 ==========")
    # 1) 知识库文档走 API 删除，确保 Milvus 向量同步清理
    kb_id = STATE.get("kb_doc_id")
    if kb_id:
        try:
            call("DELETE", f"/knowledge/docs/{kb_id}", ADM, timeout=60)
        except Exception as e:
            print("   API 删除知识文档异常:", e)
    # 2) 删除导出的 JSONL 文件
    for p in STATE.get("export_files", []):
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception as e:
            print("   删除导出文件失败:", p, e)
    # 3) 数据库清理（按起始最大 ID + 测试设备前缀）
    conn = db()
    try:
        cur = conn.cursor()
        if kb_id:
            cur.execute("DELETE FROM knowledge_chunk WHERE doc_id=%s", (kb_id,))
            cur.execute("DELETE FROM knowledge_triple WHERE doc_id=%s", (kb_id,))
            cur.execute("DELETE FROM knowledge_doc WHERE id=%s", (kb_id,))
        cur.execute("DELETE FROM ops_case WHERE id > %s", (START["ops_case"],))
        cur.execute("DELETE FROM learning_sample WHERE id > %s", (START["learning_sample"],))
        cur.execute("DELETE FROM ai_feedback WHERE id > %s", (START["ai_feedback"],))
        cur.execute("DELETE FROM model_iteration WHERE id > %s", (START["model_iteration"],))
        cur.execute("DELETE FROM ai_message WHERE conversation_id > %s", (START["ai_conversation"],))
        cur.execute("DELETE FROM ai_conversation WHERE id > %s", (START["ai_conversation"],))
        cur.execute("DELETE FROM risk_feedback WHERE id > %s", (START["risk_feedback"],))
        cur.execute("DELETE FROM device_risk_alert WHERE id > %s", (START["device_risk_alert"],))
        cur.execute("DELETE FROM notification WHERE id > %s", (START["notification"],))
        cur.execute("DELETE FROM alert_record WHERE id > %s", (START["alert_record"],))
        cur.execute("DELETE FROM device_maintenance_record WHERE linked_order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order_collab WHERE order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order_log WHERE order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order_part WHERE order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order WHERE id > %s", (START["work_order"],))
        # 测试设备及其附属数据
        cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-LC-%')")
        cur.execute("DELETE FROM device_telemetry WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-LC-%')")
        cur.execute("DELETE FROM device_maintenance_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-LC-%')")
        cur.execute("DELETE FROM alert_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-LC-%')")
        cur.execute("DELETE FROM device_risk_alert WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-LC-%')")
        cur.execute("DELETE FROM device WHERE device_no LIKE 'T-LC-%'")
        cur.execute("UPDATE device SET status=%s WHERE id=5", (BASE_DEV5_STATUS,))
    finally:
        conn.close()
    # 4) 重建图谱，恢复基线节点/关系
    try:
        r = call("POST", "/ai/graph/rebuild", ADM, timeout=360)
        print("   图谱重建:", r[0], r[1])
    except Exception as e:
        print("   图谱重建异常:", e)
    _redis_del("dashboard:summary:v1:t1")
    _redis_del("dashboard:summary:v1")
    # 5) 清理结果对比
    try:
        after = {}
        for t in ["work_order", "knowledge_doc", "knowledge_chunk", "knowledge_triple", "ops_case",
                  "ai_feedback", "learning_sample", "model_iteration", "ai_conversation", "device_risk_alert",
                  "risk_feedback"]:
            after[t] = q_one(f"SELECT COUNT(*) AS c FROM {t}")["c"]
        st1 = call("GET", "/ai/status", ADM)[2] or {}
        g1 = st1.get("graph") or {}
        print("   清理后计数:", after)
        print(f"   AI 文档/切片: docs={st1.get('docs')} chunks={st1.get('chunks')} (基线 {BASE_DOCS}/{BASE_CHUNKS})")
        print(f"   图谱: nodes={g1.get('nodes')} rel={g1.get('relationships')} (基线 {BASE_GRAPH.get('nodes')}/{BASE_GRAPH.get('relationships')})")
        if st1.get("chunks") != BASE_CHUNKS or st1.get("docs") != BASE_DOCS:
            print("   WARN: 知识库切片/文档数未回到基线")
        if g1.get("nodes") != BASE_GRAPH.get("nodes") or g1.get("relationships") != BASE_GRAPH.get("relationships"):
            print("   WARN: 图谱节点/关系数未回到基线")
    except Exception as e:
        print("   清理校验异常:", e)


try:
    # =====================================================================
    print("\n========== A. 运维经验案例库 P0 ==========")
    o = ok("A1 操作工上报测试工单", call("POST", "/work-orders", OPR, {
        "deviceId": 5, "title": TITLE, "description": "主轴运转时持续异响并伴随轻微振动，停机检查轴承与联轴器。",
        "faultType": "异响漏油", "urgency": "中"
    }), lambda d: d["status"] == "待派单")
    OID = o["id"]
    STATE["order_id"] = OID
    STATE["order_no"] = o["orderNo"]
    ok("A2 调度员派单给工程师", call("POST", f"/work-orders/{OID}/assign", DIS, {"assigneeId": 3}),
       lambda d: d["status"] == "待接单")
    ok("A3 工程师接单", call("POST", f"/work-orders/{OID}/accept", ENG), lambda d: d["status"] == "维修中")
    ok("A4 工程师提交维修记录（不含“原因：”文本）", call("POST", f"/work-orders/{OID}/complete", ENG, {
        "repairResult": "更换主轴轴承并复紧联轴器，空载试运行 30 分钟振动恢复正常", "repairHours": 2.5
    }), lambda d: d["status"] == "待验收")

    a1 = ok("A5 上报人带 workOrderId 进行 AI 诊断（本地抽取式，快）", call("POST", "/ai/ask", OPR, {
        "question": f"设备「5号设备」出现「{TITLE}」主轴异响应如何排查？", "deviceId": 5,
        "workOrderId": OID, "forceExtractive": True
    }, timeout=180), lambda d: d.get("messageId") and d.get("conversationId") and len(d.get("answer") or "") > 10)
    M1 = a1["messageId"]
    CONV = a1["conversationId"]
    STATE["conv_id"] = CONV
    conv_row = q_one("SELECT order_id FROM ai_conversation WHERE id=%s", (CONV,))
    check("A6 AI 会话已关联工单 order_id", conv_row and int(conv_row["order_id"] or 0) == OID, str(conv_row))

    ok("A7 验收归档成功", call("POST", f"/work-orders/{OID}/archive", DIS), lambda d: d["status"] == "已归档")
    c = ok("A8 归档后自动生成经验卡草稿（待完善）", call("GET", f"/ops-cases/by-order/{OID}", ENG),
           lambda d: d and d["status"] == "待完善" and d["caseNo"] == "OC-" + STATE["order_no"]
           and d["orderId"] == OID and d["deviceName"] and d["symptom"])
    CASE_ID = c["id"]
    STATE["case_id"] = CASE_ID
    check("A9 草稿自动抽取字段：修复文本/工时/AI 结论快照", c["repairSteps"] and "更换主轴轴承" in c["repairSteps"]
          and float(c["repairHours"]) == 2.5 and c["aiConclusion"] and "异响" in c["aiConclusion"], str(c)[:300])
    check("A10 维修文本无“原因：”时实际根因留空待工程师补充", not c.get("rootCause"), str(c.get("rootCause")))
    c2 = ok("A11 手动补建经验卡幂等返回同一张", call("POST", f"/ops-cases/from-order/{OID}", ADM),
            lambda d: d["id"] == CASE_ID)
    cnt = q_one("SELECT COUNT(*) AS c FROM ops_case WHERE order_id=%s", (OID,))["c"]
    check("A12 同一工单仅存在一张经验卡", cnt == 1, f"count={cnt}")
    st = ok("A13 经验卡统计接口可用", call("GET", "/ops-cases/stats", ENG),
            lambda d: d["total"] >= 1 and set(d["byStatus"].keys()) == {"待完善", "待审核", "已发布", "已退回"})
    err("A14 操作工无权查看经验卡列表", call("GET", "/ops-cases", OPR), 403)
    err("A15 操作工无权为工单生成经验卡", call("POST", f"/ops-cases/from-order/{OID}", OPR), 403)
    err("A16 工程师无权审核经验卡", call("POST", f"/ops-cases/{CASE_ID}/review", ENG, {"approved": True}), 403)
    err("A17 未补充实际根因不能提交审核", call("POST", f"/ops-cases/{CASE_ID}/submit", ENG), 400)

    upd = ok("A18 工程师补充实际根因/步骤/建议", call("PUT", f"/ops-cases/{CASE_ID}", ENG, {
        "rootCause": "主轴轴承滚道点蚀导致运转异响",
        "repairSteps": "1. 停机断电挂牌；2. 拆检主轴轴承并更换；3. 复紧联轴器；4. 空载试运行并复测振动。",
        "reusableAdvice": "同类异响故障优先检查主轴轴承润滑与点蚀情况，更换后复紧联轴器并试运行 30 分钟。"
    }), lambda d: d["rootCause"] == "主轴轴承滚道点蚀导致运转异响" and "拆检主轴轴承" in d["repairSteps"])
    ok("A19 工程师提交审核 -> 待审核", call("POST", f"/ops-cases/{CASE_ID}/submit", ENG),
       lambda d: d["status"] == "待审核")
    err("A20 待审核状态下工程师不可再修改", call("PUT", f"/ops-cases/{CASE_ID}", ENG, {"title": "越权修改"}), 403)
    ok("A21 待审核状态下调度员可校订建议", call("PUT", f"/ops-cases/{CASE_ID}", DIS, {
        "reusableAdvice": "同类异响故障优先检查主轴轴承润滑与点蚀情况，更换后复紧联轴器并试运行 30 分钟。"
    }), lambda d: d["status"] == "待审核")
    ok("A22 调度员审核退回 -> 已退回", call("POST", f"/ops-cases/{CASE_ID}/review", DIS, {
        "approved": False, "note": "请补充试运行复测数据"
    }), lambda d: d["status"] == "已退回" and d["reviewNote"] == "请补充试运行复测数据")
    ok("A23 退回后工程师补充维修步骤并重新提交", call("PUT", f"/ops-cases/{CASE_ID}", ENG, {
        "repairSteps": "1. 停机断电挂牌；2. 拆检主轴轴承并更换；3. 复紧联轴器；4. 空载试运行 30 分钟，振动值 2.1mm/s 恢复正常。"
    }), lambda d: "2.1mm/s" in d["repairSteps"])
    ok("A24 重新提交 -> 待审核", call("POST", f"/ops-cases/{CASE_ID}/submit", ENG), lambda d: d["status"] == "待审核")
    pub = ok("A25 调度员审核通过并发布", call("POST", f"/ops-cases/{CASE_ID}/review", DIS, {
        "approved": True, "note": "复盘内容完整，发布"
    }), lambda d: d["status"] == "已发布" and d.get("kbDocId") and d.get("publishedAt") and d["reviewerName"] == "李建国")
    KB_DOC_ID = pub["kbDocId"]
    STATE["kb_doc_id"] = KB_DOC_ID
    doc = q_one("SELECT * FROM knowledge_doc WHERE id=%s", (KB_DOC_ID,))
    check("A26 发布生成知识库文档（来源=工单复盘，已向量化）", doc and doc["source_type"] == "工单复盘"
          and doc["title"].startswith("【运维经验】" + pub["caseNo"]) and doc["file_name"] == f"ops_case_{pub['caseNo']}.md"
          and doc["indexed"] == 1 and doc["chunk_count"] > 0, str(doc)[:240])
    check("A27 知识库正文含七段结构/根因/步骤/建议", doc and "## 三、实际根因" in doc["content"]
          and "主轴轴承滚道点蚀" in doc["content"] and "2.1mm/s" in doc["content"]
          and "## 七、可复用建议" in doc["content"] and "同类异响故障" in doc["content"])
    chunks = q_all("SELECT * FROM knowledge_chunk WHERE doc_id=%s", (KB_DOC_ID,))
    check("A28 切片表已写入经验案例切片", len(chunks) > 0 and doc["chunk_count"] == len(chunks), f"chunks={len(chunks)}")
    triple = q_one("SELECT * FROM knowledge_triple WHERE doc_id=%s AND method='工单复盘'", (KB_DOC_ID,))
    check("A29 图谱三元组已写入（method=工单复盘）", triple and triple["cause"] == "主轴轴承滚道点蚀导致运转异响"
          and "同类异响故障" in triple["solution"] and pub["caseNo"] in triple["evidence"], str(triple)[:200])
    sample = q_one("SELECT * FROM learning_sample WHERE source_type='ops_case' AND source_id=%s", (CASE_ID,))
    check("A30 已发布案例自动生成 SFT 样本并自动采纳", sample and sample["sample_type"] == "sft"
          and sample["status"] == "已采纳" and sample["label"] == "published_case" and "主轴轴承滚道点蚀" in sample["answer"]
          and "主轴" in sample["question"], str(sample)[:200])
    st = call("GET", "/ai/status", ADM)[2] or {}
    check("A31 AI 服务文档/切片数随发布增长", st.get("docs") == (BASE_DOCS or 0) + 1
          and st.get("chunks") == (BASE_CHUNKS or 0) + len(chunks), f"docs={st.get('docs')} chunks={st.get('chunks')}")
    g = (st.get("graph") or {})
    check("A32 发布后图谱已重建且关系规模增长", g.get("nodes", 0) >= BASE_GRAPH.get("nodes", 0)
          and g.get("relationships", 0) >= BASE_GRAPH.get("relationships", 0) + 2, f"graph={g}")

    # 已发布案例被 AI 检索引用（本地向量检索 + 抽取式回答）
    ask2 = call("POST", "/ai/ask", OPR, {
        "question": f"设备主轴出现「{TITLE}」异响应如何排查维修？主轴轴承滚道点蚀怎么处理？",
        "deviceId": 5, "conversationId": CONV, "forceExtractive": True
    }, timeout=180)
    ok("A33 发布后可问答并返回引用", ask2, lambda d: len(d.get("citations") or []) >= 1 and d.get("messageId"))
    cited = json.dumps((ask2[2] or {}).get("citations") or [], ensure_ascii=False)
    check("A34 AI 检索结果引用新发布经验案例", ("OC-" + STATE["order_no"] in cited) or ("主轴轴承滚道点蚀" in cited)
          or ("运维经验" in cited), cited[:260])

    err("A35 已发布案例工程师不可修改", call("PUT", f"/ops-cases/{CASE_ID}", ENG, {"title": "x"}), 403)
    upd2 = ok("A36 管理员修订已发布案例建议", call("PUT", f"/ops-cases/{CASE_ID}", ADM, {
        "reusableAdvice": "同类异响故障优先检查主轴轴承润滑与点蚀情况，更换后复紧联轴器并试运行 30 分钟；修复后连续复测振动值三次并留存记录。"
    }), lambda d: "连续复测振动值三次" in d["reusableAdvice"])
    doc_after = q_one("SELECT content, indexed, chunk_count FROM knowledge_doc WHERE id=%s", (KB_DOC_ID,))
    check("A37 已发布修订同步重写知识库文档并重新向量化", doc_after and "连续复测振动值三次" in doc_after["content"]
          and doc_after["indexed"] == 1 and doc_after["chunk_count"] > 0)
    sample_after = q_one("SELECT answer FROM learning_sample WHERE source_type='ops_case' AND source_id=%s", (CASE_ID,))
    check("A38 已发布修订同步更新 SFT 样本答案", sample_after and "连续复测振动值三次" in sample_after["answer"])
    triple_after = q_one("SELECT solution FROM knowledge_triple WHERE doc_id=%s AND method='工单复盘'", (KB_DOC_ID,))
    check("A39 已发布修订同步更新图谱三元组", triple_after and "连续复测振动值三次" in triple_after["solution"])
    ok("A40 上报人工单满意度评价", call("POST", f"/work-orders/{OID}/rate", OPR, {
        "score": 5, "comment": "修复及时，运行平稳"
    }), lambda d: True)
    csat = q_one("SELECT satisfaction_score, satisfaction_comment FROM ops_case WHERE id=%s", (CASE_ID,))
    check("A41 满意度同步到经验卡", csat and csat["satisfaction_score"] == 5 and csat["satisfaction_comment"] == "修复及时，运行平稳", str(csat))
    st2 = ok("A42 经验卡统计反映已发布", call("GET", "/ops-cases/stats", ADM),
             lambda d: d["byStatus"].get("已发布", 0) >= 1 and d["total"] >= 1)

    # =====================================================================
    print("\n========== B. AI 回答反馈与样本池 P1 ==========")
    msgs = ok("B1 读取会话消息（assistant 消息含反馈字段）", call("GET", f"/ai/conversations/{CONV}/messages", OPR),
              lambda d: len(d) >= 4 and all("feedback" in m for m in d if m["role"] == "assistant")
              and all("feedback" not in m for m in d if m["role"] == "user"))
    M2 = ask2[2]["messageId"]
    a3 = ok("B2 同会话继续提问（用于纠正/待改进样本）", call("POST", "/ai/ask", OPR, {
        "question": f"设备「5号设备」出现「{TITLE}」异响，联轴器如何检查对中？", "deviceId": 5,
        "conversationId": CONV, "forceExtractive": True
    }, timeout=180), lambda d: d.get("messageId") and d["conversationId"] == CONV)
    M3 = a3["messageId"]
    assistant_m1 = next((m for m in msgs if m["id"] == M1), None)
    user_mid = next((m["id"] for m in msgs if m["role"] == "user"), None)

    err("B3 非会话本人不可反馈他人回答", call("POST", f"/ai/messages/{M1}/feedback", ENG, {"action": "采纳"}), 403)
    err("B4 非法反馈类型被拒", call("POST", f"/ai/messages/{M1}/feedback", OPR, {"action": "点赞"}), 400)
    err("B5 纠正缺少纠正内容被拒", call("POST", f"/ai/messages/{M1}/feedback", OPR, {"action": "纠正"}), 400)
    err("B6 不存在的消息不可反馈", call("POST", "/ai/messages/999999/feedback", OPR, {"action": "采纳"}), 400)
    err("B7 不可对用户提问消息反馈", call("POST", f"/ai/messages/{user_mid}/feedback", OPR, {"action": "采纳"}), 400)

    fb1r = ok("B8 本人反馈「采纳」生成 SFT 样本", call("POST", f"/ai/messages/{M1}/feedback", OPR, {"action": "采纳"}),
              lambda d: d["feedback"]["action"] == "采纳" and d["sample"]["sampleType"] == "sft"
              and d["sample"]["label"] == "采纳" and d["sample"]["status"] == "待审核"
              and d["sample"]["answer"] == assistant_m1["content"])
    FB1 = fb1r["feedback"]["id"]
    S1 = fb1r["sample"]["id"]
    ml = ok("B9 会话消息附带反馈状态", call("GET", f"/ai/conversations/{CONV}/messages", OPR),
            lambda d: (next((m for m in d if m["id"] == M1), {}).get("feedback") or {}).get("action") == "采纳"
            and all(m.get("feedback") is None for m in d if m["role"] == "user"))
    ok("B10 同消息改为「无用」未填原因默认其他，样本变待改进", call("POST", f"/ai/messages/{M1}/feedback", OPR, {
        "action": "无用", "note": "临时验证"
    }), lambda d: d["feedback"]["id"] == FB1 and d["feedback"]["reasonCode"] == "其他"
        and d["sample"]["sampleType"] == "negative" and d["sample"]["label"] == "待改进")
    fb_corr = ok("B11 同消息改为「纠正」更新反馈并重建 SFT 样本", call("POST", f"/ai/messages/{M1}/feedback", OPR, {
        "action": "纠正", "correctedAnswer": "经复测为联轴器对中偏差导致振动，重新找正后恢复正常。", "note": "现场复核纠正"
    }), lambda d: d["feedback"]["id"] == FB1 and d["feedback"]["correctedAnswer"].startswith("经复测")
              and d["sample"]["sampleType"] == "sft" and d["sample"]["label"] == "纠正"
              and "重新找正" in d["sample"]["answer"])
    S1 = fb_corr["sample"]["id"]
    cnt_fb = q_one("SELECT COUNT(*) AS c FROM ai_feedback WHERE message_id=%s", (M1,))["c"]
    cnt_sm = q_one("SELECT COUNT(*) AS c FROM learning_sample WHERE source_type='ai_feedback' AND source_id=%s", (FB1,))["c"]
    check("B12 同一消息反馈唯一且样本重建（旧样本作废）", cnt_fb == 1 and cnt_sm == 1, f"fb={cnt_fb} sample={cnt_sm}")

    fbref = ok("B13 反馈「无用-知识库无依据」进入拒答样本", call("POST", f"/ai/messages/{M2}/feedback", OPR, {
        "action": "无用", "reasonCode": "知识库无依据"
    }), lambda d: d["sample"]["sampleType"] == "refusal" and d["sample"]["label"] == "拒答"
         and d["sample"]["answer"] == REFUSAL_ANSWER)
    S2 = fbref["sample"]["id"]

    fbneg = ok("B14 反馈「无用-回答有误」进入待改进样本", call("POST", f"/ai/messages/{M3}/feedback", OPR, {
        "action": "无用", "reasonCode": "回答有误"
    }), lambda d: d["sample"]["sampleType"] == "negative" and d["sample"]["label"] == "待改进"
         and d["sample"]["answer"] == a3["answer"])
    S4 = fbneg["sample"]["id"]

    a4 = ok("B14b 同会话继续提问（用于采纳样本）", call("POST", "/ai/ask", OPR, {
        "question": f"设备「5号设备」出现「{TITLE}」主轴异响修复后如何复测确认？", "deviceId": 5,
        "conversationId": CONV, "forceExtractive": True
    }, timeout=180), lambda d: d.get("messageId") and d["conversationId"] == CONV)
    fbad = ok("B14c 反馈「采纳」生成 SFT 样本并入待审核池", call("POST", f"/ai/messages/{a4['messageId']}/feedback", OPR, {
        "action": "采纳"
    }), lambda d: d["feedback"]["action"] == "采纳" and d["sample"]["sampleType"] == "sft"
         and d["sample"]["label"] == "采纳" and d["sample"]["status"] == "待审核"
         and d["sample"]["answer"] == a4["answer"])
    S_ADOPT = fbad["sample"]["id"]
    ok("B14d 管理员采纳该样本", call("POST", f"/learning/samples/{S_ADOPT}/approve", ADM, {"note": "回答准确"}),
       lambda d: d["status"] == "已采纳")

    err("B15 工程师无权审核采纳样本", call("POST", f"/learning/samples/{S1}/approve", ENG, {}), 403)
    err("B16 工程师无权编辑样本", call("PUT", f"/learning/samples/{S1}", ENG, {"answer": "x"}), 403)
    err("B17 操作工无权查看样本池", call("GET", "/learning/samples", OPR), 403)
    err("B18 操作工无权查看学习概览", call("GET", "/learning/overview", OPR), 403)
    err("B19 待改进样本不可直接采纳", call("POST", f"/learning/samples/{S4}/approve", ADM, {}), 400)

    s4u = ok("B20 调度员编辑待改进样本为 SFT 并重置待审核", call("PUT", f"/learning/samples/{S4}", DIS, {
        "sampleType": "sft", "question": f"设备主轴异响如何排查？{STAMP}", "answer": "按停机断电、拆检轴承、复紧联轴器、试运行复测步骤执行。",
        "label": "人工补全"
    }), lambda d: d["sampleType"] == "sft" and d["status"] == "待审核" and d.get("exportedAt") is None and d.get("reviewedAt") is None)
    ok("B21 调度员驳回样本", call("POST", f"/learning/samples/{S4}/reject", DIS, {"note": "与已有经验重复"}),
       lambda d: d["status"] == "已驳回" and d["reviewNote"] == "与已有经验重复" and d["reviewerName"] == "李建国")
    ok("B22 调度员采纳纠正 SFT 样本", call("POST", f"/learning/samples/{S1}/approve", DIS, {"note": "纠正内容准确"}),
       lambda d: d["status"] == "已采纳" and d["reviewedBy"] == 2 and d["reviewNote"] == "纠正内容准确")
    ok("B23 管理员采纳拒答样本", call("POST", f"/learning/samples/{S2}/approve", ADM, {}),
       lambda d: d["status"] == "已采纳" and d["reviewerName"] == "系统管理员")
    ok("B24 样本池按类型/状态/关键字筛选", call("GET", "/learning/samples?sampleType=refusal&status=已采纳&keyword=LC经验验证", ADM),
       lambda d: d["total"] >= 1 and all(r["sampleType"] == "refusal" and r["status"] == "已采纳" for r in d["records"]))
    ok("B25 反馈记录列表可查", call("GET", "/learning/feedbacks?limit=20", ENG),
       lambda d: len(d) >= 3 and any(f["id"] == FB1 and f["action"] == "纠正" for f in d))
    ok("B26 手动同步补入满意度更新后的经验样本", call("POST", "/learning/sync", DIS),
       lambda d: d["riskAdded"] == 0 and d["aiAdded"] == 0 and d["caseAdded"] == 1)
    ok("B26b 再次同步幂等（全部为 0）", call("POST", "/learning/sync", DIS),
       lambda d: d["riskAdded"] == 0 and d["aiAdded"] == 0 and d["caseAdded"] == 0)

    # =====================================================================
    print("\n========== C. 风险处置反馈 -> 风险校准样本 ==========")
    dr1 = ok("C1 创建风险测试设备1", call("POST", "/devices", ADM, {
        "deviceNo": "T-LC-RISK1", "name": "学习闭环风险设备一", "categoryId": 1, "status": "正常", "runHours": 19000
    }), lambda d: d.get("id"))
    RDEV1 = dr1["id"]
    STATE["risk_device_ids"].append(RDEV1)
    q_exec("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 40 DAY), maintenance_cycle_days=30 WHERE id=%s", (RDEV1,))
    q_exec("INSERT INTO device_metric(tenant_id, device_id, metric_key, metric_name, metric_value, unit) VALUES (1,%s,'vibration','振动烈度',8.0,'mm/s')", (RDEV1,))
    dr2 = ok("C2 创建风险测试设备2", call("POST", "/devices", ADM, {
        "deviceNo": "T-LC-RISK2", "name": "学习闭环风险设备二", "categoryId": 1, "status": "正常", "runHours": 19000
    }), lambda d: d.get("id"))
    RDEV2 = dr2["id"]
    STATE["risk_device_ids"].append(RDEV2)
    q_exec("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 40 DAY), maintenance_cycle_days=30 WHERE id=%s", (RDEV2,))
    q_exec("INSERT INTO device_metric(tenant_id, device_id, metric_key, metric_name, metric_value, unit) VALUES (1,%s,'vibration','振动烈度',8.0,'mm/s')", (RDEV2,))
    ev = ok("C3 手动风险扫描为测试设备生成提醒", call("POST", "/risk/evaluate", ADM),
            lambda d: d.get("created", 0) >= 2)
    a1r = q_one("SELECT * FROM device_risk_alert WHERE device_id=%s ORDER BY id DESC LIMIT 1", (RDEV1,))
    a2r = q_one("SELECT * FROM device_risk_alert WHERE device_id=%s ORDER BY id DESC LIMIT 1", (RDEV2,))
    check("C4 两台测试设备均生成未处理风险提醒", a1r and a2r and a1r["status"] == "未处理" and a2r["status"] == "未处理", str([a1r, a2r])[:200])
    A1, A2 = a1r["id"], a2r["id"]
    STATE["risk_alert_ids"] = [A1, A2]

    h1 = ok("C5 工程师处理风险提醒并标记非误报=falsePositive=true", call("POST", f"/risk/alerts/{A1}/handle", ENG, {
        "note": "现场复核为传感器误报，设备运行正常", "falsePositive": True
    }), lambda d: d["status"] == "已处理" and d["handlerName"] == "王强")
    rf1 = q_one("SELECT * FROM risk_feedback WHERE alert_id=%s ORDER BY id DESC LIMIT 1", (A1,))
    check("C6 处理风险写入 risk_feedback（处理/误报）", rf1 and rf1["action"] == "处理" and rf1["false_positive"] == 1
          and rf1["device_id"] == RDEV1 and rf1["reason"] == "现场复核为传感器误报，设备运行正常", str(rf1)[:200] if rf1 else "none")
    rs1 = q_one("SELECT * FROM learning_sample WHERE source_type='risk_feedback' AND source_id=%s", (rf1["id"],)) if rf1 else None
    meta1 = {}
    try:
        meta1 = json.loads(rs1["meta_json"]) if rs1 and rs1["meta_json"] else {}
    except Exception:
        pass
    check("C7 风险处理反馈自动生成风险校准样本（待审核/误报）", rs1 and rs1["sample_type"] == "risk"
          and rs1["status"] == "待审核" and rs1["label"] == "false_positive" and "学习闭环风险设备一" in rs1["question"]
          and meta1.get("alertId") == A1 and meta1.get("action") == "处理", str(rs1)[:200] if rs1 else "none")
    S_RISK1 = rs1["id"] if rs1 else None
    ok("C8 管理员采纳风险校准样本", call("POST", f"/learning/samples/{S_RISK1}/approve", ADM, {"note": "误报标注正确"}),
       lambda d: d["status"] == "已采纳")

    ig = ok("C9 调度员忽略风险提醒（未显式传 falsePositive 默认记误报）", call("POST", f"/risk/alerts/{A2}/ignore", DIS, {
        "note": "已排期停机检查，本次提醒可忽略"
    }), lambda d: d["status"] == "已忽略" and d["handlerName"] == "李建国")
    rf2 = q_one("SELECT * FROM risk_feedback WHERE alert_id=%s ORDER BY id DESC LIMIT 1", (A2,))
    rs2 = q_one("SELECT * FROM learning_sample WHERE source_type='risk_feedback' AND source_id=%s", (rf2["id"],)) if rf2 else None
    check("C10 忽略风险同样生成误报风险样本", rf2 and rf2["action"] == "忽略" and rf2["false_positive"] == 1
          and rs2 and rs2["sample_type"] == "risk" and rs2["label"] == "false_positive" and rs2["status"] == "待审核", str(rs2)[:200])
    S_RISK2 = rs2["id"] if rs2 else None
    ok("C11 驳回第二条风险样本（不导出）", call("POST", f"/learning/samples/{S_RISK2}/reject", DIS, {"note": "暂不纳入本轮"}), lambda d: d["status"] == "已驳回")

    # =====================================================================
    print("\n========== D. 离线导出 SFT / 拒答 / 风险校准 JSONL ==========")
    err("D1 调度员无权导出训练样本", call("POST", "/learning/export", DIS, {}), 403)
    err("D2 工程师无权导出训练样本", call("POST", "/learning/export", ENG, {}), 403)
    err("D3 不支持导出 negative 样本", call("POST", "/learning/export", ADM, {"sampleTypes": ["negative"]}), 400)
    exp = ok("D4 管理员导出 sft/refusal/risk 三类已采纳样本", call("POST", "/learning/export", ADM, {
        "sampleTypes": ["sft", "refusal", "risk"]
    }), lambda d: str(d.get("batchId", "")).startswith("EXP") and len(d.get("files", [])) == 3
         and d["total"] == sum(d["counts"].values()) and d["counts"].get("sft", 0) >= 2
         and d["counts"].get("refusal", 0) >= 1 and d["counts"].get("risk", 0) >= 1)
    BATCH = exp["batchId"]
    parsed = {}
    for fm in exp["files"]:
        p = fm["path"]
        STATE["export_files"].append(p)
        exists = os.path.exists(p)
        lines = []
        if exists:
            with open(p, "r", encoding="utf-8") as fh:
                lines = [json.loads(x) for x in fh.read().splitlines() if x.strip()]
        parsed[fm["type"]] = lines
        check(f"D5 导出文件 {fm['type']} 存在且行数一致", exists and len(lines) == fm["count"] and fm["fileName"].startswith(fm["type"] + "_" + BATCH),
              f"exists={exists} lines={len(lines)} expect={fm['count']}")
    sft_rows = parsed.get("sft", [])
    check("D6 SFT 为 ShareGPT 格式且字段完整", len(sft_rows) >= 2 and all(
        r.get("system") and isinstance(r.get("conversations"), list) and len(r["conversations"]) == 2
        and r["conversations"][0]["from"] == "human" and r["conversations"][1]["from"] == "gpt"
        and r["meta"]["batch"] == BATCH and r["conversations"][0]["value"] and r["conversations"][1]["value"]
        for r in sft_rows), str(sft_rows[:1])[:200])
    check("D7 SFT 含纠正样本与已发布经验案例样本", any(r["meta"]["label"] == "纠正" and "重新找正" in r["conversations"][1]["value"] for r in sft_rows)
          and any(r["meta"]["label"] == "published_case" and "主轴轴承滚道点蚀" in r["conversations"][1]["value"]
                  and "连续复测振动值三次" in r["conversations"][1]["value"] for r in sft_rows))
    ref_rows = parsed.get("refusal", [])
    check("D8 拒答样本导出为 SFT 对话且答案为标准拒答", len(ref_rows) >= 1 and all(
        r["conversations"][1]["value"] == REFUSAL_ANSWER and r["meta"]["label"] == "拒答" for r in ref_rows))
    risk_rows = parsed.get("risk", [])
    check("D9 风险校准 JSONL 字段与标签正确", len(risk_rows) >= 1 and all(
        r.get("sampleId") and r.get("question") and r.get("answer") and r.get("label") == "false_positive"
        and r.get("batch") == BATCH and r.get("meta", {}).get("alertId") in (A1, A2) for r in risk_rows), str(risk_rows[:1])[:220])
    s1db = q_one("SELECT exported_at, export_batch FROM learning_sample WHERE id=%s", (S1,))
    s2db = q_one("SELECT exported_at, export_batch FROM learning_sample WHERE id=%s", (S2,))
    check("D10 导出回写样本 exportedAt/exportBatch", s1db and s1db["exported_at"] and s1db["export_batch"] == BATCH
          and s2db and s2db["export_batch"] == BATCH)
    exps = ok("D11 导出文件列表可查", call("GET", "/learning/exports", ADM),
              lambda d: len(d) >= 3 and any(x["fileName"] == f"risk_{BATCH}.jsonl" and x["downloadUrl"].endswith(f"risk_{BATCH}.jsonl") for x in d))
    one_file = exp["files"][0]["fileName"]
    dl = call("GET", f"/learning/exports/{one_file}", ADM)
    check("D12 管理员可下载导出文件且内容与磁盘一致", dl[0] == 200 and isinstance(dl[2], (bytes, bytearray))
          and len(dl[2]) == os.path.getsize(exp["files"][0]["path"]), f"status={dl[0]}")
    err("D13 非管理员不可下载导出文件", call("GET", f"/learning/exports/{one_file}", DIS), 403)
    err("D14 非法导出文件名被拒", call("GET", "/learning/exports/not-exist.jsonl", ADM), 400)

    # =====================================================================
    print("\n========== E. 模型迭代版本台账 ==========")
    V1 = f"vLC-{STAMP}-1"
    err("E1 工程师无权登记模型迭代", call("POST", "/learning/iterations", ENG, {"version": V1}), 403)
    it1 = ok("E2 管理员登记模型迭代 v1（草稿）", call("POST", "/learning/iterations", ADM, {
        "version": V1, "name": "反馈样本增量迭代 v1", "baseModel": "Qwen2.5-3B-Instruct",
        "modelPath": "ai-service/llm_finetune/models/aiops-qwen3b-q4_k_m.gguf", "sampleCount": 0,
        "metricsJson": "{}", "notes": "由学习闭环导出样本离线再训练"
    }), lambda d: d["version"] == V1 and d["status"] == "草稿" and d["isActive"] == 0 and d["modelType"] == "LLM")
    IT1 = it1["id"]
    STATE["iteration_ids"].append(IT1)
    err("E3 重复版本号被拒", call("POST", "/learning/iterations", ADM, {"version": V1}), 400)
    err("E4 非 JSON 对象指标被拒", call("POST", "/learning/iterations", ADM, {"version": V1 + "-bad", "metricsJson": "[1,2]"}), 400)
    err("E5 调度员无权编辑版本", call("PUT", f"/learning/iterations/{IT1}", DIS, {"name": "x"}), 403)
    err("E6 空指标不可标记待发布", call("PUT", f"/learning/iterations/{IT1}", ADM, {
        "sampleCount": 5, "metricsJson": "{}", "status": "待发布"}), 400)
    err("E7 样本数为 0 不可标记待发布", call("PUT", f"/learning/iterations/{IT1}", ADM, {
        "sampleCount": 0, "metricsJson": "{\"accuracy\":0.91}", "status": "待发布"}), 400)
    err("E8 通过普通编辑直接写“已发布”状态被拒", call("PUT", f"/learning/iterations/{IT1}", ADM, {"status": "已发布"}), 400)
    ok("E9 填写样本数与评测指标并标记待发布", call("PUT", f"/learning/iterations/{IT1}", ADM, {
        "sampleCount": 5, "metricsJson": "{\"accuracy\":0.91,\"f1\":0.88,\"refusalRate\":0.95}", "status": "待发布"
    }), lambda d: d["status"] == "待发布" and d["sampleCount"] == 5 and "accuracy" in d["metricsJson"])
    err("E10 调度员无权发布版本", call("POST", f"/learning/iterations/{IT1}/publish", DIS, {}), 403)
    p1 = ok("E11 管理员发布 v1 -> 已发布且生效", call("POST", f"/learning/iterations/{IT1}/publish", ADM, {"note": "评测通过并人工确认发布"}),
            lambda d: d["status"] == "已发布" and d["isActive"] == 1 and d.get("publishedAt") and d.get("activatedAt")
            and d["publisherName"] == "系统管理员" and d["publishNote"] == "评测通过并人工确认发布")
    ov = ok("E12 概览返回当前生效版本 v1", call("GET", "/learning/overview", ENG),
            lambda d: d.get("activeIteration") and d["activeIteration"]["id"] == IT1)
    it2 = ok("E13 自动生成版本号登记 v2", call("POST", "/learning/iterations", ADM, {
        "name": "反馈样本增量迭代 v2", "baseModel": "Qwen2.5-3B-Instruct", "sampleCount": 8,
        "metricsJson": "{\"accuracy\":0.93,\"f1\":0.90}", "status": "草稿"
    }), lambda d: d["version"].startswith("v") and d["version"] != V1 and d["status"] == "草稿")
    IT2 = it2["id"]
    STATE["iteration_ids"].append(IT2)
    ok("E14 v2 标记待发布", call("PUT", f"/learning/iterations/{IT2}", ADM, {"status": "待发布"}), lambda d: d["status"] == "待发布")
    ok("E15 发布 v2 -> v2 生效", call("POST", f"/learning/iterations/{IT2}/publish", ADM, {"note": "v2 全量指标更优"}),
       lambda d: d["status"] == "已发布" and d["isActive"] == 1)
    it1_after = q_one("SELECT * FROM model_iteration WHERE id=%s", (IT1,))
    check("E16 发布 v2 后 v1 自动置为已停用并记录停用时间", it1_after and it1_after["status"] == "已停用"
          and it1_after["is_active"] == 0 and it1_after["deactivated_at"] is not None, str(it1_after)[:200])
    err("E17 已停用历史版本不可编辑", call("PUT", f"/learning/iterations/{IT1}", ADM, {"notes": "x"}), 400)
    err("E18 当前生效版本不可编辑", call("PUT", f"/learning/iterations/{IT2}", ADM, {"notes": "x"}), 400)
    it3 = ok("E19 登记未发布 v3 草稿", call("POST", "/learning/iterations", ADM, {
        "name": "草稿 v3", "baseModel": "Qwen2.5-3B-Instruct", "sampleCount": 3, "metricsJson": "{\"accuracy\":0.9}"
    }), lambda d: d["status"] == "草稿")
    IT3 = it3["id"]
    STATE["iteration_ids"].append(IT3)
    err("E20 未标记待发布不可直接发布", call("POST", f"/learning/iterations/{IT3}/publish", ADM, {}), 400)
    err("E21 未发布过的草稿不可回滚", call("POST", f"/learning/iterations/{IT3}/rollback", ADM, {}), 400)
    err("E22 回滚到当前生效版本被拒", call("POST", f"/learning/iterations/{IT2}/rollback", ADM, {}), 400)
    err("E23 调度员无权回滚", call("POST", f"/learning/iterations/{IT1}/rollback", DIS, {}), 403)
    rb = ok("E24 管理员回滚到历史版本 v1", call("POST", f"/learning/iterations/{IT1}/rollback", ADM, {"note": "v2 上线后指标波动，回滚 v1"}),
            lambda d: d["status"] == "已发布" and d["isActive"] == 1 and d["deactivatedAt"] is None
            and "回滚" in d["publishNote"] and d["publisherName"] == "系统管理员")
    it2_after = q_one("SELECT * FROM model_iteration WHERE id=%s", (IT2,))
    check("E25 回滚后 v2 置为已停用/非生效", it2_after and it2_after["status"] == "已停用" and it2_after["is_active"] == 0
          and it2_after["deactivated_at"] is not None)
    act_cnt = q_one("SELECT COUNT(*) AS c FROM model_iteration WHERE is_active=1")["c"]
    check("E26 任意时刻仅一个生效版本", act_cnt == 1, f"active={act_cnt}")
    its = ok("E27 迭代列表含全部测试版本", call("GET", "/learning/iterations", ENG),
             lambda d: {IT1, IT2, IT3}.issubset({x["id"] for x in d}))
    err("E28 操作工无权查看迭代台账", call("GET", "/learning/iterations", OPR), 403)

    # =====================================================================
    print("\n========== F. 学习闭环总览 ==========")
    ov2_raw = call("GET", "/learning/overview", ENG)
    ov2 = ok("F1 学习闭环概览统计字段与数据一致", ov2_raw,
             lambda d: all(k in d for k in ("aiFeedback", "samples", "riskFeedback", "opsCases", "activeIteration"))
             and d["aiFeedback"]["total"] >= 4 and d["aiFeedback"]["adopted"] >= 1
             and d["aiFeedback"]["corrected"] >= 1 and d["aiFeedback"]["useless"] >= 2
             and d["samples"]["approved"] >= 4 and d["samples"]["rejected"] >= 2
             and d["riskFeedback"]["total"] >= 2 and d["riskFeedback"]["falsePositive"] >= 2
             and d["riskFeedback"]["falsePositiveRate"] == 100.0
             and d["opsCases"]["total"] >= 1 and d["opsCases"]["byStatus"].get("已发布", 0) >= 1
             and d["activeIteration"] and d["activeIteration"]["id"] == IT1)
    check("F2 反馈有效率统计合理", ov2 and 0 <= ov2["aiFeedback"]["usefulRate"] <= 100
          and ov2["aiFeedback"]["usefulRate"] == round((ov2["aiFeedback"]["adopted"] + ov2["aiFeedback"]["corrected"]) * 100.0 / ov2["aiFeedback"]["total"], 1),
          str(ov2.get("aiFeedback") if ov2 else None))
    err("F3 操作工无权同步样本池", call("POST", "/learning/sync", OPR), 403)
    err("F4 工程师无权同步样本池", call("POST", "/learning/sync", ENG), 403)
    ok("F5 管理员同步样本池幂等", call("POST", "/learning/sync", ADM),
       lambda d: d["riskAdded"] == 0 and d["aiAdded"] == 0 and d["caseAdded"] == 0)
finally:
    try:
        cleanup()
    except Exception as e:
        print("清理异常:", e)

print("\n========== 汇总 ==========")
fails = [r for r in RESULTS if not r[0]]
print(f"共执行 {len(RESULTS)} 项，通过 {len(RESULTS) - len(fails)}，失败 {len(fails)}")
for _, name, detail in fails:
    print("  FAIL:", name, "--", detail)
sys.exit(1 if fails else 0)
