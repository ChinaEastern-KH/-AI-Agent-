# -*- coding: utf-8 -*-
"""
全量功能 / 逻辑 / 权限自动化测试（针对运行中的后端 :8080 与 AI 服务 :8000）
用法：python scripts/full_test.py
说明：会创建并清理测试数据；测试完成后把工单表恢复到测试前状态（按起始最大 ID 截断）。
"""
import io
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import pymysql

BASE = "http://127.0.0.1:8080"
API = BASE + "/api"
PWD = "123456"

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f"  -- {detail}" if (detail and not cond) else ""))


def _redis_del(key, host="127.0.0.1", port=6379, db=5):
    """用原生 RESP 协议删一个 Redis 键（不依赖 redis-py）。后端 Redis 配置：database=5。"""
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
            cmd("SELECT", db)
            cmd("DEL", key)
        print(f"   已清除 Redis 缓存键 {key} (db{db})")
    except Exception as e:
        print("   清除 Redis 缓存键跳过:", e)


def call(method, path, token=None, body=None, timeout=120, accept="application/json"):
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


def login_t(u, p, tenant_code):
    """带租户编码登录（多租户）"""
    return call("POST", "/auth/login", None, {"username": u, "password": p, "tenantCode": tenant_code})


def upload_file(path, token, filepath, filename="a.wav", ctype="audio/wav"):
    """multipart/form-data 上传单文件（仅标准库，用于语音上报 /ai/asr）"""
    boundary = "----aiops" + uuid.uuid4().hex
    with open(filepath, "rb") as f:
        content = f.read()
    body = ((f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
             f"Content-Type: {ctype}\r\n\r\n").encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8"))
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(API + path, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=360) as resp:
            j = json.loads(resp.read().decode("utf-8"))
            return j.get("code"), j.get("message"), j.get("data")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw.decode("utf-8"))
            return j.get("code"), j.get("message"), j.get("data")
        except Exception:
            return e.code, raw.decode("utf-8", "ignore")[:200], None


def db():
    return pymysql.connect(host="127.0.0.1", port=3307, user="root", password="", database="ai_ops",
                           charset="utf8mb4", autocommit=True)


# =====================================================================
print("\n========== A. 认证 ==========")
T = {}
for u in ["admin", "dispatcher", "engineer", "engineer2", "operator", "operator2"]:
    code, msg, data = login(u)
    check(f"A1 登录 {u}", code == 200 and data and data.get("token") and data["user"].get("roles"), f"code={code} msg={msg}")
    if data:
        T[u] = data["token"]
        check(f"A1 {u} 返回体不含密码哈希", "password" not in data["user"], str(data["user"].keys()))
ADM, DIS, ENG, ENG2, OPR, OPR2 = (T[u] for u in ["admin", "dispatcher", "engineer", "engineer2", "operator", "operator2"])
UID = {"admin": 1, "dispatcher": 2, "engineer": 3, "engineer2": 4, "operator": 5, "operator2": 6}
err("A2 错误密码被拒绝", login("admin", "wrong"), 401)
err("A3 不存在的用户被拒绝", login("nobody_x"), 401)
err("A4 无 Token 访问受保护接口", call("GET", "/devices"), 401)
err("A5 伪造 Token 被拒绝", call("GET", "/devices", "abc.def.ghi"), 401)
me = ok("A6 /auth/me 返回当前用户与角色", call("GET", "/auth/me", ENG), lambda d: d["username"] == "engineer" and "ENGINEER" in d["roles"])
ok("A7 健康检查公开可访问", call("GET", "/system/health"), lambda d: d["mysql"] is True and d["redis"] is True)
err("A8 登录缺少字段", call("POST", "/auth/login", None, {"username": "admin"}), 400)

# =====================================================================
print("\n========== B. 角色权限（RBAC） ==========")
err("B1 操作工新增设备被拒", call("POST", "/devices", OPR, {"deviceNo": "X", "name": "x", "categoryId": 1}), 403)
err("B2 调度员新增设备被拒", call("POST", "/devices", DIS, {"deviceNo": "X", "name": "x", "categoryId": 1}), 403)
err("B3 操作工派单被拒", call("POST", "/work-orders/1/assign", OPR, {"assigneeId": 3}), 403)
err("B4 操作工归档被拒", call("POST", "/work-orders/1/archive", OPR), 403)
err("B5 操作工查看用户列表被拒", call("GET", "/users", OPR), 403)
err("B6 工程师查看工程师下拉被拒", call("GET", "/users/engineers", ENG), 403)
err("B7 操作工新增知识文档被拒", call("POST", "/knowledge/docs", OPR, {"title": "t", "content": "c" * 30}), 403)
err("B8 操作工重建索引被拒", call("POST", "/knowledge/reindex", OPR), 403)
err("B9 操作工新增备件被拒", call("POST", "/spare-parts", OPR, {"partNo": "X", "name": "x"}), 403)
err("B10 操作工新增用户被拒", call("POST", "/users", OPR, {"username": "x", "realName": "x", "roles": ["OPERATOR"]}), 403)
ok("B11 操作工可读设备/工单/备件/知识库/看板", call("GET", "/dashboard/summary", OPR))
for p in ["/devices?page=1&size=5", "/work-orders?page=1&size=5", "/spare-parts", "/knowledge/docs", "/ai/status"]:
    ok(f"B11 操作工可读 {p.split('?')[0]}", call("GET", p, OPR))
wb_op = ok("B11a 操作工工作台返回「我的报修」角色指标与 4 个快捷入口",
           call("GET", "/workbench/overview", OPR),
           lambda d: d["role"] == "OPERATOR" and d["stats"][0]["key"] == "myReports" and len(d["quickActions"]) == 4
           and d["todoGroups"][0]["title"] == "我的在办工单")
ok("B11b 工程师工作台返回待我接单/正在维修/绩效指标",
   call("GET", "/workbench/overview", ENG),
   lambda d: d["role"] == "ENGINEER" and any(s["key"] == "waitAccept" for s in d["stats"])
   and any(s["key"] == "avgRepairHours" for s in d["stats"]))
ok("B11c 调度员工作台含待派单池与工程师负载",
   call("GET", "/workbench/overview", DIS),
   lambda d: d["role"] == "DISPATCHER" and any(g["key"] == "pendingAssign" for g in d["todoGroups"])
   and d.get("watchType") == "load" and len(d.get("watchList") or []) >= 2)
ok("B11d 管理员工作台返回全局统计与治理入口",
   call("GET", "/workbench/overview", ADM),
   lambda d: d["role"] == "ADMIN" and any(s["key"] == "deviceTotal" for s in d["stats"])
   and any(s["key"] == "lowStock" for s in d["stats"]))
ok("B11e 操作工工单列表自动限定为本人上报",
   call("GET", "/work-orders?page=1&size=100", OPR),
   lambda d: d["total"] > 0 and all(o.get("reporterId") == UID["operator"] for o in d["records"]))
ok("B11f 工程师工单列表默认只返回指派给本人的工单",
   call("GET", "/work-orders?page=1&size=100", ENG),
   lambda d: d["total"] > 0 and all(o.get("assigneeId") == UID["engineer"] for o in d["records"]))
_all_orders = ok("B11g 管理员可查看全量工单", call("GET", "/work-orders?page=1&size=100", ADM), lambda d: d["total"] > 0)
_other = next((o for o in _all_orders["records"] if o.get("reporterId") != UID["operator"]), None)
if _other:
    err("B11h 操作工不能查看他人工单详情", call("GET", f"/work-orders/{_other['id']}", OPR), 403)
else:
    check("B11h 操作工不能查看他人工单详情", False, "未找到用于隔离校验的他人工单")
ok("B11i 操作工看板/工单页权限保持不变", call("GET", "/dashboard/summary", OPR), lambda d: d.get("deviceTotal") is not None)
ok("B12 调度员可获取工程师下拉", call("GET", "/users/engineers", DIS), lambda d: len(d) >= 2)
err("B13 调度员不能新增用户", call("POST", "/users", DIS, {"username": "x", "realName": "x", "roles": ["OPERATOR"]}), 403)
err("B14 工程师不能派单", call("POST", "/work-orders/1/assign", ENG, {"assigneeId": 3}), 403)

# =====================================================================
print("\n========== C. 设备台账 ==========")
dev_page = ok("C1 设备分页 total=20", call("GET", "/devices?page=1&size=10", ADM), lambda d: d["total"] == 20 and len(d["records"]) == 10)
ok("C2 关键字「空压机」命中 3 台", call("GET", "/devices?keyword=空压机", ADM), lambda d: d["total"] == 3)
ok("C3 按状态筛选（种子设备 3/5/9 均有在办工单，处于维修中）", call("GET", "/devices?status=维修中", ADM), lambda d: d["total"] == 3 and all(r["status"] == "维修中" for r in d["records"]))
cats = ok("C4 类别列表 9 个", call("GET", "/device-categories", ADM), lambda d: len(d) == 9)
ok("C5 按类别筛选", call("GET", f"/devices?categoryId={cats[0]['id']}", ADM), lambda d: d["total"] > 0 and all(r["categoryId"] == cats[0]["id"] for r in d["records"]))
ok("C6 全部设备列表 20", call("GET", "/devices/all", ADM), lambda d: len(d) == 20)
d1 = ok("C7 设备详情含运行参数", call("GET", "/devices/1", ADM), lambda d: d["device"]["name"] == "1号空压机" and len(d["metrics"]) > 0)
code, ctype, raw = call("GET", "/devices/1/qrcode", ADM, accept="image/png")
check("C8 二维码返回 PNG", code == 200 and isinstance(raw, (bytes, bytearray)) and raw[:8] == b"\x89PNG\r\n\x1a\n", f"code={code} type={ctype}")
err("C9 不存在的设备", call("GET", "/devices/99999", ADM), 400)
err("C10 新增设备编号重复", call("POST", "/devices", ADM, {"deviceNo": "DEV-KY-001", "name": "重复", "categoryId": 1}), 400)
err("C11 新增设备类别无效", call("POST", "/devices", ADM, {"deviceNo": "T-DEV-1", "name": "测试", "categoryId": 999}), 400)
err("C12 新增设备状态非法", call("POST", "/devices", ADM, {"deviceNo": "T-DEV-1", "name": "测试", "categoryId": 1, "status": "随便写"}), 400)
tdev = ok("C13 管理员新增设备", call("POST", "/devices", ADM, {"deviceNo": "T-DEV-1", "name": "测试设备", "categoryId": 1, "status": "正常", "model": "T1"}),
          lambda d: d["id"] and d["qrCode"] == "T-DEV-1")
ok("C14 修改设备", call("PUT", f"/devices/{tdev['id']}", ADM, {"deviceNo": "T-DEV-1", "name": "测试设备-改", "categoryId": 1, "status": "正常"}), lambda d: d["name"] == "测试设备-改")
err("C15 删除有关联工单的设备被拒", call("DELETE", "/devices/1", ADM), 400)
ok("C16 删除无关联工单的测试设备", call("DELETE", f"/devices/{tdev['id']}", ADM))
err("C17 删除不存在设备", call("DELETE", "/devices/99999", ADM), 400)

# =====================================================================
print("\n========== D. 工单状态机 ==========")
conn = db()
cur = conn.cursor()
cur.execute("SELECT MAX(id) FROM work_order")
START_MAX_ID = cur.fetchone()[0] or 0
cur.execute("SELECT stock FROM spare_part WHERE id=1")
STOCK0 = cur.fetchone()[0]
cur.execute("SELECT COALESCE(MAX(id),0) FROM notification")
START_NOTIF_ID = cur.fetchone()[0]
cur.execute("SELECT COALESCE(MAX(id),0) FROM device_risk_alert")
START_RISK_ALERT_ID = cur.fetchone()[0]
cur.execute("SELECT COALESCE(MAX(id),0) FROM risk_feedback")
START_FEEDBACK_ID = cur.fetchone()[0]
# 经验案例 / 反馈学习闭环：记录起始最大 ID，清理时只删除本轮新增
cur.execute("SELECT COALESCE(MAX(id),0) FROM ops_case"); START_OPS_CASE_ID = cur.fetchone()[0]
cur.execute("SELECT COALESCE(MAX(id),0) FROM ai_feedback"); START_AI_FEEDBACK_ID = cur.fetchone()[0]
cur.execute("SELECT COALESCE(MAX(id),0) FROM learning_sample"); START_SAMPLE_ID = cur.fetchone()[0]
cur.execute("SELECT COALESCE(MAX(id),0) FROM model_iteration"); START_ITER_ID = cur.fetchone()[0]
# P1：备份测试前的风险模型配置（通常为空），测试结束后原样恢复
_cur_cfg = conn.cursor(pymysql.cursors.DictCursor)
_cur_cfg.execute("SELECT * FROM risk_model_config WHERE tenant_id=1 ORDER BY id")
START_CFG_ROWS = _cur_cfg.fetchall()
_cur_cfg.close()
conn.close()


def new_order(token=OPR, dev=5, **kw):
    # 故障类型使用种子中已有的类型（异响漏油），避免测试归档工单污染知识图谱的 Fault 节点集合
    body = {"deviceId": dev, "title": kw.get("title", "自动化测试工单"), "description": "自动化测试用故障描述", "faultType": "异响漏油", "urgency": "中"}
    body.update({k: v for k, v in kw.items() if k != "title"})
    return call("POST", "/work-orders", token, body)


o = ok("D1 操作工上报故障 -> 待派单", new_order(), lambda d: d["status"] == "待派单" and d["orderNo"].startswith("WO") and d["reporterName"] == "张伟" and len(d["orderNo"]) == 13)
OID = o["id"]
err("D2 上报缺少设备", call("POST", "/work-orders", OPR, {"title": "x", "description": "y"}), 400)
err("D3 上报缺少标题", call("POST", "/work-orders", OPR, {"deviceId": 5, "description": "y"}), 400)
err("D4 停用设备(7)不可报修", new_order(dev=7), 400)
o_u = ok("D5 非法紧急度被归一为「中」", new_order(dev=6, urgency="紧急!!!"), lambda d: d["urgency"] == "中")
OID_U = o_u["id"]
err("D6 待派单状态不可接单", call("POST", f"/work-orders/{OID}/accept", ENG2), 400)
err("D7 待派单状态不可完成维修", call("POST", f"/work-orders/{OID}/complete", ENG2, {"repairResult": "x"}), 400)
err("D8 待派单状态不可归档", call("POST", f"/work-orders/{OID}/archive", DIS), 400)
err("D9 派单给非工程师角色被拒", call("POST", f"/work-orders/{OID}/assign", DIS, {"assigneeId": 5}), 400)
err("D10 派单给不存在的用户被拒", call("POST", f"/work-orders/{OID}/assign", DIS, {"assigneeId": 9999}), 400)
ok("D11 调度员派单给赵敏 -> 待接单", call("POST", f"/work-orders/{OID}/assign", DIS, {"assigneeId": 4}), lambda d: d["status"] == "待接单" and d["assigneeName"] == "赵敏" and d["assignedAt"])
err("D12 重复派单被拒", call("POST", f"/work-orders/{OID}/assign", DIS, {"assigneeId": 4}), 400)
err("D13 非被指派工程师(王强)接单被拒 403", call("POST", f"/work-orders/{OID}/accept", ENG), 403)
ok("D14 被指派工程师接单 -> 维修中，设备置维修中", call("POST", f"/work-orders/{OID}/accept", ENG2), lambda d: d["status"] == "维修中" and d["device"]["status"] == "维修中")
err("D15 重复接单被拒", call("POST", f"/work-orders/{OID}/accept", ENG2), 400)
err("D16 维修工时为负数被拒", call("POST", f"/work-orders/{OID}/complete", ENG2, {"repairResult": "x", "repairHours": -1}), 400)
err("D17 维修结果为空被拒", call("POST", f"/work-orders/{OID}/complete", ENG2, {"repairResult": "", "repairHours": 1}), 400)
err("D18 备件用量超过库存被拒且事务回滚", call("POST", f"/work-orders/{OID}/complete", ENG2,
                                               {"repairResult": "x", "repairHours": 1, "parts": [{"partId": 1, "quantity": STOCK0 + 100}]}), 400)
conn = db(); cur = conn.cursor()
cur.execute("SELECT stock FROM spare_part WHERE id=1"); s = cur.fetchone()[0]
cur.execute("SELECT status FROM work_order WHERE id=%s", (OID,)); st = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM work_order_part WHERE order_id=%s", (OID,)); pc = cur.fetchone()[0]
conn.close()
check("D18 库存未扣减、工单仍为维修中、无备件记录", s == STOCK0 and st == "维修中" and pc == 0, f"stock={s} status={st} parts={pc}")
err("D19 备件不存在被拒", call("POST", f"/work-orders/{OID}/complete", ENG2, {"repairResult": "x", "parts": [{"partId": 9999, "quantity": 1}]}), 400)
ok("D20 完成维修(含备件) -> 待验收", call("POST", f"/work-orders/{OID}/complete", ENG2,
                                        {"repairResult": "更换轴承，复测正常", "repairHours": 1.5, "parts": [{"partId": 1, "quantity": 2}]}),
   lambda d: d["status"] == "待验收" and float(d["repairHours"]) == 1.5 and len(d["parts"]) == 1)
conn = db(); cur = conn.cursor(); cur.execute("SELECT stock FROM spare_part WHERE id=1"); s2 = cur.fetchone()[0]; conn.close()
check("D21 备件库存精确扣减 2", s2 == STOCK0 - 2, f"before={STOCK0} after={s2}")
err("D22 重复提交维修结果被拒", call("POST", f"/work-orders/{OID}/complete", ENG2, {"repairResult": "x"}), 400)
err("D23 待验收状态不可取消", call("POST", f"/work-orders/{OID}/cancel", DIS, {"reason": "x"}), 400)
ok("D24 验收归档 -> 已归档；设备仍有其它在办工单（种子待验收单）时保持维修中", call("POST", f"/work-orders/{OID}/archive", DIS), lambda d: d["status"] == "已归档" and d["device"]["status"] == "维修中" and d["archivedAt"])
err("D25 重复归档被拒", call("POST", f"/work-orders/{OID}/archive", DIS), 400)
det = ok("D26 详情日志链完整", call("GET", f"/work-orders/{OID}", ADM),
         lambda d: [l["action"] for l in d["logs"]] == ["CREATE", "ASSIGN", "ACCEPT", "COMPLETE", "ARCHIVE"] and len(d["parts"]) == 1)
ok("D27 列表 scope=assigned 只返回本人负责的工单", call("GET", "/work-orders?scope=assigned&status=已归档", ENG2), lambda d: OID in [r["id"] for r in d["records"]] and all(r["assigneeId"] == 4 for r in d["records"]))
ok("D28 列表 scope=reported 只返回本人上报的工单", call("GET", "/work-orders?scope=reported&page=1&size=50", OPR),
   lambda d: len(d["records"]) > 0 and all(r["reporterId"] == 5 for r in d["records"]) and OID in [r["id"] for r in d["records"]])
ok("D29 关键字搜索命中新建工单", call("GET", "/work-orders?keyword=自动化测试工单", ADM), lambda d: d["total"] >= 1)
ok("D30 状态多值筛选", call("GET", "/work-orders?status=待派单,待接单&page=1&size=50", ADM), lambda d: all(r["status"] in ("待派单", "待接单") for r in d["records"]) and len(d["records"]) > 0)

# 取消流程
oc = ok("D31 新建工单用于取消", new_order(title="取消测试", dev=6), lambda d: d["status"] == "待派单")
ok("D32 调度员取消工单 -> 已取消并记录原因", call("POST", f"/work-orders/{oc['id']}/cancel", DIS, {"reason": "重复报修"}), lambda d: d["status"] == "已取消" and d["cancelReason"] == "重复报修")
err("D33 已取消工单不可再操作", call("POST", f"/work-orders/{oc['id']}/assign", DIS, {"assigneeId": 4}), 400)

# 同设备多工单：归档一张不应把设备恢复为正常
conn = db(); cur = conn.cursor(); cur.execute("SELECT status FROM device WHERE id=6"); dev6_before = cur.fetchone()[0]; conn.close()
oa = ok("D34 同设备工单 A 上报", new_order(title="多单A", dev=6), lambda d: d["status"] == "待派单")
ob = ok("D34 同设备工单 B 上报", new_order(title="多单B", dev=6), lambda d: d["status"] == "待派单")
for x in (oa, ob):
    ok(f"D35 工单{x['id']}派单", call("POST", f"/work-orders/{x['id']}/assign", DIS, {"assigneeId": 4}), lambda d: d["status"] == "待接单")
    ok(f"D35 工单{x['id']}接单", call("POST", f"/work-orders/{x['id']}/accept", ENG2), lambda d: d["status"] == "维修中")
ok("D36 工单A完成维修", call("POST", f"/work-orders/{oa['id']}/complete", ENG2, {"repairResult": "A完成", "repairHours": 1}), lambda d: d["status"] == "待验收")
ra = call("POST", f"/work-orders/{oa['id']}/archive", DIS)
check("D37 工单B仍维修中时归档A，设备应保持「维修中」", ra[0] == 200 and ra[2]["device"]["status"] == "维修中", f"status={ra[2]['device']['status'] if ra[2] else ra[1]}")
ok("D38 工单B完成维修", call("POST", f"/work-orders/{ob['id']}/complete", ENG2, {"repairResult": "B完成", "repairHours": 1}), lambda d: d["status"] == "待验收")
rb = call("POST", f"/work-orders/{ob['id']}/archive", DIS)
# o_u（D5 创建在设备6上的待派单工单）仍未取消，属于在办工单：多工单状态机下设备应保持维修中
check("D39 设备6仍有待派单工单 o_u 时，最后一张维修单归档后设备保持「维修中」",
      rb[0] == 200 and rb[2]["device"]["status"] == "维修中", f"status={rb[2]['device']['status'] if rb[2] else rb[1]}")
ok("D39b 取消设备6上最后一张在办工单 o_u", call("POST", f"/work-orders/{o_u['id']}/cancel", DIS, {"reason": "测试清理未派单"}), lambda d: d["status"] == "已取消")
conn = db(); cur = conn.cursor(); cur.execute("SELECT status FROM device WHERE id=6"); dev6_after = cur.fetchone()[0]; conn.close()
check("D39c 设备6无任何在办工单后恢复「正常」", dev6_after == "正常", f"after={dev6_after} before_capture={dev6_before}")
err("D40 不存在的工单", call("GET", "/work-orders/999999", ADM), 400)

# =====================================================================
print("\n========== E. 备件 ==========")
parts = ok("E1 备件列表 12 条", call("GET", "/spare-parts", ADM), lambda d: len(d) == 12)
low = ok("E2 低库存筛选", call("GET", "/spare-parts?lowStock=true", ADM),
         lambda d: len(d) >= 1 and all(p["stock"] <= p["safetyStock"] for p in d) and len(d) == len([p for p in parts if p["stock"] <= p["safetyStock"]]))
