# -*- coding: utf-8 -*-
"""反思与生成 Agent：
- 对检索片段去重、按来源编号，结合设备运行参数生成维修建议；
- 优先使用 LangChain + LLM 生成（带引用编号）；
- 未配置 LLM_API_KEY 或调用失败时，降级为知识库抽取式生成，保证离线可演示。
"""
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..llm import get_llm
from .query_rewrite import RewriteResult
from .retriever import RetrievalResult

logger = logging.getLogger("aiops.agent.generator")


@dataclass
class GenerationResult:
    answer: str
    citations: List[Dict[str, Any]]
    mode: str
    reflected: bool = False


def _metric_flag(metric: Dict[str, Any]) -> str:
    key = str(metric.get("metric_key") or "")
    try:
        val = float(metric.get("metric_value"))
    except (TypeError, ValueError):
        return ""
    if key == "vibration":
        return "严重偏高" if val > 7.1 else ("偏高" if val > 4.5 else "")
    if key == "exhaust_temp":
        return "超温报警" if val > 105 else ("偏高" if val > 100 else "")
    if key == "bearing_temp":
        return "偏高" if val > 75 else ""
    if key == "oil_temp":
        return "偏高" if val > 60 else ""
    if key == "motor_temp":
        return "偏高" if val > 75 else ""
    if key == "gearbox_temp":
        return "偏高" if val > 70 else ""
    if key == "cabinet_temp":
        return "偏高" if val > 45 else ""
    if key == "phase_temp":
        return "偏高" if val > 70 else ""
    if key == "differential_pressure":
        return "偏高" if val > 1500 else ""
    if key in ("oil_pressure", "outlet_pressure"):
        return "偏低" if val < 0.25 else ""
    return ""


def _format_metrics(metrics: List[Dict[str, Any]]) -> str:
    if not metrics:
        return "暂无该设备的实时运行参数。"
    parts = []
    for m in metrics:
        val = m.get("metric_value")
        val_str = f"{val:g}" if isinstance(val, (int, float)) else str(val)
        flag = _metric_flag(m)
        parts.append(f"{m.get('metric_name')} {val_str} {m.get('unit') or ''}{('（' + flag + '）') if flag else ''}".replace("  ", " "))
    return "；".join(parts)


