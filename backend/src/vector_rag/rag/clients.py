"""负责重排和答案生成的 HTTP 客户端，返回脱敏错误。"""

import asyncio
import math
from collections.abc import AsyncIterator
from contextlib import suppress
from copy import copy
from urllib.parse import urlsplit

import httpx
from haystack import Document
from haystack.components.evaluators import FaithfulnessEvaluator
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.dataclasses import ChatMessage, StreamingChunk
from haystack.utils import Secret
from haystack_integrations.components.rankers.jina import JinaRanker
from openai import OpenAIError

from ..core.config import Settings
from ..core.errors import VectorError
from .contracts import VectorTokenUsage


class VectorRerankClient:
    """调用兼容 OpenAI、SiliconFlow 或 Jina 的重排接口。"""

    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._http = http
        self._enabled = bool(settings.rerank_base_url and settings.rerank_api_key)
        self._endpoint = (
            settings.rerank_base_url.rstrip("/") + "/rerank" if settings.rerank_base_url else ""
        )
        self._component = (
            JinaRanker(
                model=settings.rerank_model,
                api_key=Secret.from_token(settings.rerank_api_key.get_secret_value()),
                base_url=self._endpoint,
            )
            if self._enabled
            else None
        )
        self._key = settings.rerank_api_key
        self._model = settings.rerank_model
        self._timeout = settings.rerank_timeout_seconds
        self._slots = asyncio.Semaphore(settings.rerank_concurrency)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def model(self) -> str | None:
        return self._model if self._enabled else None

    async def rerank(
        self, query: str, documents: list[str], *, top_n: int
    ) -> list[tuple[int, float]]:
        """返回每个输入文档的原始序号和相关度分数。"""
        if self._component is None or self._key is None:
            raise VectorError("rerank_unconfigured", "Vector rerank service is not configured", 503)
        if not documents:
            return []
        try:
            inputs = [Document(id=str(index), content=text) for index, text in enumerate(documents)]
            request, max_results, threshold = self._component._prepare_request_data(
                query,
                inputs,
                top_k=min(top_n, len(inputs)),
            )
            async with self._slots:
                response = await self._http.post(
                    self._endpoint,
                    json=request,
                    headers={"Authorization": f"Bearer {self._key.get_secret_value()}"},
                    timeout=self._timeout,
                )
            response.raise_for_status()
            payload = response.json()
            raw_results = payload.get("results") or payload.get("data")
            if not isinstance(raw_results, list):
                raise ValueError("Missing results list")
            ranked = []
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
                ranked.append({"index": idx, "relevance_score": float(score)})
            ranked.sort(key=lambda item: item["relevance_score"], reverse=True)
            # 同一推理接口有多种返回格式，归一化后由组件生成带分数的文档。
            result = self._component._parse_response(
                {
                    "results": ranked,
                    "model": payload.get("model", self._model),
                    "usage": payload.get("usage", {}),
                },
                inputs,
                max_results,
                threshold,
            )
            return [(int(doc.id), doc.score) for doc in result["documents"]]
        except VectorError:
            raise
        except (httpx.HTTPError, KeyError, ValueError, TypeError, OverflowError):
            raise VectorError(
                "rerank_unavailable", "Vector rerank service returned an invalid response", 503
            ) from None


class VectorLLMClient:
    """调用兼容 OpenAI 的对话补全接口。"""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._model = settings.llm_model
        self._json_options = {"response_format": {"type": "json_object"}}
        if urlsplit(
            settings.llm_base_url or ""
        ).hostname == "api.deepseek.com" and self._model.startswith("deepseek-v4"):
            # 判定的输出预算只用于 JSON，避免推理内容耗尽预算。
            self._json_options["extra_body"] = {"thinking": {"type": "disabled"}}
        self._default_max_tokens = settings.llm_max_tokens
        self._generator = None
        if settings.llm_base_url and settings.llm_api_key:
            self._generator = OpenAIChatGenerator(
                model=settings.llm_model,
                api_base_url=settings.llm_base_url.rstrip("/"),
                api_key=Secret.from_token(settings.llm_api_key.get_secret_value()),
                timeout=settings.llm_timeout_seconds,
                max_retries=0,
                http_client_kwargs={
                    "trust_env": False,
                    **({"transport": transport} if transport else {}),
                },
            )

    @property
    def enabled(self) -> bool:
        return self._generator is not None

    @property
    def model(self) -> str | None:
        return self._model if self.enabled else None

    async def close(self) -> None:
        if self._generator is not None:
            await self._generator.async_client.close()
            self._generator.client.close()

    async def evaluate_faithfulness(
        self, question: str, answer: str, contexts: list[str]
    ) -> float | None:
        """使用现有模型通道作逐陈述忠实度评估。缺少回答、证据或有效判分时返回空值。"""
        if self._generator is None or not (answer.strip() and contexts):
            return None
        # 复用连接池。JSON 选项只用于评测，生成与流式请求保留原来的输出格式。
        generator = copy(self._generator)
        generator.generation_kwargs = {
            **generator.generation_kwargs,
            **self._json_options,
        }
        evaluator = FaithfulnessEvaluator(chat_generator=generator)
        result = await evaluator.run_async(
            questions=[question], contexts=[contexts], predicted_answers=[answer]
        )
        score = result["individual_scores"][0]
        details = result["results"][0]
        statements = details.get("statements", [])
        judgments = details.get("statement_scores", [])
        if not statements or len(statements) != len(judgments):
            return None
        if any(value not in (0, 1) for value in judgments):
            return None
        return float(score) if math.isfinite(score) else None

    async def rewrite_query(self, query: str) -> str:
        """将用户问题改写成适合检索的简短查询。"""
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

    async def _generate(
        self, messages, max_tokens, temperature, callback=None, *, json_object=False
    ):
        if self._generator is None:
            raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
        options = {
            "max_tokens": max_tokens or self._default_max_tokens,
            "temperature": temperature,
        }
        if json_object:
            options.update(self._json_options)
        try:
            result = await self._generator.run_async(
                messages=[ChatMessage.from_openai_dict_format(message) for message in messages],
                streaming_callback=callback,
                generation_kwargs=options,
            )
            reply = result["replies"][0]
            if reply.text is None:
                raise ValueError("Empty reply")
            usage = reply.meta.get("usage") or {}
            return reply.text, VectorTokenUsage.model_validate(usage)
        except (OpenAIError, ValueError, TypeError, IndexError, AttributeError, KeyError):
            raise VectorError("llm_unavailable", "Vector LLM request failed", 503) from None

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float = 0.1,
        json_object: bool = False,
    ) -> tuple[str, VectorTokenUsage]:
        """使用组件执行对话补全并返回用量。"""
        return await self._generate(messages, max_tokens, temperature, json_object=json_object)

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> AsyncIterator[tuple[str | None, VectorTokenUsage | None]]:
        """把模型组件的增量回调转换成 Vector SSE 数据。"""
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def on_chunk(chunk: StreamingChunk) -> None:
            if chunk.content:
                queue.put_nowait(chunk.content)

        async def produce():
            try:
                return await self._generate(messages, max_tokens, temperature, on_chunk)
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(produce())
        try:
            while (piece := await queue.get()) is not None:
                yield piece, None
            _, usage = await task
            yield None, usage
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