ok("E3 关键字搜索", call("GET", "/spare-parts?keyword=SP-002", ADM), lambda d: len(d) == 1 and d[0]["partNo"] == "SP-002")
tp = ok("E4 新增备件", call("POST", "/spare-parts", ADM, {"partNo": "T-SP-1", "name": "测试备件", "stock": 3, "safetyStock": 2, "unit": "件", "location": "Z-00"}), lambda d: d["id"])
err("E5 备件编码重复", call("POST", "/spare-parts", ADM, {"partNo": "T-SP-1", "name": "重复"}), 400)
err("E6 负数库存被拒", call("POST", "/spare-parts", ADM, {"partNo": "T-SP-2", "name": "负库存", "stock": -1}), 400)
ok("E7 修改备件库存", call("PUT", f"/spare-parts/{tp['id']}", ADM, {"partNo": "T-SP-1", "name": "测试备件", "stock": 1, "safetyStock": 2, "unit": "件"}), lambda d: d["stock"] == 1)
ok("E8 新库存触发低库存筛选命中", call("GET", "/spare-parts?lowStock=true&keyword=T-SP-1", ADM), lambda d: len(d) == 1)
ok("E9 删除测试备件", call("DELETE", f"/spare-parts/{tp['id']}", ADM))
err("E10 删除不存在备件", call("DELETE", "/spare-parts/99999", ADM), 400)

# =====================================================================
print("\n========== F. 知识库 ==========")
docs = ok("F1 文档列表 8 篇且全部已索引", call("GET", "/knowledge/docs", ADM), lambda d: len(d) == 8 and all(x["indexed"] == 1 and x["chunkCount"] > 0 for x in d) and all(x["content"] is None for x in d))
dd = ok("F2 文档详情含原文与切片", call("GET", "/knowledge/docs/1", ADM), lambda d: len(d["doc"]["content"]) > 100 and len(d["chunks"]) == d["doc"]["chunkCount"] > 0)
err("F3 正文过短被拒", call("POST", "/knowledge/docs", ADM, {"title": "短", "content": "太短"}), 400)
err("F4 缺少标题被拒", call("POST", "/knowledge/docs", ADM, {"title": "", "content": "x" * 50}), 400)
tdoc = ok("F5 新增文档并自动向量化", call("POST", "/knowledge/docs", ADM, {"title": "测试-自动化工装夹具维护手册", "sourceType": "专家经验", "fileName": "test.md",
                                                                      "content": "自动化测试用夹具维护手册。" * 40}),
          lambda d: d["indexed"] == 1 and d["chunkCount"] >= 1)
ok("F6 新增后切片已回写数据库", call("GET", f"/knowledge/docs/{tdoc['id']}", ADM), lambda d: len(d["chunks"]) == tdoc["chunkCount"])
ok("F7 修改文档并重新向量化", call("PUT", f"/knowledge/docs/{tdoc['id']}", ADM, {"title": "测试-自动化工装夹具维护手册(修订)", "sourceType": "专家经验",
                                                                            "content": "修订后的夹具维护手册内容。" * 30}), lambda d: d["indexed"] == 1)
sr = ok("F8 混合检索返回结果与三项目标分", call("POST", "/knowledge/search", OPR, {"query": "空压机排气温度高 冷却器积灰", "topK": 5}),
        lambda d: len(d["results"]) == 5 and all("hybridScore" in r and "score" in r and "keywordOverlap" in r for r in d["results"]))
check("F8 检索结果按混合分降序", [r["hybridScore"] for r in sr["results"]] == sorted([r["hybridScore"] for r in sr["results"]], reverse=True))
err("F9 检索词为空", call("POST", "/knowledge/search", OPR, {"query": " "}), 400)
ok("F10 删除测试文档", call("DELETE", f"/knowledge/docs/{tdoc['id']}", ADM))
err("F11 已删除文档不可读", call("GET", f"/knowledge/docs/{tdoc['id']}", ADM), 400)
ri = ok("F12 全量重建索引恢复 8 篇", call("POST", "/knowledge/reindex", ADM, timeout=360), lambda d: d["docs"] == 8 and d["success"] == 8 and d["failed"] == 0 and d["chunks"] == 37)
conn = db(); cur = conn.cursor(); cur.execute("SELECT COUNT(*) FROM knowledge_chunk WHERE doc_id=%s", (tdoc["id"],)); left = cur.fetchone()[0]; conn.close()
check("F13 删除文档后数据库切片同步清除", left == 0, f"left={left}")

# =====================================================================
print("\n========== G. AI 智能诊断 ==========")
st = ok("G1 AI 状态在线", call("GET", "/ai/status", OPR), lambda d: d["healthy"] is True and d["chunks"] == 37 and d["docs"] == 8)
q = "1号空压机排气温度高是什么原因？" + uuid.uuid4().hex[:6]
a1 = ok("G2 带设备提问返回回答/引用/参数", call("POST", "/ai/ask", OPR, {"question": q, "deviceId": 1}, timeout=360),
        lambda d: len(d["answer"]) > 50 and len(d["citations"]) >= 1 and d["device"]["name"] == "1号空压机" and len(d["metrics"]) > 0 and d["conversationId"])
check("G2 回答含引用标记与故障关键词", "[1]" in a1["answer"] and ("排气温度" in a1["answer"] or "温度" in a1["answer"]), a1["answer"][:120])
check("G2 首次未命中缓存", a1.get("cached") is False, str(a1.get("cached")))
a2 = ok("G3 相同问题再次提问命中缓存", call("POST", "/ai/ask", OPR, {"question": q, "deviceId": 1}, timeout=60), lambda d: d.get("cached") is True)
a3 = ok("G4 不关联设备提问", call("POST", "/ai/ask", OPR, {"question": "皮带输送机跑偏如何调整？" + uuid.uuid4().hex[:4]}, timeout=360),
        lambda d: len(d["answer"]) > 30 and len(d["citations"]) >= 1)
a4 = ok("G5 文本自动识别设备「2号离心泵」", call("POST", "/ai/ask", OPR, {"question": "2号离心泵振动超标、轴承温度高如何检修？" + uuid.uuid4().hex[:4]}, timeout=360),
        lambda d: d.get("device") is not None and "离心泵" in d["device"]["name"])
check("G5 识别到的设备为 2号离心泵", a4.get("device") is not None and "离心泵" in a4["device"]["name"], str(a4.get("device")))
a5 = ok("G6 不存在的设备 ID 不致崩溃（按纯知识库回答）", call("POST", "/ai/ask", OPR, {"question": "注塑机锁模爬行原因？" + uuid.uuid4().hex[:4], "deviceId": 99999}, timeout=360),
        lambda d: len(d["answer"]) > 30 and d.get("device") is None)
check("G6 无效设备 ID 时 device 为空", a5.get("device") is None, str(a5.get("device")))
err("G7 空问题被拒", call("POST", "/ai/ask", OPR, {"question": "   "}), 400)
conv1 = a1["conversationId"]
a6 = ok("G8 在同一会话内追问", call("POST", "/ai/ask", OPR, {"question": "那冷却器应该怎么清洗？" + uuid.uuid4().hex[:4], "deviceId": 1, "conversationId": conv1}, timeout=360),
        lambda d: d["conversationId"] == conv1)
err("G9 他人会话不可追加提问", call("POST", "/ai/ask", ENG, {"question": "继续问", "conversationId": conv1}), 403)
err("G10 他人会话不可查看", call("GET", f"/ai/conversations/{conv1}/messages", ENG), 403)
err("G11 他人会话不可删除", call("DELETE", f"/ai/conversations/{conv1}", ENG), 403)
msgs = ok("G12 会话消息为 user/assistant 交替且引用可解析", call("GET", f"/ai/conversations/{conv1}/messages", OPR),
          lambda d: len(msgs := d) == 4 and [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"] and isinstance(msgs[1]["citations"], list) and len(msgs[1]["citations"]) >= 1)
convs = ok("G13 会话列表仅本人可见且含消息数", call("GET", "/ai/conversations", OPR), lambda d: conv1 in [c["id"] for c in d] and all(c["userId"] == 5 for c in d) and all(c["messageCount"] >= 2 for c in d))
ok("G14 管理员可查看他人会话", call("GET", f"/ai/conversations/{conv1}/messages", ADM), lambda d: len(d) == 4)
ok("G15 本人删除会话", call("DELETE", f"/ai/conversations/{conv1}", OPR))
err("G16 删除后不可再读", call("GET", f"/ai/conversations/{conv1}/messages", OPR), 400)
err("G17 不存在的会话", call("GET", "/ai/conversations/999999/messages", ADM), 400)

# =====================================================================
print("\n========== H. 看板一致性 ==========")
conn = db(); cur = conn.cursor()
cur.execute("SELECT status, COUNT(*) FROM work_order GROUP BY status"); db_status = dict(cur.fetchall())
cur.execute("SELECT status, COUNT(*) FROM device GROUP BY status"); db_dev = dict(cur.fetchall())
cur.execute("SELECT COUNT(*) FROM device"); db_devtotal = cur.fetchone()[0]
cur.execute("SELECT fault_type, COUNT(*) FROM work_order WHERE status='已归档' GROUP BY fault_type ORDER BY COUNT(*) DESC"); db_fault = cur.fetchall()
cur.execute("SELECT COUNT(*) FROM spare_part WHERE stock <= safety_stock"); db_low = cur.fetchone()[0]
conn.close()
dash = ok("H1 看板可读", call("GET", "/dashboard/summary", ADM), lambda d: True)
check("H2 在办工单数与数据库一致", dash["orderActive"] == sum(db_status.get(s, 0) for s in ("待派单", "待接单", "维修中", "待验收")), f"api={dash['orderActive']} db={db_status}")
check("H3 工单总数一致", dash["orderTotal"] == sum(db_status.values()), f"api={dash['orderTotal']} db={sum(db_status.values())}")
check("H4 状态分布各值一致", {i["name"]: i["value"] for i in dash["statusDistribution"]} == {s: db_status.get(s, 0) for s in ("待派单", "待接单", "维修中", "待验收", "已归档", "已取消")})
check("H5 设备统计一致", dash["deviceTotal"] == db_devtotal and dash["deviceNormal"] == db_dev.get("正常", 0) and dash["deviceRepairing"] == db_dev.get("维修中", 0) and dash["deviceStopped"] == db_dev.get("停用", 0),
      f"api={dash['deviceTotal']},{dash['deviceNormal']},{dash['deviceRepairing']},{dash['deviceStopped']} db={db_dev}")
names = [f["name"] for f in dash["faultDistribution"]]
cat_names = {c["name"] for c in cats}
check("H6 故障分布按「故障类型」统计且数量与库一致（不混入设备类别）",
      len(names) == min(8, len(db_fault)) and all(f["value"] == dict(db_fault).get(f["name"], 0) for f in dash["faultDistribution"]) and not (set(names) & cat_names),
      f"names={names} db={db_fault}")
check("H7 低库存备件数一致且含库位", len(dash["lowStockParts"]) == db_low and all("location" in p for p in dash["lowStockParts"]))
check("H8 完成率 = 已归档/(总数-已取消)", abs(dash["completionRate"] - round(dash["orderArchived"] * 100.0 / max(1, dash["orderTotal"] - dash["orderCancelled"]), 1)) < 0.11)
check("H9 近 6 月趋势为 6 个月且月份连续", len(dash["trend"]) == 6 and dash["trend"][-1]["month"] == time.strftime("%Y-%m"))
# 缓存一致性：新建工单后看板应立即变化
oc2 = ok("H10 新建工单用于缓存一致性校验", new_order(title="缓存校验", dev=5), lambda d: d["status"] == "待派单")
dash2 = call("GET", "/dashboard/summary", ADM)[2]
check("H11 工单变更后看板立即刷新（缓存已失效）", dash2["orderTotal"] == dash["orderTotal"] + 1 and dash2["orderPending"] == dash["orderPending"] + 1, f"before={dash['orderTotal']} after={dash2['orderTotal']} pending {dash['orderPending']}->{dash2['orderPending']}")
ok("H12 取消该工单", call("POST", f"/work-orders/{oc2['id']}/cancel", DIS, {"reason": "测试"}), lambda d: d["status"] == "已取消")

# =====================================================================
print("\n========== I. 用户管理 ==========")
uname = "t_user_" + uuid.uuid4().hex[:5]
err("I1 用户名为空", call("POST", "/users", ADM, {"username": "", "realName": "x", "roles": ["OPERATOR"]}), 400)
err("I2 角色为空", call("POST", "/users", ADM, {"username": uname, "realName": "x", "roles": []}), 400)
err("I3 角色不存在", call("POST", "/users", ADM, {"username": uname, "realName": "x", "roles": ["SUPERMAN"]}), 400)
tu = ok("I4 新增用户(默认密码)", call("POST", "/users", ADM, {"username": uname, "realName": "测试用户", "roles": ["OPERATOR"], "workerNo": "T001"}),
        lambda d: d["roles"] == ["OPERATOR"] and "password" not in d)
err("I5 用户名重复", call("POST", "/users", ADM, {"username": uname, "realName": "x", "roles": ["OPERATOR"]}), 400)
c, m, ld = login(uname)
check("I6 新用户默认密码 123456 可登录", c == 200, m)
TU = ld["token"] if ld else None
ok("I7 停用用户", call("PUT", f"/users/{tu['id']}", ADM, {"realName": "测试用户", "status": 0, "roles": ["OPERATOR"]}), lambda d: d["status"] == 0)
err("I8 停用后登录被拒 403", login(uname), 403)
err("I9 停用后旧 Token 立即失效", call("GET", "/auth/me", TU), 401)
ok("I10 重新启用", call("PUT", f"/users/{tu['id']}", ADM, {"realName": "测试用户", "status": 1, "roles": ["OPERATOR"]}), lambda d: d["status"] == 1)
_, _, ld = login(uname); TU = ld["token"]
ok("I11 启用后登录可用", call("GET", "/auth/me", TU), lambda d: d["username"] == uname)
ok("I12 修改角色为 ENGINEER", call("PUT", f"/users/{tu['id']}", ADM, {"realName": "测试用户", "roles": ["ENGINEER"]}), lambda d: d["roles"] == ["ENGINEER"])
check("I13 角色变更对旧 Token 立即生效", call("GET", "/auth/me", TU)[2]["roles"] == ["ENGINEER"])
err("I14 密码过短", call("PUT", f"/users/{tu['id']}", ADM, {"realName": "测试用户", "password": "123", "roles": ["ENGINEER"]}), 400)
ok("I15 修改密码", call("PUT", f"/users/{tu['id']}", ADM, {"realName": "测试用户", "password": "abc12345", "roles": ["ENGINEER"]}))
err("I16 旧密码失效", login(uname), 401)
check("I17 新密码可登录", login(uname, "abc12345")[0] == 200)
err("I18 不能停用 admin(id=1)", call("PUT", "/users/1", ADM, {"status": 0, "roles": ["ADMIN"]}), 400)
ok("I19 admin 的 ADMIN 角色不可被移除", call("PUT", "/users/1", ADM, {"roles": ["OPERATOR"]}))
check("I19 admin 角色仍为 ADMIN", call("GET", "/auth/me", ADM)[2]["roles"] == ["ADMIN"])
err("I20 不能删除 admin", call("DELETE", "/users/1", ADM), 400)
err("I21 非管理员不能删除用户", call("DELETE", "/users/2", DIS), 403)
ok("I22 测试用户(现已是工程师且无工单)上报一张工单", new_order(TU, dev=5, title="待删除用户工单"), lambda d: d["status"] == "待派单")
err("I23 删除有关联工单的用户被拒", call("DELETE", f"/users/{tu['id']}", ADM), 400)
# 用户关键字搜索
ok("I25 用户搜索命中", call("GET", f"/users?keyword={uname}", ADM), lambda d: len(d) == 1)
ok("I26 工程师下拉包含新工程师", call("GET", "/users/engineers", DIS), lambda d: tu["id"] in [u["id"] for u in d])

# =====================================================================
print("\n========== J. 文件上传 ==========")


def upload(token, filename, content, ctype):
    boundary = "----aiops" + uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(API + "/files/upload", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode()); return j.get("code"), j.get("message"), j.get("data")
    except urllib.error.HTTPError as e:
        j = json.loads(e.read().decode()); return j.get("code"), j.get("message"), j.get("data")


png = b"\x89PNG\r\n\x1a\n" + b"0" * 200
up = ok("J1 上传 PNG 成功", upload(OPR, "a.png", png, "image/png"), lambda d: d["url"].startswith("/uploads/") and d["url"].endswith(".png"))
with urllib.request.urlopen(BASE + up["url"], timeout=10) as r:
    check("J2 上传文件可经 /uploads 访问且内容一致", r.status == 200 and r.headers.get("Content-Type", "").startswith("image/") and r.read() == png)
err("J3 上传 .txt 被拒", upload(OPR, "a.txt", b"hello", "text/plain"), 400)
err("J4 未登录不可上传", upload("", "a.png", png, "image/png"), 401)
oi = ok("J5 工单携带图片 URL", new_order(dev=5, title="带图工单", imageUrl=up["url"]), lambda d: d["imageUrl"] == up["url"])
ok("J6 取消带图工单", call("POST", f"/work-orders/{oi['id']}/cancel", DIS, {"reason": "测试"}), lambda d: d["status"] == "已取消")

# =====================================================================
print("\n========== K. 健壮性 ==========")
req = urllib.request.Request(API + "/work-orders", data=b"{bad json", method="POST", headers={"Content-Type": "application/json", "Authorization": "Bearer " + ADM})
try:
    with urllib.request.urlopen(req, timeout=10) as r:
        j = json.loads(r.read().decode()); check("K1 非法 JSON 请求体返回 400", j.get("code") == 400, str(j))
except urllib.error.HTTPError as e:
    j = json.loads(e.read().decode()); check("K1 非法 JSON 请求体返回 400", j.get("code") == 400, str(j))
err("K2 字段类型错误(设备ID为字符串)", call("POST", "/work-orders", ADM, {"deviceId": "abc", "title": "x", "description": "y"}), 400)
c, m, _ = call("GET", "/not-exist-route", ADM)
check("K3 不存在的路由返回 404", c == 404, f"code={c}")
err("K4 分页参数非法", call("GET", "/devices?page=abc", ADM), 400)
ok("K5 AI 健康状态字段", call("GET", "/system/health", None), lambda d: d["ai"] is True and d["status"] == "UP")

# =====================================================================
print("\n========== L. 规则预警引擎 ==========")
import re as _re

# 准备三台临时设备：TD(正常, 维保逾期 + 振动) / TD2(停用) / TD3(正常, 振动：警告→忽略→严重)
td = ok("L0 新增临时设备 TD（正常）", call("POST", "/devices", ADM, {"deviceNo": "T-ALT-1", "name": "测试预警设备", "categoryId": 1, "status": "正常"}),
        lambda d: d["id"] and d["qrCode"] == "T-ALT-1")
TD = td["id"]
td2 = ok("L0 新增临时设备 TD2（停用）", call("POST", "/devices", ADM, {"deviceNo": "T-ALT-2", "name": "测试预警设备2", "categoryId": 1, "status": "停用"}),
         lambda d: d["id"])
TD2 = td2["id"]
td3 = ok("L0 新增临时设备 TD3（正常）", call("POST", "/devices", ADM, {"deviceNo": "T-ALT-3", "name": "测试预警设备3", "categoryId": 1, "status": "正常"}),
         lambda d: d["id"])
TD3 = td3["id"]

conn = db(); cur = conn.cursor()
# TD：上次维保 40 天前、周期 30 天 -> 逾期 10 天（警告）；振动 4.8 mm/s（>4.5 警告，<7.1 严重）
cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 40 DAY), maintenance_cycle_days=30 WHERE id=%s", (TD,))
cur.execute("INSERT INTO device_metric(device_id, metric_key, metric_name, metric_value, unit) VALUES(%s,'vibration','振动烈度',4.8,'mm/s')", (TD,))
# TD2：停用设备，即使指标与维保都严重超限也不应产生预警
cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 200 DAY), maintenance_cycle_days=30 WHERE id=%s", (TD2,))
cur.execute("INSERT INTO device_metric(device_id, metric_key, metric_name, metric_value, unit) VALUES(%s,'vibration','振动烈度',9.9,'mm/s')", (TD2,))
# TD3：振动 4.8（警告）
cur.execute("INSERT INTO device_metric(device_id, metric_key, metric_name, metric_value, unit) VALUES(%s,'vibration','振动烈度',4.8,'mm/s')", (TD3,))
conn.close()


def td_alerts(dev_id=None, rule_code=None):
    c = db(); cu = c.cursor(pymysql.cursors.DictCursor)
    q = "SELECT * FROM alert_record WHERE device_id=%s"; args = [dev_id or TD]
    if rule_code:
        q += " AND rule_code=%s"; args.append(rule_code)
    q += " ORDER BY id"
    cu.execute(q, args); rows = cu.fetchall(); c.close(); return rows


def db_open_count():
    c = db(); cu = c.cursor(); cu.execute("SELECT COUNT(*) FROM alert_record WHERE status='未处理'"); n = cu.fetchone()[0]; c.close(); return n


ev1 = ok("L1 管理员手动评估规则引擎返回统计", call("POST", "/alerts/evaluate", ADM),
         lambda d: all(k in d for k in ("rules", "devices", "checked", "created", "escalated", "suppressed", "open", "durationMs"))
         and d["rules"] == 17 and d["devices"] == 20 + 3 and d["checked"] > 0)
r_td = td_alerts()
check("L2 TD 触发生成 2 条警告（VIBRATION_HIGH + MAINTENANCE_DUE）",
      len(r_td) == 2 and {r["rule_code"] for r in r_td} == {"VIBRATION_HIGH", "MAINTENANCE_DUE"}
      and all(r["level"] == "警告" and r["status"] == "未处理" for r in r_td),
      f"rows={[(r['rule_code'], r['level'], r['status']) for r in r_td]}")
check("L3 预警编号格式 AL+yyyyMMdd+3位流水", all(_re.match(r"^AL\d{11}$", r["alert_no"]) for r in r_td) and len({r["alert_no"] for r in r_td}) == len(r_td),
      str([r["alert_no"] for r in r_td]))
by_rule = {r["rule_code"]: r for r in r_td}
check("L4 警告阈值与触发值正确（振动 4.8/4.5 mm/s；维保逾期 10/30 天）",
      float(by_rule["VIBRATION_HIGH"]["metric_value"]) == 4.8 and float(by_rule["VIBRATION_HIGH"]["threshold"]) == 4.5
      and by_rule["VIBRATION_HIGH"]["unit"] == "mm/s" and float(by_rule["MAINTENANCE_DUE"]["metric_value"]) == 10
      and float(by_rule["MAINTENANCE_DUE"]["threshold"]) == 30 and "逾期维保 10 天" in by_rule["MAINTENANCE_DUE"]["message"],
      str([(r["rule_code"], float(r["metric_value"]), float(r["threshold"]), r["message"]) for r in r_td]))
