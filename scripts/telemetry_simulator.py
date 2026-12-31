# -*- coding: utf-8 -*-
r"""
设备遥测模拟器（P0 遥测时序数据接入演示 / 压测准备）。

功能：
1) 登录后端，读取目标设备当前快照指标（device_metric）；
2) 按 normal / degrade / spike 三种场景生成一段带时间间隔的遥测序列，
   逐点 POST /api/telemetry/ingest 写入 device_telemetry 并同步最新快照；
3) 可选 --evaluate 立即触发一次风险预测扫描，并打印设备风险分变化（特别可看到「劣化趋势」因子生效）。

用法（PowerShell，项目根目录）：
  .\.runtime\venv\Scripts\python.exe scripts\telemetry_simulator.py --device-id 1 --scenario degrade --ticks 12
  .\.runtime\venv\Scripts\python.exe scripts\telemetry_simulator.py --device-id 1 --scenario normal --ticks 6
  .\.runtime\venv\Scripts\python.exe scripts\telemetry_simulator.py --device-id 3 --scenario degrade --ticks 12 --evaluate

参数：
  --base            后端地址，默认 http://127.0.0.1:8080
  --username        登录账号，默认 admin；--password 默认 123456
  --device-id       目标设备ID，默认 1（1号空压机）
  --scenario        normal=正常运行小幅波动；degrade=逐渐劣化；spike=后段突变
  --ticks           生成多少个时间点，默认 12
  --step-seconds    相邻点时间间隔（秒），默认 300（模拟过去 55 分钟数据）
  --interval        每个点之间真实等待秒数，默认 0.05（快速演示）；持续模拟可设为 30/60
  --metric          只模拟指定指标键（可重复传入），默认模拟设备全部快照指标；设备没有指标时默认 vibration
  --evaluate        写入完成后触发一次 POST /api/risk/evaluate
  --tenant-code     登录租户编码，默认 default
"""
import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

DEFAULT_METRICS = {
    "vibration": ("振动烈度", "mm/s", 4.2),
    "temperature": ("排气温度", "℃", 82.0),
    "pressure": ("出口压力", "MPa", 0.72),
    "current": ("电流", "A", 35.0),
    "oil_pressure": ("油压", "MPa", 0.42),
}


def call(base, method, path, token=None, body=None, timeout=60):
    url = base.rstrip("/") + "/api" + urllib.parse.quote(path, safe="/?=&,")
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            j = json.loads(resp.read().decode("utf-8"))
            return j.get("code"), j.get("message"), j.get("data")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            j = json.loads(raw.decode("utf-8"))
            return j.get("code"), j.get("message"), j.get("data")
        except Exception:
            return e.code, raw.decode("utf-8", "ignore")[:200], None


def login(base, username, password, tenant_code):
    code, msg, data = call(base, "POST", "/auth/login", None,
                           {"username": username, "password": password, "tenantCode": tenant_code})
    if code != 200 or not data:
        raise SystemExit(f"登录失败：{msg}")
    return data["token"]


def risk_of(base, token, device_id):
    code, msg, data = call(base, "GET", "/risk/overview", token)
    if code != 200 or not data:
        return None
    for d in data.get("devices", []):
        if d.get("deviceId") == device_id:
            return d
    return None


