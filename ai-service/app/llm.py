# -*- coding: utf-8 -*-
"""LangChain 大模型调用封装（OpenAI 兼容接口，仅连接本机推理服务）。未配置 Key 时返回 None，由上层走抽取式生成。"""
import logging
from typing import Iterator, Optional
from urllib.parse import urlparse

from .config import settings

logger = logging.getLogger("aiops.llm")


class LLMClient:
    def __init__(self):
        self.available = False
        self.chain = None
        self.llm = None
        self.mode = "extractive-fallback（未配置 LLM_API_KEY）"
        host = (urlparse(settings.llm_base_url or "").hostname or "").lower()
        if settings.llm_local_only and host not in {"127.0.0.1", "localhost", "::1"}:
            logger.warning("LLM_LOCAL_ONLY=true：拒绝非本机 LLM 地址 %s，使用抽取式生成", settings.llm_base_url)
            self.mode = f"extractive-fallback（LLM_LOCAL_ONLY 拒绝非本机地址）"
            return
        if not settings.llm_api_key.strip():
            return
        try:
            from langchain_core.output_parsers import StrOutputParser
            from langchain_core.prompts import ChatPromptTemplate
            from langchain_openai import ChatOpenAI

            self.system_prompt = (
                "你是工业设备运维领域的资深维修工程师，负责依据企业知识库给出可执行的诊断建议。必须遵守：\n"
                "1. 只能依据提供的【设备信息】【运行参数】【知识片段】回答，不得编造不存在的型号、参数或结论；\n"
                "2. 每个关键结论后用 [编号] 标注引用来源，例如 [1][2]；\n"
                "3. 按“故障原因分析 / 排查步骤 / 维修建议 / 安全提示”四段输出，简洁、可执行；\n"
                "4. 若检索资料不足以判断，明确说明并列出需要补充检查的项目；\n"
                "5. 使用简体中文，不要输出与问题无关的客套话。"
            )
            self.prompt = ChatPromptTemplate.from_messages([
                ("system", self.system_prompt),
                ("human", "{user_input}"),
            ])
            self.llm = ChatOpenAI(
                model=settings.llm_model,
                api_key=settings.llm_api_key,
                base_url=settings.llm_base_url,
                temperature=settings.llm_temperature,
                timeout=settings.llm_timeout,
                max_tokens=settings.llm_max_tokens,
                max_retries=1,
            )
            self.chain = self.prompt | self.llm | StrOutputParser()
            self.available = True
            self.mode = f"llm:{settings.llm_model}@{settings.llm_base_url}"
            logger.info("LLM 已启用：%s", self.mode)
        except Exception as e:
            logger.warning("LLM 初始化失败，将使用抽取式生成：%s", e)
            self.available = False
            self.chain = None

    def complete_with_prompt(self, system_prompt: str, user_input: str) -> Optional[str]:
        """使用自定义 system 提示词调用 LLM（供反思修正等二次生成使用）。"""
        if not self.available or self.llm is None:
            return None
        try:
            from langchain_core.output_parsers import StrOutputParser
            from langchain_core.prompts import ChatPromptTemplate

            # 直接用消息对象调用：自定义 system_prompt 里可能含 JSON 花括号（如 {"fault": ...}），
            # 若走 ChatPromptTemplate 会被误当作模板变量而报错。
            from langchain_core.messages import HumanMessage, SystemMessage

            chain = self.llm | StrOutputParser()
            text = (chain.invoke([SystemMessage(content=system_prompt), HumanMessage(content=user_input)]) or "").strip()
            return text or None
        except Exception as e:
            logger.warning("LLM 自定义提示调用失败：%s", e)
            return None

    def stream_complete(self, user_input: str) -> Iterator[str]:
        """流式输出 token 增量（OpenAI 兼容接口 stream=True）。失败时不抛错，由上层回退。"""
        if not self.available or self.chain is None:
            return
        try:
            for chunk in self.chain.stream({"user_input": user_input}):
                if chunk:
                    yield str(chunk)
        except Exception as e:
            logger.warning("LLM 流式调用中断：%s", e)

    def complete(self, user_input: str) -> Optional[str]:
        if not self.available or self.chain is None:
            return None
        try:
            text = self.chain.invoke({"user_input": user_input})
            text = (text or "").strip()
            return text or None
        except Exception as e:
            logger.warning("LLM 调用失败，回退抽取式生成：%s", e)
            return None


_client = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client