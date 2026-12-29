# -*- coding: utf-8 -*-
"""工厂/工业设备开源数据 -> 四段式 RAG SFT 样本转换与合并脚本（纯标准库）。

使用数据：
1) CFDK 中文空压机维修工单（CC BY-SA 3.0）-> ext_cfdk 80 条
2) FailureSensorIQ 工业资产失效模式—传感器关系（Apache-2.0）-> ext_fsiq 60 条
3) UCI AI4I 2020 预测性维护数据集（CC BY 4.0）-> ext_ai4i 24 条
4) Industrial-Instruction / MaintIE 仅保留来源说明，不混入本轮 SFT
"""
import argparse, collections, csv, glob, json, random, re, shutil, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "data"
EXT_DIR = DATA_DIR / "external"

SYSTEM_PROMPT = (
    "你是工业设备运维领域的资深维修工程师，负责依据企业知识库给出可执行的诊断建议。必须遵守：\n"
    "1. 只能依据提供的【设备信息】【运行参数】【知识片段】回答，不得编造不存在的型号、参数或结论；\n"
    "2. 每个关键结论后用 [编号] 标注引用来源，例如 [1][2]；\n"
    "3. 按“故障原因分析 / 排查步骤 / 维修建议 / 安全提示”四段输出，简洁、可执行；\n"
    "4. 若检索资料不足以判断，明确说明并列出需要补充检查的项目；\n"
    "5. 使用简体中文，不要输出与问题无关的客套话。"
)
SECTION_HEADERS = ["【故障原因分析】", "【排查步骤】", "【维修建议】", "【安全提示】"]
_NUM_UNIT_RE = re.compile(r"(SP-\d+|SV-\d+|\d+(?:\.\d+)?\s*(?:MPa|℃|°C|mm/s|mm|kW|kWh|m³/min|m³|r/min|Hz|kV|V|A|小时|分钟|个月|天|年|次|级|号|条|台|%))")


def bigrams(text):
    t = re.sub(r"[\s，。？！、；：,.?!;:\"'“”‘’（）()\[\]【】《》\-—_0-9a-zA-Z]", "", text or "")
    return {t[i:i + 2] for i in range(len(t) - 1)} if len(t) >= 2 else {t}


def jaccard(a, b):
    A, B = bigrams(a), bigrams(b)
    return len(A & B) / len(A | B) if A and B else 0.0


def numeric_grounded(answer, context):
    ctx = context.replace(" ", "")
    cleaned = re.sub(r"\[\d+\]", "", answer)
    cleaned = re.sub(r"(?m)^\s*\d+[\.、)]\s*", "", cleaned)
    for m in _NUM_UNIT_RE.finditer(cleaned):
        tok = m.group(0).replace(" ", "")
        if tok.startswith(("SP-", "SV-")):
            if tok not in ctx:
                return False
        else:
            num = re.match(r"\d+(?:\.\d+)?", tok).group(0)
            if num not in ctx:
                return False
    return True


def build_rag_user_input(question, context_lines, device_line="未识别到具体设备", metrics_line="无", graph_lines=None):
    lines = [f"【用户问题】{question}", f"【知识库改写查询】{question}", f"【设备信息】{device_line}", f"【运行参数】{metrics_line}"]
    if graph_lines:
        lines.append("【知识图谱关联（Neo4j）】")
        lines.extend(graph_lines)
    lines.append("【知识片段】")
    lines.extend(context_lines)
    lines.append("请依据上述资料给出诊断建议。")
    return "\n".join(lines)


def validate_and_normalize(qa, context, boundary=False):
    q = str(qa.get("question") or "").strip()
    a = str(qa.get("answer") or "").strip()
    if not (8 <= len(q) <= 95):
        return False, q, a, "q_len"
    if not (80 <= len(a) <= 650):
        return False, q, a, "a_len"
    pos = [a.find(h) for h in SECTION_HEADERS]
    if any(p < 0 for p in pos):
        return False, q, a, "missing_header"
    if pos != sorted(pos):
        return False, q, a, "header_order"
    if not boundary and "[1]" not in a:
        return False, q, a, "no_citation"
    if not boundary and not numeric_grounded(a, context):
        return False, q, a, "ungrounded_number"
    return True, q, a, "ok"