check("L4 TD3 振动触发 1 条警告；停用设备 TD2 不产生任何预警", len(td_alerts(TD3)) == 1 and td_alerts(TD3)[0]["level"] == "警告" and len(td_alerts(TD2)) == 0,
      f"td3={len(td_alerts(TD3))} td2={len(td_alerts(TD2))}")

ev2 = ok("L5 重复评估去重：未处理预警不重复生成", call("POST", "/alerts/evaluate", ADM),
         lambda d: d["created"] == 0 and d["escalated"] == 0 and len(td_alerts(TD)) == 2 and len(td_alerts(TD3)) == 1)
check("L5 评估返回的未处理数与数据库一致", ev2["open"] == db_open_count(), f"api={ev2['open']} db={db_open_count()}")

# 忽略（警告级）：TD3 的警告被忽略后，同级不再重复生成
r3 = td_alerts(TD3, "VIBRATION_HIGH")[0]
ig = ok("L6 管理员忽略 TD3 警告", call("POST", f"/alerts/{r3['id']}/ignore", ADM, {"note": "传感器待校准，先观察"}), 
        lambda d: d["status"] == "已忽略" and d["handlerName"] == "系统管理员" and d["handledAt"] and d["handleNote"] == "传感器待校准，先观察")
ev3 = ok("L7 已忽略的同级预警再次评估不重复生成", call("POST", "/alerts/evaluate", ADM),
         lambda d: d["created"] == 0 and len(td_alerts(TD3)) == 1 and d["suppressed"] >= 1)
# 升级：TD3 读数 7.5（>7.1 严重）→ 已忽略的「警告」升级为「严重」应重新告警
conn = db(); cur = conn.cursor()
cur.execute("INSERT INTO device_metric(device_id, metric_key, metric_name, metric_value, unit) VALUES(%s,'vibration','振动烈度',7.5,'mm/s')", (TD3,))
# TD：维保逾期 50 天（>=30 严重）；振动 7.5（>7.1 严重）
cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 80 DAY) WHERE id=%s", (TD,))
cur.execute("INSERT INTO device_metric(device_id, metric_key, metric_name, metric_value, unit) VALUES(%s,'vibration','振动烈度',7.5,'mm/s')", (TD,))
conn.close()
ev4 = ok("L8 读数升高触发升级：已忽略的警告→严重重新告警，未处理预警原记录升级", call("POST", "/alerts/evaluate", ADM),
         lambda d: d["created"] == 1 and d["escalated"] == 2)
r3b = td_alerts(TD3)
check("L8 TD3：旧记录保持已忽略(警告)，新生成 1 条未处理(严重)", len(r3b) == 2 and r3b[0]["status"] == "已忽略" and r3b[0]["level"] == "警告"
      and r3b[1]["status"] == "未处理" and r3b[1]["level"] == "严重" and float(r3b[1]["threshold"]) == 7.1 and r3b[1]["id"] != r3b[0]["id"],
      str([(r["id"], r["level"], r["status"]) for r in r3b]))
r_td = td_alerts(TD)
td_by_rule = {r["rule_code"]: r for r in r_td}
check("L8 TD：两条未处理预警原地升级为严重，记录数不变", len(r_td) == 2 and all(r["level"] == "严重" and r["status"] == "未处理" for r in r_td)
      and float(td_by_rule["VIBRATION_HIGH"]["threshold"]) == 7.1
      and float(td_by_rule["MAINTENANCE_DUE"]["metric_value"]) == 50,
      str([(r["id"], r["rule_code"], r["level"], float(r["threshold"]), float(r["metric_value"])) for r in r_td]))
ok("L8 管理员忽略 TD3 严重预警（后续同严重级别不再重复告警）", call("POST", f"/alerts/{r3b[1]['id']}/ignore", ADM, {"note": "已知问题"}), lambda d: d["status"] == "已忽略")

# 忽略 TD 的振动预警（严重）：现场确认误报 -> 不再重复；插入更高读数仍为严重也抑制
vrow = [r for r in r_td if r["rule_code"] == "VIBRATION_HIGH"][0]
ok("L9 管理员忽略 TD 振动(严重)预警", call("POST", f"/alerts/{vrow['id']}/ignore", ADM, {"note": "现场确认探头松动，误报"}), lambda d: d["status"] == "已忽略")
ok("L9 忽略后再次评估不重复生成", call("POST", "/alerts/evaluate", ADM), lambda d: d["created"] == 0 and len(td_alerts(TD, "VIBRATION_HIGH")) == 1)
conn = db(); cur = conn.cursor()
cur.execute("INSERT INTO device_metric(device_id, metric_key, metric_name, metric_value, unit) VALUES(%s,'vibration','振动烈度',8.2,'mm/s')", (TD,))
conn.close()
ok("L10 已忽略严重预警，新读数仍为严重级别也不重复告警（仅警告→严重才重新告警）", call("POST", "/alerts/evaluate", ADM),
   lambda d: d["created"] == 0 and len(td_alerts(TD, "VIBRATION_HIGH")) == 1)

# 处理流程与权限：TD 的维保预警（严重、未处理）
mrow = [r for r in td_alerts(TD, "MAINTENANCE_DUE") if r["status"] == "未处理"][0]
err("L11 操作工无权处理预警", call("POST", f"/alerts/{mrow['id']}/handle", OPR, {"note": "x"}), 403)
err("L11 操作工无权忽略预警", call("POST", f"/alerts/{mrow['id']}/ignore", OPR, {"note": "x"}), 403)
h = ok("L12 工程师处理预警 -> 已处理并记录处理人", call("POST", f"/alerts/{mrow['id']}/handle", ENG, {"note": "已补做维保并更换润滑脂"}),
       lambda d: d["status"] == "已处理" and d["handlerName"] == "王强" and d["handledAt"] and d["handleNote"] == "已补做维保并更换润滑脂")
err("L13 已处理预警不可重复处理", call("POST", f"/alerts/{mrow['id']}/handle", ADM, {"note": "x"}), 400)
err("L13 已处理预警不可再忽略", call("POST", f"/alerts/{mrow['id']}/ignore", ADM, {"note": "x"}), 400)
err("L13 忽略不存在的预警", call("POST", "/alerts/999999/handle", ADM, {"note": "x"}), 400)
ev5 = ok("L14 已处理且无新证据（逾期仍 50 天）再次评估不重复生成", call("POST", "/alerts/evaluate", ADM),
         lambda d: d["created"] == 0 and len(td_alerts(TD, "MAINTENANCE_DUE")) == 1 and d["suppressed"] >= 2)
# 逾期加剧：40 -> 80 天（超过处置时记录的 50 天）→ 重新告警
time.sleep(1.1)
conn = db(); cur = conn.cursor()
cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 110 DAY) WHERE id=%s", (TD,))
conn.close()
ev6 = ok("L15 维保逾期加剧（逾期 80 天 > 处置时 50 天）重新生成预警", call("POST", "/alerts/evaluate", ADM),
         lambda d: d["created"] == 1 and len(td_alerts(TD, "MAINTENANCE_DUE")) == 2)
mrows = td_alerts(TD, "MAINTENANCE_DUE")
check("L15 新预警为未处理/严重，旧预警保持已处理", mrows[0]["status"] == "已处理" and mrows[1]["status"] == "未处理" and mrows[1]["level"] == "严重"
      and float(mrows[1]["metric_value"]) == 80 and mrows[1]["id"] != mrows[0]["id"], str([(r["id"], r["status"], r["level"], float(r["metric_value"])) for r in mrows]))
ig2 = ok("L16 调度员忽略新预警", call("POST", f"/alerts/{mrows[1]['id']}/ignore", DIS, {"note": "已排期本月大修"}), lambda d: d["status"] == "已忽略" and d["handlerName"] == "李建国")
ok("L16 忽略后评估不再生成", call("POST", "/alerts/evaluate", ADM), lambda d: d["created"] == 0 and len(td_alerts(TD, "MAINTENANCE_DUE")) == 2)

# 规则读取 / 校验 / 权限
rules = ok("L17 规则列表 17 条且全部启用", call("GET", "/alerts/rules", ADM), lambda d: len(d) == 17 and all(r["enabled"] == 1 for r in d))
ok("L17 操作工可只读规则列表", call("GET", "/alerts/rules", OPR), lambda d: len(d) == 17)
err("L18 操作工无权修改规则", call("PUT", f"/alerts/rules/{rules[0]['id']}", OPR, {"enabled": 0}), 403)
err("L18 工程师无权修改规则", call("PUT", f"/alerts/rules/{rules[0]['id']}", ENG, {"enabled": 0}), 403)
err("L19 非法比较符被拒", call("PUT", f"/alerts/rules/{rules[0]['id']}", ADM, {"operator": "=="}), 400)
err("L19 严重阈值小于警告阈值（> 类规则）被拒", call("PUT", f"/alerts/rules/{rules[0]['id']}", ADM, {"operator": ">", "warnValue": 5, "critValue": 4}), 400)
err("L19 负阈值被拒", call("PUT", f"/alerts/rules/{rules[0]['id']}", ADM, {"warnValue": -1}), 400)
err("L19 enabled 非 0/1 被拒", call("PUT", f"/alerts/rules/{rules[0]['id']}", ADM, {"enabled": 2}), 400)
err("L19 规则不存在", call("PUT", "/alerts/rules/999999", ADM, {"enabled": 1}), 400)
mr = [r for r in rules if r["ruleCode"] == "MAINTENANCE_DUE"][0]
ok("L20 管理员停用规则", call("PUT", f"/alerts/rules/{mr['id']}", ADM, {"enabled": 0}), lambda d: d["enabled"] == 0)
ok("L20 管理员恢复启用规则", call("PUT", f"/alerts/rules/{mr['id']}", ADM, {"enabled": 1}), lambda d: d["enabled"] == 1)
err("L21 操作工无权手动评估", call("POST", "/alerts/evaluate", OPR), 403)
err("L21 工程师无权手动评估", call("POST", "/alerts/evaluate", ENG), 403)

# 汇总 / 列表 / 筛选 / 看板一致性
conn = db(); cur = conn.cursor()
cur.execute("SELECT status, COUNT(*) FROM alert_record GROUP BY status"); ast = dict(cur.fetchall())
cur.execute("SELECT COUNT(*) FROM alert_record WHERE status='未处理' AND level='严重'"); db_sev = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM alert_record WHERE status='未处理' AND level='警告'"); db_warn = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM alert_record"); db_all = cur.fetchone()[0]
cur.execute("SELECT alert_no FROM alert_record WHERE device_id=%s ORDER BY id LIMIT 1", (TD,)); td_no = cur.fetchone()[0]
cur.execute("SELECT alert_no FROM alert_record WHERE status='未处理'"); open_nos = {r[0] for r in cur.fetchall()}
conn.close()
sm = ok("L22 预警汇总统计可读", call("GET", "/alerts/summary", ADM), lambda d: d["total"] == db_all and d["open"] == ast.get("未处理", 0)
        and d["severe"] == db_sev and d["warning"] == db_warn and d["handled"] == ast.get("已处理", 0) and d["ignored"] == ast.get("已忽略", 0)
        and d["rulesTotal"] == 17 and d["rulesEnabled"] == 17)
check("L22 汇总 recent 未处理数 = min(5, open) 且严重优先", len(sm["recent"]) == min(5, sm["open"]) and all(r["status"] == "未处理" for r in sm["recent"])
      and [r["level"] for r in sm["recent"]] == sorted([r["level"] for r in sm["recent"]], key=lambda x: 0 if x == "严重" else 1),
      str([(r["alertNo"], r["level"]) for r in sm["recent"]]))
pg = ok("L23 预警分页列表", call("GET", "/alerts?page=1&size=5", ADM), lambda d: d["total"] == db_all and len(d["records"]) == 5 and all(r["status"] == "未处理" or r["status"] in ("已处理", "已忽略") for r in d["records"]))
flt = ok("L23 状态+级别组合筛选", call("GET", "/alerts?status=未处理&level=严重&page=1&size=50", ADM),
         lambda d: d["total"] == db_sev and all(r["status"] == "未处理" and r["level"] == "严重" for r in d["records"]))
kw = ok("L23 关键字按预警编号搜索", call("GET", f"/alerts?keyword={td_no}", ADM), lambda d: d["total"] == 1 and d["records"][0]["alertNo"] == td_no)
ok("L23 关键字无匹配返回空列表", call("GET", "/alerts?keyword=zzz_none_999", ADM), lambda d: d["total"] == 0 and d["records"] == [])
dash3 = ok("L24 看板预警卡片与预警库一致", call("GET", "/dashboard/summary", ADM),
           lambda d: d["alertOpen"] == ast.get("未处理", 0) and d["alertSevere"] == db_sev and d["alertWarning"] == db_warn
           and len(d["recentAlerts"]) == min(5, ast.get("未处理", 0))
           and all(r["alertNo"] in open_nos and r["level"] in ("严重", "警告") and r.get("message") for r in d["recentAlerts"])
           and d["recentAlerts"][0]["level"] == "严重")
ok("L25 操作工可读预警列表与汇总", call("GET", "/alerts/summary", OPR), lambda d: d["total"] == db_all)

# =====================================================================
print("\n========== M. 绩效统计 ==========")
conn = db(); cur = conn.cursor()
# 先清理 L 段临时预警设备（T-ALT-1/2/3），使后续 M/N 段（及图谱重建）面对的就是 20 台种子设备
cur.execute("DELETE FROM work_order_log WHERE order_id IN (SELECT id FROM work_order WHERE order_no LIKE 'WOFQ%')")
cur.execute("DELETE FROM work_order WHERE order_no LIKE 'WOFQ%'")
cur.execute("DELETE FROM device_risk_alert WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-ALT-%')")
cur.execute("DELETE FROM alert_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-ALT-%')")
cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-ALT-%')")
cur.execute("DELETE FROM device WHERE device_no LIKE 'T-ALT-%'")


def scalar(sql, args=None):
    cur.execute(sql, args or ())
    return cur.fetchone()[0]


perf = ok("M1 管理员获取绩效统计", call("GET", "/stats/performance", ADM),
          lambda d: all(k in d for k in ("overview", "engineers", "monthly", "topFaults", "onTimeThresholdHours")) and len(d["engineers"]) >= 2)
ok("M2 调度员可查看绩效统计", call("GET", "/stats/performance", DIS), lambda d: "overview" in d)
err("M3 操作工无权查看绩效统计", call("GET", "/stats/performance", OPR), 403)
err("M4 工程师无权查看绩效统计", call("GET", "/stats/performance", ENG), 403)
o = perf["overview"]
db_valid = scalar("SELECT COUNT(*) FROM work_order WHERE status<>'已取消'")
db_arch = scalar("SELECT COUNT(*) FROM work_order WHERE status='已归档'")
db_active = scalar("SELECT COUNT(*) FROM work_order WHERE status IN ('待派单','待接单','维修中','待验收')")
check("M5 有效工单数（不含已取消）与库一致", o["orderTotal"] == db_valid, f"api={o['orderTotal']} db={db_valid}")
check("M6 已归档数一致", o["orderArchived"] == db_arch, f"api={o['orderArchived']} db={db_arch}")
check("M7 在办工单数一致", o["orderActive"] == db_active, f"api={o['orderActive']} db={db_active}")
check("M8 整体完成率 = 已归档 / 有效工单", abs(o["completionRate"] - round(db_arch * 100.0 / max(1, db_valid), 1)) < 0.11, f"api={o['completionRate']}")
db_avg_repair = float(scalar("SELECT AVG(repair_hours) FROM work_order WHERE status='已归档' AND repair_hours IS NOT NULL") or 0)
db_avg_resp = float(scalar("SELECT AVG(TIMESTAMPDIFF(MINUTE, created_at, accepted_at))/60 FROM work_order WHERE status<>'已取消' AND accepted_at IS NOT NULL") or 0)
db_avg_resolve = float(scalar("SELECT AVG(TIMESTAMPDIFF(MINUTE, created_at, archived_at))/60 FROM work_order WHERE status='已归档' AND archived_at IS NOT NULL") or 0)
db_den = scalar("SELECT COUNT(*) FROM work_order WHERE status='已归档' AND accepted_at IS NOT NULL AND completed_at IS NOT NULL")
db_num = scalar("SELECT COUNT(*) FROM work_order WHERE status='已归档' AND accepted_at IS NOT NULL AND completed_at IS NOT NULL AND TIMESTAMPDIFF(MINUTE, accepted_at, completed_at) <= 480")
check("M9 平均维修工时 MTTR 与库一致", abs(o["avgRepairHours"] - round(db_avg_repair, 1)) < 0.11, f"api={o['avgRepairHours']} db={db_avg_repair:.2f}")
check("M10 平均响应时长（上报→接单）与库一致", abs(o["avgResponseHours"] - round(db_avg_resp, 1)) < 0.11, f"api={o['avgResponseHours']} db={db_avg_resp:.2f}")
check("M11 平均闭环时长（上报→归档）与库一致", abs(o["avgResolveHours"] - round(db_avg_resolve, 1)) < 0.11, f"api={o['avgResolveHours']} db={db_avg_resolve:.2f}")
check("M12 8 小时内完成率与库一致", abs(o["onTimeRate"] - round(db_num * 100.0 / max(1, db_den), 1)) < 0.11, f"api={o['onTimeRate']} db={db_num}/{db_den}")
db_eng = scalar("SELECT COUNT(DISTINCT u.id) FROM sys_user u JOIN sys_user_role ur ON ur.user_id=u.id JOIN sys_role r ON r.id=ur.role_id WHERE r.code='ENGINEER'")
eng_names = {e["name"] for e in perf["engineers"]}
check("M13 工程师人数与数据库一致（含 I 段临时测试工程师；孤儿角色行不计入）",
      o["engineerCount"] == db_eng and len(perf["engineers"]) == db_eng and {"王强", "赵敏"} <= eng_names,
      f"api={o['engineerCount']} list={len(perf['engineers'])} db={db_eng} names={eng_names}")
for e in perf["engineers"]:
    uid = e["userId"]
    asg = scalar("SELECT COUNT(*) FROM work_order WHERE assignee_id=%s AND status<>'已取消'", (uid,))
    arc = scalar("SELECT COUNT(*) FROM work_order WHERE assignee_id=%s AND status='已归档'", (uid,))
    act = scalar("SELECT COUNT(*) FROM work_order WHERE assignee_id=%s AND status IN ('待派单','待接单','维修中','待验收')", (uid,))
    arp = float(scalar("SELECT AVG(repair_hours) FROM work_order WHERE assignee_id=%s AND status='已归档' AND repair_hours IS NOT NULL", (uid,)) or 0)
    asum = float(scalar("SELECT COALESCE(SUM(repair_hours),0) FROM work_order WHERE assignee_id=%s AND status='已归档' AND repair_hours IS NOT NULL", (uid,)) or 0)
    u_den = scalar("SELECT COUNT(*) FROM work_order WHERE assignee_id=%s AND status='已归档' AND accepted_at IS NOT NULL AND completed_at IS NOT NULL", (uid,))
    u_num = scalar("SELECT COUNT(*) FROM work_order WHERE assignee_id=%s AND status='已归档' AND accepted_at IS NOT NULL AND completed_at IS NOT NULL AND TIMESTAMPDIFF(MINUTE, accepted_at, completed_at) <= 480", (uid,))
    u_resp = float(scalar("SELECT AVG(TIMESTAMPDIFF(MINUTE, created_at, accepted_at))/60 FROM work_order WHERE assignee_id=%s AND status<>'已取消' AND accepted_at IS NOT NULL", (uid,)) or 0)
    u_res = float(scalar("SELECT AVG(TIMESTAMPDIFF(MINUTE, created_at, archived_at))/60 FROM work_order WHERE assignee_id=%s AND status='已归档' AND archived_at IS NOT NULL", (uid,)) or 0)
    cond = (e["assigned"] == asg and e["archived"] == arc and e["active"] == act
            and abs(e["completionRate"] - round(arc * 100.0 / max(1, asg), 1)) < 0.11
            and abs(e["avgRepairHours"] - round(arp, 1)) < 0.11
            and abs(e["totalRepairHours"] - round(asum, 1)) < 0.11
            and abs(e["avgResponseHours"] - round(u_resp, 1)) < 0.11
            and abs(e["avgResolveHours"] - round(u_res, 1)) < 0.11
            and abs(e["onTimeRate"] - round(u_num * 100.0 / max(1, u_den), 1)) < 0.11
            and sum(e["byUrgency"].values()) == arc and sum(e["byMonth"].values()) == arc
            and e["urgentArchived"] == e["byUrgency"].get("高", 0))
    check(f"M14 工程师 {e['name']} 各项指标与数据库逐项一致", cond,
          f"api={ {k: e[k] for k in ('assigned','archived','active','completionRate','avgRepairHours','totalRepairHours','avgResponseHours','avgResolveHours','onTimeRate')} } db={(asg, arc, act, round(arp,1), round(u_resp,1), round(u_res,1), u_num, u_den)}")
monthly = perf["monthly"]
check("M15 近 6 月趋势为 6 个月且末月为当月", len(monthly) == 6 and monthly[-1]["month"] == time.strftime("%Y-%m") and [m["month"] for m in monthly] == sorted(m["month"] for m in monthly),
      str([m["month"] for m in monthly]))
okm = True; mdetail = []
for m in monthly:
    dbm = scalar("SELECT COUNT(*) FROM work_order WHERE status='已归档' AND DATE_FORMAT(archived_at,'%%Y-%%m')=%s", (m["month"],))
    esum = sum(m.get(e["name"], 0) for e in perf["engineers"])
    okm &= (m["total"] == dbm and esum == m["total"])
    mdetail.append((m["month"], m["total"], dbm, esum))
check("M16 每月归档数=数据库归档数=各工程师分月之和", okm, str(mdetail))
cur.execute("SELECT fault_type, COUNT(*) c FROM work_order WHERE status='已归档' GROUP BY fault_type ORDER BY c DESC")
dbf = dict(cur.fetchall())
tf = perf["topFaults"]
top8_vals = sorted(dbf.values(), reverse=True)[:8]
check("M17 故障类型 TOP8 与库一致且按数量降序（并列按任意顺序）",
      len(tf) == min(8, len(dbf)) and all(tf[i]["value"] >= tf[i + 1]["value"] for i in range(len(tf) - 1))
      and all(dbf.get(x["name"]) == x["value"] for x in tf) and sorted(x["value"] for x in tf) == sorted(top8_vals)
      and len({x["name"] for x in tf}) == len(tf),
      f"api={[(x['name'], x['value']) for x in tf]} db={dbf}")
check("M18 按期完成阈值 8 小时", perf["onTimeThresholdHours"] == 8.0)
conn.close()

