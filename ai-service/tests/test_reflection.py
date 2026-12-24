# -*- coding: utf-8 -*-
"""反思生成闭环与引用清洗单元测试（不依赖外部 LLM / Milvus / Neo4j 服务，全部 mock）。"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.agents import generator as gen_mod
from app.agents.generator import (
    ReflectionGenerationAgent,
    _postprocess_llm_text,
    _strip_invalid_refs,
    validate_draft,
)


GOOD_TEXT = (
    "【故障原因分析】冷却器散热片积灰导致散热不良，排气温度偏高 [1]。\n"
    "【排查步骤】停机断电后检查冷却器翅片与风扇转向 [1]。\n"
    "【维修建议】使用压缩空气反向吹扫冷却器并复测温度 [2]。\n"
    "【安全提示】吹扫前必须断电挂牌并佩戴护目镜 [2]。"
)


@pytest.fixture()
def citations():
    return [
        {"index": 1, "title": "GA160 空压机手册", "sourceType": "手册"},
        {"index": 2, "title": "排气温度高历史工单", "sourceType": "工单"},
    ]


@pytest.fixture()
def ctx():
    rewrite = SimpleNamespace(rewritten_query="空压机 排气温度高")
    retrieval = SimpleNamespace(device=None, metrics=[], graph_facts=[], chunks=[])
    return rewrite, retrieval


def test_validate_draft_good(citations):
    assert validate_draft(GOOD_TEXT, citations) == []


def test_validate_draft_detects_fabricated_citation(citations):
    bad = GOOD_TEXT.replace("[2]", "[99]")
    issues = validate_draft(bad, citations)
    assert any("[99]" in i for i in issues)


def test_validate_draft_detects_missing_structure_and_ref(citations):
    bad = "这里是一段没有任何引用标注也不够结构化但长度超过二十个汉字的回答内容，用于触发结构审核。"
    issues = validate_draft(bad, citations)
    assert any("引用来源标注" in i or "段落" in i for i in issues)


def test_validate_draft_allows_explicit_refusal(citations):
    refusal = "现有资料不足，无法从现有资料判断该故障原因，建议补充设备型号与报警代码后再分析。"
    assert validate_draft(refusal, citations) == []


def test_strip_invalid_refs():
    s = "原因[1]、次要[3]、伪造[0]与[12]并存，引用[2]。"
    assert _strip_invalid_refs(s, 2) == "原因[1]、次要、伪造与并存，引用[2]。"


def test_reflect_skips_llm_when_valid(monkeypatch, citations, ctx):
    mock_llm = MagicMock(available=True)
    monkeypatch.setattr(gen_mod, "get_llm", lambda: mock_llm)
    agent = ReflectionGenerationAgent()
    out, reflected = agent.reflect_if_needed("排气温度高", ctx[0], ctx[1], GOOD_TEXT, citations)
    assert out == GOOD_TEXT and reflected is False
    mock_llm.complete_with_prompt.assert_not_called()


def test_reflect_repairs_bad_draft(monkeypatch, citations, ctx):
    mock_llm = MagicMock(available=True, system_prompt="sys")
    mock_llm.complete_with_prompt.return_value = GOOD_TEXT
    monkeypatch.setattr(gen_mod, "get_llm", lambda: mock_llm)
    agent = ReflectionGenerationAgent()
    bad_draft = "很短且没有引用[88]"
    out, reflected = agent.reflect_if_needed("排气温度高", ctx[0], ctx[1], bad_draft, citations)
    assert reflected is True and out == GOOD_TEXT
    args = mock_llm.complete_with_prompt.call_args[0]
    assert "审核发现的问题" in args[1] and "[88]" in args[1]


def test_reflect_keeps_original_when_repair_worse(monkeypatch, citations, ctx):
    bad_draft = GOOD_TEXT.replace("[2]", "[99]")
    mock_llm = MagicMock(available=True, system_prompt="sys")
    # 修正稿仍然过短且缺少段落，问题数未减少 -> 保留原稿
    mock_llm.complete_with_prompt.return_value = "太短[99]"
    monkeypatch.setattr(gen_mod, "get_llm", lambda: mock_llm)
    agent = ReflectionGenerationAgent()
    out, reflected = agent.reflect_if_needed("排气温度高", ctx[0], ctx[1], bad_draft, citations)
    assert out == bad_draft and reflected is False


def test_postprocess_cleans_markdown_and_refs(citations):
    raw = "### 故障原因分析\n**冷却器积灰** [1]，其他伪造引用 [77]。" + "内容补充" * 5
    out = _postprocess_llm_text(raw, citations)
    assert "**" not in out and "【故障原因分析】" in out
    assert "[77]" not in out and "[1]" in out
