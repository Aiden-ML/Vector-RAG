"""导入与检索共用的稠密向量和 BM25 编码。"""

import hashlib
import math
import re
import unicodedata
from collections import Counter

import httpx
import mmh3
from qdrant_client.models import SparseVector

from .config import Settings
from .errors import VectorError

DENSE_DIMENSIONS = 1024
DENSE_VECTOR = "dense"
SPARSE_VECTOR = "bm25"
COLLECTION = "enterprise_chunks"

# 对中日韩字符逐字索引，对有词间分隔符的语言按 Unicode 词切分。
TERMS = re.compile(
    r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]|(?:(?![\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])[^\W_])+"
)


class EmbeddingClient:
    """调用兼容 OpenAI 的接口，并验证按输入顺序返回的 1024 维向量。"""

    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._http = http
        self._endpoint = settings.embedding_base_url.rstrip("/") + "/embeddings"
        self._model = settings.embedding_model
        self._key = settings.embedding_api_key
        self._batch_size = settings.embedding_batch_size
        self.profile = hashlib.sha256(f"{self._endpoint}\0{self._model}\0v1".encode()).hexdigest()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """为每条输入返回一个向量。上游响应无效时抛出脱敏错误。"""
        result = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            try:
                response = await self._http.post(
                    self._endpoint,
                    json={"model": self._model, "input": batch},
                    headers={"Authorization": f"Bearer {self._key.get_secret_value()}"},
                )
                response.raise_for_status()
                data = sorted(response.json()["data"], key=lambda item: item["index"])
                if [item["index"] for item in data] != list(range(len(batch))):
                    raise ValueError
                vectors = [item["embedding"] for item in data]
                if not all(
                    len(vector) == DENSE_DIMENSIONS
                    and all(
                        type(value) in (float, int) and math.isfinite(value) for value in vector
                    )
                    and any(vector)
                    for vector in vectors
                ):
                    raise ValueError
            except (httpx.HTTPError, KeyError, ValueError, TypeError, OverflowError):
                raise VectorError(
                    "embedding_unavailable", "Embedding service returned an invalid response", 503
                ) from None
            result.extend(vectors)
        return result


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