def four_sections(cause, steps, fix, safety):
    return f"【故障原因分析】\n{cause}\n【排查步骤】\n{steps}\n【维修建议】\n{fix}\n【安全提示】\n{safety}"


def clean_zh(s):
    if not s:
        return ""
    s = str(s).replace("\u3000", " ")
    s = re.sub(r"\bperson\b", "相关人员", s, flags=re.I)
    s = re.sub(r"\bcompany\b", "公司", s, flags=re.I)
    s = s.replace("服务员相关人员", "服务人员").replace("人员相关人员", "相关人员")
    s = s.replace("派服务人员相关人员", "派服务人员").replace("服务员 相关人员", "服务人员")
    s = s.replace("配套 公司", "配套公司")
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[，。；：、（）])", "", s)
    s = re.sub(r"(?<=[，。；：、（）])\s+(?=[\u4e00-\u9fff])", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.replace("none", "").strip()


def trim_text(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip("，。；;、 ") + "…"


# ---------------- CFDK ----------------
def parse_cfdk():
    root = EXT_DIR / "cfdk" / "extracted_bionlp" / "CFDK_dataset_BioNLP11_shared_task_standoff_format"
    recs, files = [], sorted(glob.glob(str(root / "*.txt")))
    for txt in files:
        ann = Path(txt).with_suffix(".ann")
        if not ann.exists():
            continue
        ents = []
        for line in ann.read_text(encoding="utf-8", errors="ignore").splitlines():
            mm = re.match(r"^T\d+\t(\S+)\s+(\d+)\s+(\d+)(?:\t(.*))?$", line)
            if not mm:
                continue
            typ, st, ed, val = mm.group(1), int(mm.group(2)), int(mm.group(3)), clean_zh(mm.group(4) or "")
            if typ in ("故障", "原因", "方案", "设备") and val:
                ents.append({"type": typ, "start": st, "end": ed, "text": val})
        faults = sorted([e for e in ents if e["type"] == "故障"], key=lambda x: x["start"])
        causes = [e for e in ents if e["type"] == "原因"]
        sols = [e for e in ents if e["type"] == "方案"]
        equips = [e for e in ents if e["type"] == "设备"]
        for i, f in enumerate(faults):
            nxt = faults[i + 1]["start"] if i + 1 < len(faults) else 10 ** 9
            lo, hi = f["end"] - 10, min(nxt, f["end"] + 700)
            near_causes = [c for c in causes if lo <= c["start"] < hi]
            near_sols = [s for s in sols if lo <= s["start"] < hi]
            if not near_sols:
                continue
            eq = next((e["text"] for e in equips if e["text"] and e["text"] in f["text"]), "")
            if not eq:
                near_eq = [e for e in equips if f["start"] - 60 <= e["start"] <= f["end"] + 120]
                if near_eq:
                    eq = max(near_eq, key=lambda x: len(x["text"]))["text"]
            recs.append({"file": Path(txt).name, "fault": f["text"],
                         "cause": max([c["text"] for c in near_causes], key=len, default=""),
                         "solution": max([s["text"] for s in near_sols], key=len), "equip": eq})
    return recs, len(files)


def build_cfdk_samples(limit_both=60, limit_sol=20, seed=42):
    recs, file_count = parse_cfdk()
    cand_both, cand_sol, seen = [], [], set()
    for r in recs:
        fault, sol, cause = r["fault"].strip(), r["solution"].strip(), r["cause"].strip()
        if not (4 <= len(fault) <= 85) or len(sol) < 5 or fault in seen:
            continue
        seen.add(fault)
        rec = {"fault": trim_text(fault, 85), "cause": trim_text(cause, 160), "solution": trim_text(sol, 200),
               "equip": trim_text(r["equip"] or "空气压缩机", 30), "file": r["file"]}
        (cand_both if cause else cand_sol).append(rec)
    rng = random.Random(seed)
    rng.shuffle(cand_both); rng.shuffle(cand_sol)
    picked = cand_both[:limit_both] + cand_sol[:limit_sol]
    samples, qs_seen = [], []
    for i, r in enumerate(picked):
        fault, cause, sol, equip = r["fault"], r["cause"], r["solution"], r["equip"]
        if fault.startswith(equip):
            q = f"维修记录显示「{fault}」，现场应如何排查处理？"
        else:
            tpl = ["{equip}出现「{fault}」，现场应如何排查处理？", "空压机维修记录显示「{fault}」，可能原因和维修方案是什么？",
                   "{equip}发生「{fault}」，应该怎么检修？"]
            q = tpl[i % 3].format(equip=equip, fault=fault)
        if len(q) > 90:
            q = f"维修记录显示「{trim_text(fault, 42)}」，现场应如何排查处理？"
        if not (8 <= len(q) <= 95) or any(jaccard(q, x) >= 0.72 for x in qs_seen):
            continue
        ctx = f"设备：{equip}\n故障描述：{fault}\n可能原因：{cause or '工单未明确记录'}\n处理方案：{sol}\n记录来源：CFDK 空压机维修工单"
        ans = four_sections(
            f"- 依据维修工单，{equip}出现「{fault}」；" + (f"工单记录的原因为：{cause} [1]。" if cause else "工单未明确记录原因，需结合现场检查进一步确认 [1]。"),
            f"- 结合故障现象检查{equip}及相关部件的密封、润滑、紧固、阀门和电气回路状态，核对是否与工单描述一致 [1]。",
            f"- 工单处理方案：{sol} [1]。",
            "- 检修前停机、断电、泄压并挂牌上锁，确认设备处于安全状态，试运行正常后再投入运行 [1]。")
        user_input = build_rag_user_input(q, [f"[1] 《CFDK 空压机维修工单（工业压缩机故障诊断知识库）》：\n{ctx}"],
                                          device_line=f"{equip}（CFDK 维修工单）", metrics_line="无")
        ok, q, a, _ = validate_and_normalize({"question": q, "answer": ans}, user_input)
        if not ok:
            continue
        qs_seen.append(q)
        samples.append({"source_type": "ext_cfdk", "source_id": f"{r['file']}#{len(samples)}",
                        "doc_title": "CFDK 空压机维修工单（CC BY-SA 3.0）", "question": q, "answer": a, "user_input": user_input})
    return samples, {"files": file_count, "faultRecords": len(recs), "withCause": len(cand_both),
                     "solutionOnly": len(cand_sol), "selected": len(samples)}


# ---------------- FailureSensorIQ ----------------
ASSET_ZH = {"aero gas turbine": "航空燃气轮机", "compressor": "压缩机", "electric generator": "发电机", "electric motor": "电动机",
            "fan": "风机", "industrial gas turbine": "工业燃气轮机", "power transformer": "电力变压器", "pump": "泵",
            "reciprocating internal combustion engine": "往复式内燃机", "steam turbine": "汽轮机"}
TERM_ZH = {
 "air flow":"空气流量","air inlet blockage":"进气口堵塞","air leakage":"漏气","amps/ volts/ load":"电流/电压/负载","arcing/ electrical discharge":"电弧/放电","axial flux":"轴向磁通","bearing damage":"轴承损伤","bearing wear":"轴承磨损","bearing wear/ damage":"轴承磨损/损伤","brush(es) fault":"电刷故障","burner blocked":"燃烧器堵塞","bushing capacitance":"套管电容","coast down":"惰走","coast down time":"惰走时间","combustion chamber holed":"燃烧室穿孔","compresor pressure/ pressure ratio":"压缩机压力/压比","compressor damaged":"压缩机损坏","compressor efficiency":"压缩机效率","compressor fouled":"压缩机结垢/污染","compressor pressure":"压缩机压力","compressor stall":"压缩机喘振","compressor temperature":"压缩机温度","connection/ bushing faults":"接头/套管故障","cooling fluid leak":"冷却液泄漏","cooling gas":"冷却气体","cooling system fault":"冷却系统故障","core looseness":"铁芯松动","current":"电流","cylinder pressure":"气缸压力","damaged bellows":"波纹管损坏","damaged impeller":"叶轮损坏","damaged labyrinth":"迷宫密封损坏","damaged oil seals":"油封损坏","damaged rotor blade":"转子叶片损坏","damaged seals":"密封件损坏","de-energized tap-changer condition/ fault":"无励磁分接开关状态/故障","dielecric frequency response (dfr)/ polarization and de-polarization current (pdc)/ recovery voltage method (rvm)":"介电频响/极化去极化电流/恢复电压法","dissolved gas analysis":"油中溶解气体分析","eccentric impeller":"叶轮偏心","eccentric rotor":"转子偏心","eccentric rotor fault":"转子偏心故障","engine temperature":"发动机温度","excitation current":"励磁电流","exhaust pressure":"排气压力","exhaust temperature":"排气温度","external damage/ disturbance":"外部损伤/扰动","fluid leakage":"流体泄漏","flywheel damage":"飞轮损坏","frequency response analysis (fra)":"频率响应分析","fuel filter blockage":"燃油滤清器堵塞","fuel flow":"燃油流量","fuel injector fault":"喷油器故障","fuel pressure":"燃油压力","fuel pressure/ fuel flow":"燃油压力/流量","gas generator temperature":"燃气发生器温度","gear defects":"齿轮缺陷","hogging or sagging rotor":"转子弯曲/下垂","ignition fault":"点火故障","insulation deterioration":"绝缘劣化","leak reactance flux":"漏磁通/漏抗","length measurement":"长度测量","loss of input power phase":"输入缺相","loss of output power phase":"输出缺相","low oil level":"油位过低","misalignment":"不对中","moisture ingress/ content":"受潮/含水量","mounting fault":"安装故障","noise":"噪声","oil circulation system problem":"油循环系统问题","oil condition":"油液状态","oil consumption":"油耗","oil debris":"油液磨粒","oil debris/ contamination":"油液磨粒/污染","oil leak":"漏油","oil leakage":"漏油","oil leakage/ consumption":"漏油/油耗","oil quality deterioration":"油质劣化","on-load tap-changer condition/ fault":"有载分接开关状态/故障","output power":"输出功率","overheating/ auxiliary cooling system fault":"过热/辅助冷却系统故障","partial discharge":"局部放电","piston ring fault":"活塞环故障","power":"功率","power factor/tanδ":"功率因数/介损","power turbine damage":"动力涡轮损坏","power turbine damaged":"动力涡轮损坏","power turbine dirty":"动力涡轮污染","power turbine temperature":"动力涡轮温度","pressure or vacuum":"压力或真空","pressure/ pressure ratio":"压力/压比","radio frequency emissions":"射频辐射","resistance":"电阻","rotor fouled":"转子结垢/污染","rotor windings fault":"转子绕组故障","seal leakage":"密封泄漏","secondary balance gear fault":"副平衡齿轮故障","speed":"转速","stator windings fault":"定子绕组故障","steam leakage":"蒸汽泄漏","supply faults, e.g. excessive harmonics and over fluxing":"供电故障（谐波超标/过励磁）","temparature":"温度","temperature":"温度","through fault e.g. lightning strike":"穿越性故障（如雷击）","torque":"扭矩","turbine efficiency":"涡轮效率","ultrasound":"超声波","unbalance":"不平衡","unequal expansion":"膨胀不均","valve fault":"阀门故障","vibration":"振动","visual":"目视检查","voltage":"电压","winding distortion":"绕组变形","winding looseness":"绕组松动"}


def build_fsiq_samples(limit=60, seed=42):
    rows = [json.loads(l) for l in (EXT_DIR / "failure_sensor_iq" / "all.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    sensor_terms, failure_terms = set(), set()
    for r in rows:
        correct = [o for o, c in zip(r["options"], r["correct"]) if c]
        if r["relevancy"].endswith("_sensors_for_failure_mode"):
            sensor_terms.update(correct)
        elif r["relevancy"].endswith("_failure_modes_for_sensor"):
            failure_terms.update(correct)
    sensors_all = sorted(sensor_terms, key=len, reverse=True)
    failures_all = sorted(failure_terms, key=len, reverse=True)

    def match_tokens(q, vocab):
        ql = q.lower()
        hits = [t for t in vocab if t.lower() in ql]
        return [h for h in hits if not any(h != h2 and h.lower() in h2.lower() for h2 in hits)]

    by_rel = collections.defaultdict(list)
    for r in rows:
        corr = [o for o, c in zip(r["options"], r["correct"]) if c]
        if len(corr) != 1:
            continue
        opt, rel = corr[0], r["relevancy"]
        if rel.endswith("_sensors_for_failure_mode"):
            fm = match_tokens(r["question"], failures_all)
            if len(fm) == 1 and opt in TERM_ZH and fm[0] in TERM_ZH:
                by_rel[rel].append((r, fm[0], opt))
        elif rel.endswith("_failure_modes_for_sensor"):
            sn = match_tokens(r["question"], sensors_all)
            if len(sn) == 1 and opt in TERM_ZH and sn[0] in TERM_ZH:
                by_rel[rel].append((r, sn[0], opt))
    rng = random.Random(seed)
    rels = ["relevant_sensors_for_failure_mode", "irrelevant_sensors_for_failure_mode",
            "relevant_failure_modes_for_sensor", "irrelevant_failure_modes_for_sensor"]
    rel_iters = {}
    for rel in rels:
        for k in by_rel:
            by_rel[k] = list({(x[0]["id"], x[1], x[2]): x for x in by_rel[k]}.values())
            rng.shuffle(by_rel[k])
        buckets = collections.defaultdict(list)
        for item in by_rel.get(rel, []):
            buckets[item[0]["asset_name"]].append(item)
        keys = sorted(buckets.keys())
        queue = []
        while any(buckets[k] for k in keys):
            for k in keys:
                if buckets[k]:
                    queue.append((rel, buckets[k].pop()))
        rel_iters[rel] = queue
    picked, idxs = [], {k: 0 for k in rels}
    while any(idxs[k] < len(rel_iters[k]) for k in rels):
        for rel in rels:
            if idxs[rel] < len(rel_iters[rel]):
                picked.append(rel_iters[rel][idxs[rel]]); idxs[rel] += 1
    samples, qs_seen = [], []
    for rel, (r, term1, term2) in picked:
        if len(samples) >= limit:
            break
        asset = r["asset_name"]; asset_zh = ASSET_ZH.get(asset, asset)
        if rel.endswith("_sensors_for_failure_mode"):
            fm, sensor = term1, term2; fm_zh, sensor_zh = TERM_ZH[fm], TERM_ZH[sensor]
            fm_phrase = f"「{fm_zh}」" if fm_zh.endswith("故障") else f"「{fm_zh}」故障"
            if rel.startswith("relevant"):
                q = f"{asset_zh}发生{fm_phrase}时，应重点监测下列哪种传感器？"
                relation, desc = "最相关", "该传感器信号能够直接反映此失效模式的征兆，是状态监测的优先参量"
                ctx_rel = f"监测关系：{sensor_zh}（{sensor}）是监测「{fm_zh}」（{fm}）的最相关传感器"
            else:
                q = f"{asset_zh}发生{fm_phrase}时，下列哪种传感器与其监测最不相关？"
                relation, desc = "最不相关", "该传感器不应作为此失效模式的主要监测手段，但可用于其他故障的辅助判别"
                ctx_rel = f"监测关系：{sensor_zh}（{sensor}）不是监测「{fm_zh}」（{fm}）的主要传感器"
            ans = four_sections(
                f"- 依据 FailureSensorIQ 的工业资产失效模式—传感器映射，{asset_zh}发生「{fm_zh}」时，{sensor_zh}属于{relation}的监测参量 [1]。",
                f"- 对照映射表核对资产类型（{asset_zh}）、失效模式（{fm_zh}）与传感器（{sensor_zh}）的关系，确认选型是否一致 [1]。",
                f"- {desc}；现场应结合设备手册与其他传感器交叉验证监测结果 [1]。",
                "- 安装、校验或更换传感器前应停机断电并执行能量隔离，遵守现场作业票与安全规程 [1]。")
            ctx = f"资产：{asset}（{asset_zh}）\n失效模式：{fm}（{fm_zh}）\n传感器：{sensor}（{sensor_zh}）\n{ctx_rel}\n来源：FailureSensorIQ（IBM Research，Apache-2.0，基于 ISO 17359 等资料）"
        else:
            sensor, fm = term1, term2; sensor_zh, fm_zh = TERM_ZH[sensor], TERM_ZH[fm]
            if rel.startswith("relevant"):
                q = f"{asset_zh}的「{sensor_zh}」出现异常读数时，最可能对应哪种故障模式？"
                relation, desc = "最相关", "该读数异常与此失效模式存在明确映射关系，应优先按此方向排查"
                ctx_rel = f"诊断关系：{sensor_zh}（{sensor}）异常读数最相关于「{fm_zh}」（{fm}）"
            else:
                q = f"{asset_zh}的「{sensor_zh}」出现异常读数时，最不可能对应哪种故障模式？"
                relation, desc = "最不相关", "该读数异常通常不是此失效模式的主要征兆，应结合其他监测参量综合判断"
                ctx_rel = f"诊断关系：{sensor_zh}（{sensor}）异常读数与「{fm_zh}」（{fm}）最不相关"
            ans = four_sections(
                f"- 依据 FailureSensorIQ 的工业资产失效模式—传感器映射，{asset_zh}的「{sensor_zh}」读数异常与「{fm_zh}」属于{relation}关系 [1]。",
                f"- 核对传感器通道（{sensor_zh}）的测点、量程和趋势，并结合资产类型（{asset_zh}）与故障模式（{fm_zh}）的对应关系判读 [1]。",
                f"- {desc}；如需确认应调取设备状态监测记录并对照维护手册复核 [1]。",
                "- 检查传感器接线和拆装前必须停机断电、确认设备冷却并执行挂牌上锁 [1]。")
            ctx = f"资产：{asset}（{asset_zh}）\n传感器：{sensor}（{sensor_zh}）\n失效模式：{fm}（{fm_zh}）\n{ctx_rel}\n来源：FailureSensorIQ（IBM Research，Apache-2.0，基于 ISO 17359 等资料）"
        if not (8 <= len(q) <= 95) or q in qs_seen or any(jaccard(q, x) >= 0.92 for x in qs_seen):
            continue
        user_input = build_rag_user_input(q, [f"[1] 《FailureSensorIQ 工业资产失效模式—传感器关系》：\n{ctx}"],
                                          device_line=f"{asset_zh}（{asset}）", metrics_line="无")
        ok, q2, a2, _ = validate_and_normalize({"question": q, "answer": ans}, user_input)
        if not ok:
            continue
        qs_seen.append(q)
        samples.append({"source_type": "ext_fsiq", "source_id": f"{asset}:{r['id']}", "doc_title": "FailureSensorIQ（IBM Research，Apache-2.0）",
                        "question": q2, "answer": a2, "user_input": user_input})
    return samples, {"total": len(rows), "eligible": {k: len(v) for k, v in by_rel.items()}, "selected": len(samples)}


# ---------------- AI4I 2020 ----------------
AI4I_RULES = {
    "TWF": "刀具磨损故障（TWF）：刀具在 200–240 min 的随机磨损时间点可能失效或被更换",
    "HDF": "散热故障（HDF）：空气温度与工艺温度之差低于 8.6 K，且转速低于 1380 rpm 时触发",
    "PWF": "功率故障（PWF）：扭矩与转速计算得到的功率低于 3500 W 或高于 9000 W 时触发",
    "OSF": "过载故障（OSF）：刀具磨损与扭矩的乘积超过阈值（L 型 11,000 minNm、M 型 12,000 minNm、H 型 13,000 minNm）时触发",
    "RNF": "随机故障（RNF）：每道工序有 0.1% 的随机失效概率，与运行参数无直接关系"}
AI4I_ADVICE = {
    "TWF": "检查刀具磨损量并按换刀周期更换刀具，复核刀具安装与冷却状态",
    "HDF": "检查冷却风扇、散热通道与环境通风，确认转速是否过低并清理散热部件",
    "PWF": "检查供电电压、负载与传动系统阻力，确认电机电流及扭矩是否在额定范围内",
    "OSF": "检查刀具磨损与负载扭矩，降低过载工况并更换磨损刀具",
    "RNF": "按通用故障排查流程检查电气连接、传感器与机械部件，结合历史记录排除偶发因素"}


def build_ai4i_samples(per_mode=6, seed=42):
    rows = []
    with open(EXT_DIR / "ai4i2020" / "ai4i2020.csv", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            row = {k.strip(): (v or "").strip() for k, v in row.items()}
            rows.append(row)
    modes = ["TWF", "HDF", "PWF", "OSF", "RNF"]
    # 列名可能带单位后缀
    def col(row, prefix):
        for k, v in row.items():
            if k.startswith(prefix):
                return v
        return ""
    picked, rng = [], random.Random(seed)
    for m in modes:
        sub = [r for r in rows if int(r["Machine failure"]) == 1 and int(r[m]) == 1
               and sum(int(r[x]) for x in modes) == 1]
        if not sub:
            continue
        n = min(per_mode if m != "RNF" else 2, len(sub))
        for i in sorted(rng.sample(range(len(sub)), n)):
            picked.append((m, sub[i]))
    samples, qs_seen = [], []
    for mode, row in picked:
        typ = row["Type"]
        air = float(col(row, "Air temperature")); proc = float(col(row, "Process temperature"))
        rpm = int(round(float(col(row, "Rotational speed")))); torque = float(col(row, "Torque"))
        wear = int(round(float(col(row, "Tool wear"))))
        q = f"设备空气温度{air:.1f}K、工艺温度{proc:.1f}K、转速{rpm}rpm、扭矩{torque:.1f}Nm、刀具磨损{wear}min（{typ}型产品），可能是什么故障？"
        if len(q) > 95:
            q = f"空气温度{air:.1f}K、工艺温度{proc:.1f}K、转速{rpm}rpm、扭矩{torque:.1f}Nm、刀具磨损{wear}min，可能是什么故障？"
        if not (8 <= len(q) <= 95) or q in qs_seen:
            continue
        mode_zh = {"TWF": "刀具磨损故障", "HDF": "散热故障", "PWF": "功率故障", "OSF": "过载故障", "RNF": "随机故障"}[mode]
        rule = AI4I_RULES[mode]
        ctx = (f"样本 UDI={row['UDI']}；产品类型={typ}；空气温度={air:.1f} K；工艺温度={proc:.1f} K；转速={rpm} rpm；"
               f"扭矩={torque:.1f} Nm；刀具磨损={wear} min；机器故障={row['Machine failure']}；"
               f"故障模式 {mode}=1 且其他故障模式标记均为 0。\n判定规则：{rule}。\n来源：UCI AI4I 2020 Predictive Maintenance Dataset（CC BY 4.0）")
        ans = four_sections(
            f"- 该运行数据对应的故障模式为「{mode}」即{mode_zh}；规则说明：{rule} [1]。",
            f"- 核对采样值：空气温度 {air:.1f} K、工艺温度 {proc:.1f} K、转速 {rpm} rpm、扭矩 {torque:.1f} Nm、刀具磨损 {wear} min，确认是否满足上述判定条件 [1]。",
            f"- {AI4I_ADVICE[mode]} [1]。",
            "- 检修前停机断电、挂牌上锁并待设备冷却，处理完成后试运行确认参数恢复正常 [1]。")
        user_input = build_rag_user_input(q, [f"[1] 《AI4I 2020 预测性维护数据集（UCI，CC BY 4.0）》：\n{ctx}"],
                                          device_line="产线旋转设备（AI4I 2020 样本）",
                                          metrics_line=f"空气温度 {air:.1f} K；工艺温度 {proc:.1f} K；转速 {rpm} rpm；扭矩 {torque:.1f} Nm；刀具磨损 {wear} min")
        ok, q2, a2, _ = validate_and_normalize({"question": q, "answer": ans}, user_input)
        if not ok:
            continue
        qs_seen.append(q)
        samples.append({"source_type": "ext_ai4i", "source_id": f"UDI-{row['UDI']}-{mode}",
                        "doc_title": "AI4I 2020 Predictive Maintenance Dataset（UCI，CC BY 4.0）",
                        "question": q2, "answer": a2, "user_input": user_input})
    return samples, {"total": len(rows), "selected": len(samples)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cfdk-both", type=int, default=60); ap.add_argument("--cfdk-sol", type=int, default=20)
    ap.add_argument("--fsiq", type=int, default=60); ap.add_argument("--ai4i-per-mode", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time()
    cfdk, st_cfdk = build_cfdk_samples(args.cfdk_both, args.cfdk_sol, args.seed)
    fsiq, st_fsiq = build_fsiq_samples(args.fsiq, args.seed)
    ai4i, st_ai4i = build_ai4i_samples(args.ai4i_per_mode, args.seed)
    ext = cfdk + fsiq + ai4i
    print("CFDK:", st_cfdk, "valid", len(cfdk))
    print("FSIQ:", st_fsiq, "valid", len(fsiq))
    print("AI4I:", st_ai4i, "valid", len(ai4i))
    print("外部合计:", len(ext), collections.Counter(s["source_type"] for s in ext))

    base_backup = DATA_DIR / "base_329"
    if not base_backup.exists():
        base_backup.mkdir(parents=True)
        for name in ["train.json", "val.json", "dataset_stats.json", "preview.md"]:
            src = DATA_DIR / name
            if src.exists():
                shutil.copy2(src, base_backup / name)
    base_train = [json.loads(l) for l in (base_backup / "train.json").read_text(encoding="utf-8").splitlines() if l.strip()]
    base_val = [json.loads(l) for l in (base_backup / "val.json").read_text(encoding="utf-8").splitlines() if l.strip()]

    rng = random.Random(args.seed)
    by_type = collections.defaultdict(list)
    for s in ext:
        by_type[s["source_type"]].append(s)
    ext_train, ext_val = [], []
    for st, items in by_type.items():
        items = list(items); rng.shuffle(items)
        n_val = max(1, int(round(len(items) * 0.1))) if len(items) >= 5 else 0
        ext_val.extend(items[:n_val]); ext_train.extend(items[n_val:])
    rng.shuffle(ext_train); rng.shuffle(ext_val)

    def to_record(s):
        return {"system": SYSTEM_PROMPT,
                "conversations": [{"from": "human", "value": s["user_input"]}, {"from": "gpt", "value": s["answer"]}],
                "meta": {"sourceType": str(s["source_type"]), "sourceId": str(s["source_id"]),
                         "docTitle": str(s.get("doc_title", "")), "question": str(s["question"])}}

    (DATA_DIR / "external_sft.json").write_text("\n".join(json.dumps(to_record(s), ensure_ascii=False) for s in ext) + "\n", encoding="utf-8")
    all_train = base_train + [to_record(s) for s in ext_train]
    all_val = base_val + [to_record(s) for s in ext_val]
    (DATA_DIR / "train.json").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in all_train) + "\n", encoding="utf-8")
    (DATA_DIR / "val.json").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in all_val) + "\n", encoding="utf-8")

    stats_file = DATA_DIR / "dataset_stats.json"
    stats = json.loads((base_backup / "dataset_stats.json").read_text(encoding="utf-8")) if (base_backup / "dataset_stats.json").exists() else {}
    stats["base"] = {k: v for k, v in stats.items() if k in ("kept", "train", "val", "bySourceType")}
    stats["external"] = {"generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "datasets": {"cfdk": st_cfdk, "failure_sensor_iq": st_fsiq, "ai4i2020": st_ai4i,
                                      "industrial_instruction": {"total": 13557, "selectedForSft": 0,
                                                                  "note": "英文长选择题，仅收集未混入本轮 SFT"}},
                         "kept": len(ext), "train": len(ext_train), "val": len(ext_val),
                         "bySourceType": dict(collections.Counter(s["source_type"] for s in ext))}
    stats["kept"] = len(base_train) + len(base_val) + len(ext)
    stats["train"] = len(all_train); stats["val"] = len(all_val)
    stats["bySourceType"] = dict(collections.Counter(r["meta"]["sourceType"] for r in all_train + all_val))
    stats["trainBySourceType"] = dict(collections.Counter(r["meta"]["sourceType"] for r in all_train))
    stats["valBySourceType"] = dict(collections.Counter(r["meta"]["sourceType"] for r in all_val))
    stats["mergedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    stats_file.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    preview = ["# SFT 数据集预览（项目内 329 条 + 工厂开源数据转换样本）\n"]
    preview_records = [to_record(s) for s in ext_train[:6]] + base_train[:3]
    for i, rec in enumerate(preview_records[:6], 1):
        preview.append(f"## 样本 {i}｜来源 {rec['meta']['sourceType']}｜问题：{rec['meta']['question']}\n\n"
                       f"```text\n{rec['conversations'][0]['value'][:900]}\n...\n```\n\n**回答**\n\n```text\n{rec['conversations'][1]['value']}\n```\n")
    (DATA_DIR / "preview.md").write_text("\n".join(preview), encoding="utf-8")
    print(json.dumps({"baseTrain": len(base_train), "baseVal": len(base_val), "extTrain": len(ext_train),
                      "extVal": len(ext_val), "totalTrain": len(all_train), "totalVal": len(all_val),
                      "elapsedSec": round(time.time() - t0, 1)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()