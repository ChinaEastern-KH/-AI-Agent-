# -*- coding: utf-8 -*-
"""本地大模型 SFT 训练集生成器（自主调教数据流水线）。

数据来源（全部来自项目自有数据，当前租户=1）：
  1. knowledge_chunk 37 个切片（8 篇手册/规程/案例）→ 每个切片生成 N 条四段式诊断问答；
  2. knowledge_triple 198 条三元组（按 20 类故障聚合）→ 每类故障生成 N 条「原因/维修方案」问答；
  3. 已归档且有 repair_result 的历史工单 → 每条生成 N 条案例复用问答；
  4. 边界样本（资料未记载的问题）→ 训练「资料不足时明确说明并列出补充检查项」，抑制编造。

训练样本与生产推理提示格式对齐：
  system  = app/llm.py 中的 LLMClient.system_prompt（四段式、[n] 引用、只依据资料）
  human   = app/agents/generator.py#build_llm_input 的 RAG 提示结构（【用户问题】【知识片段 [1]】…）
  gpt     = 四段式回答：【故障原因分析】【排查步骤】【维修建议】【安全提示】，带 [1] 引用

质量控制：
  - 结构校验（四个段落标题、引用 [1]、长度）；
  - 防幻觉校验（答案中的 SP-/SV- 编号、带单位数字必须能在给定资料中找到）；
  - 与 18 题人工评测集（.runtime/eval_questions.json）做字符二元组 Jaccard 去重（阈值 0.65），并做生成样本间去重（0.78）；
  - 9:1 随机划分 train/val（按 source_type 分层，seed=42），输出 LLaMA-Factory ShareGPT 格式 + dataset_info.json。

用法（在 ai-service 目录下，带 DeepSeek Key 的 .env）：
  ..\\.runtime\\venv\\Scripts\\python.exe -X utf8 llm_finetune\\build_sft_dataset.py --smoke        # 冒烟：每类只生成 1 个任务
  ..\\.runtime\\venv\\Scripts\\python.exe -X utf8 llm_finetune\\build_sft_dataset.py              # 正式生成
可选参数：--chunk-per 10 --fault-per 10 --order-per 2 --boundary 16 --workers 6 --out-dir data
"""
import argparse
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymysql
import requests

HERE = Path(__file__).resolve().parent
AI_SERVICE_DIR = HERE.parent
PROJECT_ROOT = AI_SERVICE_DIR.parent
sys.path.insert(0, str(AI_SERVICE_DIR))
from app.config import settings  # noqa: E402

# 与生产环境 app/llm.py 的 system_prompt 保持一致
SYSTEM_PROMPT = (
    "你是工业设备运维领域的资深维修工程师，负责依据企业知识库给出可执行的诊断建议。必须遵守：\n"
    "1. 只能依据提供的【设备信息】【运行参数】【知识片段】回答，不得编造不存在的型号、参数或结论；\n"
    "2. 每个关键结论后用 [编号] 标注引用来源，例如 [1][2]；\n"
    "3. 按“故障原因分析 / 排查步骤 / 维修建议 / 安全提示”四段输出，简洁、可执行；\n"
    "4. 若检索资料不足以判断，明确说明并列出需要补充检查的项目；\n"
    "5. 使用简体中文，不要输出与问题无关的客套话。"
)

GEN_SYSTEM_DIAG = (
    "你是工业设备运维领域的培训数据标注专家。根据给定资料生成高质量的中文运维诊断问答训练样本。要求：\n"
    "1. 以一线操作工或维修工程师口吻提出一个具体问题（10~40 字，口语化，不要照抄原文整句，问题必须能由给定资料回答）；\n"
    "2. 答案严格依据给定资料，不得编造资料中没有的型号、参数、备件编号或结论；\n"
    "3. 答案严格按四段输出，每段以全角方括号标题开头：\n"
    "【故障原因分析】\n【排查步骤】\n【维修建议】\n【安全提示】\n"
    "4. 每个关键结论后标注来源编号 [1]（资料只有一条，统一用 [1]）；\n"
    "5. 每段 1~3 条简洁要点，全文 160~320 字，使用简体中文；\n"
    "6. 只输出 JSON 数组：[{\"question\":\"...\",\"answer\":\"...\"}]，不要输出 markdown 代码块或任何解释。"
)

GEN_SYSTEM_CASE = (
    "你是工业设备运维领域的培训数据标注专家。根据给出的历史维修工单，生成用于案例复用的问答训练样本。要求：\n"
    "1. 问题以操作工/维修工程师口吻提问（10~45 字），询问该故障的现象原因、检查过程与处理方案，必须能由该工单回答；\n"
    "2. 答案严格依据该工单事实，不得编造工单中没有的型号、参数或备件编号；\n"
    "3. 答案严格按四段输出：【故障原因分析】【排查步骤】【维修建议】【安全提示】，每段 1~3 条要点，全文 150~300 字；\n"
    "4. 关键结论后标注来源编号 [1]；\n"
    "5. 只输出 JSON 数组：[{\"case\": 案例序号(从1开始), \"question\":\"...\", \"answer\":\"...\"}]，不要输出 markdown 代码块或任何解释。"
)

