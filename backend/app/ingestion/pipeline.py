from __future__ import annotations

import logging
from typing import Any

from app.config import get_settings
from app.db import (
    bump_kb_cache_version,
    create_ingestion_job,
    find_document_by_hash,
    get_conn,
    update_ingestion_job,
    vector_literal,
)
from app.ingestion.chunker import ChunkDraft, fixed_size_chunk, structure_aware_chunk
from app.ingestion.parser import parse_document_bytes
from app.rag.bm25_index import get_bm25_manager
from app.rag.models import get_embedding_provider

logger = logging.getLogger(__name__)


def _persist_document_and_chunks(
    *,
    kb_id: str,
    title: str,
    filename: str,
    file_type: str,
    content_hash: str,
    file_size_bytes: int,
    page_count: int,
    full_text: str,
    chunks: list[ChunkDraft],
    embeddings: list[list[float]],
    existing_doc_id: str | None = None,
) -> str:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if existing_doc_id:
                doc_id = existing_doc_id
                cur.execute(
                    """
                    UPDATE documents
                    SET title = %s, filename = %s, file_type = %s, file_size_bytes = %s,
                        page_count = %s, full_text = %s, status = 'ready',
                        error_message = NULL, chunk_count = %s, updated_at = NOW()
                    WHERE id::text = %s;
                    """,
                    (
                        title,
                        filename,
                        file_type,
                        file_size_bytes,
                        page_count,
                        full_text,
                        len(chunks),
                        doc_id,
                    ),
                )
                cur.execute("DELETE FROM document_chunks WHERE document_id::text = %s;", (doc_id,))
            else:
                cur.execute(
                    """
                    INSERT INTO documents (
                        kb_id, title, filename, file_type, content_hash,
                        file_size_bytes, page_count, full_text, status, chunk_count
                    )
                    VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, 'ready', %s)
                    RETURNING id::text AS id;
                    """,
                    (
                        kb_id,
                        title,
                        filename,
                        file_type,
                        content_hash,
                        file_size_bytes,
                        page_count,
                        full_text,
                        len(chunks),
                    ),
                )
                doc_id = cur.fetchone()["id"]

            for chunk, vec in zip(chunks, embeddings):
                cur.execute(
                    """
                    INSERT INTO document_chunks (
                        kb_id, document_id, chunk_index, section_path, chunk_type,
                        page_number, char_start, char_end, token_count, content, embedding
                    )
                    VALUES (
                        %s::uuid, %s::uuid, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s::vector
                    );
                    """,
                    (
                        kb_id,
                        doc_id,
                        chunk.chunk_index,
                        chunk.section_path,
                        chunk.chunk_type,
                        chunk.page_number,
                        chunk.char_start,
                        chunk.char_end,
                        chunk.token_count,
                        chunk.content,
                        vector_literal(vec),
                    ),
                )
            conn.commit()
            return doc_id


def run_ingestion_job(
    job_id: str,
    kb_id: str,
    filename: str,
    raw_bytes: bytes,
    *,
    chunking_strategy: str = "structure_aware",
    force_reindex: bool = False,
) -> dict[str, Any]:
    """Execute full document ingestion pipeline and update job progress in PostgreSQL."""
    settings = get_settings()
    try:
        update_ingestion_job(
            job_id,
            status="parsing",
            stage_message=f"正在解析文档 {filename}...",
            progress_pct=15,
        )
        parsed = parse_document_bytes(filename, raw_bytes)

        existing = find_document_by_hash(kb_id, parsed.content_hash)
        if existing and existing["status"] == "ready" and not force_reindex:
            return update_ingestion_job(
                job_id,
                status="skipped",
                document_id=existing["id"],
                total_chunks=existing["chunk_count"],
                processed_chunks=existing["chunk_count"],
                stage_message=f"文档与库内《{existing['title']}》内容完全一致，已去重跳过",
                progress_pct=100,
            ) or {}

        update_ingestion_job(
            job_id,
            status="chunking",
            stage_message="正在执行结构感知层级分块（保护代码块与表格）...",
            progress_pct=30,
        )
        if chunking_strategy == "fixed_size":
            chunks = fixed_size_chunk(parsed, chunk_size=500, overlap=50)
        else:
            chunks = structure_aware_chunk(
                parsed,
                max_chars=settings.chunk_max_chars,
                overlap_chars=settings.chunk_overlap_chars,
            )

        total = len(chunks)
        update_ingestion_job(
            job_id,
            status="embedding",
            total_chunks=total,
            processed_chunks=0,
            stage_message=f"已完成结构分块（{total} 段），正在批量向量化...",
            progress_pct=40,
        )

        embedder = get_embedding_provider()
        embeddings: list[list[float]] = []
        batch_size = 16
        for idx in range(0, total, batch_size):
            batch_texts = [c.content for c in chunks[idx : idx + batch_size]]
            batch_vecs = embedder.embed_passages(batch_texts)
            embeddings.extend(batch_vecs)
            done = min(total, idx + len(batch_texts))
            pct = 40 + int(45 * (done / max(1, total)))
            update_ingestion_job(
                job_id,
                status="embedding",
                processed_chunks=done,
                stage_message=f"正在向量化分块 ({done}/{total})...",
                progress_pct=pct,
            )

        update_ingestion_job(
            job_id,
            status="indexing",
            stage_message="正在写入 pgvector HNSW 索引并刷新 BM25 与缓存版本...",
            progress_pct=92,
        )
        doc_id = _persist_document_and_chunks(
            kb_id=kb_id,
            title=parsed.title,
            filename=parsed.filename,
            file_type=parsed.file_type,
            content_hash=parsed.content_hash,
            file_size_bytes=parsed.file_size_bytes,
            page_count=parsed.page_count,
            full_text=parsed.full_text,
            chunks=chunks,
            embeddings=embeddings,
            existing_doc_id=existing["id"] if existing else None,
        )

        # Invalidate retrieval caches via KB cache_version bump and refresh BM25
        bump_kb_cache_version(kb_id)
        get_bm25_manager().invalidate(kb_id)

        result = update_ingestion_job(
            job_id,
            status="completed",
            document_id=doc_id,
            total_chunks=total,
            processed_chunks=total,
            stage_message=f"入库完成：《{parsed.title}》共生成 {total} 个结构化分块",
            progress_pct=100,
        )
        return result or {}
    except Exception as exc:
        logger.exception("Ingestion failed for %s (job=%s)", filename, job_id)
        update_ingestion_job(
            job_id,
            status="failed",
            stage_message="文档入库失败",
            error_message=str(exc),
            progress_pct=100,
        )
        raise


def ingest_bytes_sync(
    kb_id: str,
    filename: str,
    raw_bytes: bytes,
    *,
    chunking_strategy: str = "structure_aware",
    force_reindex: bool = False,
) -> dict[str, Any]:
    job = create_ingestion_job(kb_id, filename)
    return run_ingestion_job(
        job["id"],
        kb_id,
        filename,
        raw_bytes,
        chunking_strategy=chunking_strategy,
        force_reindex=force_reindex,
    )
