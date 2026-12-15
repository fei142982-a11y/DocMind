from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.cache import get_cache
from app.config import get_settings
from app.db import check_db_health
from app.rag.llm_client import get_llm_client
from app.rag.models import get_embedding_provider, get_rerank_provider

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, Any]:
    settings = get_settings()
    db_status = check_db_health()
    cache_status = get_cache().health()
    return {
        "status": "ok" if db_status.get("ok") else "degraded",
        "service": "DocMind",
        "database": db_status,
        "cache": cache_status,
        "embedding": get_embedding_provider().status(),
        "reranker": get_rerank_provider().status(),
        "llm": {
            "configured": get_llm_client().is_configured,
            "model": settings.llm_model,
            "base_url": settings.llm_base_url,
        },
    }


@router.post("/cache/reset-stats")
def reset_cache_stats() -> dict[str, Any]:
    get_cache().reset_stats()
    return {"ok": True}
