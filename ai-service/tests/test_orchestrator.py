# -*- coding: utf-8 -*-
"""多 Agent 编排器单元测试：验证轨迹、路由、反思回炉与降级，不依赖外部服务。"""
from types import SimpleNamespace

import pytest

from app.agents import orchestrator as orch_mod
from app.agents.orchestrator import AgentOrchestrator
from app.agents.query_rewrite import RewriteResult
from app.agents.retriever import RetrievalResult


GOOD_TEXT = (
    "【故障原因分析】冷却器散热片积灰导致散热不良，排气温度偏高 [1]。\n"
    "【排查步骤】停机断电后检查冷却器翅片与风扇转向 [1]。\n"
    "【维修建议】使用压缩空气反向吹扫冷却器并复测温度 [2]。\n"
    "【安全提示】吹扫前必须断电挂牌并佩戴护目镜 [2]。"
)
BAD_TEXT = "设备有点问题，建议检查一下，具体原因和步骤暂时无法确定，内容偏短。"


def _chunks():
    return [
        {"doc_id": 1, "title": "GA160 空压机手册", "source_type": "手册", "chunk_index": 0,
         "content": "排气温度高可能由冷却器积灰引起", "score": 0.9, "hybrid_score": 0.95},
        {"doc_id": 2, "title": "排气温度高历史工单", "source_type": "工单", "chunk_index": 0,
         "content": "清理冷却器并复测温度", "score": 0.8, "hybrid_score": 0.85},
    ]


class FakeRewrite:
    def __init__(self, device=True):
        self.device = device

    def rewrite(self, question, device_id=None, use_llm=True):
        return RewriteResult(
            original=question,
            rewritten_query=question + " 原因 排查 维修",
            device={"id": 1, "name": "1号空压机", "device_no": "DEV-KY-001"} if self.device else None,
            metric_filters=["排气温度"] if self.device else [],
            intent_params=bool(self.device),
        )


class FakeRetrieval:
    def retrieve(self, rewrite, top_k=5):
        return RetrievalResult(
            chunks=_chunks(),
            metrics=[{"metric_key": "exhaust_temp", "metric_name": "排气温度", "metric_value": 108, "unit": "℃"}],
            device=rewrite.device,
            routes=["知识图谱检索：Neo4j 关联 2 条图谱事实、1 篇文档加权", "文本知识检索：命中 2 条知识片段"],
            graph_facts=[{"subject": "1号空压机", "relation": "存在故障", "object": "排气温度高"}],
            graph_docs=["GA160 空压机手册"],
        )


class FakeGeneration:
    def __init__(self, revised=GOOD_TEXT, reflected=True):
        self.revised = revised
        self.reflected = reflected
        self.reflect_calls = 0

    def extractive_answer(self, question, retrieval):
        return "【故障原因分析】抽取式回答 [1]\n【排查步骤】检查 [1]\n【维修建议】清理 [2]\n【安全提示】断电挂牌 [2]"

    def build_llm_input(self, question, rewrite, retrieval):
        return "PROMPT"

    def reflect_if_needed(self, question, rewrite, retrieval, draft, citations):
        self.reflect_calls += 1
        return self.revised, self.reflected


class FakeLLM:
    available = True
    mode = "fake-local-llm"

    def __init__(self, primary=GOOD_TEXT, repair=GOOD_TEXT):
        self.primary = primary
        self.repair = repair
        self.complete_calls = 0
        self.prompt_calls = 0

    def complete(self, user_input):
        self.complete_calls += 1
        return self.primary

    def complete_with_prompt(self, system_prompt, user_input):
        self.prompt_calls += 1
        return self.repair


def _orchestrator(device=True, gen=None):
    return AgentOrchestrator(FakeRewrite(device), FakeRetrieval(), gen or FakeGeneration())