GEN_SYSTEM_BOUNDARY = (
    "你是工业设备运维领域的培训数据标注专家。请构造用于训练模型「资料不足时拒答」的边界样本：\n"
    "1. 给定一条【知识片段】；用户问题询问的是该片段以及通用设备运维常识中完全没有记载的信息（例如某设备的变频器品牌/固件版本、某厂区光伏发电量与补贴、某备件的采购价格与供应商电话等）；\n"
    "2. 问题自然口语化（10~40 字），不要照抄片段；\n"
    "3. 答案必须明确说明【知识片段】未记载/无法依据现有资料判断，并列出建议补充查阅或现场检查的项目；仍按四段结构输出：\n"
    "【故障原因分析】\n【排查步骤】\n【维修建议】\n【安全提示】\n"
    "4. 不要编造任何具体品牌、型号、数值或结论，不需要 [1] 引用；\n"
    "5. 只输出 JSON 数组：[{\"question\":\"...\",\"answer\":\"...\"}]，不要输出 markdown 代码块或任何解释。"
)

SECTION_HEADERS = ["【故障原因分析】", "【排查步骤】", "【维修建议】", "【安全提示】"]
# 可能出现的小标题别名（要求模型统一成以上四种，若生成别名则归一化）
HEADER_ALIASES = {
    "【故障原因】": "【故障原因分析】",
    "【可能原因】": "【故障原因分析】",
    "【原因分析】": "【故障原因分析】",
    "【可能的故障原因】": "【故障原因分析】",
    "【排查与处理建议】": "【排查步骤】",
    "【检查步骤】": "【排查步骤】",
    "【维修方案】": "【维修建议】",
    "【处理建议】": "【维修建议】",
}


def db():
    env_file = AI_SERVICE_DIR / ".env"
    env = {}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return pymysql.connect(
        host=env.get("DB_HOST", "127.0.0.1"), port=int(env.get("DB_PORT", "3307")),
        user=env.get("DB_USER", "root"), password=env.get("DB_PASSWORD", ""),
        database=env.get("DB_NAME", "ai_ops"), charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
    )


def load_sources():
    conn = db()
    with conn.cursor() as cur:
        cur.execute("SELECT c.id, c.doc_id, c.chunk_index, c.content, d.title, d.source_type "
                    "FROM knowledge_chunk c JOIN knowledge_doc d ON d.id=c.doc_id WHERE c.tenant_id=1 ORDER BY c.doc_id, c.chunk_index")
        chunks = list(cur.fetchall())
        cur.execute("SELECT fault_name, doc_id, cause, solution, evidence FROM knowledge_triple "
                    "WHERE tenant_id=1 AND (cause IS NOT NULL OR solution IS NOT NULL) ORDER BY fault_name, id")
        triples = list(cur.fetchall())
        cur.execute("SELECT w.id, w.title, w.fault_type, w.description, w.repair_result, w.repair_hours, w.urgency, "
                    "d.name AS device_name, d.device_no, d.model, d.location "
                    "FROM work_order w LEFT JOIN device d ON d.id=w.device_id "
                    "WHERE w.tenant_id=1 AND w.status='已归档' AND w.repair_result IS NOT NULL AND w.repair_result<>'' ORDER BY w.id")
        orders = list(cur.fetchall())
        cur.execute("SELECT id, title FROM knowledge_doc WHERE tenant_id=1 ORDER BY id")
        doc_titles = {int(r["id"]): r["title"] for r in cur.fetchall()}
    conn.close()
    return chunks, triples, orders, doc_titles


def load_eval_questions():
    p = PROJECT_ROOT / ".runtime" / "eval_questions.json"
    if not p.exists():
        return []
    i1 = p.read_text(encoding="utf-8")
    try:
        data = json.loads(i1)
        return [q["question"] for q in data.get("questions", []) if q.get("question")]
    except Exception:
        return []


def call_llm(system_prompt: str, user_input: str, max_tokens: int = 3600) -> str:
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "temperature": 0.4,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_input}],
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"}
    last = None
    for attempt in range(3):
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=180)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            last = e
            time.sleep(2 + attempt * 2)
    raise last


def parse_json_array(raw: str):
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if "```" in text:
            text = text.rsplit("```", 1)[0]
    s, e = text.find("["), text.rfind("]")
    if s >= 0 and e > s:
        cand = text[s:e + 1]
        try:
            return json.loads(cand)
        except Exception:
            # 尝试修复中文引号/尾逗号
            cand2 = cand.replace("“", "\"").replace("”", "\"").replace("，", ",")
            cand2 = re.sub(r",\s*([}\]])", r"\1", cand2)
            try:
                return json.loads(cand2)
            except Exception:
                return []
    return []