# =====================================================================
print("\n========== N. Neo4j 知识图谱增强检索 ==========")
import os as _os
_st_graph = call("GET", "/ai/status", ADM)
_graph_conn = bool(_st_graph[0] == 200 and _st_graph[2] and _st_graph[2].get("graph", {}).get("connected"))
SKIP_GRAPH = _os.getenv("SKIP_NEO4J", "") == "1" or ("--skip-neo4j" in sys.argv) or not _graph_conn
SKIPPED_COUNT = 0
if SKIP_GRAPH:
    print(f"[SKIP] Neo4j 图谱未连接或未启用（graph.connected={_graph_conn}），跳过 N1~N17 图谱专项 18 项断言；设置 SKIP_NEO4J=0 且启动 Neo4j 可完整执行")
    SKIPPED_COUNT = 18
# 先清理 D/I/J 段创建的测试工单：图谱按「已归档工单」聚合 HAS_FAULT，测试工单会改变关系数，需在种子工单基础上验收 71/202
_c = db(); _cur = _c.cursor()
_cur.execute("SELECT id FROM work_order WHERE id > %s", (START_MAX_ID,))
_tmp_ids = [r[0] for r in _cur.fetchall()]
if _tmp_ids:
    _ph = ",".join(["%s"] * len(_tmp_ids))
    _cur.execute(f"DELETE FROM work_order_log WHERE order_id IN ({_ph})", _tmp_ids)
    _cur.execute(f"DELETE FROM work_order_part WHERE order_id IN ({_ph})", _tmp_ids)
    _cur.execute(f"DELETE FROM work_order WHERE id IN ({_ph})", _tmp_ids)
    print(f"   已清理测试工单 {len(_tmp_ids)} 张（ids {_tmp_ids[0]}~{_tmp_ids[-1]}），后续图谱重建基于 53 张种子工单")
_c.close()
if not SKIP_GRAPH:
    # 图谱期望口径：基础图 71 节点 / 202 关系（DeviceCategory 9 + Device 20 + Fault 22 + Part 12 + Document 8；
    # BELONGS_TO 20 + HAS_FAULT 30 + OCCURS_ON 22 + RESOLVED_BY 21 + MENTIONS 109），
    # 加上 knowledge_triple 抽取出的 Cause/Solution 节点与 FAULT_CAUSED_BY/FAULT_SOLVED_BY 关系（每条三元组各 1 条关系）
    _conn = db(); _cur = _conn.cursor()
    _cur.execute("SELECT COUNT(DISTINCT cause), COUNT(DISTINCT solution), COUNT(*) FROM knowledge_triple WHERE tenant_id=1")
    DB_CAUSE, DB_SOL, DB_TRIPLE = _cur.fetchone()
    # Fault 节点 = 已归档工单故障类型 ∪ 三元组故障类型（本地小模型可能归纳出新故障名，不能写死 22）
    # 两表字段排序规则不同，直接在 UNION 会报 Illegal mix of collations，故在 Python 侧求并集
    _cur.execute("SELECT DISTINCT fault_type FROM work_order WHERE tenant_id=1 AND status='已归档' AND fault_type IS NOT NULL AND fault_type<>''")
    base_faults = {r[0] for r in _cur.fetchall()}
    _cur.execute("SELECT DISTINCT fault_name FROM knowledge_triple WHERE tenant_id=1 AND fault_name IS NOT NULL AND fault_name<>''")
    triple_faults = {r[0] for r in _cur.fetchall()}
    DB_FAULTS = len(base_faults | triple_faults)
    _conn.close()
    # 基础图 71 节点含 22 个 Fault；三元组新故障名会额外增加 Fault 与可能的 MENTIONS 关系
    EXP_NODES = 71 + (DB_FAULTS - 22) + int(DB_CAUSE) + int(DB_SOL)
    EXP_RELS = 202 + 2 * int(DB_TRIPLE)
    gs = ok("N1 图谱统计接口可用且已连接", call("GET", "/ai/graph/stats", ADM),
            lambda d: d["enabled"] is True and d["connected"] is True and d["nodes"] >= EXP_NODES and d["relationships"] >= EXP_RELS
            and d["labels"].get("Fault", 0) >= 20 and d["labels"].get("Document") == 8 and "MENTIONS" in d["relationTypes"]
            and d["labels"].get("Cause", 0) == DB_CAUSE and d["labels"].get("Solution", 0) == DB_SOL
            and d["relationTypes"].get("FAULT_CAUSED_BY", 0) == DB_TRIPLE and d["relationTypes"].get("FAULT_SOLVED_BY", 0) == DB_TRIPLE)
    ok("N2 操作工可只读图谱统计", call("GET", "/ai/graph/stats", OPR), lambda d: d["connected"] is True)
    err("N3 操作工无权重建图谱", call("POST", "/ai/graph/rebuild", OPR), 403)
    err("N4 工程师无权重建图谱", call("POST", "/ai/graph/rebuild", ENG), 403)
    rb = ok("N5 管理员重建图谱：基础图 + 三元组 Cause/Solution 节点与关系", call("POST", "/ai/graph/rebuild", ADM, timeout=360),
            lambda d: d["rebuilt"] is True and d["nodes"] == EXP_NODES and d["relationships"] >= EXP_RELS and d["faults"] == DB_FAULTS and d["documents"] == 8
            and d["devices"] == 20 and d["parts"] == 12 and d["causes"] == DB_CAUSE and d["solutions"] == DB_SOL
            and d["triples"] == DB_TRIPLE and d["docFaultLinks"] > 0)
    aist = ok("N6 /ai/status 返回图谱状态", call("GET", "/ai/status", OPR), lambda d: d["healthy"] is True and d.get("graph", {}).get("connected") is True and d["graph"]["nodes"] == EXP_NODES)
    gq = ok("N7 图谱查询：1号空压机 + 排气温度高", call("POST", "/ai/graph/query", ADM, {"question": "1号空压机排气温度高是什么原因？", "deviceId": 1}),
            lambda d: d["enabled"] is True and len(d["facts"]) >= 3 and len(d["docTitles"]) >= 1 and all(k in d["facts"][0] for k in ("subject", "relation", "object")))
    check("N7 图谱查询结果包含设备类别/历史故障/关联文档/常用备件", any("属于设备类别" == f["relation"] for f in gq["facts"]) and any("历史故障" == f["relation"] for f in gq["facts"])
          and any("参考文档" == f["relation"] for f in gq["facts"]) and any("常用备件" == f["relation"] for f in gq["facts"]) and "1号空压机" in gq["facts"][0]["subject"],
          str(gq["facts"][:4]))
    gq2 = call("POST", "/ai/graph/query", ADM, {"question": "2号离心泵轴承温度高", "deviceId": 9})
    check("N8 图谱查询：2号离心泵返回自身图谱事实（不串设备）", gq2[0] == 200 and len(gq2[2]["facts"]) >= 1 and "2号离心泵" in gq2[2]["facts"][0]["subject"], str(gq2[2].get("facts", [])[:2]))
    gq3 = call("POST", "/ai/graph/query", ADM, {"question": "完全不相关zzz问题"})
    check("N9 图谱查询无命中时返回空事实不报错", gq3[0] == 200 and gq3[2]["facts"] == [], f"code={gq3[0]} facts={len(gq3[2].get('facts', [])) if gq3[2] else None}")

    # AI 服务 GraphRAG（force_extractive 跳过 LLM，秒级返回）：答案中包含【知识图谱关联（Neo4j）】段并带回 graph_facts / graph_docs
    req2 = urllib.request.Request("http://127.0.0.1:8000/ai/ask", data=json.dumps({"question": "1号空压机排气温度高是什么原因？", "device_id": 1, "force_extractive": True}, ensure_ascii=False).encode("utf-8"),
                                  method="POST", headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req2, timeout=90) as resp:
        ra = json.loads(resp.read().decode("utf-8"))
    check("N10 GraphRAG：检索路由含知识图谱检索与图谱加权", any("知识图谱检索" in x for x in ra["route"]) and any("图谱加权" in x for x in ra["route"]), str(ra["route"]))
    check("N11 GraphRAG：回答与响应携带图谱事实与关联文档", len(ra.get("graph_facts") or []) >= 3 and len(ra.get("graph_docs") or []) >= 1 and "知识图谱关联" in ra["answer"],
          f"facts={len(ra.get('graph_facts') or [])} docs={len(ra.get('graph_docs') or [])}")
    check("N12 GraphRAG：引用来源带 graphBoost 图谱加权（+0.06）", any((c.get("graphBoost") or 0) > 0 for c in ra["citations"]),
          str([(c.get("title"), c.get("graphBoost")) for c in ra["citations"][:5]]))
    ok("N13 图谱接口参数校验：不存在的设备 ID 提问不崩溃", call("POST", "/ai/graph/query", ADM, {"question": "空压机异响", "deviceId": 99999}), lambda d: isinstance(d.get("facts"), list))

    # 检索消融模式（POST :8000/ai/kb/search 的可选 mode 参数，默认 hybrid 保持兼容）
    def _ai_kb_search(payload):
        rq = urllib.request.Request("http://127.0.0.1:8000/ai/kb/search", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                    method="POST", headers={"Content-Type": "application/json; charset=utf-8"})
        with urllib.request.urlopen(rq, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))

    _sv = _ai_kb_search({"query": "空压机排气温度高怎么处理？", "top_k": 5, "mode": "vector"})
    check("N14 检索模式 vector：仅按向量分、无图谱加权", _sv.get("mode") == "vector" and len(_sv["results"]) == 5 and all((r.get("graphBoost") or 0) == 0 for r in _sv["results"])
          and _sv["results"][0]["hybridScore"] == _sv["results"][0]["score"] and _sv["graphBoostTitles"] == [],
          f"mode={_sv.get('mode')} top={_sv['results'][0]['hybridScore']}/{_sv['results'][0]['score']}")
    _sh = _ai_kb_search({"query": "空压机排气温度高怎么处理？", "top_k": 5})
    check("N15 检索模式默认值兼容：不传 mode 等价 hybrid，无 graphBoost", _sh.get("mode") == "hybrid" and len(_sh["results"]) == 5
          and all((r.get("graphBoost") or 0) == 0 for r in _sh["results"]), f"mode={_sh.get('mode')}")
    _sg = _ai_kb_search({"query": "空压机排气温度高怎么处理？", "top_k": 5, "mode": "hybrid_graph"})
    check("N16 检索模式 hybrid_graph：图谱关联文档 +0.06 加权并返回 graphBoostTitles", _sg.get("mode") == "hybrid_graph" and len(_sg.get("graphBoostTitles") or []) >= 1
          and any((r.get("graphBoost") or 0) == 0.06 for r in _sg["results"]) and any("GA160" in t for t in _sg["graphBoostTitles"]),
          f"titles={_sg.get('graphBoostTitles')} boosts={[r.get('graphBoost') for r in _sg['results']]}")
    _si = _ai_kb_search({"query": "离心泵轴承过热", "top_k": 3, "mode": "invalid_mode"})
    check("N17 检索模式非法值回退 hybrid 不报错", _si.get("mode") == "hybrid" and len(_si["results"]) == 3, f"mode={_si.get('mode')}")

# =====================================================================
print("\n========== O. 新增能力（满意度 / 智能派单 / 热力图 / SSE / 新预警规则 / 自动备份） ==========")

# --- O1. 满意度评价闭环 ---
os_order = ok("O1 上报满意度测试工单", new_order(title="满意度测试工单", dev=5), lambda d: d["status"] == "待派单")
OSID = os_order["id"]
err("O2 未归档工单不可评价满意度", call("POST", f"/work-orders/{OSID}/rate", OPR, {"score": 5}), 400)
ok("O3 满意度测试单派单", call("POST", f"/work-orders/{OSID}/assign", DIS, {"assigneeId": 4}))
ok("O3 满意度测试单接单", call("POST", f"/work-orders/{OSID}/accept", ENG2))
ok("O3 满意度测试单完成维修", call("POST", f"/work-orders/{OSID}/complete", ENG2, {"repairResult": "更换油封复测正常", "repairHours": 1.2}))
ok("O3 满意度测试单归档", call("POST", f"/work-orders/{OSID}/archive", DIS), lambda d: d["status"] == "已归档")
err("O4 非上报人且非管理员评价被拒 403", call("POST", f"/work-orders/{OSID}/rate", ENG, {"score": 5}), 403)
err("O5 评分 0 星越界被拒 400", call("POST", f"/work-orders/{OSID}/rate", OPR, {"score": 0}), 400)
err("O5 评分 6 星越界被拒 400", call("POST", f"/work-orders/{OSID}/rate", OPR, {"score": 6}), 400)
err("O5 缺少评分字段被拒 400", call("POST", f"/work-orders/{OSID}/rate", OPR, {"comment": "x"}), 400)
ok("O6 上报人提交 4 星评价成功", call("POST", f"/work-orders/{OSID}/rate", OPR, {"score": 4, "comment": "响应迅速，测试好评"}),
   lambda d: d.get("satisfactionScore") == 4 and d.get("satisfactionComment") == "响应迅速，测试好评" and bool(d.get("ratedAt")))
err("O7 重复评价同一工单被拒", call("POST", f"/work-orders/{OSID}/rate", OPR, {"score": 5}), 400)
ok("O8 工单操作日志记录 RATE 行为", call("GET", f"/work-orders/{OSID}", OPR), lambda d: any(l["action"] == "RATE" for l in d["logs"]))
conn = db(); cur = conn.cursor()
cur.execute("SELECT AVG(satisfaction_score), COUNT(satisfaction_score) FROM work_order WHERE status='已归档' AND satisfaction_score IS NOT NULL")
avg_s, cnt_s = cur.fetchone()
cur.execute("SELECT COUNT(*) FROM work_order WHERE status='已归档'"); arc_all = cur.fetchone()[0]
cur.execute("SELECT AVG(satisfaction_score), COUNT(satisfaction_score) FROM work_order WHERE assignee_id=4 AND status='已归档' AND satisfaction_score IS NOT NULL")
avg_e4, cnt_e4 = cur.fetchone()
conn.close()
ps = ok("O9 绩效接口返回满意度概览字段", call("GET", "/stats/performance", ADM), lambda d: "avgSatisfaction" in d["overview"] and "ratedCount" in d["overview"])
ov = ps["overview"]
e4 = [e for e in ps["engineers"] if e["userId"] == 4][0]
check("O10 全局与工程师满意度均分/人数/评价率与 SQL 一致",
      ov["ratedCount"] == cnt_s and abs(ov["avgSatisfaction"] - round(float(avg_s), 2)) < 0.011
      and abs(ov["satisfactionRate"] - round(cnt_s * 100.0 / max(1, arc_all), 1)) < 0.11
      and e4["ratedCount"] == cnt_e4 and abs(e4["avgSatisfaction"] - round(float(avg_e4 or 0), 2)) < 0.011,
      f"overview={ov['avgSatisfaction']}/{ov['ratedCount']} db={avg_s}/{cnt_s} e4={e4['avgSatisfaction']}/{e4['ratedCount']} db={avg_e4}/{cnt_e4}")

# --- O2. 智能派单推荐与一键派单 ---
od = ok("O11 新建待派单工单用于智能派单", new_order(title="智能派单测试工单", dev=5, faultType="密封泄漏"), lambda d: d["status"] == "待派单")
ODID = od["id"]
rec = ok("O12 智能派单推荐返回候选人、策略与最高分人选", call("GET", f"/work-orders/{ODID}/dispatch-recommend", DIS),
         lambda d: len(d.get("candidates") or []) >= 2 and d.get("best") and d.get("strategy") and all("reasons" in c and "score" in c for c in d["candidates"]))
cands = rec["candidates"]
check("O13 候选人按综合得分降序且 rank 连续递增",
      [c["score"] for c in cands] == sorted([c["score"] for c in cands], reverse=True) and [c["rank"] for c in cands] == list(range(1, len(cands) + 1)),
      str([(c["userId"], c["score"], c["rank"]) for c in cands]))
check("O14 best 与第一名候选人一致", rec["best"]["userId"] == cands[0]["userId"])
err("O15 操作工无权获取派单推荐 403", call("GET", f"/work-orders/{ODID}/dispatch-recommend", OPR), 403)
ok("O16 一键智能派单自动派给最优工程师并进入待接单", call("POST", f"/work-orders/{ODID}/auto-assign", DIS),
   lambda d: d["status"] == "待接单" and d["assigneeId"] == rec["best"]["userId"])
err("O17 非待派单状态重复一键派单被拒", call("POST", f"/work-orders/{ODID}/auto-assign", DIS), 400)

# --- O3. 故障热力图 ---
dash_hm = ok("O18 看板包含故障热力图数据", call("GET", "/dashboard/summary", ADM),
             lambda d: isinstance(d.get("faultHeatmap"), dict) and len(d["faultHeatmap"].get("months") or []) == 6 and len(d["faultHeatmap"].get("categories") or []) >= 1)
hm = dash_hm["faultHeatmap"]
check("O19 热力图三元组索引与计数值合法且合计大于 0",
      all(isinstance(x, list) and len(x) == 3 and 0 <= x[0] < len(hm["categories"]) and 0 <= x[1] < len(hm["months"]) and x[2] >= 0 for x in hm["data"])
      and sum(x[2] for x in hm["data"]) > 0,
      f"points={len(hm['data'])} sum={sum(x[2] for x in hm['data'])}")

# --- O4. run_hours 与 fault_freq 预警规则 ---
td_rh = ok("O20 新增临时设备 T-ALT-RH 用于运行时长/故障频次规则测试",
           call("POST", "/devices", ADM, {"deviceNo": "T-ALT-RH", "name": "测试运行时长设备", "categoryId": 1, "status": "正常"}), lambda d: d["id"])
RHID = td_rh["id"]
conn = db(); cur = conn.cursor()
cur.execute("UPDATE device SET run_hours=21000 WHERE id=%s", (RHID,))
conn.close()
call("POST", "/alerts/evaluate", ADM)
conn = db(); cur = conn.cursor()
cur.execute("SELECT level, metric_value FROM alert_record WHERE device_id=%s AND rule_code='RUN_HOURS_HIGH' AND status='未处理'", (RHID,))
rh_rows = cur.fetchall()
check("O21 累计运行时长 21000h 触发 RUN_HOURS_HIGH 严重预警", len(rh_rows) == 1 and rh_rows[0][0] == "严重" and float(rh_rows[0][1]) == 21000, str(rh_rows))
cur.execute("UPDATE device SET run_hours=0 WHERE id=%s", (RHID,))
cur.execute("DELETE FROM alert_record WHERE device_id=%s AND rule_code='RUN_HOURS_HIGH'", (RHID,))
for i in range(13):
    cur.execute("INSERT INTO work_order(order_no, title, description, device_id, fault_type, urgency, status, reporter_id, created_at, updated_at) "
                "VALUES(%s,'频次测试','测试',%s,'异响漏油','中','已归档',5,NOW(),NOW())", (f"WOFQ{RHID}{i:03d}", RHID))
conn.close()
call("POST", "/alerts/evaluate", ADM)
conn = db(); cur = conn.cursor()
cur.execute("SELECT level, metric_value FROM alert_record WHERE device_id=%s AND rule_code='FAULT_FREQ_30D' AND status='未处理'", (RHID,))
ff_rows = cur.fetchall()
check("O22 30 天内 13 次非取消工单触发 FAULT_FREQ_30D 严重预警", len(ff_rows) == 1 and ff_rows[0][0] == "严重" and float(ff_rows[0][1]) == 13, str(ff_rows))
# 清理 O4 数据，避免影响后续统计
cur.execute("DELETE FROM alert_record WHERE device_id=%s", (RHID,))
cur.execute("DELETE FROM work_order WHERE device_id=%s", (RHID,))
cur.execute("DELETE FROM device_metric WHERE device_id=%s", (RHID,))
cur.execute("DELETE FROM device WHERE id=%s", (RHID,))
conn.close()

# --- O5. AI SSE 流式问答与落库 ---
sse_events = []
q_stream = "1号空压机排气温度高的排查思路？" + uuid.uuid4().hex[:8]
req_s = urllib.request.Request(BASE + "/api/ai/ask/stream", data=json.dumps({"question": q_stream, "deviceId": 1}, ensure_ascii=False).encode("utf-8"),
                               method="POST", headers={"Content-Type": "application/json; charset=utf-8", "Accept": "text/event-stream", "Authorization": "Bearer " + OPR})
with urllib.request.urlopen(req_s, timeout=360) as resp:
    check("O23 SSE 接口返回 text/event-stream 流式响应", "text/event-stream" in resp.headers.get("Content-Type", ""), resp.headers.get("Content-Type", ""))
    sbuf = ""
    for raw_chunk in resp:
        sbuf += raw_chunk.decode("utf-8").replace("\r\n", "\n")
        while "\n\n" in sbuf:
            sblk, sbuf = sbuf.split("\n\n", 1)
            for ln in sblk.split("\n"):
                if ln.startswith("data:"):
                    try:
                        sse_events.append(json.loads(ln[5:].strip()))
                    except Exception:
                        pass
etypes = {}
for ev in sse_events:
    etypes[ev.get("type")] = etypes.get(ev.get("type"), 0) + 1
check("O24 SSE 事件流包含 meta、多段 delta、done 与 saved",
      etypes.get("meta") == 1 and etypes.get("delta", 0) >= 2 and etypes.get("done") == 1 and etypes.get("saved") == 1, str(etypes))
done_ev = next((e for e in sse_events if e.get("type") == "done"), {})
saved_ev = next((e for e in sse_events if e.get("type") == "saved"), {})
sconv = saved_ev.get("conversationId")
smsgs = ok("O25 流式回答已落库到会话消息（user+assistant）", call("GET", f"/ai/conversations/{sconv}/messages", OPR),
           lambda d: len(d) == 2 and d[0]["role"] == "user" and d[1]["role"] == "assistant" and d[1]["content"] == done_ev.get("answer"))
# 无 Token 访问 SSE 接口被拒绝（项目约定鉴权失败返回业务码 401）
err("O26 未登录访问流式接口被拒绝", call("POST", "/ai/ask/stream", None, {"question": "x"}), 401)

# --- O6. 定期数据库备份 ---
bl0 = ok("O27 备份配置与文件列表接口可用（含 cron 与保留策略）", call("GET", "/system/backups", DIS),
         lambda d: bool(d.get("config", {}).get("cron")) and isinstance(d.get("files"), list) and "retention" in d["config"])
bk = ok("O28 管理员手动触发立即备份成功", call("POST", "/system/backup", ADM, {}, timeout=360),
        lambda d: d.get("sizeBytes", 0) > 10000 and d.get("mode") in ("mysqldump", "jdbc-logical") and d.get("fileName", "").endswith(".sql"))
bl1 = call("GET", "/system/backups", ADM)[2]
check("O29 新备份文件出现在备份列表中且配置目录非空", any(f["fileName"] == bk["fileName"] for f in bl1["files"]) and bool(bl1["config"]["dir"]),
      f"total={bl1['total']} new={bk.get('fileName')} mode={bk.get('mode')}")
