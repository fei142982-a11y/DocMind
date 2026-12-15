from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.db import get_knowledge_base, list_qa_sessions, list_session_messages
from app.rag.agent import answer_rag_sync, stream_rag_answer
from app.rag.retriever import get_retriever
from app.schemas import ChatRequest, ChatResponse, MessageOut, RetrievalMode, SessionOut

router = APIRouter(tags=["chat"])


class RetrieveRequest(BaseModel):
    kb_id: str
    query: str = Field(..., min_length=1, max_length=2000)
    mode: RetrievalMode = "hybrid_rerank"
    top_k: int = Field(default=5, ge=1, le=12)
    use_cache: bool = True


@router.post("/chat/stream")
async def api_chat_stream(payload: ChatRequest) -> StreamingResponse:
    kb = get_knowledge_base(payload.kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")

    return StreamingResponse(
        stream_rag_answer(
            kb_id=kb["id"],
            question=payload.question,
            session_id=payload.session_id,
            mode=payload.mode,
            top_k=payload.top_k,
            use_cache=payload.use_cache,
            enable_agent_router=payload.enable_agent_router,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/query", response_model=ChatResponse)
async def api_chat_query(payload: ChatRequest) -> ChatResponse:
    kb = get_knowledge_base(payload.kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")

    return await answer_rag_sync(
        kb_id=kb["id"],
        question=payload.question,
        session_id=payload.session_id,
        mode=payload.mode,
        top_k=payload.top_k,
        use_cache=payload.use_cache,
        enable_agent_router=payload.enable_agent_router,
    )


@router.post("/retrieve")
async def api_retrieve_only(payload: RetrieveRequest) -> dict[str, Any]:
    kb = get_knowledge_base(payload.kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")

    chunks, metrics = await asyncio.to_thread(
        get_retriever().retrieve,
        kb_id=kb["id"],
        query=payload.query,
        mode=payload.mode,
        top_k=payload.top_k,
        use_cache=payload.use_cache,
    )
    return {
        "citations": [c.model_dump() for c in chunks],
        "metrics": metrics.model_dump(),
    }


@router.get("/kbs/{kb_id}/sessions", response_model=list[SessionOut])
def api_list_sessions(kb_id: str, limit: int = 30) -> list[SessionOut]:
    kb = get_knowledge_base(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return [SessionOut(**row) for row in list_qa_sessions(kb["id"], limit=limit)]


@router.get("/sessions/{session_id}/messages", response_model=list[MessageOut])
def api_list_messages(session_id: str) -> list[MessageOut]:
    return [MessageOut(**row) for row in list_session_messages(session_id)]
