# -*- coding: utf-8 -*-
"""查询重写与拆分 Agent：
1) 识别口语化描述中的设备（名称 / 编号 / “N号xx”）；
2) 识别数值参数查询意图（温度、振动、压力、电流等），拆分出结构化查询词；
3) 将口语化问题重写为适合知识库检索的规范查询（有 LLM 时调用 LLM，无 LLM 时规则重写）。
"""
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..db import fetch_device, fetch_devices
from ..llm import get_llm

logger = logging.getLogger("aiops.agent.rewrite")

# 口语关键词 -> 设备参数指标名称过滤词
PARAM_KEYWORD_RULES = [
    (["排气温度"], "排气温度"),
    (["油温", "液压油温"], "油温"),
    (["轴承温度", "轴承过热", "轴承发热"], "轴承温度"),
    (["振动", "抖动", "晃动", "震动"], "振动"),
    (["油压"], "油压"),
    (["出口压力"], "出口压力"),
    (["系统压力"], "系统压力"),
    (["冷凝压力"], "冷凝压力"),
    (["电流", "过载", "跳闸"], "电流"),
    (["电机温度", "电机过热"], "电机温度"),
    (["减速机温度"], "减速机温度"),
    (["柜温", "柜内温度", "配电柜温度"], "柜内温度"),
    (["运行小时", "运行时长", "累计运行"], "运行小时"),
    (["温度", "发热", "过热", "高温"], "温度"),
    (["压差"], "压差"),
    (["压力"], "压力"),
]

FILLER_PATTERN = re.compile(r"^(请问|你好|您好|帮我看看|帮我|帮忙|麻烦|我想问一下|我想问|问一下|就是|那个)[，,。.！!\s]*")


@dataclass
class RewriteResult:
    original: str
    rewritten_query: str
    device: Optional[Dict[str, Any]] = None
    metric_filters: List[str] = field(default_factory=list)
    intent_params: bool = False


def _normalize(text: str) -> str:
    return re.sub(r"[\s\-_·]", "", (text or "")).lower()


class QueryRewriteAgent:

    def resolve_device(self, question: str, device_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        if device_id is not None:
            d = fetch_device(int(device_id))
            if d:
                return d
        devices = fetch_devices()
        qn = _normalize(question)
        best = None
        for d in devices:
            name_n = _normalize(d.get("name", ""))
            no_n = _normalize(d.get("device_no", ""))
            if (name_n and name_n in qn) or (no_n and no_n in qn):
                if best is None or len(d.get("name", "")) > len(best.get("name", "")):
                    best = d
        if best:
            return best
        # 兜底：问题中出现 “3号”“2号” 等编号时，按编号匹配设备名称
        m = re.search(r"(\d+)\s*号", question)
        if m:
            num = m.group(1)
            candidates = [d for d in devices if f"{num}号" in d.get("name", "")]
            if len(candidates) == 1:
                return candidates[0]
        return None

    def extract_metric_filters(self, question: str) -> List[str]:
        filters: List[str] = []
        for keywords, metric_filter in PARAM_KEYWORD_RULES:
            if any(k in question for k in keywords) and metric_filter not in filters:
                filters.append(metric_filter)
        return filters

    def llm_rewrite(self, question: str, device: Optional[Dict[str, Any]]) -> Optional[str]:
        llm = get_llm()
        if not llm.available:
            return None
        hint = f"涉及设备：{device['name']}（{device['device_no']}）" if device else "未识别到具体设备"
        prompt = (
            "请把下面的一线员工故障口语描述改写为适合设备运维知识库检索的规范查询短句。\n"
            "要求：保留设备名称/编号、故障现象和关键参数词；补充“原因 排查 维修方法”等检索词；只输出一行查询文本，不要解释。\n"
            f"{hint}\n原始描述：{question}"
        )
        text = llm.complete(prompt)
        if not text:
            return None
        return text.splitlines()[0].strip().strip("「」\"'")[:200]

    def rewrite(self, question: str, device_id: Optional[int] = None, use_llm: bool = True) -> RewriteResult:
        question = (question or "").strip()
        device = self.resolve_device(question, device_id)
        filters = self.extract_metric_filters(question)
        intent_params = len(filters) > 0

        rewritten = self.llm_rewrite(question, device) if use_llm else None
        if not rewritten:
            cleaned = FILLER_PATTERN.sub("", question).strip()
            prefix = ""
            if device and _normalize(device.get("name", "")) not in _normalize(cleaned):
                prefix = f"{device['name']}（{device['device_no']}） "
            rewritten = f"{prefix}{cleaned} 故障原因 排查步骤 维修方法".strip()
        return RewriteResult(
            original=question,
            rewritten_query=rewritten,
            device=device,
            metric_filters=filters,
            intent_params=intent_params,
        )