err("O30 操作工无权手动执行数据库备份 403", call("POST", "/system/backup", OPR, {}), 403)
err("O30 调度员无权手动执行数据库备份 403", call("POST", "/system/backup", DIS, {}), 403)
err("O30 操作工无权查看数据库备份列表 403", call("GET", "/system/backups", OPR), 403)

# =====================================================================
print("\n========== P. 多租户 / 应急指挥大屏 / 语音上报 / 图谱三元组 ==========")
import os
from pathlib import Path as _Path
ROOT_DIR = _Path(__file__).resolve().parent.parent
ASR_WAV = ROOT_DIR / ".runtime" / "asr_test.wav"
T2_CODE = "fqtest"
T2_ID = None

# --- P1 多租户 ---
ok("P1 平台管理员查看租户列表（含默认租户）", call("GET", "/tenants", ADM),
   lambda d: isinstance(d, list) and any(t["code"] == "default" for t in d))
err("P2 操作工访问租户管理被拒", call("GET", "/tenants", OPR), 403)
err("P3 非法租户编码被拒", call("POST", "/tenants", ADM, {"code": "Bad Code", "name": "x", "adminUsername": "xx", "adminPassword": "123456"}), 400)
# 清理上次异常中断可能残留的同名测试租户
conn = db(); cur = conn.cursor()
cur.execute("SELECT id FROM sys_tenant WHERE code=%s", (T2_CODE,)); _r = cur.fetchone()
if _r:
    _old = _r[0]
    cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE tenant_id=%s)", (_old,))
    cur.execute("DELETE FROM device WHERE tenant_id=%s", (_old,))
    cur.execute("DELETE FROM device_category WHERE tenant_id=%s", (_old,))
    cur.execute("DELETE FROM alert_rule WHERE tenant_id=%s", (_old,))
    cur.execute("DELETE FROM sys_user_role WHERE user_id IN (SELECT id FROM sys_user WHERE tenant_id=%s)", (_old,))
    cur.execute("DELETE FROM sys_user WHERE tenant_id=%s", (_old,))
    cur.execute("DELETE FROM sys_tenant WHERE id=%s", (_old,))
conn.close()
tn = ok("P4 创建测试租户（初始化 9 类别 + 17 预警规则）",
        call("POST", "/tenants", ADM, {"code": T2_CODE, "name": "分区测试厂", "adminUsername": "t2admin", "adminPassword": "123456", "adminRealName": "测试厂管理员"}),
        lambda d: d.get("initCategories") == 9 and d.get("initAlertRules") == 17)
T2_ID = tn["id"] if tn else None
err("P5 重复租户编码被拒", call("POST", "/tenants", ADM, {"code": T2_CODE, "name": "重复", "adminUsername": "t2b", "adminPassword": "123456"}), 400)
code, msg, l2 = login_t("t2admin", "123456", T2_CODE)
check("P6 测试租户管理员登录成功并返回租户信息", code == 200 and l2 and l2["user"].get("tenantCode") == T2_CODE and l2["user"].get("tenantName") == "分区测试厂", f"code={code} msg={msg}")
T2 = l2["token"] if l2 else None
err("P7 不存在租户编码登录被拒", login_t("t2admin", "123456", "no_such_tenant"))
ok("P8 /tenants/current 返回当前租户", call("GET", "/tenants/current", T2), lambda d: d["tenantCode"] == T2_CODE and d["tenantName"] == "分区测试厂")
err("P9 子租户管理员不能访问租户管理", call("GET", "/tenants", T2), 400)
ok("P10 子租户设备列表隔离为空", call("GET", "/devices?page=1&size=10", T2), lambda d: d["total"] == 0)
ok("P11 子租户工单列表隔离为空", call("GET", "/work-orders?page=1&size=10", T2), lambda d: d["total"] == 0)
ok("P12 子租户知识库隔离为空", call("GET", "/knowledge/docs", T2), lambda d: len(d) == 0)
ok("P13 子租户看板数据为 0（缓存按键隔离）", call("GET", "/dashboard/summary", T2), lambda d: d["deviceTotal"] == 0 and d["orderTotal"] == 0)
ok("P14 子租户指挥大屏 KPI 为 0", call("GET", "/command/overview", T2),
   lambda d: d["kpi"]["deviceTotal"] == 0 and d["kpi"]["orderActive"] == 0 and d["kpi"]["alertOpen"] == 0)
err("P15 子租户跨租户读取默认租户设备被拒", call("GET", "/devices/1", T2))
err("P16 子租户跨租户读取默认租户工单被拒", call("GET", "/work-orders/1", T2))
err("P17 子租户跨租户修改默认租户设备被拒", call("PUT", "/devices/1", T2, {"deviceNo": "DEV-KY-001", "name": "篡改", "categoryId": 1}))
cats2 = ok("P18 子租户初始化 9 个设备类别", call("GET", "/device-categories", T2), lambda d: len(d) == 9)
ky2 = next((c for c in (cats2 or []) if c["code"] == "COMPRESSOR"), (cats2 or [{}])[0])
ok("P19 子租户初始化 17 条预警规则", call("GET", "/alerts/rules", T2), lambda d: len(d) == 17)
t2dev = ok("P20 子租户可创建与默认租户同编号的设备（唯一索引按租户）",
           call("POST", "/devices", T2, {"deviceNo": "DEV-KY-001", "name": "分区1号空压机", "categoryId": ky2.get("id"), "status": "正常"}),
           lambda d: d["deviceNo"] == "DEV-KY-001")
ok("P21 默认租户设备台账仍为 20 台（看不到子租户设备）", call("GET", "/devices?page=1&size=30", ADM), lambda d: d["total"] == 20)
ok("P22 子租户设备台账仅自己创建的 1 台", call("GET", "/devices?page=1&size=10", T2),
   lambda d: d["total"] == 1 and d["records"][0]["name"] == "分区1号空压机")
ok("P23 停用测试租户", call("PUT", f"/tenants/{T2_ID}/status", ADM, {"status": 0}), lambda d: d["status"] == 0)
err("P24 停用后测试租户无法登录", login_t("t2admin", "123456", T2_CODE))
ok("P25 重新启用测试租户", call("PUT", f"/tenants/{T2_ID}/status", ADM, {"status": 1}), lambda d: d["status"] == 1)
ok("P26 启用后可重新登录", login_t("t2admin", "123456", T2_CODE), lambda d: bool(d.get("token")))
err("P27 非法租户状态被拒", call("PUT", f"/tenants/{T2_ID}/status", ADM, {"status": 9}), 400)
err("P28 不存在的租户被拒", call("PUT", "/tenants/999999/status", ADM, {"status": 0}), 400)

# --- P2 可视化应急指挥大屏 + 跨部门调度 ---
ov = ok("P29 指挥大屏概览结构完整", call("GET", "/command/overview", ADM),
        lambda d: all(k in d for k in ("kpi", "severeAlerts", "activeOrders", "engineerLoads", "deviceStatus", "alertTrend", "faultHeatmap", "collabs", "depts")))
conn = db(); cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM device WHERE tenant_id=1"); _dbt = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM alert_record WHERE tenant_id=1 AND status='未处理'"); _dba = cur.fetchone()[0]
conn.close()
check("P30 大屏 KPI 与数据库一致（设备数 / 未处理预警）", ov and ov["kpi"]["deviceTotal"] == _dbt and ov["kpi"]["alertOpen"] == _dba,
      f"api={ov['kpi'] if ov else None} db=({_dbt},{_dba})")
ok("P31 协作部门字典 5 个", call("GET", "/command/depts", ADM), lambda d: len(d) == 5)
err("P32 操作工访问指挥大屏被拒", call("GET", "/command/overview", OPR), 403)
to = ok("P33 操作工上报临时故障工单",
        call("POST", "/work-orders", OPR, {"deviceId": 1, "title": "FQ协作测试工单", "description": "跨部门协作调度流程自动化测试，请勿处理", "faultType": "机械故障", "urgency": "低"}),
        lambda d: d["status"] == "待派单")
TOID = to["id"] if to else None
cb = ok("P34 调度员新建跨部门协作任务（待响应）",
        call("POST", f"/work-orders/{TOID}/collabs", DIS, {"deptCode": "DEVICE", "task": "协助检查冷却水路", "contact": "设备动力部 张工"}),
        lambda d: d["status"] == "待响应" and d["deptName"] == "设备动力部")
CBID = cb["id"] if cb else None
err("P35 非法协作部门被拒", call("POST", f"/work-orders/{TOID}/collabs", DIS, {"deptCode": "BAD", "task": "x"}), 400)
err("P36 空协作任务被拒", call("POST", f"/work-orders/{TOID}/collabs", DIS, {"deptCode": "SAFETY", "task": "  "}), 400)
err("P37 不存在工单不能建协作", call("POST", "/work-orders/999999/collabs", DIS, {"deptCode": "SAFETY", "task": "x"}), 400)
err("P38 操作工不能新建协作", call("POST", f"/work-orders/{TOID}/collabs", OPR, {"deptCode": "DEVICE", "task": "x"}), 403)
ok("P39 工单协作列表含新建任务", call("GET", f"/work-orders/{TOID}/collabs", ADM), lambda d: any(x["id"] == CBID for x in d))
ok("P40 工单详情写入 COLLAB 处理记录", call("GET", f"/work-orders/{TOID}", ADM), lambda d: any(l["action"] == "COLLAB" for l in d["logs"]))
err("P41 非法协作状态被拒", call("PUT", f"/command/collabs/{CBID}/status", DIS, {"status": "乱写"}), 400)
ok("P42 协作状态 待响应→处理中", call("PUT", f"/command/collabs/{CBID}/status", DIS, {"status": "处理中", "note": "已派 2 人"}),
   lambda d: d["status"] == "处理中" and d["doneAt"] is None)
ok("P43 大屏在办工单显示协作待处理数≥1", call("GET", "/command/overview", ADM),
   lambda d: any(o["id"] == TOID and o["collabPending"] >= 1 for o in d["activeOrders"]))
ok("P44 协作状态 处理中→已完成并记录完成时间", call("PUT", f"/command/collabs/{CBID}/status", DIS, {"status": "已完成", "note": "水路清理完成"}),
   lambda d: d["status"] == "已完成" and d["doneAt"])
err("P45 子租户不能给默认租户工单建协作", call("POST", f"/work-orders/{TOID}/collabs", T2, {"deptCode": "DEVICE", "task": "越权"}), 400)
ok("P46 子租户看不到默认租户协作任务", call("GET", f"/work-orders/{TOID}/collabs", T2), lambda d: len(d) == 0)
err("P47 子租户不能修改默认租户协作状态", call("PUT", f"/command/collabs/{CBID}/status", T2, {"status": "已完成"}), 400)

# --- P3 语音上报 ASR ---
if ASR_WAV.exists():
    r = upload_file("/ai/asr", ADM, str(ASR_WAV), "asr_test.wav")
    ok("P48 管理员语音上报转写成功（识别出空压机/排气/温度）", r,
       lambda d: "空压机" in d.get("text", "") and ("排气" in d.get("text", "") or "温度" in d.get("text", "")))
    print("   ASR 识别文本:", (r[2] or {}).get("text"))
    ok("P49 工程师角色也可语音转写", upload_file("/ai/asr", ENG, str(ASR_WAV), "asr_test.wav"), lambda d: "空压机" in d.get("text", ""))
    err("P50 未登录调用语音上报被拒", upload_file("/ai/asr", None, str(ASR_WAV), "asr_test.wav"))
    _bad = ROOT_DIR / "README.md"
    if _bad.exists():
        err("P51 非法音频被优雅拒绝", upload_file("/ai/asr", ADM, str(_bad), "bad.wav"))
else:
    print("   [SKIP] 未找到 .runtime\\asr_test.wav，跳过 ASR 实测（可用 Windows SAPI 生成测试语音）")

# --- P4 图谱「故障原因/维修方案」三元组 ---
ok("P52 三元组列表含 LLM 抽取结果（≥1 条）", call("GET", "/ai/graph/triples", ADM),
   lambda d: d["total"] >= 1 and len(d["items"]) == d["total"])
ok("P53 三元组按故障名筛选（温度异常）", call("GET", "/ai/graph/triples?fault=温度异常", ADM),
   lambda d: d["total"] >= 1 and all("温度异常" in (x["fault_name"] + (x["cause"] or "") + (x["solution"] or "")) for x in d["items"]))
ok("P54 子租户三元组隔离为空", call("GET", "/ai/graph/triples", T2), lambda d: d["total"] == 0)
err("P55 操作工无权触发 LLM 三元组抽取", call("POST", "/ai/graph/extract", OPR), 403)
ok("P56 问答融合知识图谱（Neo4j 连接或三元组兜底）并返回引用",
   call("POST", "/ai/ask", ADM, {"question": "空压机排气温度过高有哪些原因？怎么处理？", "forceExtractive": True}),
   lambda d: len(d.get("citations") or []) >= 1 and any(("三元组" in r) or ("知识图谱检索" in r) for r in (d.get("route") or [])))

# --- P5 多租户边界路径：子租户知识库写入/工单全流程/预警编号 ---
# 1) 子租户知识库写入 → 索引 → 仅子租户可检索/问答
t2doc = ok("P57 子租户上传知识文档并自动向量化",
           call("POST", "/knowledge/docs", T2, {"title": "分区空压机专项手册", "sourceType": "专家经验", "fileName": "fqtest.md",
                                                 "content": "分区空压机排气压力异常时，应优先检查进气阀开度、压力传感器与油气分离器压差，并按规程复位报警。" * 6}),
           lambda d: d["indexed"] == 1 and d["chunkCount"] >= 1)
T2DOCID = t2doc["id"] if t2doc else None
ok("P58 子租户文档列表仅自己的 1 篇", call("GET", "/knowledge/docs", T2),
   lambda d: len(d) == 1 and d[0]["title"] == "分区空压机专项手册")
ok("P59 默认租户文档列表仍为 8 篇（看不到子租户文档）", call("GET", "/knowledge/docs", ADM),
   lambda d: len(d) == 8 and all(x["title"] != "分区空压机专项手册" for x in d))
ok("P60 子租户检索命中自己的文档", call("POST", "/knowledge/search", T2, {"query": "分区空压机排气压力异常检查什么", "topK": 5}),
   lambda d: any(r.get("title") == "分区空压机专项手册" for r in (d.get("results") or [])))
ok("P61 默认租户检索不返回子租户文档", call("POST", "/knowledge/search", ADM, {"query": "分区空压机排气压力异常检查什么", "topK": 5}),
   lambda d: all(r.get("title") != "分区空压机专项手册" for r in (d.get("results") or [])))
_a2 = call("POST", "/ai/ask", T2, {"question": "分区空压机排气压力异常检查什么", "forceExtractive": True})
check("P62 子租户 AI 问答仅引用子租户文档",
      _a2[0] == 200 and len((_a2[2] or {}).get("citations") or []) >= 1
      and all(c.get("docId") == T2DOCID for c in _a2[2]["citations"]),
      f"code={_a2[0]} cits={[(c.get('docId'), c.get('title')) for c in ((_a2[2] or {}).get('citations') or [])][:5]}")
_a1 = call("POST", "/ai/ask", ADM, {"question": "分区空压机排气压力异常检查什么", "forceExtractive": True})
check("P63 默认租户 AI 问答不引用子租户文档",
      _a1[0] == 200 and all(c.get("docId") != T2DOCID for c in ((_a1[2] or {}).get("citations") or [])), f"code={_a1[0]}")
err("P64 默认租户跨租户读取子租户文档被拒", call("GET", f"/knowledge/docs/{T2DOCID}", ADM))
ok("P65 子租户删除自己的文档并清理索引", call("DELETE", f"/knowledge/docs/{T2DOCID}", T2))
ok("P66 删除后子租户文档列表为空", call("GET", "/knowledge/docs", T2), lambda d: len(d) == 0)

# 2) 子租户工单全流程（上报→派单→接单→完成→归档，日志/设备状态/跨租户隔离）
t2eng = ok("P67 子租户创建本租户工程师账号",
           call("POST", "/users", T2, {"username": "t2eng", "password": "123456", "realName": "分区工程师", "roles": ["ENGINEER"], "status": 1}),
           lambda d: d["id"] and d["roles"] == ["ENGINEER"])
T2ENGID = t2eng["id"] if t2eng else None
_code, _msg, _l2e = login_t("t2eng", "123456", T2_CODE)
check("P68 子租户工程师登录成功并带租户信息", _code == 200 and _l2e and _l2e["user"].get("tenantCode") == T2_CODE, f"code={_code} msg={_msg}")
T2ENG = _l2e["token"] if _l2e else None
t2o = ok("P69 子租户上报本租户设备故障（待派单）",
         call("POST", "/work-orders", T2, {"deviceId": t2dev["id"], "title": "分区工单全流程", "description": "子租户工单全流程自动化测试，请勿处理", "faultType": "机械故障", "urgency": "中"}),
         lambda d: d["status"] == "待派单" and d["deviceName"] == "分区1号空压机")
T2OID = t2o["id"] if t2o else None
ok("P70 子租户派单给本租户工程师", call("POST", f"/work-orders/{T2OID}/assign", T2, {"assigneeId": T2ENGID}), lambda d: d["status"] == "待接单")
err("P71 默认租户工程师不能接子租户工单", call("POST", f"/work-orders/{T2OID}/accept", ENG))
ok("P72 子租户工程师接单（设备置维修中）", call("POST", f"/work-orders/{T2OID}/accept", T2ENG), lambda d: d["status"] == "维修中")
ok("P73 子租户工程师完成维修（待验收）", call("POST", f"/work-orders/{T2OID}/complete", T2ENG, {"repairResult": "更换密封并复测正常", "repairHours": 1.2}),
   lambda d: d["status"] == "待验收")
ok("P74 子租户归档工单（设备恢复正常）", call("POST", f"/work-orders/{T2OID}/archive", T2),
   lambda d: d["status"] == "已归档" and d["device"]["status"] == "正常")
ok("P75 子租户工单日志完整记录 CREATE→ASSIGN→ACCEPT→COMPLETE→ARCHIVE", call("GET", f"/work-orders/{T2OID}", T2),
   lambda d: [l["action"] for l in d["logs"]] == ["CREATE", "ASSIGN", "ACCEPT", "COMPLETE", "ARCHIVE"])
err("P76 默认租户跨租户读取子租户工单被拒", call("GET", f"/work-orders/{T2OID}", ADM))

# 3) 子租户预警编号 T{租户ID}- 前缀与数据隔离
conn = db(); cur = conn.cursor()
cur.execute("INSERT INTO device_metric (tenant_id, device_id, metric_key, metric_name, metric_value, unit) VALUES (%s, %s, 'vibration', '振动烈度', 8.0, 'mm/s')",
            (T2_ID, t2dev["id"]))
conn.close()
ev2 = ok("P77 子租户触发预警评估（振动 8.0 > 严重阈值 7.1）", call("POST", "/alerts/evaluate", T2), lambda d: d.get("created", 0) >= 1)
conn = db(); cur = conn.cursor()
cur.execute("SELECT alert_no, level, tenant_id FROM alert_record WHERE tenant_id=%s AND device_id=%s", (T2_ID, t2dev["id"]))
arows = cur.fetchall(); conn.close()
check("P78 子租户预警编号带 ALT{租户ID}- 前缀且租户落库正确",
      len(arows) == 1 and arows[0][0].startswith(f"ALT{T2_ID}-") and arows[0][1] == "严重" and arows[0][2] == T2_ID, str(arows))
al2 = ok("P79 子租户预警列表可见本租户预警", call("GET", "/alerts?keyword=分区1号空压机", T2),
         lambda d: d["total"] == 1 and d["records"][0]["alertNo"].startswith(f"ALT{T2_ID}-"))
ok("P80 默认租户预警列表看不到子租户预警", call("GET", "/alerts?keyword=分区1号空压机", ADM), lambda d: d["total"] == 0)

# =====================================================================
print("\n========== Q. 设备风险预测与主动提醒 ==========")
ov0 = ok("Q1 管理员获取设备风险预测总览", call("GET", "/risk/overview", ADM),
         lambda d: d["summary"]["monitored"] >= 15 and len(d["devices"]) == d["summary"]["monitored"]
         and len(d["model"]["weights"]) == 6 and sum(d["model"]["weights"].values()) == 100
         and d["summary"]["totalDevices"] == d["summary"]["monitored"] + d["summary"]["excluded"])
_risk_devs = ov0["devices"] if ov0 else []
check("Q2 风险分按降序排列且等级/预测窗口映射正确",
      len(_risk_devs) > 0 and all(float(_risk_devs[i]["riskScore"]) >= float(_risk_devs[i + 1]["riskScore"]) for i in range(len(_risk_devs) - 1))
      and all((d["riskLevel"] == "紧急" and float(d["riskScore"]) >= 70) or (d["riskLevel"] == "高风险" and 55 <= float(d["riskScore"]) < 70)
              or (d["riskLevel"] == "中风险" and 35 <= float(d["riskScore"]) < 55)
              or (d["riskLevel"] == "低风险" and float(d["riskScore"]) < 35) for d in _risk_devs)
      and all((d["riskLevel"] in ("高风险", "紧急") and d["riskWindow"] == "未来 24-72 小时")
              or (d["riskLevel"] == "中风险" and d["riskWindow"] == "未来 3-7 天")
              or (d["riskLevel"] == "低风险" and "低概率" in d["riskWindow"]) for d in _risk_devs),
      str([(d["name"], d["riskScore"], d["riskLevel"], d["riskWindow"]) for d in _risk_devs[:4]]))
check("Q3 风险评分因子完整（6 项且满分合计 100）",
      all(len(d["factors"]) == 6 and sum(float(f["max"]) for f in d["factors"]) == 100
          and {f["code"] for f in d["factors"]} == {"metricProximity", "trend", "maintenance", "faultFreq30d", "runHours", "currentAbnormal"}
          for d in _risk_devs[:5]), str(_risk_devs[0]["factors"] if _risk_devs else []))
ok("Q4 操作工可只读查看风险总览", call("GET", "/risk/overview", OPR), lambda d: d["summary"]["monitored"] >= 15)
err("Q5 操作工无权手动触发风险扫描", call("POST", "/risk/evaluate", OPR), 403)
err("Q5 工程师无权手动触发风险扫描", call("POST", "/risk/evaluate", ENG), 403)

