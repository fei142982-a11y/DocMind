from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.cache import CacheService
from app.rag.bm25_index import tokenize_mixed
from app.rag.citation_verifier import verify_citations
from app.rag.retriever import reciprocal_rank_fusion, select_diverse_top_k


def test_technical_tokenizer_preserves_error_codes_and_identifiers():
    tokens = tokenize_mixed(
        "网关报 ERR_GW_4291 错误码时如何调整 hnsw.iterative_scan 和 OOMKilled 内存上限？"
    )
    assert "err_gw_4291" in tokens
    assert "4291" in tokens
    assert "hnsw.iterative_scan" in tokens
    assert "iterative_scan" in tokens
    assert "oomkilled" in tokens
    assert "网关" in tokens


def test_rrf_prioritizes_dual_channel_consensus():
    vec_rows = [
        {"chunk_id": "c1", "vector_score": 0.90},
        {"chunk_id": "c2", "vector_score": 0.85},
        {"chunk_id": "c3", "vector_score": 0.80},
    ]
    bm25_rows = [
        {"chunk_id": "c2", "bm25_score": 18.2, "matched_terms": ["err_gw_4291"]},
        {"chunk_id": "c4", "bm25_score": 14.0, "matched_terms": ["4291"]},
    ]
    fused = reciprocal_rank_fusion(vec_rows, bm25_rows, rrf_k=60)
    assert fused[0]["chunk_id"] == "c2"
    assert fused[0]["vector_score"] == 0.85
    assert fused[0]["bm25_score"] == 18.2
    assert "err_gw_4291" in fused[0]["matched_terms"]


def test_citation_verifier_expands_compound_and_strips_out_of_range():
    raw = "核心交易限流上限为 800 QPS [1, 2]，异常熔断窗口 30 秒 [9]，跨页条款见 [3][12]。"
    audit = verify_citations(raw, max_valid_index=5)
    assert "[1][2]" in audit.cleaned_answer
    assert "[3]" in audit.cleaned_answer
    assert "[9]" not in audit.cleaned_answer
    assert "[12]" not in audit.cleaned_answer
    assert audit.cited_indices == [1, 2, 3]
    assert audit.invalid_citations_removed == [9, 12]
    assert audit.valid_citation_count == 3


def test_cache_service_kb_version_invalidation():
    cache = CacheService()
    cache.reset_stats()
    payload_v1 = [{"chunk_id": "old-chunk"}]
    cache.set_retrieval("kb-unit-test", 1, "hybrid_rerank", 5, "ERR_GW_4291", payload_v1)

    hit = cache.get_retrieval("kb-unit-test", 1, "hybrid_rerank", 5, "err_gw_4291")
    assert hit == payload_v1

    # Bumping KB cache version must cleanly miss stale v1 entries
    miss = cache.get_retrieval("kb-unit-test", 2, "hybrid_rerank", 5, "ERR_GW_4291")
    assert miss is None


def test_select_diverse_top_k_prevents_single_doc_starvation_without_noise():
    # Multi-hop case: Doc A dominates top 4, Doc B has relevant chunks at 5-6
    multi_hop_items = [
        {"chunk_id": "a1", "document_id": "docA", "final_score": 0.92},
        {"chunk_id": "a2", "document_id": "docA", "final_score": 0.85},
        {"chunk_id": "a3", "document_id": "docA", "final_score": 0.72},
        {"chunk_id": "a4", "document_id": "docA", "final_score": 0.60},
        {"chunk_id": "b1", "document_id": "docB", "final_score": 0.48},
        {"chunk_id": "b2", "document_id": "docB", "final_score": 0.30},
    ]
    picked = select_diverse_top_k(multi_hop_items, 5, max_per_doc=2, min_diverse_score=0.05)
    ids = [x["chunk_id"] for x in picked]
    assert ids[:2] == ["a1", "a2"]
    assert "b1" in ids and "b2" in ids
    assert len(picked) == 5

    # Single-doc case: Doc B is irrelevant (< 0.05), so Doc A's 3rd chunk must backfill ahead of Doc B
    single_doc_items = [
        {"chunk_id": "a1", "document_id": "docA", "final_score": 0.95},
        {"chunk_id": "a2", "document_id": "docA", "final_score": 0.82},
        {"chunk_id": "a3", "document_id": "docA", "final_score": 0.68},
        {"chunk_id": "b1", "document_id": "docB", "final_score": 0.002},
        {"chunk_id": "c1", "document_id": "docC", "final_score": 0.001},
    ]
    picked_single = select_diverse_top_k(single_doc_items, 4, max_per_doc=2, min_diverse_score=0.05)
    assert [x["chunk_id"] for x in picked_single[:3]] == ["a1", "a2", "a3"]


def test_rerank_provider_probability_separation_no_double_sigmoid():
    from app.rag.models import get_rerank_provider

    reranker = get_rerank_provider()
    scores = reranker.score_pairs(
        "网关返回 ERR_GW_4291 限流错误如何排查？",
        [
            "ERR_GW_4291 表示单租户或单接口触发了令牌桶限流阈值，需检查 X-RateLimit-Remaining 响应头与配额配置。",
            "红烧肉制作时先将五花肉冷水下锅焯水去腥，再炒糖色慢炖一小时。",
        ],
    )
    assert len(scores) == 2
    assert scores[0] > 0.75, f"Expected relevant score > 0.75, got {scores[0]}"
    assert scores[1] < 0.05, f"Expected irrelevant score < 0.05 (no double-sigmoid floor), got {scores[1]}"
