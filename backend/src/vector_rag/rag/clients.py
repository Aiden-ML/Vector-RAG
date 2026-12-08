"""Sanitized HTTP clients for Vector RAG reranking and LLM generation."""

import json
import math
from collections.abc import AsyncIterator

import httpx

from ..core.config import Settings
from ..core.errors import VectorError
from .contracts import VectorTokenUsage


class VectorRerankClient:
    """Call an OpenAI/SiliconFlow/Jina-compatible /rerank HTTP endpoint."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._http = http
        self._enabled = bool(settings.rerank_base_url and settings.rerank_api_key)
        self._endpoint = (
            settings.rerank_base_url.rstrip("/") + "/rerank" if settings.rerank_base_url else ""
        )
        self._key = settings.rerank_api_key
        self._model = settings.rerank_model
        self._timeout = settings.rerank_timeout_seconds

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def model(self) -> str | None:
        return self._model if self._enabled else None

    async def rerank(
        self, query: str, documents: list[str], *, top_n: int
    ) -> list[tuple[int, float]]:
        """Return ordered (original_index, relevance_score) pairs for the input documents."""
        if not self._enabled or self._key is None:
            raise VectorError("rerank_unconfigured", "Vector rerank service is not configured", 503)
        if not documents:
            return []
        try:
            response = await self._http.post(
                self._endpoint,
                json={
                    "model": self._model,
                    "query": query,
                    "documents": documents,
                    "top_n": min(top_n, len(documents)),
                },
                headers={"Authorization": f"Bearer {self._key.get_secret_value()}"},
                timeout=self._timeout,
            )
            response.raise_for_status()
            payload = response.json()
            raw_results = payload.get("results") or payload.get("data")
            if not isinstance(raw_results, list):
                raise ValueError("Missing results list")
            ranked: list[tuple[int, float]] = []
            seen: set[int] = set()
            for item in raw_results:
                idx = item["index"]
                score = item.get("relevance_score", item.get("score"))
                if (
                    type(idx) is not int
                    or idx < 0
                    or idx >= len(documents)
                    or idx in seen
                    or type(score) not in (int, float)
                    or not math.isfinite(score)
                ):
                    raise ValueError("Invalid rerank entry")
                seen.add(idx)
                ranked.append((idx, float(score)))
            ranked.sort(key=lambda pair: pair[1], reverse=True)
            return ranked[:top_n]
        except VectorError:
            raise
        except (httpx.HTTPError, KeyError, ValueError, TypeError, OverflowError):
            raise VectorError(
                "rerank_unavailable", "Vector rerank service returned an invalid response", 503
            ) from None


class VectorLLMClient:
    """Call an OpenAI-compatible /chat/completions endpoint for Vector RAG."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._http = http
        self._enabled = bool(settings.llm_base_url and settings.llm_api_key)
        self._endpoint = (
            settings.llm_base_url.rstrip("/") + "/chat/completions" if settings.llm_base_url else ""
        )
        self._key = settings.llm_api_key
        self._model = settings.llm_model
        self._timeout = settings.llm_timeout_seconds
        self._default_max_tokens = settings.llm_max_tokens

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def model(self) -> str | None:
        return self._model if self._enabled else None

    def _headers(self) -> dict[str, str]:
        if not self._enabled or self._key is None:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
        return {"Authorization": f"Bearer {self._key.get_secret_value()}"}

    async def rewrite_query(self, query: str) -> str:
        """Rewrite a user question into a concise, retrieval-optimized search query."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are Vector's query optimizer for enterprise technical documentation and "
                    "source code retrieval. Rewrite the user question into one concise search query "
                    "preserving exact identifiers, error codes, table names, and Chinese/English "
                    "technical terms. Output ONLY the rewritten query text without quotes or notes."
                ),
            },
            {"role": "user", "content": query},
        ]
        rewritten, _ = await self.complete(messages, max_tokens=160, temperature=0.0)
        cleaned = " ".join(rewritten.strip().split())
        if not cleaned or len(cleaned) > 1000:
            return query
        return cleaned

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> tuple[str, VectorTokenUsage]:
        """Execute a non-streaming chat completion and return text plus observed token usage."""
        headers = self._headers()
        try:
            response = await self._http.post(
                self._endpoint,
                json={
                    "model": self._model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens or self._default_max_tokens,
                    "stream": False,
                },
                headers=headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
            payload = response.json()
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices:
                raise ValueError("Missing choices")
            content = choices[0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("Invalid message content")
            usage_raw = payload.get("usage") or {}
            usage = VectorTokenUsage(
                prompt_tokens=usage_raw.get("prompt_tokens"),
                completion_tokens=usage_raw.get("completion_tokens"),
                total_tokens=usage_raw.get("total_tokens"),
            )
            return content, usage
        except VectorError:
            raise
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise VectorError(
                "llm_unavailable", "Vector LLM service returned an invalid response", 503
            ) from None

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> AsyncIterator[tuple[str | None, VectorTokenUsage | None]]:
        """Yield (text_delta, usage) tuples from an OpenAI-compatible SSE stream."""
        headers = self._headers()
        try:
            async with self._http.stream(
                "POST",
                self._endpoint,
                json={
                    "model": self._model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens or self._default_max_tokens,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                },
                headers=headers,
                timeout=self._timeout,
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    if data_str == "[DONE]":
                        break
                    chunk = json.loads(data_str)
                    usage_raw = chunk.get("usage")
                    usage = (
                        VectorTokenUsage(
                            prompt_tokens=usage_raw.get("prompt_tokens"),
                            completion_tokens=usage_raw.get("completion_tokens"),
                            total_tokens=usage_raw.get("total_tokens"),
                        )
                        if isinstance(usage_raw, dict)
                        else None
                    )
                    choices = chunk.get("choices") or []
                    delta_text = None
                    if choices and isinstance(choices[0], dict):
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if isinstance(piece, str) and piece:
                            delta_text = piece
                    if delta_text is not None or usage is not None:
                        yield delta_text, usage
        except VectorError:
            raise
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise VectorError(
                "llm_unavailable", "Vector LLM stream failed unexpectedly", 503
            ) from None
