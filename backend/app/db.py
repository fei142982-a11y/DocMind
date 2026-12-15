from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

logger = logging.getLogger(__name__)

_pool: ConnectionPool | None = None


def init_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        settings = get_settings()
        _pool = ConnectionPool(
            conninfo=settings.pg_dsn,
            min_size=2,
            max_size=20,
            open=True,
            kwargs={"row_factory": dict_row},
        )
        logger.info("PostgreSQL connection pool initialized (max_size=20).")
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
        logger.info("PostgreSQL connection pool closed.")


def get_pool() -> ConnectionPool:
    if _pool is None:
        return init_pool()
    return _pool


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    pool = get_pool()
    with pool.connection() as conn:
        yield conn


def vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


def check_db_health() -> dict[str, Any]:
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version() AS ver;")
                ver = cur.fetchone()["ver"]
                cur.execute(
                    "SELECT extversion FROM pg_extension WHERE extname = 'vector';"
                )
                row = cur.fetchone()
                return {
                    "ok": True,
                    "postgres_version": ver.split(",")[0],
                    "pgvector_version": row["extversion"] if row else None,
                }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# Knowledge Base CRUD
# ---------------------------------------------------------------------------


def list_knowledge_bases() -> list[dict[str, Any]]:
    sql = """
        SELECT
            kb.id::text AS id,
            kb.slug,
            kb.name,
            kb.description,
            kb.embedding_model,
            kb.embedding_dim,
            kb.cache_version,
            kb.created_at,
            kb.updated_at,
            COALESCE(d.doc_count, 0) AS document_count,
            COALESCE(c.chunk_count, 0) AS chunk_count
        FROM knowledge_bases kb
        LEFT JOIN (
            SELECT kb_id, COUNT(*)::int AS doc_count
            FROM documents
            WHERE status = 'ready'
            GROUP BY kb_id
        ) d ON d.kb_id = kb.id
        LEFT JOIN (
            SELECT kb_id, COUNT(*)::int AS chunk_count
            FROM document_chunks
            GROUP BY kb_id
        ) c ON c.kb_id = kb.id
        ORDER BY kb.created_at ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return list(cur.fetchall())


def get_knowledge_base(kb_id: str) -> dict[str, Any] | None:
    sql = """
        SELECT
            kb.id::text AS id,
            kb.slug,
            kb.name,
            kb.description,
            kb.embedding_model,
            kb.embedding_dim,
            kb.cache_version,
            kb.created_at,
            kb.updated_at,
            (SELECT COUNT(*)::int FROM documents d WHERE d.kb_id = kb.id AND d.status = 'ready') AS document_count,
            (SELECT COUNT(*)::int FROM document_chunks c WHERE c.kb_id = kb.id) AS chunk_count
        FROM knowledge_bases kb
        WHERE kb.id::text = %s OR kb.slug = %s
        LIMIT 1;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id, kb_id))
            return cur.fetchone()


def create_knowledge_base(slug: str, name: str, description: str = "") -> dict[str, Any]:
    settings = get_settings()
    sql = """
        INSERT INTO knowledge_bases (slug, name, description, embedding_model, embedding_dim)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING
            id::text AS id, slug, name, description, embedding_model, embedding_dim,
            cache_version, created_at, updated_at,
            0 AS document_count, 0 AS chunk_count;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (slug, name, description, settings.embedding_model, settings.embedding_dim),
            )
            row = cur.fetchone()
            conn.commit()
            return row


def delete_knowledge_base(kb_id: str) -> bool:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM knowledge_bases WHERE id::text = %s;", (kb_id,))
            deleted = cur.rowcount > 0
            conn.commit()
            return deleted


def bump_kb_cache_version(kb_id: str) -> int:
    sql = """
        UPDATE knowledge_bases
        SET cache_version = cache_version + 1, updated_at = NOW()
        WHERE id::text = %s
        RETURNING cache_version;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id,))
            row = cur.fetchone()
            conn.commit()
            return int(row["cache_version"]) if row else 1


def get_kb_cache_version(kb_id: str) -> int:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT cache_version FROM knowledge_bases WHERE id::text = %s;",
                (kb_id,),
            )
            row = cur.fetchone()
            return int(row["cache_version"]) if row else 1


