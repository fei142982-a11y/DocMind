from __future__ import annotations

import logging
import time
from typing import Any

from app.cache import get_cache
from app.config import get_settings
from app.db import get_conn, get_kb_cache_version, vector_literal
from app.rag.bm25_index import get_bm25_manager
from app.rag.models import get_embedding_provider, get_rerank_provider
from app.schemas import RetrievalMetrics, RetrievalMode, RetrievedChunk

logger = logging.getLogger(__name__)


def _make_snippet(content: str, max_len: int = 240) -> str:
    clean = content.strip()
    if clean.startswith("[章节:"):
        nl = clean.find("\n")
        if nl != -1:
            clean = clean[nl + 1 :].strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _pgvector_search(kb_id: str, query_vec: list[float], top_k: int) -> list[dict[str, Any]]:
    vec_lit = vector_literal(query_vec)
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
            c.content,
            ROUND((1.0 - (c.embedding <=> %s::vector))::numeric, 6)::float8 AS vector_score
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.kb_id::text = %s AND d.status = 'ready' AND c.embedding IS NOT NULL
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL hnsw.ef_search = 64;")
            # pgvector 0.8+ iterative scan prevents post-filter recall drop on multi-tenant kb_id filter
            cur.execute("SAVEPOINT sp_iter_scan;")
            try:
                cur.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order';")
                cur.execute("RELEASE SAVEPOINT sp_iter_scan;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT sp_iter_scan;")
            cur.execute(sql, (vec_lit, kb_id, vec_lit, top_k))
            return list(cur.fetchall())


def reciprocal_rank_fusion(
    vector_rows: list[dict[str, Any]],
    bm25_rows: list[dict[str, Any]],
    *,
    rrf_k: int = 60,
    vector_weight: float = 1.0,
    bm25_weight: float = 1.0,
) -> list[dict[str, Any]]:
    """Fuse dense vector and sparse BM25 candidate lists with Reciprocal Rank Fusion."""
    merged: dict[str, dict[str, Any]] = {}

    for rank, row in enumerate(vector_rows, start=1):
        cid = row["chunk_id"]
        entry = merged.setdefault(
            cid,
            {
                **row,
                "vector_score": row.get("vector_score"),
                "bm25_score": None,
                "rrf_score": 0.0,
                "matched_terms": [],
            },
        )
        entry["vector_score"] = row.get("vector_score")
        entry["rrf_score"] += vector_weight / (rrf_k + rank)

    for rank, row in enumerate(bm25_rows, start=1):
        cid = row["chunk_id"]
        if cid not in merged:
            merged[cid] = {
                **row,
                "vector_score": None,
                "bm25_score": row.get("bm25_score"),
                "rrf_score": 0.0,
                "matched_terms": row.get("matched_terms", []),
            }
        else:
            merged[cid]["bm25_score"] = row.get("bm25_score")
            merged[cid]["matched_terms"] = row.get("matched_terms", [])
        merged[cid]["rrf_score"] += bm25_weight / (rrf_k + rank)

    fused = list(merged.values())
    for item in fused:
        item["rrf_score"] = round(float(item["rrf_score"]), 6)
    fused.sort(key=lambda item: item["rrf_score"], reverse=True)
    return fused