# 创建两台临时高风险设备：振动 8.0（超严重阈值）+ 维保逾期 10 天 + 运行 19000h => 35+15+9.5 = 59.5 高风险
_rA = ok("Q6 新增临时风险设备 A", call("POST", "/devices", ADM, {"deviceNo": "T-RISK-A", "name": "测试风险设备A", "categoryId": 1, "status": "正常", "runHours": 19000}), lambda d: d["id"])
_rB = ok("Q6 新增临时风险设备 B", call("POST", "/devices", ADM, {"deviceNo": "T-RISK-B", "name": "测试风险设备B", "categoryId": 1, "status": "正常", "runHours": 19000}), lambda d: d["id"])
RA_ID = _rA["id"] if _rA else None
RB_ID = _rB["id"] if _rB else None
conn = db(); cur = conn.cursor()
for _rid in (RA_ID, RB_ID):
    cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 40 DAY), maintenance_cycle_days=30 WHERE id=%s", (_rid,))
    cur.execute("INSERT INTO device_metric(tenant_id, device_id, metric_key, metric_name, metric_value, unit) VALUES (1,%s,'vibration','振动烈度',8.0,'mm/s')", (_rid,))
conn.close()

_ev = call("POST", "/risk/evaluate", ADM)
check("Q7 手动风险扫描返回统计字段且包含高风险设备",
      _ev[0] == 200 and all(k in (_ev[2] or {}) for k in ("monitored", "highRisk", "critical", "created", "escalated", "updated", "suppressed", "open", "durationMs"))
      and _ev[2]["highRisk"] + _ev[2]["critical"] >= 2 and _ev[2]["monitored"] >= 17, str(_ev[2]))
conn = db(); cur = conn.cursor(pymysql.cursors.DictCursor)
cur.execute("SELECT * FROM device_risk_alert WHERE device_id IN (%s,%s) ORDER BY id", (RA_ID, RB_ID))
ra_rows = cur.fetchall(); conn.close()
check("Q8 高风险临时设备自动生成风险提醒（编号 RK+日期+流水 / 未处理 / 高风险 / 分数≥55）",
      len(ra_rows) == 2 and all(_re.match(r"^RK\d{11}$", r["risk_no"]) for r in ra_rows)
      and all(r["status"] == "未处理" and r["risk_level"] == "高风险" and float(r["risk_score"]) >= 55 and r["risk_window"] == "未来 24-72 小时" for r in ra_rows),
      str([(r["risk_no"], r["device_name"], r["risk_level"], float(r["risk_score"])) for r in ra_rows]))
_ev2 = call("POST", "/risk/evaluate", ADM)
check("Q9 重复风险扫描幂等：不重复生成未处理提醒",
      _ev2[0] == 200 and _ev2[2]["created"] == 0 and _ev2[2]["escalated"] == 0
      and _ev2[2]["open"] == _ev[2]["open"], str(_ev2[2]))
_ov2 = call("GET", "/risk/overview", ADM)[2]
_td_a = next((d for d in (_ov2 or {}).get("devices", []) if d["deviceId"] == RA_ID), None)
check("Q10 风险总览包含临时高风险设备且给出预测窗口/因子依据/处置建议",
      _td_a is not None and _td_a["riskLevel"] == "高风险" and float(_td_a["riskScore"]) >= 55
      and "24-72" in _td_a["riskWindow"] and "振动烈度" in _td_a["summary"]
      and len(_td_a["factors"]) == 6 and any("振动烈度" in f["detail"] for f in _td_a["factors"])
      and bool(_td_a["suggestion"]), str(_td_a)[:160])
_ra = ra_rows[0] if len(ra_rows) > 0 else None
_rb = ra_rows[1] if len(ra_rows) > 1 else None
err("Q11 操作工无权处理风险提醒", call("POST", f"/risk/alerts/{_ra['id']}/handle", OPR, {"note": "x"}), 403)
err("Q11 工程师无权忽略风险提醒", call("POST", f"/risk/alerts/{_rb['id']}/ignore", ENG, {"note": "x"}), 403)
ok("Q12 工程师可处理风险提醒并记录处理人", call("POST", f"/risk/alerts/{_ra['id']}/handle", ENG, {"note": "已安排现场点检"}),
   lambda d: d["status"] == "已处理" and d["handlerName"] == "王强" and d["handledAt"])
err("Q13 已处理风险提醒不可重复处理", call("POST", f"/risk/alerts/{_ra['id']}/handle", ADM, {"note": "x"}), 400)
ok("Q13 调度员可忽略风险提醒并记录处理人", call("POST", f"/risk/alerts/{_rb['id']}/ignore", DIS, {"note": "已排期停机检查"}),
   lambda d: d["status"] == "已忽略" and d["handlerName"] == "李建国")
_ev3 = call("POST", "/risk/evaluate", ADM)
check("Q14 已处理/已忽略且风险未加剧时再次扫描不再提醒",
      _ev3[0] == 200 and _ev3[2]["created"] == 0 and _ev3[2]["suppressed"] >= 2, str(_ev3[2]))
_flt = call("GET", "/risk/alerts?status=已处理&keyword=测试风险设备A", ADM)
check("Q15 风险提醒列表支持状态与关键字筛选", _flt[0] == 200 and len(_flt[2]) == 1 and _flt[2][0]["deviceId"] == RA_ID
      and _flt[2][0]["status"] == "已处理", str(_flt[2])[:160])
_ov_t2 = call("GET", "/risk/overview", T2)
check("Q16 子租户风险总览不包含默认租户设备", _ov_t2[0] == 200
      and all(d["deviceId"] not in (1, 2, 3, 9, RA_ID, RB_ID) for d in _ov_t2[2]["devices"])
      and all(d["name"] not in ("1号空压机", "2号空压机", "3号空压机", "2号离心泵", "1号离心泵") and "测试风险设备" not in d["name"] for d in _ov_t2[2]["devices"]),
      str([(d["deviceId"], d["name"]) for d in _ov_t2[2]["devices"]][:5]))

# =====================================================================
print("\n========== R. P0 智能运维能力（遥测/健康档案/风险转工单/SLA/值班/通知） ==========")
_conn = db(); _cur = _conn.cursor()
_cur.execute("SELECT COALESCE(MAX(id), 0) FROM notification")
NOTIF_MAX_ID = _cur.fetchone()[0]
_conn.close()

_p0_dev = ok("R1 管理员创建 P0 遥测测试设备", call("POST", "/devices", ADM, {
    "deviceNo": "T-P0-TELE", "name": "P0遥测测试设备", "categoryId": 1, "model": "P0-SIM",
    "manufacturer": "测试", "location": "P0测试线", "status": "正常", "maintenanceCycleDays": 90
}), lambda d: d.get("id"))
P0_TELE_ID = _p0_dev["id"] if _p0_dev else None

err("R2 操作工无权写入遥测数据", call("POST", "/telemetry/ingest", OPR, {
    "deviceId": P0_TELE_ID, "metricKey": "vibration", "metricName": "振动烈度", "metricValue": 4.5, "unit": "mm/s"
}), 403)
_p0_vals = [4.0, 4.6, 5.4, 6.2]
_p0_ingest_ok = True
for _i, _v in enumerate(_p0_vals):
    _ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - (len(_p0_vals) - _i) * 300))
    _rr = call("POST", "/telemetry/ingest", DIS, {
        "deviceId": P0_TELE_ID, "metricKey": "vibration", "metricName": "振动烈度",
        "metricValue": _v, "unit": "mm/s", "collectedAt": _ts
    })
    _p0_ingest_ok = _p0_ingest_ok and _rr[0] == 200 and _rr[2] and _rr[2].get("metricValue") == _v
check("R3 调度员逐点写入 4 个遥测点成功", _p0_ingest_ok)
_p0_series = ok("R4 工程师可查询设备近 24h 时序统计", call("GET", f"/devices/{P0_TELE_ID}/telemetry?metricKey=vibration&hours=24", ENG),
                lambda d: d["deviceId"] == P0_TELE_ID and len(d["series"]) == 1
                and d["series"][0]["count"] == 4 and d["series"][0]["latest"] == 6.2
                and d["series"][0]["min"] == 4.0 and d["series"][0]["max"] == 6.2
                and len(d["series"][0]["points"]) == 4 and d["series"][0]["changePct"] == 55.0)
check("R5 最新遥测已同步到设备指标快照", call("GET", f"/devices/{P0_TELE_ID}", ADM)[2]["metrics"][0]["metricValue"] == 6.2)
_p0_ov = ok("R6 遥测总览返回近 24h 点数、在线设备与离线列表", call("GET", "/telemetry/overview", OPR),
            lambda d: d["points24h"] >= 4 and d["onlineDevices"] >= 1 and isinstance(d["offlineDevices"], list))
err("R7 操作工无权登记维保记录", call("POST", f"/devices/{P0_TELE_ID}/maintenance-records", OPR, {"title": "x"}), 403)

_p0_today = time.strftime("%Y-%m-%d")
_p0_next = time.strftime("%Y-%m-%d", time.localtime(time.time() + 30 * 86400))
_p0_mr = ok("R8 工程师登记保养记录并返回维保编号", call("POST", f"/devices/{P0_TELE_ID}/maintenance-records", ENG, {
    "maintenanceType": "保养", "title": "P0季度润滑保养", "content": "更换润滑油并检查皮带", "maintenanceDate": _p0_today,
    "nextDueDate": _p0_next, "cost": 120.5, "downtimeHours": 1.5
}), lambda d: str(d.get("recordNo", "")).startswith("MR") and d["title"] == "P0季度润滑保养"
    and d["maintenanceType"] == "保养" and d["technicianName"] == "王强" and abs(float(d["cost"]) - 120.5) < 0.01)
err("R9 维保标题为空被拒绝", call("POST", f"/devices/{P0_TELE_ID}/maintenance-records", ENG, {"title": "  "}), 400)
err("R10 下次到期早于本次维保日期被拒绝", call("POST", f"/devices/{P0_TELE_ID}/maintenance-records", ENG, {
    "title": "无效日期", "maintenanceDate": _p0_today, "nextDueDate": "2020-01-01"
}), 400)
_p0_hp = ok("R11 设备健康档案聚合风险/统计/维保/时间线/遥测", call("GET", f"/devices/{P0_TELE_ID}/health-profile", OPR),
            lambda d: d["device"]["id"] == P0_TELE_ID and d["risk"]["monitored"] is True
            and all(k in d["stats"] for k in ("totalOrders", "faultCount30d", "avgRepairHours", "maintenanceRecords", "totalMaintenanceCost", "alertRecords"))
            and d["maintenance"]["maintenanceCycleDays"] == 30 and d["maintenance"]["lastMaintenanceDate"] == _p0_today
            and len(d["maintenance"]["records"]) == 1 and d["maintenance"]["records"][0]["title"] == "P0季度润滑保养"
            and any(e["category"] == "MAINTENANCE" and "季度润滑保养" in e["content"] for e in d["timeline"])
            and len(d["telemetry"]["series"]) == 1 and d["telemetry"]["series"][0]["count"] == 4
            and d["stats"]["totalMaintenanceCost"] == 120.5 and d["stats"]["totalDowntimeHours"] == 1.5)

# --- 风险提醒转预防性工单 ---
_p0_risk_dev = ok("R12 创建 P0 高风险测试设备", call("POST", "/devices", ADM, {
    "deviceNo": "T-P0-RISK", "name": "P0风险测试设备", "categoryId": 1, "status": "正常", "runHours": 19000
}), lambda d: d.get("id"))
P0_RISK_ID = _p0_risk_dev["id"] if _p0_risk_dev else None
_conn = db(); _cur = _conn.cursor()
_cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL 40 DAY), maintenance_cycle_days=30 WHERE id=%s", (P0_RISK_ID,))
_cur.execute("INSERT INTO device_metric(tenant_id, device_id, metric_key, metric_name, metric_value, unit) VALUES (1,%s,'vibration','振动烈度',8.0,'mm/s')", (P0_RISK_ID,))
_conn.close()
call("POST", "/risk/evaluate", ADM)
_conn = db(); _cur = _conn.cursor(pymysql.cursors.DictCursor)
_cur.execute("SELECT * FROM device_risk_alert WHERE device_id=%s ORDER BY id DESC LIMIT 1", (P0_RISK_ID,))
P0_ALERT = _cur.fetchone(); _conn.close()
check("R13 高风险测试设备生成未处理风险提醒（分数≥55）", P0_ALERT is not None and P0_ALERT["status"] == "未处理" and float(P0_ALERT["risk_score"]) >= 55,
      str(P0_ALERT and (P0_ALERT["risk_no"], P0_ALERT["risk_level"], P0_ALERT["risk_score"])))
P0_ALERT_ID = P0_ALERT["id"] if P0_ALERT else None
err("R14 操作工无权将风险提醒转工单", call("POST", f"/risk/alerts/{P0_ALERT_ID}/to-work-order", OPR), 403)
err("R15 工程师无权将风险提醒转工单", call("POST", f"/risk/alerts/{P0_ALERT_ID}/to-work-order", ENG), 403)
_p0_cv = ok("R16 调度员将风险提醒一键转预防性工单", call("POST", f"/risk/alerts/{P0_ALERT_ID}/to-work-order", DIS),
            lambda d: d["created"] is True and d["workOrderId"] and str(d["workOrderNo"]).startswith("WO")
            and d["workOrder"]["faultType"] == "预防性维护" and "预防性检修" in d["workOrder"]["title"]
            and d["workOrder"]["sourceType"] == "RISK_ALERT" and d["workOrder"]["urgency"] == "高"
            and d["alert"]["status"] == "已处理" and d["alert"]["workOrderId"] == d["workOrderId"]
            and d["alert"]["workOrderNo"] == d["workOrderNo"] and d["alert"]["handlerName"] == "李建国"
            and d["workOrderNo"] in d["alert"]["handleNote"])
P0_WO_ID = _p0_cv["workOrderId"] if _p0_cv else None
_p0_wod = ok("R17 预防性工单详情带来源标签、SLA 状态与创建日志", call("GET", f"/work-orders/{P0_WO_ID}", ADM),
             lambda d: d["sourceType"] == "RISK_ALERT" and d["sourceRefId"] == P0_ALERT_ID
             and P0_ALERT["risk_no"] in d["sourceLabel"] and d["slaStatus"] in ("正常", "即将超时", "响应超时")
             and d["slaResponseDue"] is not None and d["logs"][0]["action"] == "CREATE")
_p0_cv2 = ok("R18 已转工单的风险提醒重复转换幂等返回原工单", call("POST", f"/risk/alerts/{P0_ALERT_ID}/to-work-order", DIS),
             lambda d: d["created"] is False and d["workOrderId"] == P0_WO_ID and d["workOrderNo"] == _p0_cv["workOrderNo"])
_conn = db(); _cur = _conn.cursor()
_cur.execute("SELECT COUNT(*) FROM work_order WHERE source_type='RISK_ALERT' AND source_ref_id=%s", (P0_ALERT_ID,))
P0_WO_CNT = _cur.fetchone()[0]; _conn.close()
check("R19 同一风险提醒只生成一张预防性工单", P0_WO_CNT == 1, f"count={P0_WO_CNT}")
_conn = db(); _cur = _conn.cursor(pymysql.cursors.DictCursor)
_cur.execute("SELECT id FROM device_risk_alert WHERE device_id=%s AND status='已忽略' ORDER BY id DESC LIMIT 1", (RB_ID,))
_p0_ign = _cur.fetchone(); _conn.close()
if _p0_ign:
    err("R20 已忽略风险提醒不可转工单", call("POST", f"/risk/alerts/{_p0_ign['id']}/to-work-order", ADM), 400)
else:
    check("R20 已忽略风险提醒不可转工单", False, "未找到已忽略的风险提醒")

# --- SLA / 值班 / 通知 ---
_p0_sla = ok("R21 SLA 总览返回汇总/策略/在办工单/当前值班", call("GET", "/sla/overview", ADM),
             lambda d: all(k in d["summary"] for k in ("active", "responseOverdue", "resolveOverdue", "warning", "completedOnTime", "completedOverdue", "onTimeRate"))
             and len(d["policies"]) == 3 and isinstance(d["orders"], list) and isinstance(d["oncall"], dict))
check("R22 SLA 监控发现历史在办工单超时且按最严口径统计", _p0_sla["summary"]["responseOverdue"] + _p0_sla["summary"]["resolveOverdue"] >= 1
      and all(k in (_p0_sla["orders"][0] if _p0_sla["orders"] else {}) for k in ("orderNo", "slaStatus", "slaResponseDue", "slaResolveDue")),
      str(_p0_sla["summary"]))
err("R23 操作工无权触发 SLA 扫描", call("POST", "/sla/evaluate", OPR), 403)
err("R24 工程师无权触发 SLA 扫描", call("POST", "/sla/evaluate", ENG), 403)
err("R25 调度员无权修改 SLA 策略", call("PUT", "/sla/policies/低", DIS, {"respondMinutes": 241, "resolveMinutes": 1440}), 403)
_p0_pol = ok("R26 管理员可修改 SLA 策略时限", call("PUT", "/sla/policies/低", ADM, {"respondMinutes": 241, "resolveMinutes": 1440}),
             lambda d: d["urgency"] == "低" and d["respondMinutes"] == 241)
_p0_pol2 = ok("R27 管理员恢复 SLA 默认策略", call("PUT", "/sla/policies/低", ADM, {"respondMinutes": 240, "resolveMinutes": 1440}),
              lambda d: d["respondMinutes"] == 240)
err("R28 修改策略时解决时限小于响应时限被拒绝", call("PUT", "/sla/policies/高", ADM, {"respondMinutes": 200, "resolveMinutes": 100}), 400)

_p0_cur = ok("R29 当前值班返回日期/班次/值班人", call("GET", "/oncall/current", OPR),
             lambda d: d["shiftType"] in ("白班", "夜班") and isinstance(d["onDuty"], list) and d["date"])
P0_SHIFT = _p0_cur["shiftType"] if _p0_cur else "白班"
_conn = db(); _cur = _conn.cursor()
_cur.execute("SELECT id FROM on_call_schedule WHERE tenant_id=1 AND shift_date=CURDATE() AND shift_type=%s LIMIT 1", (P0_SHIFT,))
_p0_existing_today = _cur.fetchone(); _conn.close()
P0_TODAY_SCHED_ID = None
if not _p0_existing_today:
    _p0_today_oc = ok("R30 调度员安排今日当班值班人", call("POST", "/oncall", DIS, {
        "shiftDate": _p0_today, "shiftType": P0_SHIFT, "userId": 4, "remark": "P0测试值班"
    }), lambda d: d.get("id") and d["userName"] == "赵敏" and d["shiftType"] == P0_SHIFT)
    P0_TODAY_SCHED_ID = _p0_today_oc["id"] if _p0_today_oc else None
else:
    check("R30 调度员安排今日当班值班人（今日已有值班，复用现有安排）", True)
_p0_cur2_r = call("GET", "/oncall/current", DIS)
check("R30a 当前值班包含今日当班人员", _p0_cur2_r[0] == 200 and _p0_cur2_r[2] and any(
    (p.get("userName") == "赵敏" and not _p0_existing_today) or (p.get("id") == (_p0_existing_today[0] if _p0_existing_today else None))
    for p in _p0_cur2_r[2]["onDuty"]), str((P0_TODAY_SCHED_ID, bool(_p0_existing_today), _p0_cur2_r[2])))
_p0_ev_sla = ok("R31 SLA 扫描返回统计并覆盖响应/解决超时", call("POST", "/sla/evaluate", DIS),
                lambda d: all(k in d for k in ("scanned", "responseOverdue", "resolveOverdue", "warning", "critical", "targetsBase", "created", "evaluatedAt"))
                and d["scanned"] >= 1 and d["responseOverdue"] + d["resolveOverdue"] >= 1)
_p0_ev_sla2 = ok("R32 SLA 扫描幂等：不重复推送同一工单同一级别通知", call("POST", "/sla/evaluate", DIS),
                 lambda d: d["created"] == 0 and d["responseOverdue"] + d["resolveOverdue"] >= 1)
_conn = db(); _cur = _conn.cursor()
_cur.execute("SELECT COUNT(*) FROM notification WHERE tenant_id=1 AND dedup_key LIKE 'SLA:%%'")
P0_SLA_NOTIF = _cur.fetchone()[0]
_cur.execute("SELECT COUNT(*) FROM notification WHERE tenant_id=1 AND user_id=4 AND dedup_key LIKE 'SLA:%%'")
P0_ONCALL_NOTIF = _cur.fetchone()[0]; _conn.close()
check("R33 SLA 超时通知写入统一通知中心（含当班值班人）", P0_SLA_NOTIF >= 1 and (P0_TODAY_SCHED_ID is None or P0_ONCALL_NOTIF >= 1),
      f"sla={P0_SLA_NOTIF}, oncall={P0_ONCALL_NOTIF}, todaySched={P0_TODAY_SCHED_ID}")

_p0_future = time.strftime("%Y-%m-%d", time.localtime(time.time() + 30 * 86400))
err("R34 操作工无权新增值班安排", call("POST", "/oncall", OPR, {"shiftDate": _p0_future, "shiftType": "夜班", "userId": 3}), 403)
_p0_oc = ok("R35 管理员新增未来值班安排", call("POST", "/oncall", ADM, {
    "shiftDate": _p0_future, "shiftType": "夜班", "userId": 3, "remark": "P0测试值班"
}), lambda d: d.get("id") and d["userName"] == "王强" and d["shiftDate"] == _p0_future and d["phone"] == "13800000003")
P0_OC_ID = _p0_oc["id"] if _p0_oc else None
_p0_oc2 = ok("R36 调度员修改值班人", call("PUT", f"/oncall/{P0_OC_ID}", DIS, {
    "shiftDate": _p0_future, "shiftType": "夜班", "userId": 4, "remark": "P0测试值班-改"
}), lambda d: d["userName"] == "赵敏" and d["remark"] == "P0测试值班-改")
_p0_oc_list = ok("R37 值班列表按日期范围返回", call("GET", f"/oncall?from={_p0_future}&to={_p0_future}", OPR),
                 lambda d: any(x["id"] == P0_OC_ID and x["userName"] == "赵敏" for x in d))
err("R38 工程师无权删除值班安排", call("DELETE", f"/oncall/{P0_OC_ID}", ENG), 403)
err("R39 调度员无权删除值班安排", call("DELETE", f"/oncall/{P0_OC_ID}", DIS), 403)
ok("R40 管理员删除值班安排", call("DELETE", f"/oncall/{P0_OC_ID}", ADM))
_p0_oc_list2 = ok("R41 删除后值班列表不再包含该安排", call("GET", f"/oncall?from={_p0_future}&to={_p0_future}", ADM),
                  lambda d: all(x["id"] != P0_OC_ID for x in d))
if P0_TODAY_SCHED_ID:
    call("DELETE", f"/oncall/{P0_TODAY_SCHED_ID}", ADM)

_p0_sum0 = ok("R42 操作工通知汇总含未读/总数/分类未读", call("GET", "/notifications/summary", OPR),
              lambda d: all(k in d for k in ("unread", "total", "unreadByType")) and d["unread"] >= 0)