def normalize_answer(ans: str) -> str:
    ans = (ans or "").strip()
    ans = ans.replace("**", "")
    for k, v in HEADER_ALIASES.items():
        ans = ans.replace(k, v)
    return ans


def bigrams(text: str):
    t = re.sub(r"[\s，。？！、；：,.?!;:\"'“”‘’（）()\[\]【】《》\-—_0-9a-zA-Z]", "", text or "")
    return {t[i:i + 2] for i in range(len(t) - 1)} if len(t) >= 2 else {t}


def jaccard(a: str, b: str) -> float:
    A, B = bigrams(a), bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


_NUM_UNIT_RE = re.compile(r"(SP-\d+|SV-\d+|\d+(?:\.\d+)?\s*(?:MPa|℃|°C|mm/s|mm|kW|kWh|m³/min|m³|r/min|Hz|kV|V|A|小时|分钟|个月|天|年|次|级|号|条|台|%))")


def numeric_grounded(answer: str, context: str) -> bool:
    """答案里的备件编号/带单位数字必须能在给定上下文找到（数字部分匹配即可），防模型编造参数。"""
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


def build_rag_user_input(question: str, context_lines: list, device_line: str = "未识别到具体设备",
                          metrics_line: str = "无", graph_lines: list = None) -> str:
    lines = [f"【用户问题】{question}", f"【知识库改写查询】{question}", f"【设备信息】{device_line}", f"【运行参数】{metrics_line}"]
    if graph_lines:
        lines.append("【知识图谱关联（Neo4j）】")
        lines.extend(graph_lines)
    lines.append("【知识片段】")
    lines.extend(context_lines)
    lines.append("请依据上述资料给出诊断建议。")
    return "\n".join(lines)


def validate_and_normalize(qa: dict, context: str, boundary: bool = False):
    """返回 (ok, question, answer, reason)"""
    if not isinstance(qa, dict):
        return False, "", "", "not_dict"
    q = str(qa.get("question") or "").strip()
    a = normalize_answer(str(qa.get("answer") or ""))
    if not (8 <= len(q) <= 95):
        return False, q, a, "q_len"
    if not (80 <= len(a) <= 650):
        return False, q, a, "a_len"
    missing = [h for h in SECTION_HEADERS if h not in a]
    if missing:
        return False, q, a, "missing_header:" + ",".join(missing)
    # 段落顺序检查
    pos = [a.find(h) for h in SECTION_HEADERS]
    if pos != sorted(pos):
        return False, q, a, "header_order"
    if not boundary:
        if "[1]" not in a:
            return False, q, a, "no_citation"
        if not numeric_grounded(a, context):
            return False, q, a, "ungrounded_number"
    else:
        reject_words = ["未记载", "未提及", "没有记载", "未说明", "无法依据", "资料不足", "没有相关", "无法判断", "不包含", "未提供"]
        if not any(w in a for w in reject_words):
            return False, q, a, "boundary_not_rejected"
    return True, q, a, "ok"


# ---------------- 生成任务 ----------------
def gen_chunk_task(chunk: dict, n: int):
    title, st, content = chunk["title"], chunk.get("source_type") or "资料", chunk["content"]
    ctx_lines = [f"[1] 《{title}》（{st}）：\n{content}"]
    user_input = (f"【资料】\n{ctx_lines[0]}\n\n请基于以上资料生成 {n} 个不同角度的问题与答案（优先故障排查/维修处理类，也可包含参数范围、制度规程类），"
                  f"输出 JSON 数组：")
    try:
        raw = call_llm(GEN_SYSTEM_DIAG, user_input, max_tokens=3800)
    except Exception as e:
        return {"source_type": "chunk", "source_id": chunk["id"], "items": [], "error": str(e), "raw_count": 0}
    arr = parse_json_array(raw)
    out = []
    for qa in arr[: n + 2]:
        ok, q, a, reason = validate_and_normalize(qa, content, boundary=False)
        if ok and qa.get("question") and len(out) < n:
            out.append({
                "source_type": "chunk", "source_id": int(chunk["id"]), "doc_title": title, "question": q, "answer": a,
                "user_input": build_rag_user_input(q, ctx_lines),
            })
    return {"source_type": "chunk", "source_id": chunk["id"], "items": out, "raw_count": len(arr),
            "valid": len(out), "error": None}