def main():
    ap = argparse.ArgumentParser(description="设备遥测模拟器（写入 device_telemetry 时序数据）")
    ap.add_argument("--base", default="http://127.0.0.1:8080")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="123456")
    ap.add_argument("--tenant-code", default="default")
    ap.add_argument("--device-id", type=int, default=1)
    ap.add_argument("--scenario", choices=["normal", "degrade", "spike"], default="degrade")
    ap.add_argument("--ticks", type=int, default=12)
    ap.add_argument("--step-seconds", type=int, default=300)
    ap.add_argument("--interval", type=float, default=0.05)
    ap.add_argument("--metric", action="append", default=[])
    ap.add_argument("--evaluate", action="store_true")
    args = ap.parse_args()
    if args.ticks < 2:
        raise SystemExit("--ticks 至少为 2（趋势因子需要至少两个读数）")
    if args.ticks > 300:
        raise SystemExit("--ticks 不超过 300")

    token = login(args.base, args.username, args.password, args.tenant_code)
    code, msg, detail = call(args.base, "GET", f"/devices/{args.device_id}", token)
    if code != 200 or not detail:
        raise SystemExit(f"读取设备失败：{msg}")
    dev = detail["device"]
    metrics = {}
    for m in detail.get("metrics", []):
        # 只取最新快照（device_metric 每指标一条；若历史库有多条取最后一个）
        metrics[m["metricKey"]] = m
    if args.metric:
        wanted = args.metric
        for k in wanted:
            if k not in metrics:
                name, unit, base_val = DEFAULT_METRICS.get(k, (k, "", 1.0))
                metrics[k] = {"metricKey": k, "metricName": name, "unit": unit, "metricValue": base_val}
        metrics = {k: v for k, v in metrics.items() if k in wanted}
    if not metrics:
        k = "vibration"
        metrics[k] = {"metricKey": k, "metricName": "振动烈度", "unit": "mm/s", "metricValue": 4.2}

    before = risk_of(args.base, token, args.device_id)
    print(f"设备：{dev['name']}（ID={args.device_id}） 场景={args.scenario} 时间点={args.ticks} 指标={list(metrics.keys())}")
    print(f"模拟前风险分：{before['riskScore'] if before else '-'}（{before['riskLevel'] if before else '未监控'}）")

    now = datetime.now().replace(microsecond=0)
    ok_points = 0
    for tick in range(args.ticks):
        ratio = tick / max(1, args.ticks - 1)
        at = now - timedelta(seconds=(args.ticks - 1 - tick) * args.step_seconds)
        for key, m in metrics.items():
            base_val = float(m.get("metricValue") or 0)
            if base_val <= 0:
                base_val = DEFAULT_METRICS.get(key, (key, "", 1.0))[2]
            if args.scenario == "normal":
                factor = 1 + 0.02 * math.sin(tick * 1.3)
            elif args.scenario == "degrade":
                factor = 0.85 + 0.60 * ratio  # 0.85 → 1.45 线性劣化
            else:  # spike
                factor = (0.95 + 0.02 * math.sin(tick)) if ratio < 0.75 else 1.65
            value = round(max(0.01, base_val * factor), 2)
            code, msg, data = call(args.base, "POST", "/telemetry/ingest", token, {
                "deviceId": args.device_id,
                "metricKey": key,
                "metricName": m.get("metricName") or key,
                "metricValue": value,
                "unit": m.get("unit"),
                "source": "simulator",
                "collectedAt": at.strftime("%Y-%m-%d %H:%M:%S"),
            })
            if code == 200:
                ok_points += 1
            else:
                print(f"  写入失败 {key}@{at}: {msg}")
        print(f"  tick {tick + 1}/{args.ticks} {at.strftime('%H:%M:%S')} 完成")
        if args.interval > 0 and tick < args.ticks - 1:
            time.sleep(args.interval)

    print(f"写入遥测点：{ok_points} 个")
    if args.evaluate:
        code, msg, ev = call(args.base, "POST", "/risk/evaluate", token)
        if code == 200:
            after = risk_of(args.base, token, args.device_id)
            trend = next((f for f in (after or {}).get("factors", []) if f.get("code") == "trend"), None)
            print(f"风险扫描：{ev.get('highRisk', 0)} 高风险 / {ev.get('critical', 0)} 紧急，新建提醒 {ev.get('created', 0)} 条")
            if after:
                print(f"模拟后风险分：{after['riskScore']}（{after['riskLevel']}）；趋势因子：{trend}")
        else:
            print(f"风险扫描失败：{msg}")
    code, msg, series = call(args.base, "GET", f"/devices/{args.device_id}/telemetry?hours=24", token)
    if code == 200 and series:
        print(f"近24h时序：" + "，".join(f"{s['metricName']} {s['count']}点 最新{s['latest']}{s.get('unit') or ''}" for s in series.get("series", [])))


if __name__ == "__main__":
    main()