_p0_unread0 = _p0_sum0["unread"] if _p0_sum0 else 0
err("R43 操作工无权手动发送通知", call("POST", "/notifications/send", OPR, {"title": "P0测试通知-x", "userId": 5}), 403)
_p0_n1 = ok("R44 管理员定向发送通知给操作工", call("POST", "/notifications/send", ADM, {
    "title": "P0测试通知-1-" + uuid.uuid4().hex[:6], "content": "通知中心联调1", "type": "系统", "level": "提示", "userId": 5
}), lambda d: d["created"] == 1 and d["targets"] == 1)
_p0_n2 = ok("R45 调度员定向发送第二条通知给操作工", call("POST", "/notifications/send", DIS, {
    "title": "P0测试通知-2-" + uuid.uuid4().hex[:6], "content": "通知中心联调2", "type": "系统", "level": "警告", "userId": 5
}), lambda d: d["created"] == 1)
_p0_n_all = ok("R46 管理员群发通知覆盖全部角色用户", call("POST", "/notifications/send", ADM, {
    "title": "P0测试通知-全体-" + uuid.uuid4().hex[:6], "content": "全体通知联调", "type": "系统", "level": "提示"
}), lambda d: d["created"] == d["targets"] and d["targets"] >= 5)
_p0_list = ok("R47 操作工未读列表只返回本人的未读通知", call("GET", "/notifications?status=未读&type=系统&limit=100", OPR),
              lambda d: len(d) >= 2 and all(x["userId"] == 5 and x["status"] == "未读" for x in d)
              and any(x["title"].startswith("P0测试通知-1-") for x in d) and any(x["title"].startswith("P0测试通知-2-") for x in d))
_p0_sum1 = ok("R48 发送后操作工未读数增加 3（两条定向通知 + 一条群发各得一条）", call("GET", "/notifications/summary", OPR),
              lambda d: d["unread"] == _p0_unread0 + 3)
_p0_target = next((x for x in _p0_list if x["title"].startswith("P0测试通知-1-")), None)
P0_NOTIF_ID = _p0_target["id"] if _p0_target else None
err("R49 工程师不能标记他人通知为已读", call("POST", f"/notifications/{P0_NOTIF_ID}/read", ENG), 403)
_p0_read = ok("R50 操作工标记单条通知已读", call("POST", f"/notifications/{P0_NOTIF_ID}/read", OPR),
              lambda d: d["status"] == "已读" and d.get("readAt"))
_p0_allread = ok("R51 操作工一键全部已读返回更新条数", call("POST", "/notifications/read-all", OPR),
                 lambda d: d["updated"] >= 1)
_p0_sum2 = ok("R52 全部已读后操作工未读数为 0", call("GET", "/notifications/summary", OPR), lambda d: d["unread"] == 0)
_p0_type_list = ok("R53 通知列表按类型筛选（风险通知）返回匹配记录", call("GET", "/notifications?type=风险&limit=20", ADM),
                   lambda d: all(x["type"] == "风险" for x in d))

# =====================================================================
print("\n========== S. P1 故障预测实验 / RUL / 反馈闭环 / 数据质量 / 可配置权重 ==========")
import os as _p1_os
from datetime import datetime as _p1_dt, timedelta as _p1_td

_ROOT = _p1_os.path.dirname(_p1_os.path.dirname(_p1_os.path.abspath(__file__)))


def _p1_restore_cfg():
    cn = db(); cu = cn.cursor()
    cu.execute("DELETE FROM risk_model_config WHERE tenant_id=1")
    for r in START_CFG_ROWS:
        cu.execute("INSERT INTO risk_model_config (id, tenant_id, version, weights_json, thresholds_json, remark, updated_by, updater_name, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                   (r.get("id"), r.get("tenant_id"), r.get("version"), r.get("weights_json"), r.get("thresholds_json"),
                    r.get("remark"), r.get("updated_by"), r.get("updater_name"), r.get("created_at"), r.get("updated_at")))
    cn.close()


def _p1_new_dev(no, name, run_hours=100):
    r = call("POST", "/devices", ADM, {"deviceNo": no, "name": name, "categoryId": 1, "status": "正常", "runHours": run_hours})
    return r[2]["id"] if r[0] == 200 and r[2] else None


def _p1_find(items, dev_id):
    return next((x for x in (items or []) if x.get("deviceId") == dev_id), None)


# --- S1. 模型卡（离线实验结果与规则基线对比） ---
_p1_mc = ok("S1 模型卡接口返回离线实验模型版本/数据集/12维特征", call("GET", "/risk/model-card", OPR),
            lambda d: d["loaded"] is True and d["modelVersion"] == "fault-risk-logreg-v1"
            and d["dataset"]["samples"] == 1200 and d["dataset"]["trainSamples"] == 960 and d["dataset"]["testSamples"] == 240
            and d["dataset"]["seed"] == 42 and d["dataset"]["featureCount"] == 12 and len(d["features"]) == 12
            and all(all(k in f for k in ("key", "label", "description", "mean", "scale")) for f in d["features"])
            and d["runtime"]["loaded"] is True and d["runtime"]["featureCount"] == 12)
_p1_m24 = _p1_mc["models"]["fault24h"]["metrics"] if _p1_mc else {}
_p1_m72 = _p1_mc["models"]["fault72h"]["metrics"] if _p1_mc else {}
_p1_mrul = _p1_mc["models"]["rul"]["metrics"] if _p1_mc else {}
_p1_rb = _p1_mc.get("ruleBaseline", {}) if _p1_mc else {}
_p1_cmp = _p1_mc.get("comparison", {}) if _p1_mc else {}
check("S2 24h/72h 故障预测指标齐全且在合理范围（ROC-AUC>0.9、F1>0.7）",
      all(all(k in _p1_m24 for k in ("accuracy", "precision", "recall", "f1", "rocAuc", "positiveRate", "meanLeadHours")) for _ in (_p1_m24, _p1_m72))
      and all(0 <= _p1_m24[k] <= 1 for k in ("accuracy", "precision", "recall", "f1", "rocAuc"))
      and all(0 <= _p1_m72[k] <= 1 for k in ("accuracy", "precision", "recall", "f1", "rocAuc"))
      and _p1_m24["rocAuc"] > 0.9 and _p1_m72["rocAuc"] > 0.9 and _p1_m24["f1"] > 0.7 and _p1_m72["f1"] > 0.7
      and _p1_m24["meanLeadHours"] > 0 and _p1_m72["meanLeadHours"] > _p1_m24["meanLeadHours"],
      str((_p1_m24, _p1_m72)))
check("S3 RUL 岭回归误差指标齐全且优于规则基线，提升幅度与差值一致",
      all(k in _p1_mrul for k in ("mae", "rmse")) and _p1_mrul["mae"] > 0 and _p1_mrul["rmse"] > 0
      and all(k in _p1_rb for k in ("fault24h", "fault72h", "rul", "rule"))
      and _p1_rb["fault24h"]["rocAuc"] < _p1_m24["rocAuc"] and _p1_rb["fault72h"]["rocAuc"] < _p1_m72["rocAuc"]
      and _p1_rb["rul"]["mae"] > _p1_mrul["mae"] and _p1_rb["rul"]["rmse"] > _p1_mrul["rmse"]
      and abs(_p1_cmp["rocAucGain24h"] - (_p1_m24["rocAuc"] - _p1_rb["fault24h"]["rocAuc"])) < 0.001
      and abs(_p1_cmp["rocAucGain72h"] - (_p1_m72["rocAuc"] - _p1_rb["fault72h"]["rocAuc"])) < 0.001
      and _p1_cmp["maeImproveRul"] > 0 and _p1_cmp["rmseImproveRul"] > 0,
      str((_p1_mrul, _p1_rb.get("rul"), _p1_cmp)))
try:
    with open(_p1_os.path.join(_ROOT, "docs", "experiments", "fault_model_metrics.json"), "r", encoding="utf-8") as _f:
        _p1_art = json.load(_f)
    check("S4 模型卡指标与仓库实验产物 docs/experiments/fault_model_metrics.json 一致",
          _p1_art.get("modelVersion") == _p1_mc.get("modelVersion")
          and _p1_art["models"]["fault24h"]["metrics"]["rocAuc"] == _p1_m24["rocAuc"]
          and _p1_art["models"]["fault72h"]["metrics"]["f1"] == _p1_m72["f1"]
          and _p1_art["models"]["rul"]["metrics"]["mae"] == _p1_mrul["mae"])
except Exception as _e:
    check("S4 模型卡指标与仓库实验产物 docs/experiments/fault_model_metrics.json 一致", False, str(_e))

# --- S2. 模型权重/阈值配置（默认值、权限、校验、生效、恢复） ---
_p1_cfg0 = ok("S5 模型配置接口返回六因子权重/阈值/默认值/中文标签", call("GET", "/risk/model-config", OPR),
              lambda d: all(k in d for k in ("version", "persisted", "weights", "thresholds", "defaults", "weightLabels"))
              and len(d["weights"]) == 6 and abs(sum(float(v) for v in d["weights"].values()) - 100) <= 0.2
              and len(d["thresholds"]) == 3 and len(d["weightLabels"]) == 6
              and all(k in d["defaults"]["weights"] for k in ("metricProximity", "trend", "maintenance", "faultFreq30d", "runHours", "currentAbnormal")))
_p1_orig = _p1_cfg0 or {"version": 0, "persisted": False, "weights": {}, "thresholds": {}, "remark": None}
_p1_valid_cfg = {
    "weights": {"metricProximity": 100, "trend": 0, "maintenance": 0, "faultFreq30d": 0, "runHours": 0, "currentAbnormal": 0},
    "thresholds": {"critical": 90, "high": 80, "medium": 60},
    "remark": "P1自动化测试-单因子全权重配置"
}
err("S6 操作工无权修改风险模型权重", call("PUT", "/risk/model-config", OPR, _p1_valid_cfg), 403)
err("S7 调度员无权修改风险模型权重", call("PUT", "/risk/model-config", DIS, _p1_valid_cfg), 403)
err("S8 工程师无权修改风险模型权重", call("PUT", "/risk/model-config", ENG, _p1_valid_cfg), 403)
err("S9 六因子权重合计不等于100被拒绝", call("PUT", "/risk/model-config", ADM, {
    "weights": {"metricProximity": 30, "trend": 10, "maintenance": 15, "faultFreq30d": 20, "runHours": 10, "currentAbnormal": 10},
    "thresholds": {"critical": 70, "high": 55, "medium": 35}}), 400)
err("S10 存在负权重被拒绝", call("PUT", "/risk/model-config", ADM, {
    "weights": {"metricProximity": -5, "trend": 15, "maintenance": 15, "faultFreq30d": 20, "runHours": 25, "currentAbnormal": 30},
    "thresholds": {"critical": 70, "high": 55, "medium": 35}}), 400)
err("S11 阈值顺序不满足 中<高<紧急 被拒绝", call("PUT", "/risk/model-config", ADM, {
    "weights": {"metricProximity": 35, "trend": 10, "maintenance": 15, "faultFreq30d": 20, "runHours": 10, "currentAbnormal": 10},
    "thresholds": {"critical": 60, "high": 65, "medium": 35}}), 400)
err("S12 缺少权重项被拒绝", call("PUT", "/risk/model-config", ADM, {
    "weights": {"metricProximity": 35, "trend": 10, "maintenance": 15, "faultFreq30d": 20, "runHours": 20},
    "thresholds": {"critical": 70, "high": 55, "medium": 35}}), 400)
_p1_cfg_after_bad = call("GET", "/risk/model-config", ADM)[2] or {}
check("S13 非法配置请求不落库、不改变版本与生效权重",
      _p1_cfg_after_bad.get("version") == _p1_orig.get("version")
      and _p1_cfg_after_bad.get("persisted") == _p1_orig.get("persisted")
      and _p1_cfg_after_bad.get("weights") == _p1_orig.get("weights"))

# --- S3. 测试设备与遥测/快照数据准备 ---
_p1_dev_none = _p1_new_dev("T-P1-NODATA", "P1无数据测试设备")
_p1_dev_cfg = _p1_new_dev("T-P1-CFG", "P1配置生效测试设备", 1000)
_p1_dev_r1 = _p1_new_dev("T-P1-RISK1", "P1风险反馈测试设备1", 19000)
_p1_dev_r2 = _p1_new_dev("T-P1-RISK2", "P1风险反馈测试设备2", 19500)
_p1_dev_good = _p1_new_dev("T-P1-GOOD", "P1数据质量良好设备", 100)
_p1_dev_spike = _p1_new_dev("T-P1-SPIKE", "P1传感器突变测试设备", 100)
_p1_dev_drift = _p1_new_dev("T-P1-DRIFT", "P1传感器漂移测试设备", 100)
_p1_dev_stale = _p1_new_dev("T-P1-STALE", "P1数据滞后测试设备", 100)
check("S14 创建 P1 测试设备成功（无数据/配置/风险/数据质量共8台）",
      all(x for x in (_p1_dev_none, _p1_dev_cfg, _p1_dev_r1, _p1_dev_r2, _p1_dev_good, _p1_dev_spike, _p1_dev_drift, _p1_dev_stale)),
      str((_p1_dev_none, _p1_dev_cfg, _p1_dev_good)))

_p1_now = _p1_dt.now()
_conn = db(); _cur = _conn.cursor()
for _did, _days, _val in ((_p1_dev_cfg, 40, 8.0), (_p1_dev_r1, 40, 8.0), (_p1_dev_r2, 50, 8.3)):
    _cur.execute("UPDATE device SET last_maintenance_date=DATE_SUB(CURDATE(), INTERVAL %s DAY), maintenance_cycle_days=30 WHERE id=%s", (_days, _did))
    _cur.execute("INSERT INTO device_metric(tenant_id,device_id,metric_key,metric_name,metric_value,unit,collected_at) VALUES (1,%s,'vibration','振动烈度',%s,'mm/s',%s)", (_did, _val, _p1_now))
# 良好设备：快照 + 近10h 每小时一条平稳遥测
_cur.execute("INSERT INTO device_metric(tenant_id,device_id,metric_key,metric_name,metric_value,unit,collected_at) VALUES (1,%s,'vibration','振动烈度',2.0,'mm/s',%s)", (_p1_dev_good, _p1_now))
for _i in range(10):
    _cur.execute("INSERT INTO device_telemetry(tenant_id,device_id,metric_key,metric_name,metric_value,unit,source,collected_at) VALUES (1,%s,'vibration','振动烈度',2.0,'mm/s','simulator',%s)",
                 (_p1_dev_good, _p1_now - _p1_td(hours=9 - _i)))
# 突变设备：最后一点相对此前中位数偏移 >50%
_cur.execute("INSERT INTO device_metric(tenant_id,device_id,metric_key,metric_name,metric_value,unit,collected_at) VALUES (1,%s,'vibration','振动烈度',2.0,'mm/s',%s)", (_p1_dev_spike, _p1_now))
for _i, _v in enumerate([2.0, 2.0, 2.0, 4.5]):
    _cur.execute("INSERT INTO device_telemetry(tenant_id,device_id,metric_key,metric_name,metric_value,unit,source,collected_at) VALUES (1,%s,'vibration','振动烈度',%s,'mm/s','simulator',%s)",
                 (_p1_dev_spike, _v, _p1_now - _p1_td(hours=3 - _i)))
# 漂移设备：7 点单调缓升，累计变化约 8.6%
_cur.execute("INSERT INTO device_metric(tenant_id,device_id,metric_key,metric_name,metric_value,unit,collected_at) VALUES (1,%s,'vibration','振动烈度',1.09,'mm/s',%s)", (_p1_dev_drift, _p1_now))
for _i, _v in enumerate([1.0, 1.015, 1.03, 1.045, 1.06, 1.075, 1.09]):
    _cur.execute("INSERT INTO device_telemetry(tenant_id,device_id,metric_key,metric_name,metric_value,unit,source,collected_at) VALUES (1,%s,'vibration','振动烈度',%s,'mm/s','simulator',%s)",
                 (_p1_dev_drift, _v, _p1_now - _p1_td(hours=6 - _i)))
# 滞后设备：只有 100h 前快照，无遥测
_cur.execute("INSERT INTO device_metric(tenant_id,device_id,metric_key,metric_name,metric_value,unit,collected_at) VALUES (1,%s,'vibration','振动烈度',1.0,'mm/s',%s)", (_p1_dev_stale, _p1_now - _p1_td(hours=100)))
_conn.close()

_p1_ov_b = ok("S15 风险总览 P1 结构：模型版本 v2/配置版本/ML 已加载/数据质量汇总字段", call("GET", "/risk/overview", ADM),
              lambda d: d["model"]["version"] == "v2" and d["model"]["mlReady"] is True and bool(d["model"].get("mlModelVersion"))
              and all(k in d["model"] for k in ("weights", "thresholds", "configVersion", "configPersisted"))
              and all(k in d["summary"] for k in ("insufficientData", "staleDevices", "poorQualityDevices", "avgDataQuality"))
              and d["summary"]["insufficientData"] >= 1)
_p1_cfg_b = _p1_find(_p1_ov_b.get("devices") if _p1_ov_b else [], _p1_dev_cfg)
check("S16 配置生效前 T-P1-CFG 风险分/等级已计算且带 ML/RUL/数据质量", _p1_cfg_b is not None
      and _p1_cfg_b["riskScore"] > 0 and _p1_cfg_b["riskLevel"] in ("低风险", "中风险", "高风险", "紧急")
      and _p1_cfg_b["mlPrediction"]["ready"] is True and 0 <= _p1_cfg_b["mlPrediction"]["probability24h"] <= 1
      and isinstance(_p1_cfg_b["rul"]["remainingHours"], (int, float)) and _p1_cfg_b["dataQuality"]["qualityLevel"] in ("良好", "一般", "较差", "差", "无数据")
      and _p1_cfg_b["confidence"] in ("高", "中", "低"),
      str(_p1_cfg_b and (_p1_cfg_b.get("riskScore"), _p1_cfg_b.get("riskLevel"))))

_p1_cfg1 = ok("S17 管理员保存合法权重与阈值配置成功并递增版本",
              call("PUT", "/risk/model-config", ADM, _p1_valid_cfg),
              lambda d: d["version"] == _p1_orig.get("version", 0) + 1 and d["persisted"] is True
              and float(d["weights"]["metricProximity"]) == 100.0 and abs(sum(float(v) for v in d["weights"].values()) - 100) <= 0.01
              and float(d["thresholds"]["critical"]) == 90 and float(d["thresholds"]["high"]) == 80 and float(d["thresholds"]["medium"]) == 60
              and d["remark"] == _p1_valid_cfg["remark"] and bool(d.get("updatedAt")) and bool(d.get("updaterName")))
_conn = db(); _cur = _conn.cursor(pymysql.cursors.DictCursor)
_cur.execute("SELECT * FROM risk_model_config WHERE tenant_id=1 ORDER BY id DESC LIMIT 1")
_p1_cfg_row = _cur.fetchone(); _conn.close()
check("S18 权重阈值配置持久化到 risk_model_config（版本/JSON/备注一致）",
      _p1_cfg_row is not None and _p1_cfg_row["version"] == _p1_orig.get("version", 0) + 1
      and json.loads(_p1_cfg_row["weights_json"]).get("metricProximity") == 100.0
      and json.loads(_p1_cfg_row["thresholds_json"]).get("critical") == 90.0
      and _p1_cfg_row["remark"] == _p1_valid_cfg["remark"], str(_p1_cfg_row))
_p1_ov_after = ok("S19 修改权重后风险总览立即生效（configVersion 递增、权重为100单因子）", call("GET", "/risk/overview", ADM),
                  lambda d: d["model"]["configVersion"] == _p1_orig.get("version", 0) + 1 and d["model"]["configPersisted"] is True
                  and float(d["model"]["weights"]["metricProximity"]) == 100.0)
_p1_cfg_a = _p1_find(_p1_ov_after.get("devices") if _p1_ov_after else [], _p1_dev_cfg)
check("S20 单因子100权重生效：T-P1-CFG 风险分显著上升并达到紧急等级（阈值90同步生效）",
      _p1_cfg_b is not None and _p1_cfg_a is not None
      and float(_p1_cfg_a["riskScore"]) > float(_p1_cfg_b["riskScore"]) + 20
      and _p1_cfg_a["riskLevel"] == "紧急" and float(_p1_cfg_a["riskScore"]) >= 90,
      str((_p1_cfg_b and _p1_cfg_b.get("riskScore"), _p1_cfg_a and _p1_cfg_a.get("riskScore"), _p1_cfg_a and _p1_cfg_a.get("riskLevel"))))
_p1_restore_cfg()
_p1_cfg_r = call("GET", "/risk/model-config", ADM)[2] or {}
check("S21 恢复测试前配置后版本/权重/阈值/持久化标记回到原样",
      _p1_cfg_r.get("version") == _p1_orig.get("version") and _p1_cfg_r.get("persisted") == _p1_orig.get("persisted")
      and _p1_cfg_r.get("weights") == _p1_orig.get("weights") and _p1_cfg_r.get("thresholds") == _p1_orig.get("thresholds")
      and _p1_cfg_r.get("remark") == _p1_orig.get("remark"), str((_p1_cfg_r, _p1_orig)))
_p1_ov_restore = call("GET", "/risk/overview", ADM)[2] or {}
_p1_cfg_rs = _p1_find(_p1_ov_restore.get("devices"), _p1_dev_cfg)
check("S22 恢复配置后风险总览重新按原始权重计算（分数/等级/模型配置版本还原）",
      _p1_cfg_rs is not None and _p1_cfg_b is not None
      and abs(float(_p1_cfg_rs["riskScore"]) - float(_p1_cfg_b["riskScore"])) < 0.05
      and _p1_cfg_rs["riskLevel"] == _p1_cfg_b["riskLevel"]
      and _p1_ov_restore.get("model", {}).get("configVersion") == _p1_orig.get("version"))

# --- S4. 数据质量监测（无数据/滞后/缺指标/突变/漂移） ---
_p1_dq0 = ok("S23 数据质量总览接口返回汇总/设备质量/规则说明", call("GET", "/risk/data-quality", OPR),
             lambda d: all(k in d["summary"] for k in ("devices", "good", "fair", "poor", "noData", "staleDevices", "avgScore"))
             and isinstance(d["devices"], list) and len(d["devices"]) == d["summary"]["devices"] and bool(d.get("rule")))
_p1_dq_none = _p1_find(_p1_dq0.get("devices") if _p1_dq0 else [], _p1_dev_none)
check("S24 新设备无快照无遥测 → 数据质量「无数据」", _p1_dq_none is not None
      and _p1_dq_none["qualityLevel"] == "无数据" and _p1_dq_none["hasData"] is False
      and _p1_dq_none["confidence"] == "无" and any(i["code"] == "NO_DATA" for i in _p1_dq_none["issues"]),
      str(_p1_dq_none))
