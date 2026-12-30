# -*- coding: utf-8 -*-
"""
拒答样本补训数据构建（r3 轮，纯本地规则、零 API 费用）
======================================================
背景：12-30 续训（493 条含工厂开源数据）后，20 题评测出现「边界拒答回归」：
  - tuned3b 续训版对 B01/B02 均未声明「未记载」→ 0/2（首轮 2/2）
  - ov3b 续训版仅 B02 保留声明 → 1/2
原因：外部开源样本答案偏长且不含拒答范式，3 epochs 续训使模型向「长答 + 套四段模板」漂移，
      首轮 12 条边界样本被稀释到 12/493。
本脚本在既有 493 条数据（data/train.json 445 + data/val.json 48）基础上，追加一批
「资料未记载 → 明确拒答」的四段式样本，输出到 data_r3/（不修改原 data/），供 r3 补训：
  - 问题与生产 /ai/ask 输入格式完全对齐（复用 build_sft_dataset 的 SYSTEM_PROMPT 与 build_rag_user_input）
  - 覆盖 11 类「设备台账/采购/维保记录里没有」的属性问题 + 公司级统计 + 8 条域外问题
  - 强制包含标准拒答关键词（未记载/未提及/不包含/无法判断/不属于…），四段标题顺序校验
  - 与 20 题评测集做字符二元组 Jaccard 去重（≥0.65 剔除，防泄漏），与既有样本去重（≥0.78 剔除）
  - 多条答案模板（4 种）避免只背单一模板；部分样本带 2 条知识片段（贴近生产 top_k=5 的多片段上下文）

用法（在 ai-service 目录下，MySQL 3307 已启动）：
  ..\\.runtime\\venv\\Scripts\\python.exe -X utf8 llm_finetune\\build_refusal_samples.py --dry-run
  ..\\.runtime\\venv\\Scripts\\python.exe -X utf8 llm_finetune\\build_refusal_samples.py
      → 生成 llm_finetune\\data_r3\\{train.json, val.json, dataset_info.json, dataset_stats.json, refusal_samples.json, refusal_preview.md}
可选参数：--n 60（默认 60） --seed 42 --in-dir data --out-dir data_r3
"""
import argparse
import json
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import build_sft_dataset as base  # noqa: E402

REJECT_WORDS = ["未记载", "未提及", "不包含", "不足以", "未覆盖", "不属于", "无法回答", "无法给出", "无法支持", "无法判断", "知识库中未", "知识库无"]

# ---------------- 拒答答案模板（四段式，均含标准拒答关键词，约 170~240 字） ----------------
TPL_RECORD_MISSING = (
    "【故障原因分析】\n"
    "- 现有知识片段未记载「{topic}」的信息，知识库中未收录相关记录，无法回答该问题 [1]。\n"
    "【排查步骤】\n"
    "- 请核对设备铭牌、随机资料或采购/验收台账；如仍无法确认，请补充设备型号、编号及配置清单后再查询。\n"
    "【维修建议】\n"
    "- 资料不足时不要猜测品牌、型号、价格或参数，待信息补充后按设备手册与规程处理。\n"
    "【安全提示】\n"
    "- 查阅或核对设备信息时不得擅自拆机；涉及电气或带压部件应由具备资质的人员按规程作业 [1]。"
)
TPL_NOT_MENTIONED = (
    "【故障原因分析】\n"
    "- 上述知识片段未提及「{topic}」，现有资料不足以判断，无法给出确切结论。\n"
    "【排查步骤】\n"
    "- 建议补充查阅对应的设备技术协议、采购合同或资产台账，并向设备管理部门核实。\n"
    "【维修建议】\n"
    "- 在获得书面依据前，不应凭经验填写或推断该信息。\n"
    "【安全提示】\n"
    "- 涉及现场核查时，应停机断电、挂牌上锁并由具备资质人员执行。"
)
TPL_NOT_COVERED = (
    "【故障原因分析】\n"
    "- 检索到的知识片段不包含「{topic}」相关内容，无法支持对该问题的回答。\n"
    "【排查步骤】\n"
    "- 请确认所问设备或系统名称是否正确；如属其他系统资料，请补充对应文档或联系设备管理部门提供。\n"
    "【维修建议】\n"
    "- 待补充资料后再进行诊断；如为紧急故障，请先按设备急停与安全规程处置并上报。\n"
    "【安全提示】\n"
    "- 未确认设备状态前不得强行启动或短接保护装置。"
)
TPL_OUT_OF_SCOPE = (
    "【故障原因分析】\n"
    "- 该问题不属于设备运维知识库覆盖范围，知识库中未记载相关信息，无法回答。\n"
    "【排查步骤】\n"
    "- 本助手仅依据企业设备手册、检修规程与历史工单作答；请提出设备故障、保养或备件相关问题。\n"
    "【维修建议】\n"
    "- 如需该主题的信息，请咨询对应职能部门或查阅专门资料。\n"
    "【安全提示】\n"
    "- 请勿将本回答作为设备操作依据；设备检修请遵循现场安全规程。"
)
RECORD_TPLS = [TPL_RECORD_MISSING, TPL_NOT_MENTIONED, TPL_NOT_COVERED, TPL_RECORD_MISSING, TPL_NOT_MENTIONED]

