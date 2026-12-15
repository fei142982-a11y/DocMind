from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import AsyncIterator

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from app.db import (
    bump_kb_cache_version,
    create_ingestion_job,
    delete_document,
    get_document_with_chunks,
    get_ingestion_job,
    get_knowledge_base,
    list_documents,
    list_ingestion_jobs,
)
from app.ingestion.parser import detect_file_type
from app.ingestion.pipeline import run_ingestion_job
from app.rag.bm25_index import get_bm25_manager
from app.schemas import DocumentContentOut, DocumentOut, IngestionJobOut, UploadResponse

router = APIRouter(tags=["documents"])

# Bounded worker pool so CPU/GPU embedding never starves FastAPI's async event loop
_ingest_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="docmind-ingest")
_MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024  # 20 MB per file


def _run_job_safe(job_id: str, kb_id: str, filename: str, raw_bytes: bytes) -> None:
    try:
        run_ingestion_job(job_id, kb_id, filename, raw_bytes)
    except Exception:
        # Failure status & error message already persisted in ingestion_jobs table
        pass


@router.get("/kbs/{kb_id}/documents", response_model=list[DocumentOut])
def api_list_documents(kb_id: str) -> list[DocumentOut]:
    kb = get_knowledge_base(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return [DocumentOut(**row) for row in list_documents(kb["id"])]


@router.post("/kbs/{kb_id}/documents/upload", response_model=UploadResponse)
async def api_upload_documents(
    kb_id: str,
    files: list[UploadFile] = File(...),
) -> UploadResponse:
    kb = get_knowledge_base(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    if not files:
        raise HTTPException(status_code=400, detail="请至少选择一个文件")

    jobs: list[IngestionJobOut] = []
    for upload in files:
        filename = upload.filename or "untitled.txt"
        try:
            detect_file_type(filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        raw_bytes = await upload.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail=f"文件 {filename} 内容为空")
        if len(raw_bytes) > _MAX_FILE_SIZE_BYTES:
            raise HTTPException(status_code=400, detail=f"文件 {filename} 超过 20MB 上限")

        job_row = create_ingestion_job(kb["id"], filename)
        _ingest_executor.submit(_run_job_safe, job_row["id"], kb["id"], filename, raw_bytes)
        jobs.append(IngestionJobOut(**job_row))

    return UploadResponse(jobs=jobs)


@router.get("/kbs/{kb_id}/jobs", response_model=list[IngestionJobOut])
def api_list_jobs(kb_id: str, limit: int = 20) -> list[IngestionJobOut]:
    kb = get_knowledge_base(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return [IngestionJobOut(**row) for row in list_ingestion_jobs(kb["id"], limit=limit)]


@router.get("/jobs/{job_id}", response_model=IngestionJobOut)
def api_get_job(job_id: str) -> IngestionJobOut:
    row = get_ingestion_job(job_id)
    if not row:
        raise HTTPException(status_code=404, detail="入库任务不存在")
    return IngestionJobOut(**row)


@router.get("/jobs/{job_id}/stream")
async def api_stream_job(job_id: str) -> StreamingResponse:
    row = get_ingestion_job(job_id)
    if not row:
        raise HTTPException(status_code=404, detail="入库任务不存在")

    async def event_gen() -> AsyncIterator[str]:
        last_signature = ""
        for _ in range(360):
            current = await asyncio.to_thread(get_ingestion_job, job_id)
            if not current:
                break
            payload = IngestionJobOut(**current).model_dump(mode="json")
            sig = f"{payload['status']}:{payload['progress_pct']}:{payload['processed_chunks']}"
            if sig != last_signature:
                last_signature = sig
                yield f"event: progress\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            if payload["status"] in ("completed", "failed", "skipped"):
                yield f"event: done\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                break
            await asyncio.sleep(0.35)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/documents/{doc_id}/content", response_model=DocumentContentOut)
def api_get_document_content(doc_id: str) -> DocumentContentOut:
    doc = get_document_with_chunks(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    return DocumentContentOut(**doc)


@router.delete("/kbs/{kb_id}/documents/{doc_id}")
def api_delete_document(kb_id: str, doc_id: str) -> dict[str, bool]:
    kb = get_knowledge_base(kb_id)
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    deleted = delete_document(kb["id"], doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="文档不存在或不属于当前知识库")
    bump_kb_cache_version(kb["id"])
    get_bm25_manager().invalidate(kb["id"])
    return {"deleted": True}
