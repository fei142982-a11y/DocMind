from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any

import redis

from app.config import get_settings

logger = logging.getLogger(__name__)


class _MemoryLRU:
    """Fallback bounded TTL LRU cache when Redis is unavailable."""

    def __init__(self, maxsize: int = 2048) -> None:
        self._maxsize = maxsize
        self._data: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires_at, val = item
            if expires_at < now:
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return val

    def setex(self, key: str, ttl: int, value: str) -> None:
        expires_at = time.monotonic() + ttl
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class CacheService:
    """Two-tier Redis cache (Query Embedding + KB-versioned Retrieval results) with automatic fallback."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._redis: redis.Redis | None = None
        self._memory = _MemoryLRU(maxsize=4096)
        self._lock = threading.Lock()
        self._stats = {
            "embedding_hits": 0,
            "embedding_misses": 0,
            "retrieval_hits": 0,
            "retrieval_misses": 0,
        }
        self._connect()

    def _connect(self) -> None:
        if not self._settings.redis_cache_enabled:
            self._redis = None
            return
        try:
            client = redis.Redis.from_url(
                self._settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.5,
                max_connections=64,
            )
            client.ping()
            self._redis = client
            logger.info("Connected to Redis cache at %s", self._settings.redis_url)
        except Exception as exc:
            self._redis = None
            logger.warning("Redis unavailable (%s), falling back to in-memory LRU cache.", exc)

    @property
    def backend_name(self) -> str:
        return "redis" if self._redis is not None else "memory_fallback"

    def health(self) -> dict[str, Any]:
        if not self._settings.redis_cache_enabled:
            return {"ok": True, "backend": "disabled", "stats": dict(self._stats)}
        if self._redis is None:
            self._connect()
        if self._redis is not None:
            try:
                self._redis.ping()
                info = self._redis.info(section="memory")
                return {
                    "ok": True,
                    "backend": "redis",
                    "used_memory_human": info.get("used_memory_human", "unknown"),
                    "stats": dict(self._stats),
                }
            except Exception as exc:
                self._redis = None
                return {
                    "ok": False,
                    "backend": "memory_fallback",
                    "error": str(exc),
                    "stats": dict(self._stats),
                }
        return {"ok": False, "backend": "memory_fallback", "stats": dict(self._stats)}

    @staticmethod
    def _hash_text(text: str) -> str:
        normalized = " ".join(text.strip().lower().split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]

    def _get_raw(self, key: str) -> str | None:
        if self._redis is not None:
            try:
                return self._redis.get(key)
            except Exception:
                self._redis = None
        return self._memory.get(key)

    def _set_raw(self, key: str, ttl: int, value: str) -> None:
        if self._redis is not None:
            try:
                self._redis.setex(key, ttl, value)
                return
            except Exception:
                self._redis = None
        self._memory.setex(key, ttl, value)

    def get_embedding(self, model: str, query: str) -> list[float] | None:
        key = f"docmind:emb:{model}:{self._hash_text(query)}"
        raw = self._get_raw(key)
        with self._lock:
            if raw is not None:
                self._stats["embedding_hits"] += 1
                return json.loads(raw)
            self._stats["embedding_misses"] += 1
        return None

    def set_embedding(self, model: str, query: str, vector: list[float]) -> None:
        key = f"docmind:emb:{model}:{self._hash_text(query)}"
        self._set_raw(key, self._settings.redis_embedding_ttl_sec, json.dumps(vector))

    def get_retrieval(
        self, kb_id: str, kb_version: int, mode: str, top_k: int, query: str
    ) -> list[dict[str, Any]] | None:
        key = f"docmind:ret:{kb_id}:v{kb_version}:{mode}:k{top_k}:{self._hash_text(query)}"
        raw = self._get_raw(key)
        with self._lock:
            if raw is not None:
                self._stats["retrieval_hits"] += 1
                return json.loads(raw)
            self._stats["retrieval_misses"] += 1
        return None

    def set_retrieval(
        self,
        kb_id: str,
        kb_version: int,
        mode: str,
        top_k: int,
        query: str,
        payload: list[dict[str, Any]],
    ) -> None:
        key = f"docmind:ret:{kb_id}:v{kb_version}:{mode}:k{top_k}:{self._hash_text(query)}"
        self._set_raw(
            key,
            self._settings.redis_retrieval_ttl_sec,
            json.dumps(payload, ensure_ascii=False),
        )

    def reset_stats(self) -> None:
        with self._lock:
            for k in self._stats:
                self._stats[k] = 0


_cache_service: CacheService | None = None


def get_cache() -> CacheService:
    global _cache_service
    if _cache_service is None:
        _cache_service = CacheService()
    return _cache_service