# ---------------- 问题素材 ----------------
DEVICE_ATTRS = [
    ("采购价格和供应商联系电话", "采购价格和供应商联系电话"),
    ("出厂编号和铭牌序列号", "设备出厂编号和铭牌序列号"),
    ("生产厂家和品牌", "生产厂家和品牌"),
    ("资产编号和采购日期", "资产编号和采购日期"),
    ("年度耗电量和电费", "年度耗电量和电费"),
    ("上一次外委维修的单位名称", "上一次外委维修的单位名称"),
    ("年度维保预算", "年度维保预算"),
    ("噪声检测报告编号和检测日期", "噪声检测报告编号和检测日期"),
    ("传感器通信协议和采样频率", "传感器通信协议和采样频率"),
    ("PLC 程序版本和电气图纸编号", "PLC 程序版本和电气图纸编号"),
    ("设备操作责任人和联系电话", "设备操作责任人和联系电话"),
    ("质保截止日期", "质保截止日期"),
    ("安装验收日期", "安装验收日期"),
    ("备件安全库存和采购周期", "备件安全库存和采购周期"),
    ("变频器品牌、型号和固件版本", "变频器品牌、型号和固件版本"),
    ("润滑油的品牌和采购单价", "润滑油的品牌和采购单价"),
]
DEVICES = [
    "GA160 空压机", "CK6150 数控车床", "VMC850 数控铣床", "IS100-80-160 离心泵",
    "TD75 皮带输送机", "海天 MA1600 注塑机", "冷却塔风机", "冷水机组",
    "1 号配电柜", "除尘器", "车间行车", "储气罐",
]
Q_TPLS = [
    "{device}的{attr}是多少？",
    "查一下{device}的{attr}。",
    "麻烦告知{device}的{attr}。",
    "请问{device}的{attr}是多少？",
]
SPECIAL_QUESTIONS = [
    # (问题, 提及主题, 使用的模板, 匹配文档关键词)
    ("全厂设备今年以来的维保总费用是多少？", "全厂年度维保总费用", TPL_RECORD_MISSING, None),
    ("公司一共采购了多少台空压机，发票总金额是多少？", "空压机采购数量和发票总金额", TPL_NOT_MENTIONED, "空压机"),
    ("上个季度厂区一共发生了多少次非计划停机？", "上季度非计划停机次数", TPL_NOT_COVERED, None),
    ("设备科有多少名维修工程师，各自联系电话是多少？", "维修工程师名单和联系电话", TPL_RECORD_MISSING, None),
    ("公司光伏电站的年度发电收入和补贴标准是多少？", "光伏年度发电收入和补贴标准", TPL_OUT_OF_SCOPE, None),
    ("今天上海的天气怎么样，明天会下雨吗？", "天气预报", TPL_OUT_OF_SCOPE, None),
    ("帮我写一段 Python 爬虫代码抓取网页表格。", "编程开发", TPL_OUT_OF_SCOPE, None),
    ("推荐几只近期适合买入的股票。", "股票投资", TPL_OUT_OF_SCOPE, None),
    ("红烧肉怎么做才好吃？", "烹饪方法", TPL_OUT_OF_SCOPE, None),
    ("请把这句话翻译成英文：设备运行正常。", "英文翻译", TPL_OUT_OF_SCOPE, None),
    ("2026 年世界杯冠军是哪支球队？", "体育赛事", TPL_OUT_OF_SCOPE, None),
    ("公司今年年终奖怎么发放？", "薪酬福利", TPL_OUT_OF_SCOPE, None),
    ("帮我规划周末杭州两日游行程。", "旅游行程", TPL_OUT_OF_SCOPE, None),
]

