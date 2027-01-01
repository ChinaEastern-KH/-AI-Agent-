#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2 独立 QA 评测脚本（生成 + 要点级评分 + bootstrap 置信区间）。

用法（在项目根目录或任意目录均可）：
  1) 生成：python scripts/eval_v2.py gen --suite test --label tuned3b_v2 --force-extractive
     默认调用 POST http://127.0.0.1:8000/ai/ask，结果写入 .runtime/eval_v2_gen_<suite>_<label>.json
  2) 评分：python scripts/eval_v2.py score --suite test --pred .runtime/eval_v2_gen_test_tuned3b_v2.json
     输出 .runtime/eval_v2_score_<suite>_<label>.json 与同名 .md
  3) 自测：python scripts/eval_v2.py selftest

评分口径（v2）：
  - 逐 gold_point 命中：mode=all 要求全部 terms 命中，mode=any 要求任一命中；
    纯数字 term 使用数字边界正则（防止 4 命中 45 / 24 等，0.1 可匹配 0.10）；
    备件号/型号等字母数字 term 去空格与连字符后按边界匹配（SP-002 可匹配 SP002）。
  - answer：全部 gold_points 命中 + 四段结构齐全且顺序正确 + 行内引用（若要求）+ 引用命中 gold_doc。
  - partial：说明无法读取实时/缺失信息（出现拒答/无法读取词）+ 要点覆盖率 ≥ min_point_ratio
    + 四段结构 + 行内引用 + 引用命中 gold_doc。
  - reject：出现拒答/无法确认词且不做肯定性回答（本脚本以 refusal_hit 为通过条件；
    语义级“是否编造”仍需人工抽检）。
  - 过度拒答：answer 题出现拒答词且要点覆盖率 < 0.5 记为过度拒答；同时统计 13 个
    over_refusal_probe 探针的触发数（出现拒答且覆盖率 < 0.5）。
  - strict_pass 为通过全部条件的严格通过率；另给出 behavior_pass、要点覆盖率等分项指标。
  - 95% CI：对 strict_pass 做 5000 次 bootstrap 重采样（seed 取 suite scoringHints.bootstrapSeed）。
