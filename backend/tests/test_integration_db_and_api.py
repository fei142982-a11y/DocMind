from __future__ import annotations

import sys
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.db import (
    create_knowledge_base,
    delete_knowledge_base,
    get_kb_cache_version,
)
from app.ingestion.pipeline import ingest_bytes_sync
from app.main import app
from app.rag.retriever import get_retriever


def test_health_endpoint_reports_pgvector_and_redis():
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["database"]["ok"] is True
        assert body["database"]["pgvector_version"] is not None
        assert body["cache"]["backend"] in ("redis", "memory_fallback")


def test_multi_tenant_kb_isolation_dedup_and_cache_version_bump():
    slug_a = f"test-kb-a-{uuid.uuid4().hex[:8]}"
    slug_b = f"test-kb-b-{uuid.uuid4().hex[:8]}"
    kb_a = create_knowledge_base(slug=slug_a, name="隔离测试库 A")
    kb_b = create_knowledge_base(slug=slug_b, name="隔离测试库 B")
    try:
        doc_a = "# 隔离验证文档 A\n\n## 专属暗语\n\n知识库 A 的唯一验证码是 `ALPHA_TOKEN_9917`。\n".encode("utf-8")
        doc_b = "# 隔离验证文档 B\n\n## 专属暗语\n\n知识库 B 的唯一验证码是 `BETA_TOKEN_4482`。\n".encode("utf-8")

        v_before = get_kb_cache_version(kb_a["id"])
        job1 = ingest_bytes_sync(kb_a["id"], "doc_a.md", doc_a)
        assert job1["status"] == "completed"
        v_after_ingest = get_kb_cache_version(kb_a["id"])
        assert v_after_ingest == v_before + 1

        # Re-ingesting exact same bytes must be deduplicated as skipped
        job_dup = ingest_bytes_sync(kb_a["id"], "doc_a_copy.md", doc_a)
        assert job_dup["status"] == "skipped"

        job_b = ingest_bytes_sync(kb_b["id"], "doc_b.md", doc_b)
        assert job_b["status"] == "completed"

        retriever = get_retriever()
        chunks_a, _ = retriever.retrieve(
            kb_id=kb_a["id"], query="BETA_TOKEN_4482", mode="bm25_only", top_k=5, use_cache=False
        )
        assert all("BETA_TOKEN_4482" not in c.content for c in chunks_a)

        chunks_a_hit, m1 = retriever.retrieve(
            kb_id=kb_a["id"], query="ALPHA_TOKEN_9917", mode="hybrid_rrf", top_k=5, use_cache=True
        )
        assert len(chunks_a_hit) >= 1
        assert "ALPHA_TOKEN_9917" in chunks_a_hit[0].content
        assert m1.cache_hit is False

        # Second identical query must hit Redis / cache
        chunks_a_cached, m2 = retriever.retrieve(
            kb_id=kb_a["id"], query="ALPHA_TOKEN_9917", mode="hybrid_rrf", top_k=5, use_cache=True
        )
        assert m2.cache_hit is True
        assert chunks_a_cached[0].chunk_id == chunks_a_hit[0].chunk_id

        # Deleting document via API must bump cache_version
        with TestClient(app) as client:
            del_resp = client.delete(f"/api/kbs/{kb_a['id']}/documents/{job1['document_id']}")
            assert del_resp.status_code == 200
            assert get_kb_cache_version(kb_a["id"]) == v_after_ingest + 1
    finally:
        delete_knowledge_base(kb_a["id"])
        delete_knowledge_base(kb_b["id"])
