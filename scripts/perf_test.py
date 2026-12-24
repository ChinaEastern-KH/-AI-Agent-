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
        ("预警规则评估（幂等写事务）", "POST /api/alerts/evaluate（15 规则 × 当前全量设备 + 去重防风暴）", 2, 20,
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
    for name, desc, conc, total, fn in scenarios:
        results.append(run_scenario(name, desc, conc, total, fn))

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
    return 0 if total_err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())