def select_diverse_top_k(
    items: list[Any],
    k: int,
    *,
    max_per_doc: int = 2,
    min_diverse_score: float | None = None,
    doc_key: Any = None,
    score_key: Any = None,
) -> list[Any]:
    """
    Pick top-k items while capping chunks per document on pass 1 so one long document
    cannot crowd out other relevant sources in multi-hop queries.
    When min_diverse_score is provided, only items meeting that score qualify for pass 1,
    preventing irrelevant chunks from displacing relevant 3rd+ chunks of a single-doc query.
    """
    if k <= 0 or not items:
        return []
    if len(items) <= k or max_per_doc <= 0:
        return list(items[:k])

    get_doc = doc_key or (lambda x: x["document_id"] if isinstance(x, dict) else x.document_id)
    get_score = score_key or (
        lambda x: float(x.get("final_score", 0.0)) if isinstance(x, dict) else float(x.final_score)
    )

    selected: list[Any] = []
    skipped: list[Any] = []
    doc_counts: dict[str, int] = {}

    for item in items:
        if len(selected) >= k:
            break
        did = str(get_doc(item))
        sc = get_score(item)
        under_cap = doc_counts.get(did, 0) < max_per_doc
        meets_floor = min_diverse_score is None or sc >= min_diverse_score
        if under_cap and meets_floor:
            selected.append(item)
            doc_counts[did] = doc_counts.get(did, 0) + 1
        else:
            skipped.append(item)

    if len(selected) < k and skipped:
        for item in skipped:
            selected.append(item)
            if len(selected) >= k:
                break

    return selected