# ---------------------------------------------------------------------------
# Documents & Chunks
# ---------------------------------------------------------------------------


def list_documents(kb_id: str) -> list[dict[str, Any]]:
    sql = """
        SELECT
            id::text AS id,
            kb_id::text AS kb_id,
            title,
            filename,
            file_type,
            file_size_bytes,
            page_count,
            status,
            chunk_count,
            error_message,
            created_at,
            updated_at
        FROM documents
        WHERE kb_id::text = %s
        ORDER BY created_at DESC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id,))
            return list(cur.fetchall())


def get_document_with_chunks(doc_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id::text AS id,
                    kb_id::text AS kb_id,
                    title,
                    filename,
                    file_type,
                    page_count,
                    full_text
                FROM documents
                WHERE id::text = %s;
                """,
                (doc_id,),
            )
            doc = cur.fetchone()
            if not doc:
                return None
            cur.execute(
                """
                SELECT
                    id::text AS id,
                    chunk_index,
                    section_path,
                    chunk_type,
                    page_number,
                    char_start,
                    char_end,
                    content
                FROM document_chunks
                WHERE document_id::text = %s
                ORDER BY chunk_index ASC;
                """,
                (doc_id,),
            )
            doc["chunks"] = list(cur.fetchall())
            return doc


def find_document_by_hash(kb_id: str, content_hash: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, title, filename, status, chunk_count
                FROM documents
                WHERE kb_id::text = %s AND content_hash = %s
                LIMIT 1;
                """,
                (kb_id, content_hash),
            )
            return cur.fetchone()


def delete_document(kb_id: str, doc_id: str) -> bool:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM documents WHERE id::text = %s AND kb_id::text = %s;",
                (doc_id, kb_id),
            )
            deleted = cur.rowcount > 0
            conn.commit()
            return deleted


def load_kb_chunks_for_bm25(kb_id: str) -> list[dict[str, Any]]:
    sql = """
        SELECT
            c.id::text AS chunk_id,
            c.document_id::text AS document_id,
            d.title AS document_title,
            d.filename,
            d.file_type,
            c.section_path,
            c.chunk_type,
            c.page_number,
            c.char_start,
            c.char_end,
            c.content
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.kb_id::text = %s AND d.status = 'ready'
        ORDER BY c.document_id, c.chunk_index;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id,))
            return list(cur.fetchall())


# ---------------------------------------------------------------------------
# Ingestion Jobs
# ---------------------------------------------------------------------------


def create_ingestion_job(kb_id: str, filename: str) -> dict[str, Any]:
    sql = """
        INSERT INTO ingestion_jobs (kb_id, filename, status, stage_message, progress_pct)
        VALUES (%s::uuid, %s, 'queued', '任务已排队', 5)
        RETURNING
            id::text AS id, kb_id::text AS kb_id, document_id::text AS document_id,
            filename, status, stage_message, total_chunks, processed_chunks,
            progress_pct, error_message, created_at, updated_at;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id, filename))
            row = cur.fetchone()
            conn.commit()
            return row


def update_ingestion_job(
    job_id: str,
    *,
    status: str | None = None,
    stage_message: str | None = None,
    document_id: str | None = None,
    total_chunks: int | None = None,
    processed_chunks: int | None = None,
    progress_pct: int | None = None,
    error_message: str | None = None,
) -> dict[str, Any] | None:
    fields: list[str] = ["updated_at = NOW()"]
    params: list[Any] = []
    if status is not None:
        fields.append("status = %s")
        params.append(status)
    if stage_message is not None:
        fields.append("stage_message = %s")
        params.append(stage_message)
    if document_id is not None:
        fields.append("document_id = %s::uuid")
        params.append(document_id)
    if total_chunks is not None:
        fields.append("total_chunks = %s")
        params.append(total_chunks)
    if processed_chunks is not None:
        fields.append("processed_chunks = %s")
        params.append(processed_chunks)
    if progress_pct is not None:
        fields.append("progress_pct = %s")
        params.append(progress_pct)
    if error_message is not None:
        fields.append("error_message = %s")
        params.append(error_message)
    params.append(job_id)

    sql = f"""
        UPDATE ingestion_jobs
        SET {', '.join(fields)}
        WHERE id::text = %s
        RETURNING
            id::text AS id, kb_id::text AS kb_id, document_id::text AS document_id,
            filename, status, stage_message, total_chunks, processed_chunks,
            progress_pct, error_message, created_at, updated_at;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            conn.commit()
            return row


