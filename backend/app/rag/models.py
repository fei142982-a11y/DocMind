from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

import httpx
from openai import OpenAI

from app.config import get_settings

logger = logging.getLogger(__name__)

BGE_ZH_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
_DEFAULT_LOCAL_MODELS_DIR = Path(r"E:\Projects\_tools\models")


def _resolve_local_model_path(model_name: str) -> str | None:
    p = Path(model_name)
    if p.exists() and p.is_dir():
        return str(p)
    short_name = model_name.split("/")[-1]
    candidate = _DEFAULT_LOCAL_MODELS_DIR / short_name
    if candidate.exists() and (candidate / "config.json").exists():
        return str(candidate)
    return None


class EmbeddingProvider:
    """Unified Embedding Provider supporting local SentenceTransformer (BGE) and OpenAI-compatible APIs."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._local_model: Any = None
        self._remote_client: OpenAI | None = None
        self._device: str = "cpu"
        self._loaded: bool = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            if self._settings.embedding_provider == "openai_compatible":
                self._remote_client = OpenAI(
                    api_key=self._settings.embedding_api_key or self._settings.llm_api_key,
                    base_url=self._settings.embedding_base_url or self._settings.llm_base_url,
                    timeout=30.0,
                )
                self._device = "remote_api"
                self._loaded = True
                logger.info("Initialized remote embedding API: %s", self._settings.embedding_model)
                return

            if self._settings.hf_endpoint:
                os.environ.setdefault("HF_ENDPOINT", self._settings.hf_endpoint)
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

            import torch
            from sentence_transformers import SentenceTransformer

            self._device = "cuda" if torch.cuda.is_available() else "cpu"
            local_dir = _resolve_local_model_path(self._settings.embedding_model)
            model_source = local_dir or self._settings.embedding_model
            logger.info("Loading local embedding model %s on %s...", model_source, self._device)
            try:
                self._local_model = SentenceTransformer(
                    model_source,
                    device=self._device,
                    local_files_only=True,
                )
            except Exception:
                self._local_model = SentenceTransformer(
                    model_source,
                    device=self._device,
                )
            self._loaded = True
            logger.info("Embedding model %s ready on %s.", model_source, self._device)

    @property
    def model_name(self) -> str:
        return self._settings.embedding_model

    def status(self) -> dict[str, Any]:
        return {
            "provider": self._settings.embedding_provider,
            "model": self._settings.embedding_model,
            "dim": self._settings.embedding_dim,
            "loaded": self._loaded,
            "device": self._device if self._loaded else "unloaded",
        }

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        self._ensure_loaded()
        if self._settings.embedding_provider == "openai_compatible" and self._remote_client:
            resp = self._remote_client.embeddings.create(
                model=self._settings.embedding_model,
                input=texts,
            )
            return [item.embedding for item in resp.data]

        with self._infer_lock:
            vectors = self._local_model.encode(
                texts,
                batch_size=16,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        return [vec.tolist() for vec in vectors]

    def embed_query(self, query: str) -> list[float]:
        self._ensure_loaded()
        text = query.strip()
        if "bge-" in self._settings.embedding_model.lower() and "-zh" in self._settings.embedding_model.lower():
            text = BGE_ZH_QUERY_INSTRUCTION + text

        if self._settings.embedding_provider == "openai_compatible" and self._remote_client:
            resp = self._remote_client.embeddings.create(
                model=self._settings.embedding_model,
                input=[text],
            )
            return resp.data[0].embedding

        with self._infer_lock:
            vec = self._local_model.encode(
                text,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        return vec.tolist()


class RerankProvider:
    """Cross-Encoder Reranker supporting local BGE-Reranker and remote Rerank APIs."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._model: Any = None
        self._device: str = "cpu"
        self._loaded: bool = False

    def _ensure_loaded(self) -> None:
        if self._loaded or self._settings.rerank_provider == "disabled":
            return
        with self._lock:
            if self._loaded:
                return
            if self._settings.rerank_provider == "api":
                self._device = "remote_api"
                self._loaded = True
                return

            if self._settings.hf_endpoint:
                os.environ.setdefault("HF_ENDPOINT", self._settings.hf_endpoint)
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

            import torch
            from sentence_transformers import CrossEncoder

            self._device = "cuda" if torch.cuda.is_available() else "cpu"
            local_dir = _resolve_local_model_path(self._settings.rerank_model)
            model_source = local_dir or self._settings.rerank_model
            logger.info("Loading local Cross-Encoder reranker %s on %s...", model_source, self._device)
            try:
                self._model = CrossEncoder(
                    model_source,
                    device=self._device,
                    max_length=512,
                    activation_fn=torch.nn.Sigmoid(),
                    local_files_only=True,
                )
            except Exception:
                self._model = CrossEncoder(
                    model_source,
                    device=self._device,
                    max_length=512,
                    activation_fn=torch.nn.Sigmoid(),
                )
            self._loaded = True
            logger.info("Cross-Encoder %s ready on %s.", model_source, self._device)

    def status(self) -> dict[str, Any]:
        return {
            "provider": self._settings.rerank_provider,
            "model": self._settings.rerank_model,
            "loaded": self._loaded,
            "device": self._device if self._loaded else "unloaded",
        }

    def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        """Return sigmoid-normalized relevance scores in (0, 1) for each passage."""
        if not passages:
            return []
        if self._settings.rerank_provider == "disabled":
            return [0.5 for _ in passages]

        self._ensure_loaded()
        if self._settings.rerank_provider == "api":
            headers = {"Authorization": f"Bearer {self._settings.rerank_api_key}"}
            payload = {
                "model": self._settings.rerank_model,
                "query": query,
                "documents": passages,
            }
            with httpx.Client(timeout=20.0) as client:
                r = client.post(self._settings.rerank_base_url, json=payload, headers=headers)
                r.raise_for_status()
                data = r.json()
            scores = [0.0] * len(passages)
            for item in data.get("results", []):
                scores[item["index"]] = float(item["relevance_score"])
            return scores

        pairs = [(query, p) for p in passages]
        with self._infer_lock:
            probs = self._model.predict(pairs, batch_size=16, show_progress_bar=False)
        return [round(max(0.0, min(1.0, float(s))), 6) for s in probs]


_embedding_provider: EmbeddingProvider | None = None
_rerank_provider: RerankProvider | None = None


def get_embedding_provider() -> EmbeddingProvider:
    global _embedding_provider
    if _embedding_provider is None:
        _embedding_provider = EmbeddingProvider()
    return _embedding_provider


def get_rerank_provider() -> RerankProvider:
    global _rerank_provider
    if _rerank_provider is None:
        _rerank_provider = RerankProvider()
    return _rerank_provider


def warmup_models() -> None:
    """Preload embedding & reranker into memory to avoid cold-start spike on first user query."""
    get_embedding_provider()._ensure_loaded()
    get_rerank_provider()._ensure_loaded()