def _build_citations(chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    citations = []
    for i, c in enumerate(chunks, start=1):
        citations.append({
            "index": i,
            "docId": c.get("doc_id"),
            "title": c.get("title"),
            "sourceType": c.get("source_type"),
            "chunkIndex": c.get("chunk_index"),
            "content": (c.get("content") or "")[:400],
            "score": round(float(c.get("score", 0.0)), 4),
            "hybridScore": round(float(c.get("hybrid_score", 0.0)), 4),
            "graphBoost": c.get("graph_boost"),
        })
    return citations


def _dedup_append(bucket: List[Dict[str, str]], text: str, ref: str, heading: str = ""):
    text = text.strip(" ：:；;。")
    if len(text) < 4:
        return
    if any(text in item["text"] or item["text"] in text for item in bucket):
        return
    label = f"{heading}：" if heading and heading not in text else ""
    bucket.append({"text": label + text, "ref": ref})


def _extract_sections(chunks: List[Dict[str, Any]]):
    causes: List[Dict[str, str]] = []
    steps: List[Dict[str, str]] = []
    suggestions: List[Dict[str, str]] = []
    safety: List[Dict[str, str]] = []

    for ci, c in enumerate(chunks[:3], start=1):
        ref = f"[{ci}]"
        heading = ""
        for raw in (c.get("content") or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                heading = re.sub(r"^#+\s*", "", line).strip()
                continue
            segments = [s.strip() for s in re.split(r"[。；]", line) if s.strip()]
            for seg in segments:
                if "可能原因" in seg:
                    _dedup_append(causes, seg.split("：", 1)[-1] if "：" in seg else seg, ref, heading)
                elif "排查步骤" in seg:
                    _dedup_append(steps, seg.split("：", 1)[-1] if "：" in seg else seg, ref, heading)
                elif "处理方案" in seg or seg.startswith("处理：") or seg.startswith("处理:"):
                    _dedup_append(suggestions, seg.split("：", 1)[-1] if "：" in seg else seg, ref, heading)
                elif "安全提示" in seg or "安全注意" in seg:
                    _dedup_append(safety, seg.split("：", 1)[-1] if "：" in seg else seg, ref)
                elif "检查发现" in seg and len(causes) < 6:
                    _dedup_append(causes, seg, ref, heading)
    return causes[:4], steps[:4], suggestions[:4], safety[:3]


def _strip_invalid_refs(text: str, max_index: int) -> str:
    """剔除模型编造的超出检索结果范围的 [n] 引用（防止伪造引用编号）。"""
    def _rep(m):
        n = int(m.group(1))
        return m.group(0) if 1 <= n <= max_index else ""
    return re.sub(r"\[(\d+)\]", _rep, text)


def validate_draft(text: str, citations: List[Dict[str, Any]]) -> List[str]:
    """对初稿进行结构与引用真实性校验，返回发现的问题列表（空列表表示通过）。"""
    issues: List[str] = []
    if not text or len(text.strip()) < 20:
        return ["回答内容为空或过短"]
    max_idx = len(citations)
    for m in re.finditer(r"\[(\d+)\]", text):
        n = int(m.group(1))
        if n < 1 or (max_idx > 0 and n > max_idx):
            issues.append(f"引用了不存在的资料编号 [{n}]（有效编号 1~{max_idx}）")
            break
    # 明确的资料不足拒答属于合规行为，不强制四段式
    refusal = any(k in text for k in ("资料不足", "资料中没有", "无法从现有资料", "知识库中未找到", "不足以判断"))
    if citations and not refusal:
        missing = []
        for key, label in (("故障原因", "故障原因分析"), ("排查", "排查步骤"), ("维修建议", "维修建议"), ("安全", "安全提示")):
            if key not in text:
                missing.append(label)
        if len(missing) >= 2:
            issues.append("缺少必要的诊断段落：" + "、".join(missing))
        if not re.search(r"\[\d+\]", text):
            issues.append("正文缺少 [n] 形式的引用来源标注")
    return issues


def _postprocess_llm_text(text: str, citations: List[Dict[str, Any]]) -> str:
    """整理大模型输出：去掉 Markdown 标记、剔除伪造引用编号；若模型未标注 [n] 则在末尾补上参考来源。"""
    text = (text or "").strip()
    # Markdown 标题 -> 【标题】，去掉加粗/行内代码符号，保证与抽取式输出风格一致
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*(.+?)\s*#*\s*$", lambda m: f"【{m.group(1).strip()}】", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    if citations:
        text = _strip_invalid_refs(text, len(citations))
    if not re.search(r"\[\d+\]", text):
        lines = ["", "", "参考来源："]
        for c in citations[:5]:
            lines.append(f"[{c['index']}] 《{c.get('title') or '未知文档'}》（{c.get('sourceType') or '知识库'}）")
        text = text + "\n".join(lines)
    return text


class ReflectionGenerationAgent:

    def build_llm_input(self, question: str, rewrite: RewriteResult, retrieval: RetrievalResult) -> str:
        lines = [f"【用户问题】{question}", f"【知识库改写查询】{rewrite.rewritten_query}"]
        if retrieval.device:
            d = retrieval.device
            lines.append(
                f"【设备信息】{d.get('name')}（{d.get('device_no')}），型号 {d.get('model') or '未知'}，"
                f"位置 {d.get('location') or '未知'}，状态 {d.get('status') or '未知'}，累计运行 {d.get('run_hours') or 0} 小时"
            )
        else:
            lines.append("【设备信息】未识别到具体设备")
        lines.append(f"【运行参数】{_format_metrics(retrieval.metrics)}")
        if retrieval.graph_facts:
            lines.append("【知识图谱关联（Neo4j）】")
            for f in retrieval.graph_facts[:12]:
                lines.append(f"- {f.get('subject')} —{f.get('relation')}→ {f.get('object')}")
        lines.append("【知识片段】")
        for i, c in enumerate(retrieval.chunks, start=1):
            lines.append(f"[{i}] 《{c.get('title')}》（{c.get('source_type')}）：\n{c.get('content')}")
        lines.append("请依据上述资料给出诊断建议。")
        return "\n".join(lines)

    def extractive_answer(self, question: str, retrieval: RetrievalResult) -> str:
        causes, steps, suggestions, safety = _extract_sections(retrieval.chunks)
        out: List[str] = []
        out.append(f"根据知识库检索结果，对「{question}」的初步诊断如下：")

        out.append("\n【设备与运行参数】")
        if retrieval.device:
            d = retrieval.device
            out.append(
                f"- {d.get('name')}（{d.get('device_no')}），型号 {d.get('model') or '未知'}，"
                f"位置 {d.get('location') or '未知'}，状态 {d.get('status') or '未知'}"
            )
            out.append(f"- {_format_metrics(retrieval.metrics)}")
        else:
            out.append("- 未识别到具体设备，请补充设备名称或编号（如“3号空压机”）；以下为通用文本知识建议。")
            if retrieval.metrics:
                out.append(f"- {_format_metrics(retrieval.metrics)}")

        out.append("\n【知识图谱关联】")
        if retrieval.graph_facts:
            for f in retrieval.graph_facts[:8]:
                out.append(f"- {f.get('subject')} —{f.get('relation')}→ {f.get('object')}")
        else:
            out.append("- 暂无图谱关联（图谱未连接或未匹配到实体），以下结果基于向量检索。")

        out.append("\n【可能的故障原因】")
        if causes:
            for i, item in enumerate(causes, start=1):
                out.append(f"{i}. {item['text']} {item['ref']}")
        elif retrieval.chunks:
            snippet = re.sub(r"\s+", " ", retrieval.chunks[0].get("content", ""))[:160]
            out.append(f"1. 知识库相关内容：{snippet}… [1]")
        else:
            out.append("1. 知识库暂无匹配内容，建议补充设备手册或历史工单。")

        out.append("\n【排查与处理建议】")
        merged = []
        for item in steps:
            merged.append(("排查", item))
        for item in suggestions:
            merged.append(("处理", item))
        if merged:
            for i, (tag, item) in enumerate(merged[:6], start=1):
                out.append(f"{i}. [{tag}] {item['text']} {item['ref']}")
        elif retrieval.chunks:
            out.append("1. 请参考下方引用片段，按手册步骤逐项排查。")
        else:
            out.append("1. 暂无可用建议。")

        if safety:
            out.append("\n【安全提示】")
            for item in safety:
                out.append(f"- {item['text']} {item['ref']}")

        out.append(
            f"\n（说明：本次为知识库抽取式生成，共检索命中 {len(retrieval.chunks)} 条知识片段；配置 LLM_API_KEY 后可切换为大模型生成。）"
        )
        return "\n".join(out)

    def reflect_if_needed(self, question: str, rewrite: RewriteResult, retrieval: RetrievalResult,
                          draft: str, citations: List[Dict[str, Any]]) -> tuple[str, bool]:
        """反思闭环：校验初稿的段落结构与引用编号；不通过时带问题清单回炉修正一次。"""
        issues = validate_draft(draft, citations)
        if not issues:
            return draft, False
        llm = get_llm()
        user_input = self.build_llm_input(question, rewrite, retrieval)
        repair_input = (
            f"{user_input}\n\n【上一版草稿（审核未通过，请修正）】\n{draft}\n\n"
            f"【审核发现的问题】\n" + "\n".join(f"- {i}" for i in issues)
            + f"\n请重新输出修正后的完整回答。正文引用编号必须且只能是 [1]~[{len(citations)}]，"
              "对应上方【知识片段】的顺序编号，不得编造编号。"
        )
        revised = llm.complete_with_prompt(llm.system_prompt, repair_input)
        if revised:
            before_cnt = len(issues)
            after_cnt = len(validate_draft(revised, citations))
            if after_cnt <= before_cnt and len(revised.strip()) >= 20:
                logger.info("反思修正完成：问题数 %d -> %d", before_cnt, after_cnt)
                return revised, True
        return draft, False

    def generate(self, question: str, rewrite: RewriteResult, retrieval: RetrievalResult) -> GenerationResult:
        citations = _build_citations(retrieval.chunks)
        llm = get_llm()
        if llm.available:
            user_input = self.build_llm_input(question, rewrite, retrieval)
            text = llm.complete(user_input)
            if text:
                text, reflected = self.reflect_if_needed(question, rewrite, retrieval, text, citations)
                return GenerationResult(
                    answer=_postprocess_llm_text(text, citations), citations=citations,
                    mode=llm.mode + ("+反思修正" if reflected else ""), reflected=reflected,
                )
            mode = "extractive-fallback（LLM 调用失败）"
        else:
            mode = "extractive-fallback（未配置 LLM_API_KEY）"
        answer = self.extractive_answer(question, retrieval)
        return GenerationResult(answer=answer, citations=citations, mode=mode)

    def generate_extractive(self, question: str, retrieval: RetrievalResult) -> GenerationResult:
        """强制走知识库抽取式生成（不调用 LLM），用于与大模型生成做同题对比。"""
        citations = _build_citations(retrieval.chunks)
        return GenerationResult(answer=self.extractive_answer(question, retrieval), citations=citations, mode="extractive（抽取式·对比模式）")