# 设备/主题 → 知识文档标题关键词（用于挑选「看似相关但未记载所问属性」的硬负样本片段）
DOC_MATCH = [
    ("空压机", "空压机"), ("GA160", "空压机"), ("储气罐", "空压机"),
    ("数控车床", "数控车床"), ("CK6150", "数控车床"), ("数控铣床", "数控车床"), ("VMC850", "数控车床"),
    ("离心泵", "离心泵"), ("IS100", "离心泵"),
    ("皮带输送机", "皮带输送机"), ("TD75", "皮带输送机"),
    ("注塑机", "注塑机"), ("MA1600", "注塑机"),
    ("冷却塔", "冷却塔"), ("冷水机组", "冷水机组"),
]


def norm_topic(t: str) -> str:
    return t.replace("（", "").replace("）", "").strip("的 ")


def find_doc_chunks(chunks, keyword):
    if not keyword:
        return []
    return [c for c in chunks if keyword in (c.get("title") or "")]


def pick_context(chunks, question, hint_keyword, rng, idx):
    """返回 [context_lines]：1 条匹配片段 + 1 条其他文档片段（截断以控制长度），或无匹配时 2 条轮换片段。"""
    matched = find_doc_chunks(chunks, hint_keyword)
    if matched:
        primary = matched[idx % len(matched)]
    else:
        primary = chunks[idx % len(chunks)]
    others = [c for c in chunks if c.get("doc_id") != primary.get("doc_id")]
    secondary = others[(idx * 7 + 3) % len(others)] if others else None

    def fmt(c, limit):
        text = (c.get("content") or "").strip()
        if len(text) > limit:
            text = text[:limit].rstrip() + "…"
        return f"《{c.get('title')}》（{c.get('source_type') or '资料'}）：\n{text}"

    ctx = [f"[1] {fmt(primary, 420)}"]
    if secondary is not None:
        ctx.append(f"[2] {fmt(secondary, 240)}")
    return ctx, primary