def get_ingestion_job(job_id: str) -> dict[str, Any] | None:
    sql = """
        SELECT
            id::text AS id, kb_id::text AS kb_id, document_id::text AS document_id,
            filename, status, stage_message, total_chunks, processed_chunks,
            progress_pct, error_message, created_at, updated_at
        FROM ingestion_jobs
        WHERE id::text = %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (job_id,))
            return cur.fetchone()


def list_ingestion_jobs(kb_id: str, limit: int = 20) -> list[dict[str, Any]]:
    sql = """
        SELECT
            id::text AS id, kb_id::text AS kb_id, document_id::text AS document_id,
            filename, status, stage_message, total_chunks, processed_chunks,
            progress_pct, error_message, created_at, updated_at
        FROM ingestion_jobs
        WHERE kb_id::text = %s
        ORDER BY created_at DESC
        LIMIT %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id, limit))
            return list(cur.fetchall())


# ---------------------------------------------------------------------------
# QA Sessions & Messages
# ---------------------------------------------------------------------------


def ensure_qa_session(kb_id: str, session_id: str | None, title: str) -> str:
    with get_conn() as conn:
        with conn.cursor() as cur:
            if session_id:
                cur.execute(
                    "SELECT id::text AS id FROM qa_sessions WHERE id::text = %s AND kb_id::text = %s;",
                    (session_id, kb_id),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        "UPDATE qa_sessions SET updated_at = NOW() WHERE id::text = %s;",
                        (session_id,),
                    )
                    conn.commit()
                    return row["id"]
            cur.execute(
                """
                INSERT INTO qa_sessions (kb_id, title)
                VALUES (%s::uuid, %s)
                RETURNING id::text AS id;
                """,
                (kb_id, title[:60] or "新对话"),
            )
            new_id = cur.fetchone()["id"]
            conn.commit()
            return new_id


def save_qa_message(
    *,
    session_id: str,
    kb_id: str,
    role: str,
    content: str,
    route_info: dict[str, Any] | None = None,
    citations: list[dict[str, Any]] | None = None,
    metrics: dict[str, Any] | None = None,
    refused: bool = False,
) -> str:
    sql = """
        INSERT INTO qa_messages (session_id, kb_id, role, content, route_info, citations, metrics, refused)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s)
        RETURNING id::text AS id;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    session_id,
                    kb_id,
                    role,
                    content,
                    json.dumps(route_info or {}, ensure_ascii=False),
                    json.dumps(citations or [], ensure_ascii=False),
                    json.dumps(metrics or {}, ensure_ascii=False),
                    refused,
                ),
            )
            msg_id = cur.fetchone()["id"]
            cur.execute(
                "UPDATE qa_sessions SET updated_at = NOW() WHERE id::text = %s;",
                (session_id,),
            )
            conn.commit()
            return msg_id


def get_recent_messages(session_id: str, limit: int = 6) -> list[dict[str, Any]]:
    sql = """
        SELECT role, content
        FROM qa_messages
        WHERE session_id::text = %s
        ORDER BY created_at DESC
        LIMIT %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (session_id, limit))
            rows = list(cur.fetchall())
            rows.reverse()
            return rows


def list_qa_sessions(kb_id: str, limit: int = 30) -> list[dict[str, Any]]:
    sql = """
        SELECT id::text AS id, kb_id::text AS kb_id, title, created_at, updated_at
        FROM qa_sessions
        WHERE kb_id::text = %s
        ORDER BY updated_at DESC
        LIMIT %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (kb_id, limit))
            return list(cur.fetchall())


def list_session_messages(session_id: str) -> list[dict[str, Any]]:
    sql = """
        SELECT
            id::text AS id,
            session_id::text AS session_id,
            role,
            content,
            route_info,
            citations,
            metrics,
            refused,
            created_at
        FROM qa_messages
        WHERE session_id::text = %s
        ORDER BY created_at ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (session_id,))
            return list(cur.fetchall())
