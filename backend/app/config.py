from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM (OpenAI compatible)
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    llm_timeout_sec: int = 60
    llm_temperature: float = 0.1

    # Embedding provider: "local" | "openai_compatible"
    hf_endpoint: str = "https://hf-mirror.com"
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_dim: int = 512
    embedding_api_key: str = ""
    embedding_base_url: str = ""

    # Reranker provider: "local" | "api" | "disabled"
    rerank_provider: str = "local"
    rerank_model: str = "BAAI/bge-reranker-base"
    rerank_api_key: str = ""
    rerank_base_url: str = ""

    # PostgreSQL (pgvector)
    pg_dsn: str = "postgresql://postgres:postgres@127.0.0.1:5432/docmind"

    # Redis cache
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_cache_enabled: bool = True
    redis_embedding_ttl_sec: int = 86400
    redis_retrieval_ttl_sec: int = 1800

    # Chunking & retrieval
    chunk_max_chars: int = 650
    chunk_overlap_chars: int = 80
    vector_top_k: int = 20
    bm25_top_k: int = 20
    rrf_k: int = 60
    rerank_candidates: int = 10
    final_top_k: int = 5
    rerank_min_score: float = 0.15

    # Server
    app_host: str = "127.0.0.1"
    app_port: int = 8001
    cors_origins: str = "http://localhost:5174,http://127.0.0.1:5174,http://localhost:3001"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
