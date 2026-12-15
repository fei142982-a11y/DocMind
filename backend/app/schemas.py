from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


RetrievalMode = Literal["hybrid_rerank", "hybrid_rrf", "vector_only", "bm25_only"]
IntentType = Literal["chitchat", "single_hop", "multi_hop"]


class KnowledgeBaseCreate(BaseModel):
    slug: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)


class KnowledgeBaseOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    embedding_model: str
    embedding_dim: int
    cache_version: int
    document_count: int = 0
    chunk_count: int = 0
    created_at: datetime
    updated_at: datetime


class DocumentOut(BaseModel):
    id: str
    kb_id: str
    title: str
    filename: str
    file_type: str
    file_size_bytes: int
    page_count: int
    status: str
    chunk_count: int
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class ChunkSpanOut(BaseModel):
    id: str
    chunk_index: int
    section_path: str
    chunk_type: str
    page_number: int
    char_start: int
    char_end: int
    content: str


class DocumentContentOut(BaseModel):
    id: str
    kb_id: str
    title: str
    filename: str
    file_type: str
    page_count: int
    full_text: str
    chunks: list[ChunkSpanOut] = Field(default_factory=list)


class IngestionJobOut(BaseModel):
    id: str
    kb_id: str
    document_id: str | None = None
    filename: str
    status: str
    stage_message: str
    total_chunks: int
    processed_chunks: int
    progress_pct: int
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class UploadResponse(BaseModel):
    jobs: list[IngestionJobOut]


class RetrievedChunk(BaseModel):
    citation_index: int = 0
    chunk_id: str
    document_id: str
    document_title: str
    filename: str
    file_type: str
    section_path: str
    chunk_type: str
    page_number: int
    char_start: int
    char_end: int
    content: str
    snippet: str
    vector_score: float | None = None
    bm25_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    final_score: float = 0.0
    matched_terms: list[str] = Field(default_factory=list)


class RouteDecision(BaseModel):
    intent: IntentType = "single_hop"
    rewritten_query: str = ""
    sub_queries: list[str] = Field(default_factory=list)
    reason: str = ""


class RetrievalMetrics(BaseModel):
    mode: RetrievalMode = "hybrid_rerank"
    cache_hit: bool = False
    embedding_cache_hit: bool = False
    cache_backend: str = "redis"
    vector_candidates: int = 0
    bm25_candidates: int = 0
    fused_candidates: int = 0
    embed_ms: float = 0.0
    vector_ms: float = 0.0
    bm25_ms: float = 0.0
    rerank_ms: float = 0.0
    total_retrieval_ms: float = 0.0


class ChatRequest(BaseModel):
    kb_id: str
    question: str = Field(..., min_length=1, max_length=2000)
    session_id: str | None = None
    mode: RetrievalMode = "hybrid_rerank"
    top_k: int = Field(default=5, ge=1, le=12)
    use_cache: bool = True
    enable_agent_router: bool = True


class ChatResponse(BaseModel):
    session_id: str
    message_id: str
    answer: str
    refused: bool
    route: RouteDecision
    citations: list[RetrievedChunk]
    cited_indices: list[int]
    invalid_citations_removed: list[int] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class SessionOut(BaseModel):
    id: str
    kb_id: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    route_info: dict[str, Any] = Field(default_factory=dict)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    refused: bool = False
    created_at: datetime
