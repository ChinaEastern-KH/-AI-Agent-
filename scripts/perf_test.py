# -*- coding: utf-8 -*-
"""
接口并发压测脚本（针对本机运行中的后端 :8080 / AI 服务 :8000 / Neo4j :7687 / MySQL :3307 / Redis :6379）
用法：python scripts\\perf_test.py
输出：控制台打印 Markdown 表格行，并写入 .runtime\\perf_result.json
说明：
  - 仅调用只读接口与幂等的预警评估接口，不新增业务数据；
  - /ai/ask 使用 force_extractive=True 跳过本地 CPU 大模型（3B 模型单次 50~70s 的实测数据见 docs\\06），
    以测量「向量召回 + 关键词重排 + 图谱加权 + 抽取式生成」全链路性能；
  - 计时使用 time.perf_counter()，客户端与服务端同机，包含 HTTP 与 JSON 序列化开销。
"""
import json
import math
import os
import platform
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "http://127.0.0.1:8080/api"
AI = "http://127.0.0.1:8000"
TAG = os.getenv("PERF_TAG", "").strip()


def request(method, url, body=None, token=None, timeout=120):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ok = resp.status == 200
            try:
                j = json.loads(raw.decode("utf-8"))
                if isinstance(j, dict) and "code" in j and j.get("code") != 200:
                    ok = False
            except Exception:
                pass
            return (time.perf_counter() - t0) * 1000.0, ok
    except urllib.error.HTTPError as e:
        e.read()
        return (time.perf_counter() - t0) * 1000.0, False
    except Exception:
        return (time.perf_counter() - t0) * 1000.0, False


def login(u="admin", p="123456"):
    data = json.dumps({"username": u, "password": p}).encode("utf-8")
    req = urllib.request.Request(API + "/auth/login", data=data, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))["data"]["token"]


def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    k = max(1, math.ceil(p / 100.0 * len(sorted_vals)))
    return sorted_vals[k - 1]


def run_scenario(name, desc, conc, total, fn):
    # 预热：每个场景先串行执行 2 次，避免连接建立 / 类加载 / 缓存冷启动影响统计
    for _ in range(2):
        fn()
    lat = []
    errs = 0
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=conc) as ex:
        for ms, ok in ex.map(lambda _: fn(), range(total)):
            lat.append(ms)
            if not ok:
                errs += 1
    wall = time.perf_counter() - t0
    lat.sort()
    r = {
        "name": name, "desc": desc, "concurrency": conc, "requests": total, "errors": errs,
        "wallSeconds": round(wall, 2), "throughput": round(total / wall, 1) if wall > 0 else 0,
        "avgMs": round(sum(lat) / len(lat), 1), "p50Ms": round(percentile(lat, 50), 1),
        "p95Ms": round(percentile(lat, 95), 1), "p99Ms": round(percentile(lat, 99), 1),
        "maxMs": round(lat[-1], 1), "minMs": round(lat[0], 1),
    }
    print(f"| {name} | {conc} | {total} | {r['throughput']} | {r['avgMs']} | {r['p50Ms']} | {r['p95Ms']} | {r['p99Ms']} | {r['maxMs']} | {errs} |")
    sys.stdout.flush()
    return r


