"""Shared dense and BM25 encoding contracts for ingestion and retrieval."""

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

# Index individual CJK characters and Unicode words in languages with word separators.
TERMS = re.compile(
    r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]|(?:(?![\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])[^\W_])+"
)


class EmbeddingClient:
    """Call an OpenAI-compatible endpoint and validate ordered 1024-d vectors."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._http = http
        self._endpoint = settings.embedding_base_url.rstrip("/") + "/embeddings"
        self._model = settings.embedding_model
        self._key = settings.embedding_api_key
        self._batch_size = settings.embedding_batch_size
        self.profile = hashlib.sha256(f"{self._endpoint}\0{self._model}\0v1".encode()).hexdigest()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per input. Raise a sanitized error for invalid responses."""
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
    """Encode BM25 term weights. Qdrant supplies corpus IDF at query time."""

    @staticmethod
    def _terms(text: str) -> Counter[int]:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        return Counter(mmh3.hash(term, signed=False) for term in TERMS.findall(normalized))

    def document(self, text: str) -> SparseVector:
        """Apply BM25 term-frequency saturation and length normalization."""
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
        """Encode unique query terms with unit weights for Qdrant IDF scoring."""
        indices = sorted(self._terms(text))
        return SparseVector(indices=indices, values=[1.0] * len(indices))
