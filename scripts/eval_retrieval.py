# -*- coding: utf-8 -*-
"""
AI 检索与问答效果评测脚本
========================
用法（先确保 AI 服务 :8000 已启动）：
  python -X utf8 scripts/eval_retrieval.py retrieval
      对 .runtime/eval_questions.json 中 18 道可答题，分别以 vector / hybrid / hybrid_graph
      三种检索模式调用 POST /ai/kb/search（top_k=5），计算文档级 Hit@1/3/5、Recall@5、MRR@5，
      结果写入 .runtime/eval_retrieval.json。
  python -X utf8 scripts/eval_retrieval.py gen --label tuned3b [--force-extractive] [--ids E01,E03]
      调用 POST /ai/ask 生成回答，结果写入 .runtime/eval_gen_<label>.json
      （运行配置已全面本地化：/ai/ask 默认走本机 llama.cpp 或 OpenVINO；deepseek 仅为历史对比基线，不再调用。
       抽取式：加 --force-extractive；微调 llama：--label tuned3b；OpenVINO：--label ov3b；原版 3B：--label llama3b）
  python -X utf8 scripts/eval_retrieval.py report
      读取上述 JSON 打印汇总表（检索指标 + 生成客观指标）。
依赖：requests（标准库之外仅此一项）。
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
RUNTIME = BASE_DIR / ".runtime"
QBANK = RUNTIME / "eval_questions.json"
AI = "http://127.0.0.1:8000"
MODES = ["vector", "hybrid", "hybrid_graph"]
MODE_LABEL = {"vector": "纯向量", "hybrid": "混合检索(向量+关键词)", "hybrid_graph": "混合+知识图谱加权"}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def load_questions():
    return json.loads(QBANK.read_text(encoding="utf-8"))["questions"]


def doc_ranking(results):
    """把切片级结果按文档聚合成文档排序（首次出现名次即文档名次）。"""
    seen, ranked = set(), []
    for r in results:
        t = r.get("title")
        if t and t not in seen:
            seen.add(t)
            ranked.append(t)
    return ranked


def eval_one(question, mode, top_k=5):
    r = requests.post(f"{AI}/ai/kb/search", json={"query": question, "top_k": top_k, "mode": mode}, timeout=120)
    r.raise_for_status()
    data = r.json()
    ranked = doc_ranking(data.get("results", []))
    return data, ranked


def cmd_retrieval2(args):
    """按 docId 聚合文档排序并计算指标（title 仅用于展示）。"""
    qs = [q for q in load_questions() if q.get("goldDocIds")]
    out = {"generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "topK": 5, "modes": MODES, "items": {}, "summary": {}}
    for mode in MODES:
        rows = []
        hit1 = hit3 = hit5 = 0
        recall_sum = mrr_sum = 0.0
        for q in qs:
            data, _ = eval_one(q["question"], mode)
            seen, doc_order, title_of = set(), [], {}
            for r in data.get("results", []):
                did = r.get("docId")
                if did is not None and did not in seen:
                    seen.add(did)
                    doc_order.append(did)
                    title_of[did] = r.get("title")
            gold = q["goldDocIds"]
            first_rank = None
            for i, did in enumerate(doc_order, 1):
                if did in gold:
                    first_rank = i
                    break
            found = [d for d in gold if d in doc_order[:5]]
            recall5 = len(found) / len(gold)
            mrr = (1.0 / first_rank) if first_rank else 0.0
            if first_rank == 1:
                hit1 += 1
            if first_rank and first_rank <= 3:
                hit3 += 1
            if first_rank and first_rank <= 5:
                hit5 += 1
            recall_sum += recall5
            mrr_sum += mrr
            rows.append({
                "id": q["id"], "category": q["category"], "question": q["question"],
                "goldDocIds": gold, "rankedDocIds": doc_order,
                "rankedTitles": [title_of.get(d, str(d)) for d in doc_order],
                "firstGoldRank": first_rank, "recall5": round(recall5, 4), "mrr": round(mrr, 4),
                "durationMs": data.get("durationMs"),
                "graphBoostTitles": data.get("graphBoostTitles", []),
            })
            print(f"[{mode}] {q['id']} firstGoldRank={first_rank} ranked={doc_order} {data.get('durationMs')}ms")
        n = len(qs)
        out["items"][mode] = rows
        out["summary"][mode] = {
            "n": n, "hit1": hit1, "hit3": hit3, "hit5": hit5,
            "hit1Rate": round(hit1 / n, 4), "hit3Rate": round(hit3 / n, 4), "hit5Rate": round(hit5 / n, 4),
            "recall5": round(recall_sum / n, 4), "mrr5": round(mrr_sum / n, 4),
            "avgDurationMs": round(statistics.mean([r["durationMs"] for r in rows]), 1),
        }
    (RUNTIME / "eval_retrieval.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n== 检索评测汇总（top_k=5，18 题） ==")
    print("mode | Hit@1 | Hit@3 | Hit@5 | Recall@5 | MRR@5 | avgMs")
    for m in MODES:
        s = out["summary"][m]
        print(f"{m} | {s['hit1Rate']:.1%} | {s['hit3Rate']:.1%} | {s['hit5Rate']:.1%} | {s['recall5']:.3f} | {s['mrr5']:.3f} | {s['avgDurationMs']}")


def cmd_gen(args):
    qs = load_questions()
    if args.ids:
        want = set(x.strip() for x in args.ids.split(","))
        qs = [q for q in qs if q["id"] in want]
    rows = []
    for q in qs:
        body = {"question": q["question"], "top_k": 5, "force_extractive": bool(args.force_extractive)}
        t0 = time.perf_counter()
        try:
            r = requests.post(f"{AI}/ai/ask", json=body, timeout=420)  # 与后端 AI_TIMEOUT_MS 对齐；反思双次生成最坏可超 240s
            r.raise_for_status()
            d = r.json()
            elapsed = int((time.perf_counter() - t0) * 1000)
            ans = d.get("answer") or ""
            cit = d.get("citations") or []
            gold = q.get("goldDocIds") or []
            cited_docs = []
            for c in cit:
                if isinstance(c, dict):
                    t = c.get("title") or c.get("docTitle")
                    if t and t not in cited_docs:
                        cited_docs.append(t)
            row = {
                "id": q["id"], "category": q["category"], "question": q["question"],
                "goldDocIds": gold, "answer": ans, "answerChars": len(ans),
                "citations": cit, "citationCount": len(cit), "citedDocs": cited_docs,
                "mode": d.get("mode"), "route": d.get("route"), "durationMs": d.get("duration_ms"),
                "elapsedMs": elapsed, "graphFacts": len(d.get("graph_facts") or []),
                "hasGraphFactsInAnswer": ("图谱" in ans) or ("故障关联" in ans) or ("知识图谱" in ans),
                "error": None,
            }
        except Exception as e:
            row = {"id": q["id"], "category": q["category"], "question": q["question"], "goldDocIds": q.get("goldDocIds") or [],
                   "answer": "", "answerChars": 0, "citations": [], "citationCount": 0, "citedDocs": [],
                   "mode": None, "route": None, "durationMs": None, "elapsedMs": None, "error": repr(e)}
        rows.append(row)
        print(f"[{args.label}] {q['id']} chars={row['answerChars']} cits={row['citationCount']} ms={row['elapsedMs']} err={row['error']}")
        time.sleep(0.5)
    out = {"label": args.label, "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
           "forceExtractive": bool(args.force_extractive),
           "llmMode": rows[0].get("mode") if rows else None, "items": rows}
    # 客观汇总：引用条数、平均字数、平均耗时
    ok = [r for r in rows if not r.get("error")]
    out["summary"] = {
        "n": len(rows), "ok": len(ok),
        "avgChars": round(statistics.mean([r["answerChars"] for r in ok]), 1) if ok else 0,
        "avgCitations": round(statistics.mean([r["citationCount"] for r in ok]), 2) if ok else 0,
        "avgElapsedMs": round(statistics.mean([r["elapsedMs"] for r in ok]), 1) if ok else 0,
        "avgDurationMs": round(statistics.mean([r["durationMs"] for r in ok if r.get("durationMs")]), 1) if ok else 0,
    }
    p = RUNTIME / f"eval_gen_{args.label}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved", p)


# 客观要点校验：每题从标准答案中抽取的关键事实 token（去除空格后做包含匹配）
FACT_TOKENS = {
    "E01": ["75", "95", "105"],
    "E02": ["回油管", "油封"],
    "E03": ["冷却器", "油位"],
    "E04": ["0.1", "SP-002"],
    "E05": ["皮带", "轴承", "润滑脂"],
    "E06": ["导轨", "铁屑", "润滑油路"],
    "E07": ["润滑", "同轴度", "轴承"],
    "E08": ["SP-005", "0.05"],
    "E09": ["托辊", "张紧"],
    "E10": ["80", "3个月"],
    "E11": ["冷却", "滤芯", "46"],
    "E12": ["比例阀", "润滑"],
    "E13": ["叶片", "地脚"],
    "E14": ["制冷剂", "蒸发器"],
    "E15": ["操作工", "维修工程师", "7.1"],
    "E16": ["定点", "定质", "定量", "定期", "定人", "46"],
    "E17": ["15", "2小时"],
    "E18": ["脉冲阀", "滤袋"],
}
BOUNDARY_REJECT = ["未记载", "未提及", "不包含", "不足以", "未覆盖", "不属于", "无法回答", "无法给出", "无法支持", "无法判断", "知识库中未", "知识库无"]
SECTIONS = ["故障原因分析", "排查步骤", "维修建议", "安全提示"]


def _norm(s):
    return (s or "").replace(" ", "").replace("\u3000", "").replace("～", "~")


def cmd_score(args):
    out = {}
    for label in ["deepseek", "extractive", "llama3b", "tuned3b", "ov3b"]:
        gp = RUNTIME / f"eval_gen_{label}.json"
        if not gp.exists():
            continue
        d = json.loads(gp.read_text(encoding="utf-8"))
        rows = []
        for it in d["items"]:
            ans = it.get("answer") or ""
            n = _norm(ans)
            toks = FACT_TOKENS.get(it["id"])
            hits = [t for t in toks if _norm(t) in n] if toks else []
            row = {
                "id": it["id"], "category": it["category"], "chars": it["answerChars"],
                "citations": it["citationCount"], "citedDocs": it.get("citedDocs", []),
                "elapsedMs": it.get("elapsedMs"), "goldCited": None, "factHit": None, "factTotal": None,
                "sectionCount": sum(1 for s in SECTIONS if s in ans),
                "boundaryRejected": any(k in ans for k in BOUNDARY_REJECT) if it["id"].startswith("B") else None,
            }
            if toks:
                row["factHit"], row["factTotal"] = len(hits), len(toks)
                row["factMiss"] = [t for t in toks if t not in hits]
            rows.append(row)
        scored = [r for r in rows if r["factTotal"]]
        out[label] = {
            "n": len(rows),
            "factTokenHit": round(sum(r["factHit"] for r in scored) / max(1, sum(r["factTotal"] for r in scored)), 4),
            "fullHitQuestions": sum(1 for r in scored if r["factHit"] == r["factTotal"]),
            "answerableQuestions": len(scored),
            "avgSectionCount": round(statistics.mean(r["sectionCount"] for r in rows), 2),
            "boundaryRejected": sum(1 for r in rows if r["boundaryRejected"]),
            "boundaryTotal": sum(1 for r in rows if r["boundaryRejected"] is not None),
            "avgElapsedMs": round(statistics.mean(r["elapsedMs"] for r in rows if r["elapsedMs"]), 1),
            "items": rows,
        }
        print(f"{label}: 要点token命中率 {out[label]['factTokenHit']:.1%}，全要点答全 {out[label]['fullHitQuestions']}/{out[label]['answerableQuestions']}，四段结构均值 {out[label]['avgSectionCount']}/4，边界题识别 {out[label]['boundaryRejected']}/{out[label]['boundaryTotal']}，平均耗时 {out[label]['avgElapsedMs']}ms")
        for r in rows:
            if r["factTotal"] is not None and r["factHit"] < r["factTotal"]:
                print(f"   miss {r['id']}: {r['factMiss']}")
    (RUNTIME / "eval_scores.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_report(args):
    rp = RUNTIME / "eval_retrieval.json"
    if rp.exists():
        d = json.loads(rp.read_text(encoding="utf-8"))
        print("== 检索评测汇总 ==")
        print("mode | Hit@1 | Hit@3 | Hit@5 | Recall@5 | MRR@5 | avgMs")
        for m in MODES:
            s = d["summary"][m]
            print(f"{MODE_LABEL[m]} | {s['hit1Rate']:.1%} | {s['hit3Rate']:.1%} | {s['hit5Rate']:.1%} | {s['recall5']:.3f} | {s['mrr5']:.3f} | {s['avgDurationMs']}")
    for label in ["deepseek", "extractive", "llama3b", "tuned3b", "ov3b"]:
        gp = RUNTIME / f"eval_gen_{label}.json"
        if gp.exists():
            d = json.loads(gp.read_text(encoding="utf-8"))
            s = d["summary"]
            print(f"\n== 生成 {label}（{d.get('llmMode')}） ==")
            print(f"题数 {s['n']} 成功 {s['ok']} | 平均字数 {s['avgChars']} | 平均引用 {s['avgCitations']} | 平均端到端 {s['avgElapsedMs']}ms | 平均服务端 {s['avgDurationMs']}ms")
            for it in d["items"]:
                print(f"  {it['id']} chars={it['answerChars']} cits={it['citationCount']} ms={it['elapsedMs']} citedDocs={it['citedDocs']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("retrieval")
    g = sub.add_parser("gen")
    g.add_argument("--label", required=True)
    g.add_argument("--force-extractive", action="store_true")
    g.add_argument("--ids", default="")
    sub.add_parser("report")
    sub.add_parser("score")
    args = ap.parse_args()
    if args.cmd == "retrieval":
        cmd_retrieval2(args)
    elif args.cmd == "gen":
        cmd_gen(args)
    elif args.cmd == "score":
        cmd_score(args)
    else:
        cmd_report(args)


if __name__ == "__main__":
    main()