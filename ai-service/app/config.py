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

    # LLM（OpenAI 兼容）
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_temperature: float = 0.2
    # 本地小模型（CPU 推理）生成较慢，超时与最大输出长度可调
    llm_timeout: int = 120
    llm_max_tokens: int = 900

    # 检索参数
    data_dir: str = str(BASE_DIR / "data")
    chunk_size: int = 420
    chunk_overlap: int = 80
    default_top_k: int = 5


settings = Settings()