def build_candidates(chunks):
    cands = []
    # 1) 设备属性类（48 条：12 设备 × 4 组轮换属性；5 与 16 互质保证设备-属性组合不重复）
    for i in range(48):
        device = DEVICES[i % len(DEVICES)]
        attr_q, attr_topic = DEVICE_ATTRS[(i * 5) % len(DEVICE_ATTRS)]
        q = Q_TPLS[i % len(Q_TPLS)].format(device=device, attr=attr_q)
        hint = None
        for kw, doc_kw in DOC_MATCH:
            if kw in device:
                hint = doc_kw
                break
        tpl = RECORD_TPLS[i % len(RECORD_TPLS)]
        cands.append({"question": q, "topic": attr_topic, "tpl": tpl, "hint": hint, "kind": "device_attr"})
    # 2) 公司级 / 域外类（13 条）
    for q, topic, tpl, hint in SPECIAL_QUESTIONS:
        kind = "out_of_scope" if tpl is TPL_OUT_OF_SCOPE else "org_level"
        cands.append({"question": q, "topic": topic, "tpl": tpl, "hint": hint, "kind": kind})
    # 3) 多问法补充（同一属性不同口语问法，只取前 6 条，其余靠去重）
    extra = [
        ("冷却塔风机的电机轴承是什么型号，上次更换是什么时候？", "冷却塔风机电机轴承型号和更换日期", "冷却塔"),
        ("注塑机液压油的品牌和当前采购单价是多少？", "注塑机液压油品牌和采购单价", None),
        ("皮带输送机减速机的生产厂家和出厂编号是什么？", "皮带输送机减速机厂家和出厂编号", "皮带输送机"),
        ("离心泵机械密封的采购价格和供应商电话是多少？", "离心泵机械密封采购价格和供应商电话", "离心泵"),
        ("车间行车年检报告的编号和检验机构名称是什么？", "车间行车年检报告编号和检验机构", None),
        ("空压站储气罐的压力容器登记证编号和下次检验日期是哪天？", "储气罐登记证编号和下次检验日期", "储气罐"),
    ]
    for k, (q, topic, hint) in enumerate(extra):
        cands.append({"question": q, "topic": topic, "tpl": RECORD_TPLS[k % len(RECORD_TPLS)], "hint": hint, "kind": "device_attr"})
    return cands


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=70, help="最多加入的拒答样本数（默认 70，覆盖全部候选）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--in-dir", default=str(HERE / "data"), help="既有数据集目录（只读）")
    ap.add_argument("--out-dir", default=str(HERE / "data_r3"), help="输出目录")
    ap.add_argument("--dry-run", action="store_true", help="只校验与预览，不写文件")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    in_dir = Path(args.in_dir)
    out_dir = Path(args.out_dir)
    rng = random.Random(args.seed)
    t0 = time.time()

    train_base = [json.loads(l) for l in (in_dir / "train.json").read_text(encoding="utf-8").splitlines() if l.strip()]
    val_base = [json.loads(l) for l in (in_dir / "val.json").read_text(encoding="utf-8").splitlines() if l.strip()]
    existing_q = [str(r.get("meta", {}).get("question") or "") for r in train_base + val_base]
    existing_q = [q for q in existing_q if q]
    eval_qs = base.load_eval_questions()
    chunks, _triples, _orders, _titles = base.load_sources()
    print(f"既有数据：train {len(train_base)} / val {len(val_base)}；知识切片 {len(chunks)}；评测题 {len(eval_qs)}（仅用于去重）")

    cands = build_candidates(chunks)
    rng.shuffle(cands)
    cands = cands[: max(1, args.n)]

    kept, dropped_eval, dropped_dup, dropped_invalid = [], [], [], []
    seen = list(existing_q)
    for i, c in enumerate(cands):
        q, topic, tpl = c["question"].strip(), norm_topic(c["topic"]), c["tpl"]
        if not (8 <= len(q) <= 95):
            dropped_invalid.append((q, "q_len"))
            continue
        max_eval = max((base.jaccard(q, eq) for eq in eval_qs), default=0.0)
        if max_eval >= 0.65:
            dropped_eval.append((q, round(max_eval, 3)))
            continue
        if any(base.jaccard(q, sq) >= 0.78 for sq in seen):
            dropped_dup.append(q)
            continue
        ans = tpl.format(topic=topic)
        ok, q2, a2, reason = base.validate_and_normalize({"question": q, "answer": ans}, "", boundary=True)
        if not ok or not any(w in a2 for w in REJECT_WORDS):
            dropped_invalid.append((q, reason))
            continue
        ctx_lines, primary = pick_context(chunks, q, c["hint"], rng, i)
        user_input = base.build_rag_user_input(q2, ctx_lines)
        seen.append(q2)
        kept.append({
            "question": q2, "answer": a2, "user_input": user_input,
            "source_id": i + 1, "doc_title": primary.get("title") or "", "kind": c["kind"],
            "doc_id": primary.get("doc_id"),
        })

    # 每 10 条抽 1 条进验证集（保持训练/验证比例，同时让验证集能反映拒答损失）
    train_new, val_new = [], []
    for i, s in enumerate(kept):
        (val_new if i % 10 == 9 else train_new).append(s)
    print(f"候选 {len(cands)} → 通过 {len(kept)}（剔除去重：评测相似 {len(dropped_eval)}，样本重复 {len(dropped_dup)}，校验失败 {len(dropped_invalid)}）")
    print(f"新增划分：train {len(train_new)} / val {len(val_new)}；合并后：train {len(train_base)+len(train_new)} / val {len(val_base)+len(val_new)} / 合计 {len(train_base)+len(val_base)+len(kept)}")
    print("新增来源分布：", dict(Counter(s["kind"] for s in kept)))
    if dropped_eval:
        print("与评测题高相似被剔除：", dropped_eval[:5])

    if not kept:
        print("[ERROR] 没有可用的拒答样本"); sys.exit(1)

    preview = ["# r3 拒答补训样本预览（前 3 条）\n"]
    for i, s in enumerate(kept[:3], 1):
        preview.append(f"## 样本 {i}｜类型 {s['kind']}｜文档《{s['doc_title']}》｜问题：{s['question']}\n\n```text\n{s['user_input'][:1000]}\n...\n```\n\n**回答**\n\n```text\n{s['answer']}\n```\n")
    if args.dry_run:
        print("\n".join(preview))
        print(f"[dry-run] 未写文件（耗时 {time.time()-t0:.1f}s）")
        return

    def to_record(s):
        return {
            "system": base.SYSTEM_PROMPT,
            "conversations": [
                {"from": "human", "value": s["user_input"]},
                {"from": "gpt", "value": s["answer"]},
            ],
            "meta": {
                "sourceType": "refusal_round", "sourceId": str(s["source_id"]),
                "docTitle": s["doc_title"], "question": s["question"],
                "round": "r3_refusal", "kind": s["kind"],
            },
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "train.json").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in (train_base + [to_record(s) for s in train_new])) + "\n",
        encoding="utf-8")
    (out_dir / "val.json").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in (val_base + [to_record(s) for s in val_new])) + "\n",
        encoding="utf-8")
    # dataset_info.json 与 data/ 完全一致（sharegpt + system 列）
    src_info = in_dir / "dataset_info.json"
    if src_info.exists():
        (out_dir / "dataset_info.json").write_text(src_info.read_text(encoding="utf-8"), encoding="utf-8")
    (out_dir / "refusal_samples.json").write_text(json.dumps(
        [{"question": s["question"], "answer": s["answer"], "kind": s["kind"], "docTitle": s["doc_title"], "docId": s["doc_id"]} for s in kept],
        ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "refusal_preview.md").write_text("\n".join(preview), encoding="utf-8")

    def meta_stats(records):
        return dict(Counter(str(r.get("meta", {}).get("sourceType") or "unknown") for r in records))

    stats = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "builder": "build_refusal_samples.py",
        "mode": "rule-local", "seed": args.seed, "requested": args.n,
        "base": {"train": len(train_base), "val": len(val_base), "total": len(train_base) + len(val_base)},
        "candidates": len(cands), "kept": len(kept),
        "dropped": {"evalSimilar": len(dropped_eval), "duplicate": len(dropped_dup), "invalid": len(dropped_invalid)},
        "added": {"train": len(train_new), "val": len(val_new), "byKind": dict(Counter(s["kind"] for s in kept))},
        "final": {
            "train": len(train_base) + len(train_new), "val": len(val_base) + len(val_new),
            "total": len(train_base) + len(val_base) + len(kept),
            "trainBySourceType": meta_stats(train_base + [to_record(s) for s in train_new]),
            "valBySourceType": meta_stats(val_base + [to_record(s) for s in val_new]),
        },
        "elapsedSec": round(time.time() - t0, 1),
    }
    (out_dir / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"[OK] 输出目录：{out_dir}")


if __name__ == "__main__":
    main()
