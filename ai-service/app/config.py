# -*- coding: utf-8 -*-
"""AI 诊断服务配置"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 数据库
    db_host: str = "127.0.0.1"
    db_port: int = 3307
    db_user: str = "root"
    db_password: str = ""
    db_name: str = "ai_ops"

    # 向量存储
    vector_backend: str = "local"  # local | milvus
    milvus_host: str = "127.0.0.1"
    milvus_port: int = 19530
    milvus_collection: str = "aiops_knowledge"
    # 可选：直接指定 Milvus URI。填本地文件路径（如 ./data/milvus_aiops.db）时使用 Milvus Lite 嵌入式引擎；
    # 填 http://host:port 时连接 Milvus 服务端；留空则按 milvus_host/milvus_port 拼接
    milvus_uri: str = ""

    # 知识图谱（Neo4j Bolt）
    graph_enabled: bool = True
    neo4j_uri: str = "bolt://127.0.0.1:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""

    # Embedding
    embedding_backend: str = "auto"  # auto | sentence_transformers | hashing
    embedding_model: str = "moka-ai/m3e-base"
    embedding_device: str = "cpu"
    embedding_dim: int = 384  # hashing 回退维度
    # 离线/弱网：只从本地 HuggingFace 缓存加载，不访问外网；缓存缺失时自动回退哈希向量
    embedding_local_files_only: bool = True

    # LLM（OpenAI 兼容，仅使用本机推理服务：llama.cpp :11434 / OpenVINO :11435）
    llm_api_key: str = "sk-local-llama"
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = "aiops-qwen3b-local"
    llm_temperature: float = 0.2
    # 本地小模型（CPU 推理）生成较慢，超时与最大输出长度可调
    llm_timeout: int = 300
    llm_max_tokens: int = 900
    # 仅允许本机 LLM 端点（127.0.0.1 / localhost / ::1），拒绝任何云端地址，保证推理全本地
    llm_local_only: bool = True

    # 检索参数
    data_dir: str = str(BASE_DIR / "data")
    chunk_size: int = 420
    chunk_overlap: int = 80
    default_top_k: int = 5

    # 多租户：后端通过 X-Tenant-Id 请求头传入当前租户；直接调用（脚本/测试）默认租户 1
    default_tenant_id: int = 1

    # 语音上报（ASR，faster-whisper 本地 CPU 推理）
    asr_enabled: bool = True
    asr_model: str = "base"  # tiny / base / small，模型缓存在 asr_model_dir
    asr_model_dir: str = str(BASE_DIR / "models" / "whisper")
    asr_language: str = "zh"
    # 离线/弱网：只读取本地缓存，不联网下载 Whisper 权重（缓存缺失时接口快速失败并提示）
    asr_local_only: bool = True

    # 嵌入空间 LoRA 低秩适配器（由 finetune/train_lora_embedding.py 训练产出，默认关闭）
    embedding_lora_enabled: bool = False
    embedding_lora_path: str = str(BASE_DIR / "models" / "lora_adapter.npz")


settings = Settings()