class HybridRetriever:
    """
    Production Hybrid Retrieval Engine:
    - Multi-tenant KB isolation (kb_id) + pgvector 0.8 HNSW iterative scan
    - Technical-term preserving BM25Okapi sparse retrieval
    - Reciprocal Rank Fusion (RRF) + Cross-Encoder Rerank
    - Two-tier Redis Cache (Query Embedding + KB-versioned Retrieval Results)
    """

    def __init__(self) -> None:
        self._settings = get_settings()

    def _embed_query_cached(self, query: str, use_cache: bool) -> tuple[list[float], bool, float]:
        t0 = time.perf_counter()
        embedder = get_embedding_provider()
        cache = get_cache()
        if use_cache:
            cached = cache.get_embedding(embedder.model_name, query)
            if cached is not None:
                return cached, True, round((time.perf_counter() - t0) * 1000, 2)
        vec = embedder.embed_query(query)
        if use_cache:
            cache.set_embedding(embedder.model_name, query, vec)
        return vec, False, round((time.perf_counter() - t0) * 1000, 2)

    def retrieve(
        self,
        *,
        kb_id: str,
        query: str,
        mode: RetrievalMode = "hybrid_rerank",
        top_k: int | None = None,
        use_cache: bool = True,
    ) -> tuple[list[RetrievedChunk], RetrievalMetrics]:
        t_start = time.perf_counter()
        settings = self._settings
        k_final = top_k or settings.final_top_k
        cache = get_cache()
        kb_ver = get_kb_cache_version(kb_id) if use_cache else 0

        # Tier-2 Retrieval Cache Check
        if use_cache:
            cached_rows = cache.get_retrieval(kb_id, kb_ver, mode, k_final, query)
            if cached_rows is not None:
                chunks = [RetrievedChunk(**item) for item in cached_rows]
                total_ms = round((time.perf_counter() - t_start) * 1000, 2)
                return chunks, RetrievalMetrics(
                    mode=mode,
                    cache_hit=True,
                    embedding_cache_hit=True,
                    cache_backend=cache.backend_name,
                    total_retrieval_ms=total_ms,
                )

        embed_ms = 0.0
        vector_ms = 0.0
        bm25_ms = 0.0
        rerank_ms = 0.0
        emb_cache_hit = False
        vector_rows: list[dict[str, Any]] = []
        bm25_rows: list[dict[str, Any]] = []

        # 1. Dense Vector Search (pgvector HNSW)
        if mode in ("vector_only", "hybrid_rrf", "hybrid_rerank"):
            q_vec, emb_cache_hit, embed_ms = self._embed_query_cached(query, use_cache=use_cache)
            t_vec = time.perf_counter()
            vec_limit = k_final if mode == "vector_only" else max(settings.vector_top_k, k_final * 3)
            vector_rows = _pgvector_search(kb_id, q_vec, vec_limit)
            vector_ms = round((time.perf_counter() - t_vec) * 1000, 2)

        # 2. Sparse BM25 Search
        if mode in ("bm25_only", "hybrid_rrf", "hybrid_rerank"):
            t_bm25 = time.perf_counter()
            bm25_limit = k_final if mode == "bm25_only" else max(settings.bm25_top_k, k_final * 3)
            bm25_rows = get_bm25_manager().search(kb_id, query, top_k=bm25_limit)
            bm25_ms = round((time.perf_counter() - t_bm25) * 1000, 2)

        # 3. Candidate Assembly & Fusion
        if mode == "vector_only":
            candidates = [
                {**r, "bm25_score": None, "rrf_score": None, "matched_terms": []}
                for r in vector_rows
            ]
        elif mode == "bm25_only":
            candidates = [
                {**r, "vector_score": None, "rrf_score": None}
                for r in bm25_rows
            ]
        else:
            candidates = reciprocal_rank_fusion(
                vector_rows,
                bm25_rows,
                rrf_k=settings.rrf_k,
            )

        fused_count = len(candidates)

        # 4. Cross-Encoder Reranking
        if mode == "hybrid_rerank" and candidates:
            t_rr = time.perf_counter()
            pool_size = max(settings.rerank_candidates, k_final * 2)
            rerank_pool = select_diverse_top_k(
                candidates,
                pool_size,
                max_per_doc=3,
                score_key=lambda x: float(x.get("rrf_score") or 0.0),
            )
            reranker = get_rerank_provider()
            scores = reranker.score_pairs(query, [c["content"] for c in rerank_pool])
            for cand, sc in zip(rerank_pool, scores):
                cand["rerank_score"] = round(float(sc), 6)
                cand["final_score"] = cand["rerank_score"]
            rerank_pool.sort(key=lambda item: item["final_score"], reverse=True)
            if k_final >= 4:
                final_rows = select_diverse_top_k(
                    rerank_pool,
                    k_final,
                    max_per_doc=2,
                    min_diverse_score=0.05,
                )
            else:
                final_rows = rerank_pool[:k_final]
            rerank_ms = round((time.perf_counter() - t_rr) * 1000, 2)
        else:
            if mode == "hybrid_rrf" and k_final >= 4:
                final_rows = select_diverse_top_k(
                    candidates,
                    k_final,
                    max_per_doc=2,
                    score_key=lambda x: float(x.get("rrf_score") or 0.0),
                )
            else:
                final_rows = candidates[:k_final]
            for item in final_rows:
                item["rerank_score"] = None
                if mode == "vector_only":
                    item["final_score"] = float(item.get("vector_score") or 0.0)
                elif mode == "bm25_only":
                    item["final_score"] = float(item.get("bm25_score") or 0.0)
                else:
                    item["final_score"] = float(item.get("rrf_score") or 0.0)

        results: list[RetrievedChunk] = []
        for i, row in enumerate(final_rows, start=1):
            results.append(
                RetrievedChunk(
                    citation_index=i,
                    chunk_id=row["chunk_id"],
                    document_id=row["document_id"],
                    document_title=row["document_title"],
                    filename=row["filename"],
                    file_type=row["file_type"],
                    section_path=row["section_path"],
                    chunk_type=row["chunk_type"],
                    page_number=row["page_number"],
                    char_start=row["char_start"],
                    char_end=row["char_end"],
                    content=row["content"],
                    snippet=_make_snippet(row["content"]),
                    vector_score=row.get("vector_score"),
                    bm25_score=row.get("bm25_score"),
                    rrf_score=row.get("rrf_score"),
                    rerank_score=row.get("rerank_score"),
                    final_score=round(float(row.get("final_score") or 0.0), 6),
                    matched_terms=row.get("matched_terms", []),
                )
            )

        if use_cache:
            cache.set_retrieval(
                kb_id,
                kb_ver,
                mode,
                k_final,
                query,
                [c.model_dump() for c in results],
            )

        total_ms = round((time.perf_counter() - t_start) * 1000, 2)
        metrics = RetrievalMetrics(
            mode=mode,
            cache_hit=False,
            embedding_cache_hit=emb_cache_hit,
            cache_backend=cache.backend_name,
            vector_candidates=len(vector_rows),
            bm25_candidates=len(bm25_rows),
            fused_candidates=fused_count,
            embed_ms=embed_ms,
            vector_ms=vector_ms,
            bm25_ms=bm25_ms,
            rerank_ms=rerank_ms,
            total_retrieval_ms=total_ms,
        )
        return results, metrics

    def retrieve_multi_query(
        self,
        *,
        kb_id: str,
        original_question: str,
        sub_queries: list[str],
        mode: RetrievalMode = "hybrid_rerank",
        top_k: int | None = None,
        use_cache: bool = True,
    ) -> tuple[list[RetrievedChunk], RetrievalMetrics]:
        """Fan-out retrieval for Agentic multi-hop sub-queries, deduplicate, and jointly rerank."""
        t_start = time.perf_counter()
        k_final = top_k or self._settings.final_top_k
        per_sub_k = max(4, k_final)

        merged: dict[str, RetrievedChunk] = {}
        total_embed_ms = 0.0
        total_vec_ms = 0.0
        total_bm25_ms = 0.0
        all_cached = True
        cache_backend = get_cache().backend_name

        # Use hybrid_rrf per sub-query first, then run ONE unified Cross-Encoder rerank at the end
        sub_mode: RetrievalMode = "hybrid_rrf" if mode == "hybrid_rerank" else mode
        for sq in sub_queries:
            sub_chunks, sub_m = self.retrieve(
                kb_id=kb_id,
                query=sq,
                mode=sub_mode,
                top_k=per_sub_k,
                use_cache=use_cache,
            )
            all_cached = all_cached and sub_m.cache_hit
            total_embed_ms += sub_m.embed_ms
            total_vec_ms += sub_m.vector_ms
            total_bm25_ms += sub_m.bm25_ms
            for ch in sub_chunks:
                prev = merged.get(ch.chunk_id)
                if prev is None or ch.final_score > prev.final_score:
                    merged[ch.chunk_id] = ch

        pool = list(merged.values())
        pool.sort(key=lambda c: c.final_score, reverse=True)
        rerank_ms = 0.0
        if mode == "hybrid_rerank" and pool:
            t_rr = time.perf_counter()
            rerank_limit = max(self._settings.rerank_candidates, k_final * 2)
            pool = select_diverse_top_k(pool, rerank_limit, max_per_doc=3)
            reranker = get_rerank_provider()
            # Score against composite question; diverse selection keeps multi-doc coverage intact
            scores = reranker.score_pairs(original_question, [c.content for c in pool])
            for ch, sc in zip(pool, scores):
                ch.rerank_score = round(float(sc), 6)
                ch.final_score = ch.rerank_score
            pool.sort(key=lambda c: c.final_score, reverse=True)
            rerank_ms = round((time.perf_counter() - t_rr) * 1000, 2)
            selected = (
                select_diverse_top_k(pool, k_final, max_per_doc=2, min_diverse_score=0.05)
                if k_final >= 4
                else pool[:k_final]
            )
        else:
            selected = (
                select_diverse_top_k(pool, k_final, max_per_doc=2)
                if k_final >= 4
                else pool[:k_final]
            )
        for idx, ch in enumerate(selected, start=1):
            ch.citation_index = idx

        return selected, RetrievalMetrics(
            mode=mode,
            cache_hit=all_cached,
            embedding_cache_hit=all_cached,
            cache_backend=cache_backend,
            fused_candidates=len(pool),
            embed_ms=round(total_embed_ms, 2),
            vector_ms=round(total_vec_ms, 2),
            bm25_ms=round(total_bm25_ms, 2),
            rerank_ms=rerank_ms,
            total_retrieval_ms=round((time.perf_counter() - t_start) * 1000, 2),
        )


_retriever: HybridRetriever | None = None


def get_retriever() -> HybridRetriever:
    global _retriever
    if _retriever is None:
        _retriever = HybridRetriever()
    return _retriever
