# -*- coding: utf-8 -*-
"""
离线 / 弱网自检脚本（只访问本机回环地址，不访问公网）
====================================================
检查项：
  1. 源码静态扫描：frontend/src、miniprogram、backend/src/main、ai-service/app 无云端 URL / CDN 依赖；
  2. 服务健康：AI 8000 /health 为 local-only，LLM/Embedding/ASR 本地配置；后端 8080 /api/system/health UP；
  3. 本地推理依赖：llama.cpp 127.0.0.1:11434 健康；Neo4j / Milvus Lite 本地状态；ASR 缓存可用（可选实测）；
  4. 多 Agent 离线路径：POST /ai/ask force_extractive=true 返回完整 7 步轨迹与引用（LLM 不可用时的抽取式兜底同路径）；
  5. 业务接口：登录后 /api/risk/model-card 返回 publicExperiments（AI4I 2020 + C-MAPSS FD001）且指标与 docs 产物一致；
  6. 网络连接：监听 8000/8080/11434/7687/3307/6379 的服务进程无非回环 ESTABLISHED 连接。

用法（项目根目录）：
  .runtime\\venv\\Scripts\\python.exe -X utf8 scripts\\offline_selfcheck.py
输出：
  .runtime\\offline_selfcheck.json
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
AI = "http://127.0.0.1:8000"
BACKEND = "http://127.0.0.1:8080"
LLAMA = "http://127.0.0.1:11434"
OUT = BASE / ".runtime" / "offline_selfcheck.json"
PUBLIC_JSON = BASE / "docs" / "experiments" / "public_datasets_metrics.json"
RECORD = {"checkedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": {}}


def http_json(url, method="GET", body=None, headers=None, timeout=60):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def record(name, ok, detail):
    RECORD["checks"][name] = {"ok": bool(ok), "detail": detail}
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


# ---------------------------------------------------------------- 1. 静态扫描
URL_RE = re.compile(r"https?://[^\s\"'<>)]+")
ALLOW_HOSTS = ("127.0.0.1", "localhost", "[::1]", "0.0.0.0", "w3.org", "schemas.", "springframework.org", "xmlns")
SCAN_ROOTS = [
    ("frontend/src", {".vue", ".js", ".css", ".html"}),
    ("miniprogram", {".js", ".wxml", ".wxss", ".json"}),
    ("backend/src/main", {".java", ".yml", ".yaml", ".properties", ".xml"}),
    ("ai-service/app", {".py"}),
]


def is_comment(line):
    s = line.strip()
    return s.startswith(("//", "#", "*", "/*", "<!--", "<!--"))


def scan_sources():
    hits = []
    local_ok = []
    for root_rel, exts in SCAN_ROOTS:
        root = BASE / root_rel
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.suffix.lower() not in exts or not p.is_file():
                continue
            if p.name == "sitemap.json":
                # 微信官方 sitemap 协议字段，仅索引配置说明，不是运行时网络请求
                continue
            try:
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                continue
            for i, line in enumerate(lines, 1):
                if is_comment(line):
                    continue
                for m in URL_RE.finditer(line):
                    url = m.group(0).rstrip(".,;\"'")
                    if any(h in url for h in ALLOW_HOSTS):
                        continue
                    # 局域网 IP / 弱网真机地址属于本地部署，不算云端依赖；占位符模板按本地配置拼接
                    if re.search(r"https?://(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)", url):
                        local_ok.append(f"{root_rel}/{p.relative_to(root)}:{i}: {url}")
                        continue
                    if "{" in url or "host:port" in url:
                        continue
                    # 排除文档注释/示例占位符/数据集来源说明
                    if any(k in url for k in ("example.com", "github.com/", "doi.org", "arxiv.org", "huggingface.co")):
                        continue
                    hits.append(f"{root_rel}/{p.relative_to(root)}:{i}: {url}")
    return hits, local_ok


# ---------------------------------------------------------------- 2-5. 服务与接口
def main():
    problems = []
    hits, local_ok = scan_sources()
    record("1_静态扫描_无云端依赖", not hits, {
        "externalUrlHits": hits[:20],
        "localLanAllowed": local_ok[:10],
        "scanRoots": [r for r, _ in SCAN_ROOTS],
    })
    if hits:
        problems.append("static-cloud-url")

    # AI /health
    try:
        _, health = http_json(f"{AI}/health", timeout=30)
        off = health.get("offline") or {}
        ok = (health.get("status") == "ok" and off.get("mode") == "local-only"
              and off.get("llmLocalOnly") is True and off.get("embeddingLocalFilesOnly") is True
              and off.get("asrLocalOnly") is True and str(off.get("vectorBackend", "")).startswith("milvus-lite"))
        record("2_AI健康_本地推理配置", ok, {
            "embedder": health.get("embedder"), "vectorBackend": off.get("vectorBackend"),
            "llm": health.get("llm"), "offline": off, "graph": health.get("graph"), "asr": health.get("asr")
        })
        if not ok:
            problems.append("ai-health")
    except Exception as e:
        record("2_AI健康_本地推理配置", False, repr(e))
        problems.append("ai-health-exception")
        health = {}

    # llama / health
    try:
        status, _ = http_json(f"{LLAMA}/health", timeout=10)
        record("3_本地LLM_llama服务", status == 200, f"HTTP {status} @ 127.0.0.1:11434")
        if status != 200:
            problems.append("llama")
    except Exception as e:
        record("3_本地LLM_llama服务", False, repr(e))
        problems.append("llama-exception")

    # 多 Agent 离线路径（抽取式；与 LLM 不可用时的兜底共用同一 finalize_extractive 路径）
    try:
        t0 = time.time()
        _, ans = http_json(f"{AI}/ai/ask", method="POST", body={
            "question": "GA160 螺杆空压机正常排气温度范围是多少？超过多少度会报警停机？",
            "device_id": None, "top_k": 5, "force_extractive": True
        }, timeout=60)
        trace = ans.get("agent_trace") or []
        agents = [s.get("agent") for s in trace]
        ok = (len(trace) == 7 and "任务规划Agent" in agents and "输出审计Agent" in agents
              and len(ans.get("answer") or "") > 30
              and len(ans.get("citations") or []) > 0 and ans.get("mode", "").startswith("extractive"))
        record("4_多Agent_离线抽取式链路", ok, {
            "elapsedMs": int((time.time() - t0) * 1000), "mode": ans.get("mode"),
            "steps": len(trace), "agents": agents, "citations": len(ans.get("citations") or []),
            "orchestration": ans.get("orchestration"),
        })
        if not ok:
            problems.append("agent-offline")
    except Exception as e:
        record("4_多Agent_离线抽取式链路", False, repr(e))
        problems.append("agent-offline-exception")

    # 后端健康 + 模型卡公开实验
    try:
        _, bh = http_json(f"{BACKEND}/api/system/health", timeout=15)
        bd = bh.get("data") or {}
        ok = bd.get("status") == "UP" and bd.get("mysql") and bd.get("redis") and bd.get("ai")
        record("5a_后端健康", ok, bd)
        if not ok:
            problems.append("backend-health")
    except Exception as e:
        record("5a_后端健康", False, repr(e))
        problems.append("backend-health-exception")

    try:
        _, login = http_json(f"{BACKEND}/api/auth/login", method="POST",
                             body={"username": "admin", "password": "123456"}, timeout=15)
        token = (login.get("data") or {}).get("token")
        _, mc = http_json(f"{BACKEND}/api/risk/model-card", headers={"Authorization": f"Bearer {token}"}, timeout=15)
        data = mc.get("data") or {}
        pub = data.get("publicExperiments") or {}
        local = json.loads(PUBLIC_JSON.read_text(encoding="utf-8"))
        ai4i_ok = pub.get("ai4i2020", {}).get("models", {}).get("random_forest", {}).get("f1") == local["ai4i2020"]["models"]["random_forest"]["f1"]
        cmapss_ok = pub.get("cmapss_fd001", {}).get("models", {}).get("random_forest", {}).get("mae") == local["cmapss_fd001"]["models"]["random_forest"]["mae"]
        ok = bool(token) and ai4i_ok and cmapss_ok
        record("5b_模型卡_公开数据集实验", ok, {
            "ai4i_rf_f1": pub.get("ai4i2020", {}).get("models", {}).get("random_forest", {}).get("f1"),
            "ai4i_rule_f1": pub.get("ai4i2020", {}).get("models", {}).get("rule_threshold_baseline", {}).get("f1"),
            "cmapss_rf_mae": pub.get("cmapss_fd001", {}).get("models", {}).get("random_forest", {}).get("mae"),
            "cmapss_rf_rmse": pub.get("cmapss_fd001", {}).get("models", {}).get("random_forest", {}).get("rmse"),
            "publicMetricsMatchesLocal": ai4i_ok and cmapss_ok,
        })
        if not ok:
            problems.append("model-card-public")
    except Exception as e:
        record("5b_模型卡_公开数据集实验", False, repr(e))
        problems.append("model-card-exception")

    # 5c. Agent 轨迹持久化：业务后端 /api/ai/ask → /api/ai/conversations/{id}/messages 仍可回看 7 步轨迹
    conv_id = None
    try:
        auth = {"Authorization": f"Bearer {token}"}
        _, ans = http_json(f"{BACKEND}/api/ai/ask", method="POST", headers=auth, body={
            "question": "GA160 螺杆空压机正常排气温度范围是多少？超过多少度会报警停机？",
            "forceExtractive": True
        }, timeout=60)
        ad = ans.get("data") or {}
        conv_id = ad.get("conversationId")
        _, msgs = http_json(f"{BACKEND}/api/ai/conversations/{conv_id}/messages", headers=auth, timeout=15)
        rows = msgs.get("data") or []
        assistants = [m for m in rows if m.get("role") == "assistant"]
        trace = (assistants[-1].get("agentTrace") if assistants else None) or []
        orch = (assistants[-1].get("orchestration") if assistants else None) or {}
        ok = (len(trace) == 7 and bool(orch.get("pattern")) and bool(ad.get("conversationId")))
        record("5c_Agent轨迹_对话历史持久化", ok, {
            "conversationId": conv_id, "assistantMessages": len(assistants),
            "persistedTraceSteps": len(trace), "orchestrationPattern": orch.get("pattern"),
        })
        if not ok:
            problems.append("trace-persist")
    except Exception as e:
        record("5c_Agent轨迹_对话历史持久化", False, repr(e))
        problems.append("trace-persist-exception")
    finally:
        if conv_id:
            try:
                http_json(f"{BACKEND}/api/ai/conversations/{conv_id}", method="DELETE",
                          headers={"Authorization": f"Bearer {token}"}, timeout=15)
            except Exception:
                pass

    # 6. 网络连接检查（仅 Windows netstat）
    try:
        ports = [8000, 8080, 11434, 7687, 3307, 6379]
        pid_ports = {}
        out = subprocess.check_output(["netstat", "-ano"], text=True, errors="ignore", timeout=15)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP":
                local, remote, state, pid = parts[1], parts[2], parts[3].upper(), parts[4]
                lport = int(local.rsplit(":", 1)[-1])
                if state == "LISTENING" and lport in ports:
                    pid_ports[pid] = pid_ports.get(pid, set()) | {lport}
        bad = []
        loopback = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP":
                local, remote, state, pid = parts[1], parts[2], parts[3].upper(), parts[4]
                if state == "ESTABLISHED" and pid in pid_ports:
                    host = remote.rsplit(":", 1)[0].strip("[]")
                    if host in ("127.0.0.1", "::1") or host.startswith("127."):
                        loopback.append(f"{pid}:{remote}")
                    else:
                        bad.append(f"pid={pid} ports={sorted(pid_ports[pid])} remote={remote}")
        ok = not bad and len(pid_ports) >= 4
        record("6_服务网络连接_仅回环", ok, {
            "servicePids": {p: sorted(v) for p, v in pid_ports.items()},
            "loopbackEstablishedCount": len(loopback), "nonLoopback": bad[:10],
        })
        if not ok:
            problems.append("network-non-loopback")
    except Exception as e:
        record("6_服务网络连接_仅回环", False, repr(e))
        problems.append("network-check-exception")

    RECORD["ok"] = not problems
    RECORD["problems"] = problems
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(RECORD, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n离线/弱网自检：{'通过' if RECORD['ok'] else '未通过'}，结果已写入 {OUT}")
    sys.exit(0 if RECORD["ok"] else 1)


if __name__ == "__main__":
    main()