def gen_fault_task(fault: str, rows: list, n: int, doc_titles: dict):
    causes, solutions, evidences = [], [], []
    docs = set()
    for r in rows:
        if r.get("cause") and r["cause"] not in causes:
            causes.append(r["cause"].strip())
        if r.get("solution") and r["solution"] not in solutions:
            solutions.append(r["solution"].strip())
        if r.get("evidence") and r["evidence"] not in evidences:
            evidences.append(r["evidence"].strip())
        if r.get("doc_id") and int(r["doc_id"]) in doc_titles:
            docs.add(doc_titles[int(r["doc_id"])])
    context = (f"故障类型：{fault}\n可能原因：" + "；".join(causes[:10]) +
               "\n维修方案：" + "；".join(solutions[:10]) +
               (("\n参考文档：" + "、".join(sorted(docs))) if docs else ""))
    ctx_lines = [f"[1] 《{fault} 检修知识汇编》：\n{context}"]
    user_input = (f"【资料】\n{ctx_lines[0]}\n\n请基于以上资料，围绕故障「{fault}」生成 {n} 个不同故障现象/场景的问题与答案，"
                  f"输出 JSON 数组：")
    try:
        raw = call_llm(GEN_SYSTEM_DIAG, user_input, max_tokens=3800)
    except Exception as e:
        return {"source_type": "triple_fault", "source_id": fault, "items": [], "error": str(e), "raw_count": 0}
    arr = parse_json_array(raw)
    out = []
    for qa in arr[: n + 2]:
        ok, q, a, reason = validate_and_normalize(qa, context, boundary=False)
        if ok and len(out) < n:
            out.append({
                "source_type": "triple_fault", "source_id": fault, "doc_title": f"{fault} 检修知识汇编", "question": q, "answer": a,
                "user_input": build_rag_user_input(q, ctx_lines),
            })
    return {"source_type": "triple_fault", "source_id": fault, "items": out, "raw_count": len(arr),
            "valid": len(out), "error": None}


def gen_order_task(batch: list, n_per: int):
    """batch: 1~4 条工单；一次调用生成 len(batch)*n_per 条案例问答。"""
    blocks = []
    contexts = {}
    for i, o in enumerate(batch, start=1):
        dev = f"{o.get('device_name') or '未知设备'}（{o.get('device_no') or '无编号'}，型号 {o.get('model') or '未知'}，位置 {o.get('location') or '未知'}）"
        ctx = (f"设备：{dev}\n故障标题：{o['title']}\n故障现象：{o.get('description') or '无'}\n故障类型：{o.get('fault_type') or '未知'}"
               f"\n维修结果：{o['repair_result']}\n维修工时：{o.get('repair_hours') if o.get('repair_hours') is not None else '未知'} 小时")
        contexts[i] = ctx
        blocks.append(f"【案例 {i}】\n{ctx}")
    user_input = ("【历史维修工单】\n" + "\n\n".join(blocks) +
                  f"\n\n请为每个案例各生成 {n_per} 个不同角度的案例复用问答（问题要能体现该案例的现象与处理过程），"
                  f"输出 JSON 数组（元素包含 case, question, answer）：")
    try:
        raw = call_llm(GEN_SYSTEM_CASE, user_input, max_tokens=3200)
    except Exception as e:
        return {"source_type": "work_order", "source_id": batch[0]["id"], "items": [], "error": str(e), "raw_count": 0}
    arr = parse_json_array(raw)
    out = []
    cnt = Counter()
    for qa in arr:
        if not isinstance(qa, dict):
            continue
        ci = qa.get("case")
        if not isinstance(ci, int) or ci not in contexts:
            continue
        if cnt[ci] >= n_per:
            continue
        o = batch[ci - 1]
        ok, q, a, reason = validate_and_normalize(qa, contexts[ci], boundary=False)
        if ok:
            ctx_lines = [f"[1] 《历史维修工单：{o['title']}》：\n{contexts[ci]}"]
            dev_line = f"{o.get('device_name') or '未知设备'}（{o.get('device_no') or ''}），型号 {o.get('model') or '未知'}，位置 {o.get('location') or '未知'}，状态 正常"
            out.append({
                "source_type": "work_order", "source_id": int(o["id"]), "doc_title": f"历史维修工单：{o['title']}", "question": q, "answer": a,
                "user_input": build_rag_user_input(q, ctx_lines, device_line=dev_line),
            })
            cnt[ci] += 1
    return {"source_type": "work_order", "source_id": batch[0]["id"], "items": out, "raw_count": len(arr),
            "valid": len(out), "error": None}


def gen_boundary_task(chunk: dict, n: int):
    title, st, content = chunk["title"], chunk.get("source_type") or "资料", chunk["content"]
    ctx_lines = [f"[1] 《{title}》（{st}）：\n{content}"]
    user_input = (f"【知识片段】\n{ctx_lines[0]}\n\n请基于该片段构造 {n} 个「资料未记载、无法回答」的边界问题及四段式回答，输出 JSON 数组：")
    try:
        raw = call_llm(GEN_SYSTEM_BOUNDARY, user_input, max_tokens=3200)
    except Exception as e:
        return {"source_type": "boundary", "source_id": chunk["id"], "items": [], "error": str(e), "raw_count": 0}
    arr = parse_json_array(raw)
    out = []
    for qa in arr[: n + 2]:
        ok, q, a, reason = validate_and_normalize(qa, content, boundary=True)
        if ok and len(out) < n:
            out.append({
                "source_type": "boundary", "source_id": int(chunk["id"]), "doc_title": title, "question": q, "answer": a,
                "user_input": build_rag_user_input(q, ctx_lines),
            })
    return {"source_type": "boundary", "source_id": chunk["id"], "items": out, "raw_count": len(arr),
            "valid": len(out), "error": None}


