from __future__ import annotations

import psycopg
from fastapi import APIRouter, HTTPException, status

from app.db import (
    create_knowledge_base,
    delete_knowledge_base,
    get_knowledge_base,
    list_knowledge_bases,
)
from app.rag.bm25_index import get_bm25_manager
from app.schemas import KnowledgeBaseCreate, KnowledgeBaseOut

router = APIRouter(prefix="/kbs", tags=["knowledge_bases"])


@router.get("", response_model=list[KnowledgeBaseOut])
def api_list_kbs() -> list[KnowledgeBaseOut]:
    return [KnowledgeBaseOut(**row) for row in list_knowledge_bases()]


@router.post("", response_model=KnowledgeBaseOut, status_code=status.HTTP_201_CREATED)
def api_create_kb(payload: KnowledgeBaseCreate) -> KnowledgeBaseOut:
    try:
        row = create_knowledge_base(
            slug=payload.slug.strip(),
            name=payload.name.strip(),
            description=payload.description.strip(),
        )
        return KnowledgeBaseOut(**row)
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"知识库标识 '{payload.slug}' 已存在",
        ) from exc


@router.get("/{kb_id}", response_model=KnowledgeBaseOut)
def api_get_kb(kb_id: str) -> KnowledgeBaseOut:
    row = get_knowledge_base(kb_id)
    if not row:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return KnowledgeBaseOut(**row)


@router.delete("/{kb_id}")
def api_delete_kb(kb_id: str) -> dict[str, bool]:
    kb = get_knowledge_base(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    deleted = delete_knowledge_base(kb["id"])
    get_bm25_manager().invalidate(kb["id"])
    return {"deleted": deleted}
