from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.ingestion.parser import detect_file_type
from app.main import app
from app.rag.agent import _should_refuse_before_llm, route_question
from app.rag.llm_client import extract_json_object
from app.schemas import RetrievedChunk
import pytest


def _dummy_chunk(rerank: float | None = None, vec: float | None = None, bm25: float | None = None) -> RetrievedChunk:
    return RetrievedChunk(
        citation_index=1,
        chunk_id="c1",
        document_id="d1",
        document_title="测试文档",
        filename="test.md",
        file_type="markdown",
        section_path="一",
        chunk_type="text",
        page_number=1,
        char_start=0,
        char_end=10,
        content="内容",
        snippet="内容",
        vector_score=vec,
        bm25_score=bm25,
        rerank_score=rerank,
        final_score=rerank if rerank is not None else (vec or 0.0),
    )


def test_refusal_gate_blocks_low_rerank_score_and_empty_chunks():
    refused_empty, _ = _should_refuse_before_llm([], "hybrid_rerank", 0.15)
    assert refused_empty is True

    refused_low, reason = _should_refuse_before_llm([_dummy_chunk(rerank=0.04)], "hybrid_rerank", 0.15)
    assert refused_low is True
    assert "0.040" in reason

    passed_high, _ = _should_refuse_before_llm([_dummy_chunk(rerank=0.72)], "hybrid_rerank", 0.15)
    assert passed_high is False


def test_chitchat_heuristic_shortcut_skips_llm():
    decision, _ms = asyncio.run(route_question("你好！", [], enable_agent_router=True))
    assert decision.intent == "chitchat"
    assert decision.sub_queries == []


def test_router_bypass_returns_single_hop():
    decision, _ms = asyncio.run(route_question("ERR_GW_4291 怎么处理", [], enable_agent_router=False))
    assert decision.intent == "single_hop"
    assert decision.rewritten_query == "ERR_GW_4291 怎么处理"


def test_extract_json_object_handles_markdown_fences():
    raw = '下面是路由结果：\n```json\n{"intent": "multi_hop", "sub_queries": ["q1", "q2"]}\n```'
    parsed = extract_json_object(raw)
    assert parsed["intent"] == "multi_hop"
    assert parsed["sub_queries"] == ["q1", "q2"]


def test_detect_file_type_rejects_unsupported_extensions():
    assert detect_file_type("spec.MD") == "markdown"
    assert detect_file_type("policy.pdf") == "pdf"
    assert detect_file_type("notes.txt") == "text"
    with pytest.raises(ValueError):
        detect_file_type("archive.exe")


def test_api_seeded_kb_documents_and_source_viewer_endpoint():
    with TestClient(app) as client:
        kbs = client.get("/api/kbs").json()
        eng = next(k for k in kbs if k["slug"] == "nebula-engineering")
        assert eng["document_count"] == 12
        assert eng["chunk_count"] >= 50

        docs = client.get(f"/api/kbs/{eng['id']}/documents").json()
        assert len(docs) == 12
        pdf_doc = next(d for d in docs if d["file_type"] == "pdf")

        content_resp = client.get(f"/api/documents/{pdf_doc['id']}/content")
        assert content_resp.status_code == 200
        body = content_resp.json()
        assert body["page_count"] >= 3
        assert len(body["chunks"]) >= 3
        first_chunk = body["chunks"][0]
        assert body["full_text"][first_chunk["char_start"] : first_chunk["char_end"]].strip() != ""


def test_api_rejects_invalid_upload_extension():
    with TestClient(app) as client:
        kbs = client.get("/api/kbs").json()
        eng = next(k for k in kbs if k["slug"] == "nebula-engineering")
        resp = client.post(
            f"/api/kbs/{eng['id']}/documents/upload",
            files={"files": ("malware.exe", b"MZ...", "application/octet-stream")},
        )
        assert resp.status_code == 400