def _first_clause(text: str, limit: int = 24) -> str:
    s = re.split(r"[，；。、,;]", (text or "").strip())[0].strip()
    if len(s) > limit:
        s = s[:limit].rstrip("，；。、,; ")
    return s


def _four_sections(cause: str, steps: str, fix: str, safety: str) -> str:
    return (f"【故障原因分析】\n{cause}\n【排查步骤】\n{steps}\n【维修建议】\n{fix}\n【安全提示】\n{safety}")


def gen_rule_samples(chunks, triples, orders, doc_titles):
    """无 LLM 费用的确定性数据构造：基于三元组 / 历史工单 / 知识切片原文模板生成四段式 SFT 样本。"""
    samples = []
    # 1) 单条三元组：「故障 + 原因 → 处理方案」
    templates_q = [
        "设备出现「{fault}」，如果是「{cause}」导致，应如何排查处理？",
        "「{fault}」怀疑是「{cause}」引起的，需要检查什么、怎么维修？",
        "排查「{fault}」时发现「{cause}」，接下来应该怎么处理？",
    ]
    for i, t in enumerate(triples):
        fault = (t.get("fault_name") or "").strip()
        cause = (t.get("cause") or "").strip()
        solution = (t.get("solution") or "").strip()
        if not (fault and (cause or solution)):
            continue
        title = doc_titles.get(int(t["doc_id"])) if t.get("doc_id") else None
        title = title or "设备运维知识库"
        cause_short = _first_clause(cause or fault, 22)
        q = templates_q[i % len(templates_q)].format(fault=fault, cause=cause_short)
        if len(q) > 68:
            q = f"「{fault}」若由「{cause_short}」引起，应如何排查处理？"
        ans = _four_sections(
            f"- 依据《{title}》，设备出现「{fault}」的可能原因之一是：{cause or '资料未单独说明'} [1]。",
            f"- 围绕「{cause_short}」检查相关部件、润滑/冷却/紧固状态与运行参数，确认故障现象与原因对应 [1]。",
            f"- {(solution or '按设备手册对应故障流程处理').rstrip('。；; ')} [1]。",
            "- 检修前按规程停机、断电、挂牌上锁并确认设备处于安全状态，试运行正常后再投入运行 [1]。",
        )
        context = f"故障类型：{fault}\n可能原因：{cause}\n维修方案：{solution}\n来源文档：{title}"
        samples.append({
            "source_type": "triple", "source_id": int(t.get("id") or i), "doc_title": title, "question": q, "answer": ans,
            "user_input": build_rag_user_input(q, [f"[1] 《{title}》：\n{context}"]),
        })

    # 2) 按故障聚合：多原因 + 多方案汇总
    by_fault = defaultdict(list)
    for t in triples:
        if t.get("cause") or t.get("solution"):
            by_fault[t.get("fault_name") or "其他故障"].append(t)
    group_templates = [
        "设备出现「{fault}」可能有哪些原因？分别应该怎么处理？",
        "现场遇到「{fault}」报警时，应按什么思路排查和维修？",
        "请总结「{fault}」的常见原因与对应维修方案。",
    ]
    for fi, (fault, rows) in enumerate(sorted(by_fault.items())):
        picked = []
        for r in rows:
            key = (r.get("cause") or "", r.get("solution") or "")
            if key not in [(p.get("cause") or "", p.get("solution") or "") for p in picked]:
                picked.append(r)
            if len(picked) >= 3:
                break
        if not picked:
            continue
        q = group_templates[fi % len(group_templates)].format(fault=fault)
        causes_line = "；".join([(p.get("cause") or "").strip() for p in picked if p.get("cause")])
        sols_line = "；".join([f"{k + 1}) {(p.get('solution') or '').strip()}" for k, p in enumerate(picked) if p.get("solution")])
        titles = sorted({doc_titles.get(int(p["doc_id"])) for p in picked if p.get("doc_id") in doc_titles})
        title = titles[0] if titles else f"{fault} 检修知识汇编"
        ans = _four_sections(
            f"- {causes_line} [1]。",
            f"- 对照上述可能原因逐项检查设备状态、运行参数与相关部件，确认具体原因后再处理 [1]。",
            f"- {sols_line} [1]。",
            "- 检修前停机断电、挂牌上锁并确认设备安全，处理完成后试运行确认 [1]。",
        )
        context = f"故障类型：{fault}\n可能原因：{causes_line}\n维修方案：{sols_line}"
        samples.append({
            "source_type": "triple_group", "source_id": fault, "doc_title": title, "question": q, "answer": ans,
            "user_input": build_rag_user_input(q, [f"[1] 《{title}》：\n{context}"]),
        })

    # 3) 历史工单案例复用（每条 3 个问法）
    case_templates = [
        "历史工单中{device}出现「{title}」是怎么发现原因并处理的？",
        "{device}出现「{fault_type}」（{title}）时应如何排查处理？",
        "请复盘历史案例：{device}「{title}」，当时的故障现象和处理过程是什么？",
    ]
    for oi, o in enumerate(orders):
        title0 = (o.get("title") or "设备故障").strip()
        ft = (o.get("fault_type") or "设备故障").strip()
        dev = (o.get("device_name") or "设备").strip()
        desc = (o.get("description") or "").strip()
        rep = (o.get("repair_result") or "").strip()
        hours = o.get("repair_hours")
        ctx = (f"设备：{dev}（{o.get('device_no') or '无编号'}，型号 {o.get('model') or '未知'}，位置 {o.get('location') or '未知'}）\n"
               f"故障标题：{title0}\n故障现象：{desc}\n故障类型：{ft}\n维修结果：{rep}\n维修工时：{hours if hours is not None else '未知'} 小时")
        dev_line = f"{dev}（{o.get('device_no') or ''}），型号 {o.get('model') or '未知'}，位置 {o.get('location') or '未知'}，状态 正常"
        for k in range(3):
            q = case_templates[k].format(title=title0, device=dev, fault_type=ft)
            ans = _four_sections(
                f"- 依据历史工单，{dev}出现「{title0}」（故障类型：{ft}），现象为：{desc or '资料未详述'} [1]。",
                "- 结合故障现象核对设备状态、报警信息与相关部件（润滑、紧固、冷却或电气回路），定位具体故障点 [1]。",
                f"- {(rep or '按设备手册对应故障流程处理').rstrip('。；; ')}；处理完成后试运行并复测确认 [1]。",
                "- 检修前停机断电、挂牌上锁并确认设备安全，佩戴必要劳保用品 [1]。",
            )
            samples.append({
                "source_type": "work_order", "source_id": int(o["id"]), "doc_title": f"历史维修工单：{title0}", "question": q, "answer": ans,
                "user_input": build_rag_user_input(q, [f"[1] 《历史维修工单：{title0}》：\n{ctx}"], device_line=dev_line),
            })

    # 4) 知识切片章节问答（解析 markdown 标题 + 段落要点）
    def chunk_sections(content: str):
        lines = (content or "").splitlines()
        out, cur_head, buf = [], None, []
        for raw in lines:
            s = raw.strip()
            if not s:
                continue
            if s.startswith("#"):
                if buf:
                    out.append((cur_head or "概述", " ".join(buf)))
                cur_head = re.sub(r"^#+\s*", "", s).strip()
                buf = []
            else:
                buf.append(s)
        if buf:
            out.append((cur_head or "概述", " ".join(buf)))
        return out

    for c in chunks:
        title = c["title"]
        st = c.get("source_type") or "资料"
        secs = chunk_sections(c["content"])
        if not secs:
            continue
        for si, (head, body) in enumerate(secs[:2]):
            topic = re.sub(r"^[一二三四五六七八九十]+、", "", head)
            topic = re.sub(r"^\d+[\.、]\s*", "", topic).strip()[:26]
            if not topic:
                topic = "相关规定"
            q = f"《{title}》中关于「{topic}」有哪些规定或要求？"
            excerpt = body[:300].rstrip("；。 ")
            ans = _four_sections(
                f"- 依据《{title}》「{topic}」：{excerpt} [1]。",
                "- 对照上述规定检查设备实际状态、运行参数与记录，确认是否存在偏离 [1]。",
                "- 发现不符合要求时，按该手册/规程的相应处理流程整改并复测确认 [1]。",
                "- 检查或调整前执行停机断电、挂牌上锁并确认设备安全 [1]。",
            )
            samples.append({
                "source_type": "chunk_section", "source_id": int(c["id"]), "doc_title": title, "question": q, "answer": ans,
                "user_input": build_rag_user_input(q, [f"[1] 《{title}》（{st}）：\n{c['content']}"]),
            })

    # 5) 边界拒答样本（资料未记载的问题）
    boundary_questions = [
        "空压机站空压机的采购价格和供应商联系电话是多少？",
        "厂区空压站每天的耗电量和年度电费大概是多少？",
        "数控车床主轴电机的生产厂家和出厂编号是什么？",
        "离心泵配套电机在厂里的资产编号和采购日期是哪天？",
        "注塑机液压油的品牌和当前采购单价是多少？",
        "冷却塔风机控制柜是谁负责维护的，联系电话多少？",
        "设备振动传感器采用什么通信协议和采样频率？",
        "厂区光伏板安装面积和年度发电收益是多少？",
        "皮带输送机滚筒轴承上次是哪家外委单位更换的？",
        "空压机的噪声检测报告编号和检测日期是什么？",
        "车间设备备件的年度预算总额是多少？",
        "除尘器布袋的生产批次和质保截止日期是什么？",
    ]
    reject_tpl = ("【故障原因分析】\n- 现有知识片段未记载「{topic}」相关的信息，无法依据资料判断 [1]。\n"
                  "【排查步骤】\n- 建议查阅设备随机资料、采购合同、铭牌或联系设备厂家/管理部门确认；如需现场判断，请补充设备型号、编号与配置清单。\n"
                  "【维修建议】\n- 资料不足时不要臆测品牌、型号、价格或参数，待信息补充后再按规程处理。\n"
                  "【安全提示】\n- 涉及电气或带压部件检查时，应由具备资质人员按规程停机断电后作业 [1]。")
    for bi, q in enumerate(boundary_questions):
        c = chunks[bi % len(chunks)]
        title, st = c["title"], c.get("source_type") or "资料"
        ans = reject_tpl.format(topic=q.replace("是多少？", "").replace("是什么？", "").replace("是哪天？", "").replace("多少？", "")[:24])
        samples.append({
            "source_type": "boundary", "source_id": int(c["id"]), "doc_title": title, "question": q, "answer": ans,
            "user_input": build_rag_user_input(q, [f"[1] 《{title}》（{st}）：\n{c['content']}"]),
        })
    return samples