def test_extractive_trace_order_and_fallback():
    o = _orchestrator()
    result = o.run("1号空压机排气温度高", 1, 5, force_extractive=True)
    agents = [s.agent for s in result.trace]
    assert agents == ["任务规划Agent", "查询重写Agent", "路由决策Agent", "混合检索Agent",
                      "生成Agent", "反思校验Agent", "输出审计Agent"]
    assert [s.seq for s in result.trace] == list(range(1, 8))
    assert result.orchestration["fallback"] is False
    assert result.orchestration["reflection_triggered"] is False
    assert len(result.trace[2].details["channels"]) == 3
    assert "抽取式" in result.mode


def test_prepare_routes_two_channels_without_device():
    o = _orchestrator(device=False)
    ctx = o.prepare("空压机异响怎么处理", None, 5, force_extractive=True)
    route_step = [s for s in ctx.trace if s.action == "route"][0]
    assert len(route_step.details["channels"]) == 2
    assert any("跳过设备参数查询" in s.decision for s in ctx.trace if s.action == "route")


def test_llm_valid_draft_no_reflection(monkeypatch):
    llm = FakeLLM(primary=GOOD_TEXT)
    monkeypatch.setattr(orch_mod, "get_llm", lambda: llm)
    gen = FakeGeneration()
    o = _orchestrator(gen=gen)
    result = o.run("1号空压机排气温度高", 1, 5)
    assert llm.complete_calls == 1
    assert gen.reflect_calls == 0
    assert result.reflected is False
    assert result.mode == "fake-local-llm"
    assert result.orchestration["reflection_triggered"] is False
    assert any(s.action == "validate" and s.status == "done" for s in result.trace)
    assert not any(s.action == "reflect_revise" for s in result.trace)


def test_llm_bad_draft_triggers_reflection_and_repairs(monkeypatch):
    llm = FakeLLM(primary=BAD_TEXT)
    monkeypatch.setattr(orch_mod, "get_llm", lambda: llm)
    gen = FakeGeneration(revised=GOOD_TEXT, reflected=True)
    o = _orchestrator(gen=gen)
    result = o.run("1号空压机排气温度高", 1, 5)
    assert gen.reflect_calls == 1
    assert result.reflected is True
    assert result.mode.endswith("+反思修正")
    assert result.orchestration["reflection_triggered"] is True
    assert result.orchestration["reflection_rounds"] == 1
    actions = [(s.action, s.status) for s in result.trace]
    assert ("validate", "retry") in actions
    assert ("reflect_revise", "done") in actions
    assert "冷却器散热片积灰" in result.answer


def test_llm_empty_output_falls_back(monkeypatch):
    llm = FakeLLM(primary="")
    monkeypatch.setattr(orch_mod, "get_llm", lambda: llm)
    o = _orchestrator()
    result = o.run("1号空压机排气温度高", 1, 5)
    assert result.orchestration["fallback"] is True
    assert "extractive-fallback" in result.mode
    assert any(s.status == "fallback" for s in result.trace)
    assert any(s.action == "validate" and s.status == "skipped" for s in result.trace)


def test_llm_unavailable_falls_back(monkeypatch):
    llm = SimpleNamespace(available=False, mode="none")
    monkeypatch.setattr(orch_mod, "get_llm", lambda: llm)
    o = _orchestrator()
    result = o.run("1号空压机排气温度高", 1, 5)
    assert result.orchestration["fallback"] is True
    assert "未配置 LLM_API_KEY" in result.mode
    assert result.orchestration["reflection_triggered"] is False


@pytest.mark.parametrize("reflected,revised", [(False, BAD_TEXT), (True, GOOD_TEXT)])
def test_reflection_trace_marks_review_outcome(monkeypatch, reflected, revised):
    llm = FakeLLM(primary=BAD_TEXT, repair=revised)
    monkeypatch.setattr(orch_mod, "get_llm", lambda: llm)
    gen = FakeGeneration(revised=revised, reflected=reflected)
    o = _orchestrator(gen=gen)
    result = o.run("1号空压机排气温度高", 1, 5)
    revise_steps = [s for s in result.trace if s.action == "reflect_revise"]
    assert len(revise_steps) == 1
    assert revise_steps[0].round == 2
    assert result.orchestration["needs_human_review"] is (not reflected)
