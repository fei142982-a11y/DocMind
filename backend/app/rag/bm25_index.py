from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Any

import jieba
from rank_bm25 import BM25Okapi

from app.db import load_kb_chunks_for_bm25

logger = logging.getLogger(__name__)

# Silence verbose jieba startup logging
jieba.setLogLevel(logging.WARNING)

_TECH_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]*")
_CJK_SEGMENT_RE = re.compile(r"[\u4e00-\u9fff]+")

_STOPWORDS = frozenset(
    {
        "的", "了", "和", "是", "在", "有", "与", "及", "或", "对", "为", "中", "上", "下",
        "将", "被", "把", "就", "都", "也", "而", "但", "并", "等", "这", "那", "个", "种",
        "什么", "怎么", "如何", "哪些", "请问", "一下", "可以", "需要", "进行", "通过", "使用",
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "into",
    }
)


def tokenize_mixed(text: str) -> list[str]:
    """
    Hybrid technical tokenizer for Chinese + English code/error-code RAG:
    - Preserves intact identifiers & error codes (e.g. ERR_GW_4291, ef_search, OOMKilled, HTTP/502)
    - Adds sub-parts split on '_', '-', '/', ':' so partial lookups also match
    - Uses jieba search-mode tokenization on CJK segments
    """
    tokens: list[str] = []

    for match in _TECH_TOKEN_RE.finditer(text):
        raw = match.group(0).strip("._-/:").lower()
        if not raw:
            continue
        if len(raw) >= 2 and raw not in _STOPWORDS:
            tokens.append(raw)
        # First split on path/dot/colon/hyphen so snake_case segments like iterative_scan stay intact
        coarse_parts = re.split(r"[./:-]+", raw)
        if len(coarse_parts) > 1:
            for cp in coarse_parts:
                if len(cp) >= 2 and cp not in _STOPWORDS and cp != raw:
                    tokens.append(cp)
        # Then emit fine sub-parts including underscore splits (e.g. ERR_GW_4291 -> 4291)
        fine_parts = re.split(r"[_./:-]+", raw)
        if len(fine_parts) > 1:
            for part in fine_parts:
                if len(part) >= 2 and part not in _STOPWORDS and part != raw and part not in coarse_parts:
                    tokens.append(part)

    for cjk_match in _CJK_SEGMENT_RE.finditer(text):
        seg = cjk_match.group(0)
        for word in jieba.cut_for_search(seg):
            w = word.strip()
            if len(w) >= 2 and w not in _STOPWORDS:
                tokens.append(w)

    # Fallback if text was super short (e.g., single char)
    if not tokens and text.strip():
        tokens = [ch for ch in text.strip().lower() if not ch.isspace()]
    return tokens


@dataclass
class _KBIndex:
    chunks: list[dict[str, Any]]
    tokenized_corpus: list[list[str]]
    bm25: BM25Okapi | None


class BM25Manager:
    """Thread-safe per-KB isolated BM25Okapi sparse retrieval index."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._indexes: dict[str, _KBIndex] = {}

    def invalidate(self, kb_id: str) -> None:
        with self._lock:
            self._indexes.pop(kb_id, None)

    def clear_all(self) -> None:
        with self._lock:
            self._indexes.clear()

    def _get_or_build(self, kb_id: str) -> _KBIndex:
        with self._lock:
            idx = self._indexes.get(kb_id)
            if idx is not None:
                return idx

        # Build outside lock if DB read takes a few ms, then store under lock
        rows = load_kb_chunks_for_bm25(kb_id)
        tokenized = [tokenize_mixed(r["content"]) for r in rows]
        bm25 = BM25Okapi(tokenized) if tokenized else None
        kb_index = _KBIndex(chunks=rows, tokenized_corpus=tokenized, bm25=bm25)
        with self._lock:
            self._indexes[kb_id] = kb_index
        return kb_index

    def search(self, kb_id: str, query: str, top_k: int = 20) -> list[dict[str, Any]]:
        kb_index = self._get_or_build(kb_id)
        if not kb_index.bm25 or not kb_index.chunks:
            return []

        q_tokens = tokenize_mixed(query)
        if not q_tokens:
            return []

        scores = kb_index.bm25.get_scores(q_tokens)
        q_set = set(q_tokens)

        scored_indices = [
            (i, float(score))
            for i, score in enumerate(scores)
            if score > 0.0
        ]
        scored_indices.sort(key=lambda item: item[1], reverse=True)

        results: list[dict[str, Any]] = []
        for idx, score in scored_indices[:top_k]:
            row = kb_index.chunks[idx]
            doc_tokens = set(kb_index.tokenized_corpus[idx])
            matched = sorted(q_set.intersection(doc_tokens))[:8]
            results.append(
                {
                    **row,
                    "bm25_score": round(score, 4),
                    "matched_terms": matched,
                }
            )
        return results


_bm25_manager: BM25Manager | None = None


def get_bm25_manager() -> BM25Manager:
    global _bm25_manager
    if _bm25_manager is None:
        _bm25_manager = BM25Manager()
    return _bm25_manager
