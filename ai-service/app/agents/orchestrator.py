# -*- coding: utf-8 -*-
"""显式多 Agent 编排器（Orchestrator）。

把原先在主入口中线性调用的三个 Agent 收敛为可解释的状态机轮转：

    任务规划 → 查询重写 → 路由决策 → 混合检索（图谱 + 向量 + 结构化参数）
      → 生成初稿 → 反思校验 ──通过──────────────→ 后处理 → 输出审计
                       └─不通过→ 回炉修正（最多 1 轮）→ 复核 ─┤
                       └─LLM 不可用/失败/空输出 → 抽取式降级兜底

每一步写入 `agent_trace`（步骤序号、Agent 名称、动作、状态、耗时、摘要、决策依据），
同时汇总为 `orchestration`（模式、轮转轮数、是否触发反思、是否降级、是否需要人工复核）。
该轨迹随 /ai/ask 与 /ai/ask/stream 的 meta/done 返回，供前端展示与答辩讲解。
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..llm import get_llm
from .generator import ReflectionGenerationAgent, _build_citations, _postprocess_llm_text, validate_draft
from .query_rewrite import QueryRewriteAgent
from .retriever import HybridRetrievalAgent

logger = logging.getLogger("aiops.agent.orchestrator")

PATTERN = "Plan → Rewrite → Route → Hybrid-Retrieve → Generate → Review ⇄ Reflection → Audit"


@dataclass
class AgentStep:
    seq: int
    agent: str
    action: str
    status: str
    round: int
    duration_ms: int
    summary: str
    decision: str = ""
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seq": self.seq,
            "agent": self.agent,
            "action": self.action,
            "status": self.status,
            "round": self.round,
            "duration_ms": self.duration_ms,
            "summary": self.summary,
            "decision": self.decision,
            "details": self.details,
        }


@dataclass
class AgentContext:
    question: str
    device_id: Optional[int]
    top_k: int
    force_extractive: bool
    started_at: float
    rewrite: Any = None
    retrieval: Any = None
    citations: List[Dict[str, Any]] = field(default_factory=list)
    route_plan: List[str] = field(default_factory=list)
    trace: List[AgentStep] = field(default_factory=list)
    next_seq: int = 1
    reflection_triggered: bool = False
    fallback: bool = False
    needs_human_review: bool = False
    reflection_rounds: int = 0
    mode: str = ""


@dataclass
class OrchestrationResult:
    answer: str
    citations: List[Dict[str, Any]]
    mode: str
    reflected: bool
    rewrite: Any
    retrieval: Any
    trace: List[AgentStep]
    orchestration: Dict[str, Any]

    @property
    def agent_trace(self) -> List[Dict[str, Any]]:
        return [s.to_dict() for s in self.trace]


class AgentOrchestrator:

    def __init__(self,
                 rewrite_agent: Optional[QueryRewriteAgent] = None,
                 retrieval_agent: Optional[HybridRetrievalAgent] = None,
                 generation_agent: Optional[ReflectionGenerationAgent] = None,
                 max_reflection_rounds: int = 1):
        self.rewrite_agent = rewrite_agent or QueryRewriteAgent()
        self.retrieval_agent = retrieval_agent or HybridRetrievalAgent()
        self.generation_agent = generation_agent or ReflectionGenerationAgent()
        self.max_reflection_rounds = max_reflection_rounds

    # ------------------------------------------------------------------ 轨迹辅助
    def _record(self, ctx: AgentContext, agent: str, action: str, status: str, t0: float,
                summary: str, decision: str = "", details: Optional[Dict[str, Any]] = None,
                round_no: int = 1) -> AgentStep:
        step = AgentStep(
            seq=ctx.next_seq,
            agent=agent,
            action=action,
            status=status,
            round=round_no,
            duration_ms=max(0, int((time.perf_counter() - t0) * 1000)),
            summary=summary,
            decision=decision,
            details=details or {},
        )
        ctx.trace.append(step)
        ctx.next_seq += 1
        return step

    def trace_dicts(self, ctx: AgentContext) -> List[Dict[str, Any]]:
        return [s.to_dict() for s in ctx.trace]

    def meta(self, ctx: AgentContext) -> Dict[str, Any]:
        """返回当前编排状态摘要（prepare 后可用于 meta 预览，finalize 后为完整摘要）。"""
        fallback = ctx.fallback
        needs = ctx.needs_human_review
        if not ctx.mode:
            summary = "已完成检索与路由，等待生成"
        elif "extractive" in ctx.mode:
            summary = "知识库抽取式生成完成（跳过 LLM 反思循环）"
        elif fallback:
            summary = "LLM 不可用或生成失败，已降级为知识库抽取式回答"
        elif ctx.reflection_triggered:
            summary = "初稿触发反思回炉" + ("，修正稿仍需人工复核" if needs else "，修正后通过校验")
        elif needs:
            summary = "初稿校验存在问题，已保留较优稿并标记人工复核"
        else:
            summary = "初稿一次通过结构与引用校验"
        return {
            "pattern": PATTERN,
            "max_reflection_rounds": self.max_reflection_rounds,
            "reflection_rounds": ctx.reflection_rounds,
            "reflection_triggered": ctx.reflection_triggered,
            "fallback": fallback,
            "needs_human_review": needs,
            "route_plan": list(ctx.route_plan),
            "summary": summary,
        }

    def _result(self, ctx: AgentContext, answer: str, citations: List[Dict[str, Any]],
                mode: str, reflected: bool) -> OrchestrationResult:
        ctx.mode = mode
        return OrchestrationResult(
            answer=answer,
            citations=citations,
            mode=mode,
            reflected=reflected,
            rewrite=ctx.rewrite,
            retrieval=ctx.retrieval,
            trace=list(ctx.trace),
            orchestration=self.meta(ctx),
        )

    # ------------------------------------------------------------------ 前半程：规划-重写-路由-检索
    def prepare(self, question: str, device_id: Optional[int], top_k: int,
                force_extractive: bool = False,
                emit: Optional[Callable[[AgentStep], None]] = None) -> AgentContext:
        ctx = AgentContext(
            question=question,
            device_id=device_id,
            top_k=top_k,
            force_extractive=force_extractive,
            started_at=time.perf_counter(),
        )
        self._emit(ctx, emit, self._record(
            ctx, "任务规划Agent", "plan", "done", time.perf_counter(),
            summary=(
                "目标：故障诊断与维修建议；执行模式："
                + ("知识库抽取式（对比模式）" if force_extractive else "本地大模型 + RAG")
            ),
            decision="先重写问题再按设备/参数意图路由，检索后生成并由反思校验决定是否回炉（最多 %d 轮）" % self.max_reflection_rounds,
            details={"max_reflection_rounds": self.max_reflection_rounds, "force_extractive": force_extractive},
        ))

        t0 = time.perf_counter()
        rewrite = self.rewrite_agent.rewrite(question, device_id, use_llm=not force_extractive)
        ctx.rewrite = rewrite
        dev_name = rewrite.device.get("name") if getattr(rewrite, "device", None) else None
        metric_filters = list(getattr(rewrite, "metric_filters", []) or [])
        self._emit(ctx, emit, self._record(
            ctx, "查询重写Agent", "rewrite", "done", t0,
            summary=f"规范查询：{rewrite.rewritten_query}",
            decision=(
                f"识别设备：{dev_name}；参数过滤：{'、'.join(metric_filters) if metric_filters else '无'}；"
                f"参数意图：{'是' if getattr(rewrite, 'intent_params', False) else '否'}"
            ),
            details={
                "rewritten_query": rewrite.rewritten_query,
                "device": dev_name,
                "device_id": rewrite.device.get("id") if getattr(rewrite, "device", None) else None,
                "metric_filters": metric_filters,
            },
        ))

        # 路由决策：依据识别出的设备与参数意图决定启用的检索通道
        route_plan = ["知识图谱检索（Neo4j/三元组兜底）", "文本知识检索（向量 + 关键词 + 图谱加权）"]
        if getattr(rewrite, "device", None):
            route_plan.append("结构化参数查询（MySQL device_metric）")
        ctx.route_plan = route_plan
        self._emit(ctx, emit, self._record(
            ctx, "路由决策Agent", "route", "done", time.perf_counter(),
            summary=" → ".join(route_plan),
            decision=(
                "识别到具体设备，启用图谱 + 向量 + 结构化参数三路混合检索"
                if getattr(rewrite, "device", None)
                else "未识别到具体设备，跳过设备参数查询，执行图谱 + 向量两路检索"
            ),
            details={"channels": route_plan, "metric_filters": metric_filters},
        ))

        # 混合检索
        t0 = time.perf_counter()
        retrieval = self.retrieval_agent.retrieve(rewrite, top_k)
        ctx.retrieval = retrieval
        ctx.citations = _build_citations(retrieval.chunks or [])
        chunks = retrieval.chunks or []
        facts = retrieval.graph_facts or []
        metrics = retrieval.metrics or []
        if chunks:
            status = "done"
            decision = f"检索到 {len(chunks)} 条知识片段，证据可支撑生成"
        elif facts:
            status = "done"
            decision = "无知识片段，但命中图谱事实，可基于事实生成"
        else:
            status = "degraded"
            decision = "未命中知识片段与图谱事实，生成阶段将显式拒答或建议补充资料"
        self._emit(ctx, emit, self._record(
            ctx, "混合检索Agent", "hybrid_retrieve", status, t0,
            summary=f"知识片段 {len(chunks)} 条、图谱事实 {len(facts)} 条、运行参数 {len(metrics)} 项",
            decision=decision,
            details={
                "routes": list(retrieval.routes or []),
                "chunk_count": len(chunks),
                "graph_fact_count": len(facts),
                "metric_count": len(metrics),
                "device": dev_name,
            },
        ))
        return ctx

    @staticmethod
    def _emit(ctx: AgentContext, emit: Optional[Callable[[AgentStep], None]], step: AgentStep):
        if emit is not None and step is not None:
            try:
                emit(step)
            except Exception:  # 回调失败不影响主流程
                logger.debug("agent step emit failed", exc_info=True)

    # ------------------------------------------------------------------ 抽取式完成
    def finalize_extractive(self, ctx: AgentContext, mode: str, status: str = "done",
                            reason: str = "force_extractive",
                            emit: Optional[Callable[[AgentStep], None]] = None) -> OrchestrationResult:
        fallback = status == "fallback"
        ctx.fallback = fallback
        t0 = time.perf_counter()
        answer = self.generation_agent.extractive_answer(ctx.question, ctx.retrieval)
        if fallback:
            decision = {
                "llm_unavailable": "未配置或未检测到可用 LLM，降级为知识库抽取式模板生成",
                "llm_failed": "LLM 返回空结果，降级为知识库抽取式模板生成",
                "stream_empty": "LLM 流式输出为空，降级为知识库抽取式模板生成",
            }.get(reason, "降级为知识库抽取式模板生成")
        else:
            decision = "按对比模式要求跳过 LLM，直接由知识库片段拼装四段式回答"
        self._emit(ctx, emit, self._record(
            ctx, "生成Agent", "extractive_generate", status, t0,
            summary=f"抽取式生成 {len(answer)} 字，引用 {len(ctx.citations)} 条",
            decision=decision,
            details={"reason": reason},
        ))
        self._emit(ctx, emit, self._record(
            ctx, "反思校验Agent", "validate", "skipped", time.perf_counter(),
            summary="抽取式模板固定输出四段结构与引用编号，无需回炉",
            decision="跳过 LLM 反思循环",
        ))
        self._emit(ctx, emit, self._record(
            ctx, "输出审计Agent", "audit", "done" if not fallback else "fallback", time.perf_counter(),
            summary=f"最终输出 {len(answer)} 字，引用 {len(ctx.citations)} 条",
            decision="降级路径已记录" if fallback else "对比模式输出完成",
        ))
        return self._result(ctx, answer, ctx.citations, mode, False)

    # ------------------------------------------------------------------ LLM 生成 + 反思校验
    def finalize_llm(self, ctx: AgentContext, raw_text: str, llm: Any,
                     emit: Optional[Callable[[AgentStep], None]] = None) -> OrchestrationResult:
        raw = (raw_text or "").strip()
        ctx.fallback = False
        self._emit(ctx, emit, self._record(
            ctx, "生成Agent", "llm_generate", "done", time.perf_counter(),
            summary=f"LLM 初稿 {len(raw)} 字（模型：{getattr(llm, 'mode', 'llm')}）",
            decision="使用知识片段、图谱事实与设备参数生成初稿，交由反思校验",
            details={"mode": getattr(llm, "mode", ""), "draft_chars": len(raw)},
        ))

        t0 = time.perf_counter()
        before_issues = validate_draft(raw, ctx.citations)
        reflected = False
        text = raw
        if not before_issues:
            text = _postprocess_llm_text(raw, ctx.citations)
            self._emit(ctx, emit, self._record(
                ctx, "反思校验Agent", "validate", "done", t0,
                summary="四段结构、引用编号与内容长度校验通过",
                decision="无需回炉，进入后处理与输出审计",
                details={"issues": []},
            ))
        else:
            ctx.reflection_triggered = True
            self._emit(ctx, emit, self._record(
                ctx, "反思校验Agent", "validate", "retry", t0,
                summary=f"发现 {len(before_issues)} 项问题：" + "；".join(before_issues[:2]),
                decision="触发反思回炉，把问题清单回传生成 Agent 修正（第 1 轮）",
                details={"issues": before_issues},
            ))
            t0 = time.perf_counter()
            revised, reflected = self.generation_agent.reflect_if_needed(
                ctx.question, ctx.rewrite, ctx.retrieval, raw, ctx.citations
            )
            ctx.reflection_rounds = 1
            after_issues = validate_draft(revised, ctx.citations)
            if reflected:
                status = "done" if not after_issues else "warning"
                summary = f"第 1 轮回炉修正已采纳，剩余问题 {len(after_issues)} 项"
                decision = "修正稿通过校验，进入后处理" if not after_issues else "修正稿仍有遗留问题，输出并标记人工复核"
            else:
                status = "kept"
                summary = "回炉稿未优于原稿，保留初稿"
                decision = "保留初稿并标记人工复核，避免错误修改"
            self._emit(ctx, emit, self._record(
                ctx, "生成Agent", "reflect_revise", status, t0,
                summary=summary,
                decision=decision,
                details={"before_issues": len(before_issues), "after_issues": len(after_issues), "adopted": reflected},
                round_no=2,
            ))
            text = _postprocess_llm_text(revised, ctx.citations)

        final_issues = validate_draft(text, ctx.citations)
        ctx.needs_human_review = bool(final_issues) and not (
            # 明确的资料不足拒答是合规输出，不标人工复核
            any(k in text for k in ("资料不足", "资料中没有", "无法从现有资料", "知识库中未找到", "不足以判断"))
        )
        self._emit(ctx, emit, self._record(
            ctx, "输出审计Agent", "audit", "warning" if ctx.needs_human_review else "done", time.perf_counter(),
            summary=f"最终输出 {len(text)} 字，引用 {len(ctx.citations)} 条，遗留问题 {len(final_issues)} 项",
            decision=(
                "标注需人工复核并保留引用来源" if ctx.needs_human_review
                else ("输出合规（明确拒答或校验通过）" if final_issues else "输出合规，引用可追溯")
            ),
            details={"issues": final_issues},
        ))
        mode = getattr(llm, "mode", "llm") + ("+反思修正" if reflected else "")
        return self._result(ctx, text, ctx.citations, mode, reflected)

    # ------------------------------------------------------------------ 非流式完整执行
    def run(self, question: str, device_id: Optional[int], top_k: int,
            force_extractive: bool = False,
            emit: Optional[Callable[[AgentStep], None]] = None) -> OrchestrationResult:
        ctx = self.prepare(question, device_id, top_k, force_extractive=force_extractive, emit=emit)
        if force_extractive:
            return self.finalize_extractive(
                ctx, mode="extractive（抽取式·对比模式）", status="done",
                reason="force_extractive", emit=emit,
            )
        llm = get_llm()
        if not llm.available:
            return self.finalize_extractive(
                ctx, mode="extractive-fallback（未配置 LLM_API_KEY）",
                status="fallback", reason="llm_unavailable", emit=emit,
            )
        t0 = time.perf_counter()
        try:
            user_input = self.generation_agent.build_llm_input(question, ctx.rewrite, ctx.retrieval)
            raw = llm.complete(user_input)
        except Exception as e:  # LLM 调用异常统一降级，保证工单系统可用
            logger.exception("LLM 调用失败，降级为抽取式：%s", e)
            raw = ""
        logger.info("LLM 调用耗时 %d ms，输出 %s 字", int((time.perf_counter() - t0) * 1000), len(raw or ""))
        if not raw or not raw.strip():
            return self.finalize_extractive(
                ctx, mode="extractive-fallback（LLM 调用失败）",
                status="fallback", reason="llm_failed", emit=emit,
            )
        return self.finalize_llm(ctx, raw, llm, emit=emit)