def main():
    token = login()
    print(f"压测开始：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  Python {platform.python_version()}  {platform.system()} {platform.release()}")
    print("| 场景 | 并发 | 请求数 | 吞吐(请求/s) | 平均(ms) | P50(ms) | P95(ms) | P99(ms) | 最大(ms) | 错误数 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    results = []
    scenarios = [
        ("登录鉴权", "POST /api/auth/login（BCrypt 校验 + 签发 JWT）", 4, 16,
         lambda: request("POST", API + "/auth/login", {"username": "admin", "password": "123456"})),
        ("看板汇总（缓存命中）", "GET /api/dashboard/summary（Redis 缓存）", 10, 300,
         lambda: request("GET", API + "/dashboard/summary", token=token)),
        ("设备分页列表", "GET /api/devices?page=1&size=10", 10, 300,
         lambda: request("GET", API + "/devices?page=1&size=10", token=token)),
        ("设备详情含参数", "GET /api/devices/1（设备 + 运行参数时间序列）", 10, 200,
         lambda: request("GET", API + "/devices/1", token=token)),
        ("工单分页列表", "GET /api/work-orders?page=1&size=10", 10, 300,
         lambda: request("GET", API + "/work-orders?page=1&size=10", token=token)),
        ("预警规则评估（幂等写事务）", "POST /api/alerts/evaluate（17 规则 × 当前全量设备 + 去重防风暴）", 2, 20,
         lambda: request("POST", API + "/alerts/evaluate", {}, token=token)),
        ("预警汇总统计", "GET /api/alerts/summary", 10, 200,
         lambda: request("GET", API + "/alerts/summary", token=token)),
        ("绩效统计聚合", "GET /api/stats/performance（工单 × 工程师 × 近 6 月聚合）", 5, 50,
         lambda: request("GET", API + "/stats/performance", token=token)),
        ("知识库混合检索", "POST /api/knowledge/search（向量召回 + 关键词重排 + 图谱加权）", 5, 60,
         lambda: request("POST", API + "/knowledge/search", {"query": "空压机排气温度高 冷却器积灰", "topK": 5}, token=token)),
        ("知识图谱查询", "POST /api/ai/graph/query（Neo4j 多跳关系查询）", 5, 60,
         lambda: request("POST", API + "/ai/graph/query", {"question": "1号空压机排气温度高是什么原因？", "deviceId": 1}, token=token)),
        ("AI 抽取式问答全链路", "POST :8000/ai/ask（force_extractive，跳过 LLM）", 3, 12,
         lambda: request("POST", AI + "/ai/ask", {"question": "1号空压机排气温度高是什么原因？", "device_id": 1, "force_extractive": True}, timeout=180)),
    ]
    # 开题指标专项：≥50 并发节点访问读接口
    scenarios.extend([
        ("50 并发看板汇总", "50 并发节点同时读取 GET /api/dashboard/summary", 50, 500,
         lambda: request("GET", API + "/dashboard/summary", token=token)),
        ("50 并发设备分页", "50 并发节点同时读取 GET /api/devices", 50, 500,
         lambda: request("GET", API + "/devices?page=1&size=10", token=token)),
        ("50 并发工单查询", "50 并发节点同时读取 GET /api/work-orders", 50, 500,
         lambda: request("GET", API + "/work-orders?page=1&size=10", token=token)),
    ])
    for name, desc, conc, total, fn in scenarios:
        results.append(run_scenario(name, desc, conc, total, fn))

    # 开题指标专项：移动端故障上报并发写入（目标写入延迟 ≤ 1s，测试后清理测试工单）
    opr_token = login("operator")
    created_nos = []
    write_lat = []

    def mobile_write(i):
        body = {"deviceId": 6, "title": f"移动端并发写入压测-{i}", "description": "压测自动创建，测后清理",
                "faultType": "异响漏油", "urgency": "中"}
        ms, ok = request("POST", API + "/work-orders", body, token=opr_token, timeout=60)
        return ms, ok

    print("\n移动端并发故障上报写入（50 并发，目标 ≤1000ms）：")
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=50) as ex:
        for ms, ok in ex.map(mobile_write, range(50)):
            write_lat.append((ms, ok))
    wall_w = time.perf_counter() - t0
    w_ms = sorted(m for m, _ in write_lat)
    w_err = sum(1 for _, ok in write_lat if not ok)
    within_1s = sum(1 for m in w_ms if m <= 1000.0)
    # 统计本次创建的压测工单号（唯一性校验）
    import pymysql
    conn = pymysql.connect(host="127.0.0.1", port=int(os.getenv("DB_PORT", "3307")), user="root",
                           password=os.getenv("DB_PASSWORD", ""), database="ai_ops", charset="utf8mb4", autocommit=True)
    with conn.cursor() as cur:
        cur.execute("SELECT id, order_no FROM work_order WHERE title LIKE '移动端并发写入压测-%%'")
        rows = cur.fetchall()
        ids = [r[0] for r in rows]
        nos = [r[1] for r in rows]
        if ids:
            ph = ",".join(["%s"] * len(ids))
            cur.execute(f"DELETE FROM work_order_log WHERE order_id IN ({ph})", ids)
            cur.execute(f"DELETE FROM work_order WHERE id IN ({ph})", ids)
    conn.close()
    unique_ok = len(nos) == len(set(nos)) == 50
    w_res = {
        "name": "移动端并发故障上报写入", "concurrency": 50, "requests": 50, "errors": w_err,
        "wallSeconds": round(wall_w, 3), "avgMs": round(sum(w_ms) / len(w_ms), 1),
        "p50Ms": round(percentile(w_ms, 50), 1), "p95Ms": round(percentile(w_ms, 95), 1),
        "p99Ms": round(percentile(w_ms, 99), 1), "maxMs": round(w_ms[-1], 1),
        "within1sCount": within_1s, "within1sRate": round(within_1s * 100.0 / 50, 1),
        "uniqueOrderNoOk": unique_ok, "cleanedOrders": len(ids),
    }
    results.append(w_res)
    print(f"| 移动端并发写入 | 50 | 50 | {round(50 / wall_w, 1)} | {w_res['avgMs']} | {w_res['p50Ms']} | {w_res['p95Ms']} | {w_res['p99Ms']} | {w_res['maxMs']} | {w_err} |")
    print(f"写入 ≤1s 占比：{w_res['within1sRate']}%（{within_1s}/50），最大延迟 {w_res['maxMs']} ms；工单号唯一性 {'OK' if unique_ok else 'FAIL'}（{len(nos)}/50）；已清理测试工单 {len(ids)} 张")

    out = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tag": TAG,
        "env": {"python": platform.python_version(), "os": platform.platform(), "processor": platform.processor()},
        "scenarios": results,
    }
    out_path = ROOT / ".runtime" / (f"perf_result_{TAG}.json" if TAG else "perf_result.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已写入 {out_path}")
    total_err = sum(r["errors"] for r in results)
    print(f"合计 {sum(r['requests'] for r in results)} 次请求，错误 {total_err} 次")
    write_res = results[-1]
    write_ok = write_res.get("within1sRate", 100) >= 95.0 and write_res.get("uniqueOrderNoOk", True)
    print(f"开题性能指标核验：50 并发读错误数检查见上表；移动端并发写入 ≤1s 达标率 {write_res.get('within1sRate')}%（{'达标' if write_ok else '未达标'}）")
    return 0 if total_err == 0 and write_ok else 1


if __name__ == "__main__":
    sys.exit(main())