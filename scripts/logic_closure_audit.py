# -*- coding: utf-8 -*-
"""
全量逻辑与闭环专项探针（补齐 full_test / learning_closure_test 覆盖不到的边界缺陷）。

覆盖本轮修复的逻辑闭环：
  A. 权限拦截异常后线程上下文清理（403/401 之后正常请求不串权限）
  B. AI 诊断关联工单校验（他人/不存在/已取消 工单被拒、本人可关联）
  C. AI 回答反馈 -> learning_sample 样本；删除会话同时清理派生样本
  D. 多工单设备状态机（归档一单但还有其它在办单时设备保持维修中；取消最后在办单恢复正常）
  E. 遥测乱序到达不回退 device_metric 最新快照，但保留历史时序
  F. 规则预警 fault_freq 排除预防性维护/风险提醒派生工单，普通故障工单仍正常计数
  G. 同一设备已有在办预防性工单时，新风险提醒复用该工单（不重复派单）
  H. 设备物理删除保护：有遥测/告警/维保等历史记录禁止删除，无历史的测试设备可删
  I. 知识库文档删除闭环：切片/三元组/案例 kb_doc_id 引用清理，删除不被 AI 回删切片行锁阻塞

用法：python scripts/logic_closure_audit.py
测试结束后按起始最大 ID + T-AUD- 设备前缀清理，恢复基线。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import pymysql

BASE = "http://127.0.0.1:8080"
API = BASE + "/api"
PWD = "123456"
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if detail and not cond else ""))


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
    check(name, passed, f"code={code} msg={msg} data={str(data)[:180] if not passed else ''}")
    return data


def err(name, r, expect=None):
    code, msg, data = r
    passed = code != 200 and code != 0 and (expect is None or code == expect)
    check(name, passed, f"期望失败(码{expect or '非200'}) 实际 code={code} msg={msg}")
    return code, msg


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
        return cur.lastrowid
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


def login(u):
    code, msg, data = call("POST", "/auth/login", None, {"username": u, "password": PWD})
    if code != 200 or not data:
        print(f"登录失败 {u}: {code} {msg}")
        sys.exit(1)
    return data["token"]


def create_device(adm, no, name, run_hours=0):
    return ok(f"创建测试设备 {no}", call("POST", "/devices", adm, {
        "deviceNo": no, "name": name, "categoryId": 1, "status": "正常", "runHours": run_hours
    }), lambda d: d.get("id"))


T = {u: login(u) for u in ["admin", "dispatcher", "engineer", "engineer2", "operator", "operator2"]}
ADM, DIS, ENG, ENG2, OPR, OPR2 = (T[u] for u in ["admin", "dispatcher", "engineer", "engineer2", "operator", "operator2"])

TABLES = ["work_order", "work_order_log", "work_order_part", "work_order_collab", "ops_case",
          "device", "device_risk_alert", "risk_feedback", "alert_record", "notification",
          "device_metric", "device_telemetry", "device_maintenance_record",
          "ai_conversation", "ai_message", "ai_feedback", "learning_sample", "model_iteration"]
START = {t: max_id(t) for t in TABLES}
CREATED_DOCS = []
BASE_DOCS = call("GET", "/ai/status", ADM)[2].get("docs")
BASE_CHUNKS = call("GET", "/ai/status", ADM)[2].get("chunks")
print(f"基线: docs={BASE_DOCS} chunks={BASE_CHUNKS} tables=" + json.dumps(START, ensure_ascii=False))


def cleanup():
    print("\n========== 清理测试数据 ==========")
    for did in list(CREATED_DOCS):
        try:
            call("DELETE", f"/knowledge/docs/{did}", ADM, timeout=30)
            CREATED_DOCS.remove(did)
        except Exception:
            pass
    conn = db()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM ops_case WHERE id > %s OR case_no LIKE 'T-AUD-%%'", (START["ops_case"],))
        cur.execute("DELETE FROM knowledge_triple WHERE doc_id IN (SELECT id FROM knowledge_doc WHERE title LIKE 'T-AUD-%%')")
        cur.execute("DELETE FROM knowledge_chunk WHERE doc_id IN (SELECT id FROM knowledge_doc WHERE title LIKE 'T-AUD-%%')")
        cur.execute("DELETE FROM knowledge_doc WHERE title LIKE 'T-AUD-%%'")
        cur.execute("DELETE FROM learning_sample WHERE id > %s", (START["learning_sample"],))
        cur.execute("DELETE FROM ai_feedback WHERE id > %s", (START["ai_feedback"],))
        cur.execute("DELETE FROM ai_message WHERE conversation_id > %s", (START["ai_conversation"],))
        cur.execute("DELETE FROM ai_conversation WHERE id > %s", (START["ai_conversation"],))
        cur.execute("DELETE FROM risk_feedback WHERE id > %s", (START["risk_feedback"],))
        cur.execute("DELETE FROM device_risk_alert WHERE id > %s", (START["device_risk_alert"],))
        cur.execute("DELETE FROM notification WHERE id > %s", (START["notification"],))
        cur.execute("DELETE FROM alert_record WHERE id > %s", (START["alert_record"],))
        cur.execute("DELETE FROM device_maintenance_record WHERE linked_order_id > %s OR device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-AUD-%%')", (START["work_order"],))
        cur.execute("DELETE FROM work_order_collab WHERE order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order_part WHERE order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order_log WHERE order_id > %s", (START["work_order"],))
        cur.execute("DELETE FROM work_order WHERE id > %s", (START["work_order"],))
        cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-AUD-%%')")
        cur.execute("DELETE FROM device_telemetry WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-AUD-%%')")
        cur.execute("DELETE FROM device WHERE device_no LIKE 'T-AUD-%%'")
    finally:
        conn.close()
    _redis_del("dashboard:summary:v1:t1")
    _redis_del("dashboard:summary:v1")
    left = q_one("SELECT COUNT(*) AS c FROM device WHERE device_no LIKE 'T-AUD-%%'")["c"]
    left_wo = q_one("SELECT COUNT(*) AS c FROM work_order WHERE id > %s", (START["work_order"],))["c"]
    st = call("GET", "/ai/status", ADM)[2] or {}
    print(f"   清理后残留: 测试设备={left} 新增工单={left_wo}; AI docs={st.get('docs')} chunks={st.get('chunks')}")
    if left or left_wo or st.get("docs") != BASE_DOCS or st.get("chunks") != BASE_CHUNKS:
        print("   WARN: 清理未完全回到基线")


try:
    # ------------------------------------------------------------------
    print("\n========== A. 权限拦截异常后的线程上下文清理 ==========")
    err("A1 操作工访问管理员接口被 403", call("POST", "/alerts/evaluate", OPR), 403)
    err("A2 403 之后无凭证请求仍为 401（不沿用上一个身份）", call("GET", "/devices", None), 401)
    ok("A3 403 之后调度员同类请求正常 200（不串角色）", call("POST", "/alerts/evaluate", DIS),
       lambda d: isinstance(d, dict) and "created" in d)
    err("A4 工程师访问管理员接口被 403 后，无凭证仍 401", call("DELETE", "/devices/999999", ENG), 403)
    err("A5 紧接着无凭证请求仍 401", call("GET", "/devices", None), 401)

    # ------------------------------------------------------------------
    print("\n========== B/C. AI 关联工单校验 + 反馈样本随会话删除 ==========")
    d_ai = create_device(ADM, "T-AUD-AI", "审计AI关联设备", 100)
    DEV_AI = d_ai["id"]
    o1 = ok("B1 操作工2上报工单 O1", call("POST", "/work-orders", OPR2, {
        "deviceId": DEV_AI, "title": "审计用测试工单一", "description": "用于验证 AI 关联工单权限校验", "faultType": "其他", "urgency": "低"
    }), lambda d: d["status"] == "待派单")
    O1 = o1["id"]
    conv_before = max_id("ai_conversation")
    err("B2 无关操作工携带他人 workOrderId 问 AI 被 403", call("POST", "/ai/ask", OPR, {
        "question": "这台设备异响怎么排查？", "deviceId": DEV_AI, "workOrderId": O1, "forceExtractive": True
    }), 403)
    check("B3 被拒请求不产生会话记录", max_id("ai_conversation") == conv_before
          and q_one("SELECT COUNT(*) AS c FROM ai_conversation WHERE order_id=%s", (O1,))["c"] == 0)
    err("B4 携带不存在的 workOrderId=999999 被 400 拒绝", call("POST", "/ai/ask", OPR, {
        "question": "这台设备异响怎么排查？", "workOrderId": 999999, "forceExtractive": True
    }), 400)
    o2 = ok("B5 操作工上报工单 O2 并取消", call("POST", "/work-orders", OPR, {
        "deviceId": DEV_AI, "title": "审计用测试工单二（将被取消）", "description": "用于验证已取消工单不可关联", "faultType": "其他", "urgency": "低"
    }), lambda d: d["id"])
    O2 = o2["id"]
    ok("B6 调度员取消 O2", call("POST", f"/work-orders/{O2}/cancel", DIS, {"reason": "审计测试取消"}), lambda d: d["status"] == "已取消")
    err("B7 携带已取消工单问 AI 被 400 拒绝", call("POST", "/ai/ask", OPR, {
        "question": "这台设备异响怎么排查？", "workOrderId": O2, "forceExtractive": True
    }), 400)
    ask = ok("B8 上报人本人（操作工2）携带 O1 问 AI 成功", call("POST", "/ai/ask", OPR2, {
        "question": "测试设备出现异常噪音应如何排查？", "deviceId": DEV_AI, "workOrderId": O1, "forceExtractive": True
    }, timeout=180), lambda d: d.get("messageId") and d.get("conversationId") and len(d.get("answer") or "") > 5)
    M1, CONV = ask["messageId"], ask["conversationId"]
    row = q_one("SELECT order_id, user_id FROM ai_conversation WHERE id=%s", (CONV,))
    check("B9 AI 会话正确绑定 order_id 与提问人", row and int(row["order_id"] or 0) == O1 and int(row["user_id"]) == 6, str(row))

    fb = ok("C1 提问人对 AI 回答点击采纳", call("POST", f"/ai/messages/{M1}/feedback", OPR2, {"action": "采纳"}),
            lambda d: d.get("feedback", {}).get("id") and d.get("sample", {}).get("id"))
    FB_ID = fb["feedback"]["id"]
    SAMPLE_ID = fb["sample"]["id"]
    check("C2 采纳反馈生成待审核 learning_sample 样本",
          q_one("SELECT COUNT(*) AS c FROM learning_sample WHERE id=%s AND source_type='ai_feedback' AND source_id=%s", (SAMPLE_ID, FB_ID))["c"] == 1)
    ok("C3 本人删除该 AI 会话成功", call("DELETE", f"/ai/conversations/{CONV}", OPR2))
    check("C4 删除会话后 ai_feedback 一并删除", q_one("SELECT COUNT(*) AS c FROM ai_feedback WHERE id=%s", (FB_ID,))["c"] == 0)
    check("C5 删除会话后派生 learning_sample 不残留（无孤儿样本）",
          q_one("SELECT COUNT(*) AS c FROM learning_sample WHERE id=%s OR (source_type='ai_feedback' AND source_id=%s)", (SAMPLE_ID, FB_ID))["c"] == 0)
    check("C6 删除会话后 ai_message/ai_conversation 清理干净",
          q_one("SELECT COUNT(*) AS c FROM ai_message WHERE conversation_id=%s", (CONV,))["c"] == 0
          and q_one("SELECT COUNT(*) AS c FROM ai_conversation WHERE id=%s", (CONV,))["c"] == 0)

    # ------------------------------------------------------------------
    print("\n========== D. 多工单设备状态机 ==========")
    d_m = create_device(ADM, "T-AUD-MULTI", "审计多工单设备", 200)
    DEV_M = d_m["id"]
    m1 = ok("D1 设备第一张工单上报", call("POST", "/work-orders", OPR, {
        "deviceId": DEV_M, "title": "多工单测试一", "description": "主维修工单", "faultType": "其他", "urgency": "中"
    }), lambda d: d["id"])
    MO1 = m1["id"]
    ok("D2 第一张工单派单给工程师", call("POST", f"/work-orders/{MO1}/assign", DIS, {"assigneeId": 3}), lambda d: d["status"] == "待接单")
    ok("D3 工程师接单（设备进入维修中）", call("POST", f"/work-orders/{MO1}/accept", ENG), lambda d: d["status"] == "维修中")
    dv = call("GET", f"/devices/{DEV_M}", ADM)[2]["device"]
    check("D4 设备状态=维修中", dv["status"] == "维修中", dv["status"])
    m2 = ok("D5 同设备第二张工单上报（待派单）", call("POST", "/work-orders", OPR, {
        "deviceId": DEV_M, "title": "多工单测试二", "description": "并发在办工单", "faultType": "其他", "urgency": "低"
    }), lambda d: d["id"])
    MO2 = m2["id"]
    ok("D6 第一张工单填写维修结果", call("POST", f"/work-orders/{MO1}/complete", ENG, {
        "repairResult": "更换密封件并试运行正常", "repairHours": 1.5
    }), lambda d: d["status"] == "待验收")
    ok("D7 第一张工单验收归档", call("POST", f"/work-orders/{MO1}/archive", DIS), lambda d: d["status"] == "已归档")
    dv = call("GET", f"/devices/{DEV_M}", ADM)[2]["device"]
    check("D8 仍有第二张在办工单时设备保持维修中（不误恢复正常）", dv["status"] == "维修中", dv["status"])
    ok("D9 取消第二张在办工单", call("POST", f"/work-orders/{MO2}/cancel", DIS, {"reason": "重复报修取消"}), lambda d: d["status"] == "已取消")
    dv = call("GET", f"/devices/{DEV_M}", ADM)[2]["device"]
    check("D10 取消最后一张在办工单后设备恢复正常", dv["status"] == "正常", dv["status"])

    # ------------------------------------------------------------------
    print("\n========== E. 遥测乱序到达不回退最新快照 ==========")
    d_t = create_device(ADM, "T-AUD-TEL", "审计遥测设备", 300)
    DEV_T = d_t["id"]
    now = datetime.now()
    ts_new = now.strftime("%Y-%m-%d %H:%M:%S")
    ts_old = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    n1 = ok("E1 写入最新时刻遥测 vibration=10", call("POST", "/telemetry/ingest", ADM, {
        "deviceId": DEV_T, "metricKey": "vibration", "metricName": "振动烈度", "metricValue": 10, "unit": "mm/s", "collectedAt": ts_new
    }), lambda d: d.get("snapshotUpdated") is True)
    o_old = ok("E2 乱序写入更早时刻遥测 vibration=5", call("POST", "/telemetry/ingest", ADM, {
        "deviceId": DEV_T, "metricKey": "vibration", "metricName": "振动烈度", "metricValue": 5, "unit": "mm/s", "collectedAt": ts_old
    }), lambda d: d.get("snapshotUpdated") is False)
    snap = q_one("SELECT metric_value, collected_at FROM device_metric WHERE device_id=%s AND metric_key='vibration'", (DEV_T,))
    check("E3 device_metric 最新快照保持 10 且未被旧时间戳覆盖", snap and float(snap["metric_value"]) == 10.0, str(snap))
    cnt = q_one("SELECT COUNT(*) AS c FROM device_telemetry WHERE device_id=%s AND metric_key='vibration'", (DEV_T,))["c"]
    check("E4 两个历史遥测点都保留（历史不回退）", cnt == 2, f"cnt={cnt}")
    detail = call("GET", f"/devices/{DEV_T}", ADM)[2]
    mv = [m for m in detail.get("metrics", []) if m.get("metricKey") == "vibration"]
    check("E5 设备详情运行参数仍为 10", len(mv) == 1 and float(mv[0]["metricValue"]) == 10.0, str(mv)[:160])

    # ------------------------------------------------------------------
    print("\n========== F. 规则预警 fault_freq 排除预防性工单 ==========")
    d_f = create_device(ADM, "T-AUD-FREQ", "审计故障频次设备", 0)
    DEV_F = d_f["id"]
    # 直接写入 8 张同设备工单（30 天内、非取消），阈值：>=8 警告，>=12 严重
    for i in range(8):
        q_exec("INSERT INTO work_order(tenant_id, order_no, title, description, device_id, fault_type, urgency, status, reporter_id, source_type, created_at, updated_at) "
               "VALUES (1,%s,%s,%s,%s,'预防性维护','中','待派单',5,'RISK_ALERT',NOW(),NOW())",
               (f"T-AUD-F-{i}-{int(time.time()*1000)%100000}", f"审计预防性工单{i}", "审计构造", DEV_F))
    ok("F1 触发预警扫描（预防性工单 8 张）", call("POST", "/alerts/evaluate", ADM), lambda d: isinstance(d, dict))
    alert_prev = q_one("SELECT COUNT(*) AS c FROM alert_record WHERE device_id=%s AND rule_code='FAULT_FREQ_30D'", (DEV_F,))["c"]
    check("F2 预防性维护工单不计入故障次数（不产生 fault_freq 预警）", alert_prev == 0, f"alerts={alert_prev}")
    q_exec("UPDATE work_order SET fault_type='故障', source_type='报修' WHERE device_id=%s AND order_no LIKE 'T-AUD-F-%%'", (DEV_F,))
    ok("F3 再次触发预警扫描（普通故障工单 8 张）", call("POST", "/alerts/evaluate", ADM), lambda d: isinstance(d, dict))
    alert_norm = q_one("SELECT id, rule_code, level, status FROM alert_record WHERE device_id=%s AND rule_code='FAULT_FREQ_30D' ORDER BY id DESC LIMIT 1", (DEV_F,))
    check("F4 普通故障工单达到阈值后正常生成 fault_freq 预警", alert_norm is not None and alert_norm["status"] == "未处理", str(alert_norm))

    # ------------------------------------------------------------------
    print("\n========== G. 同设备在办预防性工单复用（不重复派单） ==========")
    d_p = create_device(ADM, "T-AUD-PREV", "审计预防复用设备", 1200)
    DEV_P = d_p["id"]
    for i in (1, 2):
        q_exec("INSERT INTO device_risk_alert(tenant_id, risk_no, device_id, device_name, risk_level, risk_score, risk_window, factors_json, summary, suggestion, status, triggered_at, created_at) "
               "VALUES (1,%s,%s,%s,'高风险',72.5,'未来 24-72 小时','[]',%s,'安排预防性检修','未处理',NOW(),NOW())",
               (f"T-AUD-RK-{i}-{int(time.time()*1000)%100000}", DEV_P, "审计预防复用设备", f"审计风险提醒{i}"))
    alerts = q_all("SELECT id FROM device_risk_alert WHERE device_id=%s ORDER BY id", (DEV_P,))
    A1, A2 = alerts[0]["id"], alerts[1]["id"]
    g1 = ok("G1 第一条风险提醒转预防性工单成功（created=true）", call("POST", f"/risk/alerts/{A1}/to-work-order", ADM),
            lambda d: d.get("created") is True and d.get("workOrderId"))
    WO_P = g1["workOrderId"]
    g2 = ok("G2 第二条风险提醒复用同设备在办预防性工单（created=false 且同一工单）", call("POST", f"/risk/alerts/{A2}/to-work-order", ADM),
            lambda d: d.get("created") is False and d.get("workOrderId") == WO_P)
    open_cnt = q_one("SELECT COUNT(*) AS c FROM work_order WHERE device_id=%s AND source_type='RISK_ALERT' AND status IN ('待派单','待接单','维修中','待验收')", (DEV_P,))["c"]
    linked = q_one("SELECT status, work_order_id, work_order_no FROM device_risk_alert WHERE id=%s", (A2,))
    check("G3 同设备只存在一张在办预防性工单", open_cnt == 1, f"open={open_cnt}")
    check("G4 第二条提醒已处理并关联到同一工单", linked and linked["status"] == "已处理" and int(linked["work_order_id"]) == int(WO_P), str(linked))

    # ------------------------------------------------------------------
    print("\n========== H. 设备物理删除保护 ==========")
    d_del = create_device(ADM, "T-AUD-DEL", "审计有历史设备", 50)
    DEV_DEL = d_del["id"]
    q_exec("INSERT INTO device_metric(tenant_id, device_id, metric_key, metric_name, metric_value, unit) VALUES (1,%s,'vibration','振动烈度',3.2,'mm/s')", (DEV_DEL,))
    c, m = err("H1 存在运行参数/遥测历史的设备禁止物理删除", call("DELETE", f"/devices/{DEV_DEL}", ADM), 400)
    check("H2 拒绝原因明确提示停用或报废", m and ("禁止删除" in m or "停用" in m), str(m))
    d_fresh = create_device(ADM, "T-AUD-FRESH", "审计无历史设备", 0)
    ok("H3 无任何历史记录的测试设备仍可正常删除（不影响既有清理口径）", call("DELETE", f"/devices/{d_fresh['id']}", ADM))

    # ------------------------------------------------------------------
    print("\n========== I. 知识库文档删除清理闭环 ==========")
    stamp = int(time.time() * 1000) % 100000000
    kb_title = f"T-AUD-KB-{stamp}"
    kb = ok("I1 创建知识文档并由 AI 服务完成切片向量化", call("POST", "/knowledge/docs", ADM, {
        "title": kb_title, "sourceType": "设备手册", "fileName": "t-aud-kb.md",
        "content": "T-AUD 测试文档：空压机排气温度升高时，应优先检查冷却器散热片是否积灰、冷却水流量与进水温度是否正常，并检查润滑油位与温控阀动作。"
    }, timeout=180), lambda d: d.get("id") and int(d.get("indexed") or 0) == 1 and int(d.get("chunkCount") or 0) > 0)
    DOC_ID = kb["id"]
    CREATED_DOCS.append(DOC_ID)
    kb_chunks = q_one("SELECT COUNT(*) AS c FROM knowledge_chunk WHERE doc_id=%s", (DOC_ID,))["c"]
    check("I2 文档切片已落库", kb_chunks > 0, f"chunks={kb_chunks}")
    q_exec("INSERT INTO knowledge_triple(tenant_id, doc_id, fault_name, cause, solution, evidence, method) "
           "VALUES (1,%s,'T-AUD测试故障','测试原因','测试方案','审计测试','manual')", (DOC_ID,))
    q_exec("INSERT INTO ops_case(tenant_id, case_no, title, status, kb_doc_id, created_at, updated_at) "
           "VALUES (1,%s,'T-AUD 知识删除引用测试案例','已发布',%s,NOW(),NOW())",
           (f"T-AUD-KB-{stamp}", DOC_ID))
    check("I3 已构造三元组与经验案例对文档的引用",
          q_one("SELECT COUNT(*) AS c FROM knowledge_triple WHERE doc_id=%s", (DOC_ID,))["c"] == 1
          and q_one("SELECT COUNT(*) AS c FROM ops_case WHERE kb_doc_id=%s", (DOC_ID,))["c"] == 1)
    del_r = call("DELETE", f"/knowledge/docs/{DOC_ID}", ADM, timeout=30)
    ok("I4 删除知识文档成功且未触发 AI 回删切片行锁超时", del_r)
    if del_r[0] == 200:
        CREATED_DOCS.remove(DOC_ID)
    check("I5 文档、切片、三元组全部清理",
          q_one("SELECT COUNT(*) AS c FROM knowledge_doc WHERE id=%s", (DOC_ID,))["c"] == 0
          and q_one("SELECT COUNT(*) AS c FROM knowledge_chunk WHERE doc_id=%s", (DOC_ID,))["c"] == 0
          and q_one("SELECT COUNT(*) AS c FROM knowledge_triple WHERE doc_id=%s", (DOC_ID,))["c"] == 0)
    case_ref = q_one("SELECT kb_doc_id FROM ops_case WHERE case_no=%s", (f"T-AUD-KB-{stamp}",))
    check("I6 已发布经验案例的 kb_doc_id 被置空（不指向已删除文档）",
          case_ref is not None and case_ref["kb_doc_id"] is None, str(case_ref))
    st_after = call("GET", "/ai/status", ADM)[2] or {}
    check("I7 AI 服务文档/切片计数回到基线",
          st_after.get("docs") == BASE_DOCS and st_after.get("chunks") == BASE_CHUNKS,
          f"docs={st_after.get('docs')} chunks={st_after.get('chunks')} base={BASE_DOCS}/{BASE_CHUNKS}")

except Exception as e:
    import traceback
    traceback.print_exc()
    check("脚本执行未抛异常", False, str(e))
finally:
    cleanup()

passed = sum(1 for okflag, _, _ in RESULTS if okflag)
total = len(RESULTS)
print(f"\n========== logic_closure_audit 结果: {passed}/{total} 通过 ==========")
if passed != total:
    print("FAILED:")
    for okflag, name, detail in RESULTS:
        if not okflag:
            print(" -", name, detail)
    sys.exit(1)
