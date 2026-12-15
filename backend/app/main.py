from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.cache import get_cache
from app.config import get_settings
from app.db import close_pool, init_pool
from app.routers import chat, documents, health, kbs

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_pool()
    get_cache()
    logger.info("DocMind FastAPI service started.")
    try:
        yield
    finally:
        close_pool()
        logger.info("DocMind FastAPI service stopped.")


settings = get_settings()
app = FastAPI(
    title="DocMind — Hybrid Retrieval & Source-Grounded Agentic RAG",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router, prefix="/api")
app.include_router(kbs.router, prefix="/api")
app.include_router(documents.router, prefix="/api")
app.include_router(chat.router, prefix="/api")


@app.get("/")
def root() -> dict[str, str]:
    return {"service": "DocMind", "docs": "/docs", "health": "/api/health"}