_p1_ov_none = _p1_find(_p1_ov_restore.get("devices"), _p1_dev_none)
check("S25 无数据设备风险等级为「数据不足」而非低风险（score=0、提示检查采集链路）",
      _p1_ov_none is not None and _p1_ov_none["riskLevel"] == "数据不足" and float(_p1_ov_none["riskScore"]) == 0
      and _p1_ov_none["riskWindow"].startswith("未知") and "无监测数据" in _p1_ov_none["summary"]
      and "采集链路" in _p1_ov_none["suggestion"] and _p1_ov_none["confidence"] == "无",
      str(_p1_ov_none and (_p1_ov_none.get("riskLevel"), _p1_ov_none.get("summary"))))
_p1_dq_good = _p1_find(_p1_dq0.get("devices") if _p1_dq0 else [], _p1_dev_good)
check("S26 快照+近24h平稳遥测齐全 → 数据质量「良好」100 分、高置信度",
      _p1_dq_good is not None and _p1_dq_good["qualityLevel"] == "良好" and float(_p1_dq_good["score"]) >= 85
      and _p1_dq_good["confidence"] == "高" and _p1_dq_good["recentPoints24h"] == 10 and not _p1_dq_good["issues"],
      str(_p1_dq_good and (_p1_dq_good.get("qualityLevel"), _p1_dq_good.get("score"), _p1_dq_good.get("issues"))))
_p1_dq_spike = _p1_find(_p1_dq0.get("devices") if _p1_dq0 else [], _p1_dev_spike)
check("S27 传感器突变（最新值较此前中位数偏移>50%）识别 SPIKE 并扣分",
      _p1_dq_spike is not None and any(i["code"] == "SPIKE" for i in _p1_dq_spike["issues"])
      and float(_p1_dq_spike["score"]) <= 80 and _p1_dq_spike["qualityLevel"] in ("良好", "一般"),
      str(_p1_dq_spike and (_p1_dq_spike.get("score"), _p1_dq_spike.get("issues"))))
_p1_dq_drift = _p1_find(_p1_dq0.get("devices") if _p1_dq0 else [], _p1_dev_drift)
check("S28 传感器缓慢漂移（>=6点且>=80%同向、累计5%~30%）识别 DRIFT 并扣分",
      _p1_dq_drift is not None and any(i["code"] == "DRIFT" for i in _p1_dq_drift["issues"])
      and not any(i["code"] == "SPIKE" for i in _p1_dq_drift["issues"]) and float(_p1_dq_drift["score"]) <= 85,
      str(_p1_dq_drift and (_p1_dq_drift.get("score"), _p1_dq_drift.get("issues"))))
_p1_dq_stale = _p1_find(_p1_dq0.get("devices") if _p1_dq0 else [], _p1_dev_stale)
check("S29 超72h未上报 → 数据质量封顶为「差」、stale=true、含 STALE/NO_TELEMETRY",
      _p1_dq_stale is not None and _p1_dq_stale["qualityLevel"] == "差" and _p1_dq_stale["stale"] is True
      and float(_p1_dq_stale["score"]) <= 35 and _p1_dq_stale["confidence"] == "低"
      and any(i["code"] == "STALE" for i in _p1_dq_stale["issues"])
      and any(i["code"] == "NO_TELEMETRY" for i in _p1_dq_stale["issues"]),
      str(_p1_dq_stale and (_p1_dq_stale.get("qualityLevel"), _p1_dq_stale.get("score"), _p1_dq_stale.get("issues"))))
_p1_ov_stale = _p1_find(_p1_ov_restore.get("devices"), _p1_dev_stale)
check("S30 有历史快照但数据滞后设备不判为数据不足，摘要标注「数据质量：差（数据滞后）」",
      _p1_ov_stale is not None and _p1_ov_stale["riskLevel"] != "数据不足"
      and "数据质量：差（数据滞后）" in _p1_ov_stale["summary"]
      and _p1_ov_stale["dataQuality"]["qualityLevel"] == "差" and _p1_ov_stale["dataQuality"]["stale"] is True,
      str(_p1_ov_stale and _p1_ov_stale.get("summary")))
# 给良好设备补一个仅有历史快照、近24h无遥测的指标，检测缺指标
_conn = db(); _cur = _conn.cursor()
_cur.execute("INSERT INTO device_metric(tenant_id,device_id,metric_key,metric_name,metric_value,unit,collected_at) VALUES (1,%s,'exhaust_temp','排气温度',78.0,'℃',%s)", (_p1_dev_good, _p1_now))
_conn.close()
_p1_dq1 = ok("S31 数据质量总览重新查询成功", call("GET", "/risk/data-quality", ADM), lambda d: isinstance(d["devices"], list))
_p1_dq_miss = _p1_find(_p1_dq1.get("devices") if _p1_dq1 else [], _p1_dev_good)
check("S32 近24h缺少快照对应指标 → 识别 MISSING_METRIC、missingMetrics 列出 exhaust_temp 且扣分",
      _p1_dq_miss is not None and "exhaust_temp" in _p1_dq_miss.get("missingMetrics", [])
      and any(i["code"] == "MISSING_METRIC" for i in _p1_dq_miss["issues"])
      and float(_p1_dq_miss["score"]) < float(_p1_dq_good["score"]) if _p1_dq_good else False,
      str(_p1_dq_miss and (_p1_dq_miss.get("score"), _p1_dq_miss.get("missingMetrics"))))
# 设备健康档案复用单设备评估，包含 P1 三个新增模块
_p1_hp = ok("S33 设备健康档案 risk 节点包含 mlPrediction/rul/dataQuality/confidence",
            call("GET", f"/devices/{_p1_dev_good}/health-profile", OPR),
            lambda d: d.get("risk", {}).get("monitored") is True
            and d["risk"]["mlPrediction"]["ready"] is True
            and d["risk"]["rul"].get("remainingHours") is not None
            and d["risk"]["dataQuality"].get("qualityLevel") == "良好"
            and d["risk"]["confidence"] in ("高", "中", "低"))

# --- S5. RUL 剩余寿命预测总览 ---
_p1_rul = ok("S34 RUL 总览接口返回汇总/设备列表/工程估计说明", call("GET", "/risk/rul", OPR),
             lambda d: all(k in d["summary"] for k in ("monitored", "urgent", "high", "medium", "ample", "avgRemainingHours"))
             and len(d["devices"]) == d["summary"]["monitored"]
             and d["summary"]["urgent"] + d["summary"]["high"] + d["summary"]["medium"] + d["summary"]["ample"] == d["summary"]["monitored"]
             and "工程估计" in d.get("note", ""))
_p1_rdev = _p1_rul.get("devices", []) if _p1_rul else []
check("S35 RUL 设备列表按剩余小时升序，字段齐全（建议/推荐维护日期/数据质量/等级）",
      all(float(_p1_rdev[i]["remainingHours"]) <= float(_p1_rdev[i + 1]["remainingHours"]) + 1e-6 for i in range(len(_p1_rdev) - 1))
      and all(all(k in x for k in ("deviceId", "remainingHours", "remainingDays", "level", "confidence", "basis", "maintenanceAdvice", "recommendedMaintenanceDate", "dataQuality")) for x in _p1_rdev)
      and all(x["level"] in ("紧急", "偏高", "中", "充足") and float(x["remainingHours"]) >= 0 for x in _p1_rdev),
      str((_p1_rdev[:1], len(_p1_rdev))))
_p1_rgood = _p1_find(_p1_rdev, _p1_dev_good)
check("S36 数据质量良好设备的 RUL 结果标注数据质量良好", _p1_rgood is not None and _p1_rgood.get("dataQuality") == "良好",
      str(_p1_rgood))

# --- S6. 误报反馈闭环（处理=非误报、忽略=误报、误报率统计、建议生成） ---
_p1_fb0 = ok("S37 反馈统计接口初始可用（含总数/误报率/处置方式/建议/最近反馈/配置版本）", call("GET", "/risk/feedback/stats", OPR),
             lambda d: all(k in d["summary"] for k in ("total", "falsePositive", "falsePositiveRate", "ignored", "handled", "byLevel"))
             and isinstance(d["suggestions"], list) and isinstance(d["recent"], list)
             and "modelConfigVersion" in d and "configPersisted" in d)
_p1_ev = ok("S38 触发风险扫描并生成 P1 测试设备风险提醒", call("POST", "/risk/evaluate", ADM),
            lambda d: all(k in d for k in ("monitored", "highRisk", "critical", "created", "insufficientData")))
_conn = db(); _cur = _conn.cursor(pymysql.cursors.DictCursor)
_cur.execute("SELECT * FROM device_risk_alert WHERE device_id=%s AND status='未处理' ORDER BY id DESC LIMIT 1", (_p1_dev_r1,))
_p1_al1 = _cur.fetchone()
_cur.execute("SELECT * FROM device_risk_alert WHERE device_id=%s AND status='未处理' ORDER BY id DESC LIMIT 1", (_p1_dev_r2,))
_p1_al2 = _cur.fetchone(); _conn.close()
check("S39 两台高风险测试设备生成未处理风险提醒（风险分≥55）",
      _p1_al1 is not None and _p1_al2 is not None and float(_p1_al1["risk_score"]) >= 55 and float(_p1_al2["risk_score"]) >= 55,
      str((_p1_al1 and _p1_al1.get("risk_no"), _p1_al2 and _p1_al2.get("risk_no"))))
_p1_al1_id = _p1_al1["id"] if _p1_al1 else None
_p1_al2_id = _p1_al2["id"] if _p1_al2 else None
err("S40 操作工无权处理风险提醒", call("POST", f"/risk/alerts/{_p1_al1_id}/handle", OPR, {"note": "P1非法处理", "falsePositive": False}), 403)
_p1_h1 = ok("S41 工程师处理风险提醒并标记为非误报（falsePositive=false）",
            call("POST", f"/risk/alerts/{_p1_al1_id}/handle", ENG, {"note": "P1测试：现场确认轴承磨损并已更换", "falsePositive": False}),
            lambda d: d["status"] == "已处理" and "P1测试：现场确认" in (d.get("handleNote") or ""))
err("S42 工程师无权忽略风险提醒（误报认定仅管理员/调度员）",
    call("POST", f"/risk/alerts/{_p1_al2_id}/ignore", ENG, {"reason": "P1非法忽略", "falsePositive": True}), 403)
_p1_i2 = ok("S43 调度员忽略风险提醒并标记为误报（falsePositive=true，reason 字段兼容）",
            call("POST", f"/risk/alerts/{_p1_al2_id}/ignore", DIS, {"reason": "P1测试：判定为传感器误报", "falsePositive": True}),
            lambda d: d["status"] == "已忽略" and "P1测试：判定为传感器误报" in (d.get("handleNote") or ""))
_conn = db(); _cur = _conn.cursor(pymysql.cursors.DictCursor)
_cur.execute("SELECT * FROM risk_feedback WHERE alert_id=%s ORDER BY id DESC LIMIT 1", (_p1_al1_id,))
_p1_fb1 = _cur.fetchone()
_cur.execute("SELECT * FROM risk_feedback WHERE alert_id=%s ORDER BY id DESC LIMIT 1", (_p1_al2_id,))
_p1_fb2 = _cur.fetchone(); _conn.close()
check("S44 反馈记录落库：处理/忽略动作、误报标记、原因、操作人、设备与风险单号",
      _p1_fb1 is not None and _p1_fb2 is not None
      and _p1_fb1["action"] == "处理" and int(_p1_fb1["false_positive"]) == 0
      and "现场确认轴承磨损" in (_p1_fb1["reason"] or "") and _p1_fb1["creator_name"] == "王强"
      and _p1_fb2["action"] == "忽略" and int(_p1_fb2["false_positive"]) == 1
      and "判定为传感器误报" in (_p1_fb2["reason"] or "") and _p1_fb2["creator_name"] == "李建国"
      and _p1_fb1["device_id"] == _p1_dev_r1 and _p1_fb2["device_id"] == _p1_dev_r2
      and _p1_fb1["alert_id"] == _p1_al1_id and _p1_fb2["alert_id"] == _p1_al2_id
      and _p1_fb1["risk_no"] == _p1_al1["risk_no"] and _p1_fb2["risk_no"] == _p1_al2["risk_no"],
      str((_p1_fb1, _p1_fb2)))
_p1_fb1s = ok("S45 反馈统计接口统计更新（+2 总数、+1 处理、+1 忽略、误报率反映 1 条误报）", call("GET", "/risk/feedback/stats", OPR),
              lambda d: d["summary"]["total"] == _p1_fb0["summary"]["total"] + 2
              and d["summary"]["handled"] == _p1_fb0["summary"]["handled"] + 1
              and d["summary"]["ignored"] == _p1_fb0["summary"]["ignored"] + 1
              and d["summary"]["falsePositive"] == _p1_fb0["summary"]["falsePositive"] + 1
              and abs(float(d["summary"]["falsePositiveRate"]) - round(d["summary"]["falsePositive"] * 100.0 / d["summary"]["total"], 1)) <= 0.06
              and d["modelConfigVersion"] == _p1_orig.get("version") and d["configPersisted"] == _p1_orig.get("persisted"))
_p1_fb1d = call("GET", "/risk/feedback/stats", ADM)[2] or {}
_p1_by_lv = _p1_fb1d.get("summary", {}).get("byLevel", {})
check("S46 反馈统计按风险等级分桶，最近反馈包含两条测试记录（含误报标记与原因）且给出建议",
      all(float(_p1_al1["risk_score"]) >= 55 and _p1_al2["risk_score"] >= 55 for _ in [0])
      and _p1_al1["risk_level"] in _p1_by_lv and _p1_al2["risk_level"] in _p1_by_lv
      and all(all(k in _p1_by_lv[_lv] for k in ("total", "falsePositive", "ignored", "handled", "falsePositiveRate")) for _lv in (_p1_al1["risk_level"], _p1_al2["risk_level"]))
      and any(x.get("action") == "处理" and x.get("falsePositive") is False and x.get("creatorName") == "王强" and "现场确认轴承磨损" in (x.get("reason") or "") for x in _p1_fb1d.get("recent", []))
      and any(x.get("action") == "忽略" and x.get("falsePositive") is True and x.get("creatorName") == "李建国" and "判定为传感器误报" in (x.get("reason") or "") for x in _p1_fb1d.get("recent", []))
      and len(_p1_fb1d.get("suggestions", [])) >= 1 and "暂无处置反馈" not in _p1_fb1d["suggestions"][0],
      str((_p1_by_lv, _p1_fb1d.get("suggestions"), _p1_fb1d.get("recent", [])[:2])))
check("S47 P1 新增只读接口对操作工开放（模型卡/权重/反馈/数据质量/RUL），写配置仍仅管理员",
      all(call("GET", p, OPR)[0] == 200 for p in ("/risk/model-card", "/risk/model-config", "/risk/feedback/stats", "/risk/data-quality", "/risk/rul"))
      and call("PUT", "/risk/model-config", OPR, _p1_valid_cfg)[0] == 403)
check("S48 P1 反馈与配置未影响原有风险总览阈值口径（T-P1-RISK1 仍为高风险/紧急且分数≥55）",
      _p1_find(_p1_ov_restore.get("devices"), _p1_dev_r1) is not None
      and _p1_find(_p1_ov_restore.get("devices"), _p1_dev_r1)["riskLevel"] in ("高风险", "紧急")
      and float(_p1_find(_p1_ov_restore.get("devices"), _p1_dev_r1)["riskScore"]) >= 55)

# =====================================================================
# 清理：恢复工单/日志/备件消耗到测试前状态，恢复库存，删除测试用户与上传文件
print("\n========== 清理测试数据 ==========")
conn = db(); cur = conn.cursor()
cur.execute("DELETE FROM notification WHERE id > %s", (START_NOTIF_ID,))
cur.execute("DELETE FROM device_risk_alert WHERE id > %s", (START_RISK_ALERT_ID,))
cur.execute("DELETE FROM device_maintenance_record WHERE linked_order_id > %s", (START_MAX_ID,))
# P1 清理：反馈样本、遥测/快照/提醒及模型配置恢复
cur.execute("DELETE FROM learning_sample WHERE id > %s", (START_SAMPLE_ID,))
cur.execute("DELETE FROM ai_feedback WHERE id > %s", (START_AI_FEEDBACK_ID,))
cur.execute("DELETE FROM model_iteration WHERE id > %s", (START_ITER_ID,))
cur.execute("DELETE FROM ops_case WHERE id > %s", (START_OPS_CASE_ID,))
cur.execute("DELETE FROM risk_feedback WHERE id > %s", (START_FEEDBACK_ID,))
cur.execute("DELETE FROM risk_feedback WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P1-%')")
cur.execute("DELETE FROM device_risk_alert WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P1-%')")
cur.execute("DELETE FROM alert_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P1-%')")
cur.execute("DELETE FROM device_telemetry WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P1-%')")
cur.execute("DELETE FROM device_maintenance_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P1-%')")
cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P1-%')")
cur.execute("DELETE FROM device WHERE device_no LIKE 'T-P1-%'")
cur.execute("DELETE FROM risk_model_config WHERE tenant_id=1")
for _r in START_CFG_ROWS:
    cur.execute("INSERT INTO risk_model_config (id, tenant_id, version, weights_json, thresholds_json, remark, updated_by, updater_name, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (_r.get("id"), _r.get("tenant_id"), _r.get("version"), _r.get("weights_json"), _r.get("thresholds_json"),
                 _r.get("remark"), _r.get("updated_by"), _r.get("updater_name"), _r.get("created_at"), _r.get("updated_at")))
cur.execute("DELETE FROM device_risk_alert WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P0-%')")
cur.execute("DELETE FROM alert_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P0-%')")
cur.execute("DELETE FROM device_telemetry WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P0-%')")
cur.execute("DELETE FROM device_maintenance_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P0-%')")
cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-P0-%')")
cur.execute("DELETE FROM device WHERE device_no LIKE 'T-P0-%'")
cur.execute("DELETE FROM on_call_schedule WHERE remark LIKE 'P0测试值班%'")
cur.execute("DELETE FROM device_risk_alert WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-RISK-%')")
cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-RISK-%')")
cur.execute("DELETE FROM device WHERE device_no LIKE 'T-RISK-%'")
cur.execute("DELETE FROM work_order_log WHERE order_id IN (SELECT id FROM work_order WHERE order_no LIKE 'WOFQ%')")
cur.execute("DELETE FROM work_order WHERE order_no LIKE 'WOFQ%'")
cur.execute("DELETE FROM device_risk_alert WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-ALT-%')")
cur.execute("DELETE FROM alert_record WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-ALT-%')")
cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE device_no LIKE 'T-ALT-%')")
cur.execute("DELETE FROM device WHERE device_no LIKE 'T-ALT-%'")
cur.execute("SELECT id FROM work_order WHERE id > %s", (START_MAX_ID,))
ids = [r[0] for r in cur.fetchall()]
if ids:
    ph = ",".join(["%s"] * len(ids))
    cur.execute(f"DELETE FROM work_order_collab WHERE order_id IN ({ph})", ids)
    cur.execute(f"DELETE FROM work_order_log WHERE order_id IN ({ph})", ids)
    cur.execute(f"DELETE FROM work_order_part WHERE order_id IN ({ph})", ids)
    cur.execute(f"DELETE FROM work_order WHERE id IN ({ph})", ids)
cur.execute("DELETE FROM work_order_collab WHERE tenant_id <> 1")
# 清理 P 段创建的测试租户及其初始化数据
_t2 = cur.execute("SELECT id FROM sys_tenant WHERE code=%s", (T2_CODE,))
_t2_row = cur.fetchone()
if _t2_row:
    _t2id = _t2_row[0]
    cur.execute("DELETE FROM notification WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM device_risk_alert WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM alert_record WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM device_telemetry WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM device_maintenance_record WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM device_metric WHERE device_id IN (SELECT id FROM device WHERE tenant_id=%s)", (_t2id,))
    cur.execute("DELETE FROM device WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM device_category WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM alert_rule WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM knowledge_chunk WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM knowledge_doc WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM work_order_part WHERE order_id IN (SELECT id FROM work_order WHERE tenant_id=%s)", (_t2id,))
    cur.execute("DELETE FROM work_order_collab WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM work_order_log WHERE order_id IN (SELECT id FROM work_order WHERE tenant_id=%s)", (_t2id,))
    cur.execute("DELETE FROM work_order WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM sys_user_role WHERE user_id IN (SELECT id FROM sys_user WHERE tenant_id=%s)", (_t2id,))
    cur.execute("DELETE FROM sys_user WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM ai_message WHERE conversation_id IN (SELECT id FROM ai_conversation WHERE tenant_id=%s)", (_t2id,))
    cur.execute("DELETE FROM ai_conversation WHERE tenant_id=%s", (_t2id,))
    cur.execute("DELETE FROM sys_tenant WHERE id=%s", (_t2id,))
cur.execute("DELETE FROM ai_message WHERE conversation_id IN (SELECT id FROM ai_conversation WHERE tenant_id <> 1)")
cur.execute("DELETE FROM ai_conversation WHERE tenant_id <> 1")
cur.execute("UPDATE spare_part SET stock=%s WHERE id=1", (STOCK0,))
cur.execute("DELETE FROM ai_message WHERE conversation_id > 1")
cur.execute("DELETE FROM ai_conversation WHERE id > 1")
cur.execute("DELETE FROM sys_user_role WHERE user_id IN (SELECT id FROM sys_user WHERE username LIKE 't\\_user\\_%')")
cur.execute("DELETE FROM sys_user WHERE username LIKE 't\\_user\\_%'")
cur.execute("DELETE FROM sys_user_role WHERE user_id NOT IN (SELECT id FROM sys_user)")
cur.execute("SELECT status, COUNT(*) FROM device GROUP BY status"); print("   设备状态分布:", dict(cur.fetchall()))
cur.execute("SELECT COUNT(*) FROM work_order"); print("   工单总数:", cur.fetchone()[0], "(起始", START_MAX_ID, ")")
cur.execute("SELECT stock FROM spare_part WHERE id=1"); print("   SP-001 库存:", cur.fetchone()[0])
conn.close()
_redis_del("dashboard:summary:v1:t1")   # 清理走的是 SQL 直删，不会触发后端缓存失效；这里直接删掉默认租户的看板缓存键，避免下一轮测试读到 30s 内的旧汇总
_redis_del("dashboard:summary:v1")
if up:
    import os
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "uploads", up["fileName"])
    if os.path.exists(p):
        os.remove(p); print("   已删除测试上传文件")

# =====================================================================
print("\n========== 汇总 ==========")
fails = [r for r in RESULTS if not r[0]]
print(f"共执行 {len(RESULTS)} 项，通过 {len(RESULTS) - len(fails)}，失败 {len(fails)}" + (f"（另跳过 Neo4j 专项 {SKIPPED_COUNT} 项）" if SKIPPED_COUNT else ""))
for _, name, detail in fails:
    print("  FAIL:", name, "--", detail)
sys.exit(1 if fails else 0)
