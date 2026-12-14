"""导入与检索共用的稠密向量和 BM25 编码。"""

import hashlib
import math
import re
import unicodedata
from collections import Counter

import httpx
import mmh3
from haystack import Document
from haystack.components.embedders import OpenAIDocumentEmbedder, OpenAITextEmbedder
from haystack.utils import Secret
from openai import OpenAIError
from qdrant_client.models import SparseVector

from .config import Settings
from .errors import VectorError

DENSE_DIMENSIONS = 1024
DENSE_VECTOR = "dense"
SPARSE_VECTOR = "bm25"
COLLECTION = "vector_chunks"

# 对中日韩字符逐字索引，对有词间分隔符的语言按 Unicode 词切分。
TERMS = re.compile(
    r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]|(?:(?![\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])[^\W_])+"
)


class EmbeddingClient:
    """调用兼容 OpenAI 的接口，并验证按输入顺序返回的 1024 维向量。"""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        if settings.embedding_base_url is None or settings.embedding_api_key is None:
            raise ValueError("HTTP embedding provider requires a URL and key")
        base_url = settings.embedding_base_url.rstrip("/")
        self.profile = hashlib.sha256(
            f"{base_url}/embeddings\0{settings.embedding_model}\0v1".encode()
        ).hexdigest()
        options = {
            "api_base_url": base_url,
            "api_key": Secret.from_token(settings.embedding_api_key.get_secret_value()),
            "model": settings.embedding_model,
            "timeout": 20,
            "max_retries": 0,
            "http_client_kwargs": {
                "trust_env": False,
                **({"transport": transport} if transport else {}),
            },
        }
        self._documents = OpenAIDocumentEmbedder(
            **options,
            batch_size=settings.embedding_batch_size,
            progress_bar=False,
        )
        self._query = OpenAITextEmbedder(**options)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """为每条输入返回一个向量。上游响应无效时抛出脱敏错误。"""
        documents = [Document(id=str(index), content=text) for index, text in enumerate(texts)]
        try:
            result = await self._documents.run_async(documents=documents)
            return [self._validated(document.embedding) for document in result["documents"]]
        except (OpenAIError, ValueError, TypeError, AttributeError, KeyError):
            raise VectorError("embedding_unavailable", "Vector embedding failed", 503) from None

    async def embed_query(self, query: str) -> list[float]:
        """使用与入库一致的模型编码查询。"""
        try:
            result = await self._query.run_async(text=query)
            return self._validated(result["embedding"])
        except (OpenAIError, ValueError, TypeError, AttributeError, KeyError):
            raise VectorError("embedding_unavailable", "Vector embedding failed", 503) from None

    @staticmethod
    def _validated(vector: list[float] | None) -> list[float]:
        if (
            not vector
            or len(vector) != DENSE_DIMENSIONS
            or not any(vector)
            or not all(type(value) in (float, int) and math.isfinite(value) for value in vector)
        ):
            raise ValueError("Invalid Vector embedding")
        return vector

    async def close(self) -> None:
        await self._documents.async_client.close()
        await self._query.async_client.close()
        self._documents.client.close()
        self._query.client.close()


class SparseEncoder:
    """编码 BM25 词项权重。查询时由 Qdrant 提供语料库 IDF。"""

    @staticmethod
    def _terms(text: str) -> Counter[int]:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        return Counter(mmh3.hash(term, signed=False) for term in TERMS.findall(normalized))

    def document(self, text: str) -> SparseVector:
        """对 BM25 词频做饱和处理和文档长度归一化。"""
        counts = self._terms(text)
        length_normalization = 1.2 * (0.25 + 0.75 * sum(counts.values()) / 256)
        indices = sorted(counts)
        return SparseVector(
            indices=indices,
            values=[
                2.2 * counts[index] / (counts[index] + length_normalization) for index in indices
            ],
        )

    def query(self, text: str) -> SparseVector:
        """以单位权重编码每个不同的查询词，供 Qdrant 计算 IDF。"""
        indices = sorted(self._terms(text))
        return SparseVector(indices=indices, values=[1.0] * len(indices))
