from __future__ import annotations

import json
import logging
import re
from typing import Any, AsyncIterator

from openai import AsyncOpenAI

from app.config import get_settings

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def extract_json_object(text: str) -> dict[str, Any]:
    raw = text.strip()
    m = _JSON_BLOCK_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            raw = raw[start : end + 1]
    return json.loads(raw)


class LLMClient:
    """Async OpenAI-compatible LLM wrapper supporting streaming SSE and strict JSON routing."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client = AsyncOpenAI(
            api_key=self._settings.llm_api_key or "missing-key",
            base_url=self._settings.llm_base_url,
            timeout=float(self._settings.llm_timeout_sec),
        )

    @property
    def is_configured(self) -> bool:
        key = (self._settings.llm_api_key or "").strip()
        return bool(key) and key != "your_llm_api_key_here"

    async def chat_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 400,
    ) -> dict[str, Any]:
        resp = await self._client.chat.completions.create(
            model=self._settings.llm_model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = resp.choices[0].message.content or "{}"
        return extract_json_object(content)

    async def chat_stream(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int = 1400,
    ) -> AsyncIterator[str]:
        stream = await self._client.chat.completions.create(
            model=self._settings.llm_model,
            temperature=self._settings.llm_temperature if temperature is None else temperature,
            max_tokens=max_tokens,
            messages=messages,
            stream=True,
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta and delta.content:
                yield delta.content

    async def chat_complete(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int = 1400,
    ) -> tuple[str, dict[str, int]]:
        resp = await self._client.chat.completions.create(
            model=self._settings.llm_model,
            temperature=self._settings.llm_temperature if temperature is None else temperature,
            max_tokens=max_tokens,
            messages=messages,
        )
        content = resp.choices[0].message.content or ""
        usage = {
            "prompt_tokens": int(resp.usage.prompt_tokens) if resp.usage else 0,
            "completion_tokens": int(resp.usage.completion_tokens) if resp.usage else 0,
        }
        return content, usage


_llm_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client