def probe_llm():
    try:
        txt = call_llm("你是助手。", "只回复：pong", max_tokens=8)
        return bool(txt)
    except Exception as e:
        print(f"[WARN] LLM 数据生成探测失败（{e}），自动回退 rule 规则模式（无需 API 费用）")
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunk-per", type=int, default=10, help="每个知识切片生成问答数")
    ap.add_argument("--fault-per", type=int, default=10, help="每类故障生成问答数")
    ap.add_argument("--order-per", type=int, default=2, help="每条历史工单生成问答数")
    ap.add_argument("--boundary", type=int, default=16, help="边界拒答样本数")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out-dir", default=str(HERE / "data"))
    ap.add_argument("--smoke", action="store_true", help="冒烟：只生成少量样本检查流水线")
    ap.add_argument("--mode", choices=["auto", "llm", "rule"], default="auto",
                    help="auto=LLM 可用则用 LLM 否则自动回退 rule；rule=纯本地规则构造（零 API 费用）；llm=强制调用 LLM")
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sys.stdout.reconfigure(encoding="utf-8")

    chunks, triples, orders, doc_titles = load_sources()
    eval_qs = load_eval_questions()
    print(f"数据源：切片 {len(chunks)}，三元组 {len(triples)}，已归档工单 {len(orders)}，评测题 {len(eval_qs)}（用于去重）")

    t0 = time.time()
    errors = []
    tasks_kind = []
    if args.mode == "rule":
        use_llm = False
    elif args.mode == "llm":
        use_llm = True
    else:
        use_llm = probe_llm()

    if use_llm:
        mode_used = "llm"
        by_fault = defaultdict(list)
        for t in triples:
            by_fault[t["fault_name"]].append(t)
        if args.smoke:
            tasks_kind.append(("chunk", chunks[0], 2))
            f0 = sorted(by_fault.keys())[0]
            tasks_kind.append(("fault", f0, by_fault[f0], 2))
            tasks_kind.append(("order", orders[:1], 2))
            tasks_kind.append(("boundary", chunks[2], 2))
        else:
            for c in chunks:
                tasks_kind.append(("chunk", c, args.chunk_per))
            for fault in sorted(by_fault.keys()):
                tasks_kind.append(("fault", fault, by_fault[fault], args.fault_per))
            for i in range(0, len(orders), 4):
                tasks_kind.append(("order", orders[i:i + 4], args.order_per))
            for c in chunks[:min(len(chunks), args.boundary)]:
                tasks_kind.append(("boundary", c, 1))

        print(f"共 {len(tasks_kind)} 个 LLM 生成任务，并发 {args.workers}…")
        results = []

        def run_task(tk):
            kind = tk[0]
            try:
                if kind == "chunk":
                    return gen_chunk_task(tk[1], tk[2])
                if kind == "fault":
                    return gen_fault_task(tk[1], tk[2], tk[3], doc_titles)
                if kind == "order":
                    return gen_order_task(tk[1], tk[2])
                if kind == "boundary":
                    return gen_boundary_task(tk[1], tk[2])
            except Exception as e:
                return {"source_type": kind, "source_id": None, "items": [], "error": str(e), "raw_count": 0}

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(run_task, tk) for tk in tasks_kind]
            for i, f in enumerate(futs, 1):
                r = f.result()
                results.append(r)
                if r.get("error"):
                    errors.append((r.get("source_type"), r.get("source_id"), r["error"]))
                if i % 10 == 0 or i == len(futs):
                    print(f"  进度 {i}/{len(futs)}，累计有效样本 {sum(len(x['items']) for x in results)}，耗时 {time.time() - t0:.1f}s")

        raw_samples = []
        for r in results:
            raw_samples.extend(r["items"])
        print(f"LLM 原始可用样本（结构/防幻觉校验后）：{len(raw_samples)}；失败任务 {len(errors)}")
    else:
        mode_used = "rule"
        if args.mode == "auto":
            print("→ 使用 rule 规则模式生成（无需 LLM API 费用，全部内容来自项目知识切片 / 三元组 / 历史工单）")
        raw_samples = gen_rule_samples(chunks, triples, orders, doc_titles)
        if args.smoke:
            raw_samples = raw_samples[:30]
        # 规则样本同样做结构/数值落地校验
        checked = []
        for s in raw_samples:
            ok, q, a, reason = validate_and_normalize({"question": s["question"], "answer": s["answer"]},
                                                      s["user_input"], boundary=(s["source_type"] == "boundary"))
            if ok:
                s["question"], s["answer"] = q, a
                checked.append(s)
        print(f"rule 规则模式原始样本 {len(raw_samples)}，通过结构/数值/防幻觉校验 {len(checked)}")
        raw_samples = checked

    # 去重：先与评测题去重，再与已收样本去重
    kept, dropped_eval, dropped_dup, dropped_boundary_dup = [], 0, 0, 0
    seen_q = []
    for s in raw_samples:
        q = s["question"]
        max_eval = max((jaccard(q, eq) for eq in eval_qs), default=0.0)
        if max_eval >= 0.65:
            dropped_eval += 1
            continue
        if any(jaccard(q, sq) >= 0.78 for sq in seen_q):
            dropped_dup += 1
            continue
        seen_q.append(q)
        kept.append(s)
    print(f"去重后样本 {len(kept)} 条（与评测题高相似剔除 {dropped_eval}，生成间重复剔除 {dropped_dup}）")

    # 打乱（分层：按来源类型 + 固定种子）
    rng = random.Random(args.seed)
    by_type = defaultdict(list)
    for s in kept:
        by_type[s["source_type"]].append(s)
    train, val = [], []
    for st, items in by_type.items():
        rng.shuffle(items)
        n_val = max(1, int(round(len(items) * 0.1))) if len(items) >= 5 else 0
        val.extend(items[:n_val])
        train.extend(items[n_val:])
    rng.shuffle(train)
    rng.shuffle(val)

    def to_record(s):
        return {
            "system": SYSTEM_PROMPT,
            "conversations": [
                {"from": "human", "value": s["user_input"]},
                {"from": "gpt", "value": s["answer"]},
            ],
            "meta": {"sourceType": str(s["source_type"]), "sourceId": str(s["source_id"]), "docTitle": str(s.get("doc_title", "")),
                     "question": str(s["question"])},
        }

    (out_dir / "train.json").write_text("\n".join(json.dumps(to_record(s), ensure_ascii=False) for s in train) + "\n", encoding="utf-8")
    (out_dir / "val.json").write_text("\n".join(json.dumps(to_record(s), ensure_ascii=False) for s in val) + "\n", encoding="utf-8")

    dataset_info = {
        "aiops_sft": {
            "file_name": "train.json",
            "formatting": "sharegpt",
            "columns": {"messages": "conversations", "system": "system"},
            "tags": {"role_tag": "from", "content_tag": "value", "user_tag": "human", "assistant_tag": "gpt"},
        },
        "aiops_val": {
            "file_name": "val.json",
            "formatting": "sharegpt",
            "columns": {"messages": "conversations", "system": "system"},
            "tags": {"role_tag": "from", "content_tag": "value", "user_tag": "human", "assistant_tag": "gpt"},
        },
    }
    (out_dir / "dataset_info.json").write_text(json.dumps(dataset_info, ensure_ascii=False, indent=2), encoding="utf-8")

    stats = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "llm": settings.llm_model, "mode": mode_used,
        "sources": {"chunks": len(chunks), "triples": len(triples), "archivedOrders": len(orders), "evalQuestions": len(eval_qs)},
        "tasks": len(tasks_kind), "failedTasks": len(errors), "rawValidSamples": len(raw_samples),
        "droppedEvalSimilar": dropped_eval, "droppedDuplicate": dropped_dup,
        "kept": len(kept), "train": len(train), "val": len(val),
        "bySourceType": dict(Counter(s["source_type"] for s in kept)),
        "trainBySourceType": dict(Counter(s["source_type"] for s in train)),
        "valBySourceType": dict(Counter(s["source_type"] for s in val)),
        "elapsedSec": round(time.time() - t0, 1),
        "errors": [{"type": a, "id": b, "error": c[:160]} for a, b, c in errors[:10]],
    }
    (out_dir / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    # 预览（前 3 条 human/gpt 摘要）
    preview = ["# SFT 数据集预览（前 3 条）\n"]
    for i, s in enumerate(train[:3], 1):
        preview.append(f"## 样本 {i}｜来源 {s['source_type']}｜问题：{s['question']}\n\n```text\n{s['user_input'][:900]}\n...\n```\n\n**回答**\n\n```text\n{s['answer']}\n```\n")
    (out_dir / "preview.md").write_text("\n".join(preview), encoding="utf-8")

    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"输出目录：{out_dir}")


if __name__ == "__main__":
    main()