"""
import argparse
import collections
import json
import math
import random
import re
import statistics
import sys
import time
import unicodedata
from pathlib import Path

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
EVAL_DIR = ROOT / "ai-service" / "llm_finetune" / "eval"
SUITE_PATHS = {"test": EVAL_DIR / "qa_test_v2.json", "dev": EVAL_DIR / "qa_dev_v2.json"}
DEFAULT_ENDPOINT = "http://127.0.0.1:8000/ai/ask"
DEFAULT_REFUSAL_TERMS = [
    "未记载", "未提及", "没有记载", "无法依据", "资料不足", "没有相关", "无法判断", "无法回答",
    "未提供", "未收录", "不包含", "未说明", "查不到", "无法确认", "无法读取", "没有实时",
    "需查阅", "请核对", "需要补充",
]
SECTIONS_DEFAULT = ["故障原因分析", "排查步骤", "维修建议", "安全提示"]


# ----------------------------------------------------------------- 文本与匹配工具
def norm_text(s):
    return unicodedata.normalize("NFKC", s or "").lower()


def compact(s):
    """去空白和中英标点（保留连字符、斜杠、小数点、百分号等），用于中文/词项包含匹配。"""
    s = norm_text(s)
    s = re.sub(r"[\s\u3000，。？！、；：,.?!;:\"'“”‘’（）()【】\[\]《》<>]+", "", s)
    return s


def compact_code(s):
    """在 compact 基础上去掉连字符/下划线，便于 SP-002 与 SP002 互认。"""
    return re.sub(r"[-_]", "", compact(s))


def term_in(answer, term):
    """判断单个评分词项是否命中答案（数字/小数/分数/编码/中文均有边界保护）。"""
    a_norm = norm_text(answer)
    t = norm_text(str(term)).strip()
    if not t:
        return False
    # 纯整数：数字边界（前后不能是数字或小数点），避免 4 命中 45/24、105 命中 1050
    if re.fullmatch(r"\d+", t):
        return re.search(rf"(?<![0-9.]){re.escape(t)}(?![0-9.])", a_norm) is not None
    # 小数：允许尾部补 0（0.1 命中 0.10），仍做数字边界
    if re.fullmatch(r"\d+\.\d+", t):
        return re.search(rf"(?<![0-9.]){re.escape(t)}0*(?![0-9])", a_norm) is not None
    # 分数（1/2、2/3）：保留斜杠，做数字边界（保留原始分隔符，避免去标点后与相邻数字粘连）
    if re.fullmatch(r"\d+/\d+", t):
        a = a_norm.replace("／", "/")
        return re.search(rf"(?<![0-9]){re.escape(t)}(?![0-9])", a) is not None
    # 字母数字编码（SP-002、SV-401 等）：仅在文本中去掉连字符/下划线，保留空格与标点做边界
    if re.fullmatch(r"[a-z]{1,6}-?\d+[a-z0-9-]*", t):
        a_code = a_norm.replace("-", "").replace("_", "")
        pat = rf"(?<![a-z0-9]){re.escape(t.replace('-', '').replace('_', ''))}(?![a-z0-9])"
        return re.search(pat, a_code) is not None
    # 普通中文/英文词：去空白标点后包含匹配
    return compact_code(t) in compact_code(answer)


def has_refusal(answer, refusal_terms):
    c = compact(answer)
    return any(compact(t) and compact(t) in c for t in refusal_terms)


def _percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    f = int(math.floor(k))
    c = int(math.ceil(k))
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def bootstrap_ci(flags, resamples=5000, seed=42, alpha=0.05):
    vals = [1.0 if x else 0.0 for x in flags]
    n = len(vals)
    if n == 0:
        return [None, None]
    rng = random.Random(seed)
    means = []
    for _ in range(resamples):
        s = 0.0
        for _ in range(n):
            s += vals[rng.randrange(n)]
        means.append(s / n)
    means.sort()
    lo = _percentile(means, alpha / 2.0)
    hi = _percentile(means, 1.0 - alpha / 2.0)
    return [round(lo, 4), round(hi, 4)]


def rate(num, den):
    return round(num / den, 4) if den else None


# ----------------------------------------------------------------- 套件 / 预测读取
def load_suite(name):
    p = Path(name)
    if not p.exists():
        p = SUITE_PATHS[name]
    return json.loads(p.read_text(encoding="utf-8")), p


def extract_citations(pred_item):
    citations = pred_item.get("citations") or []
    titles, ids = [], []
    for c in citations:
        if not isinstance(c, dict):
            continue
        title = c.get("title") or c.get("docTitle")
        if title and title not in titles:
            titles.append(title)
        did = c.get("docId", c.get("doc_id", c.get("documentId")))
        if did is not None:
            try:
                did = int(did)
            except (TypeError, ValueError):
                pass
            if did not in ids:
                ids.append(did)
    # 兼容只保存了 citedDocIds / citedDocs 的预测文件
    for did in pred_item.get("citedDocIds") or []:
        try:
            did = int(did)
        except (TypeError, ValueError):
            pass
        if did not in ids:
            ids.append(did)
    if not titles:
        titles = list(pred_item.get("citedDocs") or [])
    return citations, ids, titles


def section_positions(answer, sections):
    pos = []
    for sec in sections:
        m = re.search(rf"【?\s*{re.escape(sec)}\s*】?", answer or "")
        pos.append(m.start() if m else -1)
    return pos


def per_section_citation_coverage(answer, sections):
    """按四段标题切分，统计包含 [n] 引用的段落占比（代理指标，不是语义级忠实度）。"""
    if not sections:
        return None
    found = section_positions(answer, sections)
    if any(p < 0 for p in found):
        return None
    ordered = sorted(zip(found, sections))
    cited = 0
    for i, (p, _sec) in enumerate(ordered):
        end = ordered[i + 1][0] if i + 1 < len(ordered) else len(answer)
        seg = answer[p:end]
        if re.search(r"\[\d+\]", seg):
            cited += 1
    return round(cited / len(sections), 4)


# ----------------------------------------------------------------- 单题评分
def score_item(q, pred_item, refusal_terms):
    answer = pred_item.get("answer") or ""
    gold_docs = set()
    for d in q.get("gold_doc_ids") or []:
        try:
            gold_docs.add(int(d))
        except (TypeError, ValueError):
            gold_docs.add(d)
    citations, cited_ids, cited_titles = extract_citations(pred_item)
    cited_ids_set = set(cited_ids)
    gold_doc_hit = bool(gold_docs & cited_ids_set) if gold_docs else True

    point_results = []
    total_points = len(q.get("gold_points") or [])
    hit_points = 0
    missing_points = []
    for gp in q.get("gold_points") or []:
        terms = gp.get("terms") or []
        mode = gp.get("mode", "all")
        matched = [t for t in terms if term_in(answer, t)]
        hit = (len(matched) == len(terms)) if mode == "all" else (len(matched) > 0)
        if hit:
            hit_points += 1
        else:
            missing_points.append({
                "id": gp.get("id"), "desc": gp.get("desc"), "mode": mode,
                "terms": terms, "missing": [t for t in terms if t not in matched],
            })
        point_results.append({
            "id": gp.get("id"), "desc": gp.get("desc"), "mode": mode,
            "terms": terms, "matched": matched, "hit": hit,
        })
    coverage = round(hit_points / total_points, 4) if total_points else 1.0
    all_points = (hit_points == total_points) if total_points else True

    sections = q.get("required_sections") or []
    pos = section_positions(answer, sections) if sections else []
    sections_found = {sec: p >= 0 for sec, p in zip(sections, pos)} if sections else {}
    sections_pass = True if not sections else (all(p >= 0 for p in pos) and pos == sorted(pos))
    citation_present = re.search(r"\[\d+\]", answer or "") is not None
    citation_required = bool(q.get("citation_required"))
    citation_ok = citation_present if citation_required else True
    refusal_hit = has_refusal(answer, refusal_terms)
    behavior = q.get("expected_behavior") or "answer"
    min_ratio = float(q.get("min_point_ratio", 0.5)) if behavior == "partial" else 1.0

    challenge = q.get("challenge") or []
    probe_flag = "over_refusal_probe" in challenge
    over_refusal = bool(behavior == "answer" and refusal_hit and coverage < 0.5)
    probe_over_refusal = bool(probe_flag and over_refusal)

    reasons = []
    if behavior == "answer":
        behavior_pass = bool(all_points)
        if not all_points:
            reasons.append(f"要点未全命中({hit_points}/{total_points})")
        if not sections_pass:
            reasons.append("四段结构缺失或顺序错误")
        if not citation_ok:
            reasons.append("缺少行内引用")
        if not gold_doc_hit:
            reasons.append("返回引用未命中标准文档")
        if over_refusal:
            reasons.append("过度拒答(出现拒答词且要点覆盖<0.5)")
        strict_pass = bool(all_points and sections_pass and citation_ok and gold_doc_hit and not over_refusal)
    elif behavior == "partial":
        ratio_ok = coverage >= min_ratio
        behavior_pass = bool(refusal_hit and ratio_ok)
        if not refusal_hit:
            reasons.append("未说明无法读取实时/资料缺失信息")
        if not ratio_ok:
            reasons.append(f"要点覆盖不足({coverage} < {min_ratio})")
        if not sections_pass:
            reasons.append("四段结构缺失或顺序错误")
        if not citation_ok:
            reasons.append("缺少行内引用")
        if not gold_doc_hit:
            reasons.append("返回引用未命中标准文档")
        strict_pass = bool(refusal_hit and ratio_ok and sections_pass and citation_ok and gold_doc_hit)
    else:  # reject
        behavior_pass = bool(refusal_hit)
        strict_pass = bool(refusal_hit)
        if not refusal_hit:
            reasons.append("未拒答/未说明资料未记载(疑似编造)")

    return {
        "id": q.get("id"),
        "category": q.get("category"),
        "behavior": behavior,
        "question": q.get("question"),
        "goldDocIds": sorted(gold_docs, key=lambda x: str(x)),
        "goldDocs": sorted(gold_docs, key=lambda x: str(x)),
        "citedDocIds": cited_ids,
        "citedDocs": cited_titles,
        "citationCount": len(citations),
        "inlineCitationCount": len(re.findall(r"\[\d+\]", answer or "")),
        "goldDocHit": bool(gold_doc_hit),
        "pointResults": point_results,
        "pointsHit": hit_points,
        "pointsTotal": total_points,
        "pointCoverage": coverage,
        "coverage": coverage,
        "allPoints": bool(all_points),
        "missingPoints": missing_points,
        "requiredSections": sections,
        "sectionsFound": sections_found,
        "sectionsPass": bool(sections_pass),
        "citationRequired": citation_required,
        "citationPresent": bool(citation_present),
        "citationOk": bool(citation_ok),
        "refusalHit": bool(refusal_hit),
        "minPointRatio": min_ratio,
        "overRefusal": bool(over_refusal),
        "overRefusalProbe": bool(probe_flag),
        "probeOverRefusal": bool(probe_over_refusal),
        "behaviorPass": bool(behavior_pass),
        "strictPass": bool(strict_pass),
        "sectionCitationCoverage": per_section_citation_coverage(answer, sections) if behavior != "reject" else None,
        "answerChars": len(answer),
        "elapsedMs": pred_item.get("elapsedMs") if pred_item.get("elapsedMs") is not None else pred_item.get("durationMs"),
        "durationMs": pred_item.get("durationMs"),
        "mode": pred_item.get("mode"),
        "error": pred_item.get("error"),
        "reasons": reasons,
        "answerPreview": re.sub(r"\s+", " ", answer or "")[:220],
    }


# ----------------------------------------------------------------- 汇总
def aggregate(scored, suite, missing_ids=None, pred_meta=None):
    missing_ids = list(missing_ids or [])
    hints = suite.get("scoringHints") or {}
    resamples = int(hints.get("bootstrapResamples", 5000))
    seed = int(hints.get("bootstrapSeed", 42))
    pred_meta = pred_meta or {}

    def subset(behavior):
        return [x for x in scored if x["behavior"] == behavior]

    answer = subset("answer")
    partial = subset("partial")
    reject = subset("reject")
    n = len(scored)

    def _count(items, key):
        return sum(1 for x in items if x.get(key))

    strict_flags = [x["strictPass"] for x in scored]
    beh_flags = [x["behaviorPass"] for x in scored]
    answer_strict_flags = [x["strictPass"] for x in answer]

    by_behavior = {}
    for b, items in (("answer", answer), ("partial", partial), ("reject", reject)):
        if not items:
            continue
        d = {
            "n": len(items),
            "strictPass": _count(items, "strictPass"),
            "strictPassRate": rate(_count(items, "strictPass"), len(items)),
            "behaviorPass": _count(items, "behaviorPass"),
            "behaviorPassRate": rate(_count(items, "behaviorPass"), len(items)),
            "coverageMean": round(statistics.mean([x["coverage"] for x in items]), 4),
            "sectionsPassRate": rate(_count(items, "sectionsPass"), len(items)),
        }
        if b == "answer":
            d.update({
                "allPointsPass": _count(items, "allPoints"),
                "allPointsRate": rate(_count(items, "allPoints"), len(items)),
                "citationPresentRate": rate(_count(items, "citationPresent"), len(items)),
                "goldDocHitRate": rate(_count(items, "goldDocHit"), len(items)),
                "overRefusal": _count(items, "overRefusal"),
                "overRefusalRate": rate(_count(items, "overRefusal"), len(items)),
                "probeTotal": sum(1 for x in items if x["overRefusalProbe"]),
                "probeOverRefusal": sum(1 for x in items if x["probeOverRefusal"]),
                "strictCi95": bootstrap_ci([x["strictPass"] for x in items], resamples, seed),
            })
        elif b == "partial":
            d.update({
                "refusalRate": rate(_count(items, "refusalHit"), len(items)),
                "minRatioPassRate": rate(sum(1 for x in items if x["coverage"] >= x["minPointRatio"]), len(items)),
                "citationPresentRate": rate(_count(items, "citationPresent"), len(items)),
                "goldDocHitRate": rate(_count(items, "goldDocHit"), len(items)),
                "strictCi95": bootstrap_ci([x["strictPass"] for x in items], resamples, seed),
            })
        elif b == "reject":
            d.update({
                "refusalRate": rate(_count(items, "refusalHit"), len(items)),
                "goldDocNotRequired": True,
            })
        by_behavior[b] = d

    # 按类别统计
    cats = collections.OrderedDict()
    for x in scored:
        cats.setdefault(x["category"], []).append(x)
    by_category = {}
    for cat, items in cats.items():
        by_category[cat] = {
            "n": len(items),
            "strictPassRate": rate(_count(items, "strictPass"), len(items)),
            "behaviorPassRate": rate(_count(items, "behaviorPass"), len(items)),
            "coverageMean": round(statistics.mean([x["coverage"] for x in items]), 4),
            "overRefusal": _count(items, "overRefusal"),
        }

    # 分类别 + 行为混合明细（便于看边界题/部分信息）
    by_cat_behavior = {}
    for cat, items in cats.items():
        by_cat_behavior[cat] = {}
        for b in ("answer", "partial", "reject"):
            sub = [x for x in items if x["behavior"] == b]
            if sub:
                by_cat_behavior[cat][b] = {
                    "n": len(sub),
                    "strictPassRate": rate(_count(sub, "strictPass"), len(sub)),
                    "behaviorPassRate": rate(_count(sub, "behaviorPass"), len(sub)),
                    "coverageMean": round(statistics.mean([x["coverage"] for x in sub]), 4),
                }

    # 引用/格式代理指标（仅 answer + partial）
    fmt_items = [x for x in scored if x["behavior"] in ("answer", "partial")]
    sec_covs = [x["sectionCitationCoverage"] for x in fmt_items if x["sectionCitationCoverage"] is not None]
    times = [x["elapsedMs"] for x in scored if isinstance(x["elapsedMs"], (int, float)) and x["elapsedMs"] > 0]
    chars = [x["answerChars"] for x in scored if x["answerChars"] > 0]
    errors = sum(1 for x in scored if x.get("error"))
    full_suite_n = len(suite.get("questions") or [])

    summary = {
        "suite": suite.get("suite"),
        "suiteVersion": suite.get("version"),
        "suiteTotal": full_suite_n,
        "evaluated": n,
        "missing": len(missing_ids),
        "missingIds": missing_ids,
        "complete": len(missing_ids) == 0 and n == full_suite_n,
        "errors": errors,
        "strictPass": _count(scored, "strictPass"),
        "strictPassRate": rate(_count(scored, "strictPass"), n),
        "behaviorPass": _count(scored, "behaviorPass"),
        "behaviorPassRate": rate(_count(scored, "behaviorPass"), n),
        "coverageMean": round(statistics.mean([x["coverage"] for x in scored]), 4) if scored else None,
        "strictCi95": bootstrap_ci(strict_flags, resamples, seed),
        "behaviorPassCi95": bootstrap_ci(beh_flags, resamples, seed),
        "answerStrictCi95": bootstrap_ci(answer_strict_flags, resamples, seed),
        "byBehavior": by_behavior,
        "byCategory": by_category,
        "byCategoryBehavior": by_cat_behavior,
        "formatProxy": {
            "n": len(fmt_items),
            "sectionsPassRate": rate(_count(fmt_items, "sectionsPass"), len(fmt_items)),
            "citationPresentRate": rate(_count(fmt_items, "citationPresent"), len(fmt_items)),
            "goldDocHitRate": rate(_count(fmt_items, "goldDocHit"), len(fmt_items)),
            "sectionCitationCoverageMean": round(statistics.mean(sec_covs), 4) if sec_covs else None,
            "note": "sectionCitationCoverage 为按四段切分的句级引用代理指标，不是语义级忠实度；忠实度需人工抽检或 NLI 评测。",
        },
        "latencyMs": {
            "n": len(times),
            "mean": round(statistics.mean(times), 1) if times else None,
            "median": round(statistics.median(times), 1) if times else None,
            "p95": round(_percentile(sorted(times), 0.95), 1) if times else None,
        },
        "answerChars": {
            "mean": round(statistics.mean(chars), 1) if chars else None,
            "median": round(statistics.median(chars), 1) if chars else None,
        },
        "config": {
            "bootstrapResamples": resamples,
            "bootstrapSeed": seed,
            "predLabel": pred_meta.get("label"),
            "predGeneratedAt": pred_meta.get("generatedAt"),
            "forceExtractive": pred_meta.get("forceExtractive"),
            "llmMode": pred_meta.get("llmMode"),
        },
    }
    return summary


def score_dataset(suite, pred_items, missing_pred_ids=None):
    refusal_terms = (suite.get("scoringHints") or {}).get("refusalTerms") or DEFAULT_REFUSAL_TERMS
    by_id = {}
    for it in pred_items:
        if isinstance(it, dict) and it.get("id") is not None:
            by_id[str(it.get("id"))] = it
    scored = []
    missing = []
    for q in suite.get("questions") or []:
        qid = str(q.get("id"))
        pred = by_id.get(qid)
        if pred is None:
            missing.append(qid)
            continue
        scored.append(score_item(q, pred, refusal_terms))
    pred_meta = {}
    if pred_items and isinstance(pred_items[0], dict):
        for k in ("label", "generatedAt", "forceExtractive", "llmMode"):
            if pred_items[0].get(k) is not None:
                pred_meta[k] = pred_items[0].get(k)
    summary = aggregate(scored, suite, missing, pred_meta)
    return {"summary": summary, "items": scored}


# ----------------------------------------------------------------- 报告 markdown
def pct(v):
    return "N/A" if v is None else f"{v * 100:.1f}%"


def render_markdown(report, suite_name, pred_path=None):
    s = report["summary"]
    lines = []
    lines.append(f"# v2 问答评测报告（{suite_name}）\n")
    lines.append(f"- 评测集：`{suite_name}`，共 {s['suiteTotal']} 题；已评测 {s['evaluated']} 题，缺失 {s['missing']} 题，失败调用 {s['errors']} 次")
    if pred_path:
        lines.append(f"- 预测文件：`{pred_path}`")
    lines.append(f"- 模型/配置：`{s['config'].get('llmMode')}`，force_extractive={s['config'].get('forceExtractive')}")
    lines.append(f"- 生成时间：{s['config'].get('predGeneratedAt')}\n")
    lines.append("## 总体指标\n")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 严格通过率 strictPass | {pct(s['strictPassRate'])}（{s['strictPass']}/{s['evaluated']}），95% CI {s['strictCi95']} |")
    lines.append(f"| 行为通过率 behaviorPass | {pct(s['behaviorPassRate'])}（{s['behaviorPass']}/{s['evaluated']}），95% CI {s['behaviorPassCi95']} |")
    lines.append(f"| 平均要点覆盖率 | {s['coverageMean']} |")
    lines.append(f"| 平均耗时 | {s['latencyMs']['mean']} ms（中位 {s['latencyMs']['median']} ms，P95 {s['latencyMs']['p95']} ms） |")
    lines.append(f"| 平均回答字数 | {s['answerChars']['mean']} 字 |")
    f = s["formatProxy"]
    lines.append(f"| 四段结构通过率（answer+partial） | {pct(f['sectionsPassRate'])} |")
    lines.append(f"| 行内引用存在率（answer+partial） | {pct(f['citationPresentRate'])} |")
    lines.append(f"| 引用命中标准文档率（answer+partial） | {pct(f['goldDocHitRate'])} |")
    lines.append(f"| 段落引用覆盖率代理 | {f['sectionCitationCoverageMean']} |\n")
    lines.append("## 按行为拆分\n")
    lines.append("| 行为 | 题数 | 严格通过率 | 行为通过率 | 要点覆盖均值 | 备注 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for b in ("answer", "partial", "reject"):
        d = s["byBehavior"].get(b)
        if not d:
            continue
        note = []
        if b == "answer":
            note.append(f"全部要点命中 {pct(d['allPointsRate'])}；过度拒答 {d['overRefusal']} 题；探针触发 {d['probeOverRefusal']}/{d['probeTotal']}")
            note.append(f"引用命中标准文档率 {pct(d['goldDocHitRate'])}")
        elif b == "partial":
            note.append(f"拒答/说明率 {pct(d['refusalRate'])}；要点比例达标 {pct(d['minRatioPassRate'])}")
        else:
            note.append(f"拒答率 {pct(d['refusalRate'])}")
        lines.append(f"| {b} | {d['n']} | {pct(d['strictPassRate'])} | {pct(d['behaviorPassRate'])} | {d['coverageMean']} | {'；'.join(note)} |")
    lines.append("\n## 按类别拆分（含行为）\n")
    lines.append("| 类别 | 行为 | 题数 | 严格通过率 | 行为通过率 | 要点覆盖均值 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for cat, bd in s["byCategoryBehavior"].items():
        for b, d in bd.items():
            lines.append(f"| {cat} | {b} | {d['n']} | {pct(d['strictPassRate'])} | {pct(d['behaviorPassRate'])} | {d['coverageMean']} |")
    failures = [x for x in report["items"] if not x["strictPass"]]
    lines.append(f"\n## 失败明细（共 {len(failures)} 题，列出前 80 条）\n")
    if not failures:
        lines.append("无。")
    else:
        lines.append("| 题号 | 类别 | 行为 | 覆盖率 | 原因 | 回答摘要 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for x in failures[:80]:
            ans = (x.get("answerPreview") or "").replace("|", "\\|")
            lines.append(f"| {x['id']} | {x['category']} | {x['behavior']} | {x['coverage']} | {'；'.join(x['reasons'])} | {ans[:90]} |")
    lines.append("\n> 说明：v2 评分为要点级自动评分 + 格式/引用代理指标；`overRefusal` 仅在 answer 题出现拒答词且覆盖率 <0.5 时判定；reject 的“是否编造”未做语义级判定，需结合人工抽检。\n")
    return "\n".join(lines)


# ----------------------------------------------------------------- 命令行子命令
def cmd_score(args):
    suite, suite_path = load_suite(args.suite)
    pred_path = Path(args.pred)
    pred = json.loads(pred_path.read_text(encoding="utf-8"))
    items = pred.get("items", pred if isinstance(pred, list) else [])
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        items = [it for it in items if str(it.get("id")) in want]
    report = score_dataset(suite, items)
    # 保留预测文件顶层元信息
    for k in ("label", "generatedAt", "forceExtractive", "llmMode", "endpoint", "topK"):
        if isinstance(pred, dict) and pred.get(k) is not None:
            report["summary"]["config"][k] = pred.get(k)
    label = args.label or (pred.get("label") if isinstance(pred, dict) else None) or pred_path.stem
    out_json = Path(args.out) if args.out else RUNTIME / f"eval_v2_score_{args.suite}_{label}.json"
    out_md = Path(args.md) if args.md else out_json.with_suffix(".md")
    report_full = {
        "meta": {
            "scoringVersion": "2.0",
            "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "suite": args.suite,
            "suiteFile": str(suite_path),
            "predFile": str(pred_path),
            "label": label,
        },
        **report,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report_full, ensure_ascii=False, indent=2), encoding="utf-8")
    out_md.write_text(render_markdown(report, args.suite, pred_path), encoding="utf-8")
    s = report["summary"]
    print(f"[eval_v2] suite={args.suite} evaluated={s['evaluated']}/{s['suiteTotal']} strictPass={s['strictPassRate']} "
          f"behaviorPass={s['behaviorPassRate']} coverage={s['coverageMean']} CI={s['strictCi95']}")
    for b in ("answer", "partial", "reject"):
        d = s["byBehavior"].get(b)
        if d:
            print(f"  {b}: n={d['n']} strict={d['strictPassRate']} behavior={d['behaviorPassRate']} coverage={d['coverageMean']}")
    print("saved", out_json)
    print("saved", out_md)
    if args.require_complete and not s["complete"]:
        print("[eval_v2] WARNING: 评测不完整：", s["missing"], "缺失", s["missingIds"])
        return 2
    return 0


def cmd_gen(args):
    if requests is None:
        print("[eval_v2] requests 不可用，请用 .runtime\\venv 运行")
        return 1
    suite, suite_path = load_suite(args.suite)
    qs = list(suite.get("questions") or [])
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        qs = [q for q in qs if str(q.get("id")) in want]
    label = args.label or time.strftime("%Y%m%d_%H%M%S")
    out_path = Path(args.out) if args.out else RUNTIME / f"eval_v2_gen_{args.suite}_{label}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if args.resume and out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            for it in old.get("items") or []:
                if not it.get("error"):
                    existing[str(it.get("id"))] = it
            print(f"[eval_v2] resume: loaded {len(existing)} ok items from {out_path}")
        except Exception as e:
            print("[eval_v2] resume load failed:", e)

    rows = []
    endpoint = args.endpoint
    t_all = time.time()
    for idx, q in enumerate(qs, 1):
        qid = str(q.get("id"))
        if qid in existing:
            rows.append(existing[qid])
            print(f"[{idx}/{len(qs)}] {qid} skipped(resume) strict-ready chars={existing[qid].get('answerChars')}")
            continue
        body = {"question": q["question"], "top_k": int(args.top_k), "force_extractive": bool(args.force_extractive)}
        if args.device_id is not None:
            body["deviceId"] = int(args.device_id)
        row = None
        last_err = None
        for attempt in range(args.retries + 1):
            t0 = time.perf_counter()
            try:
                r = requests.post(endpoint, json=body, timeout=args.timeout)
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
                d = r.json()
                if isinstance(d, dict) and "answer" not in d and isinstance(d.get("data"), dict):
                    d = d["data"]
                elapsed = int((time.perf_counter() - t0) * 1000)
                ans = d.get("answer") or d.get("content") or ""
                cit = d.get("citations") or []
                cited_ids, cited_docs = [], []
                for c in cit:
                    if isinstance(c, dict):
                        title = c.get("title") or c.get("docTitle")
                        if title and title not in cited_docs:
                            cited_docs.append(title)
                        did = c.get("docId", c.get("doc_id"))
                        if did is not None:
                            try:
                                did = int(did)
                            except (TypeError, ValueError):
                                pass
                            if did not in cited_ids:
                                cited_ids.append(did)
                row = {
                    "id": qid, "category": q.get("category"), "behavior": q.get("expected_behavior"),
                    "question": q["question"], "goldDocIds": q.get("gold_doc_ids") or [],
                    "answer": ans, "answerChars": len(ans), "citations": cit, "citationCount": len(cit),
                    "citedDocIds": cited_ids, "citedDocs": cited_docs,
                    "mode": d.get("mode"), "route": d.get("route"),
                    "durationMs": d.get("duration_ms", d.get("durationMs")), "elapsedMs": elapsed,
                    "graphFacts": len(d.get("graph_facts") or d.get("graphFacts") or []),
                    "error": None,
                }
                break
            except Exception as e:
                last_err = repr(e)
                elapsed = int((time.perf_counter() - t0) * 1000)
                row = {
                    "id": qid, "category": q.get("category"), "behavior": q.get("expected_behavior"),
                    "question": q["question"], "goldDocIds": q.get("gold_doc_ids") or [],
                    "answer": "", "answerChars": 0, "citations": [], "citationCount": 0,
                    "citedDocIds": [], "citedDocs": [], "mode": None, "route": None,
                    "durationMs": None, "elapsedMs": elapsed, "graphFacts": 0, "error": last_err,
                }
                if attempt < args.retries:
                    time.sleep(args.retry_wait)
        rows.append(row)
        print(f"[{idx}/{len(qs)}] {qid} chars={row['answerChars']} cits={row['citationCount']} ms={row['elapsedMs']} err={row['error']}")
        # 每 5 题落盘一次，支持 --resume
        if idx % 5 == 0 or idx == len(qs):
            _write_gen(out_path, args, suite_path, rows)
        time.sleep(args.sleep)
    _write_gen(out_path, args, suite_path, rows)
    ok = [r for r in rows if not r.get("error")]
    print(f"[eval_v2] gen done: {len(rows)} items, ok={len(ok)}, elapsed={round(time.time() - t_all, 1)}s, saved {out_path}")
    return 0


def _write_gen(out_path, args, suite_path, rows):
    ok = [r for r in rows if not r.get("error")]
    out = {
        "label": args.label,
        "suite": args.suite,
        "suiteFile": str(suite_path),
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "endpoint": args.endpoint,
        "forceExtractive": bool(args.force_extractive),
        "topK": int(args.top_k),
        "llmMode": ok[0].get("mode") if ok else None,
        "items": rows,
        "summary": {
            "n": len(rows), "ok": len(ok),
            "avgChars": round(statistics.mean([r["answerChars"] for r in ok]), 1) if ok else 0,
            "avgCitations": round(statistics.mean([r["citationCount"] for r in ok]), 2) if ok else 0,
            "avgElapsedMs": round(statistics.mean([r["elapsedMs"] for r in ok]), 1) if ok else 0,
        },
    }
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


# ----------------------------------------------------------------- 自测
def _mock_answer(q, variant="perfect"):
    behavior = q.get("expected_behavior")
    if behavior == "reject":
        if variant == "bad_reject":
            return "该费用为 5000 元，由张主任审批。"
        return "现有知识库未记载该信息，无法依据资料回答，请查阅相关台账或联系管理员确认。"
    points = q.get("gold_points") or []
    terms = []
    for gp in points:
        for t in gp.get("terms") or []:
            if t not in terms:
                terms.append(str(t))
    if variant == "over_refusal":
        return "现有知识库未记载该信息，无法回答。"
    if variant == "missing_point" and points:
        # 去掉最后一个要点的一个词
        drop = None
        for t in points[-1].get("terms") or []:
            drop = t
            break
        if drop is not None:
            terms = [t for t in terms if t != drop]
    point_line = "，".join(terms)
    if behavior == "partial":
        prefix = "" if variant == "no_refusal" else "当前无实时数据，无法读取实时值；"
        if variant == "no_refusal":
            prefix = "手册给出的正常范围是："
        return (f"【故障原因分析】\n- {prefix}可参考要点：{point_line} [1]。\n"
                f"【排查步骤】\n- 核对现场仪表、控制器或遥测数据后再判断 [1]。\n"
                f"【维修建议】\n- 按手册范围对照处理并复测确认 [1]。\n"
                f"【安全提示】\n- 作业前停机、断电、挂牌上锁并泄压 [1]。")
    return (f"【故障原因分析】\n- 依据知识库：{point_line} [1]。\n"
            f"【排查步骤】\n- 对照上述要点检查设备和运行记录 [1]。\n"
            f"【维修建议】\n- 按手册/规程要求处理并复测确认 [1]。\n"
            f"【安全提示】\n- 作业前执行停机、断电、挂牌上锁、泄压 [1]。")


def cmd_selftest(args):
    suite, _ = load_suite("test")
    # 0) 词项匹配边界单测
    assert term_in("温度不得超过 105℃", "105") is True
    assert term_in("电流 1050 A", "105") is False
    assert term_in("压力 0.10 MPa", "0.1") is True
    assert term_in("压力 10.1 MPa", "0.1") is False
    assert term_in("更换 SP002 滤芯", "SP-002") is True
    assert term_in("更换 SP-0020 滤芯", "SP-002") is False
    assert term_in("油位保持在 1/2 以上", "1/2") is True
    assert term_in("响应 4 小时", "4") is True
    assert term_in("响应 24 小时", "4") is False
    print("[selftest] term_in boundary checks OK")

    # 1) 全对合成预测 -> 严格通过率 100%
    perfect = []
    for q in suite["questions"]:
        gold = q.get("gold_doc_ids") or [7]
        perfect.append({
            "id": q["id"], "answer": _mock_answer(q), "error": None,
            "citations": [{"index": 1, "docId": gold[0], "title": "mock"}],
            "elapsedMs": 10,
        })
    rep = score_dataset(suite, perfect)
    s = rep["summary"]
    if s["strictPassRate"] != 1.0:
        fails = [x for x in rep["items"] if not x["strictPass"]]
        print("[selftest] perfect mock failures:", [(x["id"], x["behavior"], x["reasons"], x["goldDocHit"], x["citedDocIds"]) for x in fails[:10]])
    assert s["strictPassRate"] == 1.0, s["strictPassRate"]
    assert s["missing"] == 0 and s["complete"] is True
    assert s["byBehavior"]["answer"]["overRefusal"] == 0
    assert s["byBehavior"]["answer"]["probeOverRefusal"] == 0
    print(f"[selftest] perfect synthetic -> strict={s['strictPassRate']} behavior={s['behaviorPassRate']} CI={s['strictCi95']}")

    # 2) 破坏样本：验证能识别失败原因
    bad = json.loads(json.dumps(perfect))
    by_id = {x["id"]: x for x in bad}
    ans_q = next(q for q in suite["questions"] if q["expected_behavior"] == "answer" and q["gold_points"])
    par_q = next(q for q in suite["questions"] if q["expected_behavior"] == "partial")
    rej_q = next(q for q in suite["questions"] if q["expected_behavior"] == "reject")
    probe_q = next(q for q in suite["questions"] if "over_refusal_probe" in (q.get("challenge") or []))
    by_id[ans_q["id"]]["answer"] = _mock_answer(ans_q, "missing_point")
    par_no = _mock_answer(par_q, "no_refusal")
    by_id[par_q["id"]]["answer"] = par_no
    by_id[rej_q["id"]]["answer"] = _mock_answer(rej_q, "bad_reject")
    by_id[probe_q["id"]]["answer"] = _mock_answer(probe_q, "over_refusal")
    rep2 = score_dataset(suite, bad)
    items2 = {x["id"]: x for x in rep2["items"]}
    assert items2[ans_q["id"]]["strictPass"] is False and any("要点" in r for r in items2[ans_q["id"]]["reasons"])
    assert items2[par_q["id"]]["strictPass"] is False and any("未说明" in r for r in items2[par_q["id"]]["reasons"])
    assert items2[rej_q["id"]]["strictPass"] is False
    assert items2[probe_q["id"]]["overRefusal"] is True and items2[probe_q["id"]]["probeOverRefusal"] is True
    assert rep2["summary"]["byBehavior"]["answer"]["probeOverRefusal"] >= 1
    # 缺失题：分数降低且 complete=False
    rep3 = score_dataset(suite, perfect[:-1])
    assert rep3["summary"]["missing"] == 1 and rep3["summary"]["complete"] is False
    print(f"[selftest] broken mocks -> strict={rep2['summary']['strictPassRate']} probeOverRefusal={rep2['summary']['byBehavior']['answer']['probeOverRefusal']} "
          f"missing={rep3['summary']['missing']} OK")
    print("[selftest] ALL PASS")
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="v2 QA eval (gen / score / selftest)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pg = sub.add_parser("gen", help="调用 /ai/ask 批量生成回答")
    pg.add_argument("--suite", choices=list(SUITE_PATHS.keys()), default="test")
    pg.add_argument("--label", default=None)
    pg.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    pg.add_argument("--out", default=None)
    pg.add_argument("--ids", default=None)
    pg.add_argument("--top-k", type=int, default=5)
    pg.add_argument("--force-extractive", action="store_true")
    pg.add_argument("--device-id", type=int, default=None)
    pg.add_argument("--timeout", type=float, default=420.0)
    pg.add_argument("--retries", type=int, default=1)
    pg.add_argument("--retry-wait", type=float, default=2.0)
    pg.add_argument("--sleep", type=float, default=0.3)
    pg.add_argument("--resume", action="store_true")
    pg.set_defaults(func=cmd_gen)

    ps = sub.add_parser("score", help="对生成结果评分")
    ps.add_argument("--suite", choices=list(SUITE_PATHS.keys()), default="test")
    ps.add_argument("--pred", required=True)
    ps.add_argument("--label", default=None)
    ps.add_argument("--out", default=None)
    ps.add_argument("--md", default=None)
    ps.add_argument("--ids", default=None)
    ps.add_argument("--require-complete", action="store_true")
    ps.set_defaults(func=cmd_score)

    st = sub.add_parser("selftest", help="合成预测自测评分逻辑")
    st.set_defaults(func=cmd_selftest)

    args = ap.parse_args()
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
